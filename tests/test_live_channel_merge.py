from __future__ import annotations

import unittest

from fastapi import HTTPException
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import IptvLiveChannel, IptvLiveLine, IptvLiveMerge, LiveChannel, LiveGroup, LiveSource
from app.routers.live import merge_channel, patch_channel
from app.schemas import LiveChannelMerge, LiveChannelPatch
from app.services.iptv_collection import IptvOptions, sync_live


class LiveChannelMergeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine('sqlite+aiosqlite://')
        self.addAsyncCleanup(engine.dispose)

        @event.listens_for(engine.sync_engine, 'connect')
        def fk(connection, record):
            connection.execute('PRAGMA foreign_keys=ON')

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def test_same_group_confirmation_moves_4k_and_keeps_it_merged_on_refresh(self):
        async with self.sessions() as session:
            group = LiveGroup(name='电信单播')
            hd = LiveSource(url='rtsp://example.test/hd', is_alive=True)
            ultra_hd = LiveSource(url='rtsp://example.test/4k-old', is_alive=True, label='4K')
            target = LiveChannel(group=group, name='深圳卫视', sources=[hd])
            original = LiveChannel(group=group, name='深圳卫视4K超高清', sources=[ultra_hd])
            session.add_all([target, original])
            await session.flush()
            target_id, original_id, ultra_hd_id = target.id, original.id, ultra_hd.id
            session.add_all([
                IptvLiveChannel(channel_id=original_id), IptvLiveChannel(channel_id=target_id),
                IptvLiveLine(key='rtsp:hd', source=hd),
                IptvLiveLine(key='rtsp:4k', source=ultra_hd, catchup_url='rtsp://example.test/4k-archive'),
            ])
            await session.commit()

            with self.assertRaises(HTTPException) as caught:
                await patch_channel(original_id, LiveChannelPatch(name='深圳卫视'), session=session)
            self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(caught.exception.detail['target']['id'], target_id)
            self.assertEqual((await session.get(LiveChannel, original_id)).name, '深圳卫视4K超高清')

            merged = await merge_channel(original_id, LiveChannelMerge(target_id=target_id, target_name='深圳卫视'), session=session)
            self.assertEqual(merged['moved'], 1)
            self.assertEqual({item['url'] for item in merged['item']['sources']}, {'rtsp://example.test/hd', 'rtsp://example.test/4k-old'})
            self.assertIsNone(await session.get(LiveChannel, original_id))

            await patch_channel(target_id, LiveChannelPatch(name='深圳卫视自用'), session=session)
            lines = [
                {'kind': 'rtsp', 'key': 'rtsp:hd', 'epg_id': 'hd', 'name': '深圳卫视', 'address': 'rtsp://example.test/hd'},
                {'kind': 'rtsp', 'key': 'rtsp:4k', 'epg_id': '4k', 'name': '深圳卫视4K超高清', 'address': 'rtsp://example.test/4k-new',
                 'catchup': 'rtsp://example.test/4k-archive-new'},
            ]
            # Disabling publication and changing the automatic group must not undo this explicit merge.
            await sync_live(session, IptvOptions(), '', lines, 1)
            await session.commit()
            self.assertIsNotNone(await session.get(LiveChannel, target_id))
            await sync_live(session, IptvOptions(rtsp_enabled=True, rtsp_merge=False, rtsp_group='另一个自动分组'), '', lines, 1)
            await session.commit()
            self.assertEqual((await session.scalars(select(LiveChannel.name))).all(), ['深圳卫视自用'])
            managed = await session.get(IptvLiveLine, 'rtsp:4k')
            self.assertEqual(managed.catchup_url, 'rtsp://example.test/4k-archive-new')
            self.assertEqual((await session.get(LiveSource, managed.live_source_id)).channel_id, target_id)
            self.assertIn(ultra_hd_id, {item['id'] for item in merged['item']['sources']})

    async def test_cross_group_same_name_has_no_offer_and_cannot_merge(self):
        async with self.sessions() as session:
            target = LiveChannel(name='深圳卫视', group=LiveGroup(name='卫视'))
            original = LiveChannel(name='深圳卫视4K', group=LiveGroup(name='电信单播'),
                                   sources=[LiveSource(url='rtsp://example.test/4k')])
            session.add_all([target, original])
            await session.commit()
            original_group_id = original.group_id
            with self.assertRaises(HTTPException) as caught:
                await patch_channel(original.id, LiveChannelPatch(name='深圳卫视', group_id=target.group_id), session=session)
            self.assertEqual(caught.exception.status_code, 409)
            self.assertIsInstance(caught.exception.detail, str)
            saved = await patch_channel(original.id, LiveChannelPatch(name='深圳卫视'), session=session)
            self.assertEqual(saved['item']['group_id'], original_group_id)
            with self.assertRaises(HTTPException) as forbidden:
                await merge_channel(original.id, LiveChannelMerge(target_id=target.id, target_name='深圳卫视'), session=session)
            self.assertEqual(forbidden.exception.status_code, 409)
            self.assertEqual(forbidden.exception.detail, '只能合并同一分组内的频道')
            self.assertEqual(await session.scalar(select(LiveSource.channel_id)), original.id)

    async def test_duplicate_line_is_deduplicated_and_future_token_refresh_uses_target(self):
        async with self.sessions() as session:
            manual = LiveSource(url='rtsp://example.test/same', is_alive=True)
            managed = LiveSource(url='rtsp://example.test/same', is_alive=True)
            target = LiveChannel(name='深圳卫视', sources=[manual])
            original = LiveChannel(name='深圳卫视4K', sources=[managed])
            session.add_all([target, original])
            await session.flush()
            session.add(IptvLiveLine(key='rtsp:4k', source=managed))
            await session.commit()
            target_id, original_id = target.id, original.id
            with self.assertRaises(HTTPException) as bad_target:
                await merge_channel(original_id, LiveChannelMerge(target_id=target_id, target_name='旧频道名'), session=session)
            self.assertEqual(bad_target.exception.status_code, 409)
            merged = await merge_channel(original_id, LiveChannelMerge(target_id=target_id, target_name='深圳卫视'), session=session)
            self.assertEqual((merged['moved'], merged['duplicates']), (0, 1))
            self.assertEqual(len(merged['item']['sources']), 1)
            self.assertIsNone(await session.get(IptvLiveLine, 'rtsp:4k'))
            self.assertEqual((await session.get(IptvLiveMerge, 'rtsp:4k')).channel_id, target_id)
            await sync_live(session, IptvOptions(rtsp_enabled=True, rtsp_merge=False), '', [
                {'kind': 'rtsp', 'key': 'rtsp:4k', 'epg_id': '4k', 'name': '深圳卫视4K', 'address': 'rtsp://example.test/new'},
            ], 1)
            await session.commit()
            rows = (await session.execute(select(LiveSource.channel_id, LiveSource.url))).all()
            self.assertEqual(set(rows), {(target_id, 'rtsp://example.test/same'), (target_id, 'rtsp://example.test/new')})

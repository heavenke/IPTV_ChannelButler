from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from pydantic import ValidationError
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.collectors import gdct_iptv
from app.database import Base
from app.models import Channel, ChannelSource, IptvLiveLine, LiveChannel, LiveChannelBinding, LiveGroup, LiveSource, Program, Setting, Source, Task, TaskLog
from app.routers.iptv import channel_catalogue, save_configuration, update_channel_options
from app.routers.live import patch_channel
from app.serializers import task_dict
from app.schemas import LiveChannelPatch
from app.services.iptv_collection import GUIDE_KEY, IPTV_SOURCE_KEY, SNAPSHOT_KEY, IptvChannelOptions, IptvOptions, distribution_url, remove_legacy_supplements, rtsp_distribution_url, sync_live
from app.services.live_playlist import build_m3u
from app.services.tasks import TaskManager
from app.services.live_status import recompute_live_status


BODY = '''Authentication.CTCSetConfig('ChannelCount','1');
Authentication.CTCSetConfig('Channel','ChannelID="514",ChannelName="广东卫视",ChannelURL="igmp://239.77.0.86:5146|rtsp://183.59.160.198/live?accountinfo=demo",ChannelSDP="rtp://239.77.0.86:5146",TimeShiftURL="rtsp://183.59.160.198/shift?zoneoffset=0&accountinfo=demo"');'''


class IptvProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_operator_login_cookie_and_catalogue(self):
        def transport(request):
            if request.url.path == '/EDS/jsp/AuthenticationURL':
                self.assertEqual(request.url.params['UserID'], 'business')
                return httpx.Response(200, json={'epgurl': 'http://183.59.160.38:8082/EPG/jsp/AuthenticationURL'})
            if request.url.path.endswith('/authorize'):
                return httpx.Response(200, json={'EncryToken': 'sample-challenge'}, headers={'Set-Cookie': 'challenge=ok; Path=/'})
            if request.url.path.endswith('/token'):
                self.assertIn('challenge=ok', request.headers['cookie'])
                self.assertRegex(request.url.params['authinfo'], r'^[0-9A-F]+$')
                return httpx.Response(200, headers={'Set-Cookie': 'session=ok; Path=/'})
            self.assertIn('session=ok', request.headers['cookie'])
            return httpx.Response(200, text=BODY, headers={'Content-Type': 'text/html; charset=utf-8'})

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            base = await gdct_iptv.login(client, gdct_iptv.business_account('business@iptv.gd'), 'password', '00:11:22:33:44:55', AsyncMock())
            response = await client.get(base + '/EPG/jsp/getchannellistHWCTC.jsp')
        channel, = gdct_iptv.parse_channels(response.text)
        self.assertEqual(channel.multicast, ['239.77.0.86:5146'])
        self.assertIn('playseek={utc:YmdHMS}-{utcend:YmdHMS}', channel.replay)
        self.assertEqual({row['kind'] for row in gdct_iptv.catalogue([channel])}, {'multicast', 'rtsp'})
        self.assertEqual(len(gdct_iptv.catalogue([channel])), 2)
        with self.assertRaises(gdct_iptv.IptvUpstreamError):
            gdct_iptv.parse_channels(BODY.replace("'ChannelCount','1'", "'ChannelCount','2'"))

    async def test_external_request_and_redirect_are_blocked(self):
        attempted = []

        def transport(request):
            attempted.append(request.url.host)
            return httpx.Response(302, headers={'Location': 'https://external.example.test/epg.xml'})

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=True) as client:
            with self.assertRaises(gdct_iptv.IptvUpstreamError):
                await gdct_iptv._get(client, 'https://external.example.test/epg.xml', '节目表')
            with self.assertRaises(gdct_iptv.IptvUpstreamError):
                await gdct_iptv._get(client, 'http://183.59.160.38:8082/epg.xml', '节目表')
            self.assertEqual(attempted, [])
            with self.assertRaisesRegex(gdct_iptv.IptvUpstreamError, '302'):
                await gdct_iptv._get(client, gdct_iptv.EDS, '平台发现')
            self.assertEqual(attempted, ['eds.iptv.gd.cn'])

    async def test_hour_floor_and_distribution(self):
        for interval in (0, .5, 1.5):
            with self.assertRaises(ValidationError):
                IptvOptions(interval_hours=interval)
        options = IptvOptions(domain='http://iptv.example.test', interval_hours=1, fcc='192.0.2.20:8027')
        self.assertEqual(distribution_url(options, '239.77.0.86:5146', 'a&b'),
                         'http://iptv.example.test:32051/udp/239.77.0.86:5146?fcc=192.0.2.20:8027&r2h-token=a%26b')

    async def test_rtsp_forward_reuses_distribution_preserving_signed_query(self):
        self.assertFalse(IptvOptions().address_transform)
        with self.assertRaises(ValidationError):
            IptvOptions(rtsp_forward=True)
        options = IptvOptions(domain='https://iptv.example.test', port=12345, fcc='192.0.2.20:8027', rtsp_forward=True)
        upstream = ('rtsp://183.59.160.198/PLTV/test?rrsip=125.88.70.140,rrsip=125.88.104.40&icpid='
                    '&accountinfo=%7E%7EV2.0%7Ea%2Bb&playseek={utc:YmdHMS}-{utcend:YmdHMS}'
                    '&fcc=skip&fcc-type=huawei&r2h-ifname=br-lan&r2h-token=old')
        self.assertEqual(
            rtsp_distribution_url(options, upstream, 'a&b'),
            ('https://iptv.example.test:12345/rtsp/183.59.160.198:554/PLTV/test?rrsip=125.88.70.140,rrsip=125.88.104.40&icpid='
             '&accountinfo=%7E%7EV2.0%7Ea%2Bb&playseek={utc:YmdHMS}-{utcend:YmdHMS}&r2h-token=a%26b'),
        )


async def mark_detected(session):
    for source in (await session.scalars(select(LiveSource).join(IptvLiveLine))).all():
        source.is_alive = True
        source.last_check_kind = "direct"
    await session.flush()
    await recompute_live_status(session)


class IptvLiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_multicast_and_rtsp_share_the_master_name_and_group(self):
        engine = create_async_engine('sqlite+aiosqlite://')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        options = IptvOptions(domain='http://iptv.example.test', multicast_enabled=True, rtsp_enabled=True)
        lines = [
            {'kind': 'multicast', 'key': 'mc:op:1:0', 'name': 'CCTV -1综合高清', 'address': '239.77.0.86:5146', 'epg_id': '1'},
            {'kind': 'rtsp', 'key': 'rtsp:1', 'name': 'CCTV -1综合高清', 'address': 'rtsp://example.test/old', 'epg_id': '1'},
        ]
        async with sessions() as session:
            await sync_live(session, options, '', lines, 1)
            await session.commit()
            channels = (await session.scalars(select(LiveChannel).order_by(LiveChannel.id))).all()
            group = LiveGroup(name='央视频道')
            session.add(group)
            await session.flush()
            await patch_channel(channels[0].id, LiveChannelPatch(name='我的综合频道', group_id=group.id), session=session)

            lines[1]['address'] = 'rtsp://example.test/new'
            options.multicast_group = group.name
            options.rtsp_group = group.name
            await sync_live(session, options, '', lines, 1)
            await session.commit()
            updated = (await session.scalars(select(LiveChannel))).all()
            self.assertEqual({(item.name, item.group_id) for item in updated}, {('我的综合频道', group.id)})
            self.assertEqual(len(set((await session.scalars(select(LiveChannelBinding.channel_id))).all())), 1)
            self.assertEqual((await session.scalars(select(Channel.name))).all(), ['我的综合频道'])

    async def test_upgrade_removes_only_legacy_supplement_records(self):
        engine = create_async_engine('sqlite+aiosqlite://')
        self.addAsyncCleanup(engine.dispose)

        @event.listens_for(engine.sync_engine, 'connect')
        def fk(connection, record):
            connection.execute('PRAGMA foreign_keys=ON')

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        options = IptvOptions(domain='http://iptv.example.test', multicast_enabled=True)
        start = datetime(2026, 12, 25, tzinfo=timezone.utc)
        stop = start + timedelta(hours=1)
        operator = {'kind': 'multicast', 'key': 'mc:op:1:0', 'name': '内部频道', 'address': '239.77.0.86:5146', 'epg_id': '1'}
        supplement = {'kind': 'multicast', 'key': 'mc:verified:legacy:0', 'name': '旧补充频道', 'address': '239.77.0.99:5146',
                      'guide_name': '旧补充频道', 'epg_id': 'public-1'}

        async with sessions() as session:
            source = Source(id=1, key=IPTV_SOURCE_KEY, name='广东电信 IPTV 采集', kind='iptv', provider='gdct_iptv')
            unrelated = Source(id=2, key='unrelated', name='用户自行添加', provider='xmltv')
            channel = Channel(id=1, key='mixed', name='已有频道', xmltv_id='mixed')
            old_only = Channel(id=2, key='old', name='旧补充频道', xmltv_id='custom_1_public-1')
            session.add_all([source, unrelated, channel, old_only])
            await session.flush()
            session.add_all([
                ChannelSource(channel_id=1, source_id=1, source_channel_id='1', source_channel_name='内部频道'),
                ChannelSource(channel_id=1, source_id=1, source_channel_id='public-mix', source_channel_name='混合频道'),
                ChannelSource(channel_id=2, source_id=1, source_channel_id='public-1', source_channel_name='旧补充频道'),
                Program(channel_id=1, source_id=1, priority=200, title='专网节目', start_time=start, end_time=stop),
                Program(channel_id=1, source_id=1, priority=200, title='混合频道的旧公开节目', start_time=stop, end_time=stop+timedelta(hours=1)),
                Program(channel_id=2, source_id=1, priority=200, title='旧公开节目', start_time=start, end_time=stop),
                Program(channel_id=1, source_id=2, priority=100, title='其他节目源节目', start_time=start-timedelta(hours=1), end_time=start),
                Setting(key=SNAPSHOT_KEY, value={'lines': [operator, supplement], 'counts': {'multicast': 2, 'rtsp': 0}}),
                Setting(key=GUIDE_KEY, value=[{'source_channel_id': '1', 'title': '专网节目', 'start_time': start.isoformat(), 'end_time': stop.isoformat()},
                                              {'source_channel_id': 'public-1', 'title': '旧公开节目', 'start_time': start.isoformat(), 'end_time': stop.isoformat()}]),
            ])
            await sync_live(session, options, '', [operator, supplement], 1)
            await session.commit()

        async with sessions() as session:
            await remove_legacy_supplements(session)
            await session.commit()
            self.assertEqual(set((await session.scalars(select(Program.title))).all()), {'专网节目', '其他节目源节目'})
            self.assertEqual((await session.scalars(select(IptvLiveLine.key))).all(), ['mc:op:1:0'])
            self.assertEqual((await session.scalars(select(ChannelSource.source_channel_id))).all(), ['1'])
            self.assertEqual((await session.get(Setting, SNAPSHOT_KEY)).value['counts']['multicast'], 1)
            self.assertEqual(len((await session.get(Setting, GUIDE_KEY)).value), 1)

    async def test_custom_names_survive_multicast_readdress_and_rtsp_refresh(self):
        engine = create_async_engine('sqlite+aiosqlite://')
        self.addAsyncCleanup(engine.dispose)

        @event.listens_for(engine.sync_engine, 'connect')
        def fk(connection, record):
            connection.execute('PRAGMA foreign_keys=ON')

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        options = IptvOptions(domain='http://iptv.example.test', multicast_enabled=True, rtsp_enabled=True)

        def lines(group, token):
            rows = gdct_iptv.catalogue([gdct_iptv.IptvChannel('514', '广东卫视', [group], f'rtsp://example.test/live?accountinfo={token}')])
            return [row for row in rows if row['key'] in {'mc:op:514:0', 'rtsp:514'}]

        async with sessions() as session:
            await sync_live(session, options, '', lines('239.77.0.86:5146', 'old'), 1)
            await session.commit()
            first = await session.scalar(select(LiveChannel.id).order_by(LiveChannel.id).limit(1))
            await patch_channel(first, LiveChannelPatch(name='自定义卫视'), session=session)
            await sync_live(session, options, '', lines('239.77.0.87:5146', 'new'), 1)
            await session.commit()
            self.assertEqual(set((await session.scalars(select(LiveChannel.name))).all()), {'自定义卫视'})
            await mark_detected(session)
            content = await build_m3u(session, base_url='http://epg.example.test')
            self.assertIn('自定义卫视\nudp://239.77.0.87:5146', content)
            self.assertIn('自定义卫视\nrtsp://example.test/live?accountinfo=new', content)
            await sync_live(session, IptvOptions(), '', lines('239.77.0.87:5146', 'new'), 1)
            await session.commit()
            await sync_live(session, options, '', lines('239.77.0.88:5146', 'final'), 1)
            await session.commit()
            self.assertEqual(set((await session.scalars(select(LiveChannel.name))).all()), {'自定义卫视'})

    async def test_refresh_reuses_source_and_separation_preserves_manual_channel(self):
        engine = create_async_engine('sqlite+aiosqlite://')
        self.addAsyncCleanup(engine.dispose)

        @event.listens_for(engine.sync_engine, 'connect')
        def fk(connection, record):
            connection.execute('PRAGMA foreign_keys=ON')

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        line = {'kind': 'rtsp', 'key': 'rtsp:1', 'name': '广东卫视', 'epg_id': '1',
                'address': 'rtsp://example.test/live?accountinfo=old',
                'catchup': 'rtsp://example.test/shift?playseek={utc:YmdHMS}-{utcend:YmdHMS}'}
        async with sessions() as session:
            group = LiveGroup(name='手工分组')
            separate = LiveGroup(name='独立单播')
            session.add(separate)
            channel = LiveChannel(name='广东卫视', group=group, sources=[LiveSource(url='https://example.test/manual', is_alive=True)])
            session.add(channel)
            await session.commit()
            manual_id = channel.id
            await sync_live(session, IptvOptions(rtsp_enabled=True, rtsp_group=group.name), '', [line], 1)
            await session.commit()
            first = await session.scalar(select(IptvLiveLine))
            source_id = first.live_source_id
            self.assertEqual((await session.get(LiveSource, source_id)).channel_id, manual_id)
            line['address'] = 'rtsp://example.test/live?accountinfo=new'
            await sync_live(session, IptvOptions(rtsp_enabled=True, rtsp_group='独立单播'), '', [line], 1)
            await session.commit()
            new_source = await session.get(LiveSource, source_id)
            self.assertNotEqual(new_source.channel_id, manual_id)
            self.assertEqual((await session.get(LiveChannel, new_source.channel_id)).group_id, separate.id)
            self.assertEqual(new_source.url, line['address'])
            self.assertIsNone(new_source.is_alive)
            await mark_detected(session)
            content = await build_m3u(session, base_url='http://epg.example.test')
            self.assertIn('group-title="独立单播" catchup="default"', content)
            self.assertNotIn('accountinfo=old', content)
            await patch_channel(new_source.channel_id, LiveChannelPatch(name='自定义名字'), session=session)
            forwarding = IptvOptions(domain='http://iptv.example.test', fcc='192.0.2.20:8027',
                                     rtsp_enabled=True, rtsp_forward=True, rtsp_group='独立单播')
            await sync_live(session, forwarding, 'relay', [line], 1)
            await session.commit()
            await mark_detected(session)
            content = await build_m3u(session, base_url='http://epg.example.test')
            self.assertIn('catchup-source="http://iptv.example.test:32051/rtsp/example.test:554/shift?playseek={utc:YmdHMS}-{utcend:YmdHMS}&r2h-token=relay"', content)
            self.assertIn('自定义名字\nhttp://iptv.example.test:32051/rtsp/example.test:554/live?accountinfo=new&r2h-token=relay', content)
            self.assertNotIn('fcc=', content)
            self.assertEqual((await session.scalar(select(IptvLiveLine))).live_source_id, source_id)
            forwarding.address_transform = False
            await sync_live(session, forwarding, 'relay', [line], 1)
            await session.commit()
            await mark_detected(session)
            content = await build_m3u(session, base_url='http://epg.example.test')
            self.assertIn('自定义名字\nrtsp://example.test/live?accountinfo=new', content)
            self.assertIn('catchup-source="rtsp://', content)
            await sync_live(session, IptvOptions(), '', [line], 1)
            await session.commit()
            self.assertEqual([row.url for row in (await session.scalars(select(LiveSource))).all()], ['https://example.test/manual'])
            self.assertEqual({row.name for row in (await session.scalars(select(LiveGroup))).all()}, {'手工分组', '独立单播'})



class IptvChannelLibraryTests(unittest.IsolatedAsyncioTestCase):
    async def test_sync_settings_are_independent_and_catalogue_hides_stream_urls(self):
        engine = create_async_engine("sqlite+aiosqlite://")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        connection_form = {
            "account": "fixture-user", "password": "fixture-password", "mac": "00:11:22:33:44:55",
            "domain": "http://relay.example.test", "interval_hours": 8,
        }
        lines = [
            {"kind": "rtsp", "key": "rtsp:12", "epg_id": "12", "name": "示例频道",
             "address": "rtsp://fixture.example.test/live?accountinfo=private-fixture"},
            {"kind": "multicast", "key": "mc:op:12:0", "epg_id": "12", "name": "示例频道",
             "address": "239.1.1.1:1234"},
        ]

        async with sessions() as session:
            await save_configuration(connection_form, session=session)
            session.add(Setting(key=SNAPSHOT_KEY, value={"channels": 1, "lines": lines}))
            await session.commit()
            updated = await update_channel_options(
                IptvChannelOptions(rtsp_enabled=True, rtsp_group="测试单播", include_epg=True), session=session,
            )
            self.assertTrue(updated["options"]["rtsp_enabled"])
            self.assertTrue(updated["options"]["include_epg"])
            self.assertEqual(updated["options"]["interval_hours"], 8)
            self.assertTrue(updated["password_configured"])

            result = await channel_catalogue(session=session)
            channel = await session.scalar(select(LiveChannel))
            self.assertEqual(result, {"items": [{
                "id": "12", "name": "示例频道", "multicast": 1, "rtsp": 1,
                "live_channels": [{"id": channel.id, "name": channel.name}],
            }]})

            without_secret = {**connection_form, "password": None, "interval_hours": 12}
            saved = await save_configuration(without_secret, session=session)
            self.assertEqual(saved["options"]["interval_hours"], 12)
            self.assertTrue(saved["options"]["rtsp_enabled"])
            self.assertEqual(saved["options"]["rtsp_group"], "测试单播")
            self.assertTrue(saved["options"]["include_epg"])
            self.assertTrue(saved["password_configured"])

    async def test_master_switch_controls_queued_iptv_tasks_and_keeps_their_title(self):
        engine = create_async_engine("sqlite+aiosqlite://")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        runner = AsyncMock()
        manager = TaskManager(runner)
        async with sessions() as session:
            from app.services.iptv_collection import IPTV_ENABLED_SETTING, IPTV_PROVIDER, IPTV_TASK_TITLE, iptv_collection_enabled

            self.assertFalse(await iptv_collection_enabled(session))
            source = Source(key=IPTV_SOURCE_KEY, kind="iptv", provider=IPTV_PROVIDER, name=IPTV_TASK_TITLE, enabled=True)
            session.add(source)
            await session.commit()
            self.assertTrue(await iptv_collection_enabled(session))
            setting = Setting(key=IPTV_ENABLED_SETTING, value=False)
            session.add(setting)
            await session.commit()

            with patch("app.services.tasks.SessionLocal", sessions):
                with self.assertRaisesRegex(ValueError, "IPTV 采集已在系统设置中关闭"):
                    await manager.enqueue_source(source.id)
                setting.value = True
                await session.commit()
                task_id, reused = await manager.enqueue_source(source.id)
                self.assertFalse(reused)
                task = await session.get(Task, task_id)
                self.assertEqual((task_dict(task)["type"], task.source_name), ("iptv_collect", IPTV_TASK_TITLE))
                legacy = Task(type="collect", source_name=IPTV_TASK_TITLE)
                self.assertEqual(task_dict(legacy)["type"], "iptv_collect")

                setting.value = False
                await session.commit()
                await manager._process(task_id)
                await session.refresh(task)
                self.assertEqual(task.status, "skipped")
                self.assertIn("采集已关闭", task.error)
                log = await session.scalar(select(TaskLog).where(TaskLog.task_id == task_id))
                self.assertIn("未执行", log.message)
                runner.run_source.assert_not_awaited()

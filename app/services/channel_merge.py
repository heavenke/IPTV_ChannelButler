from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select, text, update

from ..channel_names import ChannelIdentity, channel_identity

from ..database import SessionLocal
from ..models import Channel, ChannelGroupMembership, ChannelSource, Program, Source


@dataclass
class MergePlan:
    channels_before: int
    groups: list[tuple[int, list[int]]]
    programs_before: int

    @property
    def channels_after(self) -> int:
        return self.channels_before - sum(len(duplicates) for _, duplicates in self.groups)


@dataclass
class ChannelMeta:
    channel: Channel
    identity: ChannelIdentity
    kinds: set[str]
    min_priority: int
    program_count: int


async def plan_merge(session) -> MergePlan:
    live_channel_ids = select(ChannelGroupMembership.channel_id)
    channels = (
        await session.execute(select(Channel).where(Channel.id.not_in(live_channel_ids)).order_by(Channel.id))
    ).scalars().all()
    mapping_rows = (
        await session.execute(
            select(ChannelSource.channel_id, Source.kind, Source.merge_priority)
            .join(Source, Source.id == ChannelSource.source_id)
        )
    ).all()
    program_counts = {
        channel_id: int(count)
        for channel_id, count in (
            await session.execute(
                select(Program.channel_id, func.count(Program.id)).group_by(Program.channel_id)
            )
        ).all()
    }
    kinds_by_channel: dict[int, set[str]] = defaultdict(set)
    priorities_by_channel: dict[int, list[int]] = defaultdict(list)
    for channel_id, kind, priority in mapping_rows:
        kinds_by_channel[channel_id].add(kind)
        priorities_by_channel[channel_id].append(int(priority))

    metas: dict[int, ChannelMeta] = {}
    exact_groups: dict[str, list[int]] = defaultdict(list)
    for channel in channels:
        identity = channel_identity(channel.name, channel.group_name)
        meta = ChannelMeta(
            channel=channel,
            identity=identity,
            kinds=kinds_by_channel.get(channel.id, set()),
            min_priority=min(priorities_by_channel.get(channel.id, [999])),
            program_count=program_counts.get(channel.id, 0),
        )
        metas[channel.id] = meta
        exact_groups[identity.key].append(channel.id)

    region_groups_by_base: dict[str, set[str]] = defaultdict(set)
    for key, ids in exact_groups.items():
        identity = metas[ids[0]].identity
        if identity.region:
            region_groups_by_base[identity.base].add(key)

    # Some public feeds omit the province/city prefix (for example
    # "三佳购物" while the official Hebei source calls it "三佳购物" under the
    # Hebei group).  Merge such custom-only groups only when the base name has
    # exactly one regional match and is specific enough to be safe.
    final_groups: dict[str, list[int]] = defaultdict(list)
    for key, ids in exact_groups.items():
        members = [metas[channel_id] for channel_id in ids]
        identity = members[0].identity
        target = key
        if (
            key.startswith("g:")
            and len(identity.base) >= 4
            and members
            and all(meta.kinds == {"custom"} for meta in members)
        ):
            candidates = region_groups_by_base.get(identity.base, set())
            if len(candidates) == 1:
                target = next(iter(candidates))
        final_groups[target].extend(ids)

    def rank(channel_id: int) -> tuple:
        meta = metas[channel_id]
        return (
            0 if meta.channel.is_shared else 1,
            meta.min_priority,
            -meta.program_count,
            channel_id,
        )

    groups: list[tuple[int, list[int]]] = []
    for ids in final_groups.values():
        if len(ids) < 2:
            continue
        canonical_id = min(ids, key=rank)
        duplicates = [channel_id for channel_id in ids if channel_id != canonical_id]
        groups.append((canonical_id, duplicates))
    groups.sort(key=lambda item: item[0])
    return MergePlan(
        channels_before=len(channels),
        groups=groups,
        programs_before=sum(program_counts.values()),
    )


async def _merge_programs_postgres(session, canonical_id: int, duplicate_id: int) -> tuple[int, int, int]:
    moved_result = await session.execute(
        text(
            """
            UPDATE programs AS p
            SET channel_id = :canonical
            WHERE p.channel_id = :duplicate
              AND NOT EXISTS (
                  SELECT 1 FROM programs AS q
                  WHERE q.channel_id = :canonical
                    AND q.start_time = p.start_time
              )
            """
        ),
        {"canonical": canonical_id, "duplicate": duplicate_id},
    )
    updated_result = await session.execute(
        text(
            """
            UPDATE programs AS q
            SET source_id = p.source_id,
                priority = p.priority,
                title = p.title,
                description = p.description,
                end_time = p.end_time,
                updated_at = now()
            FROM programs AS p
            WHERE p.channel_id = :duplicate
              AND q.channel_id = :canonical
              AND q.start_time = p.start_time
              AND p.priority < q.priority
            """
        ),
        {"canonical": canonical_id, "duplicate": duplicate_id},
    )
    deleted_result = await session.execute(
        text("DELETE FROM programs WHERE channel_id = :duplicate"),
        {"duplicate": duplicate_id},
    )
    return (
        int(moved_result.rowcount or 0),
        int(updated_result.rowcount or 0),
        int(deleted_result.rowcount or 0),
    )


async def _merge_programs_orm(session, canonical_id: int, duplicate_id: int) -> tuple[int, int, int]:
    duplicate_programs = (
        await session.execute(select(Program).where(Program.channel_id == duplicate_id))
    ).scalars().all()
    canonical_programs = (
        await session.execute(select(Program).where(Program.channel_id == canonical_id))
    ).scalars().all()
    by_start = {program.start_time: program for program in canonical_programs}
    moved = updated = deleted = 0
    for program in duplicate_programs:
        existing = by_start.get(program.start_time)
        if existing is None:
            program.channel_id = canonical_id
            by_start[program.start_time] = program
            moved += 1
        elif program.priority < existing.priority:
            existing.source_id = program.source_id
            existing.priority = program.priority
            existing.title = program.title
            existing.description = program.description
            existing.end_time = program.end_time
            await session.delete(program)
            updated += 1
            deleted += 1
        else:
            await session.delete(program)
            deleted += 1
    await session.flush()
    return moved, updated, deleted


async def merge_channel_programs(session, canonical_id: int, duplicate_id: int) -> tuple[int, int, int]:
    merge = _merge_programs_postgres if session.get_bind().dialect.name == "postgresql" else _merge_programs_orm
    return await merge(session, canonical_id, duplicate_id)


async def merge_channel_duplicates(dry_run: bool = False) -> dict:
    async with SessionLocal() as planning_session:
        plan = await plan_merge(planning_session)

    if dry_run:
        return {
            "dry_run": True,
            "channels_before": plan.channels_before,
            "channels_after": plan.channels_after,
            "programs_before": plan.programs_before,
            "groups": [
                {
                    "canonical_id": canonical_id,
                    "duplicate_ids": duplicate_ids,
                }
                for canonical_id, duplicate_ids in plan.groups
            ],
        }

    moved = updated = deleted = 0
    for canonical_id, duplicate_ids in plan.groups:
        async with SessionLocal() as session:
            canonical = await session.get(Channel, canonical_id)
            if canonical is None or await session.get(ChannelGroupMembership, canonical_id) is not None:
                continue
            for duplicate_id in duplicate_ids:
                duplicate = await session.get(Channel, duplicate_id)
                if duplicate is None or await session.get(ChannelGroupMembership, duplicate_id) is not None:
                    continue
                m, u, d = await merge_channel_programs(session, canonical_id, duplicate_id)
                moved += m
                updated += u
                deleted += d
                await session.execute(
                    update(ChannelSource)
                    .where(ChannelSource.channel_id == duplicate_id)
                    .values(channel_id=canonical_id)
                )
                canonical.is_shared = bool(canonical.is_shared or duplicate.is_shared)
                await session.delete(duplicate)
            await session.commit()

    async with SessionLocal() as session:
        channels_after = int(
            (await session.execute(select(func.count(Channel.id)).where(
                Channel.id.not_in(select(ChannelGroupMembership.channel_id))
            ))).scalar_one()
        )
        programs_after = int(
            (await session.execute(select(func.count(Program.id)))).scalar_one()
        )
    return {
        "dry_run": False,
        "channels_before": plan.channels_before,
        "channels_after": channels_after,
        "programs_before": plan.programs_before,
        "programs_after": programs_after,
        "programs_moved": moved,
        "programs_updated_from_duplicate": updated,
        "programs_deleted": deleted,
        "groups_merged": len(plan.groups),
    }

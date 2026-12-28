from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from ..channel_names import channel_identity
from ..models import Channel


class ChannelMatchIndex:
    """In-memory index of existing channels keyed by smart identity."""

    def __init__(self, channels: Iterable[Channel], aliases: Iterable[tuple[str, int]] = ()) -> None:
        self.channels = list(channels)
        self.by_key: dict[str, list[Channel]] = defaultdict(list)
        self.regional_by_base: dict[str, list[Channel]] = defaultdict(list)
        self.keys: set[str] = set()
        by_id = {channel.id: channel for channel in self.channels}
        self.aliases = {key: by_id[channel_id] for key, channel_id in aliases if channel_id in by_id}
        for channel in self.channels:
            self.add(channel)

    def add(self, channel: Channel) -> None:
        self.keys.add(channel.key)
        identity = channel_identity(channel.name, channel.group_name)
        self.by_key[identity.key].append(channel)
        if identity.region:
            self.regional_by_base[identity.base].append(channel)

    @staticmethod
    def _pick(candidates: list[Channel]) -> Channel:
        # Before the one-off consolidation migration there may still be
        # duplicates. Prefer the seeded/shared channel and then the oldest row.
        return sorted(candidates, key=lambda item: (0 if item.is_shared else 1, item.id))[0]

    def match(
        self,
        name: str,
        group_name: str | None,
        allow_base_fallback: bool,
    ) -> Channel | None:
        identity = channel_identity(name, group_name)
        candidates = self.by_key.get(identity.key)
        if candidates:
            return self._pick(candidates)
        if previous := self.aliases.get(identity.key):
            return previous
        if allow_base_fallback and identity.region is None and len(identity.base) >= 4:
            regional = self.regional_by_base.get(identity.base, [])
            if len({channel.id for channel in regional}) == 1:
                return regional[0]
        return None

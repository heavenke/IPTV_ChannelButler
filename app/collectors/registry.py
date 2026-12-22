from __future__ import annotations

from .custom_collectors import CUSTOM_COLLECTORS
from .official_collectors import OFFICIAL_COLLECTORS


COLLECTORS = {**OFFICIAL_COLLECTORS, **CUSTOM_COLLECTORS}


def get_collector(provider: str):
    collector_class = COLLECTORS.get(provider)
    if collector_class is None:
        raise ValueError(f"未知采集适配器：{provider}")
    return collector_class()

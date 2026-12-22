"""Derived smart groups for the channel library.

Smart groups are computed from the canonical channel name (and, where useful,
the raw source group name).  They are deliberately *derived* metadata: a
channel such as ``河北卫视`` belongs to both ``卫视`` and ``河北`` while the
channel and program rows remain a single record.  This is what keeps province
grouping and satellite grouping on the same source data.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re

from opencc import OpenCC

from .channel_names import REGIONS, _basic, _cleanup, channel_group_region


_opencc = OpenCC("t2s")


# The top-level group types requested by the product UI.  ``province`` and
# ``city`` are containers; their concrete groups are the children.
TOP_GROUPS: tuple[tuple[str, str, str], ...] = (
    ("cctv", "央视", "cctv"),
    ("satellite", "卫视", "satellite"),
    ("province", "省份", "province"),
    ("city", "城市", "city"),
    ("hongkong", "中国香港", "region"),
    ("macau", "中国澳门", "region"),
    ("taiwan", "中国台湾", "region"),
    ("overseas", "海外", "region"),
    ("other", "其它", "other"),
)


PROVINCES: tuple[str, ...] = (
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "上海", "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南",
    "湖北", "湖南", "广东", "广西", "海南", "重庆", "四川", "贵州",
    "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆",
)
PROVINCE_SET = set(PROVINCES)
PROVINCE_ORDER = {name: index for index, name in enumerate(PROVINCES)}

_TAIWAN_PLACES = {
    "台湾", "台北", "新北", "桃园", "台中", "台南", "高雄", "基隆",
    "新竹", "嘉义",
}
_SPECIAL_PLACES = {"香港", "澳门", "台湾"}


@dataclass(frozen=True)
class SmartGroup:
    id: str
    name: str
    type: str


_CCTV = SmartGroup("cctv", "央视", "cctv")
_SATELLITE = SmartGroup("satellite", "卫视", "satellite")
_HONGKONG = SmartGroup("hongkong", "中国香港", "region")
_MACAU = SmartGroup("macau", "中国澳门", "region")
_TAIWAN = SmartGroup("taiwan", "中国台湾", "region")
_OVERSEAS = SmartGroup("overseas", "海外", "region")
_OTHER = SmartGroup("other", "其它", "other")


# A province's satellite belongs to both the satellite group and the province
# group.  The map below only contains satellite channels from the mainland;
# Hong Kong, Macao, Taiwan and overseas satellite channels are classified by
# the region rules below instead.
_SATELLITE_REGION_PAIRS: tuple[tuple[str, str], ...] = (
    ("北京卫视", "北京"), ("天津卫视", "天津"), ("河北卫视", "河北"),
    ("山西卫视", "山西"), ("内蒙古卫视", "内蒙古"), ("辽宁卫视", "辽宁"),
    ("吉林卫视", "吉林"), ("黑龙江卫视", "黑龙江"), ("上海东方卫视", "上海"),
    ("东方卫视", "上海"), ("江苏卫视", "江苏"), ("浙江卫视", "浙江"),
    ("安徽卫视", "安徽"), ("东南卫视", "福建"), ("海峡卫视", "福建"),
    ("江西卫视", "江西"), ("山东卫视", "山东"), ("河南卫视", "河南"),
    ("湖北卫视", "湖北"), ("湖南卫视", "湖南"), ("广东卫视", "广东"),
    ("广西卫视", "广西"), ("海南卫视", "海南"), ("旅游卫视", "海南"),
    ("重庆卫视", "重庆"), ("四川卫视", "四川"), ("贵州卫视", "贵州"),
    ("云南卫视", "云南"), ("西藏卫视", "西藏"), ("陕西卫视", "陕西"),
    ("甘肃卫视", "甘肃"), ("青海卫视", "青海"), ("宁夏卫视", "宁夏"),
    ("新疆卫视", "新疆"), ("兵团卫视", "新疆"), ("延边卫视", "延边"),
    ("吉林延边卫视", "延边"), ("深圳卫视", "深圳"), ("厦门卫视", "厦门"),
    ("三沙卫视", "三沙"), ("康巴卫视", "四川"), ("安多卫视", "青海"),
    ("农林卫视", "陕西"), ("黄河卫视", "山西"), ("蒙语卫视", "内蒙古"),
    ("藏语卫视", "西藏"), ("大湾区卫视", "广东"),
    ("澜湄国际卫视", "云南"), ("云南澜湄国际卫视", "云南"),
)
_SATELLITE_REGIONS = sorted(_SATELLITE_REGION_PAIRS, key=lambda pair: len(pair[0]), reverse=True)


# Channels that do not carry their province/city prefix in the name.  Only
# include well-known names here; anything uncertain falls through to 其它.
_KNOWN_REGION = {
    # Shanghai Media Group / SiTV
    "东方影视": "上海", "第一财经": "上海", "五星体育": "上海", "哈哈炫动": "上海",
    "劲爆体育": "上海", "七彩戏剧": "上海", "新视觉": "上海", "法治天地": "上海",
    "金色学堂": "上海", "游戏风云": "上海", "动漫秀场": "上海", "生活时尚": "上海",
    "东方财经": "上海", "爱看导视": "上海", "都市剧场": "上海", "魅力时尚": "上海",
    "乐游": "上海", "求索": "上海", "求索纪录": "上海", "求索动物": "上海", "求索生活": "上海",
    "求索科学": "上海", "求索4k": "上海", "淘baby": "上海", "淘剧场": "上海",
    "淘娱乐": "上海", "淘电影": "上海",
    # Hunan / Jiangsu / Beijing / Guangdong / Shenzhen / Sichuan
    "金鹰纪实": "湖南", "金鹰卡通": "湖南", "快乐垂钓": "湖南",
    "优漫卡通": "江苏", "早期教育": "江苏",
    "卡酷动画": "北京", "卡酷少儿": "北京",
    "南方购物": "广东", "南方购物精选": "广东", "经济科教": "广东",
    "宜和购物": "深圳",
    "峨眉电影": "四川",
    "西湖明珠": "杭州",
}


_CCTV_NAMES = ("cctv", "中央电视台", "中央广播电视总台", "中国中央电视台", "央视")
_CGTN_NAMES = ("cgtn", "中国环球电视网")
_CETV_NAMES = ("cetv", "中国教育")
_KNOWN_CCTV = {
    "风云足球", "老故事", "爱电影", "发现之旅", "证券资讯", "中国电影",
}

_TAIWAN_PATTERNS = (
    "台湾", "taiwan", "tvbs", "cti", "ettv", "setinews", "ftv", "ttv", "ctv", "cts",
    "pts", "民视", "中视", "华视", "台视", "三立", "东森", "八大", "纬来", "靖天",
    "龙华", "爱尔达", "公视", "客家电视", "hakkattv", "原住民族", "大爱电视",
    "大爱二台", "人间卫视", "中天", "非凡",
    "寰宇", "博斯", "智林", "hami", "litv", "mnews", "momo", "采昌", "影迷数位",
    "国会频道", "镜电视", "好消息", "goodtv", "hakka", "catchplay", "kmtv",
    "cnex", "视纳华仁", "金光布袋戏", "麦卡贝", "滚动力", "湾声", "亚洲旅游台",
    "focus", "nice", "新唐人亚太", "古典音乐台", "空中英语", "amc电影台",
    "eltv", "sbn", "猪哥亮", "getwin", "时尚运动", "车迷", "fun探索", "靖洋",
    "第1商业", "smart知识", "黄金八点档", "女神恋爱", "电影原声", "华艺", "国会",
    "宠物", "经典电影台", "经典卡通台", "精选动漫台",
)

_HK_PATTERNS = (
    "香港", "凤凰", "tvb", "无线", "翡翠", "明珠", "亚视", "有线", "开电视",
    "hoy", "viu", "now", "rthk", "mytv", "hks", "super", "newtv", "天映", "美亚",
    "huaheedai", "phoenix", "celestial", "互动赛马", "亚洲剧台", "moov",
    "千禧经典", "华语剧", "黄金华剧", "娱乐新闻台", "粤语片", "戏曲台",
)

_MACAU_PATTERNS = (
    "澳门", "澳视", "macau", "tdm", "澳广视",
)

_OVERSEAS_PATTERNS = (
    # Global news and documentary
    "bbc", "cnn", "cnbc", "bloomberg", "skynews", "sky news", "foxnews", "fox news",
    "dwenglish", "france24", "france 24", "euronews", "aljazeera", "al jazeera",
    "nhk", "kbs", "arirang", "mbc", "sbs", "jtbc", "tvn", "cna", "abc", "cbc",
    "discovery", "dmax", "tlc", "hgtv", "history", "foodnetwork", "food network",
    "travelchannel", "travel channel", "lifetime", "warnertv", "warner tv", "hbo",
    "cinemax", "axn", "cartoonnetwork", "cartoon network", "cartoontwtk", "cartoon ntwk",
    "nickelodeon", "nickjr", "nick jr", "nick", "disney", "dreamworks", "cbeebies",
    "blippi", "moonbug", "lovenature", "love nature", "outtv", "fashiontv", "fashion tv",
    "trace", "rialto", "globaltrekker", "global trekker", "petclub", "pet club",
    "docsville", "seava", "zoomo", "motorvision", "cinemaworld", "cinema world",
    "tutortv", "tutor tv", "ceria", "afn", "hits", "arena", "sukan", "astr", "astro",
    "hub", "showcase", "beIN".lower(), "premiersports", "premier sports", "cricbuzz",
    "nbatv", "nba tv", "eurosport", "europort", "euro sport", "fifa", "golfchannel",
    "golf channel", "wsport", "w-sport", "tgjunior", "tg junior", "kartoon",
    "cinemaworld", "cinema world", "fashiontv", "fashion tv",
    # Language/region broadcasters and services
    "france", "dw", "nhk", "kbs", "sbs", "mbc", "jtbc", "tvn", "arirang",
    "央视", "中国环球电视网", "aljazeera", "半岛", "半島", "欧洲电影", "欧洲",
    "欧洲电影", "美国", "英国", "法国", "德国", "日本", "韩国", "印度", "马来西亚",
    "新加坡", "泰国", "越南", "菲律宾", "印尼", "澳大利亚", "澳洲", "俄罗斯",
    "西班牙", "葡萄牙", "意大利", "加拿大", "新西兰", "巴西", "阿根廷", "墨西哥",
    "中东", "非洲", "阿拉伯", "以色列", "土耳其", "希腊", "荷兰", "比利时", "瑞士",
    "奥地利", "北欧", "波兰", "捷克", "匈牙利", "罗马尼亚", "乌克兰", "南非", "埃及",
    "沙特", "阿联酋", "卡塔尔", "伊朗", "巴基斯坦", "孟加拉", "斯里兰卡", "尼泊尔",
    "缅甸", "柬埔寨", "老挝", "朝鲜",
    # Asian services / specific foreign brands
    "tv5monde", "tv5", "mezzo", "classica", "al jazeera", "abc australia",
    "gma", "tfc", "sony", "zee", "star", "colors", "mtv", "sun tv", "sun music",
    "adithya", "sun news", "sun life", "sony vizha", "star vijay", "colors tamil",
    "zee tamil", "thangathirai", "tv okey", "tvalhijrah", "tv alhijrah", "tv1",
    "tv2", "tv3", "tvs", "oktolidays", "filem mantap", "drama hebat", "vijay takkar",
    "suria", "vasantham", "channel 5", "channel 8", "channel u", "live1", "live2",
    "live5", "masterchef", "deal or no deal", "fear factor", "river monsters",
    "kplus", "boo", "qj", "aec", "aod", "ccm", "cinemax", "tv1", "tv2", "tv3",
    "tv5monde", "tv5", "tv okey", "tv alhijrah", "stadium astro", "arena bola",
    "sukan", "hubpremier", "hub premier", "hub sports", "hub vv", "hub drama",
    "hub vv drama", "hub sports", "hub premier", "bbc lifestyle", "bbc news",
    "bbc earth", "bbc lifestyle", "cbeebies", "pbs", "ctv", "cnn", "cnni",
    "达文西", "尼克", "动物星球", "罪案", "亚洲新闻", "亚洲美食", "户外",
    "曼联", "cn卡通", "ginx", "inultra", "magellan", "麦哲伦", "rock", "cmusic",
)


# Short acronyms only match as a whole value to avoid accidental substring
# matches (for example ``rt`` inside a sport channel).
_OVERSEAS_EXACT = {"rt", "ci", "dw", "afn", "cna", "cbs", "nbc", "abc", "pbs", "gma", "tfc", "sbs", "mbc", "kbs", "nhk", "tvn", "jtbc", "arirang", "cnn", "hbo", "tlc", "dmax", "hgtv", "axn", "afn", "qj", "boo", "aec", "aod", "ccm", "tvs", "tv1", "tv2", "tv3"}

_OTHER_LATIN = {"iqiyi", "mangotv", "upandatv", "cnc", "chc", "cctv", "cgtn", "cetv"}


def _normalise(name: str) -> str:
    return _cleanup(_basic(name))


@lru_cache(maxsize=20000)
def _normalise_cached(name: str) -> str:
    return _normalise(name)


def _has_any(value: str, patterns: tuple[str, ...]) -> bool:
    return any(pattern in value for pattern in patterns)


def _is_cctv(value: str) -> bool:
    return (
        value in _KNOWN_CCTV
        or any(token in value for token in _CCTV_NAMES)
        or any(token in value for token in _CGTN_NAMES)
    )


def _is_cetv(value: str) -> bool:
    # ``cetv`` must be a prefix; otherwise names such as ``Nice TV`` would
    # match as a substring.
    return value.startswith("cetv") or "中国教育" in value


def _is_taiwan(value: str) -> bool:
    return _has_any(value, _TAIWAN_PATTERNS)


def _is_hongkong(value: str) -> bool:
    # ``TVBS`` is Taiwan; it must be classified before the generic ``tvb``
    # rule.  The caller checks Taiwan first, but keep this guard explicit.
    return _has_any(value, _HK_PATTERNS) and not _is_taiwan(value)


def _is_macau(value: str) -> bool:
    return _has_any(value, _MACAU_PATTERNS)


def _is_latin_only(value: str) -> bool:
    return bool(value) and not re.search(r"[\u4e00-\u9fff]", value)


def _is_overseas(value: str, allow_latin_fallback: bool = True) -> bool:
    if value in _OTHER_LATIN:
        return False
    if value in _OVERSEAS_EXACT:
        return True
    if _has_any(value, _OVERSEAS_PATTERNS):
        return True
    # Pure Latin names that were not captured by Taiwan/HK/Macau rules are
    # overwhelmingly foreign services.  Mainland/HK channels with Latin-only
    # names are handled by the explicit patterns above.
    return allow_latin_fallback and _is_latin_only(value)


def _region_from_prefix(value: str) -> tuple[str | None, str]:
    # Common station abbreviations that are not in REGIONS.
    for prefix, region in (("brtv", "北京"), ("btv", "北京"), ("京视", "北京"), ("上视", "上海")):
        if value.startswith(prefix) and len(value) > len(prefix):
            return region, value[len(prefix):]
    for region in REGIONS:
        if value.startswith(region):
            return region, value[len(region):]
    return None, value


def _classify_region(value: str, group_name: str | None) -> str | None:
    region, rest = _region_from_prefix(value)
    if region:
        if region in PROVINCES and rest:
            # Prefer an explicit city prefix inside a province-prefixed name,
            # e.g. ``广东广州综合`` -> 广州, while ``河北经济生活`` stays 河北.
            city, _ = _region_from_prefix(rest)
            if city and city not in PROVINCE_SET and city not in _SPECIAL_PLACES and city not in _TAIWAN_PLACES:
                return city
        return region

    # A small set of names do not carry the region; use the official source
    # group (e.g. ``广东台`` -> 广东) as a fallback.
    group_region = channel_group_region(group_name)
    if group_region in PROVINCE_SET or group_region:
        return group_region
    return None


def _satellite_region(value: str) -> str | None:
    for key, region in _SATELLITE_REGIONS:
        if key in value:
            return region
    return None


def _region_group(region: str | None) -> SmartGroup | None:
    if not region:
        return None
    if region in PROVINCE_SET:
        return SmartGroup(f"province:{region}", region, "province")
    if region in _SPECIAL_PLACES:
        return None
    if region in _TAIWAN_PLACES:
        return None
    return SmartGroup(f"city:{region}", region, "city")


def _contains_satellite(value: str) -> bool:
    return "卫视" in value or "衛視" in value


@lru_cache(maxsize=20000)
def classify_channel(name: str, group_name: str | None = None) -> tuple[SmartGroup, ...]:
    value = _normalise_cached(name or "")
    if not value:
        return (_OTHER,)

    if value.startswith("中视购物"):
        # Mainland home-shopping channel, not Taiwan's 中视.
        return (_OTHER,)

    if _is_cctv(value):
        return (_CCTV,)
    if _is_cetv(value):
        return (_OTHER,)

    # Regional groups take precedence over generic foreign/satellite rules.
    if _is_taiwan(value):
        return (_TAIWAN,)
    if _is_hongkong(value):
        return (_HONGKONG,)
    if _is_macau(value):
        return (_MACAU,)
    had_cjk = bool(re.search(r"[\u4e00-\u9fff]", name or ""))
    if _is_overseas(value, allow_latin_fallback=not had_cjk):
        return (_OVERSEAS,)

    region = _satellite_region(value)
    if not region:
        region = _known_region(value)
    if not region:
        region = _classify_region(value, group_name)

    groups: list[SmartGroup] = []
    if _contains_satellite(value):
        groups.append(_SATELLITE)
    role = _region_group(region)
    if role:
        groups.append(role)
    if not groups:
        groups.append(_OTHER)
    return tuple(groups)


@lru_cache(maxsize=20000)
def _known_region(value: str) -> str | None:
    if value in _KNOWN_REGION:
        return _KNOWN_REGION[value]
    # A few channel names carry a suffix (e.g. ``南方购物-精选`` is cleaned to
    # ``南方购物精选``); try a prefix lookup against the known table.
    for key, region in _KNOWN_REGION.items():
        if len(key) >= 3 and value.startswith(key):
            return region
    return None


def group_payload(groups: tuple[SmartGroup, ...]) -> list[dict[str, str]]:
    return [{"id": group.id, "name": group.name, "type": group.type} for group in groups]


def matches_smart_group(groups: tuple[SmartGroup, ...], wanted: str) -> bool:
    for group in groups:
        if group.id == wanted:
            return True
        if wanted == "province" and group.type == "province":
            return True
        if wanted == "city" and group.type == "city":
            return True
    return False


def build_smart_group_tree(
    channels: list[tuple[str, str | None]],
) -> list[dict]:
    """Build the group tree and counts from ``(name, raw_group)`` pairs."""
    counts: dict[str, int] = {group_id: 0 for group_id, _, _ in TOP_GROUPS}
    province_counts: dict[str, int] = {}
    city_counts: dict[str, int] = {}

    for name, raw_group in channels:
        groups = classify_channel(name, raw_group)
        ids = {group.id for group in groups}
        for group in groups:
            if group.type == "province":
                province_counts[group.name] = province_counts.get(group.name, 0) + 1
            elif group.type == "city":
                city_counts[group.name] = city_counts.get(group.name, 0) + 1
        for top_id, _, _ in TOP_GROUPS:
            if top_id == "province":
                if any(group.type == "province" for group in groups):
                    counts[top_id] += 1
            elif top_id == "city":
                if any(group.type == "city" for group in groups):
                    counts[top_id] += 1
            elif top_id in ids:
                counts[top_id] += 1

    result: list[dict] = []
    for group_id, name, group_type in TOP_GROUPS:
        node: dict = {"id": group_id, "name": name, "type": group_type, "count": counts[group_id]}
        if group_id == "province":
            node["children"] = [
                {"id": f"province:{province}", "name": province, "type": "province", "count": province_counts[province]}
                for province in sorted(province_counts, key=lambda item: PROVINCE_ORDER.get(item, 999))
            ]
        elif group_id == "city":
            node["children"] = [
                {"id": f"city:{city}", "name": city, "type": "city", "count": city_counts[city]}
                for city in sorted(city_counts, key=lambda item: (-city_counts[item], item))
            ]
        result.append(node)
    return result

"""Smart channel-name canonicalisation used by the aggregator.

Different public EPG feeds describe the same channel in different ways:

* ``CCTV-1`` / ``CCTV1`` / ``CCTV-1 综合`` / ``中央电视台综合频道``
* ``CCTV-4`` / ``CCTV-4 中文国际`` / ``CCTV4EUO``
* ``湖南卫视`` / ``湖南卫视高清`` / ``Hunan TV``
* ``河北经济生活`` / ``经济生活`` (from the Hebei official source)

The matcher deliberately uses a small, auditable rule set instead of fuzzy
string similarity.  That avoids dangerous false merges such as ``CCTV-5`` and
``CCTV-5+`` or the European and American feeds of CCTV-4.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from opencc import OpenCC


_opencc = OpenCC("t2s")


@dataclass(frozen=True)
class ChannelIdentity:
    """Result of resolving a raw channel name to the aggregator namespace."""

    key: str
    base: str
    region: str | None


_PUNCT_RE = re.compile(
    r"[\s\-_—–·•（）()\[\]【】<>《》「」『』\"'“”‘’、,，.。/\\|:：;；!！?？~～]+"
)

_QUALITY_CN = ("超高清", "高清", "超清", "标清", "蓝光", "原画", "高码率", "低码率")
_QUALITY_EN = ("uhd", "hd", "sd", "4k", "8k")
_CCTV_4K_BASES = {"cctv", "中央电视台", "中国中央电视台", "中央广播电视总台", "央视"}


# Province names plus the most common prefecture-level city prefixes.  The
# matcher removes a leading region before forming a regional channel key, so
# ``河北经济生活`` and the Hebei official ``经济生活`` meet in the same bucket.
_REGION_TEXT = """
北京 天津 上海 重庆 河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 福建 江西
山东 河南 湖北 湖南 广东 广西 海南 四川 贵州 云南 西藏 陕西 甘肃 青海
宁夏 新疆 内蒙古 香港 澳门 台湾
石家庄 承德 张家口 秦皇岛 唐山 廊坊 沧州 保定 衡水 邢台 邯郸
太原 大同 阳泉 长治 晋城 朔州 晋中 运城 忻州 临汾 吕梁
沈阳 大连 鞍山 抚顺 本溪 丹东 锦州 营口 阜新 辽阳 盘锦 铁岭 朝阳 葫芦岛
长春 四平 辽源 通化 白山 松原 白城 延边 延吉
哈尔滨 齐齐哈尔 鸡西 鹤岗 双鸭山 大庆 伊春 佳木斯 七台河 牡丹江 黑河 绥化 大兴安岭
南京 无锡 徐州 常州 苏州 南通 连云港 淮安 盐城 扬州 镇江 泰州 宿迁
杭州 宁波 温州 嘉兴 湖州 绍兴 金华 衢州 舟山 台州 丽水
合肥 芜湖 蚌埠 淮南 马鞍山 淮北 铜陵 安庆 黄山 滁州 阜阳 宿州 六安 亳州 池州 宣城
福州 厦门 莆田 三明 泉州 漳州 南平 龙岩 宁德
南昌 景德镇 萍乡 九江 新余 鹰潭 赣州 吉安 宜春 抚州 上饶
济南 青岛 淄博 枣庄 东营 烟台 潍坊 济宁 泰安 威海 日照 临沂 德州 聊城 滨州 菏泽
郑州 开封 洛阳 平顶山 安阳 鹤壁 新乡 焦作 濮阳 许昌 漯河 三门峡 南阳 商丘 信阳 周口 驻马店
武汉 黄石 十堰 宜昌 襄阳 鄂州 荆门 孝感 荆州 黄冈 咸宁 随州 恩施
长沙 株洲 湘潭 衡阳 邵阳 岳阳 常德 张家界 益阳 郴州 永州 怀化 娄底 湘西
广州 深圳 珠海 汕头 佛山 韶关 湛江 肇庆 江门 茂名 惠州 梅州 汕尾 河源 阳江 清远 东莞 中山 潮州 揭阳 云浮
南宁 柳州 桂林 梧州 北海 防城港 钦州 贵港 玉林 百色 贺州 河池 来宾 崇左
海口 三亚 三沙 儋州
成都 自贡 攀枝花 泸州 德阳 绵阳 广元 遂宁 内江 乐山 南充 眉山 宜宾 广安 达州 雅安 巴中 资阳 阿坝 甘孜 凉山
贵阳 六盘水 遵义 安顺 毕节 铜仁 黔西南 黔东南 黔南
昆明 曲靖 玉溪 保山 昭通 丽江 普洱 临沧 楚雄 红河 文山 西双版纳 大理 德宏 怒江 迪庆
拉萨 日喀则 昌都 林芝 山南 那曲 阿里
西安 铜川 宝鸡 咸阳 渭南 延安 汉中 榆林 安康 商洛
兰州 嘉峪关 金昌 白银 天水 武威 张掖 平凉 酒泉 庆阳 定西 陇南 临夏 甘南
西宁 海东 海北 黄南 海南州 果洛 玉树 海西
银川 石嘴山 吴忠 固原 中卫
乌鲁木齐 克拉玛依 吐鲁番 哈密 昌吉 博尔塔拉 巴音郭楞 阿克苏 克孜勒苏 喀什 和田 伊犁 塔城 阿勒泰 石河子 阿拉尔 图木舒克 五家渠 北屯 铁门关 双河 可克达拉 昆玉 胡杨河
呼和浩特 包头 乌海 赤峰 通辽 鄂尔多斯 呼伦贝尔 巴彦淖尔 乌兰察布 兴安 锡林郭勒 阿拉善
香港 澳门 台北 新北 桃园 台中 台南 高雄 基隆 新竹 嘉义
"""

REGIONS = tuple(sorted(set(_REGION_TEXT.split()), key=len, reverse=True))
REGION_SET = set(REGIONS)


_PROVINCE_SATELLITES = {
    "北京卫视", "天津卫视", "河北卫视", "山西卫视", "内蒙古卫视", "辽宁卫视",
    "吉林卫视", "黑龙江卫视", "上海东方卫视", "东方卫视", "江苏卫视", "浙江卫视",
    "安徽卫视", "东南卫视", "海峡卫视", "江西卫视", "山东卫视", "河南卫视",
    "湖北卫视", "湖南卫视", "广东卫视", "广西卫视", "海南卫视", "重庆卫视",
    "四川卫视", "贵州卫视", "云南卫视", "西藏卫视", "陕西卫视", "甘肃卫视",
    "青海卫视", "宁夏卫视", "新疆卫视", "深圳卫视", "厦门卫视", "延边卫视",
    "三沙卫视", "兵团卫视", "康巴卫视", "旅游卫视", "香港卫视", "大湾区卫视",
}

_SATELLITE_ALIASES = {
    "旅游卫视": "海南卫视",
    "上海东方卫视": "东方卫视",
    "hunantv": "湖南卫视",
    "hunanstv": "湖南卫视",
    "zhejiangtv": "浙江卫视",
    "jiangsutv": "江苏卫视",
    "anhuistv": "安徽卫视",
    "shandongtv": "山东卫视",
    "guangdongtv": "广东卫视",
    "shenzhentv": "深圳卫视",
    "beijingtv": "北京卫视",
    "dragontv": "东方卫视",
    "shanghaitv": "东方卫视",
    "tianjintv": "天津卫视",
    "chongqingtv": "重庆卫视",
    "liaoningtv": "辽宁卫视",
    "henantv": "河南卫视",
    "hubeitv": "湖北卫视",
    "shaanxitv": "陕西卫视",
    "shanxitv": "山西卫视",
    "sichuantv": "四川卫视",
    "yunnantv": "云南卫视",
    "guizhoutv": "贵州卫视",
    "dongnantv": "东南卫视",
    "fujiantv": "东南卫视",
    "jiangxitv": "江西卫视",
    "jilintv": "吉林卫视",
    "heilongjiangtv": "黑龙江卫视",
    "neimenggutv": "内蒙古卫视",
    "ningxiatv": "宁夏卫视",
    "qinghaitv": "青海卫视",
    "xinjiangtv": "新疆卫视",
    "xizangtv": "西藏卫视",
    "gansutv": "甘肃卫视",
    "hainantv": "海南卫视",
    "xiamenv": "厦门卫视",
}


_CCTV_DESCRIPTORS = {
    "中文国际欧洲": "cctv4europe",
    "中文国际美洲": "cctv4america",
    "中文国际亚洲": "cctv4asia",
    "中文国际": "cctv4asia",
    "体育赛事": "cctv5plus",
    "国防军事": "cctv7",
    "社会与法": "cctv12",
    "农业农村": "cctv17",
    "奥林匹克": "cctv16",
    "综合": "cctv1",
    "财经": "cctv2",
    "综艺": "cctv3",
    "电影": "cctv6",
    "电视剧": "cctv8",
    "纪录": "cctv9",
    "科教": "cctv10",
    "戏曲": "cctv11",
    "新闻": "cctv13",
    "少儿": "cctv14",
    "音乐": "cctv15",
    "体育": "cctv5",
    "4k": "cctv4k",
    "8k": "cctv8k",
}

_CHINESE_NUMBERS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8,
    "九": 9, "十": 10, "十一": 11, "十二": 12, "十三": 13, "十四": 14,
    "十五": 15, "十六": 16, "十七": 17,
}

_CCTV_PREFIXES = (
    "中国中央电视台",
    "中央广播电视总台",
    "中央电视台",
    "央视",
    "中央",
)

_CCTV_VARIANTS = (
    "港澳版",
    "香港版",
    "澳门版",
    "海外版",
    "国际版",
    "粤语版",
    "粤语",
    "国语版",
    "国语",
    "普通话版",
)


def _basic(name: str) -> str:
    value = _opencc.convert(name or "").lower()
    value = value.replace("+", "plus")
    value = _PUNCT_RE.sub("", value)
    return value


def _cleanup(value: str) -> str:
    original = value
    for token in _QUALITY_CN:
        value = value.replace(token, "")
    value = value.replace("频道", "")
    value = value.replace("记录", "纪录")
    if not value:
        return original

    while True:
        changed = False
        for token in _QUALITY_EN:
            if not value.endswith(token):
                continue
            candidate = value[: -len(token)]
            if not candidate:
                break
            if token in {"4k", "8k"} and candidate in _CCTV_4K_BASES:
                # Keep CCTV-4K / CCTV-8K; they are channels, not quality tags.
                continue
            value = candidate
            changed = True
            break
        if not changed:
            break
    return value or original


def _chinese_cctv(value: str) -> str | None:
    for prefix in _CCTV_PREFIXES:
        if not value.startswith(prefix):
            continue
        rest = value[len(prefix):]
        if not rest:
            continue
        variant = next((token for token in _CCTV_VARIANTS if token in rest), None)
        if variant:
            rest = rest.replace(variant, "")
        for descriptor in sorted(_CCTV_DESCRIPTORS, key=len, reverse=True):
            if rest.startswith(descriptor):
                leftover = rest[len(descriptor):]
                return _CCTV_DESCRIPTORS[descriptor] + leftover + (variant or "")
        if rest.startswith("第") and rest.endswith("套"):
            return None
        numeral = rest[:-1] if rest.endswith("套") else None
        if numeral in _CHINESE_NUMBERS:
            return f"cctv{_CHINESE_NUMBERS[numeral]}" + (variant or "")
        if rest.endswith("套") and rest[:-1].isdigit():
            return f"cctv{rest[:-1]}" + (variant or "")
        return None
    return None


def _cctv_key(value: str) -> str:
    variant = next((token for token in _CCTV_VARIANTS if token in value), None)
    clean = value.replace(variant, "") if variant else value
    suffix = variant or ""
    if clean in {"cctv4k", "cctv8k"}:
        return clean + suffix
    if clean.startswith("cctv5plus"):
        return "cctv5plus" + suffix
    if clean.startswith("cctv4"):
        rest = clean[5:]
        if any(token in rest for token in ("欧洲", "euro", "euo")):
            return "cctv4europe" + suffix
        if any(token in rest for token in ("美洲", "america", "ame")):
            return "cctv4america" + suffix
        return "cctv4asia" + suffix
    match = re.match(r"^cctv(\d{1,2})", clean)
    if match:
        return f"cctv{int(match.group(1))}" + suffix
    rest = clean[4:]
    return (rest or "cctv") + suffix


def _cgtn_key(value: str) -> str:
    rest = value[len("cgtn"):].replace("中国环球电视网", "")
    if "record" in rest:
        rest = rest.replace("record", "documentary")
    if rest == "":
        return "cgtnenglish"
    if any(token in rest for token in ("documentary", "纪录", "纪实")):
        return "cgtndocumentary"
    if any(token in rest for token in ("english", "英语", "英文")):
        return "cgtnenglish"
    if any(token in rest for token in ("spanish", "espanol", "español", "西班牙", "西语")):
        return "cgtnspanish"
    if any(token in rest for token in ("french", "francais", "français", "法语")):
        return "cgtnfrench"
    if any(token in rest for token in ("arabic", "العربية", "阿拉伯", "阿语")):
        return "cgtnarabic"
    if any(token in rest for token in ("russian", "русский", "俄语")):
        return "cgtnrussian"
    return "cgtn" + rest


def _cetv_key(value: str) -> str | None:
    match = re.match(r"^cetv([1-4])", value)
    if match:
        return f"cetv{match.group(1)}"
    match = re.match(r"^中国教育(\d)(?:台|套)?$", value)
    if match:
        return f"cetv{match.group(1)}"
    return None


def _global_base(value: str) -> str | None:
    chinese = _chinese_cctv(value)
    if chinese:
        return chinese
    if value.startswith("cctv"):
        return _cctv_key(value)
    if value.startswith("cgtn"):
        return _cgtn_key(value)
    if value.startswith("cetv") or value.startswith("中国教育"):
        cetv = _cetv_key(value)
        if cetv:
            return cetv
    if value.startswith("央视"):
        # CCTV's subscription / speciality channels are commonly written with
        # or without the CCTV- prefix (e.g. CCTV-卫生健康 vs 卫生健康).
        if value == "央视精品":
            return "央视文化精品"
        return value
    alias = _SATELLITE_ALIASES.get(value)
    if alias:
        return alias
    if value.endswith("卫视"):
        return value
    return None


def _region_from_group(group_name: str | None) -> str | None:
    if not group_name:
        return None
    value = _opencc.convert(group_name).strip()
    if value.endswith("台") and value[:-1] in REGION_SET:
        return value[:-1]
    return None


def _region_from_name(value: str) -> tuple[str | None, str]:
    for prefix, region in (("brtv", "北京"), ("btv", "北京")):
        if value.startswith(prefix) and len(value) > len(prefix):
            return region, value[len(prefix):]
    for region in REGIONS:
        if value.startswith(region) and len(value) > len(region):
            return region, value[len(region):]
    return None, value


@lru_cache(maxsize=20000)
def channel_identity(name: str, group_name: str | None = None) -> ChannelIdentity:
    value = _cleanup(_basic(name))
    global_base = _global_base(value)
    if global_base:
        return ChannelIdentity(key=f"g:{global_base}", base=global_base, region=None)

    region = _region_from_group(group_name)
    base = value
    if region and value.startswith(region):
        base = value[len(region):] or value
    elif not region:
        region, base = _region_from_name(value)
    if region:
        return ChannelIdentity(key=f"r:{region}:{base}", base=base, region=region)
    return ChannelIdentity(key=f"g:{value}", base=value, region=None)


def channel_group_region(group_name: str | None) -> str | None:
    """Public helper used by the one-off data migration."""
    return _region_from_group(group_name)

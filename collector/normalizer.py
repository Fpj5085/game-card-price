"""游戏标题规范化、平台/版本/配件识别与跨商家 canonical_key 生成。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

NON_GAME_KEYWORDS = (
    # 虚拟/杂项/交易辅助链接
    "邮费",
    "运费",
    "差价",
    "补差",
    "补拍",
    "补运费",
    "定金",
    "订金",
    "预售补款",
    "尾款",
    "会员卡",
    "点卡",
    "充值卡",
    "兑换码",
    "账号",
    "租借",
    "出租",
    "维修",
    # 外设/周边配件
    "收纳包",
    "保护壳",
    "保护套",
    "钢化膜",
    "贴膜",
    "手柄",
    "底座",
    "amiibo",
    "攻略本",
    "钥匙扣",
    "摇杆帽",
    "卡带盒",
    "卡盒",
    "充电器",
    "充电座",
    "痛包",
    "鼠标垫",
    "挂件",
    "手办",
    "模型",
    "贴纸",
)

# 兼容旧引用名
ACCESSORY_KEYWORDS = NON_GAME_KEYWORDS

# 顺序敏感：更具体的版本放前面
EDITION_RULES = (
    (
        "bundle_dlc",
        (
            r"零之秘宝",
            r"铠之孤岛",
            r"冠之雪原",
            r"赛道通行证",
            r"同捆\s*dlc",
            r"\+\s*dlc",
            r"含\s*dlc",
            r"扩充票\s*组合",
            r"\+\s*扩充票",
            r"扩充票同捆",
            r"扩充票",
            r"季票同捆",
            r"季票",
            r"dlc\s*同捆",
            r"dlc版",
            r"\bdlc\b",
            r"\+\s*曙光",
            r"含\s*曙光",
            r"曙光组合",
            r"崛起\s*曙光",
        ),
    ),
    ("ns2_upgrade", (r"ns2\s*升级版", r"switch\s*2\s*版", r"ns2版", r"升级版")),
    ("keycard", (r"钥匙卡",)),
    ("cn_only", (r"国行专用", r"国行版", r"腾讯国行")),
    ("goty", (r"年度版", r"goty", r"完全版", r"终极版")),
    ("collectors", (r"典藏版", r"珍藏版", r"收藏版")),
    ("limited", (r"限定版", r"特别版", r"特典版")),
    ("deluxe", (r"豪华版",)),
    ("remaster", (r"重制版", r"重置版", r"决定版")),
    ("bundle", (r"同捆版?", r"套装", r"合集", r"双包", r"双版本")),
)

# 常见中文副标题/别名映射
COMMON_REPLACEMENTS = (
    ("旷野之息", "荒野之息"),
    ("御天之剑", "天空之剑"),
    ("塞尔达传说2", "塞尔达传说"),
    ("塞尔达2", "塞尔达传说"),
    ("超级马力欧", "超级马里奥"),
    ("马力欧", "马里奥"),
    ("精灵宝可梦", "宝可梦"),
    ("集合啦！动物森友会", "集合啦动物森友会"),
    ("集合啦!动物森友会", "集合啦动物森友会"),
    ("斯普拉遁", "喷射战士"),
    ("斯普拉顿", "喷射战士"),
    ("异度之刃", "异度神剑"),
    ("健身拳击", "有氧拳击"),
    ("分手厨房", "胡闹厨房"),
    ("怪猎", "怪物猎人"),
    ("大金刚", "咚奇刚"),
    ("幻裂奇境", "双影奇境"),
    ("朋友聚会", "朋友收集"),
    ("巫师三", "巫师3"),
    ("歧路旅人", "八方旅人"),
    ("最后生还者1", "最后的生还者"),
    ("最后的生还者1", "最后的生还者"),
    ("死亡搁浅1", "死亡搁浅"),
)

# 标题清理时剥离的括号/标记噪音
NOISE_BRACKETS_RE = re.compile(
    r"[（(【\[][^）)】\]]*(?:中文|日版|港版|美版|欧版|英文|实体|全新|二手|盒装|裸卡|含|支持|原装|现货|国行|海外|不收|无中文|组合|全区|简装|NS2版|钥匙卡|停收|仅参考|无法回收|暂不回收|无特典|带特典|高分神作|年度神作)[^）)】\]]*[）)】\]]",
    re.IGNORECASE,
)

# 仅在 NS/NS1/NS2/PS4/PS5 后跟空白、标点、括号或中文时剥离（绝不误剥离 NSA 等英文词）
LEADING_PLATFORM_RE = re.compile(
    r"^\s*(?:"
    r"[\[【（(]\s*(?:nintendo\s*switch\s*2|switch\s*2|ns\s*2|nintendo\s*switch|switch|ns\s*1|ns|playstation\s*5|ps\s*5|playstation\s*4|ps\s*4)\s*[\]】）)]\s*"
    r"|(?:nintendo\s*switch\s*2|switch\s*2|ns\s*2|nintendo\s*switch|switch|ns\s*1|ns|playstation\s*5|ps\s*5|playstation\s*4|ps\s*4)(?:[\s\-_:：/]+|(?=[\u4e00-\u9fff]))"
    r")",
    re.IGNORECASE,
)

TRAILING_PLATFORM_RE = re.compile(
    r"(?:[\s\-_:：/]+|(?<=[\u4e00-\u9fff]))(?:nintendo\s*switch\s*2|switch\s*2|ns\s*2|playstation\s*5|ps\s*5|playstation\s*4|ps\s*4|nintendo\s*switch|switch|ns\s*1|ns)\s*$",
    re.IGNORECASE,
)

VERSION_TOKEN_RE = re.compile(
    r"(?:零之秘宝|铠之孤岛|冠之雪原|赛道通行证"
    r"|同捆\s*dlc(?:\s*版)?|\+\s*dlc(?:\s*同捆版?)?|含\s*dlc|dlc\s*同捆版?|扩充票\s*组合|\+\s*扩充票|扩充票同捆|扩充票|季票同捆|季票|dlc\s*版|\bdlc\b"
    r"|ns2\s*升级版|switch\s*2\s*版|ns2版|升级版|钥匙卡|国行专用|国行版|腾讯国行"
    r"|年度版|goty|完全版|终极版|典藏版|珍藏版|收藏版|限定版|特别版|特典版|豪华版|同捆版?|套装|合集|双包|双版本"
    r"|高清版|重制版|重置版|决定版|hd\s*版?|hd|组合|dx)",
    re.IGNORECASE,
)
GENERIC_SUFFIX_RE = re.compile(
    r"(?:中文版?|日版|港版|美版|欧版|亚版|国行|实体版?|卡带|游戏卡|光盘|二手|全新|盒装|裸卡|简装|中文|英文|全区|不收|无中文)",
    re.IGNORECASE,
)
SEP_RE = re.compile(r"[\s:：·•・\-_—–/|、,，。!！?？+＋'\"“”‘’]+")

# 以下游戏在中文市场中「豪华版/决定版/特别版/终极版」本质上是标准版唯一发行形态，剥离以避免跨店拆分
CANONICAL_STD_TITLES = {
    "马里奥赛车8",
    "新超级马里奥兄弟u",
    "星之卡比重返梦幻岛",
    "任天堂明星大乱斗",
    "异度神剑决定版",
    "女神异闻录5皇家版",
    "路易吉洋馆2",
    "塞尔达传说时之笛",
}


@dataclass
class NormalizedInfo:
    platform: str
    clean_name: str
    normalized_core: str
    edition_tag: str
    is_accessory: int
    canonical_key: str


def detect_platform(raw_name: str, explicit_platform: Optional[str] = None) -> str:
    stripped = raw_name.strip()
    low = stripped.lower()

    if re.match(r"^(?:[\[【（(]\s*)?(?:ns\s*2|switch\s*2|nintendo\s*switch\s*2)(?:\s*[\]】）)]|[\s\-_:：/]|(?=[\u4e00-\u9fff]))", stripped, re.IGNORECASE):
        return "NS2"
    if re.match(r"^(?:[\[【（(]\s*)?(?:ps\s*5|playstation\s*5)(?:\s*[\]】）)]|[\s\-_:：/]|(?=[\u4e00-\u9fff]))", stripped, re.IGNORECASE):
        return "PS5"
    if re.match(r"^(?:[\[【（(]\s*)?(?:ps\s*4|playstation\s*4)(?:\s*[\]】）)]|[\s\-_:：/]|(?=[\u4e00-\u9fff]))", stripped, re.IGNORECASE):
        return "PS4"
    if re.match(r"^(?:[\[【（(]\s*)?(?:ns\s*1|ns|switch|nintendo\s*switch)(?:\s*[\]】）)]|[\s\-_:：/]|(?=[\u4e00-\u9fff]))", stripped, re.IGNORECASE):
        return "NS"

    if explicit_platform:
        p = explicit_platform.strip().upper()
        if p in ("SWITCH", "NS", "NS1"):
            return "NS"
        if p in ("SWITCH2", "NS2"):
            return "NS2"
        if p in ("PS4", "PS5"):
            return p

    if re.search(r"(?:[\s\[\(（【]|^)(?:ns\s*2|switch\s*2)(?:[\s\]\)）】]|$)", low):
        return "NS2"
    if re.search(r"(?:[\s\[\(（【]|^)(?:ps\s*5|playstation\s*5)(?:[\s\]\)）】]|$)", low) or re.search(r"(?:ps\s*5|playstation\s*5)\s*$", low):
        return "PS5"
    if re.search(r"(?:[\s\[\(（【]|^)(?:ps\s*4|playstation\s*4)(?:[\s\]\)）】]|$)", low) or re.search(r"(?:ps\s*4|playstation\s*4)\s*$", low):
        return "PS4"
    return "NS"


def detect_accessory(raw_name: str, extra_hint: str = "") -> int:
    text = f"{raw_name} {extra_hint}".lower()
    for kw in NON_GAME_KEYWORDS:
        if kw in text:
            return 1
    return 0


def detect_edition_tag(raw_name: str) -> str:
    low = raw_name.lower()
    tags = []
    for tag, patterns in EDITION_RULES:
        for pat in patterns:
            if re.search(pat, low, re.IGNORECASE):
                if tag == "bundle" and "bundle_dlc" in tags:
                    continue
                if tag not in tags:
                    tags.append(tag)
                break
    if not tags:
        return "std"
    return "+".join(tags)


def strip_platform_prefix(raw_name: str) -> str:
    name = raw_name.strip()
    while True:
        new_name = LEADING_PLATFORM_RE.sub("", name).strip()
        new_name = TRAILING_PLATFORM_RE.sub("", new_name).strip()
        if new_name == name:
            break
        name = new_name
    return name


def _apply_series_rules(core: str, raw_name: str = "", hint: str = "") -> str:
    text = core
    hint_low = hint.lower()
    raw_low = raw_name.lower()

    for old, new in COMMON_REPLACEMENTS:
        text = text.replace(old, new)

    compact = SEP_RE.sub("", text).lower()

    # ── 塞尔达系列 ────────────────────────────────────────────────
    if "塞尔达" in compact or compact in ("荒野之息", "王国之泪", "智慧的再现", "天空之剑", "织梦岛", "灾厄启示录", "封印战记"):
        if "王国之泪" in compact:
            return "塞尔达传说王国之泪"
        if "荒野之息" in compact:
            return "塞尔达传说荒野之息"
        if "智慧的再现" in compact:
            return "塞尔达传说智慧的再现"
        if "天空之剑" in compact:
            return "塞尔达传说天空之剑"
        if "织梦岛" in compact:
            return "塞尔达传说织梦岛"
        if "海拉鲁全明星" in compact:
            return "塞尔达无双海拉鲁全明星"
        if "灾厄启示录" in compact or (compact == "塞尔达无双" and "灾厄启示录" in hint_low):
            return "塞尔达无双灾厄启示录"
        if "封印战记" in compact:
            return "塞尔达无双封印战记"
        if "时之笛" in compact:
            return "塞尔达传说时之笛"
        if "节奏海拉鲁" in compact:
            return "节奏海拉鲁"
        if "塞尔达无双" in compact:
            return "塞尔达无双"
        if compact.startswith("塞尔达") and not compact.startswith("塞尔达传说") and not compact.startswith("塞尔达无双"):
            compact = "塞尔达传说" + compact[len("塞尔达") :]

    # ── 马里奥系列 ────────────────────────────────────────────────
    if "奥德赛" in compact and ("马里奥" in compact or compact == "奥德赛"):
        return "超级马里奥奥德赛"
    if compact in ("马车8", "马里奥赛车8", "超级马里奥赛车8", "马车8豪华版", "马里奥赛车8豪华版") or (
        "马里奥赛车8" in compact or "马车8" in compact
    ):
        return "马里奥赛车8"
    if compact in ("马里奥赛车世界", "马车世界", "马车9", "超级马里奥赛车世界") or "马里奥赛车世界" in compact:
        return "马里奥赛车世界"
    if "惊奇" in compact and ("马里奥" in compact or compact == "马里奥惊奇"):
        return "超级马里奥兄弟惊奇"
    if "空前盛会" in compact:
        if "tv" in raw_low or "tv版" in raw_low:
            return "超级马里奥派对空前盛会tv"
        return "超级马里奥派对空前盛会"
    if "超级巨星" in compact and ("马里奥" in compact or "派对" in compact or compact == "超级巨星"):
        return "马里奥派对超级巨星"
    if compact in ("超级马里奥派对", "马里奥派对"):
        return "超级马里奥派对"
    if "3d世界" in compact or "狂怒世界" in compact:
        return "超级马里奥3d世界"
    if compact in ("新超级马里奥兄弟u", "超级马里奥兄弟u", "马里奥u", "马里奥兄弟u", "u豪华版") or "新超级马里奥兄弟u" in compact:
        return "新超级马里奥兄弟u"
    if "千年之门" in compact:
        return "纸片马里奥千年之门"
    if "折纸国王" in compact:
        return "纸片马里奥折纸国王"
    if "马里奥制造2" in compact or "超级马里奥制造2" in compact or compact in ("马造2",):
        return "超级马里奥制造2"
    if "路易" in compact and ("洋馆3" in compact or "鬼屋3" in compact):
        return "路易吉洋馆3"
    if "路易" in compact and ("洋馆2" in compact or "鬼屋2" in compact):
        return "路易吉洋馆2"

    # ── 宝可梦系列 ────────────────────────────────────────────────
    if "阿尔宙斯" in compact:
        return "宝可梦传说阿尔宙斯"
    if compact in ("宝可梦传说za", "宝可梦za", "传说za") or ("宝可梦" in compact and re.search(r"z-?a", raw_low)):
        return "宝可梦传说za"
    if "朱紫" in compact or ("朱" in compact and "紫" in compact and "宝可梦" in compact):
        return "宝可梦朱紫"
    if compact in ("宝可梦朱", "朱") or (compact.startswith("宝可梦朱") and "紫" not in compact):
        return "宝可梦朱"
    if compact in ("宝可梦紫", "紫") or (compact.startswith("宝可梦紫") and "朱" not in compact):
        return "宝可梦紫"
    if "宝可梦剑" in compact and "盾" not in compact:
        return "宝可梦剑"
    if "宝可梦盾" in compact and "剑" not in compact:
        return "宝可梦盾"
    if "晶灿钻石" in compact:
        return "宝可梦晶灿钻石"
    if "明亮珍珠" in compact:
        return "宝可梦明亮珍珠"
    if "去吧皮卡丘" in compact or "let'sgo皮卡丘" in compact or "letsgo皮卡丘" in compact:
        return "宝可梦去吧皮卡丘"
    if "去吧伊布" in compact or "let'sgo伊布" in compact or "letsgo伊布" in compact:
        return "宝可梦去吧伊布"

    # ── 任天堂第一方与高热第三方 ──────────────────────────────────
    if compact in ("动森", "动物森友会", "集合啦动物森友会", "动物之森") or "动物森友会" in compact or "集合啦动物森友会" in compact:
        return "集合啦动物森友会"
    if "喷射战士3" in compact or compact in ("喷喷3",):
        return "喷射战士3"
    if "喷射战士2" in compact or compact in ("喷喷2",):
        return "喷射战士2"
    if "星之卡比" in compact or "卡比" in compact or "探索发现" in compact:
        if "探索发现" in compact:
            if "星耀世界" in raw_low:
                return "星之卡比探索发现星耀世界"
            return "星之卡比探索发现"
        if "重返梦幻岛" in compact or ("星之卡比" in compact and "wii" in compact):
            return "星之卡比重返梦幻岛"
        if "新星同盟" in compact:
            return "星之卡比新星同盟"
    if "大乱斗" in compact and ("任天堂" in compact or "明星" in compact or compact in ("大乱斗", "大乱斗特别版")):
        return "任天堂明星大乱斗"
    if "双人成行" in compact:
        return "双人成行"
    if "双影奇境" in compact:
        return "双影奇境"
    if "健身环大冒险" in compact or compact == "健身环":
        return "健身环大冒险"
    if compact in ("nintendoswitch运动", "switch运动", "ns运动", "运动sport", "switchsports", "nssports") or (
        "运动" in compact and "sport" in compact
    ):
        return "nintendoswitch运动"
    if "有氧拳击" in compact:
        if "初音" in compact:
            return "有氧拳击初音未来"
        if "3" in compact:
            return "有氧拳击3"
        if "2" in compact:
            return "有氧拳击2"
    if "异度神剑" in compact:
        if "黄金之国" in compact:
            return "异度神剑2黄金之国"
        if "x" in compact:
            return "异度神剑x"
        if "3" in compact:
            return "异度神剑3"
        if "2" in compact:
            return "异度神剑2"
        if "决定版" in raw_low or "终极版" in raw_low or compact == "异度神剑":
            return "异度神剑决定版"
    if "风花雪月" in compact:
        if "无双" in compact:
            return "火焰纹章无双风花雪月"
        return "火焰纹章风花雪月"
    if "火焰纹章" in compact and ("结合" in compact or "契约" in compact or "engage" in compact):
        return "火焰纹章结合"
    if "皮克敏4" in compact:
        return "皮克敏4"
    if "皮克敏3" in compact:
        return "皮克敏3"
    if "皮克敏1" in compact and "2" in compact:
        return "皮克敏1+2"
    if "怪物猎人崛起" in compact:
        return "怪物猎人崛起"
    if "胡闹厨房" in compact:
        if "全都好吃" in compact:
            return "胡闹厨房全都好吃"
        if "2" in compact:
            return "胡闹厨房2"
    if "女神异闻录5" in compact or compact == "p5r":
        if "皇家版" in compact or "r" in compact:
            return "女神异闻录5皇家版"
    if "潜水员戴夫" in compact:
        return "潜水员戴夫"
    if "空洞骑士" in compact:
        if "丝之歌" in compact:
            return "空洞骑士丝之歌"
        return "空洞骑士"
    if "逆转裁判123" in compact:
        return "逆转裁判123"
    if "勇者斗恶龙11s" in compact:
        return "勇者斗恶龙11s"
    if "八方旅人0" in compact or "歧路旅人0" in compact:
        return "八方旅人0"
    if "八方旅人2" in compact or "歧路旅人2" in compact:
        return "八方旅人2"
    if compact in ("八方旅人", "歧路旅人"):
        return "八方旅人"
    if "朋友收集" in compact and "梦想生活" in compact:
        return "朋友收集梦想生活"
    if "咚奇刚" in compact and "蕉力全开" in compact:
        return "咚奇刚蕉力全开"
    if "pokopia" in compact:
        return "宝可梦传说pokopia"

    # ── PS5 / PS4 热门大作归并 ───────────────────────────────────
    if "黑神话" in compact and "悟空" in compact:
        return "黑神话悟空"
    if "蜘蛛侠2" in compact:
        return "漫威蜘蛛侠2"
    if "蜘蛛侠" in compact and ("迈尔斯" in compact or "莫拉莱斯" in compact):
        return "漫威蜘蛛侠迈尔斯"
    if "蜘蛛侠" in compact and ("重制" in raw_low or "年度" in raw_low or compact in ("漫威蜘蛛侠", "蜘蛛侠")):
        return "漫威蜘蛛侠"
    if "战神" in compact and ("诸神黄昏" in compact or "5" in compact):
        return "战神诸神黄昏"
    if compact in ("战神4", "战神", "新战神"):
        return "战神4"
    if "艾尔登法环" in compact or "老头环" in compact:
        if "黄金树" in compact or "幽影" in compact:
            return "艾尔登法环黄金树幽影"
        if "黑夜君临" in compact:
            return "艾尔登法环黑夜君临"
        return "艾尔登法环"
    if "对马岛" in compact:
        return "对马岛之魂"
    if "羊蹄山" in compact:
        return "羊蹄山之魂"
    if "荒野大镖客2" in compact or "大镖客2" in compact:
        return "荒野大镖客2"
    if "给他爱6" in compact or "gta6" in compact or "侠盗猎车手6" in compact:
        return "gta6"
    if "给他爱5" in compact or "gta5" in compact or "侠盗猎车手5" in compact:
        return "gta5"
    if "最终幻想7" in compact or "ff7" in compact:
        if "重生" in compact:
            return "最终幻想7重生"
        if "重制" in raw_low or "过渡" in compact:
            return "最终幻想7重制版"
    if "怪物猎人荒野" in compact or "荒野" in compact and "怪物猎人" in compact:
        return "怪物猎人荒野"
    if compact in ("gt7", "gt赛车7", "跑车浪漫旅7", "gt赛车7gt7"):
        return "gt赛车7"
    if "死亡搁浅2" in compact:
        return "死亡搁浅2"
    if "死亡搁浅" in compact:
        return "死亡搁浅"
    if "剑星" in compact or "星刃" in compact:
        return "剑星"
    if "生化危机4" in compact:
        return "生化危机4"
    if "生化危机8" in compact or ("生化危机" in compact and "村庄" in compact):
        return "生化危机8"
    if "生化危机9" in compact or ("生化危机" in compact and "安魂曲" in compact):
        return "生化危机9"
    if "最后的生还者2" in compact or "美国末日2" in compact or "最后的高尔夫2" in compact or "美国高尔夫2" in compact:
        return "最后的生还者2"
    if "最后的生还者" in compact or "美国末日" in compact:
        return "最后的生还者"
    if "神秘海域4" in compact or "神海4" in compact:
        return "神秘海域4"
    if "赛博朋克2077" in compact:
        return "赛博朋克2077"
    if "巫师3" in compact:
        return "巫师3"
    if "33号远征队" in compact or "光与影" in compact:
        return "光与影33号远征队"
    if "仁王3" in compact:
        return "仁王3"
    if "仁王2" in compact:
        return "仁王2"
    if "地平线" in compact and "西之绝境" in compact:
        return "地平线西之绝境"
    if "地平线" in compact and ("零之曙光" in compact or "黎明" in compact):
        return "地平线零之曙光"
    if "血源" in compact and "老猎人" in compact:
        return "血源诅咒老猎人"
    if "血源" in compact:
        return "血源诅咒"
    if "只狼" in compact:
        return "只狼"
    if "恶魔之魂" in compact:
        return "恶魔之魂"
    if "宇宙机器人" in compact:
        return "宇宙机器人"
    if "寂静岭2" in compact:
        return "寂静岭2"

    return compact


def normalize_game(
    raw_name: str,
    explicit_platform: Optional[str] = None,
    alias: str = "",
    keyword_hint: str = "",
) -> NormalizedInfo:
    platform = detect_platform(raw_name, explicit_platform)
    clean_name = strip_platform_prefix(raw_name)
    is_accessory = detect_accessory(raw_name, extra_hint=alias)
    edition_tag = detect_edition_tag(raw_name)

    working = strip_platform_prefix(raw_name)
    working = NOISE_BRACKETS_RE.sub(" ", working)
    working = working.replace("（", " ").replace("）", " ").replace("(", " ").replace(")", " ")
    working = working.replace("【", " ").replace("】", " ").replace("[", " ").replace("]", " ")
    working = VERSION_TOKEN_RE.sub(" ", working)
    working = GENERIC_SUFFIX_RE.sub(" ", working)
    working = re.sub(r"\s+", " ", working).strip()

    if is_accessory:
        edition_tag = "accessory"

    hint = " ".join(x for x in (alias, keyword_hint) if x)
    normalized_core = _apply_series_rules(working, raw_name=raw_name, hint=hint)

    # 展示名清理噪音括号与平台前缀
    display_name = strip_platform_prefix(raw_name)
    display_name = NOISE_BRACKETS_RE.sub("", display_name)
    for old, new in COMMON_REPLACEMENTS:
        if old in display_name:
            display_name = display_name.replace(old, new)
    display_name = re.sub(r"\s+", " ", display_name).strip()
    if not display_name:
        display_name = clean_name or raw_name.strip()

    if is_accessory:
        normalized_core = SEP_RE.sub("", display_name).lower()

    # 特殊发行形态归一
    if not is_accessory:
        # 平台已是 NS2 时，标题里的「NS2版 / Switch2版」只是重复平台名，不应拆分成独立 ns2_upgrade 版本
        if platform == "NS2" and "ns2_upgrade" in edition_tag:
            parts = [p for p in edition_tag.split("+") if p != "ns2_upgrade"]
            edition_tag = "+".join(parts) if parts else "std"
        if normalized_core == "塞尔达传说荒野之息" and edition_tag == "bundle":
            edition_tag = "bundle_dlc"
        elif normalized_core in CANONICAL_STD_TITLES:
            if edition_tag in ("deluxe", "limited", "goty", "remaster"):
                edition_tag = "std"
            elif "+" in edition_tag:
                parts = [p for p in edition_tag.split("+") if p not in ("deluxe", "limited", "goty", "remaster")]
                edition_tag = "+".join(parts) if parts else "std"
        # 宝可梦朱紫双版本如果只有「bundle」，保持 bundle
        if normalized_core in ("宝可梦朱", "宝可梦紫") and edition_tag == "bundle":
            edition_tag = "bundle_dlc"
        # 怪物猎人崛起：标题含「曙光」即归为 bundle_dlc
        if normalized_core == "怪物猎人崛起" and "曙光" in raw_name:
            if "bundle_dlc" not in edition_tag:
                edition_tag = "bundle_dlc"

    canonical_key = f"{platform}:{normalized_core}:{edition_tag}"
    return NormalizedInfo(
        platform=platform,
        clean_name=display_name,
        normalized_core=normalized_core,
        edition_tag=edition_tag,
        is_accessory=is_accessory,
        canonical_key=canonical_key,
    )

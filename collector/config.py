"""全局配置、平台映射、多商家元信息与请求头构造。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
WEB_DIR = BASE_DIR / "web"

DB_PATH = DATA_DIR / "prices.db"
SNAPSHOT_JSON_PATH = DATA_DIR / "snapshot.json"
SNAPSHOT_JS_PATH = DATA_DIR / "snapshot.js"
MOGU_CACHE_PATH = DATA_DIR / "mogu_catalog_cache.json"
MOGU_CACHE_TTL_SECONDS = 6 * 3600

DEFAULT_MIN_DELAY = 1.2
DEFAULT_MAX_DELAY = 2.0
DEFAULT_TIMEOUT = 15
DEFAULT_MAX_RETRIES = 2
DEFAULT_DETAIL_LIMIT = 10
DEFAULT_FALLBACK_PROXY_PORT = int(os.environ.get("CARD_FALLBACK_PROXY_PORT", "0") or 0)

WECHAT_MINIPROGRAM_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36 "
    "MicroMessenger/7.0.20.1781(0x6700143B) NetType/WIFI "
    "MiniProgramEnv/Windows WindowsWechat/WMPF"
)

PLATFORMS: Dict[str, Dict[str, object]] = {
    "NS": {"label": "Switch", "hailuo_cid": 1, "laolieren_platform": "switch", "hqs_brand_id": "1"},
    "NS2": {"label": "Switch 2", "hailuo_cid": 41, "laolieren_platform": "ns2", "hqs_brand_id": "260"},
    "PS4": {"label": "PS4", "hailuo_cid": 2, "laolieren_platform": "ps4", "hqs_brand_id": "2"},
    "PS5": {"label": "PS5", "hailuo_cid": 3, "laolieren_platform": "ps5", "hqs_brand_id": "214"},
}

MERCHANTS: Dict[str, Dict[str, object]] = {
    "hailuo": {
        "code": "hailuo",
        "name": "海螺电玩",
        "short_name": "海螺",
        "color": "#38bdf8",
        "requires_token": False,
        "settlement_mode": "consignment",
        "upfront_ratio": 0.8,
        "mode_label": "代售制",
        "risk_level": "normal",
        "risk_label": "",
        "risk_reason": "",
        "exclude_from_best_recycle": False,
    },
    "laolieren": {
        "code": "laolieren",
        "name": "老猎人电玩",
        "short_name": "老猎人",
        "color": "#fb923c",
        "requires_token": False,
        "risk_level": "normal",
        "risk_label": "",
        "risk_reason": "",
        "exclude_from_best_recycle": False,
    },
    "huoqiangshou": {
        "code": "huoqiangshou",
        "name": "火枪手电玩",
        "short_name": "火枪手",
        "color": "#f43f5e",
        "requires_token": False,
        "risk_level": "normal",
        "risk_label": "",
        "risk_reason": "",
        "exclude_from_best_recycle": False,
    },
    "hangzhouxizi": {
        "code": "hangzhouxizi",
        "name": "杭州西子",
        "short_name": "西子",
        "color": "#a78bfa",
        "requires_token": False,
        "risk_level": "normal",
        "risk_label": "",
        "risk_reason": "",
        "exclude_from_best_recycle": False,
    },
    "buerjia": {
        "code": "buerjia",
        "name": "不二家电玩",
        "short_name": "不二家",
        "color": "#2dd4bf",
        "requires_token": False,
        "risk_level": "normal",
        "risk_label": "",
        "risk_reason": "",
        "exclude_from_best_recycle": False,
    },
    "mogushijian": {
        "code": "mogushijian",
        "name": "蘑菇时间",
        "short_name": "蘑菇",
        "color": "#facc15",
        "requires_token": False,
        "risk_level": "normal",
        "risk_label": "",
        "risk_reason": "",
        "exclude_from_best_recycle": False,
    },
    "baibiandui": {
        "code": "baibiandui",
        "name": "百变兑",
        "short_name": "百变兑",
        "color": "#ef4444",
        "requires_token": True,
        "risk_level": "danger",
        "risk_label": "高危避雷",
        "risk_reason": "多起收到卡带后卡着不打款/严重拖款案例，已列为严重避雷商家；报价仅作行情摘录参考，已自动排除出最高回收推荐，切勿轻易寄卡。",
        "exclude_from_best_recycle": True,
    },
}

DEFAULT_MERCHANTS: List[str] = [
    "hailuo",
    "laolieren",
    "huoqiangshou",
    "hangzhouxizi",
    "buerjia",
    "mogushijian",
]

ALL_MERCHANTS: List[str] = DEFAULT_MERCHANTS + ["baibiandui"]


def get_merchant_risk(code: str) -> Dict[str, object]:
    meta = MERCHANTS.get(code, {})
    return {
        "risk_level": str(meta.get("risk_level") or "normal"),
        "risk_label": str(meta.get("risk_label") or ""),
        "risk_reason": str(meta.get("risk_reason") or ""),
        "exclude_from_best_recycle": bool(meta.get("exclude_from_best_recycle", False)),
    }


def is_danger_merchant(code: str) -> bool:
    return get_merchant_risk(code)["risk_level"] == "danger"


def is_excluded_from_best_recycle(code: str) -> bool:
    return bool(get_merchant_risk(code)["exclude_from_best_recycle"])


def get_active_default_merchants() -> List[str]:
    """返回默认启用商家列表；当配置 BAIBIANDUI_T 时一并摘录百变兑（带高危预警，且不参与最高回收推荐）。"""
    codes = list(DEFAULT_MERCHANTS)
    if os.environ.get("BAIBIANDUI_T", "").strip():
        codes.append("baibiandui")
    return codes


def build_hailuo_headers() -> Dict[str, str]:
    headers = {
        "User-Agent": WECHAT_MINIPROGRAM_UA,
        "appId": "wx7f7b845076caaf81",
        "Cb-lang": "zh-CN",
        "Referer": "https://servicewechat.com/wx7f7b845076caaf81/78/page-frame.html",
        "Accept": "application/json, text/plain, */*",
    }
    token = os.environ.get("HAILUO_TOKEN", "").strip()
    if token:
        if token.lower().startswith("bearer "):
            headers["Authori-zation"] = token
        else:
            headers["Authori-zation"] = f"Bearer {token}"
    return headers


def build_laolieren_headers(detail: bool = False) -> Dict[str, str]:
    referer = (
        "https://servicewechat.com/wxa50e5fd9fc4f0b66/184/page-frame.html"
        if detail
        else "https://servicewechat.com/wxa50e5fd9fc4f0b66/180/page-frame.html"
    )
    return {
        "User-Agent": WECHAT_MINIPROGRAM_UA,
        "Content-Type": "application/json",
        "Referer": referer,
        "Accept": "application/json, text/plain, */*",
    }


def build_huoqiangshou_headers() -> Dict[str, str]:
    return {
        "terminal": "WECHAT",
        "user-agent": WECHAT_MINIPROGRAM_UA,
        "xweb_xhr": "1",
        "referer": "https://servicewechat.com/wx0f883cb942dd9691/630/page-frame.html",
        "accept": "*/*",
    }


def build_hangzhouxizi_headers() -> Dict[str, str]:
    return {
        "content-type": "application/json",
        "referer": "https://xcx.hzxzdwsc.com",
        "user-agent": WECHAT_MINIPROGRAM_UA,
        "xweb_xhr": "1",
        "accept": "*/*",
    }


def build_buerjia_headers() -> Dict[str, str]:
    return {
        "content-type": "application/json",
        "referer": "https://bejdw.crystal-cloud.top/api/",
        "user-agent": WECHAT_MINIPROGRAM_UA,
        "xweb_xhr": "1",
        "accept": "*/*",
    }


def build_mogushijian_headers() -> Dict[str, str]:
    return {
        "content-type": "application/json",
        "alianame": "alia2",
        "accept": "*/*",
        "user-agent": WECHAT_MINIPROGRAM_UA,
        "referer": "https://servicewechat.com/wx95e68e4fbf89d3f7/3/page-frame.html",
    }


def build_baibiandui_headers(token: str) -> Dict[str, str]:
    return {
        "content-type": "application/json",
        "appid": "wx81ceaf48bed4bb56",
        "t": token,
        "user-agent": WECHAT_MINIPROGRAM_UA,
        "referer": "https://servicewechat.com/wx81ceaf48bed4bb56/4/page-frame.html",
        "accept": "*/*",
    }

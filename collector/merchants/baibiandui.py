"""百变兑适配器（可选 Token 渠道，环境变量 BAIBIANDUI_T）。"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from ..config import build_baibiandui_headers, get_merchant_risk
from ..db import today_ymd
from .base import BaseMerchant, safe_float

logger = logging.getLogger("card_price")

LIST_URL = "https://api.aemacross.com/goodsInfo/list"
DETAIL_URL = "https://api.aemacross.com/goodsInfo/findById"


class BaibianduiMerchant(BaseMerchant):
    code = "baibiandui"
    name = "百变兑"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.token = os.environ.get("BAIBIANDUI_T", "").strip()

    def search(self, keyword: str, platform: str = "NS", page: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
        if not self.token:
            logger.info("[%s] 未配置环境变量 BAIBIANDUI_T，已跳过", self.name)
            return []
        risk = get_merchant_risk(self.code)
        if risk["risk_level"] == "danger":
            logger.warning("[%s][%s] %s", self.name, risk["risk_label"], risk["risk_reason"])
        body = {
            "page": page,
            "limit": limit,
            "title": keyword,
            "parentId": "",
        }
        payload = self._request_json("POST", LIST_URL, headers=build_baibiandui_headers(self.token), json_body=body)
        data = payload.get("data") or {}
        rows = data.get("list") or data.get("rows") or (data if isinstance(data, list) else [])
        return rows if isinstance(rows, list) else []

    def fetch_detail(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        if not self.token:
            return None
        gid = list_item.get("id")
        if not gid:
            return None

        payload = self._request_json(
            "GET",
            DETAIL_URL,
            headers=build_baibiandui_headers(self.token),
            params={"id": str(gid)},
        )
        detail = payload.get("data") or list_item
        raw_name = str(detail.get("title") or list_item.get("title") or "").strip()
        if not raw_name:
            return None

        used_sale_price = safe_float(detail.get("replacementSecondHandPrice"))
        recycle_box = safe_float(detail.get("recycleSecondHandPrice"))
        recycle_bare = safe_float(detail.get("recycleBareCardPrice"))
        recycle_price = recycle_box if (recycle_box and recycle_box > 0) else -1.0
        is_recycle = 1 if recycle_price > 0 else 0

        skus: List[Dict[str, Any]] = [
            {
                "sku_id": f"{gid}-box",
                "sku_title": "二手盒装",
                "is_new": 0,
                "sale_price": used_sale_price,
                "stock": 0,
                "is_recycle": is_recycle,
                "day_sale": 0,
                "day_recycle": 0,
            }
        ]
        if recycle_bare and recycle_bare > 0:
            skus.append(
                {
                    "sku_id": f"{gid}-bare",
                    "sku_title": "裸卡回收",
                    "is_new": 0,
                    "sale_price": None,
                    "stock": 0,
                    "is_recycle": 1,
                    "day_sale": 0,
                    "day_recycle": 0,
                }
            )

        history: List[Dict[str, Any]] = []
        if used_sale_price and used_sale_price > 0:
            history.append(
                {
                    "ymd": today_ymd(),
                    "sku_title": "二手快照",
                    "price_type": "used_sale",
                    "price": used_sale_price,
                    "est_recycle_price": recycle_price if recycle_price > 0 else None,
                    "diff": 0,
                    "source": "snapshot",
                }
            )
        if recycle_price > 0:
            history.append(
                {
                    "ymd": today_ymd(),
                    "sku_title": "官方回收实价",
                    "price_type": "recycle",
                    "price": recycle_price,
                    "est_recycle_price": recycle_price,
                    "diff": 0,
                    "source": "snapshot",
                }
            )

        return {
            "merchant_code": self.code,
            "merchant_name": self.name,
            "store_item_id": str(gid),
            "raw_name": raw_name,
            "platform": platform.upper(),
            "alias": "",
            "keyword_hint": "",
            "used_sale_price": used_sale_price,
            "new_sale_price": None,
            "recycle_price": recycle_price,
            "recycle_internal_price": recycle_price,
            "in_diff": None,
            "out_diff": None,
            "is_recycle": is_recycle,
            "out_recycle": is_recycle,
            "stock": 0,
            "sales": 0,
            "recycle_count": 0,
            "recycle_remark": (
                f"[高危避雷：多起收卡后卡着不打款，仅作参考] 裸卡回收¥{recycle_bare:g}"
                if (recycle_bare and recycle_bare > 0)
                else "[高危避雷：多起收卡后卡着不打款，仅作行情参考，切勿轻易寄卡]"
            ),
            "price_note": "高危避雷(收卡不打款风险·仅摘录参考)",
            "raw_url": DETAIL_URL,
            "game_meta": {
                "title_en": "",
                "cover": str(detail.get("img") or detail.get("cover") or "").strip(),
                "language": "",
                "genres": "",
                "metacritic": "",
                "release_date": "",
                "developer": "",
                "brief": "",
            },
            "skus": skus,
            "history": history,
        }

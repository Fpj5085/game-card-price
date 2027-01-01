"""杭州西子适配器（无服务端平台过滤，查规格实价）。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..config import build_hangzhouxizi_headers
from ..db import today_ymd
from ..normalizer import detect_platform
from .base import BaseMerchant, safe_float, safe_int

logger = logging.getLogger("card_price")

LIST_URL = "https://xcx.hzxzdwsc.com/api/index/goods"
DETAIL_URL = "https://xcx.hzxzdwsc.com/api/index/detail"
GUIGE_URL = "https://xcx.hzxzdwsc.com/api/index/guige"


class HangzhouxiziMerchant(BaseMerchant):
    code = "hangzhouxizi"
    name = "杭州西子"

    def search(self, keyword: str, platform: str = "NS", page: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
        plat = platform.upper()
        body = {
            "name": keyword,
            "keyword": keyword,
            "page": page,
            "pageNum": page,
            "pageSize": limit,
        }
        logger.info("[%s] 搜索列表 platform=%s keyword=%r", self.name, plat, keyword)
        payload = self._request_json("POST", LIST_URL, headers=build_hangzhouxizi_headers(), json_body=body)
        if safe_int(payload.get("code"), 0) != 1:
            return []
        goods = (payload.get("data") or {}).get("goods") or []
        if not isinstance(goods, list):
            return []
        # 服务端不按平台过滤，本地按标题精准过滤
        filtered = [g for g in goods if isinstance(g, dict) and detect_platform(str(g.get("title") or ""), None) == plat]
        return filtered

    def parse_list_item(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        gid = list_item.get("id")
        if not gid:
            return None
        raw_name = str(list_item.get("title") or "").strip()
        if not raw_name:
            return None
        price = safe_float(list_item.get("price"))
        used_sale_price = price if (price is not None and price > 0) else None
        stock = safe_int(list_item.get("num"), 0)
        cover = str(list_item.get("image") or "")

        history: List[Dict[str, Any]] = []
        if used_sale_price is not None and used_sale_price > 0:
            history.append(
                {
                    "ymd": today_ymd(),
                    "sku_title": "列表参考快照",
                    "price_type": "used_sale",
                    "price": used_sale_price,
                    "est_recycle_price": None,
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
            "recycle_price": -1.0,
            "recycle_internal_price": -1.0,
            "in_diff": None,
            "out_diff": None,
            "is_recycle": 0,
            "out_recycle": 0,
            "stock": stock,
            "sales": 0,
            "recycle_count": 0,
            "recycle_remark": "",
            "price_note": "列表价(待刷新规格拿回收价)",
            "raw_url": LIST_URL,
            "game_meta": {
                "title_en": "",
                "cover": cover,
                "language": str(list_item.get("sm") or "").strip(),
                "genres": "",
                "metacritic": "",
                "release_date": "",
                "developer": "",
                "brief": "",
            },
            "skus": [],
            "history": history,
        }

    def fetch_detail(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        gid = list_item.get("id")
        if not gid:
            return None

        headers = build_hangzhouxizi_headers()
        logger.info("[%s] 拉取详情 id=%s title=%s", self.name, gid, list_item.get("title"))
        d_payload = self._request_json("POST", DETAIL_URL, headers=headers, json_body={"id": str(gid)})
        if safe_int(d_payload.get("code"), 0) != 1:
            return None

        data = d_payload.get("data") or {}
        goods = data.get("goods") or {}
        raw_name = str(goods.get("title") or list_item.get("title") or "").strip()
        if not raw_name:
            return None

        # 收集所有规格值，优先查含「二手」的规格，最多查 4 个
        gg_values: List[Dict[str, Any]] = []
        for group in data.get("guige") or []:
            if not isinstance(group, dict):
                continue
            for gv in group.get("gg_value") or []:
                if isinstance(gv, dict) and gv.get("bianma"):
                    gg_values.append(gv)

        gg_values.sort(key=lambda x: (0 if "二手" in str(x.get("title") or "") else 1, 0 if "盒" in str(x.get("title") or "") else 1))
        gg_values = gg_values[:4]

        skus: List[Dict[str, Any]] = []
        used_box_candidate: Optional[Dict[str, Any]] = None
        used_fallback_candidate: Optional[Dict[str, Any]] = None
        new_prices: List[float] = []
        total_stock = 0

        for gv in gg_values:
            bianma = str(gv.get("bianma"))
            title = str(gv.get("title") or bianma)
            is_new = 1 if "全新" in title else 0
            try:
                g_payload = self._request_json(
                    "POST",
                    GUIGE_URL,
                    headers=headers,
                    json_body={"id": str(gid), "guige": bianma},
                )
                gp = (g_payload.get("data") or {}).get("price") or {}
            except Exception as exc:
                logger.warning("[%s] 规格查询失败 id=%s bianma=%s: %s", self.name, gid, bianma, exc)
                continue

            sale_price = safe_float(gp.get("price"))
            hs1 = safe_float(gp.get("hs_price_1"))
            hs2 = safe_float(gp.get("hs_price_2"))
            stock = safe_int(gp.get("num"), 0)
            total_stock += stock
            is_rec = 1 if ((hs2 and hs2 > 0) or (hs1 and hs1 > 0)) else 0

            skus.append(
                {
                    "sku_id": str(gv.get("id") or bianma),
                    "sku_title": title,
                    "is_new": is_new,
                    "sale_price": sale_price if (sale_price and sale_price > 0) else None,
                    "stock": stock,
                    "is_recycle": is_rec,
                    "day_sale": 0,
                    "day_recycle": 0,
                }
            )

            cand = {"sale_price": sale_price, "hs1": hs1, "hs2": hs2, "title": title}
            if is_new == 1:
                if sale_price and sale_price > 0:
                    new_prices.append(sale_price)
            else:
                if "盒" in title and "简" not in title and "裸" not in title:
                    if used_box_candidate is None:
                        used_box_candidate = cand
                elif used_fallback_candidate is None:
                    used_fallback_candidate = cand

        chosen = used_box_candidate or used_fallback_candidate
        used_sale_price = None
        recycle_internal_price = -1.0
        recycle_price = -1.0

        if chosen:
            used_sale_price = chosen["sale_price"] if (chosen["sale_price"] and chosen["sale_price"] > 0) else None
            hs1 = chosen["hs1"]
            hs2 = chosen["hs2"]
            if hs1 and hs1 > 0:
                recycle_internal_price = round(hs1, 2)
            if hs2 and hs2 > 0:
                recycle_price = round(hs2, 2)
            elif hs1 and hs1 > 0:
                recycle_price = round(hs1, 2)
        else:
            fallback_p = safe_float(goods.get("price") or list_item.get("price"))
            used_sale_price = fallback_p if (fallback_p and fallback_p > 0) else None

        new_sale_price = min(new_prices) if new_prices else None
        is_recycle = 1 if (recycle_price > 0 or recycle_internal_price > 0) else 0
        out_recycle = 1 if recycle_price > 0 else 0
        in_diff = round(used_sale_price - recycle_internal_price, 2) if (used_sale_price and recycle_internal_price > 0) else None
        out_diff = round(used_sale_price - recycle_price, 2) if (used_sale_price and recycle_price > 0) else None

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

        images = goods.get("images") or []
        cover = str(images[0]) if (isinstance(images, list) and images) else str(list_item.get("image") or "")

        return {
            "merchant_code": self.code,
            "merchant_name": self.name,
            "store_item_id": str(gid),
            "raw_name": raw_name,
            "platform": platform.upper(),
            "alias": "",
            "keyword_hint": "",
            "used_sale_price": used_sale_price,
            "new_sale_price": new_sale_price,
            "recycle_price": recycle_price,
            "recycle_internal_price": recycle_internal_price,
            "in_diff": in_diff,
            "out_diff": out_diff,
            "is_recycle": is_recycle,
            "out_recycle": out_recycle,
            "stock": total_stock,
            "sales": 0,
            "recycle_count": 0,
            "recycle_remark": str(goods.get("xianzhi") or "").strip(),
            "price_note": "实价(官方规格报价)" if is_recycle else "暂不回收",
            "raw_url": DETAIL_URL,
            "game_meta": {
                "title_en": "",
                "cover": cover,
                "language": str(goods.get("sm") or list_item.get("sm") or "").strip(),
                "genres": str(goods.get("label") or "").strip(),
                "metacritic": "",
                "release_date": "",
                "developer": "",
                "brief": "",
            },
            "skus": skus,
            "history": history,
        }

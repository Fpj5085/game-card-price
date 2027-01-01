"""老猎人电玩适配器（已实测验证接口与字段）。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..config import PLATFORMS, build_laolieren_headers
from ..db import today_ymd
from .base import BaseMerchant, safe_float, safe_int

logger = logging.getLogger("card_price")

LIST_URL = "https://api.laolieren.com/v2/game/home"
DETAIL_URL = "https://api.laolieren.com/v2/game/detail"


class LaolierenMerchant(BaseMerchant):
    code = "laolieren"
    name = "老猎人电玩"

    def search(self, keyword: str, platform: str = "NS", page: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
        plat = platform.upper()
        if plat not in PLATFORMS:
            logger.warning("[%s] 不支持的平台: %s", self.name, platform)
            return []

        api_plat = str(PLATFORMS[plat]["laolieren_platform"])
        body = {
            "auth": "",
            "page": str(page),
            "app": "weixin",
            "filter": {
                "platform": api_plat,
                "keyword": keyword,
                "listorder": "metacritic_desc",
                "favorite": "",
                "genres": "",
                "preset": "",
            },
        }
        logger.info("[%s] 搜索列表 platform=%s keyword=%r page=%d", self.name, plat, keyword, page)
        data = self._request_json("POST", LIST_URL, headers=build_laolieren_headers(detail=False), json_body=body)
        if safe_int(data.get("status"), 0) != 1:
            logger.warning("[%s] 列表接口异常 status=%s msg=%s", self.name, data.get("status"), data.get("msg"))
            return []
        rows = data.get("rows")
        return rows if isinstance(rows, list) else []

    def _build_item(
        self,
        game_id: Any,
        row: Dict[str, Any],
        list_item: Dict[str, Any],
        raw_skus: List[Any],
        raw_prices: List[Any],
        platform: str,
        raw_url: str,
        from_list: bool = False,
    ) -> Optional[Dict[str, Any]]:
        raw_name = str(row.get("title") or list_item.get("title") or "").strip()
        if not raw_name:
            return None

        used_prices: List[float] = []
        new_prices: List[float] = []
        skus: List[Dict[str, Any]] = []
        total_stock = 0

        for s in raw_skus:
            if not isinstance(s, dict):
                continue
            is_new = 1 if str(s.get("is_new")) == "1" else 0
            s_price = safe_float(s.get("price"))
            qty = safe_int(s.get("quantity"), 0)
            total_stock += qty
            if s_price is not None and s_price > 0:
                if is_new == 0:
                    used_prices.append(s_price)
                else:
                    new_prices.append(s_price)
            skus.append(
                {
                    "sku_id": str(s.get("id") or s.get("title") or ""),
                    "sku_title": str(s.get("title") or ("全新" if is_new else "二手")),
                    "is_new": is_new,
                    "sale_price": s_price if (s_price is not None and s_price > 0) else None,
                    "stock": qty,
                    "is_recycle": 1 if (is_new == 0 and str(row.get("is_recycle")) == "1") else 0,
                    "day_sale": safe_int(s.get("day_sale"), 0),
                    "day_recycle": safe_int(s.get("day_recycle"), 0),
                }
            )

        if used_prices:
            used_sale_price: Optional[float] = min(used_prices)
        else:
            fallback = safe_float(row.get("price") or list_item.get("price"))
            used_sale_price = fallback if (fallback is not None and fallback > 0) else None

        new_sale_price: Optional[float] = min(new_prices) if new_prices else None

        is_recycle = 1 if str(row.get("is_recycle")) == "1" else 0
        out_recycle = 1 if str(row.get("is_outside")) == "1" else 0
        in_diff_raw = safe_float(row.get("inside_diff"))
        out_diff_raw = safe_float(row.get("outside_diff"))
        in_diff = abs(in_diff_raw) if in_diff_raw is not None else None
        out_diff = abs(out_diff_raw) if out_diff_raw is not None else None

        recycle_internal_price = -1.0
        recycle_price = -1.0
        if is_recycle == 1 and used_sale_price is not None and used_sale_price > 0:
            if in_diff is not None:
                recycle_internal_price = round(used_sale_price - in_diff, 2)
            if out_recycle == 1 and out_diff is not None:
                recycle_price = round(used_sale_price - out_diff, 2)
            price_note = (
                "列表推算(二手最低SKU-回收差价)" if from_list else "推算(二手最低SKU-回收差价)"
            )
        else:
            price_note = "暂不回收"

        # 解析上游历史价格曲线
        history: List[Dict[str, Any]] = []
        for hp in raw_prices:
            if not isinstance(hp, dict):
                continue
            ymd = str(hp.get("ymd") or "").strip()
            p_val = safe_float(hp.get("price"))
            if not ymd or p_val is None or p_val <= 0:
                continue
            sku_title = str(hp.get("sku_title") or "")
            price_type = "new_sale" if "全新" in sku_title else "used_sale"
            est_rp = None
            if price_type == "used_sale" and is_recycle == 1 and out_recycle == 1 and out_diff is not None:
                est_rp = round(p_val - out_diff, 2)
            diff_val = safe_float(hp.get("diff")) or 0.0
            history.append(
                {
                    "ymd": ymd,
                    "sku_title": sku_title,
                    "price_type": price_type,
                    "price": p_val,
                    "est_recycle_price": est_rp if (est_rp is not None and est_rp > 0) else None,
                    "diff": diff_val,
                    "source": "upstream",
                }
            )

        # 写入当日实时快照（避免当日无改价记录时缺少最新点）
        if used_sale_price is not None and used_sale_price > 0:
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
                        "sku_title": "外部回收估算",
                        "price_type": "recycle",
                        "price": recycle_price,
                        "est_recycle_price": recycle_price,
                        "diff": 0,
                        "source": "snapshot",
                    }
                )
        if new_sale_price is not None and new_sale_price > 0:
            history.append(
                {
                    "ymd": today_ymd(),
                    "sku_title": "全新快照",
                    "price_type": "new_sale",
                    "price": new_sale_price,
                    "est_recycle_price": None,
                    "diff": 0,
                    "source": "snapshot",
                }
            )

        raw_genres = row.get("genres") or list_item.get("genres") or ""
        if isinstance(raw_genres, list):
            genres = "、".join(str(x) for x in raw_genres if x)
        else:
            genres = str(raw_genres).strip()

        return {
            "merchant_code": self.code,
            "merchant_name": self.name,
            "store_item_id": str(game_id),
            "raw_name": raw_name,
            "platform": platform.upper(),
            "alias": str(row.get("alias") or "").strip(),
            "keyword_hint": str(row.get("keyword") or "").strip(),
            "used_sale_price": used_sale_price,
            "new_sale_price": new_sale_price,
            "recycle_price": recycle_price,
            "recycle_internal_price": recycle_internal_price,
            "in_diff": in_diff,
            "out_diff": out_diff,
            "is_recycle": is_recycle,
            "out_recycle": out_recycle,
            "stock": total_stock,
            "sales": safe_int(row.get("year_sold"), 0),
            "recycle_count": safe_int(row.get("month_recycle"), 0),
            "recycle_remark": str(row.get("recycle_remark") or "").strip(),
            "price_note": price_note,
            "raw_url": raw_url,
            "game_meta": {
                "title_en": str(row.get("title_en") or "").strip(),
                "cover": str(row.get("cover") or list_item.get("cover") or "").strip(),
                "language": str(row.get("language") or list_item.get("language") or "").strip(),
                "genres": genres,
                "metacritic": str(row.get("metacritic") or list_item.get("metacritic") or "").strip(),
                "release_date": str(row.get("fashou_date") or list_item.get("fashou_date") or "").strip(),
                "developer": str(row.get("developer") or "").strip(),
                "brief": str(row.get("brief") or "").strip(),
            },
            "skus": skus,
            "history": history,
        }

    def parse_list_item(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        game_id = list_item.get("id")
        if not game_id:
            return None
        raw_skus = list_item.get("skus") or []
        return self._build_item(
            game_id=game_id,
            row=list_item,
            list_item=list_item,
            raw_skus=raw_skus if isinstance(raw_skus, list) else [],
            raw_prices=[],
            platform=platform,
            raw_url=LIST_URL,
            from_list=True,
        )

    def fetch_detail(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        game_id = list_item.get("id")
        if not game_id:
            return None

        body = {
            "auth": "",
            "app": "weixin",
            "id": str(game_id),
        }
        logger.info("[%s] 拉取详情 id=%s title=%s", self.name, game_id, list_item.get("title"))
        data = self._request_json("POST", DETAIL_URL, headers=build_laolieren_headers(detail=True), json_body=body)
        if safe_int(data.get("status"), 0) != 1:
            logger.warning("[%s] 详情接口异常 id=%s status=%s", self.name, game_id, data.get("status"))
            return None

        row = data.get("row") or {}
        raw_skus = data.get("skus") or []
        raw_prices = data.get("prices") or []
        return self._build_item(
            game_id=game_id,
            row=row,
            list_item=list_item,
            raw_skus=raw_skus if isinstance(raw_skus, list) else [],
            raw_prices=raw_prices if isinstance(raw_prices, list) else [],
            platform=platform,
            raw_url=DETAIL_URL,
            from_list=False,
        )

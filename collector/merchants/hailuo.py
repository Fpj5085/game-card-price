"""海螺电玩适配器（以 /api/product/recycle 真实代售扣费口径为准）。"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional

from ..config import PLATFORMS, build_hailuo_headers
from ..db import today_ymd
from .base import BaseMerchant, safe_float, safe_int

logger = logging.getLogger("card_price")

RECYCLE_LIST_URL = "https://hailuo.dwzjd.com/api/product/recycle"
LIST_URL = "https://hailuo.dwzjd.com/api/products"
DETAIL_URL_TPL = "https://hailuo.dwzjd.com/api/product/detail/{item_id}"


def _is_accessory_low_price(price: Optional[float], max_price: Optional[float]) -> bool:
    """识别同一商品下把低价配件混作最低价的情况（如 Switch Sports 9元绑腿 vs 210元卡带）。"""
    if price is None or max_price is None:
        return False
    return price < 30 and max_price >= 100 and max_price >= price * 5


class HailuoMerchant(BaseMerchant):
    code = "hailuo"
    name = "海螺电玩"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.has_token = bool(os.environ.get("HAILUO_TOKEN", "").strip())

    def search(self, keyword: str, platform: str = "NS", page: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
        """主搜索入口改用 /api/product/recycle：直接返回真实 price、in_diff、out_diff、is_recycle、out_recycle。"""
        plat = platform.upper()
        if plat not in PLATFORMS:
            logger.warning("[%s] 不支持的平台: %s", self.name, platform)
            return []

        cid = PLATFORMS[plat]["hailuo_cid"]
        params = {
            "cid": cid,
            "keyword": keyword,
            "page": page,
            "limit": limit,
        }
        headers = dict(build_hailuo_headers(), **{"Form-type": "routine"})
        logger.info("[%s] 搜索代售回收列表 platform=%s keyword=%r page=%d", self.name, plat, keyword, page)
        data = self._request_json("GET", RECYCLE_LIST_URL, headers=headers, params=params)
        if data.get("status") != 200:
            logger.warning("[%s] recycle 列表异常 status=%s msg=%s", self.name, data.get("status"), data.get("msg"))
            return []
        rows = data.get("data")
        return rows if isinstance(rows, list) else []

    def _lookup_recycle_row(self, item_id: str, raw_name: str, platform: str) -> Optional[Dict[str, Any]]:
        """单款刷新未携带 recycle 列表项时，按关键词反查 /api/product/recycle 获取真实售价与 out_diff。"""
        clean_kw = re.sub(r"^(?:NS2|NS1|NS|PS5|PS4|Switch)\s*", "", raw_name, flags=re.IGNORECASE).strip()
        clean_kw = re.sub(r"[（(【\[].*?[）)】\]]", "", clean_kw).strip()
        tokens = [t for t in re.split(r"\s+", clean_kw) if len(t) >= 2]
        candidates = []
        if clean_kw:
            candidates.append(clean_kw[:12])
        if tokens:
            candidates.append(tokens[-1])
            if tokens[0] != tokens[-1]:
                candidates.append(tokens[0])

        seen_kw: set[str] = set()
        for kw in candidates:
            if not kw or kw in seen_kw:
                continue
            seen_kw.add(kw)
            rows = self.search(keyword=kw, platform=platform, page=1, limit=20)
            for r in rows:
                if str(r.get("id")) == str(item_id):
                    return r
        return None

    def _calc_prices(
        self,
        used_sale_price: Optional[float],
        max_price: Optional[float],
        is_recycle: int,
        out_recycle: int,
        in_diff: Optional[float],
        out_diff: Optional[float],
        has_explicit_sku_price: bool = False,
    ) -> tuple[Optional[float], float, float, str]:
        if _is_accessory_low_price(used_sale_price, max_price):
            return None, -1.0, -1.0, "最低规格疑为配件(已略)"

        recycle_internal = -1.0
        recycle_out = -1.0
        if is_recycle == 1 and used_sale_price is not None and used_sale_price > 0:
            if in_diff is not None:
                val = round(used_sale_price - abs(in_diff), 2)
                if val > 0:
                    recycle_internal = val
            if out_recycle == 1 and out_diff is not None:
                val = round(used_sale_price - abs(out_diff), 2)
                if val > 0:
                    recycle_out = val
            fee_parts = []
            if out_recycle == 1 and out_diff is not None:
                fee_parts.append(f"外购代售费¥{abs(out_diff):g}")
            if in_diff is not None:
                fee_parts.append(f"本店¥{abs(in_diff):g}")
            fee_txt = "/".join(fee_parts)
            prefix = "代售制(Token实价" if has_explicit_sku_price else "代售制(到仓付约80%·售出结20%"
            note = f"{prefix}·{fee_txt})" if fee_txt else f"{prefix})"
        else:
            note = "暂不回收"
        return used_sale_price, recycle_out, recycle_internal, note

    def parse_list_item(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        item_id = list_item.get("id")
        if not item_id:
            return None
        raw_name = str(list_item.get("store_name") or "").strip()
        if not raw_name:
            return None

        price = safe_float(list_item.get("price"))
        max_price = safe_float(list_item.get("max_price"))
        raw_used = price if (price is not None and price > 0) else None
        is_recycle = safe_int(list_item.get("is_recycle"), 0)
        out_recycle = safe_int(list_item.get("out_recycle"), 0)
        in_diff = safe_float(list_item.get("in_diff"))
        out_diff = safe_float(list_item.get("out_diff"))

        used_sale_price, recycle_price, recycle_internal_price, price_note = self._calc_prices(
            raw_used, max_price, is_recycle, out_recycle, in_diff, out_diff, has_explicit_sku_price=False
        )

        # attrs 里直接带各规格库存
        attrs = list_item.get("attrs") or []
        if isinstance(attrs, list) and attrs:
            stock = sum(safe_int(a.get("stock"), 0) for a in attrs if isinstance(a, dict))
        else:
            stock = safe_int(list_item.get("stock"), 0)
        sales = safe_int(list_item.get("sales"), 0)
        labels = list_item.get("label_list") or []
        genres = "、".join(str(lb.get("name")) for lb in labels if isinstance(lb, dict) and lb.get("name"))
        cover = str(list_item.get("cover") or list_item.get("image") or "")

        history: List[Dict[str, Any]] = []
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
                        "sku_title": "外购代售到手估算",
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
            "store_item_id": str(item_id),
            "raw_name": raw_name,
            "platform": platform.upper(),
            "alias": "",
            "keyword_hint": "",
            "used_sale_price": used_sale_price,
            "new_sale_price": None,
            "recycle_price": recycle_price,
            "recycle_internal_price": recycle_internal_price,
            "in_diff": abs(in_diff) if in_diff is not None else None,
            "out_diff": abs(out_diff) if out_diff is not None else None,
            "is_recycle": is_recycle,
            "out_recycle": out_recycle,
            "stock": stock,
            "sales": sales,
            "recycle_count": 0,
            "recycle_remark": "",
            "price_note": price_note,
            "raw_url": RECYCLE_LIST_URL,
            "game_meta": {
                "title_en": "",
                "cover": cover,
                "language": str(list_item.get("language") or "").strip(),
                "genres": genres,
                "metacritic": "",
                "release_date": "",
                "developer": "",
                "brief": "",
            },
            "skus": [],
            "history": history,
        }

    def fetch_detail(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        item_id = list_item.get("id")
        if not item_id:
            return None

        # 若缺少 recycle 接口给出的真实 price / out_diff（如单款刷新场景），先反查 recycle 接口
        recycle_row = list_item
        if list_item.get("out_diff") is None or list_item.get("price") is None:
            looked_up = self._lookup_recycle_row(str(item_id), str(list_item.get("store_name") or ""), platform)
            if looked_up:
                recycle_row = looked_up

        url = DETAIL_URL_TPL.format(item_id=item_id)
        logger.info("[%s] 拉取详情 id=%s name=%s", self.name, item_id, recycle_row.get("store_name") or list_item.get("store_name"))
        payload = self._request_json("GET", url, headers=build_hailuo_headers())
        if payload.get("status") != 200:
            logger.warning("[%s] 详情接口异常 id=%s status=%s", self.name, item_id, payload.get("status"))
            return self.parse_list_item(recycle_row, platform=platform) if recycle_row.get("price") else None

        data = payload.get("data") or {}
        store_info = data.get("storeInfo") or {}
        product_value = data.get("productValue") or {}
        upstream_history = data.get("history_price") or []

        raw_name = str(store_info.get("store_name") or recycle_row.get("store_name") or "").strip()
        if not raw_name:
            return None

        list_price = safe_float(recycle_row.get("price"))
        max_price = safe_float(recycle_row.get("max_price"))
        store_price = safe_float(store_info.get("price"))

        explicit_used_prices: List[float] = []
        explicit_new_prices: List[float] = []
        has_explicit_sku_price = False

        pv_entries = product_value.items() if isinstance(product_value, dict) else []
        for _, v in pv_entries:
            if not isinstance(v, dict):
                continue
            pv_price = safe_float(v.get("price"))
            if pv_price is not None and pv_price > 0:
                has_explicit_sku_price = True
                if safe_int(v.get("is_recycle"), 0) == 1:
                    explicit_used_prices.append(pv_price)
                else:
                    explicit_new_prices.append(pv_price)

        if explicit_used_prices:
            raw_used = min(explicit_used_prices)
        elif store_price is not None and store_price > 0:
            raw_used = store_price
        elif list_price is not None and list_price > 0:
            raw_used = list_price
        else:
            raw_used = None

        new_sale_price = min(explicit_new_prices) if explicit_new_prices else None

        # 关键口径：/api/product/detail 的 out_diff 经常偏小 5~10 元，以 /api/product/recycle 为准
        rec_in_diff = safe_float(recycle_row.get("in_diff"))
        rec_out_diff = safe_float(recycle_row.get("out_diff"))
        det_in_diff = safe_float(store_info.get("in_diff"))
        det_out_diff = safe_float(store_info.get("out_diff"))

        in_diff = rec_in_diff if rec_in_diff is not None else det_in_diff
        out_diff = rec_out_diff if rec_out_diff is not None else det_out_diff
        if rec_out_diff is not None and det_out_diff is not None:
            out_diff = max(abs(rec_out_diff), abs(det_out_diff))
        if rec_in_diff is not None and det_in_diff is not None:
            in_diff = max(abs(rec_in_diff), abs(det_in_diff))

        is_recycle = safe_int(recycle_row.get("is_recycle"), safe_int(store_info.get("is_recycle"), 0))
        out_recycle = safe_int(recycle_row.get("out_recycle"), safe_int(store_info.get("out_recycle"), 0))

        used_sale_price, recycle_price, recycle_internal_price, price_note = self._calc_prices(
            raw_used, max_price, is_recycle, out_recycle, in_diff, out_diff, has_explicit_sku_price=has_explicit_sku_price
        )

        # 构建 SKU 列表
        skus: List[Dict[str, Any]] = []
        total_stock = 0
        for k, v in (product_value.items() if isinstance(product_value, dict) else []):
            if not isinstance(v, dict):
                continue
            sku_is_recycle = safe_int(v.get("is_recycle"), 0)
            is_new = 0 if sku_is_recycle == 1 else 1
            stock = safe_int(v.get("product_stock"), safe_int(v.get("stock"), 0))
            total_stock += stock
            pv_price = safe_float(v.get("price"))
            sale_price = pv_price if (pv_price is not None and pv_price > 0) else (used_sale_price if is_new == 0 else None)
            skus.append(
                {
                    "sku_id": str(v.get("id") or k),
                    "sku_title": str(v.get("suk") or k),
                    "is_new": is_new,
                    "sale_price": sale_price,
                    "stock": stock,
                    "is_recycle": sku_is_recycle,
                    "day_sale": 0,
                    "day_recycle": 0,
                }
            )

        if not skus:
            attrs = recycle_row.get("attrs") or []
            if isinstance(attrs, list) and attrs:
                total_stock = sum(safe_int(a.get("stock"), 0) for a in attrs if isinstance(a, dict))
            elif recycle_row.get("stock") is not None:
                total_stock = safe_int(recycle_row.get("stock"), 0)

        history: List[Dict[str, Any]] = []
        if isinstance(upstream_history, list):
            for hp in upstream_history:
                if not isinstance(hp, dict):
                    continue
                ymd = str(hp.get("date") or hp.get("ymd") or "").strip()
                val = safe_float(hp.get("value") if hp.get("value") is not None else hp.get("price"))
                if not ymd or val is None or val <= 0:
                    continue
                est_rp = None
                if is_recycle == 1 and out_recycle == 1 and out_diff is not None:
                    est_rp = round(val - abs(out_diff), 2)
                history.append(
                    {
                        "ymd": ymd,
                        "sku_title": "二手",
                        "price_type": "used_sale",
                        "price": val,
                        "est_recycle_price": est_rp if (est_rp is not None and est_rp > 0) else None,
                        "diff": 0,
                        "source": "upstream",
                    }
                )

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
                        "sku_title": "外购代售到手估算",
                        "price_type": "recycle",
                        "price": recycle_price,
                        "est_recycle_price": recycle_price,
                        "diff": 0,
                        "source": "snapshot",
                    }
                )

        labels = store_info.get("label_list") or recycle_row.get("label_list") or []
        genres = "、".join(str(lb.get("name")) for lb in labels if isinstance(lb, dict) and lb.get("name"))

        cover = str(store_info.get("cover") or store_info.get("image") or recycle_row.get("cover") or recycle_row.get("image") or "")
        alias = str(store_info.get("alias") or "").strip()
        keyword_hint = str(store_info.get("keyword") or "").strip()

        return {
            "merchant_code": self.code,
            "merchant_name": self.name,
            "store_item_id": str(item_id),
            "raw_name": raw_name,
            "platform": platform.upper(),
            "alias": alias,
            "keyword_hint": keyword_hint,
            "used_sale_price": used_sale_price,
            "new_sale_price": new_sale_price,
            "recycle_price": recycle_price,
            "recycle_internal_price": recycle_internal_price,
            "in_diff": abs(in_diff) if in_diff is not None else None,
            "out_diff": abs(out_diff) if out_diff is not None else None,
            "is_recycle": is_recycle,
            "out_recycle": out_recycle,
            "stock": total_stock,
            "sales": safe_int(store_info.get("sales"), safe_int(recycle_row.get("sales"), 0)),
            "recycle_count": safe_int(store_info.get("recycles"), 0),
            "recycle_remark": str(store_info.get("recycle_tip") or "").strip(),
            "price_note": price_note,
            "raw_url": url,
            "game_meta": {
                "title_en": "",
                "cover": cover,
                "language": str(store_info.get("language") or recycle_row.get("language") or "").strip(),
                "genres": genres,
                "metacritic": str(store_info.get("score") or "").strip(),
                "release_date": "",
                "developer": "",
                "brief": "",
            },
            "skus": skus,
            "history": history,
        }

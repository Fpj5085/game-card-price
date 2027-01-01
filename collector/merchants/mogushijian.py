"""蘑菇时间适配器（全量目录本地 6 小时缓存 + 纯官方回收实价）。"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

from ..config import MOGU_CACHE_PATH, MOGU_CACHE_TTL_SECONDS, build_mogushijian_headers
from ..db import today_ymd
from .base import BaseMerchant, safe_float, safe_int

logger = logging.getLogger("card_price")

CATALOG_URL = "https://api.zhualegezhua.cn/alia/used/recycle/cardsList"


class MogushijianMerchant(BaseMerchant):
    code = "mogushijian"
    name = "蘑菇时间"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        # 目录翻页更温柔：默认 0.7~1.1s
        self.limiter.min_delay = min(self.limiter.min_delay, 0.7)
        self.limiter.max_delay = min(self.limiter.max_delay, 1.1)

    def _load_catalog(self) -> List[Dict[str, Any]]:
        if not self.refresh_cache and MOGU_CACHE_PATH.exists():
            try:
                cached = json.loads(MOGU_CACHE_PATH.read_text(encoding="utf-8"))
                fetched_at = float(cached.get("fetched_at") or 0)
                items = cached.get("items") or []
                if items and (time.time() - fetched_at) < MOGU_CACHE_TTL_SECONDS:
                    logger.info("[%s] 命中本地目录缓存（%d 条，TTL 6h）", self.name, len(items))
                    return items
            except Exception as exc:
                logger.warning("[%s] 读取缓存失败，将重新拉取: %s", self.name, exc)

        logger.info("[%s] 拉取全量回收目录（上限 30 页）…", self.name)
        items: List[Dict[str, Any]] = []
        headers = build_mogushijian_headers()
        for page in range(1, 31):
            payload = self._request_json("POST", CATALOG_URL, headers=headers, json_body={"page": page})
            rows = payload.get("list") or []
            if not isinstance(rows, list) or not rows:
                break
            items.extend(rows)
            if not payload.get("hasMore"):
                logger.info("[%s] 目录拉取完毕，共 %d 页 / %d 条", self.name, page, len(items))
                break

        if items:
            MOGU_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            MOGU_CACHE_PATH.write_text(
                json.dumps({"fetched_at": time.time(), "items": items}, ensure_ascii=False),
                encoding="utf-8",
            )
        return items

    def search(self, keyword: str, platform: str = "NS", page: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
        plat = platform.upper()
        if plat not in ("NS", "NS2"):
            return []
        target_gen = 1 if plat == "NS" else 2
        kw = keyword.strip().lower()
        catalog = self._load_catalog()

        matched: List[Dict[str, Any]] = []
        for item in catalog:
            if not isinstance(item, dict):
                continue
            gen = safe_int(item.get("generationType"), 1)
            if gen != target_gen:
                continue
            name = str(item.get("name") or "")
            en_name = str(item.get("enName") or "")
            if not kw or kw in name.lower() or kw in en_name.lower():
                matched.append(item)
        return matched[:limit]

    def parse_list_item(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        return self.fetch_detail(list_item, platform=platform)

    def fetch_detail(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        cid = list_item.get("cardsId")
        if not cid:
            return None

        raw_name = str(list_item.get("name") or "").strip()
        if not raw_name:
            return None

        rp = safe_float(list_item.get("price"))
        recycle_price = round(rp, 2) if (rp is not None and rp > 0) else -1.0
        is_recycle = 1 if recycle_price > 0 else 0

        gen = safe_int(list_item.get("generationType"), 1)
        plat = "NS2" if gen == 2 else "NS"

        skus = [
            {
                "sku_id": f"{cid}-recycle-box",
                "sku_title": "二手盒装回收",
                "is_new": 0,
                "sale_price": None,
                "stock": 0,
                "is_recycle": is_recycle,
                "day_sale": 0,
                "day_recycle": 0,
            }
        ]

        history: List[Dict[str, Any]] = []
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

        cats = list_item.get("categories") or []
        genres = "、".join(str(x) for x in cats if x) if isinstance(cats, list) else str(cats)

        return {
            "merchant_code": self.code,
            "merchant_name": self.name,
            "store_item_id": str(cid),
            "raw_name": raw_name,
            "platform": plat,
            "alias": str(list_item.get("enName") or "").strip(),
            "keyword_hint": "",
            "used_sale_price": None,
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
            "recycle_remark": "仅提供回收报价",
            "price_note": "纯回收报价(官方实价)" if is_recycle else "暂不回收",
            "raw_url": CATALOG_URL,
            "game_meta": {
                "title_en": str(list_item.get("enName") or "").strip(),
                "cover": str(list_item.get("icon") or "").strip(),
                "language": "",
                "genres": genres,
                "metacritic": "",
                "release_date": "",
                "developer": "",
                "brief": "",
            },
            "skus": skus,
            "history": history,
        }

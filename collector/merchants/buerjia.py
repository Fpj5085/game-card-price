"""不二家电玩适配器（盒装/裸卡售价 + 本店/外部回收差价）。"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from ..config import build_buerjia_headers
from ..db import today_ymd
from ..normalizer import detect_platform
from .base import BaseMerchant, safe_float

logger = logging.getLogger("card_price")

BASE_HOST = "https://bejdw.crystal-cloud.top"
LIST_URL = f"{BASE_HOST}/api/games/list"
DETAIL_URL = f"{BASE_HOST}/api/games/detail"

BRACKET_REMARK_RE = re.compile(r"[（(]([^）)]*(?:不收|无中文|停收|暂不|日版|限)[^）)]*)[）)]")


class BuerjiaMerchant(BaseMerchant):
    code = "buerjia"
    name = "不二家电玩"

    def search(self, keyword: str, platform: str = "NS", page: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
        plat = platform.upper()
        body = {
            "search": keyword,
            "page": page,
            "pageNum": page,
            "pageSize": limit,
            "limit": limit,
        }
        logger.info("[%s] 搜索列表 platform=%s keyword=%r", self.name, plat, keyword)
        payload = self._request_json("POST", LIST_URL, headers=build_buerjia_headers(), json_body=body)
        if int(payload.get("code") or 0) != 1:
            return []
        rows = (payload.get("data") or {}).get("data") or []
        if not isinstance(rows, list):
            return []
        return [r for r in rows if isinstance(r, dict) and detect_platform(str(r.get("name") or ""), None) == plat]

    def _build_item(
        self,
        gid: Any,
        detail: Dict[str, Any],
        list_item: Dict[str, Any],
        platform: str,
        raw_url: str,
        from_list: bool = False,
    ) -> Optional[Dict[str, Any]]:
        raw_name = str(detail.get("name") or list_item.get("name") or "").strip()
        if not raw_name:
            return None

        box_price = safe_float(detail.get("box") or list_item.get("box"))
        nobox_price = safe_float(detail.get("nobox") or list_item.get("nobox"))
        taobao_diff = safe_float(detail.get("taobao") or list_item.get("taobao"))
        notaobao_diff = safe_float(detail.get("notaobao") or list_item.get("notaobao"))

        remarks = BRACKET_REMARK_RE.findall(raw_name)
        recycle_remark = "；".join(remarks)
        full_stop_recycle = any(w in raw_name for w in ("暂不回收", "停收", "全版本不收"))

        in_diff = abs(taobao_diff) if taobao_diff is not None else None
        out_diff = abs(notaobao_diff) if notaobao_diff is not None else None

        is_recycle = 0 if (full_stop_recycle or not box_price or box_price <= 0) else 1
        out_recycle = is_recycle if (out_diff is not None) else 0

        recycle_internal_price = -1.0
        recycle_price = -1.0
        if is_recycle and box_price and box_price > 0:
            if in_diff is not None:
                recycle_internal_price = round(box_price - in_diff, 2)
            if out_diff is not None:
                recycle_price = round(box_price - out_diff, 2)

        skus: List[Dict[str, Any]] = []
        if box_price and box_price > 0:
            skus.append(
                {
                    "sku_id": f"{gid}-box",
                    "sku_title": "二手盒装",
                    "is_new": 0,
                    "sale_price": box_price,
                    "stock": 0,
                    "is_recycle": is_recycle,
                    "day_sale": 0,
                    "day_recycle": 0,
                }
            )
        if nobox_price and nobox_price > 0:
            skus.append(
                {
                    "sku_id": f"{gid}-nobox",
                    "sku_title": "二手裸卡",
                    "is_new": 0,
                    "sale_price": nobox_price,
                    "stock": 0,
                    "is_recycle": is_recycle,
                    "day_sale": 0,
                    "day_recycle": 0,
                }
            )

        history: List[Dict[str, Any]] = []
        if box_price and box_price > 0:
            history.append(
                {
                    "ymd": today_ymd(),
                    "sku_title": "二手快照",
                    "price_type": "used_sale",
                    "price": box_price,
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

        # 封面处理（相对路径补全 OSS 前缀）
        cover = ""
        img_list = detail.get("gameimages_list")
        if isinstance(img_list, list) and img_list:
            raw_first = str(img_list[0]).strip()
            cover = raw_first if raw_first.startswith("http") else f"{BASE_HOST}{raw_first}" if raw_first.startswith("/") else f"https://bejdw.oss.crystal-cloud.top/{raw_first}"
        else:
            raw_img = str(detail.get("gameimages") or list_item.get("gameimages") or "").strip()
            if raw_img:
                if raw_img.startswith("http"):
                    cover = raw_img
                elif raw_img.startswith("/"):
                    cover = f"https://bejdw.oss.crystal-cloud.top{raw_img}"
                else:
                    cover = f"https://bejdw.oss.crystal-cloud.top/{raw_img}"

        tags = detail.get("tags_list") or []
        genres = "、".join(str(x) for x in tags if x) if isinstance(tags, list) else str(tags)
        langs = detail.get("language_list") or []
        language = "、".join(str(x) for x in langs if x) if isinstance(langs, list) else str(langs)

        return {
            "merchant_code": self.code,
            "merchant_name": self.name,
            "store_item_id": str(gid),
            "raw_name": raw_name,
            "platform": platform.upper(),
            "alias": "",
            "keyword_hint": "",
            "used_sale_price": box_price if (box_price and box_price > 0) else None,
            "new_sale_price": None,
            "recycle_price": recycle_price,
            "recycle_internal_price": recycle_internal_price,
            "in_diff": in_diff,
            "out_diff": out_diff,
            "is_recycle": is_recycle,
            "out_recycle": out_recycle,
            "stock": 0,
            "sales": 0,
            "recycle_count": 0,
            "recycle_remark": recycle_remark,
            "price_note": ("列表推算(盒装价-回收差价)" if from_list else "推算(盒装价-回收差价)") if is_recycle else "暂不回收",
            "raw_url": raw_url,
            "game_meta": {
                "title_en": "",
                "cover": cover,
                "language": language,
                "genres": genres,
                "metacritic": "",
                "release_date": "",
                "developer": "",
                "brief": "",
            },
            "skus": skus,
            "history": history,
        }

    def parse_list_item(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        gid = list_item.get("id")
        if not gid:
            return None
        return self._build_item(
            gid=gid,
            detail=list_item,
            list_item=list_item,
            platform=platform,
            raw_url=LIST_URL,
            from_list=True,
        )

    def fetch_detail(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        gid = list_item.get("id")
        if not gid:
            return None

        logger.info("[%s] 拉取详情 id=%s name=%s", self.name, gid, list_item.get("name"))
        d_payload = self._request_json(
            "POST",
            DETAIL_URL,
            headers=build_buerjia_headers(),
            json_body={"id": str(gid)},
        )
        detail = (d_payload.get("data") or {}) if int(d_payload.get("code") or 0) == 1 else list_item
        return self._build_item(
            gid=gid,
            detail=detail,
            list_item=list_item,
            platform=platform,
            raw_url=DETAIL_URL,
            from_list=False,
        )

"""火枪手电玩适配器（3 接口串联：详情 + 回收估价问卷 + 历史价曲线）。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..config import PLATFORMS, build_huoqiangshou_headers
from ..db import today_ymd
from .base import BaseMerchant, safe_float, safe_int

logger = logging.getLogger("card_price")

LIST_URL = "https://api.xiamenhuoqiangshou.com/seller/category/getProductInfoPage"
DETAIL_URL = "https://api.xiamenhuoqiangshou.com/seller/sellerProduct/getProductDetail"
QUESTION_URL = "https://api.xiamenhuoqiangshou.com/seller/sellerProduct/getProductApprizeQuestion"
HISTORY_URL = "https://api.xiamenhuoqiangshou.com/seller/sellerProduct/getProductPriceHistory"


class HuoqiangshouMerchant(BaseMerchant):
    code = "huoqiangshou"
    name = "火枪手电玩"

    def search(self, keyword: str, platform: str = "NS", page: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
        plat = platform.upper()
        brand_id = str(PLATFORMS.get(plat, {}).get("hqs_brand_id", ""))
        form = {
            "pageNumber": str(page),
            "pageNum": str(page),
            "pageSize": str(limit),
            "brandId": brand_id,
            "productType": "CARD",
            "productName": keyword,
            "monthSale": "",
            "stockNum": "",
            "supportChinese": "",
            "screenPrice": "",
            "timeSort": "",
            "startPrice": "0",
            "endPrice": "999",
            "linkStatus": "",
            "gameType": "",
        }
        logger.info("[%s] 搜索列表 platform=%s brandId=%s keyword=%r", self.name, plat, brand_id, keyword)
        payload = self._request_json(
            "POST",
            LIST_URL,
            headers=build_huoqiangshou_headers(),
            data=form,
            retry_empty_body=True,
        )
        data = payload.get("data") or {}
        rows = data.get("rows")
        return rows if isinstance(rows, list) else []

    def parse_list_item(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        pid = list_item.get("id")
        if not pid:
            return None
        raw_name = str(list_item.get("productName") or "").strip()
        if not raw_name:
            return None
        used_sale_price = safe_float(list_item.get("retailPrice"))
        if used_sale_price is not None and used_sale_price <= 0:
            used_sale_price = None
        recycling_status = str(list_item.get("recyclingStatus") or "").upper()
        is_recycle = 1 if recycling_status == "NORMAL" else 0
        # 列表接口仅含未扣减前的基准价（通常等于零售价），不作为外部回收价写入，待详情+问卷计算精确回收价
        recycle_price = -1.0
        stock = safe_int(list_item.get("availableStock"), safe_int(list_item.get("stockNum"), 0))
        sales = safe_int(list_item.get("monthSale"), 0)

        history: List[Dict[str, Any]] = []
        if used_sale_price is not None and used_sale_price > 0:
            history.append(
                {
                    "ymd": today_ymd(),
                    "sku_title": "二手列表快照",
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
            "store_item_id": str(pid),
            "raw_name": raw_name,
            "platform": platform.upper(),
            "alias": str(list_item.get("productEnglishName") or "").strip(),
            "keyword_hint": "",
            "used_sale_price": used_sale_price,
            "new_sale_price": None,
            "recycle_price": recycle_price,
            "recycle_internal_price": -1.0,
            "in_diff": None,
            "out_diff": None,
            "is_recycle": is_recycle,
            "out_recycle": 0,
            "stock": stock,
            "sales": sales,
            "recycle_count": 0,
            "recycle_remark": "",
            "price_note": "列表价(待刷新问卷拿回收价)" if is_recycle else "暂不回收",
            "raw_url": LIST_URL,
            "game_meta": {
                "title_en": str(list_item.get("productEnglishName") or "").strip(),
                "cover": str(list_item.get("productMainUrl") or "").strip(),
                "language": str(list_item.get("productTip") or "").strip(),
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
        pid = list_item.get("id")
        if not pid:
            return None

        headers = build_huoqiangshou_headers()
        logger.info("[%s] 拉取详情 id=%s name=%s", self.name, pid, list_item.get("productName"))
        d_payload = self._request_json(
            "POST",
            DETAIL_URL,
            headers=headers,
            data={"productId": str(pid), "lottoProduct": "false"},
            retry_empty_body=True,
        )
        detail = d_payload.get("data") or {}
        raw_name = str(detail.get("productName") or list_item.get("productName") or "").strip()
        if not raw_name:
            return None

        used_sale_price = safe_float(detail.get("retailPrice") or list_item.get("retailPrice"))
        receive_base = safe_float(detail.get("receivePrice") or list_item.get("receivePrice"))
        recycling_status = str(detail.get("recyclingStatus") or list_item.get("recyclingStatus") or "").upper()
        is_recycle = 1 if recycling_status == "NORMAL" else 0

        # 问卷接口获取精确本店/别店回收扣减
        in_diff: Optional[float] = None
        out_diff: Optional[float] = None
        out_recycle = 1 if is_recycle else 0
        bare_card_note = ""

        try:
            q_payload = self._request_json(
                "POST",
                QUESTION_URL,
                headers=headers,
                data={"productId": str(pid)},
                retry_empty_body=True,
            )
            q_list = (q_payload.get("data") or {}).get("listProductQuestion") or []
            for q in q_list:
                if not isinstance(q, dict):
                    continue
                for ans in q.get("answers") or []:
                    if not isinstance(ans, dict):
                        continue
                    vtype = str(ans.get("valueType") or "").upper()
                    banned = bool(ans.get("banned"))
                    reduce_val = safe_float(ans.get("reducePrice"))
                    label = str(ans.get("answerText") or ans.get("content") or ans.get("title") or "")
                    if vtype == "MY_SHOP_REDUCE":
                        if not banned and reduce_val is not None:
                            in_diff = abs(reduce_val)
                    elif vtype == "OTHER_SHOP_REDUCE":
                        if banned:
                            out_recycle = 0
                        elif reduce_val is not None:
                            out_diff = abs(reduce_val)
                    elif "别店" in label and "裸" in label and reduce_val is not None:
                        bare_card_note = f"别店裸卡扣减¥{reduce_val:g}"
        except Exception as exc:
            logger.warning("[%s] 回收问卷拉取失败 id=%s: %s", self.name, pid, exc)

        base = receive_base if (receive_base is not None and receive_base > 0) else used_sale_price
        recycle_internal_price = -1.0
        recycle_price = -1.0
        price_note = "暂不回收"

        if is_recycle == 1 and base is not None and base > 0:
            if in_diff is not None:
                recycle_internal_price = round(base - in_diff, 2)
            elif receive_base is not None and receive_base > 0:
                recycle_internal_price = round(receive_base, 2)

            if out_recycle == 1 and out_diff is not None:
                recycle_price = round(base - out_diff, 2)
            elif out_recycle == 0:
                recycle_price = -1.0
            else:
                recycle_price = -1.0
            price_note = "问卷推算(基准回收价-扣减)" if (in_diff is not None or out_diff is not None) else "基准回收价"

        # 历史价格曲线
        history: List[Dict[str, Any]] = []
        try:
            h_payload = self._request_json(
                "POST",
                HISTORY_URL,
                headers=headers,
                data={"productId": str(pid)},
                retry_empty_body=True,
            )
            h_rows = h_payload.get("data") or []
            if isinstance(h_rows, list):
                for hp in h_rows:
                    if not isinstance(hp, dict):
                        continue
                    ymd = str(hp.get("recordDate") or "").strip()
                    val = safe_float(hp.get("price"))
                    if not ymd or val is None or val <= 0:
                        continue
                    est_rp = None
                    if is_recycle == 1 and out_recycle == 1 and out_diff is not None:
                        est_rp = round(val - out_diff, 2)
                    history.append(
                        {
                            "ymd": ymd,
                            "sku_title": "二手盒装",
                            "price_type": "used_sale",
                            "price": val,
                            "est_recycle_price": est_rp if (est_rp is not None and est_rp > 0) else None,
                            "diff": 0,
                            "source": "upstream",
                        }
                    )
        except Exception as exc:
            logger.warning("[%s] 历史曲线拉取失败 id=%s: %s", self.name, pid, exc)

        # 当日快照点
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

        stock = safe_int(detail.get("availableStock"), safe_int(detail.get("stockNum"), 0))
        skus = [
            {
                "sku_id": f"{pid}-used-box",
                "sku_title": "二手盒装",
                "is_new": 0,
                "sale_price": used_sale_price,
                "stock": stock,
                "is_recycle": is_recycle,
                "day_sale": safe_int(detail.get("daySale"), 0),
                "day_recycle": 0,
            }
        ]

        raw_genres = detail.get("categoryNames") or ""
        if isinstance(raw_genres, list):
            genres = "、".join(str(x) for x in raw_genres if x)
        else:
            genres = str(raw_genres).strip()

        return {
            "merchant_code": self.code,
            "merchant_name": self.name,
            "store_item_id": str(pid),
            "raw_name": raw_name,
            "platform": platform.upper(),
            "alias": str(detail.get("productEnglishName") or "").strip(),
            "keyword_hint": "",
            "used_sale_price": used_sale_price,
            "new_sale_price": None,
            "recycle_price": recycle_price,
            "recycle_internal_price": recycle_internal_price,
            "in_diff": in_diff,
            "out_diff": out_diff,
            "is_recycle": is_recycle,
            "out_recycle": out_recycle,
            "stock": stock,
            "sales": safe_int(detail.get("monthSale"), 0),
            "recycle_count": 0,
            "recycle_remark": bare_card_note,
            "price_note": price_note,
            "raw_url": DETAIL_URL,
            "game_meta": {
                "title_en": str(detail.get("productEnglishName") or "").strip(),
                "cover": str(detail.get("productMainUrl") or "").strip(),
                "language": str(detail.get("productTip") or "").strip(),
                "genres": genres,
                "metacritic": "",
                "release_date": str(detail.get("launchTime") or "").strip()[:10],
                "developer": "",
                "brief": str(detail.get("gameIntroduction") or "").strip(),
            },
            "skus": skus,
            "history": history,
        }

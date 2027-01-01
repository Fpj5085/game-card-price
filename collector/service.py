"""采集编排服务：支持关键词搜索、热销目录批量采集、单款游戏按需补拉详情与自动导出快照。"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from .config import (
    DEFAULT_DETAIL_LIMIT,
    DEFAULT_MAX_DELAY,
    DEFAULT_MIN_DELAY,
    get_active_default_merchants,
)
from .db import PriceDB
from .merchants import (
    BaibianduiMerchant,
    BuerjiaMerchant,
    HailuoMerchant,
    HangzhouxiziMerchant,
    HuoqiangshouMerchant,
    LaolierenMerchant,
    MogushijianMerchant,
)
from .merchants.base import BaseMerchant
from .normalizer import detect_accessory

logger = logging.getLogger("card_price")

MERCHANT_CLASSES = {
    "hailuo": HailuoMerchant,
    "laolieren": LaolierenMerchant,
    "huoqiangshou": HuoqiangshouMerchant,
    "hangzhouxizi": HangzhouxiziMerchant,
    "buerjia": BuerjiaMerchant,
    "mogushijian": MogushijianMerchant,
    "baibiandui": BaibianduiMerchant,
}


def build_merchants(
    merchant_codes: List[str],
    min_delay: float = DEFAULT_MIN_DELAY,
    max_delay: float = DEFAULT_MAX_DELAY,
    proxy: Optional[str] = None,
    fallback_proxy: Optional[str] = None,
    refresh_cache: bool = False,
) -> List[BaseMerchant]:
    out: List[BaseMerchant] = []
    for code in merchant_codes:
        key = code.strip().lower()
        cls = MERCHANT_CLASSES.get(key)
        if cls is None:
            logger.warning("忽略未知商家代码: %s", code)
            continue
        out.append(
            cls(
                min_delay=min_delay,
                max_delay=max_delay,
                proxy=proxy,
                fallback_proxy=fallback_proxy,
                refresh_cache=refresh_cache,
            )
        )
    return out


def run_collection(
    keywords: List[str],
    platform: str = "NS",
    merchant_codes: Optional[List[str]] = None,
    detail_limit: int = DEFAULT_DETAIL_LIMIT,
    min_delay: float = DEFAULT_MIN_DELAY,
    max_delay: float = DEFAULT_MAX_DELAY,
    proxy: Optional[str] = None,
    fallback_proxy: Optional[str] = None,
    refresh_cache: bool = False,
    db: Optional[PriceDB] = None,
    export: bool = True,
) -> Dict[str, Any]:
    db = db or PriceDB()
    codes = merchant_codes or get_active_default_merchants()
    plat = platform.upper()
    merchants = build_merchants(
        codes,
        min_delay=min_delay,
        max_delay=max_delay,
        proxy=proxy,
        fallback_proxy=fallback_proxy,
        refresh_cache=refresh_cache,
    )

    if not merchants:
        raise ValueError("没有可用的商家适配器")

    total_found = 0
    total_saved = 0
    per_merchant_saved: Dict[str, int] = {m.code: 0 for m in merchants}
    errors: List[str] = []

    for kw in keywords:
        keyword = kw.strip()
        if not keyword:
            continue
        run_id = db.start_crawl_run(keyword=keyword, platform=plat, merchants=[m.code for m in merchants])
        run_found = 0
        run_saved = 0
        run_errors: List[str] = []

        for m in merchants:
            try:
                rows = m.search(keyword=keyword, platform=plat, page=1, limit=max(20, detail_limit))
                run_found += len(rows)
                logger.info(
                    "[%s] 关键词 %r 返回 %d 条，将拉取前 %d 条详情",
                    m.name,
                    keyword,
                    len(rows),
                    min(detail_limit, len(rows)),
                )

                for row in rows[:detail_limit]:
                    try:
                        parsed = m.fetch_detail(row, platform=plat)
                        if parsed is None:
                            continue
                        db.save_merchant_item(parsed)
                        run_saved += 1
                        per_merchant_saved[m.code] = per_merchant_saved.get(m.code, 0) + 1
                    except Exception as exc:
                        msg = f"{m.code} 详情失败({row.get('id') or row.get('cardsId')}): {exc}"
                        logger.warning(msg)
                        run_errors.append(msg)
            except Exception as exc:
                msg = f"{m.code} 列表失败({keyword}): {exc}"
                logger.warning(msg)
                run_errors.append(msg)

        status = "success" if not run_errors else ("partial" if run_saved > 0 else "error")
        db.finish_crawl_run(
            run_id=run_id,
            items_found=run_found,
            items_saved=run_saved,
            status=status,
            error="; ".join(run_errors[:8]),
        )
        total_found += run_found
        total_saved += run_saved
        errors.extend(run_errors)

    export_info = db.export_snapshot() if export else None
    stats = db.get_stats()
    return {
        "keywords": keywords,
        "platform": plat,
        "merchants": [m.code for m in merchants],
        "per_merchant_saved": per_merchant_saved,
        "items_found": total_found,
        "items_saved": total_saved,
        "errors": errors,
        "export": export_info,
        "stats": stats,
    }


def _extract_item_name(row: Dict[str, Any]) -> str:
    return str(
        row.get("title")
        or row.get("name")
        or row.get("store_name")
        or row.get("productName")
        or ""
    ).strip()


def _extract_item_id(row: Dict[str, Any]) -> str:
    return str(row.get("id") or row.get("cardsId") or "").strip()


def run_hot_catalog(
    platform: str = "NS",
    pages: int = 4,
    detail_top: int = 20,
    merchant_codes: Optional[List[str]] = None,
    min_delay: float = 1.0,
    max_delay: float = 1.8,
    proxy: Optional[str] = None,
    fallback_proxy: Optional[str] = None,
    refresh_cache: bool = False,
    db: Optional[PriceDB] = None,
    export: bool = True,
) -> Dict[str, Any]:
    """热销目录批量采集：列表直接入库，仅对头部热销条目补拉详情与历史曲线。"""
    db = db or PriceDB()
    plat = platform.upper()
    codes = merchant_codes or get_active_default_merchants()
    # 热销目录跳过未配置 Token 的百变兑
    if "baibiandui" in codes and not os.environ.get("BAIBIANDUI_T", "").strip():
        codes = [c for c in codes if c != "baibiandui"]

    merchants = build_merchants(
        codes,
        min_delay=min_delay,
        max_delay=max_delay,
        proxy=proxy,
        fallback_proxy=fallback_proxy,
        refresh_cache=refresh_cache,
    )
    if not merchants:
        raise ValueError("没有可用的商家适配器")

    pages = max(1, int(pages))
    detail_top = max(0, int(detail_top))

    run_id = db.start_crawl_run(keyword=f"[热销目录] {pages}页/top{detail_top}", platform=plat, merchants=[m.code for m in merchants])
    total_found = 0
    total_saved = 0
    detail_fetched = 0
    per_merchant_saved: Dict[str, int] = {m.code: 0 for m in merchants}
    per_merchant_detail: Dict[str, int] = {m.code: 0 for m in merchants}
    errors: List[str] = []

    for m in merchants:
        code = m.code
        try:
            # 1. 蘑菇时间：直接读本地缓存全量条目（0 次网络请求）
            if code == "mogushijian":
                rows = m.search(keyword="", platform=plat, page=1, limit=500)
                total_found += len(rows)
                logger.info("[%s] 热销目录命中平台 %s 全量 %d 条（0 次网络请求）", m.name, plat, len(rows))
                for row in rows:
                    try:
                        parsed = m.parse_list_item(row, platform=plat)
                        if parsed is None:
                            continue
                        db.save_merchant_item(parsed)
                        total_saved += 1
                        per_merchant_saved[code] += 1
                    except Exception as exc:
                        msg = f"{code} 缓存入库失败({_extract_item_id(row)}): {exc}"
                        logger.warning(msg)
                        errors.append(msg)
                continue

            # 2. 按商家设定分页数与单页大小
            if code == "buerjia":
                target_pages, page_limit, top_n = max(pages, 6), 30, 0
            elif code == "laolieren":
                target_pages, page_limit, top_n = max(pages, 8), 10, detail_top
            elif code == "hailuo":
                target_pages, page_limit, top_n = pages, 20, detail_top
            elif code == "hangzhouxizi":
                target_pages, page_limit, top_n = pages, 20, min(detail_top, 15)
            elif code == "huoqiangshou":
                target_pages, page_limit, top_n = min(pages, 3), 30, min(detail_top, 15)
            else:
                target_pages, page_limit, top_n = pages, 20, min(detail_top, 10)

            collected_rows: List[Dict[str, Any]] = []
            seen_ids: set[str] = set()

            for page_no in range(1, target_pages + 1):
                try:
                    batch = m.search(keyword="", platform=plat, page=page_no, limit=page_limit)
                except Exception as exc:
                    msg = f"{code} 热销列表第{page_no}页失败: {exc}"
                    logger.warning(msg)
                    errors.append(msg)
                    break
                if not batch:
                    break
                for r in batch:
                    if not isinstance(r, dict):
                        continue
                    rid = _extract_item_id(r)
                    if not rid or rid in seen_ids:
                        continue
                    r_name = _extract_item_name(r)
                    if not r_name:
                        continue
                    # 提前过滤邮费/差价/配件等非卡带项，减少无谓详情请求
                    if detect_accessory(r_name):
                        continue
                    seen_ids.add(rid)
                    collected_rows.append(r)

            total_found += len(collected_rows)
            logger.info(
                "[%s] 热销目录拉取 %d 页共 %d 条有效游戏（将补拉前 %d 条详情）",
                m.name,
                target_pages,
                len(collected_rows),
                min(top_n, len(collected_rows)),
            )

            parse_fn = getattr(m, "parse_list_item", None)

            # 列表直接快速入库
            if callable(parse_fn):
                for r in collected_rows:
                    try:
                        parsed = parse_fn(r, platform=plat)
                        if parsed is None:
                            continue
                        db.save_merchant_item(parsed)
                        total_saved += 1
                        per_merchant_saved[code] += 1
                    except Exception as exc:
                        msg = f"{code} 列表入库失败({_extract_item_id(r)}): {exc}"
                        logger.warning(msg)
                        errors.append(msg)

            # 头部热销条补拉详情（获取历史曲线 / 精确回收价 / 规格）
            if top_n > 0:
                for r in collected_rows[:top_n]:
                    try:
                        parsed = m.fetch_detail(r, platform=plat)
                        if parsed is None:
                            continue
                        db.save_merchant_item(parsed)
                        detail_fetched += 1
                        per_merchant_detail[code] = per_merchant_detail.get(code, 0) + 1
                        if not callable(parse_fn):
                            total_saved += 1
                            per_merchant_saved[code] += 1
                    except Exception as exc:
                        msg = f"{code} 热销详情失败({_extract_item_id(r)}): {exc}"
                        logger.warning(msg)
                        errors.append(msg)

        except Exception as exc:
            msg = f"{code} 热销任务异常: {exc}"
            logger.warning(msg)
            errors.append(msg)

    status = "success" if not errors else ("partial" if total_saved > 0 else "error")
    db.finish_crawl_run(
        run_id=run_id,
        items_found=total_found,
        items_saved=total_saved,
        status=status,
        error="; ".join(errors[:10]),
    )

    export_info = db.export_snapshot() if export else None
    stats = db.get_stats()
    return {
        "mode": "hot",
        "platform": plat,
        "pages": pages,
        "detail_top": detail_top,
        "merchants": [m.code for m in merchants],
        "per_merchant_saved": per_merchant_saved,
        "per_merchant_detail": per_merchant_detail,
        "items_found": total_found,
        "items_saved": total_saved,
        "detail_fetched": detail_fetched,
        "errors": errors,
        "export": export_info,
        "stats": stats,
    }


def refresh_game_details(
    game_id: int,
    db: Optional[PriceDB] = None,
    min_delay: float = 0.8,
    max_delay: float = 1.4,
    export: bool = True,
) -> Dict[str, Any]:
    """针对单款游戏下所有已关联 merchant_items 逐个重新拉取最新详情/回收价/历史曲线。"""
    db = db or PriceDB()
    detail = db.get_game_detail(game_id)
    if detail is None:
        raise KeyError(f"游戏不存在: id={game_id}")

    offers = detail.get("offers") or []
    if not offers:
        return {"game_id": game_id, "refreshed": 0, "errors": [], "game": detail}

    merchant_codes = sorted({str(o["merchant_code"]) for o in offers})
    adapter_map = {
        m.code: m
        for m in build_merchants(merchant_codes, min_delay=min_delay, max_delay=max_delay)
    }

    refreshed = 0
    errors: List[str] = []

    for o in offers:
        code = str(o["merchant_code"])
        sid = str(o["store_item_id"])
        plat = str(o.get("platform") or detail.get("platform") or "NS").upper()
        raw_name = str(o.get("raw_name") or detail.get("name") or "")
        m = adapter_map.get(code)
        if m is None:
            continue

        try:
            if code == "mogushijian":
                # 从缓存目录查找对应 cardsId
                catalog_rows = m.search(keyword="", platform=plat, page=1, limit=500)
                hit = next((r for r in catalog_rows if str(r.get("cardsId")) == sid), None)
                if hit is None:
                    logger.info("[%s] 缓存未命中 cardsId=%s，跳过", m.name, sid)
                    continue
                parsed = m.fetch_detail(hit, platform=plat)
            elif code == "laolieren":
                parsed = m.fetch_detail({"id": sid, "title": raw_name}, platform=plat)
            elif code == "buerjia":
                parsed = m.fetch_detail({"id": sid, "name": raw_name}, platform=plat)
            elif code == "hailuo":
                parsed = m.fetch_detail({"id": sid, "store_name": raw_name}, platform=plat)
            elif code == "hangzhouxizi":
                parsed = m.fetch_detail({"id": sid, "title": raw_name}, platform=plat)
            elif code == "huoqiangshou":
                parsed = m.fetch_detail({"id": sid, "productName": raw_name}, platform=plat)
            elif code == "baibiandui":
                if not os.environ.get("BAIBIANDUI_T", "").strip():
                    continue
                parsed = m.fetch_detail({"id": sid, "title": raw_name}, platform=plat)
            else:
                continue

            if parsed is None:
                continue
            db.save_merchant_item(parsed)
            refreshed += 1
        except Exception as exc:
            msg = f"{code} 刷新失败({sid}): {exc}"
            logger.warning(msg)
            errors.append(msg)

    export_info = db.export_snapshot() if export else None
    updated_detail = db.get_game_detail(game_id)
    return {
        "game_id": game_id,
        "refreshed": refreshed,
        "total_offers": len(offers),
        "errors": errors,
        "export": export_info,
        "game": updated_detail,
    }

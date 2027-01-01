"""股票化量化指标算子：买断回收、买卖折损、历史波幅、流动性逃生门与硬通货指数。"""

from __future__ import annotations

import sqlite3
import statistics
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from .config import MERCHANTS, is_excluded_from_best_recycle

DEFAULT_SHIP_COST = 8.0


def _is_consignment(code: str) -> bool:
    return str(MERCHANTS.get(code, {}).get("settlement_mode") or "") == "consignment"


def _percentile_ranks(values_by_id: Dict[int, float]) -> Dict[int, float]:
    """返回 0~100 的分位排名（同值取平均排名）。"""
    n = len(values_by_id)
    if n == 0:
        return {}
    if n == 1:
        only_id = next(iter(values_by_id))
        return {only_id: 50.0}

    sorted_items = sorted(values_by_id.items(), key=lambda kv: kv[1])
    ranks: Dict[int, float] = {}
    i = 0
    while i < n:
        j = i
        val = sorted_items[i][1]
        while j < n and sorted_items[j][1] == val:
            j += 1
        avg_rank = (i + j - 1) / 2.0
        pct = (avg_rank / (n - 1)) * 100.0 if n > 1 else 50.0
        for k in range(i, j):
            ranks[sorted_items[k][0]] = pct
        i = j
    return ranks


def _compute_daily_volatility(daily_points: List[Tuple[str, float]]) -> Dict[str, Any]:
    """基于去重日级 used_sale 价格计算波幅与涨跌幅，过滤极端异常跳变。"""
    if not daily_points:
        return {
            "history_days": 0,
            "amp_pct": None,
            "change_pct": None,
            "latest_diff": None,
            "volatility_level": "样本不足",
        }

    pts = sorted(daily_points, key=lambda x: x[0])
    prices = [p[1] for p in pts]

    # 若点数 >= 4，过滤偏离中位数超过 3 倍或低于 1/3 的极端脏数据点
    if len(prices) >= 4:
        med = statistics.median(prices)
        if med > 0:
            filtered = [(d, p) for d, p in pts if (med / 3.0) <= p <= (med * 3.0)]
            if len(filtered) >= 3:
                pts = filtered
                prices = [p[1] for p in pts]

    day_count = len(pts)
    if day_count < 3:
        latest_diff = round(prices[-1] - prices[-2], 1) if day_count == 2 else None
        return {
            "history_days": day_count,
            "amp_pct": None,
            "change_pct": None,
            "latest_diff": latest_diff,
            "volatility_level": "样本不足",
        }

    min_p = min(prices)
    max_p = max(prices)
    earliest_p = prices[0]
    latest_p = prices[-1]
    prev_p = prices[-2]

    amp_pct = round((max_p - min_p) / min_p * 100.0, 1) if min_p > 0 else None
    change_pct = round((latest_p - earliest_p) / earliest_p * 100.0, 1) if earliest_p > 0 else None
    latest_diff = round(latest_p - prev_p, 1)

    if amp_pct is None:
        level = "样本不足"
    elif amp_pct <= 8.0:
        level = "稳健"
    elif amp_pct <= 20.0:
        level = "温和"
    else:
        level = "高波动"

    return {
        "history_days": day_count,
        "amp_pct": amp_pct,
        "change_pct": change_pct,
        "latest_diff": latest_diff,
        "volatility_level": level,
    }


def compute_all_analytics(conn: sqlite3.Connection) -> Dict[int, Dict[str, Any]]:
    """一次批算全库所有游戏的买断价、折损率、波动率、流动性分、逃生门评级与硬通货指数。"""
    games_rows = conn.execute("SELECT id, platform FROM games").fetchall()
    platform_by_game = {int(r["id"]): str(r["platform"] or "NS") for r in games_rows}

    mi_rows = conn.execute(
        """
        SELECT id, game_id, merchant_code, merchant_name, used_sale_price,
               recycle_price, stock, sales, recycle_count
        FROM merchant_items
        """
    ).fetchall()

    sku_agg_rows = conn.execute(
        """
        SELECT merchant_item_id,
               COALESCE(SUM(day_sale), 0) AS day_sale_sum,
               COALESCE(SUM(day_recycle), 0) AS day_recycle_sum
        FROM skus
        GROUP BY merchant_item_id
        """
    ).fetchall()
    sku_agg: Dict[int, Tuple[int, int]] = {
        int(r["merchant_item_id"]): (int(r["day_sale_sum"] or 0), int(r["day_recycle_sum"] or 0))
        for r in sku_agg_rows
    }

    # 按 game_id + ymd 聚合 used_sale 历史价（优先 upstream）
    hp_rows = conn.execute(
        """
        SELECT mi.game_id, ph.ymd, ph.price, ph.source
        FROM price_history ph
        JOIN merchant_items mi ON mi.id = ph.merchant_item_id
        WHERE ph.price_type = 'used_sale' AND ph.price > 0
        ORDER BY ph.ymd ASC
        """
    ).fetchall()

    daily_by_game: Dict[int, Dict[str, List[Tuple[float, str]]]] = defaultdict(lambda: defaultdict(list))
    for r in hp_rows:
        gid = int(r["game_id"])
        daily_by_game[gid][str(r["ymd"])].append((float(r["price"]), str(r["source"] or "snapshot")))

    offers_by_game: Dict[int, List[sqlite3.Row]] = defaultdict(list)
    for mi in mi_rows:
        offers_by_game[int(mi["game_id"])].append(mi)

    # 先计算同平台原始活跃度，再做平台内分位排名
    activity_by_platform: Dict[str, Dict[int, float]] = defaultdict(dict)
    raw_stats: Dict[int, Dict[str, Any]] = {}

    for gid, plat in platform_by_game.items():
        offers = offers_by_game.get(gid, [])
        best_buyout_price: Optional[float] = None
        best_buyout_merchant = ""
        best_buyout_merchant_code = ""
        best_any_price: Optional[float] = None
        best_any_merchant = ""
        best_any_merchant_code = ""
        min_used_price: Optional[float] = None
        buyout_merchants: set[str] = set()
        safe_recycle_merchants: set[str] = set()
        danger_recycle_count = 0

        activity = 0.0
        for o in offers:
            code = str(o["merchant_code"])
            excluded = is_excluded_from_best_recycle(code)
            consignment = _is_consignment(code)
            rp = o["recycle_price"]
            up = o["used_sale_price"]
            mi_id = int(o["id"])
            ds, dr = sku_agg.get(mi_id, (0, 0))

            activity += (
                float(o["sales"] or 0) * 1.0
                + float(o["recycle_count"] or 0) * 1.5
                + float(ds) * 10.0
                + float(dr) * 15.0
                + float(o["stock"] or 0) * 2.0
            )

            if rp is not None and float(rp) > 0:
                rp_f = float(rp)
                if excluded:
                    danger_recycle_count += 1
                else:
                    safe_recycle_merchants.add(code)
                    if best_any_price is None or rp_f > best_any_price:
                        best_any_price = rp_f
                        best_any_merchant = str(o["merchant_name"] or "")
                        best_any_merchant_code = code
                    if not consignment:
                        buyout_merchants.add(code)
                        if best_buyout_price is None or rp_f > best_buyout_price:
                            best_buyout_price = rp_f
                            best_buyout_merchant = str(o["merchant_name"] or "")
                            best_buyout_merchant_code = code

            if up is not None and float(up) > 0:
                up_f = float(up)
                if min_used_price is None or up_f < min_used_price:
                    min_used_price = up_f

        activity_by_platform[plat][gid] = activity
        raw_stats[gid] = {
            "best_buyout_price": best_buyout_price,
            "best_buyout_merchant": best_buyout_merchant,
            "best_buyout_merchant_code": best_buyout_merchant_code,
            "best_any_recycle_price": best_any_price,
            "best_any_recycle_merchant": best_any_merchant,
            "best_any_recycle_merchant_code": best_any_merchant_code,
            "min_used_price": min_used_price,
            "buyout_count": len(buyout_merchants),
            "safe_recycle_count": len(safe_recycle_merchants),
            "danger_recycle_count": danger_recycle_count,
            "merchant_count": len({str(o["merchant_code"]) for o in offers}),
        }

    activity_pct_map: Dict[int, float] = {}
    for plat, vals in activity_by_platform.items():
        ranks = _percentile_ranks(vals)
        activity_pct_map.update(ranks)

    results: Dict[int, Dict[str, Any]] = {}
    for gid, st in raw_stats.items():
        best_any = st["best_any_recycle_price"]
        best_buyout = st["best_buyout_price"]
        min_used = st["min_used_price"]
        buyout_cnt = st["buyout_count"]
        safe_cnt = st["safe_recycle_count"]

        spread: Optional[float] = None
        spread_pct: Optional[float] = None
        if min_used is not None and best_any is not None and min_used > 0:
            spread = round(min_used - best_any, 2)
            spread_pct = round((min_used - best_any) / min_used * 100.0, 1)

        buyout_loss: Optional[float] = None
        if min_used is not None and best_buyout is not None:
            buyout_loss = round(min_used - best_buyout + DEFAULT_SHIP_COST, 2)

        # 日级去重中位数价格
        dmap = daily_by_game.get(gid, {})
        daily_pts: List[Tuple[str, float]] = []
        for ymd, vals in dmap.items():
            upstream_vals = [v for v, src in vals if src == "upstream"]
            chosen = upstream_vals if upstream_vals else [v for v, _ in vals]
            daily_pts.append((ymd, float(statistics.median(chosen))))

        vol = _compute_daily_volatility(daily_pts)
        amp_pct = vol["amp_pct"]

        # 归一化流动性分 (0~100)
        if safe_cnt >= 4:
            merchant_score = 100.0
        elif safe_cnt == 3:
            merchant_score = 80.0
        elif safe_cnt == 2:
            merchant_score = 60.0
        elif safe_cnt == 1:
            merchant_score = 35.0
        else:
            merchant_score = 0.0

        act_pct = activity_pct_map.get(gid, 0.0)
        liquidity_score = round(merchant_score * 0.45 + act_pct * 0.55, 1)

        # 逃生门三级评级
        if safe_cnt == 0 or (spread_pct is not None and spread_pct > 35.0):
            exit_tier = "danger"
            exit_label = "高危锁死"
        elif (
            buyout_cnt >= 2
            and liquidity_score >= 55.0
            and (
                (spread_pct is not None and spread_pct <= 18.0)
                or (spread is not None and spread <= 35.0)
                or (spread_pct is None)
            )
        ):
            exit_tier = "wide"
            exit_label = "宽门秒退"
        else:
            exit_tier = "narrow"
            exit_label = "窄门排队"

        # 硬通货指数 (0~100): 低折损(45%) + 高流动性(35%) + 低波动(20%)
        if spread_pct is not None:
            # 0% 折损 = 100 分, >=40% 折损 = 0 分
            low_spread_score = max(0.0, min(100.0, 100.0 - spread_pct * 2.5))
        elif safe_cnt > 0:
            low_spread_score = 45.0
        else:
            low_spread_score = 0.0

        if amp_pct is not None:
            # 0% 振幅 = 100 分, >=35% 振幅 = 0 分
            low_vol_score = max(0.0, min(100.0, 100.0 - amp_pct * (100.0 / 35.0)))
        else:
            low_vol_score = 50.0

        hardcore_score = round(
            low_spread_score * 0.45 + liquidity_score * 0.35 + low_vol_score * 0.20,
            1,
        )

        results[gid] = {
            "best_buyout_price": best_buyout,
            "best_buyout_merchant": st["best_buyout_merchant"],
            "best_buyout_merchant_code": st["best_buyout_merchant_code"],
            "best_any_recycle_price": best_any,
            "best_any_recycle_merchant": st["best_any_recycle_merchant"],
            "best_any_recycle_merchant_code": st["best_any_recycle_merchant_code"],
            "buyout_count": buyout_cnt,
            "safe_recycle_count": safe_cnt,
            "spread_pct": spread_pct,
            "buyout_loss": buyout_loss,
            "amp_pct": amp_pct,
            "change_pct": vol["change_pct"],
            "latest_diff": vol["latest_diff"],
            "history_days": vol["history_days"],
            "volatility_level": vol["volatility_level"],
            "liquidity_score": liquidity_score,
            "exit_tier": exit_tier,
            "exit_label": exit_label,
            "hardcore_score": hardcore_score,
        }

    return results

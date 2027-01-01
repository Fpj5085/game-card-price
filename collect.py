"""二手游戏卡带行情比价 CLI 入口（支持 6 家免登录 + 1 家可选 Token）。"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import List

from collector.config import (
    DEFAULT_DETAIL_LIMIT,
    DEFAULT_MAX_DELAY,
    DEFAULT_MIN_DELAY,
    MERCHANTS,
    get_active_default_merchants,
)
from collector.db import PriceDB
from collector.deals_xhh import sync_deals
from collector.service import run_collection, run_hot_catalog


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def print_summary_table(db: PriceDB, limit: int = 30) -> None:
    games = db.list_games(hide_accessory=True, sort="max_recycle")
    if not games:
        print("\n当前数据库暂无游戏数据。")
        return

    print("\n" + "=" * 124)
    print(f"{'平台':<4} {'游戏名称':<24} {'比价':<4} {'最高外收':<15} {'最低二手':<15} {'各家报价一览 (售/外收)':<48} {'历史':<4}")
    print("-" * 124)
    for g in games[:limit]:
        name = g["name"]
        if len(name) > 22:
            name = name[:21] + "…"
        match_tag = f"{g['merchant_count']}家"
        mr_short = str(MERCHANTS.get(g["max_recycle_merchant_code"], {}).get("short_name") or g["max_recycle_merchant"][:2])
        mu_short = str(MERCHANTS.get(g["min_used_merchant_code"], {}).get("short_name") or g["min_used_merchant"][:2])
        mr = f"¥{g['max_recycle_price']:.0f}({mr_short})" if g["max_recycle_price"] else "-"
        mu = f"¥{g['min_used_price']:.0f}({mu_short})" if g["min_used_price"] else "-"

        chips: List[str] = []
        for code in sorted(g["offers"].keys(), key=lambda c: (1 if MERCHANTS.get(c, {}).get("risk_level") == "danger" else 0, c)):
            o = g["offers"][code]
            short = str(MERCHANTS.get(code, {}).get("short_name") or code[:2])
            danger_tag = "[高危]" if MERCHANTS.get(code, {}).get("risk_level") == "danger" else ""
            u = f"{o['used_sale_price']:.0f}" if o.get("used_sale_price") else ""
            r = f"{o['recycle_price']:.0f}" if (o.get("recycle_price") and o["recycle_price"] > 0) else "-"
            if u:
                chips.append(f"{short}{danger_tag}:{u}/{r}")
            else:
                chips.append(f"{short}{danger_tag}:收{r}")
        summary = " | ".join(chips)
        print(f"{g['platform']:<4} {name:<24} {match_tag:<4} {mr:<15} {mu:<15} {summary:<48} {g['history_points']:<4}")

    print("=" * 124)
    stats = db.get_stats()
    mc_str = " / ".join(
        f"{MERCHANTS.get(k, {}).get('short_name', k)}:{v}" for k, v in sorted(stats["merchant_counts"].items())
    )
    print(
        f"统计：游戏 {stats['total_games']} 款 | 周边 {stats['total_accessories']} 款 | "
        f"多店匹配 {stats['matched_games']} 款 | SKU {stats['total_skus']} | 历史价点 {stats['total_history']}"
    )
    if mc_str:
        print(f"各店收录：{mc_str}")
    danger_list = [m for m in MERCHANTS.values() if m.get("risk_level") == "danger"]
    if danger_list:
        for dm in danger_list:
            print(f"[危险预警] {dm['name']}（{dm['risk_label']}）：{dm['risk_reason']}")


def parse_args(argv: List[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="二手游戏卡带行情比价采集器")
    p.add_argument("--keyword", "-k", default="", help="搜索关键词，多个用逗号分隔，例如 塞尔达,马里奥")
    p.add_argument("--hot", action="store_true", help="热销目录批量采集模式（无需传 --keyword）")
    p.add_argument("--pages", type=int, default=4, help="热销模式下每商家基础拉取页数（默认 4）")
    p.add_argument("--detail-top", type=int, default=20, help="热销模式下补拉完整详情/历史的头部条数（默认 20）")
    p.add_argument("--platform", "-p", default="NS", choices=["ALL", "NS", "NS2", "PS4", "PS5"], help="平台（默认 NS，支持 ALL 全平台）")
    p.add_argument(
        "--merchants",
        "-m",
        default="",
        help="商家代码，逗号分隔；留空默认采集 6 家免登录商家（配置 BAIBIANDUI_T 后自动含百变兑）",
    )
    p.add_argument("--limit", "-l", type=int, default=DEFAULT_DETAIL_LIMIT, help="每个商家最多拉取的详情条数")
    p.add_argument("--min-delay", type=float, default=DEFAULT_MIN_DELAY, help="单商家最小请求间隔秒数")
    p.add_argument("--max-delay", type=float, default=DEFAULT_MAX_DELAY, help="单商家最大请求间隔秒数")
    p.add_argument("--proxy", default=None, help="可选全程 HTTP 代理，默认直连")
    p.add_argument("--fallback-proxy", default=None, help="直连超时时自动切换的回退代理（也可设 CARD_FALLBACK_PROXY）")
    p.add_argument("--refresh-cache", action="store_true", help="强制刷新蘑菇时间全量目录缓存")
    p.add_argument("--deals", action="store_true", help="抓取小黑盒笼中雀sama最近好价卡带/光盘并入库匹配")
    p.add_argument("--deals-days", type=int, default=2, help="好价抓取最近天数（默认 2）")
    p.add_argument("--export-only", action="store_true", help="不发网络请求，仅重导 snapshot.json 与 snapshot.js")
    p.add_argument("--remerge", action="store_true", help="按最新 normalizer 规则重新归并数据库已有记录")
    p.add_argument("--verbose", "-v", action="store_true", help="输出调试日志")
    return p.parse_args(argv)


def main(argv: List[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    setup_logging(args.verbose)
    db = PriceDB()

    if args.remerge:
        res = db.remerge_all()
        print(f"重新归并完成：{res}")
        exp = db.export_snapshot()
        print(f"已更新快照：{exp['json_path']} & {exp['js_path']}")
        print_summary_table(db)
        return 0

    if args.deals:
        res = sync_deals(db=db, days=args.deals_days)
        print(
            f"小黑盒好价同步完成：帖子 {len(res['posts'])} 篇 | 解析 {res['total_parsed']} 条 | "
            f"入库 {res['saved']} 条 | 匹配本地 {res['matched']} 条 | 兑换码 {res['codes']} 条 | 错误 {len(res['errors'])} 条"
        )
        for p_info in res["posts"]:
            print(f"  - [{p_info['post_date']}] {p_info['title']} ({p_info['post_id']}): {p_info['items_count']} 条, 匹配 {p_info['matched_count']} 条")
        if res["errors"]:
            for err in res["errors"]:
                print(f"  ! {err}")
        exp = db.export_snapshot()
        print(f"已更新快照：{exp['json_path']} & {exp['js_path']} (含好价 {exp['deals']} 条)")
        return 0

    if args.export_only:
        exp = db.export_snapshot()
        print(f"仅导出快照完成：{exp}")
        print_summary_table(db)
        return 0

    merchant_codes = [x.strip() for x in args.merchants.split(",") if x.strip()] if args.merchants.strip() else get_active_default_merchants()

    platforms = ["NS", "NS2", "PS5", "PS4"] if args.platform == "ALL" else [args.platform]

    if args.hot:
        total_found = 0
        total_saved = 0
        total_detail = 0
        all_errors: List[str] = []
        last_export = None
        for idx, plat in enumerate(platforms):
            result = run_hot_catalog(
                platform=plat,
                pages=args.pages,
                detail_top=args.detail_top,
                merchant_codes=merchant_codes,
                min_delay=args.min_delay,
                max_delay=args.max_delay,
                proxy=args.proxy,
                fallback_proxy=args.fallback_proxy,
                refresh_cache=args.refresh_cache and idx == 0,
                db=db,
                export=(idx == len(platforms) - 1),
            )
            total_found += result["items_found"]
            total_saved += result["items_saved"]
            total_detail += result["detail_fetched"]
            all_errors.extend(result["errors"])
            last_export = result["export"]
            print(f"[{plat}] 分商家入库：{result['per_merchant_saved']} | 详情：{result['per_merchant_detail']}")
        print(
            f"\n热销目录采集完成({','.join(platforms)})：发现 {total_found} 条，入库 {total_saved} 条，"
            f"补拉详情 {total_detail} 条，错误 {len(all_errors)} 条。"
        )
        if all_errors:
            for err in all_errors[:10]:
                print(f"  - {err}")
        if last_export:
            print(f"快照已导出：{last_export['json_path']} & {last_export['js_path']}")
        print_summary_table(db, limit=40)
        return 0

    keywords = [x.strip() for x in args.keyword.split(",") if x.strip()]
    if not keywords:
        print("请提供 --keyword 或 --hot，或使用 --export-only / --remerge", file=sys.stderr)
        return 1

    total_found = 0
    total_saved = 0
    all_errors = []
    last_export = None
    for idx, plat in enumerate(platforms):
        result = run_collection(
            keywords=keywords,
            platform=plat,
            merchant_codes=merchant_codes,
            detail_limit=args.limit,
            min_delay=args.min_delay,
            max_delay=args.max_delay,
            proxy=args.proxy,
            fallback_proxy=args.fallback_proxy,
            refresh_cache=args.refresh_cache and idx == 0,
            db=db,
            export=(idx == len(platforms) - 1),
        )
        total_found += result["items_found"]
        total_saved += result["items_saved"]
        all_errors.extend(result["errors"])
        last_export = result["export"]
        print(f"[{plat}] 分商家入库：{result['per_merchant_saved']}")

    print(
        f"\n采集完成({','.join(platforms)})：发现 {total_found} 条，成功保存 {total_saved} 条，"
        f"错误 {len(all_errors)} 条。"
    )
    if all_errors:
        for err in all_errors[:8]:
            print(f"  - {err}")
    if last_export:
        print(f"快照已导出：{last_export['json_path']} & {last_export['js_path']}")
    print_summary_table(db)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

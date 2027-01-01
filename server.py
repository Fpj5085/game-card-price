"""本地 FastAPI 行情比价看板服务。"""

from __future__ import annotations

import argparse
import os
import socket
import threading
import time
import webbrowser
from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from collector.config import DATA_DIR, WEB_DIR
from collector.db import PriceDB
from collector.deals_xhh import sync_deals
from collector.service import refresh_game_details, run_collection, run_hot_catalog

app = FastAPI(title="二手游戏卡带行情比价看板", version="2.0.0")
db = PriceDB()
_collect_lock = threading.Lock()


class CollectRequest(BaseModel):
    keyword: str = Field(..., min_length=1, max_length=64, description="关键词，支持逗号分隔")
    platform: str = Field(default="NS", description="NS / NS2 / PS4 / PS5")
    limit: int = Field(default=6, ge=1, le=20, description="每个商家最多拉取详情条数")
    merchants: Optional[list[str]] = Field(default=None, description="商家列表，默认全部")


class HotCollectRequest(BaseModel):
    platform: str = Field(default="NS", description="NS / NS2 / PS4 / PS5")
    pages: int = Field(default=4, ge=1, le=10, description="每商家拉取页数")
    detail_top: int = Field(default=18, ge=0, le=40, description="补拉完整详情/历史的头部条数")
    merchants: Optional[list[str]] = Field(default=None, description="商家列表，默认全部")


class DealsSyncRequest(BaseModel):
    days: int = Field(default=2, ge=1, le=7, description="同步最近几天的好价帖")


class PositionCreateRequest(BaseModel):
    game_id: Optional[int] = Field(default=None)
    game_name: str = Field(..., min_length=1, max_length=100)
    platform: str = Field(default="NS")
    buy_price: float = Field(..., gt=0)
    buy_date: Optional[str] = Field(default=None)
    buy_channel: str = Field(default="")
    target_days: int = Field(default=7, ge=1, le=365)
    ship_cost: float = Field(default=8.0, ge=0, le=200)
    note: str = Field(default="")


class PositionUpdateRequest(BaseModel):
    game_name: Optional[str] = None
    platform: Optional[str] = None
    buy_price: Optional[float] = Field(default=None, gt=0)
    buy_date: Optional[str] = None
    buy_channel: Optional[str] = None
    target_days: Optional[int] = Field(default=None, ge=1, le=365)
    ship_cost: Optional[float] = Field(default=None, ge=0, le=200)
    status: Optional[str] = None
    sell_price: Optional[float] = Field(default=None, ge=0)
    sell_date: Optional[str] = None
    sell_shop: Optional[str] = None
    note: Optional[str] = None


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
if DATA_DIR.exists():
    app.mount("/data", StaticFiles(directory=str(DATA_DIR)), name="data")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="web/index.html 未找到")
    return FileResponse(str(index_file))


@app.get("/style.css", include_in_schema=False)
def serve_css() -> FileResponse:
    return FileResponse(str(WEB_DIR / "style.css"), media_type="text/css")


@app.get("/app.js", include_in_schema=False)
def serve_js() -> FileResponse:
    return FileResponse(str(WEB_DIR / "app.js"), media_type="application/javascript")


@app.get("/health", tags=["system"])
def health_check():
    return {"status": "ok"}


@app.get("/api/stats")
def api_stats():
    return db.get_stats()


@app.get("/api/games")
def api_games(
    q: str = Query(default="", description="搜索关键词"),
    platform: str = Query(default="", description="平台筛选"),
    merchant: str = Query(default="", description="按商家筛选"),
    only_matched: int = Query(default=0, description="仅看多店同款对比 (1/0)"),
    min_merchants: int = Query(default=0, description="最少商家数"),
    hide_accessory: int = Query(default=1, description="隐藏周边配件 (1/0)"),
    sort: str = Query(default="max_recycle", description="排序方式"),
):
    items = db.list_games(
        q=q,
        platform=platform,
        merchant=merchant,
        only_matched=bool(only_matched),
        min_merchants=min_merchants,
        hide_accessory=bool(hide_accessory),
        sort=sort,
    )
    return {"total": len(items), "items": items}


@app.get("/api/games/{game_id}")
def api_game_detail(game_id: int):
    detail = db.get_game_detail(game_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="游戏不存在")
    return detail


@app.post("/api/collect")
def api_collect(req: CollectRequest):
    platform = req.platform.upper()
    if platform not in ("ALL", "NS", "NS2", "PS4", "PS5"):
        raise HTTPException(status_code=400, detail="platform 仅支持 ALL / NS / NS2 / PS4 / PS5")

    if not _collect_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="已有采集任务正在运行，请稍候再试")

    try:
        keywords = [x.strip() for x in req.keyword.split(",") if x.strip()]
        if not keywords:
            raise HTTPException(status_code=400, detail="关键词不能为空")
        plats = ["NS", "NS2", "PS5", "PS4"] if platform == "ALL" else [platform]
        total_found, total_saved = 0, 0
        errors: list[str] = []
        last_res = None
        for idx, plat in enumerate(plats):
            last_res = run_collection(
                keywords=keywords,
                platform=plat,
                merchant_codes=req.merchants or None,
                detail_limit=req.limit,
                db=db,
                export=(idx == len(plats) - 1),
            )
            total_found += last_res["items_found"]
            total_saved += last_res["items_saved"]
            errors.extend(last_res["errors"])
        return {
            "platform": platform,
            "items_found": total_found,
            "items_saved": total_saved,
            "errors": errors,
            "stats": last_res["stats"] if last_res else db.get_stats(),
        }
    finally:
        _collect_lock.release()


@app.post("/api/collect/hot")
def api_collect_hot(req: HotCollectRequest):
    platform = req.platform.upper()
    if platform not in ("ALL", "NS", "NS2", "PS4", "PS5"):
        raise HTTPException(status_code=400, detail="platform 仅支持 ALL / NS / NS2 / PS4 / PS5")

    if not _collect_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="已有采集任务正在运行，请稍候再试")

    try:
        plats = ["NS", "NS2", "PS5", "PS4"] if platform == "ALL" else [platform]
        total_found, total_saved, total_detail = 0, 0, 0
        errors: list[str] = []
        last_res = None
        for idx, plat in enumerate(plats):
            last_res = run_hot_catalog(
                platform=plat,
                pages=req.pages,
                detail_top=req.detail_top,
                merchant_codes=req.merchants or None,
                db=db,
                export=(idx == len(plats) - 1),
            )
            total_found += last_res["items_found"]
            total_saved += last_res["items_saved"]
            total_detail += last_res["detail_fetched"]
            errors.extend(last_res["errors"])
        return {
            "platform": platform,
            "items_found": total_found,
            "items_saved": total_saved,
            "detail_fetched": total_detail,
            "errors": errors,
            "stats": last_res["stats"] if last_res else db.get_stats(),
        }
    finally:
        _collect_lock.release()


@app.post("/api/games/{game_id}/refresh")
def api_refresh_game(game_id: int):
    if not _collect_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="已有采集任务正在运行，请稍候再试")

    try:
        return refresh_game_details(game_id=game_id, db=db, export=True)
    except KeyError:
        raise HTTPException(status_code=404, detail="游戏不存在")
    finally:
        _collect_lock.release()


@app.get("/api/deals")
def api_deals(
    date: str = Query(default="", description="日期 YYYY-MM-DD 或 ALL"),
    platform: str = Query(default="", description="NS / NS2 / PS4 / PS5"),
    section: str = Query(default="", description="分区筛选"),
    only_matched: int = Query(default=0, description="仅看已匹配本地回收 (1/0)"),
    only_profit: int = Query(default=0, description="仅看可倒赚/白玩 (净损<=10元)"),
    hide_code: int = Query(default=1, description="隐藏兑换码 (1/0)"),
):
    return db.list_daily_deals(
        date=date,
        platform=platform,
        section=section,
        only_matched=bool(only_matched),
        only_profit=bool(only_profit),
        hide_code=bool(hide_code),
    )


@app.post("/api/deals/sync")
def api_deals_sync(req: DealsSyncRequest | None = None):
    if not _collect_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="已有采集任务正在运行，请稍候再试")
    try:
        days = req.days if req else 2
        res = sync_deals(db=db, days=days)
        exp = db.export_snapshot()
        return {**res, "export": exp, "stats": db.get_stats()}
    finally:
        _collect_lock.release()


@app.get("/api/positions")
def api_positions():
    return db.list_positions()


@app.post("/api/positions")
def api_create_position(req: PositionCreateRequest):
    return db.create_position(req.model_dump())


@app.patch("/api/positions/{pos_id}")
def api_update_position(pos_id: int, req: PositionUpdateRequest):
    updated = db.update_position(pos_id, req.model_dump(exclude_none=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="持仓记录不存在或无更新字段")
    return updated


@app.delete("/api/positions/{pos_id}")
def api_delete_position(pos_id: int):
    ok = db.delete_position(pos_id)
    if not ok:
        raise HTTPException(status_code=404, detail="持仓记录不存在")
    return {"deleted": True, "id": pos_id}


def _find_free_port(host: str, preferred: int, max_tries: int = 20) -> int:
    for offset in range(max_tries):
        port = preferred + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"无法在 {preferred}-{preferred + max_tries - 1} 内找到可用端口")


def _open_browser_when_ready(host: str, port: int) -> None:
    url = f"http://{host}:{port}"
    for _ in range(40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex((host, port)) == 0:
                webbrowser.open(url)
                return
        time.sleep(0.15)


if __name__ == "__main__":
    env_port = os.environ.get("PORT", "").strip()
    default_host = os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1"
    default_port = int(env_port or os.environ.get("CARD_PRICE_PORT", "18765"))

    parser = argparse.ArgumentParser(description="二手游戏卡带行情比价本地看板服务")
    parser.add_argument("--host", default=default_host, help="监听地址（默认 127.0.0.1，可通过 HOST 环境变量覆盖）")
    parser.add_argument(
        "--port",
        type=int,
        default=default_port,
        help="首选监听端口（优先读取 PORT，其次 CARD_PRICE_PORT，默认 18765）",
    )
    parser.add_argument("--open", action="store_true", help="服务就绪后自动用默认浏览器打开页面")
    args = parser.parse_args()

    if env_port:
        actual_port = args.port
        print(f"看板服务启动中（云托管模式）：http://{args.host}:{actual_port}")
    else:
        actual_port = _find_free_port(args.host, args.port)
        if actual_port != args.port:
            print(f"提示：端口 {args.port} 已被其他程序占用，已自动切换至 http://{args.host}:{actual_port}")
        else:
            print(f"看板服务启动中：http://{args.host}:{actual_port}")

    if args.open:
        threading.Thread(target=_open_browser_when_ready, args=(args.host, actual_port), daemon=True).start()

    uvicorn.run(app, host=args.host, port=actual_port, reload=False)

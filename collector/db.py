"""SQLite 存储层、聚合查询、重新归并与快照导出。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .analytics import DEFAULT_SHIP_COST, compute_all_analytics
from .config import (
    DB_PATH,
    MERCHANTS,
    SNAPSHOT_JS_PATH,
    SNAPSHOT_JSON_PATH,
    get_merchant_risk,
    is_danger_merchant,
    is_excluded_from_best_recycle,
)
from .normalizer import normalize_game

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key TEXT NOT NULL UNIQUE,
    platform TEXT NOT NULL,
    name TEXT NOT NULL,
    title_en TEXT DEFAULT '',
    cover TEXT DEFAULT '',
    language TEXT DEFAULT '',
    genres TEXT DEFAULT '',
    metacritic TEXT DEFAULT '',
    release_date TEXT DEFAULT '',
    developer TEXT DEFAULT '',
    brief TEXT DEFAULT '',
    is_accessory INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS merchant_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id INTEGER NOT NULL,
    merchant_code TEXT NOT NULL,
    merchant_name TEXT NOT NULL,
    store_item_id TEXT NOT NULL,
    raw_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    alias TEXT DEFAULT '',
    keyword_hint TEXT DEFAULT '',
    used_sale_price REAL,
    new_sale_price REAL,
    recycle_price REAL DEFAULT -1,
    recycle_internal_price REAL DEFAULT -1,
    in_diff REAL,
    out_diff REAL,
    is_recycle INTEGER DEFAULT 0,
    out_recycle INTEGER DEFAULT 0,
    stock INTEGER DEFAULT 0,
    sales INTEGER DEFAULT 0,
    recycle_count INTEGER DEFAULT 0,
    recycle_remark TEXT DEFAULT '',
    price_note TEXT DEFAULT '',
    raw_url TEXT DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(merchant_code, store_item_id),
    FOREIGN KEY(game_id) REFERENCES games(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS skus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    merchant_item_id INTEGER NOT NULL,
    sku_id TEXT NOT NULL,
    sku_title TEXT NOT NULL,
    is_new INTEGER NOT NULL DEFAULT 0,
    sale_price REAL,
    stock INTEGER DEFAULT 0,
    is_recycle INTEGER DEFAULT 0,
    day_sale INTEGER DEFAULT 0,
    day_recycle INTEGER DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(merchant_item_id, sku_id),
    FOREIGN KEY(merchant_item_id) REFERENCES merchant_items(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    merchant_item_id INTEGER NOT NULL,
    ymd TEXT NOT NULL,
    sku_title TEXT NOT NULL DEFAULT '',
    price_type TEXT NOT NULL,
    price REAL NOT NULL,
    est_recycle_price REAL,
    diff REAL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'snapshot',
    recorded_at TEXT NOT NULL,
    UNIQUE(merchant_item_id, ymd, price_type, sku_title),
    FOREIGN KEY(merchant_item_id) REFERENCES merchant_items(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS crawl_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword TEXT NOT NULL,
    platform TEXT NOT NULL,
    merchants TEXT NOT NULL,
    items_found INTEGER DEFAULT 0,
    items_saved INTEGER DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    error TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_merchant_items_game_id ON merchant_items(game_id);
CREATE INDEX IF NOT EXISTS idx_merchant_items_merchant ON merchant_items(merchant_code);
CREATE INDEX IF NOT EXISTS idx_skus_item_id ON skus(merchant_item_id);
CREATE INDEX IF NOT EXISTS idx_history_item_ymd ON price_history(merchant_item_id, ymd);

CREATE TABLE IF NOT EXISTS daily_deals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL DEFAULT 'xiaoheihe',
    author TEXT NOT NULL DEFAULT '笼中雀sama',
    post_id TEXT NOT NULL,
    post_date TEXT NOT NULL,
    post_title TEXT NOT NULL,
    post_url TEXT DEFAULT '',
    section TEXT DEFAULT '',
    raw_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    region TEXT DEFAULT '',
    is_keycard INTEGER NOT NULL DEFAULT 0,
    is_code INTEGER NOT NULL DEFAULT 0,
    deal_price REAL NOT NULL,
    historical_low REAL,
    deal_note TEXT DEFAULT '',
    game_id INTEGER,
    matched_name TEXT DEFAULT '',
    fetched_at TEXT NOT NULL,
    UNIQUE(post_id, raw_name, region, deal_price),
    FOREIGN KEY(game_id) REFERENCES games(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id INTEGER,
    game_name TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'NS',
    buy_price REAL NOT NULL,
    buy_date TEXT NOT NULL,
    buy_channel TEXT DEFAULT '',
    target_days INTEGER NOT NULL DEFAULT 7,
    ship_cost REAL NOT NULL DEFAULT 8,
    status TEXT NOT NULL DEFAULT 'holding',
    sell_price REAL,
    sell_date TEXT DEFAULT '',
    sell_shop TEXT DEFAULT '',
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(game_id) REFERENCES games(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_daily_deals_date ON daily_deals(post_date);
CREATE INDEX IF NOT EXISTS idx_daily_deals_game_id ON daily_deals(game_id);
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status);
"""


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_ymd() -> str:
    return datetime.now().strftime("%Y-%m-%d")


class PriceDB:
    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # 兼容早期表结构（如果缺字段自动补齐）
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(merchant_items)").fetchall()}
            if "alias" not in cols:
                conn.execute("ALTER TABLE merchant_items ADD COLUMN alias TEXT DEFAULT ''")
            if "keyword_hint" not in cols:
                conn.execute("ALTER TABLE merchant_items ADD COLUMN keyword_hint TEXT DEFAULT ''")

    def start_crawl_run(self, keyword: str, platform: str, merchants: List[str]) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO crawl_runs (keyword, platform, merchants, started_at, status)
                VALUES (?, ?, ?, ?, 'running')
                """,
                (keyword, platform, ",".join(merchants), now_iso()),
            )
            return int(cur.lastrowid)

    def finish_crawl_run(
        self,
        run_id: int,
        items_found: int,
        items_saved: int,
        status: str = "success",
        error: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE crawl_runs
                SET items_found = ?, items_saved = ?, finished_at = ?, status = ?, error = ?
                WHERE id = ?
                """,
                (items_found, items_saved, now_iso(), status, error, run_id),
            )

    def _upsert_game(
        self,
        conn: sqlite3.Connection,
        canonical_key: str,
        platform: str,
        name: str,
        meta: Dict[str, Any],
        is_accessory: int,
    ) -> int:
        ts = now_iso()
        row = conn.execute(
            "SELECT * FROM games WHERE canonical_key = ?",
            (canonical_key,),
        ).fetchone()

        title_en = str(meta.get("title_en") or "").strip()
        cover = str(meta.get("cover") or "").strip()
        language = str(meta.get("language") or "").strip()
        genres = str(meta.get("genres") or "").strip()
        metacritic = str(meta.get("metacritic") or "").strip()
        release_date = str(meta.get("release_date") or "").strip()
        developer = str(meta.get("developer") or "").strip()
        brief = str(meta.get("brief") or "").strip()

        if row is None:
            cur = conn.execute(
                """
                INSERT INTO games (
                    canonical_key, platform, name, title_en, cover, language,
                    genres, metacritic, release_date, developer, brief, is_accessory, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    canonical_key,
                    platform,
                    name,
                    title_en,
                    cover,
                    language,
                    genres,
                    metacritic,
                    release_date,
                    developer,
                    brief,
                    is_accessory,
                    ts,
                ),
            )
            return int(cur.lastrowid)

        # 优先保留更完整的信息（例如老猎人的英文名、评分、发售日、简介）
        def pick(existing: str, new_val: str) -> str:
            if new_val and (not existing or len(new_val) > len(existing)):
                return new_val
            return existing

        # 游戏名优先选更完整规范的正式展示名（如「马里奥赛车8」优于「马车8」、「塞尔达传说 织梦岛」优于「织梦岛」）
        best_name = row["name"]
        if not best_name and name:
            best_name = name
        elif name and name != best_name:
            if "塞尔达传说" in name and "塞尔达传说" not in best_name:
                best_name = name
            elif "马里奥赛车8" in name and best_name in ("马车8", "马车 8"):
                best_name = name
            elif name.startswith(best_name) and len(name) > len(best_name) and name != f"{best_name} {best_name}":
                best_name = name
            elif best_name == f"{name} {name}":
                best_name = name

        conn.execute(
            """
            UPDATE games SET
                platform = ?,
                name = ?,
                title_en = ?,
                cover = ?,
                language = ?,
                genres = ?,
                metacritic = ?,
                release_date = ?,
                developer = ?,
                brief = ?,
                is_accessory = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                platform or row["platform"],
                best_name,
                row["title_en"] or title_en,
                row["cover"] or cover,
                pick(row["language"] or "", language),
                pick(row["genres"] or "", genres),
                row["metacritic"] or metacritic,
                row["release_date"] or release_date,
                row["developer"] or developer,
                pick(row["brief"] or "", brief),
                1 if (row["is_accessory"] or is_accessory) else 0,
                ts,
                row["id"],
            ),
        )
        return int(row["id"])

    def save_merchant_item(self, item: Dict[str, Any]) -> Tuple[int, int]:
        """写入单个商家商品及其 SKU 与历史价格，返回 (game_id, merchant_item_id)。"""
        ts = now_iso()
        norm = normalize_game(
            raw_name=str(item["raw_name"]),
            explicit_platform=str(item.get("platform") or ""),
            alias=str(item.get("alias") or ""),
            keyword_hint=str(item.get("keyword_hint") or ""),
        )

        with self.connect() as conn:
            game_id = self._upsert_game(
                conn=conn,
                canonical_key=norm.canonical_key,
                platform=norm.platform,
                name=norm.clean_name,
                meta=item.get("game_meta") or {},
                is_accessory=norm.is_accessory,
            )

            existing = conn.execute(
                """
                SELECT id, recycle_price, recycle_internal_price, in_diff, out_diff,
                       is_recycle, out_recycle, recycle_remark, price_note, new_sale_price,
                       alias, keyword_hint, raw_url
                FROM merchant_items
                WHERE merchant_code = ? AND store_item_id = ?
                """,
                (item["merchant_code"], str(item["store_item_id"])),
            ).fetchone()

            if existing is None:
                cur = conn.execute(
                    """
                    INSERT INTO merchant_items (
                        game_id, merchant_code, merchant_name, store_item_id, raw_name, platform,
                        alias, keyword_hint,
                        used_sale_price, new_sale_price, recycle_price, recycle_internal_price,
                        in_diff, out_diff, is_recycle, out_recycle,
                        stock, sales, recycle_count, recycle_remark, price_note, raw_url, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        game_id,
                        item["merchant_code"],
                        item["merchant_name"],
                        str(item["store_item_id"]),
                        item["raw_name"],
                        norm.platform,
                        str(item.get("alias") or ""),
                        str(item.get("keyword_hint") or ""),
                        item.get("used_sale_price"),
                        item.get("new_sale_price"),
                        item.get("recycle_price", -1),
                        item.get("recycle_internal_price", -1),
                        item.get("in_diff"),
                        item.get("out_diff"),
                        int(item.get("is_recycle") or 0),
                        int(item.get("out_recycle") or 0),
                        int(item.get("stock") or 0),
                        int(item.get("sales") or 0),
                        int(item.get("recycle_count") or 0),
                        str(item.get("recycle_remark") or ""),
                        str(item.get("price_note") or ""),
                        str(item.get("raw_url") or ""),
                        ts,
                    ),
                )
                merchant_item_id = int(cur.lastrowid)
            else:
                merchant_item_id = int(existing["id"])
                incoming_note = str(item.get("price_note") or "")
                existing_note = str(existing["price_note"] or "")
                # 防止列表粗略快照（「待刷新」）覆盖掉库里此前已拉取过的精确详情回收价
                incoming_is_rough = "待刷新" in incoming_note
                existing_has_exact = (
                    existing["recycle_price"] is not None
                    and float(existing["recycle_price"]) > 0
                    and "待刷新" not in existing_note
                )
                keep_exact = incoming_is_rough and existing_has_exact

                conn.execute(
                    """
                    UPDATE merchant_items SET
                        game_id = ?, merchant_name = ?, raw_name = ?, platform = ?,
                        alias = ?, keyword_hint = ?,
                        used_sale_price = ?, new_sale_price = ?, recycle_price = ?, recycle_internal_price = ?,
                        in_diff = ?, out_diff = ?, is_recycle = ?, out_recycle = ?,
                        stock = ?, sales = ?, recycle_count = ?, recycle_remark = ?,
                        price_note = ?, raw_url = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        game_id,
                        item["merchant_name"],
                        item["raw_name"],
                        norm.platform,
                        str(item.get("alias") or "") or (existing["alias"] or ""),
                        str(item.get("keyword_hint") or "") or (existing["keyword_hint"] or ""),
                        item.get("used_sale_price"),
                        existing["new_sale_price"] if (keep_exact and item.get("new_sale_price") is None) else item.get("new_sale_price"),
                        existing["recycle_price"] if keep_exact else item.get("recycle_price", -1),
                        existing["recycle_internal_price"] if keep_exact else item.get("recycle_internal_price", -1),
                        existing["in_diff"] if keep_exact else item.get("in_diff"),
                        existing["out_diff"] if keep_exact else item.get("out_diff"),
                        existing["is_recycle"] if keep_exact else int(item.get("is_recycle") or 0),
                        existing["out_recycle"] if keep_exact else int(item.get("out_recycle") or 0),
                        int(item.get("stock") or 0),
                        int(item.get("sales") or 0),
                        int(item.get("recycle_count") or 0),
                        (existing["recycle_remark"] or "") if keep_exact else str(item.get("recycle_remark") or ""),
                        existing_note if keep_exact else incoming_note,
                        (existing["raw_url"] or "") if keep_exact else str(item.get("raw_url") or ""),
                        ts,
                        merchant_item_id,
                    ),
                )

            # SKUs
            for sku in item.get("skus") or []:
                conn.execute(
                    """
                    INSERT INTO skus (
                        merchant_item_id, sku_id, sku_title, is_new, sale_price,
                        stock, is_recycle, day_sale, day_recycle, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(merchant_item_id, sku_id) DO UPDATE SET
                        sku_title = excluded.sku_title,
                        is_new = excluded.is_new,
                        sale_price = excluded.sale_price,
                        stock = excluded.stock,
                        is_recycle = excluded.is_recycle,
                        day_sale = excluded.day_sale,
                        day_recycle = excluded.day_recycle,
                        updated_at = excluded.updated_at
                    """,
                    (
                        merchant_item_id,
                        str(sku["sku_id"]),
                        str(sku.get("sku_title") or ""),
                        int(sku.get("is_new") or 0),
                        sku.get("sale_price"),
                        int(sku.get("stock") or 0),
                        int(sku.get("is_recycle") or 0),
                        int(sku.get("day_sale") or 0),
                        int(sku.get("day_recycle") or 0),
                        ts,
                    ),
                )

            # History points
            for hp in item.get("history") or []:
                price = hp.get("price")
                if price is None:
                    continue
                price_f = float(price)
                if price_f <= 0:
                    continue
                conn.execute(
                    """
                    INSERT INTO price_history (
                        merchant_item_id, ymd, sku_title, price_type, price,
                        est_recycle_price, diff, source, recorded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(merchant_item_id, ymd, price_type, sku_title) DO UPDATE SET
                        price = excluded.price,
                        est_recycle_price = excluded.est_recycle_price,
                        diff = excluded.diff,
                        source = CASE WHEN price_history.source = 'upstream' THEN 'upstream' ELSE excluded.source END,
                        recorded_at = excluded.recorded_at
                    """,
                    (
                        merchant_item_id,
                        str(hp["ymd"]),
                        str(hp.get("sku_title") or ""),
                        str(hp.get("price_type") or "used_sale"),
                        price_f,
                        hp.get("est_recycle_price"),
                        float(hp.get("diff") or 0),
                        str(hp.get("source") or "snapshot"),
                        ts,
                    ),
                )

        return game_id, merchant_item_id

    def remerge_all(self) -> Dict[str, int]:
        """用最新 normalizer 规则重新归并所有 merchant_items 到 games 表。"""
        with self.connect() as conn:
            items = conn.execute(
                """
                SELECT mi.*, g.title_en, g.cover, g.language, g.genres, g.metacritic,
                       g.release_date, g.developer, g.brief
                FROM merchant_items mi
                LEFT JOIN games g ON g.id = mi.game_id
                """
            ).fetchall()

            moved = 0
            for row in items:
                norm = normalize_game(
                    raw_name=row["raw_name"],
                    explicit_platform=row["platform"],
                    alias=row["alias"] or "",
                    keyword_hint=row["keyword_hint"] or "",
                )
                meta = {
                    "title_en": row["title_en"] or "",
                    "cover": row["cover"] or "",
                    "language": row["language"] or "",
                    "genres": row["genres"] or "",
                    "metacritic": row["metacritic"] or "",
                    "release_date": row["release_date"] or "",
                    "developer": row["developer"] or "",
                    "brief": row["brief"] or "",
                }
                new_game_id = self._upsert_game(
                    conn=conn,
                    canonical_key=norm.canonical_key,
                    platform=norm.platform,
                    name=norm.clean_name,
                    meta=meta,
                    is_accessory=norm.is_accessory,
                )
                if new_game_id != row["game_id"]:
                    conn.execute(
                        "UPDATE merchant_items SET game_id = ?, platform = ? WHERE id = ?",
                        (new_game_id, norm.platform, row["id"]),
                    )
                    moved += 1

            # 清理孤立 games
            cur = conn.execute(
                "DELETE FROM games WHERE id NOT IN (SELECT DISTINCT game_id FROM merchant_items)"
            )
            deleted = cur.rowcount or 0
            total_games = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
            return {"items": len(items), "moved": moved, "deleted_orphans": deleted, "total_games": total_games}

    def list_games(
        self,
        q: str = "",
        platform: str = "",
        only_matched: bool = False,
        hide_accessory: bool = True,
        sort: str = "max_recycle",
        merchant: str = "",
        min_merchants: int = 0,
    ) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            where = []
            params: List[Any] = []
            if platform and platform.upper() != "ALL":
                where.append("g.platform = ?")
                params.append(platform.upper())
            if hide_accessory:
                where.append("g.is_accessory = 0")
            if q.strip():
                like = f"%{q.strip()}%"
                where.append("(g.name LIKE ? OR g.title_en LIKE ? OR g.canonical_key LIKE ? OR g.genres LIKE ?)")
                params.extend([like, like, like, like])

            where_sql = f"WHERE {' AND '.join(where)}" if where else ""
            games = conn.execute(
                f"SELECT * FROM games g {where_sql}",
                params,
            ).fetchall()

            if not games:
                return []

            analytics_map = compute_all_analytics(conn)

            game_ids = [g["id"] for g in games]
            placeholders = ",".join("?" for _ in game_ids)

            mi_rows = conn.execute(
                f"""
                SELECT mi.*,
                       (SELECT COUNT(*) FROM price_history ph WHERE ph.merchant_item_id = mi.id) AS history_count,
                       (SELECT COUNT(*) FROM skus s WHERE s.merchant_item_id = mi.id) AS sku_count
                FROM merchant_items mi
                WHERE mi.game_id IN ({placeholders})
                """,
                game_ids,
            ).fetchall()

            # 最近涨跌额（取每个 merchant_item 最新一条非 0 或最新一条 upstream diff）
            diff_rows = conn.execute(
                f"""
                SELECT ph.merchant_item_id, ph.ymd, ph.diff, ph.price
                FROM price_history ph
                INNER JOIN (
                    SELECT merchant_item_id, MAX(ymd) AS max_ymd
                    FROM price_history
                    WHERE price_type = 'used_sale' AND diff != 0
                    GROUP BY merchant_item_id
                ) latest
                ON ph.merchant_item_id = latest.merchant_item_id AND ph.ymd = latest.max_ymd
                WHERE ph.price_type = 'used_sale'
                """
            ).fetchall()
            latest_diff_by_mi: Dict[int, Dict[str, Any]] = {}
            for d in diff_rows:
                latest_diff_by_mi[int(d["merchant_item_id"])] = {
                    "ymd": d["ymd"],
                    "diff": float(d["diff"]),
                    "price": float(d["price"]),
                }

            by_game: Dict[int, List[Dict[str, Any]]] = {gid: [] for gid in game_ids}
            for mi in mi_rows:
                item = dict(mi)
                item["latest_change"] = latest_diff_by_mi.get(int(mi["id"]))
                by_game[int(mi["game_id"])].append(item)

            # 单条批量 SQL 聚合每个游戏的历史二手每日均价（最多最近 12 个点）
            spark_rows = conn.execute(
                f"""
                SELECT mi.game_id, ph.ymd, AVG(ph.price) AS avg_price
                FROM price_history ph
                INNER JOIN merchant_items mi ON ph.merchant_item_id = mi.id
                WHERE mi.game_id IN ({placeholders})
                  AND ph.price_type = 'used_sale'
                  AND ph.price > 0
                GROUP BY mi.game_id, ph.ymd
                ORDER BY mi.game_id, ph.ymd ASC
                """,
                game_ids,
            ).fetchall()
            sparkline_by_game: Dict[int, List[Any]] = {}
            for sr in spark_rows:
                gid = int(sr["game_id"])
                val = round(float(sr["avg_price"]), 1)
                sparkline_by_game.setdefault(gid, []).append(int(val) if val.is_integer() else val)
            for gid, pts in sparkline_by_game.items():
                if len(pts) < 2:
                    sparkline_by_game[gid] = []
                elif len(pts) > 12:
                    sparkline_by_game[gid] = pts[-12:]

            result: List[Dict[str, Any]] = []
            for g in games:
                offers = by_game.get(int(g["id"]), [])
                if not offers:
                    continue
                distinct_merchants = sorted({o["merchant_code"] for o in offers})
                req_min = max(min_merchants, 2 if only_matched else 0)
                if req_min and len(distinct_merchants) < req_min:
                    continue
                if merchant and merchant.strip() and merchant.strip().lower() not in distinct_merchants:
                    continue

                max_recycle_price = -1.0
                max_recycle_merchant = ""
                max_recycle_merchant_code = ""
                max_internal_recycle_price = -1.0
                min_used_price: Optional[float] = None
                min_used_merchant = ""
                min_used_merchant_code = ""
                min_new_price: Optional[float] = None
                total_stock = 0
                history_points = 0
                latest_update = g["updated_at"]
                latest_change = None

                offers_by_merchant: Dict[str, Dict[str, Any]] = {}
                danger_merchants: List[str] = []
                for o in offers:
                    m_code = o["merchant_code"]
                    risk = get_merchant_risk(m_code)
                    excluded = bool(risk["exclude_from_best_recycle"])
                    if risk["risk_level"] == "danger":
                        danger_merchants.append(m_code)

                    offers_by_merchant[m_code] = {
                        "merchant_code": m_code,
                        "merchant_name": o["merchant_name"],
                        "store_item_id": o["store_item_id"],
                        "raw_name": o["raw_name"],
                        "used_sale_price": o["used_sale_price"],
                        "new_sale_price": o["new_sale_price"],
                        "recycle_price": o["recycle_price"],
                        "recycle_internal_price": o["recycle_internal_price"],
                        "in_diff": o["in_diff"],
                        "out_diff": o["out_diff"],
                        "is_recycle": o["is_recycle"],
                        "out_recycle": o["out_recycle"],
                        "stock": o["stock"],
                        "sales": o["sales"],
                        "price_note": o["price_note"],
                        "history_count": o["history_count"],
                        "updated_at": o["updated_at"],
                        "risk_level": risk["risk_level"],
                        "risk_label": risk["risk_label"],
                        "risk_reason": risk["risk_reason"],
                        "exclude_from_best_recycle": excluded,
                    }

                    # 高危避雷商家（如百变兑）不参与最高回收推荐，避免虚高报价误导寄卡
                    rp = o["recycle_price"]
                    if not excluded and rp is not None and float(rp) > 0 and float(rp) > max_recycle_price:
                        max_recycle_price = float(rp)
                        max_recycle_merchant = o["merchant_name"]
                        max_recycle_merchant_code = m_code

                    irp = o["recycle_internal_price"]
                    if not excluded and irp is not None and float(irp) > 0 and float(irp) > max_internal_recycle_price:
                        max_internal_recycle_price = float(irp)

                    up = o["used_sale_price"]
                    if up is not None and float(up) > 0:
                        if min_used_price is None or float(up) < min_used_price:
                            min_used_price = float(up)
                            min_used_merchant = o["merchant_name"]
                            min_used_merchant_code = m_code

                    np = o["new_sale_price"]
                    if np is not None and float(np) > 0:
                        if min_new_price is None or float(np) < min_new_price:
                            min_new_price = float(np)

                    total_stock += int(o["stock"] or 0)
                    history_points += int(o["history_count"] or 0)
                    if o["updated_at"] and o["updated_at"] > latest_update:
                        latest_update = o["updated_at"]
                    if o.get("latest_change"):
                        if latest_change is None or o["latest_change"]["ymd"] > latest_change["ymd"]:
                            latest_change = o["latest_change"]

                spread: Optional[float] = None
                if min_used_price is not None and max_recycle_price > 0:
                    spread = round(min_used_price - max_recycle_price, 2)

                an = analytics_map.get(int(g["id"]), {})

                result.append(
                    {
                        "id": int(g["id"]),
                        "canonical_key": g["canonical_key"],
                        "platform": g["platform"],
                        "name": g["name"],
                        "title_en": g["title_en"],
                        "cover": g["cover"],
                        "language": g["language"],
                        "genres": g["genres"],
                        "metacritic": g["metacritic"],
                        "release_date": g["release_date"],
                        "developer": g["developer"],
                        "is_accessory": int(g["is_accessory"]),
                        "merchant_count": len(distinct_merchants),
                        "merchants": distinct_merchants,
                        "has_danger_offer": bool(danger_merchants),
                        "danger_merchants": sorted(set(danger_merchants)),
                        "max_recycle_price": max_recycle_price if max_recycle_price > 0 else None,
                        "max_recycle_merchant": max_recycle_merchant,
                        "max_recycle_merchant_code": max_recycle_merchant_code,
                        "max_internal_recycle_price": max_internal_recycle_price if max_internal_recycle_price > 0 else None,
                        "best_buyout_price": an.get("best_buyout_price"),
                        "best_buyout_merchant": an.get("best_buyout_merchant", ""),
                        "best_buyout_merchant_code": an.get("best_buyout_merchant_code", ""),
                        "best_any_recycle_price": an.get("best_any_recycle_price"),
                        "best_any_recycle_merchant": an.get("best_any_recycle_merchant", ""),
                        "buyout_count": an.get("buyout_count", 0),
                        "safe_recycle_count": an.get("safe_recycle_count", 0),
                        "min_used_price": min_used_price,
                        "min_used_merchant": min_used_merchant,
                        "min_used_merchant_code": min_used_merchant_code,
                        "min_new_price": min_new_price,
                        "spread": spread,
                        "spread_pct": an.get("spread_pct"),
                        "buyout_loss": an.get("buyout_loss"),
                        "amp_pct": an.get("amp_pct"),
                        "change_pct": an.get("change_pct"),
                        "latest_diff": an.get("latest_diff"),
                        "history_days": an.get("history_days", 0),
                        "volatility_level": an.get("volatility_level", "样本不足"),
                        "liquidity_score": an.get("liquidity_score", 0.0),
                        "exit_tier": an.get("exit_tier", "danger"),
                        "exit_label": an.get("exit_label", "高危锁死"),
                        "hardcore_score": an.get("hardcore_score", 0.0),
                        "total_stock": total_stock,
                        "history_points": history_points,
                        "latest_change": latest_change,
                        "updated_at": latest_update,
                        "sparkline": sparkline_by_game.get(int(g["id"]), []),
                        "offers": offers_by_merchant,
                    }
                )

            sort_key = (sort or "max_recycle").lower()
            if sort_key == "min_used":
                result.sort(key=lambda x: (x["min_used_price"] is None, x["min_used_price"] or 999999))
            elif sort_key == "spread":
                # 价差从小到大（甚至负数=倒挂套利空间）
                result.sort(key=lambda x: (x["spread"] is None, x["spread"] if x["spread"] is not None else 999999))
            elif sort_key == "history":
                result.sort(key=lambda x: (-x["history_points"], -(x["max_recycle_price"] or -1)))
            elif sort_key == "updated":
                result.sort(key=lambda x: x["updated_at"] or "", reverse=True)
            elif sort_key == "hardcore":
                result.sort(key=lambda x: (-(x["hardcore_score"] or 0), -(x["liquidity_score"] or 0)))
            elif sort_key == "volatile":
                result.sort(key=lambda x: (x["amp_pct"] is None, -(x["amp_pct"] or 0), -(x["liquidity_score"] or 0)))
            elif sort_key == "stable":
                result.sort(key=lambda x: (x["amp_pct"] is None, (x["amp_pct"] if x["amp_pct"] is not None else 9999), -(x["liquidity_score"] or 0)))
            elif sort_key == "highest_recycle":
                result.sort(key=lambda x: -(x["max_recycle_price"] or -1))
            else:
                result.sort(key=lambda x: (-x["merchant_count"], -(x["max_recycle_price"] or -1)))

            return result

    def get_game_detail(self, game_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            g = conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
            if g is None:
                return None

            offers_rows = conn.execute(
                """
                SELECT * FROM merchant_items
                WHERE game_id = ?
                ORDER BY CASE WHEN recycle_price > 0 THEN recycle_price ELSE -1 END DESC, merchant_code ASC
                """,
                (game_id,),
            ).fetchall()

            offers: List[Dict[str, Any]] = []
            history: List[Dict[str, Any]] = []
            danger_alerts: List[Dict[str, Any]] = []

            for o in offers_rows:
                offer = dict(o)
                risk = get_merchant_risk(o["merchant_code"])
                offer.update(risk)
                if risk["risk_level"] == "danger":
                    danger_alerts.append(
                        {
                            "merchant_code": o["merchant_code"],
                            "merchant_name": o["merchant_name"],
                            "risk_label": risk["risk_label"],
                            "risk_reason": risk["risk_reason"],
                            "recycle_price": o["recycle_price"],
                        }
                    )
                skus = conn.execute(
                    """
                    SELECT * FROM skus
                    WHERE merchant_item_id = ?
                    ORDER BY is_new ASC, CASE WHEN sale_price IS NULL THEN 999999 ELSE sale_price END ASC
                    """,
                    (o["id"],),
                ).fetchall()
                offer["skus"] = [dict(s) for s in skus]
                offers.append(offer)

                hp_rows = conn.execute(
                    """
                    SELECT ymd, sku_title, price_type, price, est_recycle_price, diff, source
                    FROM price_history
                    WHERE merchant_item_id = ?
                    ORDER BY ymd ASC, price_type ASC
                    """,
                    (o["id"],),
                ).fetchall()
                for hp in hp_rows:
                    pt = dict(hp)
                    pt["merchant_code"] = o["merchant_code"]
                    pt["merchant_name"] = o["merchant_name"]
                    history.append(pt)

            # 安全商家按外部回收价降序排前，高危避雷商家排后
            offers.sort(
                key=lambda x: (
                    1 if x.get("exclude_from_best_recycle") else 0,
                    -(float(x["recycle_price"]) if x.get("recycle_price") and float(x["recycle_price"]) > 0 else -1.0),
                    x["merchant_code"],
                )
            )

            safe_recycle_offers = [
                o for o in offers
                if not o.get("exclude_from_best_recycle")
                and o.get("recycle_price")
                and float(o["recycle_price"]) > 0
            ]
            max_recycle = max((float(o["recycle_price"]) for o in safe_recycle_offers), default=None)
            max_recycle_merchant = ""
            if max_recycle is not None:
                for o in safe_recycle_offers:
                    if float(o["recycle_price"]) == max_recycle:
                        max_recycle_merchant = o["merchant_name"]
                        break

            used_prices = [(float(o["used_sale_price"]), o["merchant_name"]) for o in offers if o["used_sale_price"] and float(o["used_sale_price"]) > 0]
            min_used, min_used_merchant = min(used_prices, key=lambda x: x[0]) if used_prices else (None, "")

            analytics_map = compute_all_analytics(conn)
            an = analytics_map.get(int(game_id), {})

            game_dict = dict(g)
            game_dict["merchant_count"] = len({o["merchant_code"] for o in offers})
            game_dict["max_recycle_price"] = max_recycle
            game_dict["max_recycle_merchant"] = max_recycle_merchant
            game_dict["best_buyout_price"] = an.get("best_buyout_price")
            game_dict["best_buyout_merchant"] = an.get("best_buyout_merchant", "")
            game_dict["best_buyout_merchant_code"] = an.get("best_buyout_merchant_code", "")
            game_dict["best_any_recycle_price"] = an.get("best_any_recycle_price")
            game_dict["best_any_recycle_merchant"] = an.get("best_any_recycle_merchant", "")
            game_dict["buyout_count"] = an.get("buyout_count", 0)
            game_dict["safe_recycle_count"] = an.get("safe_recycle_count", 0)
            game_dict["min_used_price"] = min_used
            game_dict["min_used_merchant"] = min_used_merchant
            game_dict["spread"] = round(min_used - max_recycle, 2) if (min_used is not None and max_recycle is not None) else None
            game_dict["spread_pct"] = an.get("spread_pct")
            game_dict["buyout_loss"] = an.get("buyout_loss")
            game_dict["amp_pct"] = an.get("amp_pct")
            game_dict["change_pct"] = an.get("change_pct")
            game_dict["latest_diff"] = an.get("latest_diff")
            game_dict["history_days"] = an.get("history_days", 0)
            game_dict["volatility_level"] = an.get("volatility_level", "样本不足")
            game_dict["liquidity_score"] = an.get("liquidity_score", 0.0)
            game_dict["exit_tier"] = an.get("exit_tier", "danger")
            game_dict["exit_label"] = an.get("exit_label", "高危锁死")
            game_dict["hardcore_score"] = an.get("hardcore_score", 0.0)
            game_dict["danger_alerts"] = danger_alerts
            game_dict["offers"] = offers
            game_dict["history"] = history
            return game_dict

    def get_stats(self) -> Dict[str, Any]:
        with self.connect() as conn:
            total_games = conn.execute("SELECT COUNT(*) FROM games WHERE is_accessory = 0").fetchone()[0]
            total_accessories = conn.execute("SELECT COUNT(*) FROM games WHERE is_accessory = 1").fetchone()[0]
            matched_games = conn.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT g.id
                    FROM games g
                    JOIN merchant_items mi ON mi.game_id = g.id
                    WHERE g.is_accessory = 0
                    GROUP BY g.id
                    HAVING COUNT(DISTINCT mi.merchant_code) >= 2
                )
                """
            ).fetchone()[0]
            total_offers = conn.execute("SELECT COUNT(*) FROM merchant_items").fetchone()[0]
            total_skus = conn.execute("SELECT COUNT(*) FROM skus").fetchone()[0]
            total_history = conn.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
            last_updated_row = conn.execute("SELECT MAX(updated_at) AS ts FROM merchant_items").fetchone()
            last_updated = last_updated_row["ts"] if last_updated_row and last_updated_row["ts"] else ""

            excluded_codes = [c for c in MERCHANTS if is_excluded_from_best_recycle(c)]
            if excluded_codes:
                excl_ph = ",".join("?" for _ in excluded_codes)
                avg_max_recycle_row = conn.execute(
                    f"""
                    SELECT AVG(max_rp) AS avg_rp FROM (
                        SELECT g.id, MAX(mi.recycle_price) AS max_rp
                        FROM games g
                        JOIN merchant_items mi ON mi.game_id = g.id
                        WHERE g.is_accessory = 0 AND mi.recycle_price > 0
                          AND mi.merchant_code NOT IN ({excl_ph})
                        GROUP BY g.id
                    )
                    """,
                    excluded_codes,
                ).fetchone()
            else:
                avg_max_recycle_row = conn.execute(
                    """
                    SELECT AVG(max_rp) AS avg_rp FROM (
                        SELECT g.id, MAX(mi.recycle_price) AS max_rp
                        FROM games g
                        JOIN merchant_items mi ON mi.game_id = g.id
                        WHERE g.is_accessory = 0 AND mi.recycle_price > 0
                        GROUP BY g.id
                    )
                    """
                ).fetchone()
            avg_max_recycle = round(float(avg_max_recycle_row["avg_rp"]), 1) if (avg_max_recycle_row and avg_max_recycle_row["avg_rp"] is not None) else None

            merchant_counts = {}
            for r in conn.execute(
                "SELECT merchant_code, COUNT(*) AS cnt FROM merchant_items GROUP BY merchant_code"
            ).fetchall():
                merchant_counts[r["merchant_code"]] = int(r["cnt"])

            recent_runs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM crawl_runs ORDER BY id DESC LIMIT 10"
                ).fetchall()
            ]

            deals_count = conn.execute("SELECT COUNT(*) FROM daily_deals").fetchone()[0]
            latest_deal_date_row = conn.execute("SELECT MAX(post_date) AS d FROM daily_deals").fetchone()
            latest_deal_date = latest_deal_date_row["d"] if latest_deal_date_row and latest_deal_date_row["d"] else ""
            latest_deals_count = (
                conn.execute("SELECT COUNT(*) FROM daily_deals WHERE post_date = ?", (latest_deal_date,)).fetchone()[0]
                if latest_deal_date
                else 0
            )
            holding_count = conn.execute("SELECT COUNT(*) FROM positions WHERE status = 'holding'").fetchone()[0]

            return {
                "total_games": int(total_games),
                "total_accessories": int(total_accessories),
                "matched_games": int(matched_games),
                "total_offers": int(total_offers),
                "total_skus": int(total_skus),
                "total_history": int(total_history),
                "avg_max_recycle": avg_max_recycle,
                "last_updated": last_updated,
                "deals_count": int(deals_count),
                "latest_deal_date": latest_deal_date,
                "latest_deals_count": int(latest_deals_count),
                "holding_count": int(holding_count),
                "merchant_counts": merchant_counts,
                "merchants": MERCHANTS,
                "recent_runs": recent_runs,
            }

    def save_daily_deals(self, deals: List[Dict[str, Any]]) -> int:
        if not deals:
            return 0
        ts = now_iso()
        saved = 0
        with self.connect() as conn:
            for d in deals:
                conn.execute(
                    """
                    INSERT INTO daily_deals (
                        source, author, post_id, post_date, post_title, post_url,
                        section, raw_name, platform, region, is_keycard, is_code,
                        deal_price, historical_low, deal_note, game_id, matched_name, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(post_id, raw_name, region, deal_price) DO UPDATE SET
                        post_date = excluded.post_date,
                        post_title = excluded.post_title,
                        post_url = excluded.post_url,
                        section = excluded.section,
                        platform = excluded.platform,
                        is_keycard = excluded.is_keycard,
                        is_code = excluded.is_code,
                        historical_low = excluded.historical_low,
                        deal_note = excluded.deal_note,
                        game_id = excluded.game_id,
                        matched_name = excluded.matched_name,
                        fetched_at = excluded.fetched_at
                    """,
                    (
                        str(d.get("source") or "xiaoheihe"),
                        str(d.get("author") or "笼中雀sama"),
                        str(d["post_id"]),
                        str(d["post_date"]),
                        str(d.get("post_title") or ""),
                        str(d.get("post_url") or ""),
                        str(d.get("section") or ""),
                        str(d["raw_name"]),
                        str(d.get("platform") or "NS"),
                        str(d.get("region") or ""),
                        int(d.get("is_keycard") or 0),
                        int(d.get("is_code") or 0),
                        float(d["deal_price"]),
                        float(d["historical_low"]) if d.get("historical_low") is not None else None,
                        str(d.get("deal_note") or ""),
                        int(d["game_id"]) if d.get("game_id") is not None else None,
                        str(d.get("matched_name") or ""),
                        ts,
                    ),
                )
                saved += 1
        return saved

    def list_daily_deals(
        self,
        date: str = "",
        platform: str = "",
        section: str = "",
        only_matched: bool = False,
        only_profit: bool = False,
        hide_code: bool = True,
    ) -> Dict[str, Any]:
        with self.connect() as conn:
            date_rows = conn.execute(
                "SELECT DISTINCT post_date FROM daily_deals ORDER BY post_date DESC"
            ).fetchall()
            dates = [str(r["post_date"]) for r in date_rows]

            active_date = date.strip()
            if active_date == "ALL":
                active_date = ""

            sec_rows = (
                conn.execute(
                    "SELECT DISTINCT section FROM daily_deals WHERE post_date = ? ORDER BY section ASC",
                    (active_date,),
                ).fetchall()
                if active_date
                else conn.execute("SELECT DISTINCT section FROM daily_deals ORDER BY section ASC").fetchall()
            )
            sections = [str(r["section"]) for r in sec_rows if r["section"]]

            where: List[str] = []
            params: List[Any] = []
            if active_date:
                where.append("dd.post_date = ?")
                params.append(active_date)
            if platform and platform.upper() != "ALL":
                where.append("dd.platform = ?")
                params.append(platform.upper())
            if section and section != "ALL":
                where.append("dd.section = ?")
                params.append(section)
            if only_matched:
                where.append("dd.game_id IS NOT NULL")
            if hide_code:
                where.append("dd.is_code = 0")

            where_sql = f"WHERE {' AND '.join(where)}" if where else ""
            rows = conn.execute(
                f"""
                SELECT dd.*, g.cover AS game_cover, g.name AS game_name,
                       (SELECT COUNT(*) FROM price_history ph
                        JOIN merchant_items mi ON mi.id = ph.merchant_item_id
                        WHERE mi.game_id = dd.game_id) AS history_points
                FROM daily_deals dd
                LEFT JOIN games g ON g.id = dd.game_id
                {where_sql}
                ORDER BY dd.post_date DESC, dd.id ASC
                """,
                params,
            ).fetchall()

            analytics_map = compute_all_analytics(conn)

            # 帖子链接列表
            post_where = "WHERE post_date = ?" if active_date else ""
            post_params = (active_date,) if active_date else ()
            post_rows = conn.execute(
                f"""
                SELECT DISTINCT post_id, post_date, post_title, post_url
                FROM daily_deals
                {post_where}
                ORDER BY post_date DESC, post_id DESC
                """,
                post_params,
            ).fetchall()
            posts = [dict(r) for r in post_rows]

            items: List[Dict[str, Any]] = []
            for r in rows:
                gid = int(r["game_id"]) if r["game_id"] is not None else None
                an = analytics_map.get(gid, {}) if gid is not None else {}
                deal_price = float(r["deal_price"])
                best_buyout = an.get("best_buyout_price")
                best_any = an.get("best_any_recycle_price")
                est_net_buyout = round(float(best_buyout) - deal_price - DEFAULT_SHIP_COST, 2) if best_buyout is not None else None
                est_net_any = round(float(best_any) - deal_price - DEFAULT_SHIP_COST, 2) if best_any is not None else None

                if only_profit:
                    if est_net_buyout is None or est_net_buyout < -10.0:
                        continue

                items.append(
                    {
                        "id": int(r["id"]),
                        "source": r["source"],
                        "author": r["author"],
                        "post_id": r["post_id"],
                        "post_date": r["post_date"],
                        "post_title": r["post_title"],
                        "post_url": r["post_url"],
                        "section": r["section"],
                        "raw_name": r["raw_name"],
                        "platform": r["platform"],
                        "region": r["region"],
                        "is_keycard": int(r["is_keycard"]),
                        "is_code": int(r["is_code"]),
                        "deal_price": deal_price,
                        "historical_low": float(r["historical_low"]) if r["historical_low"] is not None else None,
                        "deal_note": r["deal_note"],
                        "game_id": gid,
                        "matched_name": r["matched_name"] or r["game_name"] or "",
                        "cover": r["game_cover"] or "",
                        "history_points": int(r["history_points"] or 0),
                        "best_buyout_price": best_buyout,
                        "best_buyout_merchant": an.get("best_buyout_merchant", ""),
                        "best_buyout_merchant_code": an.get("best_buyout_merchant_code", ""),
                        "best_any_recycle_price": best_any,
                        "best_any_recycle_merchant": an.get("best_any_recycle_merchant", ""),
                        "best_any_recycle_merchant_code": an.get("best_any_recycle_merchant_code", ""),
                        "est_net_buyout": est_net_buyout,
                        "est_net_any": est_net_any,
                        "exit_tier": an.get("exit_tier", "") if gid else "",
                        "exit_label": an.get("exit_label", "") if gid else "",
                        "amp_pct": an.get("amp_pct"),
                        "volatility_level": an.get("volatility_level", "样本不足"),
                        "liquidity_score": an.get("liquidity_score", 0.0),
                        "fetched_at": r["fetched_at"],
                    }
                )

            # 默认按买断净盈亏降序（有买断价的排前面）
            items.sort(
                key=lambda x: (
                    0 if x["est_net_buyout"] is not None else (1 if x["est_net_any"] is not None else 2),
                    -(x["est_net_buyout"] if x["est_net_buyout"] is not None else -99999),
                    -(x["est_net_any"] if x["est_net_any"] is not None else -99999),
                    x["deal_price"],
                )
            )

            matched_count = sum(1 for x in items if x["game_id"] is not None)
            profit_buyout_count = sum(1 for x in items if x["est_net_buyout"] is not None and x["est_net_buyout"] >= 0)
            free_play_count = sum(1 for x in items if x["est_net_buyout"] is not None and x["est_net_buyout"] >= -10)

            return {
                "date": active_date or (dates[0] if dates else ""),
                "dates": dates,
                "sections": sections,
                "posts": posts,
                "summary": {
                    "total": len(items),
                    "matched": matched_count,
                    "profit_buyout": profit_buyout_count,
                    "free_play": free_play_count,
                },
                "items": items,
            }

    def list_positions(self) -> Dict[str, Any]:
        today = datetime.now().date()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT p.*, g.cover AS game_cover
                FROM positions p
                LEFT JOIN games g ON g.id = p.game_id
                ORDER BY CASE WHEN p.status = 'holding' THEN 0 ELSE 1 END, p.buy_date ASC, p.id DESC
                """
            ).fetchall()
            analytics_map = compute_all_analytics(conn)

            items: List[Dict[str, Any]] = []
            holding_count = 0
            total_invested = 0.0
            total_buyout_value = 0.0
            total_unrealized_pnl = 0.0
            sold_count = 0
            sold_net_cost = 0.0

            for r in rows:
                gid = int(r["game_id"]) if r["game_id"] is not None else None
                an = analytics_map.get(gid, {}) if gid is not None else {}
                buy_price = float(r["buy_price"])
                ship_cost = float(r["ship_cost"] if r["ship_cost"] is not None else DEFAULT_SHIP_COST)
                target_days = int(r["target_days"] or 7)
                breakeven = round(buy_price + ship_cost, 2)

                try:
                    buy_d = datetime.strptime(str(r["buy_date"]), "%Y-%m-%d").date()
                except ValueError:
                    buy_d = today

                if r["status"] == "sold" and r["sell_date"]:
                    try:
                        sell_d = datetime.strptime(str(r["sell_date"]), "%Y-%m-%d").date()
                        days_held = max(0, (sell_d - buy_d).days)
                    except ValueError:
                        days_held = max(0, (today - buy_d).days)
                else:
                    days_held = max(0, (today - buy_d).days)

                best_buyout = an.get("best_buyout_price")
                best_any = an.get("best_any_recycle_price")
                latest_diff = an.get("latest_diff")

                unrealized_pnl: Optional[float] = None
                realized_pnl: Optional[float] = None
                freshness_status = "fresh"
                freshness_label = "稳健耐放"

                if r["status"] == "holding":
                    holding_count += 1
                    total_invested += buy_price
                    if best_buyout is not None:
                        unrealized_pnl = round(float(best_buyout) - buy_price - ship_cost, 2)
                        total_buyout_value += float(best_buyout)
                        total_unrealized_pnl += unrealized_pnl
                    if latest_diff is not None and float(latest_diff) <= -5:
                        freshness_status = "dropping"
                        freshness_label = "正在下跌趁热卖"
                    elif (unrealized_pnl is not None and unrealized_pnl >= 0) or days_held >= target_days:
                        freshness_status = "sell_now"
                        freshness_label = "已可回血" if (unrealized_pnl is not None and unrealized_pnl >= 0) else "到期快出"
                else:
                    sold_count += 1
                    if r["sell_price"] is not None:
                        realized_pnl = round(float(r["sell_price"]) - buy_price - ship_cost, 2)
                        sold_net_cost += realized_pnl

                items.append(
                    {
                        "id": int(r["id"]),
                        "game_id": gid,
                        "game_name": r["game_name"],
                        "platform": r["platform"],
                        "cover": r["game_cover"] or "",
                        "buy_price": buy_price,
                        "buy_date": r["buy_date"],
                        "buy_channel": r["buy_channel"],
                        "target_days": target_days,
                        "ship_cost": ship_cost,
                        "breakeven_price": breakeven,
                        "status": r["status"],
                        "sell_price": float(r["sell_price"]) if r["sell_price"] is not None else None,
                        "sell_date": r["sell_date"] or "",
                        "sell_shop": r["sell_shop"] or "",
                        "note": r["note"] or "",
                        "days_held": days_held,
                        "best_buyout_price": best_buyout,
                        "best_buyout_merchant": an.get("best_buyout_merchant", ""),
                        "best_any_recycle_price": best_any,
                        "best_any_recycle_merchant": an.get("best_any_recycle_merchant", ""),
                        "unrealized_pnl": unrealized_pnl,
                        "realized_pnl": realized_pnl,
                        "exit_tier": an.get("exit_tier", "") if gid else "",
                        "exit_label": an.get("exit_label", "") if gid else "",
                        "latest_diff": latest_diff,
                        "freshness_status": freshness_status,
                        "freshness_label": freshness_label,
                        "created_at": r["created_at"],
                        "updated_at": r["updated_at"],
                    }
                )

            return {
                "summary": {
                    "holding_count": holding_count,
                    "total_invested": round(total_invested, 2),
                    "total_buyout_value": round(total_buyout_value, 2),
                    "total_unrealized_pnl": round(total_unrealized_pnl, 2),
                    "sold_count": sold_count,
                    "sold_net_pnl": round(sold_net_cost, 2),
                },
                "items": items,
            }

    def create_position(self, data: Dict[str, Any]) -> Dict[str, Any]:
        ts = now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO positions (
                    game_id, game_name, platform, buy_price, buy_date, buy_channel,
                    target_days, ship_cost, status, note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'holding', ?, ?, ?)
                """,
                (
                    int(data["game_id"]) if data.get("game_id") is not None else None,
                    str(data["game_name"]).strip(),
                    str(data.get("platform") or "NS").upper(),
                    float(data["buy_price"]),
                    str(data.get("buy_date") or today_ymd()),
                    str(data.get("buy_channel") or "").strip(),
                    int(data.get("target_days") or 7),
                    float(data.get("ship_cost") if data.get("ship_cost") is not None else DEFAULT_SHIP_COST),
                    str(data.get("note") or "").strip(),
                    ts,
                    ts,
                ),
            )
            new_id = int(cur.lastrowid)
        listing = self.list_positions()
        for item in listing["items"]:
            if item["id"] == new_id:
                return item
        return {"id": new_id}

    def update_position(self, pos_id: int, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        allowed = (
            "game_name", "platform", "buy_price", "buy_date", "buy_channel",
            "target_days", "ship_cost", "status", "sell_price", "sell_date", "sell_shop", "note",
        )
        updates: List[str] = []
        params: List[Any] = []
        for k in allowed:
            if k in data and data[k] is not None:
                updates.append(f"{k} = ?")
                params.append(data[k])
        if not updates:
            return None
        updates.append("updated_at = ?")
        params.append(now_iso())
        params.append(int(pos_id))
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE positions SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            if cur.rowcount == 0:
                return None
        listing = self.list_positions()
        for item in listing["items"]:
            if item["id"] == int(pos_id):
                return item
        return None

    def delete_position(self, pos_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM positions WHERE id = ?", (int(pos_id),))
            return (cur.rowcount or 0) > 0

    def export_snapshot(
        self,
        json_path: Path | str = SNAPSHOT_JSON_PATH,
        js_path: Path | str = SNAPSHOT_JS_PATH,
    ) -> Dict[str, Any]:
        json_p = Path(json_path)
        js_p = Path(js_path)
        json_p.parent.mkdir(parents=True, exist_ok=True)
        js_p.parent.mkdir(parents=True, exist_ok=True)

        stats = self.get_stats()
        games = self.list_games(hide_accessory=False, sort="max_recycle")
        deals_all = self.list_daily_deals(date="ALL", hide_code=False)
        details: Dict[str, Any] = {}
        for g in games:
            d = self.get_game_detail(int(g["id"]))
            if d is not None:
                details[str(g["id"])] = d

        payload = {
            "generated_at": now_iso(),
            "stats": stats,
            "games": games,
            "deals": deals_all,
            "details": details,
        }

        text = json.dumps(payload, ensure_ascii=False, indent=2)
        json_p.write_text(text, encoding="utf-8")
        js_p.write_text(f"window.__SNAPSHOT_DATA__ = {text};\n", encoding="utf-8")
        return {
            "json_path": str(json_p),
            "js_path": str(js_p),
            "games": len(games),
            "deals": len(deals_all["items"]),
            "matched_games": stats["matched_games"],
            "history_points": stats["total_history"],
        }

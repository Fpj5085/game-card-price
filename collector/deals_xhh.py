"""小黑盒博主「笼中雀sama」每日好价卡带/光盘免登录采集、结构化解析与本地回收匹配模块。"""

from __future__ import annotations

import hashlib
import html
import logging
import random
import re
import secrets
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests

from .analytics import compute_all_analytics
from .normalizer import SEP_RE, normalize_game

logger = logging.getLogger(__name__)

XHH_BASE = "https://api.xiaoheihe.cn"
XHH_USERID = "49613475"
XHH_AUTHOR = "笼中雀sama"
XHH_SOURCE = "xiaoheihe"
_CHARSET_WEB = "AB45STUVWZEFGJ6CH01D237IXYPQRKLMN89"

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"
)


def _vm(e: int) -> int:
    return (255 & ((e << 1) ^ 27)) if (e & 128) else (e << 1)


def _qm(e: int) -> int:
    return _vm(e) ^ e


def _dm(e: int) -> int:
    return _qm(_vm(e))


def _ym(e: int) -> int:
    return _dm(_qm(_vm(e)))


def _gm(e: int) -> int:
    return _ym(e) ^ _dm(e) ^ _qm(e)


def _km_full(e: List[int]) -> List[int]:
    t = list(e)
    a, b, c, d = t[0], t[1], t[2], t[3]
    t[0] = _gm(a) ^ _ym(b) ^ _dm(c) ^ _qm(d)
    t[1] = _qm(a) ^ _gm(b) ^ _ym(c) ^ _dm(d)
    t[2] = _dm(a) ^ _qm(b) ^ _gm(c) ^ _ym(d)
    t[3] = _ym(a) ^ _dm(b) ^ _qm(c) ^ _gm(d)
    return t


def _sv(s: str, charset: str) -> str:
    n = len(charset)
    return "".join(charset[ord(ch) % n] for ch in s)


def _av(s: str, charset: str, offset: int) -> str:
    sub = charset[:offset]
    n = len(sub)
    return "".join(sub[ord(ch) % n] for ch in s)


def _norm_path(path: str) -> str:
    return "/" + "/".join(p for p in path.split("/") if p) + "/"


def hkey_web(path: str, ts: int, nonce: str) -> str:
    comp1 = _av(str(ts), _CHARSET_WEB, -2)
    comp2 = _sv(_norm_path(path), _CHARSET_WEB)
    comp3 = _sv(nonce, _CHARSET_WEB)
    parts = [comp1, comp2, comp3]
    inter: List[str] = []
    maxlen = max(len(x) for x in parts)
    for i in range(maxlen):
        for p in parts:
            if i < len(p):
                inter.append(p[i])
    dig = hashlib.md5("".join(inter[:20]).encode("utf-8")).hexdigest()
    chk = sum(_km_full([ord(c) for c in dig[-6:]])) % 100
    return _av(dig[:5], _CHARSET_WEB, -4) + f"{chk:02d}"


def _build_session() -> requests.Session:
    sess = requests.Session()
    sess.trust_env = False
    sess.headers.update({"User-Agent": _UA, "Accept": "application/json, text/html, */*"})
    return sess


def _xhh_get(sess: requests.Session, path: str, extra_params: Dict[str, Any], timeout: int = 18) -> requests.Response:
    ts = int(time.time())
    nonce = secrets.token_hex(16).upper()
    params: Dict[str, Any] = {
        "os_type": "web",
        "app": "heybox",
        "client_type": "web",
        "version": "999.0.4",
        "x_client_type": "web",
        "x_os_type": "Windows",
        "x_app": "heybox_website",
        "heybox_id": "-1",
        "_time": ts,
        "nonce": nonce,
        "hkey": hkey_web(path, ts, nonce),
    }
    params.update(extra_params)
    resp = sess.get(f"{XHH_BASE}{path}", params=params, timeout=timeout)
    resp.raise_for_status()
    return resp


def _polite_sleep(min_s: float = 1.0, max_s: float = 1.5) -> None:
    time.sleep(random.uniform(min_s, max_s))


def html_to_lines(raw_html: str) -> List[str]:
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", raw_html, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</?(?:p|div|li|tr|h[1-6]|section|article|blockquote|ul|ol)[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines: List[str] = []
    for ln in text.splitlines():
        s = re.sub(r"\s+", " ", ln).strip()
        if s:
            lines.append(s)
    return lines


def fetch_deal_posts(sess: Optional[requests.Session] = None, days: int = 2) -> List[Dict[str, Any]]:
    own_sess = sess is None
    sess = sess or _build_session()
    try:
        resp = _xhh_get(
            sess,
            "/bbs/app/profile/events",
            {"userid": XHH_USERID, "list_type": "moment", "limit": 20, "offset": 0},
        )
        data = resp.json()
        moments = (data.get("result") or {}).get("moments") or []

        candidates: List[Dict[str, Any]] = []
        for m in moments:
            title = str(m.get("title") or "").strip()
            if "好价卡带" not in title and "好价光盘" not in title:
                continue
            link_id = str(m.get("linkid") or "").strip()
            if not link_id:
                continue
            create_at = m.get("create_at")
            if create_at:
                post_date = datetime.fromtimestamp(float(create_at)).strftime("%Y-%m-%d")
            else:
                post_date = datetime.now().strftime("%Y-%m-%d")
            share_url = str(m.get("share_url") or "").strip() or f"https://www.xiaoheihe.cn/app/bbs/link/{link_id}"
            candidates.append(
                {
                    "post_id": link_id,
                    "title": title,
                    "post_date": post_date,
                    "post_url": share_url,
                }
            )

        if not candidates:
            return []

        unique_dates = sorted({c["post_date"] for c in candidates}, reverse=True)[: max(1, days)]
        keep_dates = set(unique_dates)
        selected = [c for c in candidates if c["post_date"] in keep_dates]
        selected.sort(key=lambda x: (x["post_date"], x["post_id"]), reverse=True)
        return selected
    finally:
        if own_sess:
            sess.close()


def fetch_post_html(link_id: str, sess: requests.Session) -> str:
    resp = _xhh_get(sess, "/bbs/app/link/web/view", {"link_id": str(link_id)})
    return resp.text


_SECTION_RE = re.compile(r"[—\-–_=]{2,}\s*(.+?)\s*[—\-–_=]{2,}")
_BULLET_RE = re.compile(r"^[🔹🔸▪•·\-*]+\s*")
_PRICE_RE = re.compile(r"(\d+(?:\.\d+)?)")
_HIST_LOW_RE = re.compile(r"史低\s*(\d+(?:\.\d+)?)")

_REGION_FLAGS = (
    ("🇭🇰", "港版"),
    ("🇯🇵", "日版"),
    ("🇺🇸", "美版"),
    ("🇰🇷", "韩版"),
    ("🇺🇳", "全区"),
)


def _clean_section_name(raw_sec: str) -> str:
    s = raw_sec.strip()
    s = re.sub(r"^[—\-–_=]+|[—\-–_=]+$", "", s).strip()
    # 去掉前置 emoji / 图标字符，保留中文、字母、数字与常用符号
    s = re.sub(r"^[^\u4e00-\u9fffA-Za-z0-9]+", "", s).strip()
    s = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9/+\-·\s]+$", "", s).strip()
    return s or "精选好价"


def _detect_post_platform_hint(title: str) -> str:
    low = title.lower()
    if "ps5" in low:
        return "PS5"
    if "ps4" in low:
        return "PS4"
    if "switch" in low or "ns" in low:
        return "SWITCH"
    return "SWITCH"


def _extract_region(seg: str) -> str:
    for flag, label in _REGION_FLAGS:
        if flag in seg:
            return label
    if "港版" in seg:
        return "港版"
    if "日版" in seg:
        return "日版"
    if "美版" in seg:
        return "美版"
    if "韩版" in seg:
        return "韩版"
    if "全区" in seg:
        return "全区"
    return ""


def parse_deal_lines(lines: List[str], post_meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    post_title = str(post_meta.get("title") or "")
    post_hint = _detect_post_platform_hint(post_title)
    section = "精选好价"
    deals: List[Dict[str, Any]] = []
    seen_keys: set[Tuple[str, str, str, float]] = set()

    for line in lines:
        sec_m = _SECTION_RE.search(line)
        if sec_m and ("｜" not in line and "|" not in line):
            sec_text = _clean_section_name(sec_m.group(1))
            if sec_text:
                section = sec_text
            continue

        if "｜" not in line and "|" not in line:
            continue

        # 过滤说明性/标题行
        if line.startswith(("图例", "注：", "说明", "提示")):
            continue
        has_bullet = bool(re.match(r"^[🔹🔸▪•·\-*]", line))
        stripped = _BULLET_RE.sub("", line).strip()
        parts = [p.strip() for p in re.split(r"[｜|]", stripped) if p.strip()]
        if len(parts) < 2:
            continue
        # 若既无项目符号又不是明显价格行，则跳过
        if not has_bullet and not re.search(r"\d{2,4}", parts[1]):
            continue

        raw_name = _BULLET_RE.sub("", parts[0]).strip()
        if not raw_name or len(raw_name) > 50:
            continue
        # 跳过纯数字或帖子抬头
        if re.fullmatch(r"\d+(\.\d+)?", raw_name) or "好价卡带" in raw_name or "好价光盘" in raw_name:
            continue

        seg2 = parts[1]
        seg3 = "｜".join(parts[2:]) if len(parts) >= 3 else ""

        is_keycard = 1 if ("🔑" in seg2 or "钥匙卡" in seg2 or "钥匙卡" in raw_name) else 0
        raw_low = raw_name.lower()
        seg2_low = seg2.lower()
        is_code = 1 if (
            "🐴" in seg2
            or "🐴" in raw_name
            or "兑换码" in seg2
            or "兑换码" in raw_name
            or "下载码" in seg2
            or "下载码" in raw_name
            or (re.search(r"\bdlc\b", raw_low) is not None and ("码" in seg2_low or "🐴" in seg2 or "dlc" in raw_low))
        ) else 0
        # 例外：明确写了「+dlc」或「同捆」的是实体卡带含 DLC，不算单独兑换码
        if is_code and ("+dlc" in raw_low.replace(" ", "") or "同捆" in raw_name or "含dlc" in raw_low.replace(" ", "")):
            if "🐴" not in seg2 and "兑换码" not in seg2 and "下载码" not in seg2:
                is_code = 0

        region = _extract_region(seg2)

        # 去掉史低干扰后再取主价格
        seg2_clean = _HIST_LOW_RE.sub("", seg2)
        price_m = _PRICE_RE.search(seg2_clean)
        if not price_m:
            continue
        deal_price = float(price_m.group(1))
        if deal_price < 10 or deal_price > 1500:
            continue

        historical_low: Optional[float] = None
        hist_m = _HIST_LOW_RE.search(seg3) or _HIST_LOW_RE.search(seg2)
        if hist_m:
            historical_low = float(hist_m.group(1))

        # 清理 seg3 作为备注
        deal_note = _HIST_LOW_RE.sub("", seg3).strip(" ｜|·,，")
        deal_note = re.sub(r"\s+", " ", deal_note).strip()

        # 初始平台判定（Switch 帖子后续会在匹配器中二次确认 NS/NS2）
        if post_hint in ("PS5", "PS4"):
            platform = post_hint
        else:
            if re.match(r"^ns\s*1", raw_low):
                platform = "NS"
            elif re.search(r"^ns\s*2|ns2", raw_low) or is_keycard == 1:
                platform = "NS2"
            else:
                platform = "NS"

        dedup_key = (str(post_meta["post_id"]), raw_name, region, deal_price)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        deals.append(
            {
                "source": XHH_SOURCE,
                "author": XHH_AUTHOR,
                "post_id": str(post_meta["post_id"]),
                "post_date": str(post_meta["post_date"]),
                "post_title": post_title,
                "post_url": str(post_meta["post_url"]),
                "section": section,
                "raw_name": raw_name,
                "platform": platform,
                "region": region,
                "is_keycard": is_keycard,
                "is_code": is_code,
                "deal_price": deal_price,
                "historical_low": historical_low,
                "deal_note": deal_note,
                "post_hint": post_hint,
            }
        )

    return deals


# 跨简称别名表：normalized_core -> 候选额外核心词
_EXTRA_CORE_ALIASES: Dict[str, List[str]] = {
    "火焰纹章结合": ["火焰纹章契约", "火焰纹章engage"],
    "火焰纹章契约": ["火焰纹章结合", "火焰纹章engage"],
    "gt赛车7": ["gt赛车7gt7"],
    "巫师3": ["巫师3"],
    "空洞骑士丝之歌": ["空洞骑士"],
    "逆转裁判123": ["逆转裁判123", "逆转裁判123成步堂精选集"],
    "勇者斗恶龙11s": ["勇者斗恶龙11s", "勇者斗恶龙11s寻觅逝去的时光最终版"],
    "八方旅人0": ["歧路旅人0", "八方旅人0"],
    "塞尔达传说时之笛": ["塞尔达传说时之笛"],
    "最后的生还者": ["最后的生还者", "美国末日1"],
    "死亡搁浅": ["死亡搁浅"],
    "符文工房龙之天地": ["符文工房龙之天地"],
}


def build_game_match_index(conn) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[Tuple[str, str], List[Dict[str, Any]]]]:
    analytics = compute_all_analytics(conn)
    rows = conn.execute(
        "SELECT id, canonical_key, platform, name, is_accessory FROM games WHERE is_accessory = 0"
    ).fetchall()

    by_ck: Dict[str, List[Dict[str, Any]]] = {}
    by_plat_core: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    for r in rows:
        gid = int(r["id"])
        plat = str(r["platform"])
        ck = str(r["canonical_key"])
        parts = ck.split(":", 2)
        core = parts[1] if len(parts) >= 2 else ""
        edition = parts[2] if len(parts) >= 3 else "std"
        an = analytics.get(gid, {})
        entry = {
            "id": gid,
            "platform": plat,
            "name": str(r["name"]),
            "canonical_key": ck,
            "core": core,
            "edition": edition,
            "safe_recycle_count": int(an.get("safe_recycle_count") or 0),
            "buyout_count": int(an.get("buyout_count") or 0),
            "best_buyout_price": float(an.get("best_buyout_price") or 0),
            "best_any_recycle_price": float(an.get("best_any_recycle_price") or 0),
            "merchant_count": int(an.get("merchant_count") or 0),
        }
        by_ck.setdefault(ck, []).append(entry)
        by_plat_core.setdefault((plat, core), []).append(entry)

    return by_ck, by_plat_core


def _pick_best_candidate(cands: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not cands:
        return None
    return max(
        cands,
        key=lambda e: (
            1 if e["buyout_count"] > 0 else 0,
            e["safe_recycle_count"],
            e["merchant_count"],
            e["best_buyout_price"],
            e["best_any_recycle_price"],
            1 if e["edition"] == "std" else 0,
        ),
    )


def _match_single_platform(
    raw_name: str,
    platform: str,
    is_keycard: int,
    by_ck: Dict[str, List[Dict[str, Any]]],
    by_plat_core: Dict[Tuple[str, str], List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    norm = normalize_game(raw_name, explicit_platform=platform)
    core = norm.normalized_core
    if not core:
        return None

    # 若是 NS2 钥匙卡，优先查 keycard，再查 std/ns2_upgrade
    if is_keycard == 1:
        platform = "NS2"
        kc_cands = list(by_ck.get(f"NS2:{core}:keycard", []))
        kc_cands += list(by_ck.get(f"NS2:{core}:ns2_upgrade+keycard", []))
        if kc_cands:
            return _pick_best_candidate(kc_cands)
        # 回退到 NS2 std（部分商家没在标题标「钥匙卡」）
        std_cands = [e for e in by_plat_core.get(("NS2", core), []) if "dlc" not in e["edition"] and "bundle" not in e["edition"]]
        if std_cands:
            return _pick_best_candidate(std_cands)
        return None

    # 1. exact canonical_key (prefer std)
    exact = by_ck.get(f"{platform}:{core}:{norm.edition_tag}", [])
    if exact:
        return _pick_best_candidate(exact)

    # 2. (platform, core) 且限定 std（巫师3允许 goty，逆转123允许 bundle，绝不误配 dlc/同捆 到本体）
    def _edition_ok(entry: Dict[str, Any]) -> bool:
        ed = entry["edition"]
        if ed == "std":
            return True
        if core == "巫师3" and ed == "goty":
            return True
        if core == "逆转裁判123" and ed == "bundle":
            return True
        if core == "塞尔达传说时之笛" and ed in ("remaster", "ns2_upgrade"):
            return True
        if "dlc" in ed or "bundle" in ed:
            return False
        if platform == "NS2" and ed in ("ns2_upgrade", "remaster"):
            return True
        return False

    cands = [e for e in by_plat_core.get((platform, core), []) if _edition_ok(e)]
    if cands:
        return _pick_best_candidate(cands)

    # 3. 别名核心词回退（处理如 火焰纹章契约 <-> 火焰纹章结合、空洞骑士丝之歌）
    for alt_core in _EXTRA_CORE_ALIASES.get(core, []):
        alt_cands = [e for e in by_plat_core.get((platform, alt_core), []) if _edition_ok(e)]
        if core == "空洞骑士丝之歌":
            alt_cands = [e for e in alt_cands if "丝之歌" in e["name"]]
        if alt_cands:
            return _pick_best_candidate(alt_cands)

    # 4. 去标点紧凑匹配（如 raw_name 无空格但 DB 里带数字或副标题）
    compact_raw = SEP_RE.sub("", re.sub(r"^(?:ns\s*1|ns\s*2|ps\s*5|ps\s*4)\s*", "", raw_name, flags=re.IGNORECASE)).lower()
    if compact_raw and compact_raw != core:
        cands2 = [e for e in by_plat_core.get((platform, compact_raw), []) if _edition_ok(e)]
        if cands2:
            return _pick_best_candidate(cands2)

    return None


def match_deal_to_game(
    deal: Dict[str, Any],
    by_ck: Dict[str, List[Dict[str, Any]]],
    by_plat_core: Dict[Tuple[str, str], List[Dict[str, Any]]],
) -> Tuple[Optional[int], str, str]:
    """返回 (game_id, matched_name, resolved_platform)。"""
    raw_name = str(deal["raw_name"])
    raw_low = raw_name.lower()
    platform = str(deal["platform"])
    is_keycard = int(deal.get("is_keycard") or 0)
    is_code = int(deal.get("is_code") or 0)
    post_hint = str(deal.get("post_hint") or "")

    # 兑换码绝不匹配实体卡带
    if is_code == 1:
        return None, "", platform

    # 强制 NS2 钥匙卡只查 NS2
    if is_keycard == 1:
        hit = _match_single_platform(raw_name, "NS2", 1, by_ck, by_plat_core)
        return (hit["id"], hit["name"], "NS2") if hit else (None, "", "NS2")

    # 明确标记 ns1 / ns2
    if re.match(r"^ns\s*1", raw_low):
        hit = _match_single_platform(raw_name, "NS", 0, by_ck, by_plat_core)
        return (hit["id"], hit["name"], "NS") if hit else (None, "", "NS")
    if re.match(r"^ns\s*2", raw_low):
        hit = _match_single_platform(raw_name, "NS2", 0, by_ck, by_plat_core)
        return (hit["id"], hit["name"], "NS2") if hit else (None, "", "NS2")

    # PS5 / PS4 帖子严格限定对应平台
    if post_hint in ("PS5", "PS4"):
        hit = _match_single_platform(raw_name, post_hint, 0, by_ck, by_plat_core)
        return (hit["id"], hit["name"], post_hint) if hit else (None, "", post_hint)

    # Switch 帖子：先查 NS，没匹配到再查 NS2
    hit_ns = _match_single_platform(raw_name, "NS", 0, by_ck, by_plat_core)
    if hit_ns:
        return hit_ns["id"], hit_ns["name"], "NS"
    hit_ns2 = _match_single_platform(raw_name, "NS2", 0, by_ck, by_plat_core)
    if hit_ns2:
        return hit_ns2["id"], hit_ns2["name"], "NS2"

    return None, "", platform


def sync_deals(db, days: int = 2) -> Dict[str, Any]:
    """抓取笼中雀sama最近 days 天的好价帖，解析入库并与本地 games 表匹配。"""
    sess = _build_session()
    errors: List[str] = []
    all_deals: List[Dict[str, Any]] = []
    posts_fetched: List[Dict[str, Any]] = []

    try:
        posts = fetch_deal_posts(sess=sess, days=days)
        logger.info("发现小黑盒好价帖 %d 篇 (最近 %d 天)", len(posts), days)

        with db.connect() as conn:
            by_ck, by_plat_core = build_game_match_index(conn)

        for idx, post in enumerate(posts):
            if idx > 0:
                _polite_sleep(1.0, 1.5)
            try:
                raw_html = fetch_post_html(post["post_id"], sess)
                lines = html_to_lines(raw_html)
                parsed = parse_deal_lines(lines, post)
                for d in parsed:
                    gid, mname, plat = match_deal_to_game(d, by_ck, by_plat_core)
                    d["game_id"] = gid
                    d["matched_name"] = mname
                    d["platform"] = plat
                all_deals.extend(parsed)
                posts_fetched.append(
                    {
                        "post_id": post["post_id"],
                        "post_date": post["post_date"],
                        "title": post["title"],
                        "post_url": post["post_url"],
                        "items_count": len(parsed),
                        "matched_count": sum(1 for x in parsed if x["game_id"] is not None),
                    }
                )
                logger.info(
                    "解析帖子 %s (%s): %d 条好价, 匹配 %d 条",
                    post["post_id"],
                    post["title"],
                    len(parsed),
                    sum(1 for x in parsed if x["game_id"] is not None),
                )
            except Exception as exc:
                msg = f"{post['post_id']} ({post['title']}): {exc}"
                logger.warning("抓取好价帖失败 %s", msg)
                errors.append(msg)

        saved = db.save_daily_deals(all_deals)
        return {
            "posts": posts_fetched,
            "total_parsed": len(all_deals),
            "saved": saved,
            "matched": sum(1 for x in all_deals if x.get("game_id") is not None),
            "codes": sum(1 for x in all_deals if x.get("is_code") == 1),
            "errors": errors,
        }
    finally:
        sess.close()

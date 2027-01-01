(() => {
  "use strict";

  const PAGE_SIZE = 48;
  const LS_POS_KEY = "card_price_positions_v1";
  const THEME_KEY = "card_price_theme_v1";

  const DEFAULT_MERCHANT_META = {
    hailuo: {
      name: "海螺电玩",
      short: "海螺",
      color: "#2563eb",
      settlement_mode: "consignment",
      upfront_ratio: 0.8,
      mode_label: "代售制",
      risk_level: "normal",
      risk_label: "",
      risk_reason: "",
      exclude_from_best_recycle: false,
    },
    laolieren: { name: "老猎人电玩", short: "老猎人", color: "#ea580c", risk_level: "normal", risk_label: "", risk_reason: "", exclude_from_best_recycle: false },
    huoqiangshou: { name: "火枪手电玩", short: "火枪手", color: "#0d9488", risk_level: "normal", risk_label: "", risk_reason: "", exclude_from_best_recycle: false },
    hangzhouxizi: { name: "杭州西子", short: "西子", color: "#64748b", risk_level: "normal", risk_label: "", risk_reason: "", exclude_from_best_recycle: false },
    buerjia: { name: "不二家电玩", short: "不二家", color: "#4f46e5", risk_level: "normal", risk_label: "", risk_reason: "", exclude_from_best_recycle: false },
    mogushijian: { name: "蘑菇时间", short: "蘑菇", color: "#ca8a04", risk_level: "normal", risk_label: "", risk_reason: "", exclude_from_best_recycle: false },
    baibiandui: {
      name: "百变兑",
      short: "百变兑",
      color: "#b91c1c",
      risk_level: "danger",
      risk_label: "高危避雷",
      risk_reason: "多起收到卡带后卡着不打款/严重拖款案例，已列为严重避雷商家；报价仅作行情摘录参考，已自动排除出最高回收推荐，切勿轻易寄卡。",
      exclude_from_best_recycle: true,
    },
  };

  const state = {
    mode: "detecting",
    activeTab: "market", // market | deals | positions
    stats: null,
    games: [],
    allSnapshotGames: [],
    detailCache: {},
    platform: "",
    merchant: "",
    q: "",
    sort: "max_recycle",
    preset: "", // "" | hardcore | stable | volatile
    priceMode: "price", // price | netloss
    onlyMatched: false,
    hideAccessory: true,
    view: "grid",
    visibleCount: PAGE_SIZE,
    activeDetail: null,
    chartSeries: "used_sale",
    chartRange: "all",
    refreshing: false,
    showPosForm: false,
    posFormPrefill: null,

    // 今日好价
    dealsData: { date: "", dates: [], sections: [], posts: [], summary: { total: 0, matched: 0, profit_buyout: 0, free_play: 0 }, items: [] },
    allSnapshotDeals: null,
    dealDate: "",
    dealPlatform: "",
    dealSection: "",
    dealOnlyProfit: false,
    dealOnlyMatched: false,
    dealHideCode: true,
    syncingDeals: false,

    // 持仓保鲜架
    positionsData: { summary: { holding_count: 0, total_invested: 0, total_buyout_value: 0, total_unrealized_pnl: 0, sold_count: 0, sold_net_pnl: 0 }, items: [] },
  };

  const el = (id) => document.getElementById(id);

  function merchantMeta(code) {
    const serverM = ((state.stats || {}).merchants || {})[code] || {};
    const fallback = DEFAULT_MERCHANT_META[code] || {
      name: code,
      short: code,
      color: "#64748b",
      risk_level: "normal",
      risk_label: "",
      risk_reason: "",
      exclude_from_best_recycle: false,
    };
    return {
      name: serverM.name || fallback.name,
      short: serverM.short_name || fallback.short,
      color: fallback.color || serverM.color,
      requires_token: Boolean(serverM.requires_token),
      settlement_mode: serverM.settlement_mode || fallback.settlement_mode || "buyout",
      upfront_ratio: Number(serverM.upfront_ratio ?? fallback.upfront_ratio ?? 1),
      mode_label: serverM.mode_label || fallback.mode_label || "",
      risk_level: serverM.risk_level || fallback.risk_level || "normal",
      risk_label: serverM.risk_label || fallback.risk_label || "",
      risk_reason: serverM.risk_reason || fallback.risk_reason || "",
      exclude_from_best_recycle: Boolean(
        serverM.exclude_from_best_recycle ?? fallback.exclude_from_best_recycle
      ),
    };
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtMoney(v, emptyStr = "—") {
    if (v === null || v === undefined || Number.isNaN(Number(v)) || Number(v) <= 0) return emptyStr;
    const n = Number(v);
    return Number.isInteger(n) ? `¥${n}` : `¥${n.toFixed(1)}`;
  }

  function fmtSignedMoney(v, emptyStr = "—") {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return emptyStr;
    const n = Number(v);
    const abs = Math.abs(n);
    const s = Number.isInteger(abs) ? String(abs) : abs.toFixed(1);
    if (n > 0) return `+¥${s}`;
    if (n < 0) return `-¥${s}`;
    return "¥0";
  }

  function fmtNum(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v)) || Number(v) <= 0) return "";
    const n = Number(v);
    return Number.isInteger(n) ? String(n) : n.toFixed(1);
  }

  function todayYmd() {
    return new Date().toISOString().slice(0, 10);
  }

  function exitPillHtml(tier, label) {
    if (!tier) return "";
    const cls = tier === "wide" ? "wide" : tier === "danger" ? "danger" : "narrow";
    const text = label || (tier === "wide" ? "宽门秒退" : tier === "danger" ? "高危锁死" : "窄门排队");
    return `<span class="exit-pill ${cls}">${escapeHtml(text)}</span>`;
  }

  function shortExitLabel(tier) {
    if (tier === "wide") return "宽门";
    if (tier === "danger") return "高危";
    if (tier === "narrow") return "窄门";
    return "";
  }

  function volPillHtml(ampPct, level) {
    if (ampPct === null || ampPct === undefined || Number.isNaN(Number(ampPct))) return "";
    const n = Number(ampPct);
    const cls = n > 20 ? "vol-pill high" : "vol-pill";
    return `<span class="${cls}" title="历史日级二手价振幅 (${escapeHtml(level || "")})">波幅 ${n.toFixed(1)}%</span>`;
  }

  function setMode(mode) {
    state.mode = mode;
    const badge = el("modeBadge");
    const txt = badge.querySelector(".status-text");
    const hint = el("collectHint");
    const collectBtn = el("collectBtn");
    const hotBtn = el("collectHotBtn");
    const syncDealsBtn = el("syncDealsBtn");

    if (mode === "online") {
      badge.className = "status-indicator online";
      badge.title = "已连接本地 FastAPI 服务，支持实时搜采、同步好价与持仓 SQLite 持久化";
      txt.textContent = "在线";
      hint.textContent = "已连接本地 FastAPI 服务，可直接搜采新游戏或同步热销榜。";
      collectBtn.disabled = false;
      hotBtn.disabled = false;
      if (syncDealsBtn) syncDealsBtn.disabled = false;
    } else {
      badge.className = "status-indicator offline";
      badge.title = "当前使用离线快照 data/snapshot.js，持仓保存在浏览器 localStorage";
      txt.textContent = "离线快照";
      hint.textContent = "当前为离线快照模式，请运行 python server.py --open 开启在线采集与实时刷新。";
      collectBtn.disabled = true;
      hotBtn.disabled = true;
      if (syncDealsBtn) syncDealsBtn.disabled = true;
    }
  }

  function updateNavBadges() {
    const dBadge = el("dealsBadge");
    const dealCnt = state.dealsData?.summary?.total || state.stats?.latest_deals_count || state.stats?.deals_count || 0;
    if (dealCnt > 0) {
      dBadge.textContent = String(dealCnt);
      dBadge.classList.remove("hidden");
    } else {
      dBadge.classList.add("hidden");
    }

    const pBadge = el("positionsBadge");
    const holdCnt = state.positionsData?.summary?.holding_count || 0;
    if (holdCnt > 0) {
      pBadge.textContent = String(holdCnt);
      pBadge.classList.remove("hidden");
    } else {
      pBadge.classList.add("hidden");
    }
  }

  function getTheme() {
    return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  }

  function applyTheme(theme, persist = true) {
    const t = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = t;
    const meta = document.getElementById("metaThemeColor");
    if (meta) meta.setAttribute("content", t === "dark" ? "#070c18" : "#dce9f9");
    const btn = el("themeToggleBtn");
    if (btn) {
      const label = t === "dark" ? "切换到晨光冰晶浅色主题" : "切换到深海曜石深色主题";
      btn.setAttribute("aria-label", label);
      btn.title = label;
    }
    if (persist) {
      try {
        localStorage.setItem(THEME_KEY, t);
      } catch {
        // ignore storage error
      }
    }
    if (state.activeDetail && el("chartSvgWrap")) {
      drawChart(state.activeDetail);
    }
  }

  function toggleTheme() {
    applyTheme(getTheme() === "dark" ? "light" : "dark", true);
  }

  function readUrlParams() {
    try {
      const params = new URLSearchParams(window.location.search || "");
      const tab = params.get("tab");
      if (tab === "market" || tab === "deals" || tab === "positions") {
        state.activeTab = tab;
      }
      const plat = params.get("platform");
      if (plat && ["NS", "NS2", "PS4", "PS5"].includes(plat.toUpperCase())) {
        state.platform = plat.toUpperCase();
      }
      const q = params.get("q");
      if (q) state.q = q;
    } catch {
      // file:// or restricted env
    }
  }

  function syncUrlParams() {
    try {
      const params = new URLSearchParams(window.location.search || "");
      if (state.activeTab && state.activeTab !== "market") params.set("tab", state.activeTab);
      else params.delete("tab");
      if (state.platform) params.set("platform", state.platform);
      else params.delete("platform");
      if (state.q && state.q.trim()) params.set("q", state.q.trim());
      else params.delete("q");
      const qs = params.toString();
      const nextUrl = `${window.location.pathname}${qs ? "?" + qs : ""}${window.location.hash || ""}`;
      window.history.replaceState(null, "", nextUrl);
    } catch {
      // file:// or restricted env
    }
  }

  function renderSparklineSvg(points, uniqueId) {
    if (!Array.isArray(points) || points.length < 2) return "";
    const vals = points.map((v) => Number(v)).filter((v) => Number.isFinite(v) && v > 0);
    if (vals.length < 2) return "";

    const first = vals[0];
    const last = vals[vals.length - 1];
    const diffRatio = (last - first) / Math.max(1, first);
    const trendCls = diffRatio > 0.015 ? "spark-up" : diffRatio < -0.015 ? "spark-down" : "spark-flat";

    const W = 72;
    const H = 30;
    const padY = 4;
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    const span = max - min;

    const coords = vals.map((v, i) => {
      const x = (i / (vals.length - 1)) * (W - 2) + 1;
      const y = span < 0.01 ? H / 2 : padY + (1 - (v - min) / span) * (H - padY * 2);
      return [x, y];
    });

    const linePath = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    const lastPt = coords[coords.length - 1];
    const firstPt = coords[0];
    const areaPath = `${linePath} L${lastPt[0].toFixed(1)},${H} L${firstPt[0].toFixed(1)},${H} Z`;
    const gradId = `sg-${uniqueId}`;

    return `
      <div class="sparkline-wrap ${trendCls}" title="近 ${vals.length} 天二手均价走势：¥${first} → ¥${last}">
        <svg class="sparkline-svg" viewBox="0 0 ${W} ${H}" fill="none" aria-hidden="true">
          <defs>
            <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="currentColor" stop-opacity="0.24"></stop>
              <stop offset="100%" stop-color="currentColor" stop-opacity="0.01"></stop>
            </linearGradient>
          </defs>
          <path d="${areaPath}" fill="url(#${gradId})"></path>
          <path d="${linePath}" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"></path>
          <circle cx="${lastPt[0].toFixed(1)}" cy="${lastPt[1].toFixed(1)}" r="2.2" fill="currentColor"></circle>
        </svg>
      </div>
    `;
  }

  function formatLanguage(raw) {
    if (!raw) return "";
    const s = String(raw).trim();
    if (!s) return "";
    if (s.includes("{") && /['"]name['"]\s*:/.test(s)) {
      const names = [];
      const re = /['"]name['"]\s*:\s*['"]([^'"]+)['"]/g;
      let m;
      while ((m = re.exec(s)) !== null) {
        const val = m[1].trim();
        if (val && !names.includes(val)) names.push(val);
      }
      if (names.length) return names.join(" / ");
    }
    return s.replace(/[{}'"]/g, "").replace(/\s+/g, " ").trim();
  }

  function coverShortChars(name) {
    const clean = String(name || "").replace(/[^\u4e00-\u9fa5A-Za-z0-9]/g, "");
    return clean.slice(0, 2);
  }

  function coverFallbackHtml(platform, name, extraClass = "") {
    const plat = escapeHtml(platform || "卡");
    const chars = coverShortChars(name);
    return `<div class="cover-fallback ${extraClass}"><span class="cover-fallback-plat">${plat}</span>${chars ? `<span class="cover-fallback-chars">${escapeHtml(chars)}</span>` : ""}</div>`;
  }

  function coverImgHtml(src, imgClass, platform, name, fbClass = "", eager = false) {
    if (!src) return coverFallbackHtml(platform, name, fbClass);
    const loadAttr = eager ? "" : ' loading="lazy"';
    const clsAttr = imgClass ? ` class="${imgClass}"` : "";
    const chars = coverShortChars(name);
    return `<img${clsAttr} src="${escapeHtml(src)}" alt=""${loadAttr} referrerpolicy="no-referrer" data-fb-plat="${escapeHtml(platform || "卡")}" data-fb-text="${escapeHtml(chars)}" data-fb-class="${escapeHtml(fbClass)}" />`;
  }

  function switchTab(tab, skipSync = false) {
    state.activeTab = tab;
    el("mainNav").querySelectorAll(".nav-tab").forEach((b) => {
      const active = b.dataset.tab === tab;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", active ? "true" : "false");
    });
    el("marketPane").classList.toggle("hidden", tab !== "market");
    el("dealsPane").classList.toggle("hidden", tab !== "deals");
    el("positionsPane").classList.toggle("hidden", tab !== "positions");
    const platTabs = el("platformTabs");
    if (platTabs) platTabs.classList.toggle("hidden", tab !== "market");
    const searchWrap = document.querySelector(".search-wrap");
    if (searchWrap) searchWrap.classList.toggle("hidden", tab === "positions");
    if (!skipSync) syncUrlParams();
    if (tab === "deals") {
      if ((state.dealsData.items || []).length) renderDeals();
      loadDeals();
    }
    if (tab === "positions") {
      renderPositions();
      loadPositions();
    }
  }

  function apiSortValue(sortKey) {
    if (sortKey === "highest_recycle") return "max_recycle";
    return sortKey;
  }

  function sortGamesClient(list, sortKey) {
    const out = [...list];
    if (sortKey === "highest_recycle") {
      out.sort((a, b) => (b.max_recycle_price ?? -1) - (a.max_recycle_price ?? -1));
    } else if (sortKey === "min_used") {
      out.sort((a, b) => (a.min_used_price ?? 999999) - (b.min_used_price ?? 999999));
    } else if (sortKey === "spread") {
      out.sort((a, b) => (a.spread ?? 999999) - (b.spread ?? 999999));
    } else if (sortKey === "history") {
      out.sort((a, b) => (b.history_points || 0) - (a.history_points || 0));
    } else if (sortKey === "hardcore") {
      out.sort((a, b) => (b.hardcore_score || 0) - (a.hardcore_score || 0));
    } else if (sortKey === "volatile") {
      out.sort((a, b) => {
        const av = a.amp_pct === null || a.amp_pct === undefined ? -1 : Number(a.amp_pct);
        const bv = b.amp_pct === null || b.amp_pct === undefined ? -1 : Number(b.amp_pct);
        if (av !== bv) return bv - av;
        return (b.liquidity_score || 0) - (a.liquidity_score || 0);
      });
    } else if (sortKey === "stable") {
      out.sort((a, b) => {
        const av = a.amp_pct === null || a.amp_pct === undefined ? 9999 : Number(a.amp_pct);
        const bv = b.amp_pct === null || b.amp_pct === undefined ? 9999 : Number(b.amp_pct);
        if (av !== bv) return av - bv;
        return (b.liquidity_score || 0) - (a.liquidity_score || 0);
      });
    } else {
      out.sort((a, b) => {
        if ((b.merchant_count || 0) !== (a.merchant_count || 0)) return (b.merchant_count || 0) - (a.merchant_count || 0);
        return (b.max_recycle_price ?? -1) - (a.max_recycle_price ?? -1);
      });
    }
    return out;
  }

  function applyPresetFilter(list) {
    if (state.preset === "hardcore") {
      return list.filter((g) => g.exit_tier === "wide" || (g.hardcore_score >= 68 && g.safe_recycle_count >= 2));
    }
    if (state.preset === "stable") {
      return list.filter((g) => g.amp_pct !== null && g.amp_pct !== undefined && Number(g.amp_pct) <= 10 && (g.safe_recycle_count || 0) >= 1);
    }
    if (state.preset === "volatile") {
      return list.filter((g) => g.amp_pct !== null && g.amp_pct !== undefined && Number(g.amp_pct) >= 15);
    }
    return list;
  }

  function buildGamesUrl() {
    const params = new URLSearchParams();
    if (state.q.trim()) params.set("q", state.q.trim());
    if (state.platform) params.set("platform", state.platform);
    if (state.merchant) params.set("merchant", state.merchant);
    params.set("only_matched", state.onlyMatched ? "1" : "0");
    params.set("hide_accessory", state.hideAccessory ? "1" : "0");
    params.set("sort", apiSortValue(state.sort));
    return `/api/games?${params.toString()}`;
  }

  async function detectAndLoad() {
    if (location.protocol === "file:") {
      loadFromSnapshot();
      return;
    }
    try {
      const [statsRes, gamesRes] = await Promise.all([
        fetch("/api/stats"),
        fetch(buildGamesUrl()),
      ]);
      if (!statsRes.ok || !gamesRes.ok) throw new Error("API unavailable");
      state.stats = await statsRes.json();
      const gData = await gamesRes.json();
      state.games = sortGamesClient(applyPresetFilter(gData.items || []), state.sort);
      setMode("online");
      renderAll();
      // 预拉好价角标和持仓角标
      await Promise.all([loadDeals(true), loadPositions(true)]);
      updateNavBadges();
    } catch {
      loadFromSnapshot();
    }
  }

  function loadFromSnapshot() {
    const snap = window.__SNAPSHOT_DATA__;
    if (!snap) {
      setMode("offline");
      el("statsInline").textContent = "无数据";
      el("gridView").innerHTML = '<div class="empty-state">未找到离线快照 data/snapshot.js，请先运行 python collect.py --hot</div>';
      return;
    }
    state.stats = snap.stats || {};
    state.detailCache = snap.details || {};
    state.allSnapshotGames = snap.games || [];
    state.allSnapshotDeals = snap.deals || { date: "", dates: [], sections: [], posts: [], summary: { total: 0, matched: 0, profit_buyout: 0, free_play: 0 }, items: [] };
    setMode("offline");
    applyOfflineFilter();
    renderMerchantStrip();
    renderStatsInline();
    loadDeals(true);
    loadPositions(true);
    updateNavBadges();
  }

  function applyOfflineFilter() {
    const q = state.q.trim().toLowerCase();
    const filtered = (state.allSnapshotGames || []).filter((g) => {
      if (state.hideAccessory && g.is_accessory === 1) return false;
      if (state.platform && g.platform !== state.platform) return false;
      if (state.merchant && !(g.merchants || []).includes(state.merchant)) return false;
      if (state.onlyMatched && (g.merchant_count || 0) < 2) return false;
      if (q) {
        const hay = `${g.name || ""} ${g.title_en || ""} ${g.genres || ""} ${g.canonical_key || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    state.games = sortGamesClient(applyPresetFilter(filtered), state.sort);
    state.visibleCount = PAGE_SIZE;
    renderStatsInline();
    renderContent();
  }

  async function refreshGames(resetPage = true) {
    if (resetPage) state.visibleCount = PAGE_SIZE;
    if (state.mode === "online") {
      const res = await fetch(buildGamesUrl());
      if (res.ok) {
        const data = await res.json();
        state.games = sortGamesClient(applyPresetFilter(data.items || []), state.sort);
        renderStatsInline();
        renderContent();
      }
    } else {
      applyOfflineFilter();
    }
  }

  async function refreshStats() {
    if (state.mode === "online") {
      const res = await fetch("/api/stats");
      if (res.ok) {
        state.stats = await res.json();
      }
    }
    renderMerchantStrip();
    renderStatsInline();
    updateNavBadges();
  }

  function renderStatsInline() {
    const total = state.games.length;
    const matched = state.games.filter((g) => (g.merchant_count || 0) >= 2).length;
    el("statsInline").textContent = `共 ${total} 款 · ${matched} 款多店`;
  }

  function renderRiskBanner() {
    const banner = el("riskBanner");
    const mc = (state.stats || {}).merchant_counts || {};
    const dangerCodes = Object.keys(DEFAULT_MERCHANT_META).filter(
      (code) => merchantMeta(code).risk_level === "danger"
    );

    const selectedDanger =
      state.merchant && merchantMeta(state.merchant).risk_level === "danger"
        ? [state.merchant]
        : [];
    const activeDataDanger = dangerCodes.filter((code) => (mc[code] || 0) > 0);
    const showCodes = selectedDanger.length ? selectedDanger : activeDataDanger;

    if (!showCodes.length) {
      banner.classList.add("hidden");
      banner.innerHTML = "";
      return;
    }

    banner.innerHTML = showCodes
      .map((code) => {
        const m = merchantMeta(code);
        return `<div><strong>[预警 · ${escapeHtml(m.name)} · ${escapeHtml(m.risk_label || "高危避雷")}]</strong> ${escapeHtml(m.risk_reason)}</div>`;
      })
      .join("");
    banner.classList.remove("hidden");
  }

  function renderMerchantStrip() {
    const mc = (state.stats || {}).merchant_counts || {};
    const order = ["hailuo", "laolieren", "huoqiangshou", "hangzhouxizi", "buerjia", "mogushijian", "baibiandui"];

    const allTab = `<button class="m-tab ${state.merchant === "" ? "active" : ""}" data-merchant="" type="button">全部</button>`;
    const tabs = order.map((code) => {
      const m = merchantMeta(code);
      const cnt = mc[code] ?? 0;
      const isActive = state.merchant === code ? "active" : "";
      if (m.risk_level === "danger") {
        return `<button class="m-tab danger ${isActive}" data-merchant="${code}" type="button" title="${escapeHtml(m.risk_reason)}">${escapeHtml(m.short)}·避雷${cnt ? ` <span class="m-cnt">${cnt}</span>` : ""}</button>`;
      }
      return `<button class="m-tab ${isActive}" data-merchant="${code}" type="button">${escapeHtml(m.short)} <span class="m-cnt">${cnt}</span></button>`;
    });

    el("merchantStrip").innerHTML = allTab + tabs.join("");
    renderRiskBanner();
  }

  function getSortedOfferCodes(offersObj) {
    return Object.keys(offersObj || {}).sort((a, b) => {
      const da = merchantMeta(a).risk_level === "danger" ? 1 : 0;
      const db = merchantMeta(b).risk_level === "danger" ? 1 : 0;
      if (da !== db) return da - db;
      const ra = offersObj[a].recycle_price > 0 ? Number(offersObj[a].recycle_price) : -1;
      const rb = offersObj[b].recycle_price > 0 ? Number(offersObj[b].recycle_price) : -1;
      if (ra !== rb) return rb - ra;
      const ua = offersObj[a].used_sale_price > 0 ? Number(offersObj[a].used_sale_price) : 999999;
      const ub = offersObj[b].used_sale_price > 0 ? Number(offersObj[b].used_sale_price) : 999999;
      return ua - ub;
    });
  }

  function buildSummaryLine(g) {
    const offers = g.offers || {};
    const codes = getSortedOfferCodes(offers).filter((c) => merchantMeta(c).risk_level !== "danger");
    if (!codes.length) return "暂无安全商家报价";
    return codes
      .map((code) => {
        const o = offers[code];
        const short = merchantMeta(code).short;
        const r = fmtNum(o.recycle_price);
        const u = fmtNum(o.used_sale_price);
        if (r) return `${short} ${r}`;
        if (u) return `${short} 售${u}`;
        return short;
      })
      .join(" · ");
  }

  function renderGrid(items) {
    const grid = el("gridView");
    if (!items.length) {
      grid.innerHTML = '<div class="empty-state">没有符合条件的游戏记录，试试清空搜索或切换筛选条件。</div>';
      return;
    }

    grid.innerHTML = items
      .map((g) => {
        const coverHtml = coverImgHtml(g.cover, "", g.platform, g.name, "");

        const platClass = g.platform === "NS2" ? "cover-pill plat-red" : "cover-pill";
        const countHtml = g.merchant_count >= 2 ? `<span class="cover-count">${g.merchant_count}家</span>` : "";

        const hasRecycle = g.max_recycle_price && Number(g.max_recycle_price) > 0;
        const hasUsed = g.min_used_price && Number(g.min_used_price) > 0;
        const mrShort = g.max_recycle_merchant_code ? merchantMeta(g.max_recycle_merchant_code).short : "";
        const muShort = g.min_used_merchant_code ? merchantMeta(g.min_used_merchant_code).short : "";

        const buyoutLoss = g.buyout_loss;
        const isNetMode = state.priceMode === "netloss";
        const leftLabel = isNetMode ? "买断净损(扣¥8)" : "最高回收";
        const leftVal = isNetMode
          ? (buyoutLoss !== null && buyoutLoss !== undefined ? `¥${Number(buyoutLoss).toFixed(0)}` : "—")
          : (hasRecycle ? fmtMoney(g.max_recycle_price) : "—");
        const leftCls = isNetMode
          ? (buyoutLoss !== null && buyoutLoss !== undefined ? (buyoutLoss <= 20 ? "emerald" : buyoutLoss > 50 ? "loss" : "") : "empty")
          : (hasRecycle ? "emerald" : "empty");
        const leftShop = isNetMode
          ? (g.best_buyout_merchant_code ? `${merchantMeta(g.best_buyout_merchant_code).short}买断` : "无买断价")
          : (hasRecycle ? mrShort : "暂未收");

        const rightLabel = isNetMode ? "硬通货分" : "最低二手";
        const rightVal = isNetMode
          ? (g.hardcore_score !== undefined ? `${Number(g.hardcore_score).toFixed(0)}` : "—")
          : (hasUsed ? fmtMoney(g.min_used_price) : "—");
        const rightShop = isNetMode
          ? (g.spread_pct !== null && g.spread_pct !== undefined ? `折损 ${g.spread_pct}%` : "折损未知")
          : (hasUsed ? muShort : "仅回收");

        const metricsHtml = `
          <div class="card-metrics-row">
            ${exitPillHtml(g.exit_tier, shortExitLabel(g.exit_tier))}
            ${volPillHtml(g.amp_pct, g.volatility_level)}
          </div>
        `;

        const dangerHtml = g.has_danger_offer
          ? `<div class="card-danger-note">百变兑 高危避雷</div>`
          : "";

        const sparkHtml = renderSparklineSvg(g.sparkline, g.id);

        return `
          <article class="game-card" data-game-id="${g.id}">
            <div class="card-cover-box">
              ${coverHtml}
              <span class="${platClass}">${escapeHtml(g.platform)}</span>
              ${countHtml}
            </div>
            <div class="card-body">
              <h3 class="card-title" title="${escapeHtml(g.name)}">${escapeHtml(g.name)}</h3>
              <div class="card-price-row">
                <div class="card-quotes">
                  <div class="quote-col">
                    <span class="quote-label">${leftLabel}</span>
                    <span class="quote-value ${leftCls}">${leftVal}</span>
                    <span class="quote-shop">${escapeHtml(leftShop)}</span>
                  </div>
                  <div class="quote-col">
                    <span class="quote-label">${rightLabel}</span>
                    <span class="quote-value ${isNetMode || hasUsed ? "" : "empty"}">${rightVal}</span>
                    <span class="quote-shop">${escapeHtml(rightShop)}</span>
                  </div>
                </div>
                ${sparkHtml}
              </div>
              ${metricsHtml}
              <div class="card-summary" title="${escapeHtml(buildSummaryLine(g))}">${escapeHtml(buildSummaryLine(g))}</div>
              ${dangerHtml}
            </div>
          </article>
        `;
      })
      .join("");
  }

  function renderTable(items) {
    const tbody = el("gamesTbody");
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty-state">没有符合条件的游戏记录</td></tr>';
      return;
    }

    tbody.innerHTML = items
      .map((g) => {
        const thumbHtml = coverImgHtml(g.cover, "tbl-thumb", g.platform, g.name, "tbl-thumb-fb");

        const hasRecycle = g.max_recycle_price && Number(g.max_recycle_price) > 0;
        const mrShort = g.max_recycle_merchant_code ? merchantMeta(g.max_recycle_merchant_code).short : "";
        const muShort = g.min_used_merchant_code ? merchantMeta(g.min_used_merchant_code).short : "";

        const spread = g.spread !== null && g.spread !== undefined ? `¥${Number(g.spread).toFixed(0)}` : "—";
        const spreadPct = g.spread_pct !== null && g.spread_pct !== undefined ? `${g.spread_pct}%` : "";

        const codes = getSortedOfferCodes(g.offers || {});
        const shopParts = codes.map((code) => {
          const o = g.offers[code];
          const m = merchantMeta(code);
          const u = fmtNum(o.used_sale_price);
          const r = fmtNum(o.recycle_price);
          const txt = u ? `${u}/${r || "—"}` : `收${r || "—"}`;
          if (m.risk_level === "danger") {
            return `<span class="tbl-danger-tag" title="${escapeHtml(m.risk_reason)}">${escapeHtml(m.short)}[高危]:${txt}</span>`;
          }
          return `${escapeHtml(m.short)}:${txt}`;
        });

        return `
          <tr data-game-id="${g.id}">
            <td>
              <div class="tbl-game">
                ${thumbHtml}
                <div>
                  <div class="tbl-title">${escapeHtml(g.name)}</div>
                  <div class="tbl-meta">${escapeHtml(g.platform)} · ${g.merchant_count}店${g.metacritic && g.metacritic !== "0" ? ` · MC ${escapeHtml(g.metacritic)}` : ""}</div>
                </div>
              </div>
            </td>
            <td class="num">
              <div class="tbl-price-main ${hasRecycle ? "emerald" : ""}">${fmtMoney(g.max_recycle_price)}</div>
              <div class="tbl-price-sub">${escapeHtml(mrShort)}</div>
            </td>
            <td class="num">
              <div class="tbl-price-main">${fmtMoney(g.min_used_price)}</div>
              <div class="tbl-price-sub">${escapeHtml(muShort)}</div>
            </td>
            <td class="num mono">
              <div>${spread}</div>
              <div class="tbl-price-sub">${spreadPct}</div>
            </td>
            <td class="num">
              <div style="display:flex;flex-direction:column;align-items:flex-end;gap:3px;">
                ${exitPillHtml(g.exit_tier, shortExitLabel(g.exit_tier))}
                ${volPillHtml(g.amp_pct, g.volatility_level)}
              </div>
            </td>
            <td class="tbl-shops">${shopParts.join("  ·  ")}</td>
            <td class="num mono" style="color:var(--text-muted);">${g.history_points ?? 0}</td>
          </tr>
        `;
      })
      .join("");
  }

  function renderContent() {
    const slice = state.games.slice(0, state.visibleCount);
    const gridEl = el("gridView");
    const tableEl = el("tableView");

    if (state.view === "grid") {
      gridEl.classList.remove("hidden");
      tableEl.classList.add("hidden");
      renderGrid(slice);
    } else {
      gridEl.classList.add("hidden");
      tableEl.classList.remove("hidden");
      renderTable(slice);
    }

    const wrap = el("loadMoreWrap");
    const btn = el("loadMoreBtn");
    if (state.games.length > state.visibleCount) {
      wrap.classList.remove("hidden");
      btn.textContent = `加载更多（已显示 ${slice.length} / ${state.games.length} 款）`;
    } else {
      wrap.classList.add("hidden");
    }
  }

  function renderAll() {
    renderMerchantStrip();
    renderStatsInline();
    renderContent();
  }

  /* ── 视图 2：今日好价 ── */
  function loadDealsFromSnapshot() {
    const snap = state.allSnapshotDeals || (window.__SNAPSHOT_DATA__ && window.__SNAPSHOT_DATA__.deals);
    if (!snap) return;
    state.allSnapshotDeals = snap;
    const dates = snap.dates || [];
    const activeDate = state.dealDate || dates[0] || "";
    state.dealDate = activeDate;
    const filteredItems = (snap.items || []).filter((it) => {
      if (activeDate && activeDate !== "ALL" && it.post_date !== activeDate) return false;
      if (state.dealPlatform && it.platform !== state.dealPlatform) return false;
      if (state.dealSection && it.section !== state.dealSection) return false;
      if (state.dealHideCode && it.is_code === 1) return false;
      if (state.dealOnlyMatched && !it.game_id) return false;
      if (state.dealOnlyProfit && (it.est_net_buyout === null || it.est_net_buyout === undefined || it.est_net_buyout < -10)) return false;
      return true;
    });
    const sections = Array.from(new Set((snap.items || []).filter((it) => !activeDate || activeDate === "ALL" || it.post_date === activeDate).map((it) => it.section).filter(Boolean))).sort();
    const postMap = new Map();
    (snap.items || []).forEach((it) => {
      if (!activeDate || activeDate === "ALL" || it.post_date === activeDate) {
        postMap.set(it.post_id, { post_id: it.post_id, post_date: it.post_date, post_title: it.post_title, post_url: it.post_url });
      }
    });
    state.dealsData = {
      date: activeDate,
      dates,
      sections,
      posts: Array.from(postMap.values()),
      summary: {
        total: filteredItems.length,
        matched: filteredItems.filter((x) => x.game_id).length,
        profit_buyout: filteredItems.filter((x) => x.est_net_buyout !== null && x.est_net_buyout >= 0).length,
        free_play: filteredItems.filter((x) => x.est_net_buyout !== null && x.est_net_buyout >= -10).length,
      },
      items: filteredItems,
    };
  }

  async function loadDeals(silent = false) {
    let loadedOnline = false;
    if (state.mode === "online") {
      const params = new URLSearchParams();
      if (state.dealDate) params.set("date", state.dealDate);
      if (state.dealPlatform) params.set("platform", state.dealPlatform);
      if (state.dealSection) params.set("section", state.dealSection);
      params.set("only_matched", state.dealOnlyMatched ? "1" : "0");
      params.set("only_profit", state.dealOnlyProfit ? "1" : "0");
      params.set("hide_code", state.dealHideCode ? "1" : "0");
      try {
        const res = await fetch(`/api/deals?${params.toString()}`);
        if (res.ok) {
          state.dealsData = await res.json();
          state.staleBackend = false;
          loadedOnline = true;
          if (!state.dealDate && state.dealsData.dates?.length) {
            state.dealDate = state.dealsData.dates[0];
            const res2 = await fetch(`/api/deals?date=${encodeURIComponent(state.dealDate)}&hide_code=${state.dealHideCode ? "1" : "0"}`);
            if (res2.ok) state.dealsData = await res2.json();
          }
        } else if (res.status === 404) {
          state.staleBackend = true;
        }
      } catch {
        // 回退快照
      }
    }
    if (!loadedOnline) {
      loadDealsFromSnapshot();
    }
    updateNavBadges();
    if (!silent) renderDeals();
  }

  function renderDealsFeatured(items) {
    const container = el("dealsFeatured");
    if (!container) return;
    const candidates = (items || [])
      .filter((it) => it.game_id && !it.is_code && it.est_net_buyout !== null && it.est_net_buyout !== undefined)
      .sort((a, b) => Number(b.est_net_buyout) - Number(a.est_net_buyout));

    // 优先展示可倒赚 (>=0) 或白玩微损 (>=-10)，若不足则用已匹配最高净利补齐至最多 4 款
    const preferred = candidates.filter((it) => Number(it.est_net_buyout) >= -10);
    const top4 = (preferred.length ? preferred : candidates).slice(0, 4);

    if (!top4.length) {
      container.classList.add("hidden");
      container.innerHTML = "";
      return;
    }

    container.classList.remove("hidden");
    container.innerHTML = top4
      .map((it, idx) => {
        const net = Number(it.est_net_buyout);
        const netCls = net >= 0 ? "" : net >= -15 ? "flat" : "neg";
        const coverHtml = coverImgHtml(it.cover, "deal-focus-cover", it.platform, it.raw_name, "deal-focus-fb");
        const shopShort = it.best_buyout_merchant_code
          ? merchantMeta(it.best_buyout_merchant_code).short
          : (it.best_buyout_merchant || "安全回收");
        const rankRegion = it.region ? ` · ${escapeHtml(it.region)}` : "";
        return `
          <article class="deal-focus-card">
            <div class="deal-focus-top">
              ${coverHtml}
              <div class="deal-focus-info">
                <div class="deal-focus-rank">TOP ${idx + 1} · ${escapeHtml(it.platform || "")}${rankRegion}</div>
                <div class="deal-focus-title" title="${escapeHtml(it.raw_name)}">${escapeHtml(it.raw_name)}</div>
              </div>
            </div>
            <div class="deal-focus-profit-row">
              <div class="deal-focus-profit-badge ${netCls}">${fmtSignedMoney(net)}</div>
              <div class="deal-focus-compare">
                <div>好价 <span class="mono">${fmtMoney(it.deal_price)}</span></div>
                <div>${escapeHtml(shopShort)}收 <span class="mono">${fmtMoney(it.best_buyout_price)}</span></div>
              </div>
            </div>
            <div class="deal-focus-footer">
              <div>${it.exit_tier ? exitPillHtml(it.exit_tier, shortExitLabel(it.exit_tier)) : ""}</div>
              <div class="deal-focus-actions">
                <button class="btn-mini" data-deal-detail="${it.game_id}" type="button">看比价</button>
                <button class="btn-mini emerald" data-deal-buy="${it.id}" type="button">记买入</button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");
  }

  function renderDeals() {
    const data = state.dealsData;
    const dateSel = el("dealDateSelect");
    const dates = data.dates || [];
    dateSel.innerHTML = dates.length
      ? dates.map((d) => `<option value="${escapeHtml(d)}" ${d === state.dealDate ? "selected" : ""}>${escapeHtml(d)}</option>`).join("") +
        `<option value="ALL" ${state.dealDate === "ALL" ? "selected" : ""}>全部日期</option>`
      : `<option value="">暂无日期</option>`;

    const secSel = el("dealSectionSelect");
    const secs = data.sections || [];
    secSel.innerHTML = `<option value="">全部分区</option>` + secs.map((s) => `<option value="${escapeHtml(s)}" ${s === state.dealSection ? "selected" : ""}>${escapeHtml(s)}</option>`).join("");

    const sum = data.summary || { total: 0, matched: 0, profit_buyout: 0, free_play: 0 };
    const dateLabel = data.date ? data.date.slice(5).replace("-", ".") : "最新";
    const staleTip = state.staleBackend
      ? ' <span style="color:var(--danger);font-weight:600;">（当前为旧版后台进程，已自动展示本地快照；请重启服务以启用在线同步与新指标）</span>'
      : "";
    el("dealsSummaryText").innerHTML =
      `<strong>${escapeHtml(dateLabel)} 笼中雀sama</strong> 共 <strong>${sum.total}</strong> 条好价 · 已匹配本地回收 <strong>${sum.matched}</strong> 款 · 买断可倒赚(扣¥8邮) <strong style="color:var(--emerald);">${sum.profit_buyout}</strong> 款 · 白玩/微损(≤¥10) <strong>${sum.free_play}</strong> 款${staleTip}`;

    el("dealsPostLinks").innerHTML = (data.posts || [])
      .map((p) => `<a class="post-link" href="${escapeHtml(p.post_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(p.post_title)} ↗</a>`)
      .join("");

    const tbody = el("dealsTbody");
    const items = data.items || [];
    renderDealsFeatured(items);
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-state">暂无符合筛选条件的好价记录</td></tr>';
      return;
    }

    tbody.innerHTML = items
      .map((it) => {
        const net = it.est_net_buyout;
        let netHtml = `<span style="color:var(--text-muted);">—</span>`;
        if (net !== null && net !== undefined) {
          if (net >= 0) {
            netHtml = `<div class="mono net-profit-pos">${fmtSignedMoney(net)}</div><div class="tbl-price-sub" style="color:var(--emerald);">白玩倒赚</div>`;
          } else if (net >= -15) {
            netHtml = `<div class="mono net-profit-flat">${fmtSignedMoney(net)}</div><div class="tbl-price-sub">微损可冲</div>`;
          } else {
            netHtml = `<div class="mono net-profit-neg">${fmtSignedMoney(net)}</div><div class="tbl-price-sub">净损偏高</div>`;
          }
        } else if (it.est_net_any !== null && it.est_net_any !== undefined) {
          netHtml = `<div class="mono tbl-price-sub">代售 ${fmtSignedMoney(it.est_net_any)}</div><div class="tbl-price-sub">无买断</div>`;
        }

        const buyoutHtml = it.best_buyout_price
          ? `<div class="tbl-price-main emerald">${fmtMoney(it.best_buyout_price)}</div><div class="tbl-price-sub">${escapeHtml(it.best_buyout_merchant_code ? merchantMeta(it.best_buyout_merchant_code).short : it.best_buyout_merchant)}</div>`
          : it.best_any_recycle_price
          ? `<div class="tbl-price-sub">仅代售 ${fmtMoney(it.best_any_recycle_price)}</div><div class="tbl-price-sub">${escapeHtml(it.best_any_recycle_merchant_code ? merchantMeta(it.best_any_recycle_merchant_code).short : it.best_any_recycle_merchant)}</div>`
          : `<span style="color:var(--text-muted);">未匹配</span>`;

        const tags = [
          `<span class="deal-tag plat">${escapeHtml(it.platform)}</span>`,
          it.region ? `<span class="deal-tag">${escapeHtml(it.region)}</span>` : "",
          it.is_keycard ? `<span class="deal-tag keycard">NS2钥匙卡</span>` : "",
          it.is_code ? `<span class="deal-tag code">兑换码非实体卡</span>` : "",
          it.section ? `<span class="deal-tag">${escapeHtml(it.section)}</span>` : "",
          it.deal_note ? `<span class="deal-tag">${escapeHtml(it.deal_note)}</span>` : "",
        ].filter(Boolean).join("");

        const matchedSub = it.game_id && it.matched_name && it.matched_name !== it.raw_name
          ? `<div class="tbl-price-sub" style="margin-top:2px;">匹配：${escapeHtml(it.matched_name)}</div>`
          : "";

        const coverThumb = coverImgHtml(it.cover, "deal-thumb", it.platform, it.raw_name, "deal-thumb-fb");

        return `
          <tr>
            <td>
              <div class="deal-game-cell">
                ${coverThumb}
                <div style="min-width:0;">
                  <div class="tbl-title">${escapeHtml(it.raw_name)}</div>
                  <div class="deal-tags">${tags}</div>
                  ${matchedSub}
                </div>
              </div>
            </td>
            <td class="num">
              <div class="tbl-price-main">${fmtMoney(it.deal_price)}</div>
              ${it.historical_low ? `<div class="tbl-price-sub">史低 ${fmtMoney(it.historical_low)}</div>` : ""}
            </td>
            <td class="num">${buyoutHtml}</td>
            <td class="num">${netHtml}</td>
            <td class="num">
              <div style="display:flex;flex-direction:column;align-items:flex-end;gap:3px;">
                ${it.exit_tier ? exitPillHtml(it.exit_tier, it.exit_label) : `<span style="color:var(--text-muted);font-size:11px;">—</span>`}
                ${volPillHtml(it.amp_pct, it.volatility_level)}
              </div>
            </td>
            <td class="num">
              <div style="display:inline-flex;gap:5px;">
                ${it.game_id ? `<button class="btn-mini" data-deal-detail="${it.game_id}" type="button">看比价</button>` : ""}
                ${!it.is_code ? `<button class="btn-mini emerald" data-deal-buy="${it.id}" type="button">记买入</button>` : ""}
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  async function handleSyncDeals() {
    if (state.mode !== "online" || state.syncingDeals) return;
    const btn = el("syncDealsBtn");
    state.syncingDeals = true;
    btn.disabled = true;
    btn.textContent = "同步中…";
    try {
      const res = await fetch("/api/deals/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ days: 2 }),
      });
      const data = await res.json();
      if (!res.ok) {
        alert(data.detail || "同步失败");
        return;
      }
      if (data.stats) state.stats = data.stats;
      state.dealDate = "";
      await loadDeals();
    } catch (err) {
      alert(`同步异常：${err.message}`);
    } finally {
      state.syncingDeals = false;
      btn.disabled = false;
      btn.textContent = "同步今日好价";
    }
  }

  /* ── 视图 3：我的持仓保鲜架（在线 SQLite + 离线 localStorage） ── */
  function readLocalPositions() {
    try {
      const raw = localStorage.getItem(LS_POS_KEY);
      return raw ? JSON.parse(raw) : [];
    } catch {
      return [];
    }
  }

  function writeLocalPositions(arr) {
    try {
      localStorage.setItem(LS_POS_KEY, JSON.stringify(arr));
    } catch {
      // ignore quota error
    }
  }

  function enrichOfflinePositions(rawList) {
    const today = new Date();
    const gameById = new Map((state.allSnapshotGames || []).map((g) => [Number(g.id), g]));
    let holding_count = 0;
    let total_invested = 0;
    let total_buyout_value = 0;
    let total_unrealized_pnl = 0;
    let sold_count = 0;
    let sold_net_pnl = 0;

    const items = rawList.map((p) => {
      const g = p.game_id ? gameById.get(Number(p.game_id)) : null;
      const buy_price = Number(p.buy_price);
      const ship_cost = Number(p.ship_cost ?? 8);
      const target_days = Number(p.target_days ?? 7);
      const best_buyout = g ? g.best_buyout_price : null;
      const best_buyout_merchant = g ? g.best_buyout_merchant : "";
      const latest_diff = g ? g.latest_diff : null;
      const buyDate = new Date(p.buy_date || todayYmd());
      const endDate = p.status === "sold" && p.sell_date ? new Date(p.sell_date) : today;
      const days_held = Math.max(0, Math.floor((endDate - buyDate) / 86400000));
      let unrealized_pnl = null;
      let realized_pnl = null;
      let freshness_status = "fresh";
      let freshness_label = "稳健耐放";

      if (p.status === "holding") {
        holding_count++;
        total_invested += buy_price;
        if (best_buyout !== null && best_buyout !== undefined) {
          unrealized_pnl = Math.round((Number(best_buyout) - buy_price - ship_cost) * 10) / 10;
          total_buyout_value += Number(best_buyout);
          total_unrealized_pnl += unrealized_pnl;
        }
        if (latest_diff !== null && Number(latest_diff) <= -5) {
          freshness_status = "dropping";
          freshness_label = "正在下跌趁热卖";
        } else if ((unrealized_pnl !== null && unrealized_pnl >= 0) || days_held >= target_days) {
          freshness_status = "sell_now";
          freshness_label = unrealized_pnl !== null && unrealized_pnl >= 0 ? "已可回血" : "到期快出";
        }
      } else {
        sold_count++;
        if (p.sell_price !== null && p.sell_price !== undefined) {
          realized_pnl = Math.round((Number(p.sell_price) - buy_price - ship_cost) * 10) / 10;
          sold_net_pnl += realized_pnl;
        }
      }

      return {
        ...p,
        cover: g?.cover || p.cover || "",
        breakeven_price: Math.round((buy_price + ship_cost) * 10) / 10,
        days_held,
        best_buyout_price: best_buyout,
        best_buyout_merchant,
        unrealized_pnl,
        realized_pnl,
        latest_diff,
        freshness_status,
        freshness_label,
      };
    });

    items.sort((a, b) => (a.status === "holding" ? 0 : 1) - (b.status === "holding" ? 0 : 1));
    return {
      summary: {
        holding_count,
        total_invested: Math.round(total_invested * 10) / 10,
        total_buyout_value: Math.round(total_buyout_value * 10) / 10,
        total_unrealized_pnl: Math.round(total_unrealized_pnl * 10) / 10,
        sold_count,
        sold_net_pnl: Math.round(sold_net_pnl * 10) / 10,
      },
      items,
    };
  }

  async function loadPositions(silent = false) {
    let loadedOnline = false;
    if (state.mode === "online" && !state.staleBackend) {
      try {
        const res = await fetch("/api/positions");
        if (res.ok) {
          state.positionsData = await res.json();
          loadedOnline = true;
        } else if (res.status === 404) {
          state.staleBackend = true;
        }
      } catch {
        // 回退 localStorage
      }
    }
    if (!loadedOnline) {
      state.positionsData = enrichOfflinePositions(readLocalPositions());
    }
    updateNavBadges();
    if (!silent) renderPositions();
  }

  async function createPosition(payload) {
    if (state.mode === "online" && !state.staleBackend) {
      const res = await fetch("/api/positions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (res.status === 404) {
        state.staleBackend = true;
      } else if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "保存失败");
      } else {
        await loadPositions(state.activeTab !== "positions");
        return;
      }
    }
    const list = readLocalPositions();
    list.push({ id: Date.now(), status: "holding", ...payload });
    writeLocalPositions(list);
    await loadPositions(state.activeTab !== "positions");
  }

  async function markPositionSold(posId, sellPrice, sellShop) {
    if (state.mode === "online") {
      await fetch(`/api/positions/${posId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          status: "sold",
          sell_price: sellPrice,
          sell_date: todayYmd(),
          sell_shop: sellShop || "",
        }),
      });
    } else {
      const list = readLocalPositions().map((p) =>
        Number(p.id) === Number(posId)
          ? { ...p, status: "sold", sell_price: sellPrice, sell_date: todayYmd(), sell_shop: sellShop || "" }
          : p
      );
      writeLocalPositions(list);
    }
    await loadPositions();
  }

  async function removePosition(posId) {
    if (state.mode === "online") {
      await fetch(`/api/positions/${posId}`, { method: "DELETE" });
    } else {
      writeLocalPositions(readLocalPositions().filter((p) => Number(p.id) !== Number(posId)));
    }
    await loadPositions();
  }

  function renderPositions() {
    const { summary, items } = state.positionsData;
    const pnlCls = summary.total_unrealized_pnl >= 0 ? "emerald" : "danger";
    const soldCls = summary.sold_net_pnl >= 0 ? "emerald" : "danger";
    el("posSummaryBar").innerHTML = `
      <div class="pos-stat-card">
        <div class="pos-stat-label">在玩张数</div>
        <div class="pos-stat-val">${summary.holding_count}</div>
      </div>
      <div class="pos-stat-card">
        <div class="pos-stat-label">总投入押金</div>
        <div class="pos-stat-val">${fmtMoney(summary.total_invested, "¥0")}</div>
      </div>
      <div class="pos-stat-card">
        <div class="pos-stat-label">当前买断总估值</div>
        <div class="pos-stat-val emerald">${fmtMoney(summary.total_buyout_value, "¥0")}</div>
      </div>
      <div class="pos-stat-card">
        <div class="pos-stat-label">预计浮盈亏(扣邮)</div>
        <div class="pos-stat-val ${pnlCls}">${fmtSignedMoney(summary.total_unrealized_pnl)}</div>
      </div>
      <div class="pos-stat-card">
        <div class="pos-stat-label">已结清(${summary.sold_count}张)</div>
        <div class="pos-stat-val ${soldCls}">${fmtSignedMoney(summary.sold_net_pnl)}</div>
      </div>
    `;

    el("posModeHint").textContent = state.mode === "online"
      ? "持仓数据已持久化到本地 SQLite（positions 表）。"
      : "离线模式下持仓暂存于当前浏览器 localStorage。";

    const grid = el("posGrid");
    if (!items.length) {
      grid.innerHTML = `
        <div class="empty-glass-card">
          <div class="empty-glass-title">保鲜架还没有在玩卡带</div>
          <div class="empty-glass-desc">在「今日好价」点击「记买入」，或在任意游戏详情抽屉点击「记为在玩」，即可自动追踪保本线与 7 天快出盈亏。</div>
          <div class="empty-glass-actions">
            <button class="btn-mini primary" data-goto-tab="deals" type="button">去今日好价挑一单</button>
            <button class="btn-mini" data-goto-tab="market" type="button">去全库行情逛逛</button>
          </div>
        </div>
      `;
      return;
    }

    grid.innerHTML = items
      .map((p) => {
        const isSold = p.status === "sold";
        const coverHtml = coverImgHtml(p.cover, "pos-cover", p.platform, p.game_name, "pos-cover-fb", true);
        const pct = Math.min(100, Math.round((p.days_held / Math.max(1, p.target_days)) * 100));
        const fillCls = p.freshness_status === "dropping" ? "drop" : p.days_held >= p.target_days ? "warn" : "";

        const pnlVal = isSold ? p.realized_pnl : p.unrealized_pnl;
        const pnlColor = pnlVal === null || pnlVal === undefined ? "var(--text-muted)" : pnlVal >= 0 ? "var(--emerald)" : "var(--danger)";

        return `
          <div class="pos-card ${isSold ? "sold" : ""}">
            ${coverHtml}
            <div>
              <div class="pos-title">${escapeHtml(p.game_name)} <span class="deal-tag plat">${escapeHtml(p.platform)}</span> ${isSold ? '<span class="deal-tag">已卖出</span>' : `<span class="fresh-badge ${p.freshness_status}">${escapeHtml(p.freshness_label)}</span>`}</div>
              <div class="pos-meta">买入 ${fmtMoney(p.buy_price)} · 保本线 ${fmtMoney(p.breakeven_price)} · ${escapeHtml(p.buy_date)}${p.buy_channel ? ` · ${escapeHtml(p.buy_channel)}` : ""}</div>
            </div>
            <div class="pos-progress-wrap">
              <div class="pos-progress-label">
                <span>${isSold ? "持有周期" : "保鲜进度"}</span>
                <span class="mono">${p.days_held} / ${p.target_days} 天</span>
              </div>
              <div class="pos-progress-track">
                <div class="pos-progress-fill ${fillCls}" style="width:${pct}%"></div>
              </div>
            </div>
            <div class="pos-pnl-col">
              <div class="pos-pnl-val" style="color:${pnlColor};">${fmtSignedMoney(pnlVal)}</div>
              <div class="pos-pnl-sub">${
                isSold
                  ? `卖出 ${fmtMoney(p.sell_price)} ${escapeHtml(p.sell_shop || "")}`
                  : p.best_buyout_price
                  ? `买断 ${fmtMoney(p.best_buyout_price)} · ${escapeHtml(p.best_buyout_merchant)}`
                  : "暂无买断价"
              }</div>
            </div>
            <div class="pos-actions">
              ${p.game_id ? `<button class="btn-mini" data-pos-detail="${p.game_id}" type="button">看比价</button>` : ""}
              ${!isSold ? `<button class="btn-mini emerald" data-pos-sell="${p.id}" data-default-price="${p.best_buyout_price || p.buy_price}" data-default-shop="${escapeHtml(p.best_buyout_merchant || "")}" type="button">标记已卖出</button>` : ""}
              <button class="btn-mini" data-pos-del="${p.id}" type="button">删除</button>
            </div>
          </div>
        `;
      })
      .join("");
  }

  /* ── 详情抽屉 ── */
  function getActiveHoldingForGame(gameId) {
    return (state.positionsData.items || []).find(
      (p) => p.status === "holding" && Number(p.game_id) === Number(gameId)
    ) || null;
  }

  async function openDetail(gameId, prefillPos = null) {
    let detail = null;
    if (state.mode === "online") {
      const res = await fetch(`/api/games/${gameId}`);
      if (!res.ok) return;
      detail = await res.json();
    } else {
      detail = state.detailCache[String(gameId)] || null;
    }
    if (!detail) return;
    state.activeDetail = detail;
    state.chartSeries = "used_sale";
    state.chartRange = "all";
    state.showPosForm = Boolean(prefillPos);
    state.posFormPrefill = prefillPos;
    renderDetailDrawer(detail);
    el("detailModal").classList.remove("hidden");
    document.body.style.overflow = "hidden";
  }

  function closeDetail() {
    el("detailModal").classList.add("hidden");
    document.body.style.overflow = "";
    state.activeDetail = null;
    state.showPosForm = false;
    state.posFormPrefill = null;
  }

  function renderDetailDrawer(d, refreshMsg = "") {
    const coverHtml = coverImgHtml(d.cover, "", d.platform, d.name, "", true);

    const langText = formatLanguage(d.language);
    const tags = [
      `<span class="tag-chip plat">${escapeHtml(d.platform)}</span>`,
      `<span class="tag-chip">${(d.offers || []).length} 家报价</span>`,
      d.exit_tier ? exitPillHtml(d.exit_tier, d.exit_label) : "",
      d.amp_pct !== null && d.amp_pct !== undefined ? volPillHtml(d.amp_pct, d.volatility_level) : "",
      langText ? `<span class="tag-chip">${escapeHtml(langText)}</span>` : "",
      d.release_date ? `<span class="tag-chip">发售 ${escapeHtml(d.release_date)}</span>` : "",
      d.metacritic && d.metacritic !== "0" ? `<span class="tag-chip">MC ${escapeHtml(d.metacritic)}</span>` : "",
    ]
      .filter(Boolean)
      .join("");

    const dangerAlerts = (d.offers || [])
      .filter((o) => merchantMeta(o.merchant_code).risk_level === "danger" || o.risk_level === "danger")
      .map((o) => {
        const m = merchantMeta(o.merchant_code);
        return `<div><strong>[预警 · ${escapeHtml(o.merchant_name || m.name)} · ${escapeHtml(o.risk_label || m.risk_label || "高危避雷")}]</strong> ${escapeHtml(o.risk_reason || m.risk_reason)}</div>`;
      });

    const dangerBannerHtml = dangerAlerts.length
      ? `<div class="risk-banner" style="margin:0 0 14px;">${dangerAlerts.join("")}</div>`
      : "";

    const hasOnlyDanger = !d.max_recycle_price && dangerAlerts.length > 0;
    const activeHolding = getActiveHoldingForGame(d.id);

    const sellCardHtml = `
      <div class="rec-card ${d.max_recycle_price ? "best-sell" : hasOnlyDanger ? "danger-only" : ""}">
        <div class="rec-label">推荐卖出（安全最高回收）</div>
        <div class="rec-price">${d.max_recycle_price ? fmtMoney(d.max_recycle_price) : "—"}</div>
        <div class="rec-shop">${
          d.max_recycle_price
            ? escapeHtml(d.max_recycle_merchant) + (d.best_buyout_price ? ` · 买断¥${d.best_buyout_price}` : "")
            : hasOnlyDanger
            ? "仅有高危避雷商报价，切勿寄卡"
            : "暂无可回收报价"
        }</div>
      </div>
    `;

    const buyCardHtml = `
      <div class="rec-card">
        <div class="rec-label">推荐买入（二手最低价）</div>
        <div class="rec-price">${d.min_used_price ? fmtMoney(d.min_used_price) : "—"}</div>
        <div class="rec-shop">${d.min_used_price ? escapeHtml(d.min_used_merchant) : "暂无二手售价"}</div>
      </div>
    `;

    const sortedOffers = [...(d.offers || [])].sort((a, b) => {
      const da = merchantMeta(a.merchant_code).risk_level === "danger" || a.risk_level === "danger" ? 1 : 0;
      const db = merchantMeta(b.merchant_code).risk_level === "danger" || b.risk_level === "danger" ? 1 : 0;
      if (da !== db) return da - db;
      const ra = a.recycle_price > 0 ? Number(a.recycle_price) : -1;
      const rb = b.recycle_price > 0 ? Number(b.recycle_price) : -1;
      if (ra !== rb) return rb - ra;
      const ua = a.used_sale_price > 0 ? Number(a.used_sale_price) : 999999;
      const ub = b.used_sale_price > 0 ? Number(b.used_sale_price) : 999999;
      return ua - ub;
    });

    const maxBarVal = Math.max(
      1,
      ...sortedOffers.map((o) => (o.recycle_price > 0 ? Number(o.recycle_price) : 0))
    );

    const barsHtml = sortedOffers
      .map((o) => {
        const m = merchantMeta(o.merchant_code);
        const isDanger = m.risk_level === "danger" || o.risk_level === "danger";
        const isBest = !isDanger && d.max_recycle_price && Number(o.recycle_price) === Number(d.max_recycle_price);
        const rp = o.recycle_price > 0 ? Number(o.recycle_price) : 0;
        const pct = rp > 0 ? Math.max(6, Math.round((rp / maxBarVal) * 100)) : 0;

        const metaParts = [
          o.recycle_internal_price > 0 ? `自家回收 ${fmtMoney(o.recycle_internal_price)}` : "",
          o.used_sale_price > 0 ? `二手售 ${fmtMoney(o.used_sale_price)}` : "",
          o.new_sale_price > 0 ? `全新售 ${fmtMoney(o.new_sale_price)}` : "",
          o.stock > 0 ? `库存 ${o.stock}` : "",
          o.price_note ? o.price_note : "",
          o.recycle_remark ? o.recycle_remark : "",
        ].filter(Boolean);

        const isConsignment = m.settlement_mode === "consignment";
        const upfrontAmt = isConsignment && rp > 0 ? Math.round(rp * m.upfront_ratio * 10) / 10 : 0;
        const tailAmt = isConsignment && rp > 0 ? Math.round((rp - upfrontAmt) * 10) / 10 : 0;
        const consignmentHtml =
          isConsignment && rp > 0
            ? `<div class="consignment-note">代售结算参考：货到仓库预付押金约 ${Math.round(m.upfront_ratio * 100)}%（<strong class="mono">${fmtMoney(upfrontAmt)}</strong>），售出尾款结算约 ${Math.round((1 - m.upfront_ratio) * 100)}%（<strong class="mono">${fmtMoney(tailAmt)}</strong>）</div>`
            : "";

        return `
          <div class="bar-row ${isDanger ? "danger" : isBest ? "best" : ""}">
            <div class="bar-top">
              <div class="bar-shop">
                <span>${escapeHtml(o.merchant_name || m.name)}</span>
                ${isConsignment ? `<span class="mini-mode-tag">${escapeHtml(m.mode_label || "代售制")}</span>` : ""}
                ${isDanger ? `<span class="mini-danger-tag">高危不推荐</span>` : ""}
              </div>
              <div class="bar-price-text">${rp > 0 ? fmtMoney(rp) : "暂不回收"}</div>
            </div>
            <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
            <div class="bar-meta">${escapeHtml(metaParts.join(" · ") || "无额外说明")}</div>
            ${consignmentHtml}
          </div>
        `;
      })
      .join("");

    const skuRows = [];
    for (const o of sortedOffers) {
      for (const s of o.skus || []) {
        skuRows.push(`
          <tr>
            <td>${escapeHtml(merchantMeta(o.merchant_code).short)}</td>
            <td>${escapeHtml(s.sku_title)}</td>
            <td>${s.is_new ? "全新" : "二手"}</td>
            <td class="mono">${fmtMoney(s.sale_price)}</td>
            <td class="mono">${s.stock ?? 0}</td>
            <td>${s.is_recycle ? "可回收" : "否"}</td>
          </tr>
        `);
      }
    }

    const prefill = state.posFormPrefill || {};
    const defaultBuyPrice = prefill.buy_price || d.min_used_price || d.max_recycle_price || "";
    const defaultChannel = prefill.buy_channel || (d.min_used_merchant || "");
    const posFormHtml = state.showPosForm
      ? `
        <form class="inline-pos-form" id="inlinePosForm">
          <label>买入价 <input name="buy_price" type="number" step="0.5" min="1" required value="${escapeHtml(defaultBuyPrice)}" style="width:82px;" /></label>
          <label>持有天 <input name="target_days" type="number" min="1" max="365" value="7" style="width:58px;" /></label>
          <label>运费 <input name="ship_cost" type="number" step="1" min="0" value="8" style="width:56px;" /></label>
          <label>渠道 <input name="buy_channel" type="text" placeholder="如 小黑盒好价/PDD" value="${escapeHtml(defaultChannel)}" style="width:130px;" /></label>
          <button class="btn-mini primary" type="submit">保存持仓</button>
          <button class="btn-mini" id="cancelPosFormBtn" type="button">取消</button>
        </form>
      `
      : "";

    const refreshBtnHtml =
      state.mode === "online"
        ? `<button id="refreshGameBtn" class="btn-outline" type="button" ${state.refreshing ? "disabled" : ""}>${state.refreshing ? "正在刷新…" : "刷新实时报价与历史"}</button>`
        : `<span class="tag-chip">离线模式</span>`;

    el("detailContent").innerHTML = `
      <div class="detail-header">
        <div class="detail-cover-box">${coverHtml}</div>
        <div class="detail-info">
          <h2>${escapeHtml(d.name)}</h2>
          ${d.title_en ? `<div class="detail-en">${escapeHtml(d.title_en)}</div>` : ""}
          <div class="detail-tags">${tags}</div>
          <div class="detail-refresh-row">
            ${refreshBtnHtml}
            <button id="togglePosFormBtn" class="btn-outline" type="button">${activeHolding ? `已在玩 (保本¥${activeHolding.breakeven_price})` : "记为在玩"}</button>
            ${refreshMsg ? `<span class="refresh-msg">${escapeHtml(refreshMsg)}</span>` : ""}
          </div>
        </div>
      </div>

      ${posFormHtml}
      ${dangerBannerHtml}

      <div class="rec-grid">
        ${sellCardHtml}
        ${buyCardHtml}
      </div>

      <div class="section-head">
        <h3>各商家回收价对比</h3>
        <span class="section-sub">按安全外部回收价降序</span>
      </div>
      <div class="bar-list">${barsHtml || '<div class="empty-state" style="padding:20px 0;">暂无报价</div>'}</div>

      <div class="section-head">
        <h3>历史价格走势</h3>
        <div class="chart-controls">
          <div class="seg-control" id="chartSeriesGroup">
            <button class="seg-btn ${state.chartSeries === "used_sale" ? "active" : ""}" data-series="used_sale" type="button">二手售价</button>
            <button class="seg-btn ${state.chartSeries === "recycle" ? "active" : ""}" data-series="recycle" type="button">估算回收</button>
            <button class="seg-btn ${state.chartSeries === "new_sale" ? "active" : ""}" data-series="new_sale" type="button">全新售价</button>
          </div>
          <div class="seg-control" id="chartRangeGroup">
            <button class="seg-btn ${state.chartRange === "30" ? "active" : ""}" data-range="30" type="button">30天</button>
            <button class="seg-btn ${state.chartRange === "90" ? "active" : ""}" data-range="90" type="button">90天</button>
            <button class="seg-btn ${state.chartRange === "365" ? "active" : ""}" data-range="365" type="button">1年</button>
            <button class="seg-btn ${state.chartRange === "all" ? "active" : ""}" data-range="all" type="button">全部</button>
          </div>
        </div>
      </div>
      <div class="chart-card" id="chartBox">
        <div class="chart-legend" id="chartLegend"></div>
        <div id="chartSvgWrap"></div>
        <div class="chart-tooltip hidden" id="chartTooltip"></div>
      </div>

      ${
        skuRows.length
          ? `<details class="sku-details">
              <summary>SKU 库存明细（${skuRows.length} 条）</summary>
              <div class="sku-table-wrap">
                <table class="mini-table">
                  <thead>
                    <tr><th>商家</th><th>规格</th><th>成色</th><th>售价</th><th>库存</th><th>回收</th></tr>
                  </thead>
                  <tbody>${skuRows.join("")}</tbody>
                </table>
              </div>
            </details>`
          : ""
      }
    `;

    const refBtn = el("refreshGameBtn");
    if (refBtn) refBtn.addEventListener("click", () => handleRefreshGame(d.id));

    el("togglePosFormBtn").addEventListener("click", () => {
      state.showPosForm = !state.showPosForm;
      renderDetailDrawer(d);
    });

    const posForm = el("inlinePosForm");
    if (posForm) {
      el("cancelPosFormBtn").addEventListener("click", () => {
        state.showPosForm = false;
        renderDetailDrawer(d);
      });
      posForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(posForm);
        const buyPrice = Number(fd.get("buy_price"));
        if (!buyPrice || buyPrice <= 0) return;
        await createPosition({
          game_id: d.id,
          game_name: d.name,
          platform: d.platform,
          buy_price: buyPrice,
          buy_date: todayYmd(),
          buy_channel: String(fd.get("buy_channel") || "").trim(),
          target_days: Number(fd.get("target_days") || 7),
          ship_cost: Number(fd.get("ship_cost") ?? 8),
        });
        state.showPosForm = false;
        renderDetailDrawer(d, "已加入「我的持仓」保鲜架");
      });
    }

    el("chartSeriesGroup").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-series]");
      if (!btn) return;
      state.chartSeries = btn.dataset.series;
      el("chartSeriesGroup").querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      drawChart(d);
    });

    el("chartRangeGroup").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-range]");
      if (!btn) return;
      state.chartRange = btn.dataset.range;
      el("chartRangeGroup").querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      drawChart(d);
    });

    drawChart(d);
  }

  async function handleRefreshGame(gameId) {
    if (state.mode !== "online" || state.refreshing) return;
    state.refreshing = true;
    if (state.activeDetail) renderDetailDrawer(state.activeDetail, "正在向各商家拉取最新详情与历史…");
    try {
      const res = await fetch(`/api/games/${gameId}/refresh`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        state.refreshing = false;
        if (state.activeDetail) renderDetailDrawer(state.activeDetail, data.detail || "刷新失败");
        return;
      }
      state.refreshing = false;
      if (data.game) {
        state.activeDetail = data.game;
        const msg = `已刷新 ${data.refreshed}/${data.total_offers} 家` + (data.errors && data.errors.length ? `（${data.errors.length} 条异常）` : "");
        renderDetailDrawer(data.game, msg);
      }
      await refreshStats();
      await refreshGames(false);
    } catch (err) {
      state.refreshing = false;
      if (state.activeDetail) renderDetailDrawer(state.activeDetail, `网络错误：${err.message}`);
    }
  }

  function extractSeriesPoints(detail, seriesType, rangeDays) {
    const raw = detail.history || [];
    const byMerchant = {};
    let cutoff = null;
    if (rangeDays !== "all") {
      const d = new Date();
      d.setDate(d.getDate() - Number(rangeDays));
      cutoff = d.toISOString().slice(0, 10);
    }

    for (const pt of raw) {
      if (cutoff && pt.ymd < cutoff) continue;
      let val = null;
      if (seriesType === "used_sale" && pt.price_type === "used_sale") {
        val = Number(pt.price);
      } else if (seriesType === "new_sale" && pt.price_type === "new_sale") {
        val = Number(pt.price);
      } else if (seriesType === "recycle") {
        if (pt.price_type === "recycle") {
          val = Number(pt.price);
        } else if (pt.price_type === "used_sale" && pt.est_recycle_price && Number(pt.est_recycle_price) > 0) {
          val = Number(pt.est_recycle_price);
        }
      }
      if (val === null || !Number.isFinite(val) || val <= 0) continue;

      const code = pt.merchant_code;
      if (!byMerchant[code]) byMerchant[code] = [];
      byMerchant[code].push({
        ymd: pt.ymd,
        value: val,
        diff: Number(pt.diff || 0),
        source: pt.source || "snapshot",
        merchant_code: code,
        merchant_name: pt.merchant_name || merchantMeta(code).name,
      });
    }

    const cleaned = {};
    for (const [code, arr] of Object.entries(byMerchant)) {
      const map = new Map();
      for (const p of arr) {
        const prev = map.get(p.ymd);
        if (!prev || (prev.source === "snapshot" && p.source === "upstream")) {
          map.set(p.ymd, p);
        }
      }
      cleaned[code] = Array.from(map.values()).sort((a, b) => a.ymd.localeCompare(b.ymd));
    }
    return cleaned;
  }

  function drawChart(detail) {
    const legendEl = el("chartLegend");
    const wrapEl = el("chartSvgWrap");
    const tooltip = el("chartTooltip");
    const seriesMap = extractSeriesPoints(detail, state.chartSeries, state.chartRange);

    const allPoints = Object.values(seriesMap).flat();
    if (!allPoints.length) {
      legendEl.innerHTML = "";
      wrapEl.innerHTML = '<div class="empty-state" style="padding:26px 0;">该维度与时间范围内暂无历史数据</div>';
      return;
    }

    const holding = getActiveHoldingForGame(detail.id);
    const breakeven = holding ? Number(holding.breakeven_price) : null;

    legendEl.innerHTML =
      Object.entries(seriesMap)
        .map(([code, pts]) => {
          const m = merchantMeta(code);
          const isDanger = m.risk_level === "danger";
          const tag = pts.length === 1 ? "快照" : `${pts.length}点`;
          return `<span class="legend-item"><span class="legend-line" style="background:${m.color};${isDanger ? "border-top:2px dashed " + m.color + ";background:transparent;" : ""}"></span>${escapeHtml(m.short)}${isDanger ? "[高危]" : ""} (${tag})</span>`;
        })
        .join("") +
      (breakeven !== null ? `<span class="legend-item"><span class="legend-line" style="border-top:2px dashed #dc2626;background:transparent;"></span>我的保本线 (¥${breakeven})</span>` : "");

    const W = 640;
    const H = 220;
    const pad = { top: 14, right: 16, bottom: 28, left: 48 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const dates = Array.from(new Set(allPoints.map((p) => p.ymd))).sort();
    const valsForBounds = allPoints.map((p) => p.value);
    if (breakeven !== null) valsForBounds.push(breakeven);
    const minValRaw = Math.min(...valsForBounds);
    const maxValRaw = Math.max(...valsForBounds);
    const span = Math.max(20, maxValRaw - minValRaw);
    const yMin = Math.max(0, Math.floor((minValRaw - span * 0.14) / 10) * 10);
    const yMax = Math.ceil((maxValRaw + span * 0.14) / 10) * 10;

    const xOf = (ymd) => (dates.length === 1 ? pad.left + plotW / 2 : pad.left + (dates.indexOf(ymd) / (dates.length - 1)) * plotW);
    const yOf = (val) => (yMax === yMin ? pad.top + plotH / 2 : pad.top + (1 - (val - yMin) / (yMax - yMin)) * plotH);

    const cs = getComputedStyle(document.documentElement);
    const gridColor = cs.getPropertyValue("--chart-grid").trim() || "rgba(15,23,42,0.08)";
    const axisColor = cs.getPropertyValue("--chart-axis").trim() || "#64748b";
    const crossColor = cs.getPropertyValue("--chart-crosshair").trim() || "#94a3b8";
    const dotStroke = cs.getPropertyValue("--chart-dot-stroke").trim() || "#ffffff";
    const breakColor = cs.getPropertyValue("--chart-breakeven").trim() || "#dc2626";

    let gridSvg = "";
    for (let i = 0; i <= 4; i++) {
      const v = yMin + ((yMax - yMin) * i) / 4;
      const y = yOf(v);
      gridSvg += `
        <line x1="${pad.left}" y1="${y}" x2="${W - pad.right}" y2="${y}" stroke="${gridColor}" stroke-width="1" />
        <text x="${pad.left - 8}" y="${y + 4}" text-anchor="end" fill="${axisColor}" font-size="10.5" font-family="var(--font-mono)">¥${Math.round(v)}</text>
      `;
    }

    const step = Math.max(1, Math.ceil(dates.length / 5));
    let xSvg = "";
    dates.forEach((d, idx) => {
      if (idx === 0 || idx === dates.length - 1 || idx % step === 0) {
        xSvg += `<text x="${xOf(d)}" y="${H - 8}" text-anchor="middle" fill="${axisColor}" font-size="10.5" font-family="var(--font-mono)">${d.slice(5)}</text>`;
      }
    });

    let breakevenSvg = "";
    if (breakeven !== null) {
      const by = yOf(breakeven);
      breakevenSvg = `
        <line x1="${pad.left}" y1="${by}" x2="${W - pad.right}" y2="${by}" stroke="${breakColor}" stroke-width="1.5" stroke-dasharray="6 4" />
        <text x="${W - pad.right - 2}" y="${Math.max(pad.top + 10, by - 4)}" text-anchor="end" fill="${breakColor}" font-size="10.5" font-weight="600" font-family="var(--font-mono)">保本线 ¥${breakeven}</text>
      `;
    }

    // 为第一条安全主曲线生成柔和面积渐变底色
    const entries = Object.entries(seriesMap);
    const primaryEntry = entries.find(([code, pts]) => pts.length > 1 && merchantMeta(code).risk_level !== "danger")
      || entries.find(([, pts]) => pts.length > 1);
    let defsSvg = "";
    let areaSvg = "";
    if (primaryEntry) {
      const [pCode, pPts] = primaryEntry;
      const pm = merchantMeta(pCode);
      const dLine = pPts.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.ymd).toFixed(1)},${yOf(p.value).toFixed(1)}`).join(" ");
      const baseY = pad.top + plotH;
      const areaPath = `${dLine} L${xOf(pPts[pPts.length - 1].ymd).toFixed(1)},${baseY} L${xOf(pPts[0].ymd).toFixed(1)},${baseY} Z`;
      defsSvg = `
        <defs>
          <linearGradient id="chartPrimaryArea" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${pm.color}" stop-opacity="0.22"></stop>
            <stop offset="100%" stop-color="${pm.color}" stop-opacity="0.01"></stop>
          </linearGradient>
        </defs>
      `;
      areaSvg = `<path d="${areaPath}" fill="url(#chartPrimaryArea)" />`;
    }

    let seriesSvg = "";
    for (const [code, pts] of entries) {
      const m = merchantMeta(code);
      const isDanger = m.risk_level === "danger";
      if (pts.length > 1) {
        const dPath = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.ymd).toFixed(1)},${yOf(p.value).toFixed(1)}`).join(" ");
        const dash = isDanger ? ' stroke-dasharray="5 4"' : "";
        seriesSvg += `<path d="${dPath}" fill="none" stroke="${m.color}" stroke-width="2.1"${dash} stroke-linejoin="round" stroke-linecap="round" />`;
      }
      for (const p of pts) {
        seriesSvg += `<circle cx="${xOf(p.ymd).toFixed(1)}" cy="${yOf(p.value).toFixed(1)}" r="${pts.length === 1 ? 4 : 2.6}" fill="${m.color}" stroke="${dotStroke}" stroke-width="1.4" />`;
      }
    }

    wrapEl.innerHTML = `
      <svg id="priceChartSvg" viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">
        ${defsSvg}
        ${gridSvg}
        ${xSvg}
        ${areaSvg}
        ${breakevenSvg}
        ${seriesSvg}
        <line id="chartCrosshair" x1="0" y1="${pad.top}" x2="0" y2="${H - pad.bottom}" stroke="${crossColor}" stroke-width="1" stroke-dasharray="3 3" opacity="0" />
        <rect id="chartOverlay" x="${pad.left}" y="${pad.top}" width="${plotW}" height="${plotH}" fill="transparent" style="cursor:crosshair;" />
      </svg>
    `;

    const svg = el("priceChartSvg");
    const overlay = el("chartOverlay");
    const crosshair = el("chartCrosshair");
    const chartBox = el("chartBox");

    overlay.addEventListener("mousemove", (evt) => {
      const rect = svg.getBoundingClientRect();
      const relX = ((evt.clientX - rect.left) / rect.width) * W;
      let bestDate = dates[0];
      let bestDist = Infinity;
      for (const d of dates) {
        const dist = Math.abs(xOf(d) - relX);
        if (dist < bestDist) {
          bestDist = dist;
          bestDate = d;
        }
      }
      const cx = xOf(bestDate);
      crosshair.setAttribute("x1", cx);
      crosshair.setAttribute("x2", cx);
      crosshair.setAttribute("opacity", "1");

      const lines = [`<div class="mono" style="font-weight:600;margin-bottom:2px;">${bestDate}</div>`];
      for (const [code, pts] of Object.entries(seriesMap)) {
        const p = pts.find((it) => it.ymd === bestDate);
        if (!p) continue;
        const m = merchantMeta(code);
        const dTag = m.risk_level === "danger" ? " [高危]" : "";
        lines.push(`<div><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${m.color};margin-right:5px;"></span>${escapeHtml(m.short)}${dTag}：<strong class="mono">${fmtMoney(p.value)}</strong></div>`);
      }
      tooltip.innerHTML = lines.join("");
      tooltip.classList.remove("hidden");

      const boxRect = chartBox.getBoundingClientRect();
      let left = evt.clientX - boxRect.left + 12;
      if (left + 160 > boxRect.width) left = Math.max(8, left - 180);
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${Math.max(8, evt.clientY - boxRect.top - 10)}px`;
    });

    overlay.addEventListener("mouseleave", () => {
      crosshair.setAttribute("opacity", "0");
      tooltip.classList.add("hidden");
    });
  }

  /* ── 采集弹窗 ── */
  function openCollectModal() {
    el("collectPlatform").value = state.platform || "ALL";
    el("collectProgress").classList.add("hidden");
    el("collectModal").classList.remove("hidden");
  }

  function closeCollectModal() {
    el("collectModal").classList.add("hidden");
  }

  function showCollectProgress(msg) {
    const p = el("collectProgress");
    p.textContent = msg;
    p.classList.remove("hidden");
  }

  async function handleKeywordCollect() {
    if (state.mode !== "online") return;
    const kw = el("collectKeyword").value.trim();
    if (!kw) {
      showCollectProgress("请先输入游戏关键词。");
      return;
    }
    const plat = el("collectPlatform").value;
    el("collectBtn").disabled = true;
    el("collectHotBtn").disabled = true;
    showCollectProgress(`正在搜采「${kw}」(${plat})…`);
    try {
      const res = await fetch("/api/collect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ keyword: kw, platform: plat, limit: 8 }),
      });
      const data = await res.json();
      if (!res.ok) {
        showCollectProgress(data.detail || "采集失败");
        return;
      }
      showCollectProgress(`完成：发现 ${data.items_found} 条，入库 ${data.items_saved} 条，快照已更新。`);
      await refreshStats();
      await refreshGames();
    } catch (err) {
      showCollectProgress(`请求异常：${err.message}`);
    } finally {
      el("collectBtn").disabled = false;
      el("collectHotBtn").disabled = false;
    }
  }

  async function handleHotCollect() {
    if (state.mode !== "online") return;
    const plat = el("collectPlatform").value;
    el("collectBtn").disabled = true;
    el("collectHotBtn").disabled = true;
    showCollectProgress(`正在同步 ${plat} 热销榜（约需 30~60 秒）…`);
    try {
      const res = await fetch("/api/collect/hot", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ platform: plat, pages: 4, detail_top: 18 }),
      });
      const data = await res.json();
      if (!res.ok) {
        showCollectProgress(data.detail || "同步失败");
        return;
      }
      showCollectProgress(`同步完成：发现 ${data.items_found} 条，入库 ${data.items_saved} 条，补拉详情 ${data.detail_fetched} 条。`);
      await refreshStats();
      await refreshGames();
    } catch (err) {
      showCollectProgress(`请求异常：${err.message}`);
    } finally {
      el("collectBtn").disabled = false;
      el("collectHotBtn").disabled = false;
    }
  }

  async function handleDealActionClick(e) {
    const detailBtn = e.target.closest("[data-deal-detail]");
    if (detailBtn) {
      openDetail(Number(detailBtn.dataset.dealDetail));
      return;
    }
    const buyBtn = e.target.closest("[data-deal-buy]");
    if (buyBtn) {
      const dealId = Number(buyBtn.dataset.dealBuy);
      const item = (state.dealsData.items || []).find((x) => Number(x.id) === dealId);
      if (!item) return;
      if (item.game_id) {
        openDetail(item.game_id, {
          buy_price: item.deal_price,
          buy_channel: `小黑盒好价${item.section ? "/" + item.section : ""}`,
        });
      } else {
        await createPosition({
          game_id: null,
          game_name: item.raw_name,
          platform: item.platform,
          buy_price: item.deal_price,
          buy_date: todayYmd(),
          buy_channel: `小黑盒好价${item.section ? "/" + item.section : ""}`,
          target_days: 7,
          ship_cost: 8,
        });
        switchTab("positions");
      }
    }
  }

  /* ── 事件绑定 ── */
  function bindEvents() {
    el("brandHome").addEventListener("click", () => window.scrollTo({ top: 0, behavior: "smooth" }));
    el("brandHome").addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    });

    const themeBtn = el("themeToggleBtn");
    if (themeBtn) themeBtn.addEventListener("click", toggleTheme);

    if (window.matchMedia) {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      const onSchemeChange = (ev) => {
        try {
          if (!localStorage.getItem(THEME_KEY)) {
            applyTheme(ev.matches ? "dark" : "light", false);
          }
        } catch {
          // ignore
        }
      };
      if (mq.addEventListener) mq.addEventListener("change", onSchemeChange);
    }

    el("mainNav").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-tab]");
      if (btn) switchTab(btn.dataset.tab);
    });

    let searchTimer = null;
    const searchInput = el("searchInput");
    const searchClear = el("searchClear");
    searchInput.addEventListener("input", () => {
      state.q = searchInput.value;
      searchClear.classList.toggle("hidden", !state.q);
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        syncUrlParams();
        if (state.activeTab !== "market") switchTab("market");
        refreshGames();
      }, 160);
    });
    searchClear.addEventListener("click", () => {
      searchInput.value = "";
      state.q = "";
      searchClear.classList.add("hidden");
      syncUrlParams();
      refreshGames();
      searchInput.focus();
    });

    el("platformTabs").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-platform]");
      if (!btn) return;
      state.platform = btn.dataset.platform;
      el("platformTabs").querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      syncUrlParams();
      refreshGames();
    });

    el("merchantStrip").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-merchant]");
      if (!btn) return;
      const code = btn.dataset.merchant;
      state.merchant = state.merchant === code && code !== "" ? "" : code;
      renderMerchantStrip();
      refreshGames();
    });

    el("onlyMatchedChk").addEventListener("change", (e) => {
      state.onlyMatched = e.target.checked;
      refreshGames();
    });

    el("priceModeSwitch").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-pmode]");
      if (!btn) return;
      state.priceMode = btn.dataset.pmode;
      el("priceModeSwitch").querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderContent();
    });

    el("presetBar").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-preset]");
      if (!btn) return;
      state.preset = btn.dataset.preset;
      el("presetBar").querySelectorAll(".preset-chip").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.preset === "hardcore") state.sort = "hardcore";
      else if (state.preset === "stable") state.sort = "stable";
      else if (state.preset === "volatile") state.sort = "volatile";
      else state.sort = "max_recycle";
      el("sortSelect").value = state.sort;
      refreshGames();
    });

    el("sortSelect").addEventListener("change", (e) => {
      state.sort = e.target.value;
      refreshGames();
    });

    el("viewSwitch").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-view]");
      if (!btn) return;
      state.view = btn.dataset.view;
      el("viewSwitch").querySelectorAll(".view-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderContent();
    });

    el("gridView").addEventListener("click", (e) => {
      const card = e.target.closest("[data-game-id]");
      if (card) openDetail(Number(card.dataset.gameId));
    });

    el("gamesTbody").addEventListener("click", (e) => {
      const row = e.target.closest("[data-game-id]");
      if (row) openDetail(Number(row.dataset.gameId));
    });

    el("loadMoreBtn").addEventListener("click", () => {
      state.visibleCount += PAGE_SIZE;
      renderContent();
    });

    // 今日好价事件
    el("dealDateSelect").addEventListener("change", (e) => {
      state.dealDate = e.target.value;
      state.dealSection = "";
      loadDeals();
    });
    el("dealPlatformTabs").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-dplat]");
      if (!btn) return;
      state.dealPlatform = btn.dataset.dplat;
      el("dealPlatformTabs").querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      loadDeals();
    });
    el("dealSectionSelect").addEventListener("change", (e) => {
      state.dealSection = e.target.value;
      loadDeals();
    });
    el("dealOnlyProfitChk").addEventListener("change", (e) => {
      state.dealOnlyProfit = e.target.checked;
      loadDeals();
    });
    el("dealOnlyMatchedChk").addEventListener("change", (e) => {
      state.dealOnlyMatched = e.target.checked;
      loadDeals();
    });
    el("dealHideCodeChk").addEventListener("change", (e) => {
      state.dealHideCode = e.target.checked;
      loadDeals();
    });
    el("syncDealsBtn").addEventListener("click", handleSyncDeals);
    el("dealsTbody").addEventListener("click", handleDealActionClick);
    const dealsFeaturedEl = el("dealsFeatured");
    if (dealsFeaturedEl) dealsFeaturedEl.addEventListener("click", handleDealActionClick);

    // 我的持仓事件
    el("posRefreshBtn").addEventListener("click", () => loadPositions());
    el("posGrid").addEventListener("click", async (e) => {
      const gotoBtn = e.target.closest("[data-goto-tab]");
      if (gotoBtn) {
        switchTab(gotoBtn.dataset.gotoTab);
        return;
      }
      const detailBtn = e.target.closest("[data-pos-detail]");
      if (detailBtn) {
        openDetail(Number(detailBtn.dataset.posDetail));
        return;
      }
      const sellBtn = e.target.closest("[data-pos-sell]");
      if (sellBtn) {
        const posId = Number(sellBtn.dataset.posSell);
        const defPrice = sellBtn.dataset.defaultPrice || "";
        const defShop = sellBtn.dataset.defaultShop || "";
        const input = prompt("请输入实际卖出价格（元）：", defPrice);
        if (input === null) return;
        const price = Number(input);
        if (!Number.isFinite(price) || price < 0) return;
        const shop = prompt("卖出商家/渠道（可留空）：", defShop) ?? defShop;
        await markPositionSold(posId, price, shop.trim());
        return;
      }
      const delBtn = e.target.closest("[data-pos-del]");
      if (delBtn) {
        if (confirm("确认删除这条持仓记录？")) {
          await removePosition(Number(delBtn.dataset.posDel));
        }
      }
    });

    // 抽屉 & 弹窗
    el("modalClose").addEventListener("click", closeDetail);
    el("detailModal").addEventListener("click", (e) => {
      if (e.target === el("detailModal")) closeDetail();
    });
    el("openCollectBtn").addEventListener("click", openCollectModal);
    el("collectModalClose").addEventListener("click", closeCollectModal);
    el("collectModal").addEventListener("click", (e) => {
      if (e.target === el("collectModal")) closeCollectModal();
    });
    el("collectBtn").addEventListener("click", handleKeywordCollect);
    el("collectHotBtn").addEventListener("click", handleHotCollect);

    // 图片加载失败统一替换为柔和玻璃占位块（无内联 JS）
    document.addEventListener("error", (e) => {
      const img = e.target;
      if (!img || img.tagName !== "IMG" || !img.dataset.fbPlat) return;
      const fb = document.createElement("div");
      fb.className = `cover-fallback ${img.dataset.fbClass || ""}`;
      const plat = escapeHtml(img.dataset.fbPlat || "卡");
      const text = img.dataset.fbText ? `<span class="cover-fallback-chars">${escapeHtml(img.dataset.fbText)}</span>` : "";
      fb.innerHTML = `<span class="cover-fallback-plat">${plat}</span>${text}`;
      img.replaceWith(fb);
    }, true);

    // 真指针设备：液态玻璃卡片局部镜面微折射高光（不写入 :root，避免整页重排）
    const canHoverFine = window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
    if (canHoverFine) {
      let activeCard = null;
      document.addEventListener("pointermove", (e) => {
        const card = e.target.closest ? e.target.closest(".game-card, .deal-focus-card") : null;
        if (activeCard && activeCard !== card) {
          activeCard.style.removeProperty("--mx");
          activeCard.style.removeProperty("--my");
        }
        activeCard = card;
        if (!card) return;
        const rect = card.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;
        const x = ((e.clientX - rect.left) / rect.width) * 100;
        const y = ((e.clientY - rect.top) / rect.height) * 100;
        card.style.setProperty("--mx", `${x.toFixed(1)}%`);
        card.style.setProperty("--my", `${y.toFixed(1)}%`);
      }, { passive: true });
      document.addEventListener("pointerleave", () => {
        if (activeCard) {
          activeCard.style.removeProperty("--mx");
          activeCard.style.removeProperty("--my");
          activeCard = null;
        }
      });
    }

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (!el("collectModal").classList.contains("hidden")) closeCollectModal();
        else if (!el("detailModal").classList.contains("hidden")) closeDetail();
      }
    });
  }

  applyTheme(getTheme(), false);
  readUrlParams();
  if (state.q) {
    el("searchInput").value = state.q;
    el("searchClear").classList.remove("hidden");
  }
  if (state.platform) {
    el("platformTabs").querySelectorAll(".seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.platform === state.platform);
    });
  }
  bindEvents();
  if (state.activeTab !== "market") {
    switchTab(state.activeTab, true);
  }
  detectAndLoad();
})();

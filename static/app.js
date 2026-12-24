/* Friday — Mobile-First AI Market Companion Client (India NSE & US NYSE/NASDAQ) */
(() => {
  "use strict";

  const MARKET_UI = {
    IN: {
      code: "IN",
      currency: "₹",
      locale: "en-IN",
      tz: "Asia/Kolkata",
      tzAbbr: "IST",
      indexLabel: "NIFTY",
      broker: "Groww",
      charges: "Groww/NSE taxes",
      basket: "RELIANCE, HDFCBANK, ICICIBANK, TCS, INFY, SBIN",
      searchPlaceholder: "Search all 2,600+ NSE stocks (e.g. TRENT, BEL)…",
      presets: [
        { label: "Nifty Core", symbols: "RELIANCE, HDFCBANK, ICICIBANK, TCS, INFY, SBIN" },
        { label: "Banks", symbols: "HDFCBANK, ICICIBANK, SBIN, AXISBANK, KOTAKBANK" },
        { label: "IT", symbols: "TCS, INFY, HCLTECH, WIPRO, TECHM" },
        { label: "Cyclicals", symbols: "TATASTEEL, HINDALCO, JSWSTEEL, ONGC, NTPC" },
      ],
    },
    US: {
      code: "US",
      currency: "$",
      locale: "en-US",
      tz: "America/New_York",
      tzAbbr: "ET",
      indexLabel: "S&P 500",
      broker: "US Broker",
      charges: "SEC/TAF + slippage",
      basket: "NVDA, AAPL, MSFT, AMZN, META, TSLA",
      searchPlaceholder: "Search any US ticker (e.g. NVDA, PLTR, AMD)…",
      presets: [
        { label: "Mag 6", symbols: "NVDA, AAPL, MSFT, AMZN, META, TSLA" },
        { label: "Semis", symbols: "NVDA, AMD, AVGO, TSM, QCOM, MU" },
        { label: "Finance", symbols: "JPM, BAC, GS, V, MA, MS" },
        { label: "Growth", symbols: "PLTR, COIN, NFLX, CRM, UBER, SNOW" },
      ],
    },
  };

  const state = {
    market: localStorage.getItem("friday_market") === "US" ? "US" : "IN",
    activeTab: "now",
    nowFilter: "ALL",
    scanData: null,
    rules: null,
    cases: [],
    toastSignal: null,
    toastTimer: null,
    replay: { data: null, idx: 0, playing: false, timer: null },
    radarTimer: null,
    soundEnabled: true,
    pushEnabled: true,
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));
  const mcfg = (mkt = state.market) => MARKET_UI[mkt === "US" ? "US" : "IN"];

  const fmtMoney = (val, signed = false, mkt = state.market) => {
    const c = mcfg(mkt);
    const n = Number(val || 0);
    const abs = Math.abs(n).toLocaleString(c.locale, {
      maximumFractionDigits: 2,
      minimumFractionDigits: n % 1 === 0 ? 0 : 2,
    });
    if (signed) return (n > 0 ? `+${c.currency}` : n < 0 ? `-${c.currency}` : c.currency) + abs;
    return (n < 0 ? `-${c.currency}` : c.currency) + abs;
  };

  const fmtPx = (val, mkt = state.market) => `${mcfg(mkt).currency}${Number(val || 0).toFixed(2)}`;
  const fmtPct = (val) => `${Number(val || 0) >= 0 ? "+" : ""}${Number(val || 0).toFixed(2)}%`;
  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    if (!res.ok) throw new Error((await res.text().catch(() => res.statusText)) || `HTTP ${res.status}`);
    return res.json();
  }

  function playPing(urgent = false) {
    if (!state.soundEnabled) return;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(urgent ? 880 : 660, ctx.currentTime);
      gain.gain.setValueAtTime(0.06, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.18);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.2);
    } catch (_) {}
  }

  function showToast(signal, customTitle = null, customSummary = null) {
    state.toastSignal = signal;
    const mkt = signal?.market || state.market;
    const el = $("#toast-banner");
    const badge = $("#toast-badge");
    const action = (signal?.action || "INFO").toUpperCase();
    badge.textContent = action.replace("_", " ");
    badge.className = "verdict-pill " + (action === "BUY" ? "buy" : action === "SHORT" || action === "EXIT" ? "short" : "neutral");
    $("#toast-title").textContent = customTitle || `${signal.symbol} @ ${fmtPx(signal.entry, mkt)}`;
    $("#toast-summary").textContent = customSummary || `${signal.case_label} • ${signal.conviction}% • ${signal.horizon_label}`;
    el.classList.remove("hidden");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.add("hidden"), 6500);
    playPing(action === "EXIT");

    if (state.pushEnabled && "Notification" in window && Notification.permission === "granted") {
      try {
        const n = new Notification(`Friday (${mkt}): ${action} ${signal.symbol}`, {
          body: `${signal.case_label} • ${signal.conviction}% conviction • Tap for why`,
        });
        n.onclick = () => { window.focus(); openWhySheet(signal); };
      } catch (_) {}
    }
  }

  // ---------- Live Market Clock (IST or ET) ----------
  function updateClock() {
    const c = mcfg();
    const now = new Date();
    const tStr = now.toLocaleTimeString("en-US", {
      timeZone: c.tz, hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
    $("#ist-clock").textContent = `${tStr} ${c.tzAbbr}`;
  }

  function startClock() {
    updateClock();
    setInterval(updateClock, 1000);
  }

  // ---------- Market Switcher (IN <-> US) ----------
  function applyMarketChrome() {
    const c = mcfg();
    const isUS = state.market === "US";
    $("#mkt-in").classList.toggle("active", !isUS);
    $("#mkt-us").classList.toggle("active", isUS);
    $("#tape-index-label").textContent = c.indexLabel;
    $("#radar-search").placeholder = c.searchPlaceholder;
    $("#bt-symbols").value = c.basket;
    $("#bt-symbols").placeholder = isUS ? "e.g. NVDA, AAPL, PLTR" : "e.g. RELIANCE, TCS, TATASTEEL";
    $("#rp-symbols").value = c.basket;
    if ($("#news-source-lbl")) $("#news-source-lbl").textContent = isUS ? "Google News US" : "Google News India";
    if ($("#val-fee-subtitle")) $("#val-fee-subtitle").textContent = isUS ? "Real US candles + SEC/TAF fees" : "Real NSE candles + Groww taxes";
    if ($("#bt-symbols-lbl")) $("#bt-symbols-lbl").textContent = isUS ? "Stock Basket (comma-separated US tickers)" : "Stock Basket (comma-separated NSE symbols)";
    if ($("#rp-title")) $("#rp-title").textContent = isUS ? "9:30 → 4:00 ET Time-Machine" : "9:16 → 3:30 IST Time-Machine";
    if ($("#paper-fee-lbl")) $("#paper-fee-lbl").textContent = isUS ? "Net of SEC/TAF + slippage" : "Net of Groww/NSE charges";

    const presetsWrap = $("#bt-presets");
    presetsWrap.innerHTML = c.presets
      .map((p) => `<button class="chip-btn" data-basket="${esc(p.symbols)}">${esc(p.label)}</button>`)
      .join("");
    presetsWrap.querySelectorAll(".chip-btn").forEach((btn) =>
      btn.addEventListener("click", () => ($("#bt-symbols").value = btn.dataset.basket))
    );
    updateClock();
  }

  function switchMarket(nextMkt) {
    const target = nextMkt === "US" ? "US" : "IN";
    if (target === state.market) return;
    stopReplay();
    state.market = target;
    localStorage.setItem("friday_market", target);
    state.scanData = null;
    state.replay.data = null;
    // Immediately clear stale previous-market numbers so user never sees INR/NIFTY under US/S&P 500
    $("#tape-nifty").textContent = "--";
    $("#tape-nifty-chg").textContent = "--";
    $("#tape-nifty-chg").className = "mono tape-chg";
    $("#tape-vix").textContent = "--";
    $("#regime-chip").textContent = "Loading…";
    $("#regime-chip").className = "regime-chip";
    $("#banner-phase").textContent = `LOADING ${target} MARKET`;
    $("#banner-detail").textContent = `Fetching real ${target === "US" ? "NYSE/NASDAQ" : "NSE"} session data…`;
    $("#banner-bar-time").textContent = `Data source: Yahoo ${target} (real historical/delayed)`;
    $("#now-movers").innerHTML = "";
    $("#now-news").innerHTML = "";
    $("#bt-results").classList.add("hidden");
    $("#rp-stage").classList.add("hidden");
    $("#rp-date").innerHTML = `<option value="">Latest real session</option>`;
    $("#radar-results").innerHTML = "";
    $("#radar-search").value = "";
    closeSheets();
    applyMarketChrome();
    loadStatus();
    runScan(false);
    if (state.activeTab === "radar") searchRadar("");
    if (state.activeTab === "paper") loadPaperTrades();
    if (state.activeTab === "validate") loadBacktestHistory();
  }

  // ---------- Theme & Layout ----------
  function initTheme() {
    const saved = localStorage.getItem("friday_theme") || "dark";
    document.documentElement.setAttribute("data-theme", saved);
    $("#btn-theme").addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("friday_theme", next);
    });
  }

  function applyLayoutIcon(layout) {
    const btn = $("#btn-layout");
    const icon = $("#layout-icon");
    if (!btn || !icon) return;
    if (layout === "desktop") {
      btn.title = "Switch to Mobile view";
      icon.innerHTML = `<rect x="5" y="2" width="14" height="20" rx="2" ry="2"></rect><line x1="12" y1="18" x2="12.01" y2="18"></line>`;
    } else {
      btn.title = "Switch to Laptop view";
      icon.innerHTML = `<rect x="2" y="3" width="20" height="14" rx="2" ry="2"></rect><line x1="2" y1="20" x2="22" y2="20"></line>`;
    }
  }

  function initLayout() {
    const stored = localStorage.getItem("friday_layout");
    const initial = stored === "mobile" || stored === "desktop"
      ? stored
      : (window.innerWidth <= 560 ? "mobile" : "desktop");
    document.documentElement.setAttribute("data-layout", initial);
    applyLayoutIcon(initial);
    const btn = $("#btn-layout");
    if (btn) {
      btn.addEventListener("click", () => {
        const next = document.documentElement.getAttribute("data-layout") === "desktop" ? "mobile" : "desktop";
        document.documentElement.setAttribute("data-layout", next);
        localStorage.setItem("friday_layout", next);
        applyLayoutIcon(next);
      });
    }
  }

  // ---------- Navigation ----------
  function switchTab(tab) {
    state.activeTab = tab;
    $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    if (tab === "paper") loadPaperTrades();
    if (tab === "rules") loadRules();
    if (tab === "radar" && !$("#radar-results").children.length) searchRadar("");
    if (tab === "validate") loadBacktestHistory();
  }

  // ---------- SVG Charts ----------
  function renderSignalChartSVG(sig) {
    const bars = sig.chart_bars || [];
    if (bars.length < 3) return `<div class="muted small">No candle history to plot.</div>`;
    const W = 440, H = 160, padL = 6, padR = 58, padT = 12, padB = 20;
    const refs = [sig.stop_loss, sig.entry, sig.target1].filter((v) => v && v > 0);
    const minP = Math.min(...bars.map((b) => b.l), ...refs) * 0.999;
    const maxP = Math.max(...bars.map((b) => b.h), ...refs) * 1.001;
    const span = Math.max(maxP - minP, 0.01);
    const xOf = (i) => padL + (i / Math.max(bars.length - 1, 1)) * (W - padL - padR);
    const yOf = (p) => padT + ((maxP - p) / span) * (H - padT - padB);
    const pricePath = bars.map((b, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(b.c).toFixed(1)}`).join(" ");
    const vwapPts = bars.map((b, i) => (b.vw ? `${xOf(i).toFixed(1)},${yOf(b.vw).toFixed(1)}` : null)).filter(Boolean);
    const vwapLine = vwapPts.length > 2 ? `<polyline fill="none" stroke="hsl(199,89%,56%)" stroke-width="1.3" stroke-dasharray="3,3" points="${vwapPts.join(" ")}" />` : "";
    const levelLine = (val, color, label) => {
      if (!val || val <= 0 || val < minP * 0.98 || val > maxP * 1.02) return "";
      const y = yOf(val).toFixed(1);
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="${color}" stroke-width="1" stroke-dasharray="4,3" opacity="0.85" />
        <rect x="${W - padR + 2}" y="${Number(y) - 7}" width="54" height="14" rx="3" fill="${color}" opacity="0.18" />
        <text x="${W - padR + 5}" y="${Number(y) + 3}" fill="${color}" font-family="JetBrains Mono, monospace" font-size="8.5" font-weight="600">${label}</text>`;
    };
    const areaClose = `${pricePath} L${xOf(bars.length - 1).toFixed(1)},${H - padB} L${padL},${H - padB} Z`;
    const strokeCol = sig.action === "SHORT" ? "hsl(350,82%,59%)" : sig.action === "BUY" ? "hsl(158,72%,44%)" : "hsl(215,16%,62%)";
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Price chart with levels">
      <path d="${areaClose}" fill="${strokeCol}" opacity="0.09" />${vwapLine}
      <path d="${pricePath}" fill="none" stroke="${strokeCol}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
      ${sig.action !== "NO_TRADE" ? levelLine(sig.target1, "hsl(158,72%,44%)", `T1 ${Number(sig.target1).toFixed(sig.market === "US" ? 1 : 0)}`) : ""}
      ${levelLine(sig.entry, "hsl(210,20%,85%)", `E ${Number(sig.entry).toFixed(sig.market === "US" ? 1 : 0)}`)}
      ${sig.action !== "NO_TRADE" ? levelLine(sig.stop_loss, "hsl(350,82%,59%)", `SL ${Number(sig.stop_loss).toFixed(sig.market === "US" ? 1 : 0)}`) : ""}
      <text x="${padL}" y="${H - 5}" fill="var(--text-3)" font-family="JetBrains Mono, monospace" font-size="9">${esc(bars[0].t)}</text>
      <text x="${W - padR}" y="${H - 5}" text-anchor="end" fill="var(--text-3)" font-family="JetBrains Mono, monospace" font-size="9">${esc(bars[bars.length - 1].t)}</text>
    </svg>`;
  }

  function renderEquityCurveSVG(curve, initialCap, mkt = state.market) {
    if (!curve || curve.length < 2) return `<div class="muted small">Not enough trades to plot equity curve.</div>`;
    const W = 440, H = 160, padL = 8, padR = 68, padT = 16, padB = 22;
    const vals = curve.map((p) => p.equity);
    const minV = Math.min(...vals, initialCap);
    const maxV = Math.max(...vals, initialCap);
    const span = Math.max(maxV - minV, 1);
    const xOf = (i) => padL + (i / (curve.length - 1)) * (W - padL - padR);
    const yOf = (v) => padT + ((maxV - v) / span) * (H - padT - padB);
    const path = curve.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(p.equity).toFixed(1)}`).join(" ");
    const baseY = yOf(initialCap), maxY = yOf(maxV), minY = yOf(minV);
    const col = vals[vals.length - 1] - initialCap >= 0 ? "hsl(158,72%,44%)" : "hsl(350,82%,59%)";
    const showBase = Math.abs(baseY - maxY) > 14 && Math.abs(baseY - minY) > 14;
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Net equity curve">
      <line x1="${padL}" y1="${baseY.toFixed(1)}" x2="${W - padR}" y2="${baseY.toFixed(1)}" stroke="var(--border-strong)" stroke-dasharray="4,3" />
      <path d="${path} L${xOf(curve.length - 1).toFixed(1)},${H - padB} L${padL},${H - padB} Z" fill="${col}" opacity="0.1" />
      <path d="${path}" fill="none" stroke="${col}" stroke-width="2.1" stroke-linejoin="round" />
      <text x="${W - padR + 5}" y="${(maxY + 4).toFixed(1)}" fill="var(--text-3)" font-family="JetBrains Mono, monospace" font-size="8.5">${fmtMoney(maxV, false, mkt)}</text>
      ${showBase ? `<text x="${W - padR + 5}" y="${(baseY + 3).toFixed(1)}" fill="var(--text-2)" font-family="JetBrains Mono, monospace" font-size="8.5">Base</text>` : ""}
      <text x="${W - padR + 5}" y="${(minY + 3).toFixed(1)}" fill="var(--text-3)" font-family="JetBrains Mono, monospace" font-size="8.5">${fmtMoney(minV, false, mkt)}</text>
      <text x="${padL}" y="${H - 5}" fill="var(--text-3)" font-family="JetBrains Mono, monospace" font-size="8.5">${esc(curve[0].t)}</text>
      <text x="${W - padR}" y="${H - 5}" text-anchor="end" fill="var(--text-3)" font-family="JetBrains Mono, monospace" font-size="8.5">${esc(curve[curve.length - 1].t)}</text>
    </svg>`;
  }

  // ---------- Signal Card ----------
  function renderSignalCard(sig) {
    const mkt = sig.market || state.market;
    const isSwing = sig.case_id === "PREMARKET_SWING";
    const pillClass = sig.action === "BUY" ? (isSwing ? "swing" : "buy") : sig.action === "SHORT" ? "short" : "neutral";
    const pillText = isSwing && sig.action === "BUY" ? "8 AM SWING" : sig.action.replace("_", " ");
    const grade = sig.safety?.grade || "B";
    const card = document.createElement("div");
    card.className = "sig-card";
    card.innerHTML = `
      <div class="sig-top">
        <div class="sig-identity">
          <div class="sig-sym-row">
            <span class="sig-sym">${esc(sig.symbol)}</span>
            <span class="verdict-pill ${pillClass}">${esc(pillText)}</span>
            <span class="grade-tag ${esc(grade)}">Safe ${esc(grade)}</span>
          </div>
          <div class="sig-case">${esc(sig.case_label)} • ${esc(sig.sector || mkt)} • ${esc(sig.bar_time || "")}</div>
        </div>
        <div class="conv-box">
          <div class="conv-val ${sig.action === "BUY" ? "pos" : sig.action === "SHORT" ? "neg" : ""}">${sig.conviction}%</div>
          <div class="conv-lbl">Conv.</div>
        </div>
      </div>
      <div class="sig-levels">
        <div class="lvl-item"><span class="lvl-lbl">Entry</span><span class="lvl-val">${fmtPx(sig.entry, mkt)}</span></div>
        <div class="lvl-item"><span class="lvl-lbl">Stop-Loss</span><span class="lvl-val neg">${fmtPx(sig.stop_loss, mkt)}</span></div>
        <div class="lvl-item"><span class="lvl-lbl">Target 1</span><span class="lvl-val pos">${fmtPx(sig.target1, mkt)}</span></div>
        <div class="lvl-item"><span class="lvl-lbl">Net R:R</span><span class="lvl-val">${sig.net_rr}x</span></div>
      </div>
      <div class="sig-reason">${esc((sig.reasons && sig.reasons[0]) || "")}</div>
      <div class="sig-foot">
        <span>Hold: <strong class="mono">${esc(sig.horizon_label)}</strong></span>
        <span>Qty ${sig.qty} • Fee ${fmtMoney(sig.est_charges, false, mkt)}</span>
      </div>
    `;
    card.addEventListener("click", () => openWhySheet(sig));
    return card;
  }

  // ---------- Sheets ----------
  function closeSheets() {
    $("#sheet-backdrop").classList.add("hidden");
    $("#why-sheet").classList.add("hidden");
    $("#notif-sheet").classList.add("hidden");
  }

  function openWhySheet(sig) {
    const mkt = sig.market || state.market;
    const brokerName = mcfg(mkt).broker;
    const isSwing = sig.case_id === "PREMARKET_SWING";
    const pillClass = sig.action === "BUY" ? (isSwing ? "swing" : "buy") : sig.action === "SHORT" ? "short" : "neutral";
    const safety = sig.safety || { grade: "—", score: 0, liquidity_label: "—", flags: [] };
    const metrics = sig.metrics || {};
    const newsTop = (sig.news && sig.news.top) || [];
    const newsHtml = newsTop.length
      ? `<div class="bullet-box info"><h4>Live News Catalysts (${esc(sig.news.label || "Neutral")})</h4><ul>${newsTop
          .map((n) => `<li><a href="${esc(n.link)}" target="_blank" rel="noopener" style="color:inherit;text-decoration:none">${esc(n.title)}</a> <span class="muted small">(${esc(n.sentiment)} • ${esc(n.source)})</span></li>`)
          .join("")}</ul></div>`
      : "";

    const body = $("#why-sheet-body");
    body.innerHTML = `
      <div class="why-header">
        <div>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <span class="why-sym">${esc(sig.symbol)}</span>
            <span class="verdict-pill ${pillClass}">${esc(sig.action.replace("_", " "))}</span>
            <span class="grade-tag ${esc(safety.grade)}">Safety ${esc(safety.grade)} (${safety.score}/100)</span>
          </div>
          <div class="muted small" style="margin-top:3px">${esc(sig.company_name || sig.symbol)} • ${esc(sig.case_label)} • ${esc(mkt)} ${esc(sig.product || "INTRADAY")}</div>
        </div>
        <button id="sheet-close-x" class="icon-btn" aria-label="Close">✕</button>
      </div>
      <div class="panel-card" style="padding:10px">${renderSignalChartSVG(sig)}</div>
      <div class="why-plan-grid">
        <div class="plan-cell"><span class="lvl-lbl">Entry</span><div class="lvl-val">${fmtPx(sig.entry, mkt)}</div></div>
        <div class="plan-cell"><span class="lvl-lbl">Stop-Loss</span><div class="lvl-val neg">${fmtPx(sig.stop_loss, mkt)}</div></div>
        <div class="plan-cell"><span class="lvl-lbl">Target 1</span><div class="lvl-val pos">${fmtPx(sig.target1, mkt)}</div></div>
        <div class="plan-cell"><span class="lvl-lbl">Auto Qty</span><div class="lvl-val">${sig.qty || 0} sh</div></div>
        <div class="plan-cell"><span class="lvl-lbl">Hold Window</span><div class="lvl-val" style="font-size:10.5px">${esc(sig.horizon_label || "—")}</div></div>
        <div class="plan-cell"><span class="lvl-lbl">Net R:R (fee)</span><div class="lvl-val">${sig.net_rr || 0}x (${fmtMoney(sig.est_charges || 0, false, mkt)})</div></div>
      </div>
      <div class="bullet-box"><h4>Why Friday Called ${esc(sig.action.replace("_", " "))} (${sig.conviction}% Conviction)</h4>
        <ul>${(sig.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul></div>
      <div class="bullet-box risk"><h4>What Invalidates This Call (Exit Triggers)</h4>
        <ul>${(sig.invalidators || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul></div>
      <div class="bullet-box info"><h4>Safety Gate & Live Metrics</h4>
        <ul>
          <li>Avg Daily Liquidity: <strong class="mono">${esc(safety.liquidity_label || safety.avg_turnover_cr || "—")}</strong> • Est. spread ${safety.est_spread_bps || "—"} bps</li>
          ${(safety.flags || []).map((f) => `<li>${esc(f)}</li>`).join("")}
          ${metrics.rvol_tod !== undefined ? `<li>ToD RVOL: <strong class="mono">${metrics.rvol_tod}x</strong> • RSI(14): <strong class="mono">${metrics.rsi14}</strong> • RS vs ${esc(mcfg(mkt).indexLabel)}: <strong class="mono">${metrics.rs_vs_nifty_30m ?? metrics.rs_vs_nifty_5d ?? 0}%</strong></li>` : ""}
        </ul></div>
      ${newsHtml}
      ${sig.action !== "NO_TRADE" ? `<div class="sheet-actions">
        <button id="btn-take-paper" class="primary-btn ${sig.action === "SHORT" ? "sell" : "buy"}">Paper Trade This</button>
        <button id="btn-take-broker" class="ghost-btn">Took in ${esc(brokerName)}</button>
      </div>` : `<button id="btn-sheet-done" class="ghost-btn full">Got It — Stay Patient</button>`}
    `;

    $("#sheet-backdrop").classList.remove("hidden");
    $("#notif-sheet").classList.add("hidden");
    $("#why-sheet").classList.remove("hidden");

    $("#sheet-close-x").addEventListener("click", closeSheets);
    const doneBtn = $("#btn-sheet-done");
    if (doneBtn) doneBtn.addEventListener("click", closeSheets);

    const logTrade = async (source) => {
      try {
        await api("/api/paper-trades", {
          method: "POST",
          body: JSON.stringify({
            market: mkt, symbol: sig.symbol, company_name: sig.company_name, sector: sig.sector,
            source, direction: sig.action === "SHORT" ? "SHORT" : "LONG", product: sig.product || "INTRADAY",
            case_id: sig.case_id, case_label: sig.case_label, horizon_label: sig.horizon_label,
            entry_price: sig.entry, stop_loss: sig.stop_loss, target1: sig.target1,
            target2: sig.target2 || sig.target1, qty: Math.max(1, sig.qty || 1),
            conviction: sig.conviction, hold_minutes: sig.hold_minutes || 45,
            hard_exit_ist: sig.hard_exit_ist || "15:10", why: sig,
          }),
        });
        closeSheets();
        showToast(sig, `Logged (${source}): ${sig.symbol}`, `Exit Guardian is watching stop-loss & hold window.`);
        loadStatus();
        if (state.activeTab === "paper") loadPaperTrades();
      } catch (e) { alert("Could not log trade: " + e.message); }
    };
    const pBtn = $("#btn-take-paper"), bBtn = $("#btn-take-broker");
    if (pBtn) pBtn.addEventListener("click", () => logTrade("PAPER"));
    if (bBtn) bBtn.addEventListener("click", () => logTrade(mkt === "US" ? "BROKER" : "GROWW"));
  }

  async function openNotifsSheet() {
    $("#sheet-backdrop").classList.remove("hidden");
    $("#why-sheet").classList.add("hidden");
    $("#notif-sheet").classList.remove("hidden");
    const list = $("#notif-list");
    list.innerHTML = `<div class="muted small">Loading ${state.market} alerts…</div>`;
    try {
      const data = await api(`/api/notifications?market=${state.market}`);
      const items = data.notifications || [];
      if (!items.length) {
        list.innerHTML = `<div class="empty-state"><strong>No ${state.market} alerts yet</strong>Run a scan or Session Replay to generate tap-to-explain alerts.</div>`;
        return;
      }
      list.innerHTML = "";
      items.forEach((n) => {
        const div = document.createElement("div");
        div.className = "sig-card";
        const cls = n.action === "BUY" ? "buy" : n.action === "SHORT" || n.action === "EXIT" ? "short" : "neutral";
        div.innerHTML = `
          <div class="sig-sym-row" style="margin-bottom:4px">
            <span class="verdict-pill ${cls}">${esc(n.action)}</span>
            <strong class="mono">${esc(n.symbol)}</strong>
            ${!n.is_read ? `<span class="grade-tag A">NEW</span>` : ""}
          </div>
          <div class="small">${esc(n.summary)}</div>
          <div class="muted small" style="margin-top:4px">${new Date(n.created_at).toLocaleString(mcfg().locale, { timeZone: mcfg().tz })} ${mcfg().tzAbbr} • Tap for why →</div>
        `;
        div.addEventListener("click", () => {
          api(`/api/notifications/read?notif_id=${n.id}`, { method: "POST" }).catch(() => {});
          openWhySheet(n.signal || n);
          loadStatus();
        });
        list.appendChild(div);
      });
    } catch (_) { list.innerHTML = `<div class="empty-state">Failed to load notifications.</div>`; }
  }

  // ---------- Status & Now ----------
  async function loadStatus() {
    const mkt = state.market;
    try {
      const d = await api(`/api/status?market=${mkt}`);
      if (mkt !== state.market) return;
      $("#session-phase").textContent = d.session.phase.replace("_", " ");
      $("#banner-phase").textContent = d.session.label.toUpperCase();
      $("#banner-detail").textContent = d.session.detail;
      $("#tape-index-label").textContent = d.indices.primary_label;
      $("#tape-nifty").textContent = d.indices.nifty ? d.indices.nifty.toLocaleString(mcfg().locale) : "--";
      const nchg = $("#tape-nifty-chg");
      nchg.textContent = fmtPct(d.indices.nifty_chg_pct);
      nchg.className = "mono tape-chg " + (d.indices.nifty_chg_pct >= 0 ? "pos" : "neg");
      $("#tape-vix").textContent = d.indices.vix ? d.indices.vix.toFixed(2) : "--";

      const rc = $("#regime-chip");
      rc.textContent = d.regime.label;
      rc.className = "regime-chip " + (d.regime.regime === "TRENDING_UP" ? "up" : d.regime.regime === "TRENDING_DOWN" ? "down" : d.regime.regime.includes("CHOP") || d.regime.regime.includes("VOL") ? "chop" : "");

      const badge = $("#notif-count");
      if (d.unread_notifications > 0) {
        badge.textContent = d.unread_notifications > 9 ? "9+" : String(d.unread_notifications);
        badge.classList.remove("hidden");
      } else badge.classList.add("hidden");

      const lock = $("#daily-lockout-banner");
      if (d.daily_lockout) {
        lock.textContent = `Daily Loss Limit Reached (${fmtMoney(d.realized_today, true)} / -${fmtMoney(d.max_daily_loss)}). Stop new entries today.`;
        lock.classList.remove("hidden");
      } else lock.classList.add("hidden");
    } catch (_) { $("#session-phase").textContent = "Offline"; }
  }

  function renderNowSignals() {
    const wrap = $("#now-signals");
    wrap.innerHTML = "";
    if (!state.scanData) return;
    let list = state.nowFilter === "ALL"
      ? [...(state.scanData.intraday_signals || []), ...(state.scanData.swing_signals || [])]
      : state.nowFilter === "INTRADAY" ? (state.scanData.intraday_signals || []) : (state.scanData.swing_signals || []);

    if (!list.length) {
      wrap.innerHTML = `<div class="empty-state"><strong>NO TRADE — Capital Protected</strong>
        ${esc(state.scanData.honesty_note || "")}
        <div class="small muted" style="margin-top:8px">Open <strong>Validate</strong> to backtest ${state.market} over 20 real trading days, or tap any mover below to inspect why it was skipped.</div></div>`;
      return;
    }
    list.forEach((sig) => wrap.appendChild(renderSignalCard(sig)));
  }

  async function runScan(notifyTop = false) {
    const mkt = state.market;
    $("#now-loading").classList.remove("hidden");
    $("#now-signals").innerHTML = "";
    try {
      const d = await api(`/api/scan?market=${mkt}&limit=18`);
      if (mkt !== state.market) return;
      state.scanData = d;
      $("#now-loading").classList.add("hidden");
      $("#banner-bar-time").textContent = `Scanned ${d.scanned_count} ${mkt} stocks • Latest bar: ${d.last_bar_label}`;
      renderNowSignals();

      const mv = $("#now-movers");
      mv.innerHTML = "";
      (d.movers || []).forEach((m) => {
        const chip = document.createElement("div");
        chip.className = "mover-chip";
        chip.innerHTML = `<div class="mover-sym">${esc(m.symbol)}</div><div class="mover-px">${fmtPx(m.price, mkt)}</div><div class="mover-chg ${m.chg_pct >= 0 ? "pos" : "neg"}">${fmtPct(m.chg_pct)}</div>`;
        chip.addEventListener("click", () => analyzeSymbol(m.symbol));
        mv.appendChild(chip);
      });

      const nw = $("#now-news");
      nw.innerHTML = "";
      (d.market_news || []).forEach((n) => {
        const a = document.createElement("a");
        a.className = "news-item"; a.href = n.link; a.target = "_blank"; a.rel = "noopener";
        const scls = n.sentiment === "POSITIVE" ? "pos" : n.sentiment === "NEGATIVE" ? "neg" : "muted";
        a.innerHTML = `<div class="news-title">${esc(n.title)}</div><div class="news-meta"><span class="${scls} mono" style="font-weight:700">${esc(n.sentiment)}</span><span>${esc(n.source)}</span><span>${esc(n.published_ist)}</span></div>`;
        nw.appendChild(a);
      });

      const topSig = d.intraday_signals[0] || d.swing_signals[0];
      if (notifyTop && topSig) showToast(topSig);
      loadStatus();
    } catch (e) {
      if (mkt !== state.market) return;
      $("#now-loading").classList.add("hidden");
      $("#now-signals").innerHTML = `<div class="empty-state"><strong>Scan paused</strong>${esc(e.message)}</div>`;
    }
  }

  // ---------- Radar ----------
  async function searchRadar(q) {
    const mkt = state.market;
    try {
      const d = await api(`/api/universe/search?market=${mkt}&q=${encodeURIComponent(q)}&limit=30`);
      if (mkt !== state.market) return;
      $("#radar-meta").textContent = mkt === "US"
        ? (q ? `Live NYSE/NASDAQ matches for "${q}"` : `Curated liquid US leaders • Type any ticker (e.g. PLTR, AMD, COIN) to search live`)
        : (q ? `Showing ${d.results.length} matches across ${d.total_listed.toLocaleString("en-IN")} NSE stocks` : `${d.total_listed.toLocaleString("en-IN")} NSE stocks loaded • Core watchlist below`);
      const wrap = $("#radar-results");
      wrap.innerHTML = "";
      d.results.forEach((u) => {
        const row = document.createElement("div");
        row.className = "radar-row";
        row.innerHTML = `<div><div class="radar-sym">${esc(u.symbol)}</div><div class="radar-name">${esc(u.name)}</div></div>
          <div style="text-align:right"><span class="grade-tag ${u.core ? "A" : ""}">${esc(u.sector)}</span><div class="muted small" style="margin-top:2px">Analyze →</div></div>`;
        row.addEventListener("click", () => analyzeSymbol(u.symbol));
        wrap.appendChild(row);
      });
    } catch (_) { $("#radar-meta").textContent = "Failed to search universe."; }
  }

  async function analyzeSymbol(sym) {
    const mkt = state.market;
    const body = $("#why-sheet-body");
    body.innerHTML = `<div class="empty-state"><strong>Analyzing ${esc(sym)} (${mkt})…</strong>Fetching real candles, Safety Gate, and live news catalysts.</div>`;
    $("#sheet-backdrop").classList.remove("hidden");
    $("#why-sheet").classList.remove("hidden");
    try {
      const d = await api(`/api/analyze/${encodeURIComponent(sym)}?market=${mkt}`);
      if (mkt !== state.market) return;
      openWhySheet(d.verdict);
    } catch (e) {
      if (mkt !== state.market) return;
      body.innerHTML = `<div class="empty-state"><strong>Analysis failed</strong>${esc(e.message)}</div>`;
    }
  }

  // ---------- Validate: Backtest & Replay ----------
  async function runBacktest() {
    const mkt = state.market;
    const mode = $("#bt-mode").value;
    const range_str = $("#bt-range").value;
    const symbols = $("#bt-symbols").value.split(",").map((s) => s.trim()).filter(Boolean);
    const min_conviction = Number($("#bt-conv").value || 60);
    const min_net_rr = Number($("#bt-rr").value || 1.1);
    $("#bt-loading").classList.remove("hidden");
    $("#bt-results").classList.add("hidden");
    $("#btn-run-backtest").disabled = true;

    try {
      const res = await api("/api/validate/backtest", {
        method: "POST",
        body: JSON.stringify({ market: mkt, mode, symbols, range_str, interval: "5m", min_conviction, min_net_rr }),
      });
      if (mkt !== state.market) return;
      $("#bt-loading").classList.add("hidden");
      $("#bt-results").classList.remove("hidden");
      const s = res.summary;
      $("#bt-note").textContent = `${res.data_note} Tested: ${res.symbols_tested.join(", ")}`;
      $("#bt-charges-badge").textContent = `Fees: ${fmtMoney(s.total_charges, false, mkt)}`;
      $("#bt-kpis").innerHTML = [
        { lbl: "Net P&L (after fee)", val: fmtMoney(s.net_pnl, true, mkt), cls: s.net_pnl >= 0 ? "pos" : "neg", sub: `Gross: ${fmtMoney(s.gross_pnl, true, mkt)}` },
        { lbl: "Win Rate", val: `${s.win_rate_pct}%`, cls: s.win_rate_pct >= 50 ? "pos" : "warn", sub: `${s.wins}W / ${s.losses}L (${s.total_trades} trades)` },
        { lbl: "Profit Factor", val: `${s.profit_factor}x`, cls: s.profit_factor >= 1.2 ? "pos" : s.profit_factor >= 1 ? "warn" : "neg", sub: `Expectancy: ${fmtMoney(s.expectancy_per_trade, true, mkt)}` },
        { lbl: "Max Drawdown", val: `-${fmtMoney(s.max_drawdown, false, mkt)}`, cls: "neg", sub: `-${s.max_drawdown_pct}% of capital` },
      ].map((k) => `<div class="kpi-tile"><div class="kpi-lbl">${k.lbl}</div><div class="kpi-val ${k.cls}">${k.val}</div><div class="kpi-sub">${esc(k.sub)}</div></div>`).join("");

      $("#bt-equity-chart").innerHTML = renderEquityCurveSVG(s.equity_curve, res.initial_capital, mkt);
      $("#bt-by-case").innerHTML = (s.by_case || []).length
        ? s.by_case.map((c) => `<div class="bd-row"><div><div class="bd-name">${esc(c.case_label)}</div><div class="bd-sub">${c.trades} trades • ${c.win_rate_pct}% win • Fee ${fmtMoney(c.charges, false, mkt)}</div></div><div class="mono ${c.net_pnl >= 0 ? "pos" : "neg"}" style="font-weight:700">${fmtMoney(c.net_pnl, true, mkt)}</div></div>`).join("")
        : `<div class="muted small">No trades triggered under current rules.</div>`;

      const tw = $("#bt-trades");
      tw.innerHTML = "";
      (res.trades || []).slice(0, 40).forEach((t) => {
        const div = document.createElement("div");
        div.className = "sig-card";
        div.innerHTML = `
          <div class="sig-top" style="margin-bottom:4px">
            <div><span class="sig-sym">${esc(t.symbol)}</span> <span class="verdict-pill ${t.direction === "LONG" ? "buy" : "short"}">${esc(t.action)}</span>
              <div class="sig-case">${esc(t.case_label)} • ${esc(t.entry_date)} ${esc(t.entry_time)} → ${esc(t.exit_time)}</div></div>
            <div class="conv-box"><div class="conv-val ${t.net_pnl > 0 ? "pos" : "neg"}">${fmtMoney(t.net_pnl, true, mkt)}</div><div class="conv-lbl">Fee ${fmtMoney(t.charges, false, mkt)}</div></div>
          </div>
          <div class="sig-foot"><span>${fmtPx(t.entry_price, mkt)} → ${fmtPx(t.exit_price, mkt)} (Qty ${t.qty})</span><span>${esc(t.exit_reason_code.replace("_", " "))}</span></div>`;
        div.addEventListener("click", () => openWhySheet(t.why));
        tw.appendChild(div);
      });
      loadBacktestHistory();
    } catch (e) {
      $("#bt-loading").classList.add("hidden");
      alert("Backtest failed: " + e.message);
    } finally { $("#btn-run-backtest").disabled = false; }
  }

  async function loadBacktestHistory() {
    const mkt = state.market;
    try {
      const d = await api(`/api/validate/history?market=${mkt}`);
      if (mkt !== state.market) return;
      const wrap = $("#bt-history");
      wrap.innerHTML = "";
      if (!d.runs?.length) {
        wrap.innerHTML = `<div class="muted small">Run your first ${mkt} backtest above to save validation history.</div>`;
        return;
      }
      d.runs.forEach((r) => {
        const s = r.summary;
        const row = document.createElement("div");
        row.className = "bd-row";
        row.innerHTML = `<div><div class="bd-name">${esc(r.name)}</div><div class="bd-sub">${s.total_trades} trades • ${s.win_rate_pct}% win • PF ${s.profit_factor}x</div></div>
          <div class="mono ${s.net_pnl >= 0 ? "pos" : "neg"}" style="font-weight:700">${fmtMoney(s.net_pnl, true, mkt)}</div>`;
        wrap.appendChild(row);
      });
    } catch (_) {}
  }

  function stopReplay() {
    state.replay.playing = false;
    clearInterval(state.replay.timer);
    $("#btn-rp-play").textContent = "▶ Play";
  }

  function renderReplayFrame(idx, fireToasts = false) {
    const rd = state.replay.data;
    if (!rd || !rd.frames?.length) return;
    const mkt = rd.market || state.market;
    idx = Math.max(0, Math.min(rd.frames.length - 1, idx));
    state.replay.idx = idx;
    $("#rp-scrubber").value = String(idx);
    const f = rd.frames[idx];
    $("#rp-date-label").textContent = `REAL ${mkt} DAY • ${f.date}`;
    $("#rp-clock").textContent = `${f.time} ${f.tz_abbr || mcfg(mkt).tzAbbr}`;
    $("#rp-nifty").innerHTML = `${esc(f.index_label || mcfg(mkt).indexLabel)} ${f.nifty.toLocaleString(mcfg(mkt).locale)} <span class="${f.nifty_chg_pct >= 0 ? "pos" : "neg"}">${fmtPct(f.nifty_chg_pct)}</span>`;
    $("#rp-regime").textContent = f.regime.label;
    $("#rp-prices").innerHTML = Object.entries(f.prices || {})
      .map(([sym, p]) => `<div class="rp-cell"><strong class="mono">${esc(sym)}</strong><div class="mono">${fmtPx(p.close, mkt)}</div><div class="mono ${p.chg_pct >= 0 ? "pos" : "neg"}">${fmtPct(p.chg_pct)}</div></div>`)
      .join("");

    const allEv = [];
    for (let i = 0; i <= idx; i++) (rd.frames[i].events || []).forEach((ev) => allEv.push(ev));
    $("#rp-event-count").textContent = `${allEv.length} alert${allEv.length === 1 ? "" : "s"}`;
    const evWrap = $("#rp-events");
    evWrap.innerHTML = "";
    if (!allEv.length) evWrap.innerHTML = `<div class="muted small">Scanning bars… no high-conviction trigger yet at ${f.time}.</div>`;
    else allEv.slice().reverse().forEach((ev) => evWrap.appendChild(renderSignalCard(ev)));
    if (fireToasts && f.events?.length) showToast(f.events[0], `[${f.time}] ${f.events[0].action} ${f.events[0].symbol}`);
  }

  async function loadReplay() {
    stopReplay();
    const mkt = state.market;
    const symbols = $("#rp-symbols").value.split(",").map((s) => s.trim()).filter(Boolean);
    const date_str = $("#rp-date").value || null;
    $("#btn-load-replay").disabled = true;
    $("#btn-load-replay").textContent = "Loading real bars…";
    try {
      const rd = await api("/api/validate/replay", { method: "POST", body: JSON.stringify({ market: mkt, symbols, date_str }) });
      if (mkt !== state.market) return;
      if (rd.error) throw new Error(rd.error);
      state.replay.data = rd;
      $("#rp-date").innerHTML = (rd.available_dates || []).slice().reverse().map((dt) => `<option value="${dt}" ${dt === rd.date ? "selected" : ""}>${dt}</option>`).join("");
      $("#rp-scrubber").max = String(Math.max(0, rd.frames.length - 1));
      $("#rp-stage").classList.remove("hidden");
      renderReplayFrame(0, false);
    } catch (e) { alert("Replay failed: " + e.message); }
    finally { $("#btn-load-replay").disabled = false; $("#btn-load-replay").textContent = "Load Real Session"; }
  }

  // ---------- Paper Trades ----------
  async function loadPaperTrades() {
    const mkt = state.market;
    try {
      const d = await api(`/api/paper-trades?market=${mkt}`);
      if (mkt !== state.market) return;
      const st = d.stats;
      $("#paper-kpis").innerHTML = `
        <div class="kpi-tile"><div class="kpi-lbl">Net P&L (${mkt})</div><div class="kpi-val ${st.total_net_pnl >= 0 ? "pos" : "neg"}">${fmtMoney(st.total_net_pnl, true, mkt)}</div><div class="kpi-sub">Open: ${fmtMoney(st.open_net_pnl, true, mkt)}</div></div>
        <div class="kpi-tile"><div class="kpi-lbl">Win Rate</div><div class="kpi-val">${st.win_rate_pct}%</div><div class="kpi-sub">${st.wins}W / ${st.losses}L • Fee ${fmtMoney(st.total_charges_closed, false, mkt)}</div></div>`;
      $("#paper-exit-alerts").innerHTML = (d.exit_alerts || []).map((a) => `<div class="alert-bar danger">EXIT ALERT: <strong>${esc(a.symbol)}</strong> — ${esc(a.reason)}</div>`).join("");

      const openWrap = $("#paper-open"), closedWrap = $("#paper-closed");
      openWrap.innerHTML = ""; closedWrap.innerHTML = "";
      const open = d.trades.filter((t) => t.status === "OPEN"), closed = d.trades.filter((t) => t.status === "CLOSED");

      if (!open.length) {
        openWrap.innerHTML = `<div class="empty-state"><strong>No open ${mkt} positions</strong>Tap any signal card and choose <em>Paper Trade This</em> to activate the live Exit Guardian.</div>`;
      } else {
        open.forEach((t) => {
          const g = t.guardian || { status: "HOLD", reason: "Monitoring…" };
          const gCls = g.status.startsWith("EXIT") ? "exit" : g.status === "TARGET_HIT" ? "hit" : g.status === "WATCH" ? "watch" : "";
          const div = document.createElement("div");
          div.className = "sig-card";
          div.innerHTML = `
            <div class="sig-top" style="margin-bottom:6px">
              <div><div class="sig-sym-row"><span class="sig-sym">${esc(t.symbol)}</span><span class="verdict-pill ${t.direction === "LONG" ? "buy" : "short"}">${esc(t.direction)}</span><span class="grade-tag">${esc(t.source)}</span></div>
                <div class="sig-case">${esc(t.case_label)} • Qty ${t.qty} • ${esc(t.horizon_label)}</div></div>
              <div class="conv-box"><div class="conv-val ${t.net_pnl >= 0 ? "pos" : "neg"}">${fmtMoney(t.net_pnl, true, mkt)}</div><div class="conv-lbl">LTP ${fmtPx(t.current_price, mkt)}</div></div>
            </div>
            <div class="sig-levels" style="grid-template-columns:repeat(3,1fr);margin-bottom:4px">
              <div class="lvl-item"><span class="lvl-lbl">Entry</span><span class="lvl-val">${fmtPx(t.entry_price, mkt)}</span></div>
              <div class="lvl-item"><span class="lvl-lbl">SL</span><span class="lvl-val neg">${fmtPx(t.stop_loss, mkt)}</span></div>
              <div class="lvl-item"><span class="lvl-lbl">Target</span><span class="lvl-val pos">${fmtPx(t.target1, mkt)}</span></div>
            </div>
            <div class="guardian-note ${gCls}">${esc(g.reason)}</div>
            <div class="trade-actions"><button class="primary-btn ${g.action === "EXIT" ? "sell" : ""}" data-close="${t.id}">Exit @ Market</button><button class="ghost-btn" data-why="${t.id}">View Why</button></div>`;
          div.querySelector(`[data-close="${t.id}"]`).addEventListener("click", async (e) => {
            e.stopPropagation();
            await api(`/api/paper-trades/${t.id}/close`, { method: "POST", body: JSON.stringify({ exit_reason: "Exited manually from Paper tracker" }) });
            loadPaperTrades(); loadStatus();
          });
          div.querySelector(`[data-why="${t.id}"]`).addEventListener("click", (e) => { e.stopPropagation(); openWhySheet(t.why); });
          openWrap.appendChild(div);
        });
      }

      if (!closed.length) closedWrap.innerHTML = `<div class="muted small">Closed ${mkt} trades appear here with net P&L after fees.</div>`;
      else {
        closed.forEach((t) => {
          const div = document.createElement("div");
          div.className = "sig-card";
          div.innerHTML = `<div class="sig-top" style="margin-bottom:4px">
            <div><span class="sig-sym">${esc(t.symbol)}</span> <span class="verdict-pill ${t.direction === "LONG" ? "buy" : "short"}">${esc(t.direction)}</span> <span class="grade-tag">${esc(t.source)}</span>
              <div class="sig-case">${esc(t.case_label)} • ${fmtPx(t.entry_price, mkt)} → ${fmtPx(t.exit_price, mkt)}</div></div>
            <div class="conv-box"><div class="conv-val ${t.net_pnl >= 0 ? "pos" : "neg"}">${fmtMoney(t.net_pnl, true, mkt)}</div><div class="conv-lbl">Fee ${fmtMoney(t.charges, false, mkt)}</div></div>
          </div><div class="sig-foot"><span>${esc(t.exit_reason || "Closed")}</span><button class="text-btn" data-del="${t.id}" style="color:var(--text-3)">Remove</button></div>`;
          div.querySelector(`[data-del="${t.id}"]`).addEventListener("click", async (e) => {
            e.stopPropagation();
            await api(`/api/paper-trades/${t.id}`, { method: "DELETE" });
            loadPaperTrades();
          });
          closedWrap.appendChild(div);
        });
      }
    } catch (_) { $("#paper-open").innerHTML = `<div class="empty-state">Could not load paper trades.</div>`; }
  }

  // ---------- Rules ----------
  async function loadRules() {
    try {
      const d = await api("/api/rules");
      state.rules = d.rules; state.cases = d.cases;
      state.soundEnabled = Boolean(d.rules.notify_sound); state.pushEnabled = Boolean(d.rules.notify_push);
      $("#r-capital").value = d.rules.capital_per_trade;
      $("#r-capital-us").value = d.rules.capital_per_trade_us ?? 5000;
      $("#r-maxloss").value = d.rules.max_loss_per_trade_pct;
      $("#r-dailyloss").value = d.rules.max_daily_loss_pct;
      $("#r-minrr").value = d.rules.min_net_rr;
      $("#r-minconv").value = d.rules.min_conviction;
      $("#r-notifyconv").value = d.rules.notify_min_conviction;
      $("#r-horizon").value = d.rules.horizon_mode;
      $("#r-long").checked = Boolean(d.rules.allow_long);
      $("#r-short").checked = Boolean(d.rules.allow_short);
      $("#r-push").checked = Boolean(d.rules.notify_push);
      $("#r-sound").checked = Boolean(d.rules.notify_sound);
      $("#rules-cases").innerHTML = d.cases.map((c) => `
        <div class="case-toggle-item"><div><div style="font-weight:600;font-size:13px">${esc(c.label)}</div>
          <div class="case-meta-line">${esc(c.horizon)} • ${esc(c.window)}</div><div class="case-desc">${esc(c.description)}</div></div>
          <input type="checkbox" class="switch case-switch" data-case-id="${esc(c.id)}" ${d.rules.enabled_cases[c.id] !== false ? "checked" : ""} /></div>`).join("");
    } catch (_) {}
  }

  async function saveRulesFromUI() {
    const enabled_cases = {};
    $$(".case-switch").forEach((el) => (enabled_cases[el.dataset.caseId] = el.checked));
    const res = await api("/api/rules", {
      method: "POST",
      body: JSON.stringify({
        capital_per_trade: Number($("#r-capital").value || 50000),
        capital_per_trade_us: Number($("#r-capital-us").value || 5000),
        max_loss_per_trade_pct: Number($("#r-maxloss").value || 1.0),
        max_daily_loss_pct: Number($("#r-dailyloss").value || 2.5),
        min_net_rr: Number($("#r-minrr").value || 1.1),
        min_conviction: Number($("#r-minconv").value || 60),
        notify_min_conviction: Number($("#r-notifyconv").value || 68),
        horizon_mode: $("#r-horizon").value,
        allow_long: $("#r-long").checked, allow_short: $("#r-short").checked,
        notify_push: $("#r-push").checked, notify_sound: $("#r-sound").checked,
        enabled_cases,
      }),
    });
    state.rules = res.rules;
    state.soundEnabled = Boolean(res.rules.notify_sound); state.pushEnabled = Boolean(res.rules.notify_push);
    const btn = $("#btn-save-rules"); btn.textContent = "Saved ✓";
    setTimeout(() => (btn.textContent = "Save Rules"), 1500);
    loadStatus();
  }

  // ---------- Init ----------
  function init() {
    initTheme();
    initLayout();
    startClock();
    applyMarketChrome();

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeSheets();
    });

    $("#mkt-in").addEventListener("click", () => switchMarket("IN"));
    $("#mkt-us").addEventListener("click", () => switchMarket("US"));

    $$(".nav-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));
    $("#btn-notifs").addEventListener("click", openNotifsSheet);
    $("#sheet-backdrop").addEventListener("click", closeSheets);
    $("#btn-mark-read").addEventListener("click", async () => {
      await api(`/api/notifications/read?market=${state.market}`, { method: "POST" });
      openNotifsSheet(); loadStatus();
    });
    $("#toast-banner").addEventListener("click", () => {
      $("#toast-banner").classList.add("hidden");
      if (state.toastSignal) openWhySheet(state.toastSignal);
    });
    $$("[data-now-filter]").forEach((btn) => btn.addEventListener("click", () => {
      $$("[data-now-filter]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active"); state.nowFilter = btn.dataset.nowFilter; renderNowSignals();
    }));
    $("#btn-rescan").addEventListener("click", () => runScan(true));
    $$("[data-val-view]").forEach((btn) => btn.addEventListener("click", () => {
      $$("[data-val-view]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const v = btn.dataset.valView;
      $("#val-backtest-panel").classList.toggle("hidden", v !== "backtest");
      $("#val-replay-panel").classList.toggle("hidden", v !== "replay");
    }));
    $("#bt-mode").addEventListener("change", () => {
      $("#bt-range").innerHTML = $("#bt-mode").value === "SWING"
        ? `<option value="6mo">Last 6 Months</option><option value="3mo">Last 3 Months</option><option value="1y">Last 1 Year</option>`
        : `<option value="20d">Last 20 Days</option><option value="10d">Last 10 Days</option><option value="30d">Last 30 Days</option>`;
    });
    $("#btn-run-backtest").addEventListener("click", runBacktest);
    $("#btn-load-replay").addEventListener("click", loadReplay);
    $("#rp-scrubber").addEventListener("input", (e) => { stopReplay(); renderReplayFrame(Number(e.target.value), false); });
    $("#btn-rp-play").addEventListener("click", () => {
      if (state.replay.playing) { stopReplay(); return; }
      if (!state.replay.data) return;
      state.replay.playing = true; $("#btn-rp-play").textContent = "❚❚ Pause";
      state.replay.timer = setInterval(() => {
        const next = state.replay.idx + 1;
        if (next >= state.replay.data.frames.length) { stopReplay(); return; }
        renderReplayFrame(next, true);
      }, Number($("#rp-speed").value || 850));
    });
    $("#btn-rp-step").addEventListener("click", () => { stopReplay(); renderReplayFrame(state.replay.idx + 1, true); });
    $("#btn-rp-reset").addEventListener("click", () => { stopReplay(); renderReplayFrame(0, false); });
    $("#radar-search").addEventListener("input", (e) => {
      clearTimeout(state.radarTimer);
      state.radarTimer = setTimeout(() => searchRadar(e.target.value), 220);
    });
    $("#btn-refresh-paper").addEventListener("click", loadPaperTrades);
    $("#btn-save-rules").addEventListener("click", saveRulesFromUI);
    $("#btn-enable-browser-notif").addEventListener("click", async () => {
      if (!("Notification" in window)) return alert("Browser notifications not supported here.");
      alert((await Notification.requestPermission()) === "granted" ? "Notifications enabled!" : "Permission not granted.");
    });

    loadStatus();
    loadRules();
    runScan(false);
    setInterval(loadStatus, 45000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();

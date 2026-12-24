"""Friday's Multi-Case Playbook Decision Engine (IN & US markets).

Combines deterministic quantitative intraday & swing setups, Safety Gate,
Index/VIX Regime Switch ("Capital Protection Mode"), fee-adjusted net R:R,
and news catalyst priced-in checks. Zero look-ahead bias.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .charges import estimate_net_rr
from .data_provider import get_sector
from .indicators import (
    atr,
    compression_ratio,
    compute_session_vwap_series,
    efficiency_ratio,
    ema,
    opening_range,
    price_change_pct,
    rsi,
    sma,
    stddev,
    time_of_day_rvol,
    volume_pressure,
    wick_metrics,
)
from .markets import get_market_cfg, norm_market
from .storage import capital_for_market

CASE_CATALOG: List[Dict[str, str]] = [
    {
        "id": "PREMARKET_SWING",
        "label": "8 AM Swing Outperformer",
        "horizon": "2–7 Days",
        "window": "08:00 Pre-Market",
        "description": "Multi-day range compression breaking out with strong relative strength vs benchmark index and volume expansion.",
    },
    {
        "id": "ORB_TRAP_DRIVE",
        "label": "Opening Drive / Gap Trap",
        "horizon": "25–60 min",
        "window": "First 90 min",
        "description": "Separates genuine opening range breakouts backed by ToD RVOL from retail gap fakeouts.",
    },
    {
        "id": "QUIET_SURGE_RVOL",
        "label": "Quiet Surge (ToD RVOL)",
        "horizon": "30–75 min",
        "window": "Mid-Session",
        "description": "Detects unusual institutional volume normalized against the exact same minute over prior sessions.",
    },
    {
        "id": "HIDDEN_RS",
        "label": "Hidden Relative Strength",
        "horizon": "40–90 min",
        "window": "Active Hours",
        "description": "Stock refuses to fall when Nifty/S&P drops (accumulation) or fails to bounce when index rallies (distribution).",
    },
    {
        "id": "LEADER_LAGGARD",
        "label": "Leader → Laggard Spillover",
        "horizon": "30–60 min",
        "window": "Active Hours",
        "description": "Catches correlated sector peers reclaiming VWAP right after their sector heavyweight breaks out.",
    },
    {
        "id": "STOP_HUNT_REVERSAL",
        "label": "Stop-Hunt Reversal",
        "horizon": "20–50 min",
        "window": "Active Hours",
        "description": "Liquidity sweep beyond day high/low with strong wick rejection closing back inside range.",
    },
    {
        "id": "PRICED_IN_CATALYST",
        "label": "News Priced-In Filter",
        "horizon": "Guardrail",
        "window": "All Day",
        "description": "Warns against chasing headlines when the stock is already stretched >2.3x ATR away from VWAP.",
    },
    {
        "id": "EXIT_GUARDIAN",
        "label": "Dead-Money Exit Guardian",
        "horizon": "Live Risk",
        "window": "Open Trades",
        "description": "Monitors active paper/broker trades for time-stops, stalled momentum, VWAP flips, and EOD exit cutoff.",
    },
]

CASE_MAP = {c["id"]: c for c in CASE_CATALOG}


def compute_market_regime(
    index_bars: List[Dict[str, Any]],
    vix_price: Optional[float] = None,
    market: str = "IN",
) -> Dict[str, Any]:
    cfg = get_market_cfg(market)
    idx_name = cfg["index_label"]
    vix_high = 24.0 if cfg["code"] == "US" else 21.5

    if len(index_bars) < 12:
        return {
            "regime": "NORMAL",
            "label": "Balanced Market",
            "efficiency": 0.5,
            "nifty_change_pct": 0.0,
            "vix": round(vix_price, 2) if vix_price else None,
            "advice": f"Normal selectivity. Trade only setups clearing net R:R after {cfg['charge_label']}.",
        }

    closes = [b["close"] for b in index_bars]
    er = efficiency_ratio(closes, period=min(12, len(closes) - 1))
    chg_6 = price_change_pct(index_bars, min(6, len(index_bars) - 1))
    last_date = index_bars[-1]["date"]
    same_day = [b for b in index_bars if b["date"] == last_date]
    day_chg = ((same_day[-1]["close"] - same_day[0]["open"]) / max(same_day[0]["open"], 1.0)) * 100.0 if same_day else 0.0

    if vix_price and vix_price >= vix_high:
        return {
            "regime": "HIGH_VOL_CAUTION",
            "label": "High VIX • Caution",
            "efficiency": er,
            "nifty_change_pct": round(day_chg, 2),
            "nifty_30m_pct": round(chg_6, 2),
            "vix": round(vix_price, 2),
            "advice": "VIX is elevated. Reduce size by 30-50% and demand tighter confirmation.",
        }
    if er < 0.23 and abs(chg_6) < 0.22:
        return {
            "regime": "CHOPPY_PROTECT",
            "label": "Choppy • Protect Capital",
            "efficiency": er,
            "nifty_change_pct": round(day_chg, 2),
            "nifty_30m_pct": round(chg_6, 2),
            "vix": round(vix_price, 2) if vix_price else None,
            "advice": f"{idx_name} is whipsawing sideways. Friday raises conviction bar to avoid stop-hunt losses.",
        }
    if day_chg >= 0.35 or chg_6 >= 0.22:
        return {
            "regime": "TRENDING_UP",
            "label": "Bullish Trend",
            "efficiency": er,
            "nifty_change_pct": round(day_chg, 2),
            "nifty_30m_pct": round(chg_6, 2),
            "vix": round(vix_price, 2) if vix_price else None,
            "advice": "Tailwind for quality LONG setups. Be selective with counter-trend SHORTS.",
        }
    if day_chg <= -0.35 or chg_6 <= -0.22:
        return {
            "regime": "TRENDING_DOWN",
            "label": "Bearish Pressure",
            "efficiency": er,
            "nifty_change_pct": round(day_chg, 2),
            "nifty_30m_pct": round(chg_6, 2),
            "vix": round(vix_price, 2) if vix_price else None,
            "advice": "Tailwind for SHORT setups & hidden-strength longs only. Cut weak holds fast.",
        }
    return {
        "regime": "NORMAL",
        "label": "Selective Market",
        "efficiency": er,
        "nifty_change_pct": round(day_chg, 2),
        "nifty_30m_pct": round(chg_6, 2),
        "vix": round(vix_price, 2) if vix_price else None,
        "advice": "Mixed index tape. Favor stock-specific RVOL and Hidden RS setups.",
    }


def evaluate_safety_gate(
    bars: List[Dict[str, Any]],
    is_daily: bool = False,
    market: str = "IN",
) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    cur = cfg["symbol_prefix"]
    unit = cfg["liquidity_unit"]
    divisor = 1e6 if mkt == "US" else 1e7

    if not bars:
        return {"grade": "BLOCKED", "score": 0, "avg_turnover_cr": 0.0, "liquidity_label": f"{cur}0 {unit}", "flags": ["No OHLCV data"]}

    sample = bars[-20:] if is_daily else bars[-60:]
    if is_daily:
        turnovers = [((b["close"] * max(b.get("volume", 0), 0)) / divisor) for b in sample]
        avg_liq = sum(turnovers) / max(len(turnovers), 1)
    else:
        by_day: Dict[str, float] = {}
        for b in sample:
            by_day[b["date"]] = by_day.get(b["date"], 0.0) + (b["close"] * max(b.get("volume", 0), 0)) / divisor
        vals = list(by_day.values())
        avg_liq = sum(vals[:-1] if len(vals) > 2 else vals) / max(len(vals) - (1 if len(vals) > 2 else 0), 1)

    last_close = bars[-1]["close"]
    rets = [
        abs((bars[i]["close"] - bars[i - 1]["close"]) / max(bars[i - 1]["close"], 0.01)) * 100.0
        for i in range(max(1, len(bars) - 20), len(bars))
    ]
    vol_pct = stddev(rets) if len(rets) >= 3 else 0.5
    zero_vol_ratio = sum(1 for b in sample if b.get("volume", 0) == 0) / max(len(sample), 1)
    locked_bars = sum(1 for b in sample[-10:] if (b["high"] - b["low"]) <= max(0.01, b["close"] * 0.0002))

    flags: List[str] = []
    score = 100
    low_px_floor = 5.0 if mkt == "US" else 25.0

    if avg_liq < 1.0:
        score -= 55
        flags.append(f"Very low liquidity ({cur}{avg_liq:.2f} {unit}) — high slippage risk")
    elif avg_liq < 10.0:
        score -= 22
        flags.append(f"Moderate/thin liquidity ({cur}{avg_liq:.1f} {unit})")

    if last_close < low_px_floor:
        score -= 25
        flags.append(f"Low-priced stock ({cur}{last_close:.2f}) — elevated manipulation risk")
    if zero_vol_ratio > 0.25:
        score -= 18
        flags.append("Sparse trading volume ticks in feed")
    if locked_bars >= 3:
        score -= 30
        flags.append("Possible halted/circuit lock behavior")

    max_spike = max(rets) if rets else 0.0
    if (is_daily and max_spike > 14.0) or (not is_daily and max_spike > 3.8):
        score -= 12
        flags.append(f"Abnormal spike detected ({max_spike:.1f}%)")

    score = max(0, min(100, score))
    grade = "A" if score >= 80 else ("B" if score >= 62 else ("C" if score >= 40 else "BLOCKED"))

    return {
        "grade": grade,
        "score": score,
        "avg_turnover_cr": round(avg_liq, 2),
        "liquidity_label": f"{cur}{avg_liq:.1f} {unit}",
        "volatility_pct": round(vol_pct, 2),
        "est_spread_bps": (3 if mkt == "US" else 4) if grade == "A" else (10 if grade == "B" else 30),
        "flags": flags or ["Healthy liquidity & clean price structure"],
    }


def compute_qty(entry: float, stop: float, capital: float, max_loss_pct: float) -> int:
    risk_amount = capital * (max_loss_pct / 100.0)
    risk_per_share = max(abs(entry - stop), entry * 0.002)
    qty_by_risk = int(risk_amount / risk_per_share)
    qty_by_cap = int(capital / max(entry, 0.01))
    return max(1, min(qty_by_risk, qty_by_cap))


def _add_minutes(time_str: str, mins: int, max_hhmm: str) -> str:
    try:
        h, m = map(int, time_str.split(":"))
        out = (datetime(2026, 1, 1, h, m) + timedelta(minutes=mins)).strftime("%H:%M")
        return min(out, max_hhmm)
    except Exception:
        return max_hhmm


def _news_summary(news_items: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    if not news_items:
        return {"score": 0, "label": "No fresh headlines", "fresh_count": 0, "top": []}
    score = sum(n.get("score", 0) for n in news_items[:5])
    fresh = sum(1 for n in news_items if n.get("age_hours", 999) <= 24.0)
    label = "Positive" if score >= 2 else ("Negative" if score <= -2 else "Neutral/Mixed")
    return {"score": score, "label": label, "fresh_count": fresh, "top": news_items[:4]}


def _build_chart_slice(bars: List[Dict[str, Any]], vwap_series: Optional[List[float]] = None, n: int = 36) -> List[Dict[str, Any]]:
    sub = bars[-n:]
    vw_sub = vwap_series[-n:] if vwap_series and len(vwap_series) >= len(sub) else []
    return [
        {
            "t": b["time"] if b["time"] != "00:00" else b["date"][5:],
            "o": b["open"], "h": b["high"], "l": b["low"], "c": b["close"],
            "v": b.get("volume", 0),
            "vw": round(vw_sub[i], 2) if i < len(vw_sub) else None,
        }
        for i, b in enumerate(sub)
    ]


def _finalize_signal(
    symbol: str, company_name: str, action: str, case_id: str,
    entry: float, stop: float, target1: float, target2: float,
    conviction: int, hold_minutes: int, horizon_label: str, hard_exit_ist: str,
    product: str, reasons: List[str], invalidators: List[str],
    safety: Dict[str, Any], metrics: Dict[str, Any], rules: Dict[str, Any],
    news_info: Dict[str, Any], chart_bars: List[Dict[str, Any]],
    bar_time: str, bar_date: str, market: str = "IN",
) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    direction = "LONG" if action == "BUY" else "SHORT"
    cap = capital_for_market(rules, mkt)
    max_loss_pct = float(rules.get("max_loss_per_trade_pct", 1.0))
    qty = compute_qty(entry, stop, cap, max_loss_pct)
    rr_info = estimate_net_rr(entry, stop, target1, qty, direction=direction, product=product, market=mkt)
    case_meta = CASE_MAP.get(case_id, {"label": case_id})

    return {
        "market": mkt,
        "currency_symbol": cfg["symbol_prefix"],
        "tz_abbr": cfg["tz_abbr"],
        "symbol": symbol,
        "company_name": company_name,
        "sector": get_sector(symbol, mkt),
        "action": action,
        "direction": direction,
        "product": product,
        "case_id": case_id,
        "case_label": case_meta["label"],
        "conviction": max(0, min(95, int(conviction))),
        "price": round(entry, 2),
        "entry": round(entry, 2),
        "entry_low": round(entry * 0.9985, 2),
        "entry_high": round(entry * 1.0015, 2),
        "stop_loss": round(stop, 2),
        "target1": round(target1, 2),
        "target2": round(target2, 2),
        "qty": qty,
        "position_value": round(entry * qty, 2),
        "hold_minutes": hold_minutes,
        "horizon_label": horizon_label,
        "hard_exit_ist": hard_exit_ist,
        "net_rr": rr_info["net_rr"],
        "gross_rr": rr_info["gross_rr"],
        "net_reward": rr_info["net_reward"],
        "net_risk": rr_info["net_risk"],
        "est_charges": rr_info["est_charges_win"],
        "breakeven_pct": rr_info["breakeven_pct"],
        "safety": safety,
        "metrics": metrics,
        "reasons": reasons[:4],
        "invalidators": invalidators[:3],
        "news": news_info,
        "chart_bars": chart_bars,
        "bar_time": bar_time,
        "bar_date": bar_date,
    }


def evaluate_intraday_bar(
    symbol: str,
    bars: List[Dict[str, Any]],
    current_idx: int,
    index_bars_by_key: Dict[str, Dict[str, Any]],
    rules: Dict[str, Any],
    company_name: Optional[str] = None,
    news_items: Optional[List[Dict[str, Any]]] = None,
    leader_change_pct: Optional[float] = None,
    leader_symbol: Optional[str] = None,
    market_regime: Optional[Dict[str, Any]] = None,
    include_chart: bool = True,
    market: str = "IN",
    ignore_cutoff: bool = False,
) -> Optional[Dict[str, Any]]:
    if current_idx < 20 or current_idx >= len(bars):
        return None
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    cur_sym = cfg["symbol_prefix"]
    abbr = cfg["tz_abbr"]
    idx_name = cfg["index_label"]

    hist = bars[: current_idx + 1]
    cur = hist[-1]
    cur_date = cur["date"]
    cur_time = cur["time"]
    cur_min = cur["minute_of_day"]
    comp_name = company_name or symbol

    open_min = cfg["opening_start_min"] + 10
    cutoff_min = cfg["close_min"] if ignore_cutoff else cfg["active_end_min"]
    orb_end_min = cfg["opening_end_min"]
    orb_window_end = orb_end_min + 85
    if cur_min < open_min or cur_min > cutoff_min:
        return None

    session_bars = [b for b in hist if b["date"] == cur_date]
    if len(session_bars) < 3:
        return None

    prev_day_bars = [b for b in hist if b["date"] != cur_date]
    prev_last_date = prev_day_bars[-1]["date"] if prev_day_bars else None
    prev_session = [b for b in prev_day_bars if b["date"] == prev_last_date] if prev_last_date else []

    closes = [b["close"] for b in hist[-60:]]
    vwap_series = compute_session_vwap_series(session_bars)
    vwap_now = vwap_series[-1]
    vwap_prev = vwap_series[-4] if len(vwap_series) >= 4 else vwap_series[0]
    vwap_slope_pct = ((vwap_now - vwap_prev) / max(vwap_prev, 0.01)) * 100.0

    atr_val = atr(hist[-30:], period=14)
    rsi_val = rsi(closes, 14)
    ema9 = ema(closes, 9)[-1]
    ema21 = ema(closes, 21)[-1]
    rvol = time_of_day_rvol(hist, len(hist) - 1, lookback_days=12)
    vp = volume_pressure(session_bars, lookback=min(5, len(session_bars)))
    wm = wick_metrics(cur)
    day_high = max(b["high"] for b in session_bars[:-1])
    day_low = min(b["low"] for b in session_bars[:-1])
    orb_hi, orb_lo = opening_range(session_bars, bars_count=3)
    prev_hi = max(b["high"] for b in prev_session) if prev_session else day_high
    prev_lo = min(b["low"] for b in prev_session) if prev_session else day_low

    stock_chg_session = ((cur["close"] - session_bars[0]["open"]) / max(session_bars[0]["open"], 0.01)) * 100.0
    stock_chg_6 = price_change_pct(session_bars, min(5, len(session_bars) - 1)) if len(session_bars) > 2 else stock_chg_session
    vwap_dist_atr = (cur["close"] - vwap_now) / max(atr_val, 0.01)

    idx_6 = None
    if len(session_bars) >= 6:
        b_start = session_bars[-6]
        nb1 = index_bars_by_key.get(f"{cur_date} {b_start['time']}")
        nb2 = index_bars_by_key.get(f"{cur_date} {cur_time}")
        if nb1 and nb2 and nb1["close"] > 0:
            idx_6 = ((nb2["close"] - nb1["close"]) / nb1["close"]) * 100.0
    rs_vs_idx = round(stock_chg_6 - (idx_6 or 0.0), 3)

    safety = evaluate_safety_gate(hist[-120:], is_daily=False, market=mkt)
    if safety["grade"] == "BLOCKED":
        return None
    news_info = _news_summary(news_items)
    enabled = rules.get("enabled_cases", {})
    allow_long = bool(rules.get("allow_long", True))
    allow_short = bool(rules.get("allow_short", True))
    regime_code = (market_regime or {}).get("regime", "NORMAL")
    chop_penalty = 8 if regime_code == "CHOPPY_PROTECT" else (4 if regime_code == "HIGH_VOL_CAUTION" else 0)
    priced_in_warn = abs(vwap_dist_atr) > 2.35

    metrics = {
        "rvol_tod": rvol,
        "vwap": round(vwap_now, 2),
        "vwap_dist_atr": round(vwap_dist_atr, 2),
        "vwap_slope_pct": round(vwap_slope_pct, 3),
        "rsi14": rsi_val,
        "atr14": round(atr_val, 2),
        "ema9": round(ema9, 2),
        "ema21": round(ema21, 2),
        "volume_pressure": vp,
        "rs_vs_nifty_30m": rs_vs_idx,
        "session_chg_pct": round(stock_chg_session, 2),
        "orb_high": round(orb_hi, 2),
        "orb_low": round(orb_lo, 2),
        "priced_in_stretched": priced_in_warn,
    }

    candidates: List[Dict[str, Any]] = []
    entry = cur["close"]
    squareoff = cfg["default_squareoff_str"]
    chart_bars = _build_chart_slice(session_bars if len(session_bars) >= 18 else hist, vwap_series if len(session_bars) >= 18 else None, 36) if include_chart else []
    cap = capital_for_market(rules, mkt)

    def add_cand(case_id: str, action: str, conviction: int, sl_dist: float, t1_mult: float, t2_mult: float, hold_min: int, reasons: List[str], invalidators: List[str]):
        if action == "BUY" and not allow_long:
            return
        if action == "SHORT" and not allow_short:
            return
        if enabled.get("PRICED_IN_CATALYST", True) and case_id != "STOP_HUNT_REVERSAL" and priced_in_warn:
            return
        adj_conv = conviction - chop_penalty
        if news_info["score"] >= 2 and action == "BUY":
            adj_conv += 5
        elif news_info["score"] <= -2 and action == "SHORT":
            adj_conv += 5
        elif news_info["score"] <= -2 and action == "BUY":
            adj_conv -= 12
        elif news_info["score"] >= 2 and action == "SHORT":
            adj_conv -= 12
        if safety["grade"] == "C":
            adj_conv -= 10
        elif safety["grade"] == "B":
            adj_conv -= 3

        sl_dist = max(sl_dist, entry * 0.0038)
        sl = entry - sl_dist if action == "BUY" else entry + sl_dist
        t1 = entry + sl_dist * t1_mult if action == "BUY" else entry - sl_dist * t1_mult
        t2 = entry + sl_dist * t2_mult if action == "BUY" else entry - sl_dist * t2_mult

        qty = compute_qty(entry, sl, cap, float(rules.get("max_loss_per_trade_pct", 1.0)))
        rr = estimate_net_rr(entry, sl, t1, qty, direction="LONG" if action == "BUY" else "SHORT", product="INTRADAY", market=mkt)
        if rr["net_rr"] < float(rules.get("min_net_rr", 1.1)):
            return
        if adj_conv < int(rules.get("min_conviction", 60)):
            return

        hard_exit = _add_minutes(cur_time, hold_min + 10, squareoff)
        horizon_lbl = f"~{hold_min} min (by {hard_exit} {abbr})"
        candidates.append(
            _finalize_signal(
                symbol, comp_name, action, case_id, entry, sl, t1, t2,
                adj_conv, hold_min, horizon_lbl, hard_exit, "INTRADAY",
                reasons, invalidators, safety, metrics, rules, news_info,
                chart_bars, cur_time, cur_date, market=mkt,
            )
        )

    # CASE 1: ORB_TRAP_DRIVE
    if enabled.get("ORB_TRAP_DRIVE", True) and (orb_end_min <= cur_min <= orb_window_end) and len(session_bars) >= 4:
        if cur["close"] > orb_hi and (rvol >= 1.3 or cur.get("volume", 0) == 0) and cur["close"] > vwap_now and vp >= 0.14 and ema9 >= ema21:
            add_cand(
                "ORB_TRAP_DRIVE", "BUY", 70 + (8 if rvol >= 2.0 else 0) + (5 if rs_vs_idx > 0.15 else 0),
                max(atr_val * 1.15, entry - max(vwap_now, orb_hi - atr_val * 0.6)), 2.05, 2.8, 50,
                [
                    f"Clean Opening Range breakout above {cur_sym}{orb_hi:.2f} with {rvol:.2f}x ToD RVOL",
                    f"Above rising VWAP ({cur_sym}{vwap_now:.2f}) with +{vp*100:.0f}% buy volume pressure",
                    f"30m Relative Strength vs {idx_name}: {rs_vs_idx:+.2f}%",
                ],
                [f"5-min close back below {cur_sym}{orb_hi:.2f}", "Drop below VWAP signals bull trap", f"{idx_name} slipping >0.3% below opening low"],
            )
        elif cur["close"] < orb_lo and (rvol >= 1.3 or cur.get("volume", 0) == 0) and cur["close"] < vwap_now and vp <= -0.14 and ema9 <= ema21:
            add_cand(
                "ORB_TRAP_DRIVE", "SHORT", 70 + (8 if rvol >= 2.0 else 0) + (5 if rs_vs_idx < -0.15 else 0),
                max(atr_val * 1.15, min(vwap_now, orb_lo + atr_val * 0.6) - entry), 2.05, 2.8, 50,
                [
                    f"Opening Range breakdown below {cur_sym}{orb_lo:.2f} on {rvol:.2f}x ToD RVOL",
                    f"Pinned below falling VWAP ({cur_sym}{vwap_now:.2f}) with {vp*100:.0f}% sell pressure",
                    f"30m Relative Weakness vs {idx_name}: {rs_vs_idx:+.2f}%",
                ],
                [f"Reclaim above {cur_sym}{orb_lo:.2f}", "Strong buying wick above VWAP", f"{idx_name} breaking above day's high"],
            )

    # CASE 2: QUIET_SURGE_RVOL
    if enabled.get("QUIET_SURGE_RVOL", True) and len(session_bars) >= 6:
        recent_hi = max(b["high"] for b in session_bars[-7:-1]) if len(session_bars) >= 7 else day_high
        recent_lo = min(b["low"] for b in session_bars[-7:-1]) if len(session_bars) >= 7 else day_low
        if rvol >= 1.65 and wm["bullish"] and wm["body_pct"] >= 0.40 and cur["close"] > recent_hi and cur["close"] > vwap_now and 46 <= rsi_val <= 75:
            add_cand(
                "QUIET_SURGE_RVOL", "BUY", 69 + (8 if rvol >= 2.5 else 3) + (4 if vwap_slope_pct > 0.04 else 0),
                atr_val * 1.25, 2.05, 2.8, 60,
                [
                    f"Institutional volume surge: {rvol:.2f}x normal volume for {cur_time} {abbr}",
                    f"Strong expansion candle ({wm['body_pct']*100:.0f}% body) clearing {cur_sym}{recent_hi:.2f}",
                    f"Aligned above VWAP ({cur_sym}{vwap_now:.2f}) with RSI {rsi_val:.0f}",
                ],
                [f"Loss of breakout base {cur_sym}{recent_hi:.2f}", "RVOL collapsing below 0.9x (dead money)", f"Closing below VWAP {cur_sym}{vwap_now:.2f}"],
            )
        elif rvol >= 1.65 and not wm["bullish"] and wm["body_pct"] >= 0.40 and cur["close"] < recent_lo and cur["close"] < vwap_now and 25 <= rsi_val <= 54:
            add_cand(
                "QUIET_SURGE_RVOL", "SHORT", 69 + (8 if rvol >= 2.5 else 3) + (4 if vwap_slope_pct < -0.04 else 0),
                atr_val * 1.25, 2.05, 2.8, 60,
                [
                    f"Heavy distribution spike: {rvol:.2f}x normal volume for {cur_time} {abbr}",
                    f"Bearish expansion breaking {cur_sym}{recent_lo:.2f} ({wm['body_pct']*100:.0f}% body)",
                    f"Below VWAP ({cur_sym}{vwap_now:.2f}) with bearish pressure ({vp*100:.0f}%)",
                ],
                [f"Quick reclaim above {cur_sym}{recent_lo:.2f}", "Bullish hammer candle", f"Crossing back above VWAP {cur_sym}{vwap_now:.2f}"],
            )

    # CASE 3: HIDDEN_RS
    if enabled.get("HIDDEN_RS", True) and idx_6 is not None and len(session_bars) >= 6:
        if idx_6 <= -0.14 and stock_chg_6 >= 0.14 and cur["close"] > vwap_now and vp >= 0.10:
            add_cand(
                "HIDDEN_RS", "BUY", 68 + (7 if rs_vs_idx >= 0.55 else 3) + (4 if rvol >= 1.4 else 0),
                atr_val * 1.2, 2.0, 2.7, 60,
                [
                    f"Hidden accumulation: {idx_name} fell {idx_6:+.2f}% while {symbol} gained {stock_chg_6:+.2f}%",
                    f"Net 30m Relative Strength alpha: {rs_vs_idx:+.2f}%",
                    f"Holding firm above VWAP {cur_sym}{vwap_now:.2f} (RSI {rsi_val:.0f})",
                ],
                [f"Drop below VWAP {cur_sym}{vwap_now:.2f}", f"{idx_name} accelerating sharply lower", "Stalls for 35+ min"],
            )
        elif idx_6 >= 0.14 and stock_chg_6 <= -0.14 and cur["close"] < vwap_now and vp <= -0.10:
            add_cand(
                "HIDDEN_RS", "SHORT", 68 + (7 if rs_vs_idx <= -0.55 else 3) + (4 if rvol >= 1.4 else 0),
                atr_val * 1.2, 2.0, 2.7, 60,
                [
                    f"Hidden distribution: {idx_name} rose {idx_6:+.2f}% while {symbol} slipped {stock_chg_6:+.2f}%",
                    f"Net 30m Relative Weakness: {rs_vs_idx:+.2f}%",
                    f"Rejected under VWAP {cur_sym}{vwap_now:.2f} (sell pressure {vp*100:.0f}%)",
                ],
                [f"Reclaim above VWAP {cur_sym}{vwap_now:.2f}", f"{idx_name} breakout short-covering", "No downside follow-through after 35 min"],
            )

    # CASE 4: STOP_HUNT_REVERSAL
    if enabled.get("STOP_HUNT_REVERSAL", True) and len(session_bars) >= 6:
        ref_hi = max(day_high, prev_hi) if abs(day_high - prev_hi) / max(entry, 1) < 0.01 else day_high
        ref_lo = min(day_low, prev_lo) if abs(day_low - prev_lo) / max(entry, 1) < 0.01 else day_low
        if cur["high"] > ref_hi and cur["close"] < ref_hi and wm["upper_wick_pct"] >= 0.48 and rsi_val >= 56:
            add_cand(
                "STOP_HUNT_REVERSAL", "SHORT", 67 + (7 if wm["upper_wick_pct"] >= 0.62 else 2) + (5 if rvol >= 1.3 else 0),
                max((cur["high"] - entry) + atr_val * 0.25, atr_val * 0.9), 2.05, 2.8, 45,
                [
                    f"Fake breakout / stop-hunt above {cur_sym}{ref_hi:.2f} snapped back inside range",
                    f"Heavy upper wick rejection ({wm['upper_wick_pct']*100:.0f}% of bar) at RSI {rsi_val:.0f}",
                    f"Mean-reversion pullback toward VWAP {cur_sym}{vwap_now:.2f}",
                ],
                [f"Candle close above rejection high {cur_sym}{cur['high']:.2f}", "Heavy buy absorption", "Stalls above VWAP >25 min"],
            )
        elif cur["low"] < ref_lo and cur["close"] > ref_lo and wm["lower_wick_pct"] >= 0.48 and rsi_val <= 44:
            add_cand(
                "STOP_HUNT_REVERSAL", "BUY", 67 + (7 if wm["lower_wick_pct"] >= 0.62 else 2) + (5 if rvol >= 1.3 else 0),
                max((entry - cur["low"]) + atr_val * 0.25, atr_val * 0.9), 2.05, 2.8, 45,
                [
                    f"Liquidity sweep below {cur_sym}{ref_lo:.2f} aggressively bought back",
                    f"Strong lower wick rejection ({wm['lower_wick_pct']*100:.0f}% of bar) at RSI {rsi_val:.0f}",
                    f"Snapback target toward VWAP {cur_sym}{vwap_now:.2f}",
                ],
                [f"Breakdown below rejection low {cur_sym}{cur['low']:.2f}", "Continued sector selling", "Fails to reclaim EMA9 in 25 min"],
            )

    # CASE 5: LEADER_LAGGARD
    if enabled.get("LEADER_LAGGARD", True) and leader_change_pct is not None and leader_symbol and leader_symbol != symbol:
        if leader_change_pct >= 0.9 and (-0.25 <= stock_chg_6 <= 0.35) and cur["close"] >= vwap_now and ema9 >= ema21:
            add_cand(
                "LEADER_LAGGARD", "BUY", 68 + (6 if leader_change_pct >= 1.4 else 2),
                atr_val * 1.15, 1.9, 2.5, 45,
                [
                    f"Sector leader {leader_symbol} jumped {leader_change_pct:+.2f}% — catch-up setup",
                    f"{symbol} lagged at {stock_chg_6:+.2f}% while holding above VWAP {cur_sym}{vwap_now:.2f}",
                    "Tight risk before peer rotation fills the gap",
                ],
                [f"Leader {leader_symbol} reverses below VWAP", f"{symbol} drops under {cur_sym}{vwap_now:.2f}", "No catch-up within 30 min"],
            )
        elif leader_change_pct <= -0.9 and (-0.35 <= stock_chg_6 <= 0.25) and cur["close"] <= vwap_now and ema9 <= ema21:
            add_cand(
                "LEADER_LAGGARD", "SHORT", 68 + (6 if leader_change_pct <= -1.4 else 2),
                atr_val * 1.15, 1.9, 2.5, 45,
                [
                    f"Sector leader {leader_symbol} fell {leader_change_pct:+.2f}% — laggard spillover",
                    f"{symbol} still near {stock_chg_6:+.2f}% under VWAP {cur_sym}{vwap_now:.2f}",
                    "Clean R:R for downside peer catch-up",
                ],
                [f"Leader {leader_symbol} stages sharp recovery", f"{symbol} breaks above VWAP {cur_sym}{vwap_now:.2f}", "Dead tape >30 min"],
            )

    if not candidates:
        return None
    candidates.sort(key=lambda c: (c["conviction"], c["net_rr"]), reverse=True)
    return candidates[0]


def evaluate_swing_daily(
    symbol: str,
    daily_bars: List[Dict[str, Any]],
    current_idx: int,
    index_daily: List[Dict[str, Any]],
    rules: Dict[str, Any],
    company_name: Optional[str] = None,
    news_items: Optional[List[Dict[str, Any]]] = None,
    include_chart: bool = True,
    market: str = "IN",
) -> Optional[Dict[str, Any]]:
    if current_idx < 25 or current_idx >= len(daily_bars):
        return None
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    cur_sym = cfg["symbol_prefix"]
    idx_name = cfg["index_label"]
    abbr = cfg["tz_abbr"]

    hist = daily_bars[: current_idx + 1]
    cur = hist[-1]
    comp_name = company_name or symbol
    safety = evaluate_safety_gate(hist[-60:], is_daily=True, market=mkt)
    if safety["grade"] == "BLOCKED":
        return None

    closes = [b["close"] for b in hist[-60:]]
    ema20 = ema(closes, 20)[-1]
    ema50 = ema(closes, min(50, len(closes)))[-1]
    rsi_val = rsi(closes, 14)
    atr_val = atr(hist[-20:], 14)
    comp = compression_ratio(hist, short_n=5, long_n=20)
    avg_vol20 = sma([float(b.get("volume", 0)) for b in hist[:-1]], 20) or 1.0
    vol_ratio = round(float(cur.get("volume", 0)) / max(avg_vol20, 1.0), 2)
    ret_5d = price_change_pct(hist, 5)
    ret_10d = price_change_pct(hist, 10)
    wm = wick_metrics(cur)

    idx_by_date = {b["date"]: idx for idx, b in enumerate(index_daily)}
    n_idx = idx_by_date.get(cur["date"])
    idx_5d = 0.0
    if n_idx is not None and n_idx >= 5:
        n_old = index_daily[n_idx - 5]["close"]
        idx_5d = ((index_daily[n_idx]["close"] - n_old) / max(n_old, 1.0)) * 100.0
    rs_5d = round(ret_5d - idx_5d, 2)

    news_info = _news_summary(news_items)
    high_10 = max(b["high"] for b in hist[-11:-1])
    low_10 = min(b["low"] for b in hist[-11:-1])
    entry = cur["close"]
    chart_bars = _build_chart_slice(hist, None, 32) if include_chart else []
    cap = capital_for_market(rules, mkt)

    metrics = {
        "vol_ratio_20d": vol_ratio, "compression_ratio": comp, "rs_vs_nifty_5d": rs_5d,
        "ret_5d_pct": round(ret_5d, 2), "ret_10d_pct": round(ret_10d, 2),
        "rsi14": rsi_val, "atr14": round(atr_val, 2), "ema20": round(ema20, 2),
        "ema50": round(ema50, 2), "high_10d": round(high_10, 2), "low_10d": round(low_10, 2),
    }

    is_breakout = cur["close"] > high_10 and wm["bullish"] and vol_ratio >= 1.25
    is_coil_pullback = comp <= 0.85 and cur["close"] > ema20 >= ema50 and rs_5d >= 1.0 and 46 <= rsi_val <= 66 and vol_ratio >= 0.95

    if bool(rules.get("allow_long", True)) and (is_breakout or is_coil_pullback) and cur["close"] > ema20 and rsi_val <= 74:
        conv = 67 + (7 if is_breakout else 0) + (6 if rs_5d >= 2.0 else 0) + (6 if vol_ratio >= 1.6 else 0) + (5 if comp <= 0.78 else 0)
        if news_info["score"] >= 2:
            conv += 5
        elif news_info["score"] <= -2:
            conv -= 14
        if safety["grade"] == "C":
            conv -= 10

        sl = min(entry - atr_val * 1.4, ema20 * 0.992) if is_coil_pullback else entry - atr_val * 1.5
        sl_dist = max(entry - sl, entry * 0.018)
        sl = entry - sl_dist
        t1 = entry + sl_dist * 2.0
        t2 = entry + sl_dist * 3.0

        qty = compute_qty(entry, sl, cap, float(rules.get("max_loss_per_trade_pct", 1.0)))
        rr = estimate_net_rr(entry, sl, t1, qty, direction="LONG", product="DELIVERY", market=mkt)
        if rr["net_rr"] >= max(1.1, float(rules.get("min_net_rr", 1.1))) and conv >= int(rules.get("min_conviction", 60)):
            reasons = [
                f"5-day outperformance vs {idx_name}: {rs_5d:+.2f}% ({ret_5d:+.2f}% absolute)" if rs_5d > 0 else f"Fresh 10-day breakout clearing {cur_sym}{high_10:.2f}",
                f"{'Fresh breakout' if is_breakout else 'Volatility coil'} (compression {comp:.2f}x) on {vol_ratio:.2f}x 20D volume",
                f"Healthy uptrend: Price > EMA20 ({cur_sym}{ema20:.2f}) & EMA50 ({cur_sym}{ema50:.2f}), RSI {rsi_val:.0f}",
            ]
            invalidators = [
                f"Daily close below stop-loss {cur_sym}{sl:.2f} or 20-EMA {cur_sym}{ema20:.2f}",
                "5-day swing stalls flat by Day 4 (time-stop exit)",
                f"Negative earnings/filing or sharp {idx_name} breakdown",
            ]
            return _finalize_signal(
                symbol, comp_name, "BUY", "PREMARKET_SWING", entry, sl, t1, t2,
                conv, 5 * 375, "2–5 trading days", f"Day 5 • {cfg['default_squareoff_str']} {abbr}", "DELIVERY",
                reasons, invalidators, safety, metrics, rules, news_info,
                chart_bars, "08:00", cur["date"], market=mkt,
            )
    return None


def analyze_deep_dive(
    symbol: str, company_name: str,
    intraday_bars: List[Dict[str, Any]], daily_bars: List[Dict[str, Any]],
    index_intraday_map: Dict[str, Dict[str, Any]], index_daily: List[Dict[str, Any]],
    rules: Dict[str, Any], news_items: List[Dict[str, Any]],
    market_regime: Dict[str, Any], market: str = "IN",
) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    cur_sym = cfg["symbol_prefix"]
    sig = None
    if intraday_bars and len(intraday_bars) >= 22:
        sig = evaluate_intraday_bar(
            symbol, intraday_bars, len(intraday_bars) - 1, index_intraday_map,
            rules, company_name=company_name, news_items=news_items,
            market_regime=market_regime, include_chart=True, market=mkt, ignore_cutoff=True,
        )
    if not sig and rules.get("enabled_cases", {}).get("PREMARKET_SWING", True) and daily_bars and len(daily_bars) >= 26:
        sig = evaluate_swing_daily(
            symbol, daily_bars, len(daily_bars) - 1, index_daily,
            rules, company_name=company_name, news_items=news_items, include_chart=True, market=mkt,
        )
    if sig:
        return sig

    ref_bars = intraday_bars if intraday_bars else daily_bars
    is_daily = not bool(intraday_bars)
    safety = evaluate_safety_gate(ref_bars, is_daily=is_daily, market=mkt)
    news_info = _news_summary(news_items)
    if not ref_bars:
        return {
            "market": mkt, "currency_symbol": cur_sym, "tz_abbr": cfg["tz_abbr"],
            "symbol": symbol, "company_name": company_name, "sector": get_sector(symbol, mkt),
            "action": "NO_TRADE", "case_id": "NO_SETUP", "case_label": "No Data / Avoid",
            "conviction": 0, "safety": safety,
            "reasons": [f"Unable to load historical {cfg['label']} candles for this ticker right now."],
            "invalidators": ["Wait until valid candle feed is available."],
            "news": news_info, "chart_bars": [],
        }

    cur = ref_bars[-1]
    closes = [b["close"] for b in ref_bars[-50:]]
    rsi_val = rsi(closes, 14)
    atr_val = atr(ref_bars[-20:], 14)
    ema20 = ema(closes, min(20, len(closes)))[-1]
    same_day = [b for b in ref_bars if b["date"] == cur["date"]]
    vwap_series = compute_session_vwap_series(same_day) if not is_daily else None
    vwap_now = vwap_series[-1] if vwap_series else ema20
    rvol = time_of_day_rvol(ref_bars, len(ref_bars) - 1, 10) if not is_daily else 1.0
    comp = compression_ratio(daily_bars, 5, 20) if len(daily_bars) >= 20 else 1.0

    reasons = (
        [f"Safety Gate BLOCKED (score {safety['score']}/100): {safety['flags'][0]}"]
        if safety["grade"] == "BLOCKED"
        else [
            f"No high-conviction playbook case triggered at {cur_sym}{cur['close']:.2f} (RSI {rsi_val:.0f}, RVOL {rvol:.2f}x)",
            f"Net R:R after {cfg['charge_label']} did not beat {rules.get('min_net_rr', 1.1)}x or conviction {rules.get('min_conviction', 60)}%",
            f"Distance from VWAP/EMA20: {((cur['close']-vwap_now)/max(vwap_now,1))*100:+.2f}% • Daily coil ratio: {comp:.2f}x",
        ]
    )

    return {
        "market": mkt, "currency_symbol": cur_sym, "tz_abbr": cfg["tz_abbr"],
        "symbol": symbol, "company_name": company_name, "sector": get_sector(symbol, mkt),
        "action": "NO_TRADE", "direction": "NONE", "product": "INTRADAY",
        "case_id": "NO_SETUP", "case_label": "Patience — No Edge",
        "conviction": 35 if safety["grade"] != "BLOCKED" else 10,
        "price": round(cur["close"], 2), "entry": round(cur["close"], 2),
        "stop_loss": round(cur["close"] - atr_val * 1.2, 2),
        "target1": round(cur["close"] + atr_val * 1.8, 2),
        "target2": round(cur["close"] + atr_val * 2.5, 2),
        "qty": 0, "hold_minutes": 0, "horizon_label": "Wait for setup",
        "hard_exit_ist": "—", "net_rr": 0.0, "gross_rr": 0.0, "est_charges": 0.0, "breakeven_pct": 0.0,
        "safety": safety,
        "metrics": {"rvol_tod": rvol, "vwap": round(vwap_now, 2), "rsi14": rsi_val, "atr14": round(atr_val, 2), "ema20": round(ema20, 2), "compression_ratio": comp},
        "reasons": reasons,
        "invalidators": [
            "Re-check if ToD RVOL surges above 1.65x on a clean range break",
            f"Re-check at 08:00 {cfg['tz_abbr']} if multi-day volatility coil tightens",
        ],
        "news": news_info,
        "chart_bars": _build_chart_slice(same_day if len(same_day) >= 12 else ref_bars, vwap_series if len(same_day) >= 12 else None, 36),
        "bar_time": cur["time"], "bar_date": cur["date"],
    }


def evaluate_exit_guardian(
    trade: Dict[str, Any], latest_price: float, latest_vwap: Optional[float],
    local_hhmm: str, elapsed_minutes: float, market_regime: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    mkt = norm_market(trade.get("market", "IN"))
    cfg = get_market_cfg(mkt)
    cur_sym = cfg["symbol_prefix"]
    sq = cfg["default_squareoff_str"]
    direction = trade["direction"].upper()
    entry, sl, t1 = float(trade["entry_price"]), float(trade["stop_loss"]), float(trade["target1"])
    hold_min = max(15, int(trade.get("hold_minutes", 45)))
    product = trade.get("product", "INTRADAY")

    move_pct = ((latest_price - entry) / entry) * 100.0 if direction == "LONG" else ((entry - latest_price) / entry) * 100.0
    total_target_pct = abs((t1 - entry) / entry) * 100.0
    progress_pct = (move_pct / max(total_target_pct, 0.1)) * 100.0 if total_target_pct > 0 else 0.0

    if (direction == "LONG" and latest_price <= sl) or (direction == "SHORT" and latest_price >= sl):
        return {"status": "EXIT_URGENT", "action": "EXIT", "reason": f"Stop-loss hit at {cur_sym}{latest_price:.2f} (SL {cur_sym}{sl:.2f}). Protect capital immediately.", "progress_pct": round(progress_pct, 1), "move_pct": round(move_pct, 2)}
    if (direction == "LONG" and latest_price >= t1) or (direction == "SHORT" and latest_price <= t1):
        return {"status": "TARGET_HIT", "action": "EXIT", "reason": f"Target 1 reached at {cur_sym}{latest_price:.2f} (T1 {cur_sym}{t1:.2f}). Book profits or trail SL to entry.", "progress_pct": round(progress_pct, 1), "move_pct": round(move_pct, 2)}
    if product == "INTRADAY" and sq <= local_hhmm <= f"{cfg['close_min']//60:02d}:{cfg['close_min']%60:02d}":
        return {"status": "EXIT_URGENT", "action": "EXIT", "reason": f"Session wind-down ({local_hhmm} {cfg['tz_abbr']}). Exit before {cfg['broker_label']} EOD cutoff.", "progress_pct": round(progress_pct, 1), "move_pct": round(move_pct, 2)}
    if product == "INTRADAY" and elapsed_minutes >= hold_min * 0.75 and progress_pct < 20.0:
        return {"status": "EXIT_EARLY", "action": "EXIT", "reason": f"Dead-money alert: {int(elapsed_minutes)}/{hold_min}m elapsed with only {move_pct:+.2f}% move. Free capital.", "progress_pct": round(progress_pct, 1), "move_pct": round(move_pct, 2)}
    if latest_vwap and ((direction == "LONG" and latest_price < latest_vwap * 0.997) or (direction == "SHORT" and latest_price > latest_vwap * 1.003)):
        return {"status": "WATCH", "action": "CAUTION", "reason": f"Price drifted against VWAP ({cur_sym}{latest_vwap:.2f}). Tighten stop-loss.", "progress_pct": round(progress_pct, 1), "move_pct": round(move_pct, 2)}
    if market_regime and market_regime.get("regime") == "CHOPPY_PROTECT" and progress_pct < 40:
        return {"status": "WATCH", "action": "HOLD", "reason": "Market turned choppy. Keep stop tight; exit if stalled.", "progress_pct": round(progress_pct, 1), "move_pct": round(move_pct, 2)}
    remaining = max(0, int(hold_min - elapsed_minutes))
    return {"status": "HOLD", "action": "HOLD", "reason": f"Thesis intact ({move_pct:+.2f}%). ~{remaining} min remaining in hold window.", "progress_pct": round(progress_pct, 1), "move_pct": round(move_pct, 2)}

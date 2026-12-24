"""Friday — FastAPI server powering the mobile-first IN (NSE) & US (NYSE/NASDAQ) Companion PWA."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .charges import calculate_charges
from .data_provider import (
    YahooMarketProvider,
    clean_symbol,
    get_default_scan_universe,
    get_leaders,
    get_sector,
    get_session_status,
    sanitize_symbol,
)
from .engine import (
    CASE_CATALOG,
    analyze_deep_dive,
    compute_market_regime,
    evaluate_exit_guardian,
    evaluate_intraday_bar,
    evaluate_swing_daily,
)
from .indicators import compute_session_vwap_series
from .markets import MARKET_CONFIG, get_market_cfg, norm_market
from .storage import (
    add_notification,
    capital_for_market,
    delete_paper_trade,
    get_paper_trade,
    get_rules,
    init_db,
    insert_paper_trade,
    list_backtest_runs,
    list_notifications,
    list_paper_trades,
    mark_notifications_read,
    now_iso,
    save_backtest_run,
    save_rules,
    update_paper_trade,
)
from .validator import build_session_replay, run_intraday_backtest, run_swing_backtest

APP_VERSION = "1.1.0"
APP_ENV = os.getenv("FRIDAY_ENV", "dev").strip().lower()
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="Friday — IN & US AI Market Companion", version=APP_VERSION)
provider = YahooMarketProvider()


@app.on_event("startup")
def _startup() -> None:
    init_db()


class PaperTradeCreate(BaseModel):
    market: str = "IN"
    symbol: str
    company_name: Optional[str] = None
    sector: Optional[str] = None
    source: str = "PAPER"
    direction: str
    product: str = "INTRADAY"
    case_id: str
    case_label: str
    horizon_label: str = "30–60 min"
    entry_price: float
    stop_loss: float
    target1: float
    target2: Optional[float] = None
    qty: int = 1
    conviction: int = 70
    hold_minutes: int = 45
    hard_exit_ist: str = "15:10"
    why: Dict[str, Any] = {}


class PaperTradeClose(BaseModel):
    exit_price: Optional[float] = None
    exit_reason: str = "Manual exit"


class BacktestRequest(BaseModel):
    market: str = "IN"
    mode: str = "INTRADAY"
    symbols: List[str] = []
    range_str: Optional[str] = None
    interval: str = "5m"
    capital_per_trade: Optional[float] = None
    max_loss_per_trade_pct: Optional[float] = None
    min_conviction: Optional[int] = None
    min_net_rr: Optional[float] = None
    enabled_cases: Optional[Dict[str, bool]] = None


class ReplayRequest(BaseModel):
    market: str = "IN"
    symbols: List[str] = []
    date_str: Optional[str] = None


def _get_indices_snapshot(market: str = "IN") -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    idx_5m = provider.get_candles(cfg["index_symbol"], range_str="10d", interval="5m", cache_ttl=120, market=mkt)
    idx_1d = provider.get_candles(cfg["index_symbol"], range_str="6mo", interval="1d", cache_ttl=600, market=mkt)
    sec_1d = provider.get_candles(cfg["secondary_index"], range_str="1mo", interval="1d", cache_ttl=600, market=mkt)
    vix_1d = provider.get_candles(cfg["vix_symbol"], range_str="1mo", interval="1d", cache_ttl=600, market=mkt)

    vix_bars = vix_1d.get("bars", [])
    vix_px = vix_bars[-1]["close"] if vix_bars else None
    n_bars_5m = idx_5m.get("bars", [])
    n_bars_1d = idx_1d.get("bars", [])
    s_bars_1d = sec_1d.get("bars", [])

    idx_px = n_bars_5m[-1]["close"] if n_bars_5m else (n_bars_1d[-1]["close"] if n_bars_1d else None)
    idx_prev = n_bars_1d[-2]["close"] if len(n_bars_1d) >= 2 else (idx_5m.get("meta", {}).get("prev_close") or idx_px)
    idx_chg = ((idx_px - idx_prev) / idx_prev * 100.0) if (idx_px and idx_prev) else 0.0

    sec_px = s_bars_1d[-1]["close"] if s_bars_1d else None
    sec_prev = s_bars_1d[-2]["close"] if len(s_bars_1d) >= 2 else sec_px
    sec_chg = ((sec_px - sec_prev) / sec_prev * 100.0) if (sec_px and sec_prev) else 0.0

    regime = compute_market_regime(n_bars_5m[-30:], vix_price=vix_px, market=mkt)

    return {
        "nifty_px": round(idx_px, 2) if idx_px else None,
        "nifty_chg_pct": round(idx_chg, 2),
        "bank_px": round(sec_px, 2) if sec_px else None,
        "bank_chg_pct": round(sec_chg, 2),
        "vix": round(vix_px, 2) if vix_px else None,
        "regime": regime,
        "nifty_5m": n_bars_5m,
        "nifty_1d": n_bars_1d,
        "nifty_map": {f"{b['date']} {b['time']}": b for b in n_bars_5m},
        "last_bar_label": f"{n_bars_5m[-1]['date']} {n_bars_5m[-1]['time']} {cfg['tz_abbr']}" if n_bars_5m else "N/A",
    }


def _is_same_local_day(iso_str: Optional[str], local_day: str, tz: Any) -> bool:
    if not iso_str:
        return False
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            return iso_str.startswith(local_day)
        return dt.astimezone(tz).strftime("%Y-%m-%d") == local_day
    except Exception:
        return iso_str.startswith(local_day)


def _public_cfg(mkt: str) -> Dict[str, Any]:
    c = get_market_cfg(mkt)
    return {k: v for k, v in c.items() if k != "tz"}


@app.get("/health")
def health_check() -> Dict[str, Any]:
    """Lightweight liveness/readiness probe with zero external network calls."""
    return {
        "status": "ok",
        "app": "Friday",
        "version": APP_VERSION,
        "env": APP_ENV,
        "timestamp": now_iso(),
    }


@app.get("/api/markets")
def api_markets() -> Dict[str, Any]:
    return {
        "markets": {
            code: {
                **_public_cfg(code),
                "session": get_session_status(code),
            }
            for code in ("IN", "US")
        }
    }


@app.get("/api/status")
def api_status(market: str = Query("IN")) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    rules = get_rules()
    idx = _get_indices_snapshot(mkt)
    session = get_session_status(mkt)
    notifs = list_notifications(30, market=mkt)
    unread = sum(1 for n in notifs if not n["is_read"])
    open_trades = list_paper_trades("OPEN", market=mkt)
    all_trades = list_paper_trades(market=mkt)
    today_str = datetime.now(cfg["tz"]).strftime("%Y-%m-%d")
    closed_today = [t for t in all_trades if t["status"] == "CLOSED" and _is_same_local_day(t.get("exit_time_iso"), today_str, cfg["tz"])]
    realized_today = sum(t.get("net_pnl", 0.0) for t in closed_today)
    cap = capital_for_market(rules, mkt)
    max_daily_loss = cap * (rules["max_daily_loss_pct"] / 100.0)

    return {
        "app": "Friday",
        "market": mkt,
        "market_cfg": _public_cfg(mkt),
        "session": session,
        "indices": {
            "primary_label": cfg["index_label"],
            "nifty": idx["nifty_px"],
            "nifty_chg_pct": idx["nifty_chg_pct"],
            "secondary_label": cfg["secondary_label"],
            "banknifty": idx["bank_px"],
            "banknifty_chg_pct": idx["bank_chg_pct"],
            "vix": idx["vix"],
            "last_bar_label": idx["last_bar_label"],
        },
        "regime": idx["regime"],
        "unread_notifications": unread,
        "open_trades_count": len(open_trades),
        "realized_today": round(realized_today, 2),
        "max_daily_loss": round(max_daily_loss, 2),
        "daily_lockout": realized_today <= -max_daily_loss and max_daily_loss > 0,
        "universe_count": len(provider.get_universe(mkt)),
        "data_source": f"Yahoo {cfg['label']} (real historical/delayed) + Google News {mkt} RSS",
        "broker_adapter": rules.get("broker_adapter", {}),
    }


@app.get("/api/cases")
def api_cases() -> Dict[str, Any]:
    rules = get_rules()
    enabled = rules.get("enabled_cases", {})
    return {"cases": [{**c, "enabled": enabled.get(c["id"], True)} for c in CASE_CATALOG]}


@app.get("/api/scan")
def api_scan(market: str = Query("IN"), limit: int = Query(18, ge=6, le=34)) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    rules = get_rules()
    session = get_session_status(mkt)
    idx = _get_indices_snapshot(mkt)
    idx_map = idx["nifty_map"]
    idx_1d = idx["nifty_1d"]
    regime = idx["regime"]
    horizon_mode = rules.get("horizon_mode", "BOTH")

    scan_list = get_default_scan_universe(mkt)[:limit]
    intraday_signals: List[Dict[str, Any]] = []
    swing_signals: List[Dict[str, Any]] = []
    watchlist_movers: List[Dict[str, Any]] = []

    def _fetch_one(sym: str) -> Dict[str, Any]:
        comp_name = provider.get_company_name(sym, market=mkt)
        b5 = provider.get_candles(sym, range_str="10d", interval="5m", cache_ttl=150, market=mkt)
        b1d = provider.get_candles(sym, range_str="6mo", interval="1d", cache_ttl=600, market=mkt)
        return {"sym": sym, "comp_name": comp_name, "bars_5m": b5.get("bars", []), "bars_1d": b1d.get("bars", [])}

    fetched: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for f in as_completed([pool.submit(_fetch_one, s) for s in scan_list]):
            try:
                res = f.result()
                fetched[res["sym"]] = res
            except Exception:
                continue

    leaders_map = get_leaders(mkt)
    leader_chg: Dict[str, Any] = {}
    for sec, leaders in leaders_map.items():
        for lsym in leaders:
            bs = (fetched.get(lsym) or {}).get("bars_5m") or []
            if len(bs) >= 7:
                old_c, cur_c = bs[-7]["close"], bs[-1]["close"]
                leader_chg[sec] = (lsym, ((cur_c - old_c) / max(old_c, 1.0)) * 100.0)
                break

    for sym in scan_list:
        item = fetched.get(sym)
        if not item:
            continue
        comp_name = item["comp_name"]
        bars_5m, bars_1d = item["bars_5m"], item["bars_1d"]

        if bars_5m:
            last_date = bars_5m[-1]["date"]
            day_bars = [b for b in bars_5m if b["date"] == last_date]
            chg = ((day_bars[-1]["close"] - day_bars[0]["open"]) / max(day_bars[0]["open"], 1.0)) * 100.0 if day_bars else 0.0
            watchlist_movers.append({
                "market": mkt, "currency_symbol": cfg["symbol_prefix"],
                "symbol": sym, "company_name": comp_name, "sector": get_sector(sym, mkt),
                "price": round(bars_5m[-1]["close"], 2), "chg_pct": round(chg, 2),
                "bar_time": bars_5m[-1]["time"], "bar_date": last_date,
            })

        if horizon_mode in ("BOTH", "INTRADAY") and len(bars_5m) >= 24:
            l_info = leader_chg.get(get_sector(sym, mkt))
            sig = evaluate_intraday_bar(
                sym, bars_5m, len(bars_5m) - 1, idx_map, rules,
                company_name=comp_name,
                leader_symbol=l_info[0] if l_info else None,
                leader_change_pct=l_info[1] if l_info else None,
                market_regime=regime, include_chart=True,
                market=mkt, ignore_cutoff=True,
            )
            if sig:
                intraday_signals.append(sig)

        if horizon_mode in ("BOTH", "SWING") and rules.get("enabled_cases", {}).get("PREMARKET_SWING", True) and len(bars_1d) >= 28:
            sw = evaluate_swing_daily(
                sym, bars_1d, len(bars_1d) - 1, idx_1d, rules,
                company_name=comp_name, include_chart=True, market=mkt,
            )
            if sw:
                swing_signals.append(sw)

    # Sort BEFORE attaching news so top-ranked signals always receive catalysts.
    intraday_signals.sort(key=lambda x: (x["conviction"], x["net_rr"]), reverse=True)
    swing_signals.sort(key=lambda x: (x["conviction"], x["net_rr"]), reverse=True)

    for sig in (intraday_signals[:5] + swing_signals[:5]):
        try:
            news = provider.get_news(sig["symbol"], limit=4, market=mkt)
            if news:
                score = sum(n.get("score", 0) for n in news)
                sig["news"] = {
                    "score": score,
                    "label": "Positive" if score >= 2 else ("Negative" if score <= -2 else "Neutral/Mixed"),
                    "fresh_count": sum(1 for n in news if n.get("age_hours", 999) <= 24),
                    "top": news,
                }
                if score >= 2 and sig["action"] == "BUY":
                    sig["conviction"] = min(95, sig["conviction"] + 5)
                elif score <= -2 and sig["action"] == "SHORT":
                    sig["conviction"] = min(95, sig["conviction"] + 5)
                elif score <= -2 and sig["action"] == "BUY":
                    sig["conviction"] = max(0, sig["conviction"] - 12)
                elif score >= 2 and sig["action"] == "SHORT":
                    sig["conviction"] = max(0, sig["conviction"] - 12)
        except Exception:
            pass

    intraday_signals.sort(key=lambda x: (x["conviction"], x["net_rr"]), reverse=True)
    swing_signals.sort(key=lambda x: (x["conviction"], x["net_rr"]), reverse=True)
    watchlist_movers.sort(key=lambda x: abs(x["chg_pct"]), reverse=True)

    min_n = int(rules.get("notify_min_conviction", 68))
    cur_sym = cfg["symbol_prefix"]
    for sig in (intraday_signals[:3] + swing_signals[:2]):
        if sig["conviction"] >= min_n:
            add_notification({
                "market": mkt, "symbol": sig["symbol"], "action": sig["action"],
                "case_id": sig["case_id"], "case_label": sig["case_label"],
                "title": f"{sig['action']} {sig['symbol']} @ {cur_sym}{sig['entry']}",
                "summary": f"{sig['case_label']} • {sig['conviction']}% conviction • {sig['horizon_label']}",
                "conviction": sig["conviction"], "signal": sig,
            })

    market_news = provider.get_news("MARKET", limit=5, market=mkt)
    return {
        "market": mkt, "market_cfg": _public_cfg(mkt), "session": session, "regime": regime,
        "scanned_count": len(scan_list), "last_bar_label": idx["last_bar_label"],
        "intraday_signals": intraday_signals, "swing_signals": swing_signals,
        "movers": watchlist_movers[:10], "market_news": market_news,
        "honesty_note": (
            f"No forced calls: Friday only shows setups clearing Safety Gate, "
            f"min conviction ({rules['min_conviction']}%), and net R:R after {cfg['charge_label']} ({rules['min_net_rr']}x)."
        ),
    }


@app.get("/api/universe/search")
def api_search_universe(market: str = Query("IN"), q: str = "", limit: int = Query(25, ge=1, le=60)) -> Dict[str, Any]:
    mkt = norm_market(market)
    return {
        "market": mkt,
        "query": q,
        "total_listed": len(provider.get_universe(mkt)),
        "results": provider.search_universe(q, limit=limit, market=mkt),
    }


@app.get("/api/analyze/{symbol}")
def api_analyze_symbol(symbol: str, market: str = Query("IN")) -> Dict[str, Any]:
    mkt = norm_market(market)
    sym = sanitize_symbol(symbol)
    if not sym:
        raise HTTPException(status_code=400, detail="Invalid symbol")
    csym = clean_symbol(sym)
    rules = get_rules()
    idx = _get_indices_snapshot(mkt)
    b5 = provider.get_candles(csym, range_str="10d", interval="5m", cache_ttl=120, market=mkt)
    b1d = provider.get_candles(csym, range_str="6mo", interval="1d", cache_ttl=600, market=mkt)
    news = provider.get_news(csym, limit=6, market=mkt)
    comp_name = provider.get_company_name(csym, market=mkt)

    verdict = analyze_deep_dive(
        csym, comp_name, b5.get("bars", []), b1d.get("bars", []),
        idx["nifty_map"], idx["nifty_1d"], rules, news, idx["regime"], market=mkt,
    )
    return {
        "market": mkt, "symbol": csym, "company_name": comp_name,
        "verdict": verdict, "regime": idx["regime"],
        "meta": b5.get("meta") or b1d.get("meta") or {},
        "last_bar_label": idx["last_bar_label"],
    }


@app.get("/api/paper-trades")
def api_get_paper_trades(market: str = Query("IN")) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    trades = list_paper_trades(market=mkt)
    rules = get_rules()
    idx = _get_indices_snapshot(mkt)
    hhmm = datetime.now(cfg["tz"]).strftime("%H:%M")

    open_pnl, realized_pnl, wins, losses, total_charges = 0.0, 0.0, 0, 0, 0.0
    exit_alerts: List[Dict[str, Any]] = []

    for t in trades:
        t["currency_symbol"] = cfg["symbol_prefix"]
        if t["status"] == "OPEN":
            b5 = provider.get_candles(t["symbol"], range_str="5d", interval="5m", cache_ttl=90, market=mkt)
            bs = b5.get("bars", [])
            px = bs[-1]["close"] if bs else t["entry_price"]
            vwap_now = None
            if bs:
                ld = bs[-1]["date"]
                db = [x for x in bs if x["date"] == ld]
                if db:
                    vwap_now = compute_session_vwap_series(db)[-1]
            calc = calculate_charges(t["entry_price"], px, t["qty"], t["direction"], t["product"], market=mkt)
            t["current_price"] = round(px, 2)
            t["gross_pnl"] = calc["gross_pnl"]
            t["charges"] = calc["total_charges"]
            t["net_pnl"] = calc["net_pnl"]
            open_pnl += calc["net_pnl"]

            try:
                dt_e = datetime.fromisoformat(t["entry_time_iso"])
                elapsed = max(0.0, (datetime.now(dt_e.tzinfo) - dt_e).total_seconds() / 60.0)
            except Exception:
                elapsed = 0.0
            guardian = evaluate_exit_guardian(t, px, vwap_now, hhmm, elapsed, idx["regime"])
            t["guardian"] = guardian
            if guardian["action"] == "EXIT":
                exit_alerts.append({"trade_id": t["id"], "symbol": t["symbol"], **guardian})
        else:
            realized_pnl += t.get("net_pnl", 0.0)
            total_charges += t.get("charges", 0.0)
            wins += 1 if t.get("net_pnl", 0.0) > 0 else 0
            losses += 0 if t.get("net_pnl", 0.0) > 0 else 1

    closed_count = wins + losses
    cap = capital_for_market(rules, mkt)
    return {
        "market": mkt, "currency_symbol": cfg["symbol_prefix"], "trades": trades, "exit_alerts": exit_alerts,
        "stats": {
            "open_count": sum(1 for t in trades if t["status"] == "OPEN"),
            "closed_count": closed_count, "wins": wins, "losses": losses,
            "win_rate_pct": round((wins / closed_count) * 100.0, 1) if closed_count else 0.0,
            "open_net_pnl": round(open_pnl, 2), "realized_net_pnl": round(realized_pnl, 2),
            "total_net_pnl": round(open_pnl + realized_pnl, 2),
            "total_charges_closed": round(total_charges, 2),
            "max_daily_loss": round(cap * (rules["max_daily_loss_pct"] / 100.0), 2),
        },
    }


@app.post("/api/paper-trades")
def api_create_paper_trade(req: PaperTradeCreate) -> Dict[str, Any]:
    data = req.model_dump()
    data["market"] = norm_market(data.get("market"))
    data["symbol"] = clean_symbol(data["symbol"])
    data["direction"] = "LONG" if data["direction"].upper() in ("BUY", "LONG") else "SHORT"
    return {"trade": insert_paper_trade(data)}


@app.post("/api/paper-trades/{trade_id}/close")
def api_close_paper_trade(trade_id: int, req: PaperTradeClose) -> Dict[str, Any]:
    trade = get_paper_trade(trade_id)
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found")
    if trade["status"] == "CLOSED":
        return {"trade": trade}
    mkt = norm_market(trade.get("market", "IN"))
    exit_px = req.exit_price
    if not exit_px:
        b5 = provider.get_candles(trade["symbol"], range_str="5d", interval="5m", cache_ttl=60, market=mkt)
        bs = b5.get("bars", [])
        exit_px = bs[-1]["close"] if bs else trade["entry_price"]

    calc = calculate_charges(trade["entry_price"], float(exit_px), trade["qty"], trade["direction"], trade["product"], market=mkt)
    updated = update_paper_trade(trade_id, {
        "status": "CLOSED", "current_price": round(float(exit_px), 2), "exit_price": round(float(exit_px), 2),
        "exit_time_iso": now_iso(), "exit_reason": req.exit_reason,
        "gross_pnl": calc["gross_pnl"], "charges": calc["total_charges"], "net_pnl": calc["net_pnl"],
    })
    return {"trade": updated, "charges_detail": calc}


@app.delete("/api/paper-trades/{trade_id}")
def api_delete_paper_trade(trade_id: int) -> Dict[str, Any]:
    return {"deleted": delete_paper_trade(trade_id)}


@app.post("/api/validate/backtest")
def api_run_backtest(req: BacktestRequest) -> Dict[str, Any]:
    mkt = norm_market(req.market)
    cfg = get_market_cfg(mkt)
    rules = get_rules()
    if req.capital_per_trade is not None:
        if mkt == "US":
            rules["capital_per_trade_us"] = float(req.capital_per_trade)
        else:
            rules["capital_per_trade"] = float(req.capital_per_trade)
    if req.max_loss_per_trade_pct is not None:
        rules["max_loss_per_trade_pct"] = float(req.max_loss_per_trade_pct)
    if req.min_conviction is not None:
        rules["min_conviction"] = int(req.min_conviction)
    if req.min_net_rr is not None:
        rules["min_net_rr"] = float(req.min_net_rr)
    if req.enabled_cases:
        rules["enabled_cases"].update(req.enabled_cases)

    raw_syms = req.symbols if req.symbols else cfg["default_basket"]
    clean_syms = [clean_symbol(s) for s in raw_syms if s.strip()]
    if not clean_syms:
        raise HTTPException(status_code=400, detail="Provide at least one ticker")

    if req.mode.upper() == "SWING":
        result = run_swing_backtest(provider, clean_syms, rules, range_str=req.range_str or "6mo", market=mkt)
    else:
        iv = req.interval if req.interval in ("5m", "15m") else "5m"
        result = run_intraday_backtest(provider, clean_syms, rules, range_str=req.range_str or "20d", interval=iv, market=mkt)

    save_backtest_run({
        "market": mkt,
        "name": f"{mkt} • {req.mode.upper()} ({len(result['symbols_tested'])} stocks • {result['range']})",
        "mode": req.mode.upper(), "symbols": result["symbols_tested"], "timeframe": result["interval"],
        "params": {"capital": capital_for_market(rules, mkt), "min_conviction": rules["min_conviction"], "min_net_rr": rules["min_net_rr"]},
        "summary": {k: v for k, v in result["summary"].items() if k != "equity_curve"},
    })
    return result


@app.get("/api/validate/history")
def api_backtest_history(market: str = Query("IN")) -> Dict[str, Any]:
    return {"runs": list_backtest_runs(10, market=norm_market(market))}


@app.post("/api/validate/replay")
def api_run_replay(req: ReplayRequest) -> Dict[str, Any]:
    mkt = norm_market(req.market)
    cfg = get_market_cfg(mkt)
    rules = get_rules()
    raw_syms = req.symbols if req.symbols else cfg["default_basket"]
    clean_syms = [clean_symbol(s) for s in raw_syms if s.strip()]
    return build_session_replay(provider, clean_syms, rules, date_str=req.date_str, market=mkt)


@app.get("/api/notifications")
def api_get_notifications(market: str = Query("IN")) -> Dict[str, Any]:
    return {"notifications": list_notifications(40, market=norm_market(market))}


@app.post("/api/notifications/read")
def api_read_notifications(notif_id: Optional[int] = None, market: Optional[str] = None) -> Dict[str, Any]:
    mark_notifications_read(notif_id, market=market)
    return {"ok": True}


@app.get("/api/rules")
def api_get_rules() -> Dict[str, Any]:
    return {"rules": get_rules(), "cases": CASE_CATALOG}


@app.post("/api/rules")
def api_save_rules(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {"rules": save_rules(payload)}


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/manifest.json")
def manifest() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "manifest.json"), media_type="application/manifest+json")


@app.get("/")
def root() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))

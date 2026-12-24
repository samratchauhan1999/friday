"""Zero-look-ahead real historical backtester & session replay engine (IN & US markets)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .charges import calculate_charges
from .data_provider import YahooMarketProvider, clean_symbol, get_leaders, get_sector
from .engine import compute_market_regime, evaluate_intraday_bar, evaluate_swing_daily
from .indicators import compute_session_vwap_series
from .markets import get_market_cfg, norm_market
from .storage import capital_for_market


def _summarize_trades(trades: List[Dict[str, Any]], initial_capital: float) -> Dict[str, Any]:
    total = len(trades)
    if total == 0:
        return {
            "total_trades": 0, "wins": 0, "losses": 0, "win_rate_pct": 0.0,
            "gross_pnl": 0.0, "total_charges": 0.0, "net_pnl": 0.0, "return_pct": 0.0,
            "profit_factor": 0.0, "expectancy_per_trade": 0.0, "max_drawdown": 0.0,
            "max_drawdown_pct": 0.0, "avg_win": 0.0, "avg_loss": 0.0, "avg_hold_bars": 0.0,
            "by_case": [], "by_reason": {},
            "equity_curve": [{"t": "Start", "equity": round(initial_capital, 2), "pnl": 0.0}],
        }

    wins = [t for t in trades if t["net_pnl"] > 0]
    losses = [t for t in trades if t["net_pnl"] <= 0]
    gross_pnl = sum(t["gross_pnl"] for t in trades)
    total_charges = sum(t["charges"] for t in trades)
    net_pnl = sum(t["net_pnl"] for t in trades)
    sum_win = sum(t["net_pnl"] for t in wins)
    sum_loss = abs(sum(t["net_pnl"] for t in losses))
    pf = round(sum_win / sum_loss, 2) if sum_loss > 0 else (9.99 if sum_win > 0 else 0.0)

    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    curve = [{"t": "Start", "equity": round(equity, 2), "pnl": 0.0}]
    by_case_map: Dict[str, Dict[str, Any]] = {}
    by_reason: Dict[str, int] = {}

    for t in trades:
        equity += t["net_pnl"]
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
        curve.append({"t": f"{t['entry_date'][5:]} {t['entry_time']}", "equity": round(equity, 2), "pnl": round(equity - initial_capital, 2)})
        cm = by_case_map.setdefault(t["case_id"], {"case_id": t["case_id"], "case_label": t["case_label"], "trades": 0, "wins": 0, "net_pnl": 0.0, "gross_pnl": 0.0, "charges": 0.0})
        cm["trades"] += 1
        cm["wins"] += 1 if t["net_pnl"] > 0 else 0
        cm["net_pnl"] += t["net_pnl"]
        cm["gross_pnl"] += t["gross_pnl"]
        cm["charges"] += t["charges"]
        er = t["exit_reason_code"]
        by_reason[er] = by_reason.get(er, 0) + 1

    by_case = []
    for cm in by_case_map.values():
        cm["win_rate_pct"] = round((cm["wins"] / max(cm["trades"], 1)) * 100.0, 1)
        cm["net_pnl"] = round(cm["net_pnl"], 2)
        cm["gross_pnl"] = round(cm["gross_pnl"], 2)
        cm["charges"] = round(cm["charges"], 2)
        by_case.append(cm)
    by_case.sort(key=lambda x: x["net_pnl"], reverse=True)

    return {
        "total_trades": total, "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round((len(wins) / total) * 100.0, 1),
        "gross_pnl": round(gross_pnl, 2), "total_charges": round(total_charges, 2),
        "net_pnl": round(net_pnl, 2), "return_pct": round((net_pnl / max(initial_capital, 1.0)) * 100.0, 2),
        "profit_factor": pf, "expectancy_per_trade": round(net_pnl / total, 2),
        "max_drawdown": round(max_dd, 2), "max_drawdown_pct": round((max_dd / max(initial_capital, 1.0)) * 100.0, 2),
        "avg_win": round(sum_win / len(wins), 2) if wins else 0.0,
        "avg_loss": round(-sum_loss / len(losses), 2) if losses else 0.0,
        "avg_hold_bars": round(sum(t["bars_held"] for t in trades) / total, 1),
        "by_case": by_case, "by_reason": by_reason, "equity_curve": curve,
    }


def run_intraday_backtest(
    provider: YahooMarketProvider,
    symbols: List[str],
    rules: Dict[str, Any],
    range_str: str = "20d",
    interval: str = "5m",
    market: str = "IN",
) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    cur_sym = cfg["symbol_prefix"]
    sq_h, sq_m = map(int, cfg["default_squareoff_str"].split(":"))
    sq_min = sq_h * 60 + sq_m
    bar_minutes = 5 if interval == "5m" else (15 if interval == "15m" else 5)

    idx_data = provider.get_candles(cfg["index_symbol"], range_str=range_str, interval=interval, cache_ttl=300, market=mkt)
    idx_bars = idx_data.get("bars", [])
    idx_map = {f"{b['date']} {b['time']}": b for b in idx_bars}

    all_trades: List[Dict[str, Any]] = []
    tested_symbols: List[str] = []
    errors: List[str] = []
    leaders_map = get_leaders(mkt)
    sym_bars_cache: Dict[str, List[Dict[str, Any]]] = {}
    sym_idx_map_cache: Dict[str, Dict[str, int]] = {}

    for raw_sym in symbols[:10]:
        sym = clean_symbol(raw_sym)
        data = provider.get_candles(sym, range_str=range_str, interval=interval, cache_ttl=300, market=mkt)
        bars = data.get("bars", [])
        if len(bars) < 40:
            errors.append(f"{sym}: insufficient real {interval} bars ({len(bars)})")
            continue
        tested_symbols.append(sym)
        sym_bars_cache[sym] = bars
        sym_idx_map_cache[sym] = {f"{b['date']} {b['time']}": idx for idx, b in enumerate(bars)}

    for sym in tested_symbols:
        bars = sym_bars_cache[sym]
        comp_name = provider.get_company_name(sym, market=mkt)
        sec_leaders = leaders_map.get(get_sector(sym, mkt), [])
        open_trade: Optional[Dict[str, Any]] = None
        cooldown_until = 0
        last_trade_date_count: Dict[str, int] = {}

        for i in range(25, len(bars) - 1):
            cur, nxt = bars[i], bars[i + 1]
            if open_trade is not None:
                open_trade["bars_held"] += 1
                direction = open_trade["direction"]
                sl, t1, max_bars = open_trade["stop_loss"], open_trade["target1"], open_trade["max_bars"]
                exit_price, exit_code, exit_reason = None, None, None

                if direction == "LONG":
                    if cur["low"] <= sl:
                        fill_sl = cur["open"] if cur["open"] <= sl else sl
                        exit_price, exit_code, exit_reason = fill_sl, "STOP_LOSS", f"Stop-loss hit at {cur_sym}{fill_sl:.2f}"
                    elif cur["high"] >= t1:
                        exit_price, exit_code, exit_reason = t1, "TARGET_1", f"Target 1 hit at {cur_sym}{t1:.2f}"
                else:
                    if cur["high"] >= sl:
                        fill_sl = cur["open"] if cur["open"] >= sl else sl
                        exit_price, exit_code, exit_reason = fill_sl, "STOP_LOSS", f"Stop-loss hit at {cur_sym}{fill_sl:.2f}"
                    elif cur["low"] <= t1:
                        exit_price, exit_code, exit_reason = t1, "TARGET_1", f"Target 1 hit at {cur_sym}{t1:.2f}"

                if exit_price is None and cur["date"] != open_trade["entry_date"]:
                    exit_price, exit_code, exit_reason = cur["open"], "EOD_EXIT", "Closed at session boundary"
                elif exit_price is None and cur["minute_of_day"] >= sq_min:
                    exit_price, exit_code, exit_reason = cur["close"], "EOD_SQUAREOFF", f"{cfg['default_squareoff_str']} {cfg['tz_abbr']} forced exit"
                elif exit_price is None and open_trade["bars_held"] >= max_bars:
                    exit_price, exit_code, exit_reason = cur["close"], "TIME_STOP", f"Hold time limit ({max_bars * bar_minutes} min) reached"

                if exit_price is not None:
                    calc = calculate_charges(open_trade["entry_price"], exit_price, open_trade["qty"], direction=direction, product="INTRADAY", market=mkt)
                    all_trades.append({
                        "market": mkt, "currency_symbol": cur_sym, "symbol": sym, "company_name": comp_name,
                        "direction": direction, "action": open_trade["action"],
                        "case_id": open_trade["case_id"], "case_label": open_trade["case_label"],
                        "conviction": open_trade["conviction"],
                        "entry_date": open_trade["entry_date"], "entry_time": open_trade["entry_time"],
                        "exit_date": cur["date"], "exit_time": cur["time"],
                        "entry_price": round(open_trade["entry_price"], 2), "exit_price": round(exit_price, 2),
                        "stop_loss": round(sl, 2), "target1": round(t1, 2), "qty": open_trade["qty"],
                        "bars_held": open_trade["bars_held"], "hold_minutes_actual": open_trade["bars_held"] * bar_minutes,
                        "exit_reason_code": exit_code, "exit_reason": exit_reason,
                        "gross_pnl": calc["gross_pnl"], "charges": calc["total_charges"], "net_pnl": calc["net_pnl"],
                        "why": open_trade["why"],
                    })
                    open_trade = None
                    cooldown_until = i + 4
                continue

            if i < cooldown_until or last_trade_date_count.get(cur["date"], 0) >= 2 or cur["date"] != nxt["date"]:
                continue

            n_slice = [b for b in idx_bars if b["ts"] <= cur["ts"]][-20:]
            regime = compute_market_regime(n_slice, market=mkt)
            leader_sym, leader_chg = None, None
            key = f"{cur['date']} {cur['time']}"
            for lsym in sec_leaders:
                if lsym != sym and lsym in sym_bars_cache and key in sym_idx_map_cache[lsym]:
                    lidx = sym_idx_map_cache[lsym][key]
                    if lidx >= 6:
                        old_c = sym_bars_cache[lsym][lidx - 6]["close"]
                        cur_c = sym_bars_cache[lsym][lidx]["close"]
                        leader_sym = lsym
                        leader_chg = ((cur_c - old_c) / max(old_c, 1.0)) * 100.0
                        break
            sig = evaluate_intraday_bar(
                sym, bars, i, idx_map, rules, company_name=comp_name,
                leader_symbol=leader_sym, leader_change_pct=leader_chg,
                market_regime=regime, include_chart=False, market=mkt,
            )
            if sig and sig["action"] in ("BUY", "SHORT"):
                fill_entry = nxt["open"]
                sl_dist = abs(sig["entry"] - sig["stop_loss"])
                t1_dist = abs(sig["target1"] - sig["entry"])
                c_slice = bars[max(0, i - 24): min(len(bars), i + 1)]
                same_day_c = [b for b in c_slice if b["date"] == cur["date"]]
                vw = compute_session_vwap_series(same_day_c) if same_day_c else []
                sig["chart_bars"] = [
                    {"t": b["time"], "o": b["open"], "h": b["high"], "l": b["low"], "c": b["close"], "v": b["volume"], "vw": round(vw[idx], 2) if idx < len(vw) else None}
                    for idx, b in enumerate(same_day_c if len(same_day_c) >= 10 else c_slice)
                ]
                open_trade = {
                    "action": sig["action"], "direction": sig["direction"],
                    "case_id": sig["case_id"], "case_label": sig["case_label"],
                    "conviction": sig["conviction"], "entry_date": nxt["date"], "entry_time": nxt["time"],
                    "entry_price": fill_entry,
                    "stop_loss": fill_entry - sl_dist if sig["action"] == "BUY" else fill_entry + sl_dist,
                    "target1": fill_entry + t1_dist if sig["action"] == "BUY" else fill_entry - t1_dist,
                    "qty": sig["qty"], "bars_held": 0, "max_bars": max(4, int(sig["hold_minutes"] / bar_minutes) + 2),
                    "why": sig,
                }
                last_trade_date_count[cur["date"]] = last_trade_date_count.get(cur["date"], 0) + 1

    all_trades.sort(key=lambda x: (x["entry_date"], x["entry_time"]))
    cap = capital_for_market(rules, mkt)
    return {
        "market": mkt, "currency_symbol": cur_sym, "initial_capital": cap,
        "mode": "INTRADAY", "range": range_str, "interval": interval,
        "symbols_tested": tested_symbols, "errors": errors,
        "data_note": f"Real {cfg['label']} candles via Yahoo Finance. Next-bar open fill, conservative SL-before-target, {cfg['charge_label']} deducted.",
        "summary": _summarize_trades(all_trades, cap),
        "trades": list(reversed(all_trades))[:120],
    }


def run_swing_backtest(
    provider: YahooMarketProvider,
    symbols: List[str],
    rules: Dict[str, Any],
    range_str: str = "6mo",
    market: str = "IN",
) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    cur_sym = cfg["symbol_prefix"]
    idx_data = provider.get_candles(cfg["index_symbol"], range_str=range_str, interval="1d", cache_ttl=600, market=mkt)
    idx_daily = idx_data.get("bars", [])

    all_trades: List[Dict[str, Any]] = []
    tested_symbols: List[str] = []
    errors: List[str] = []

    for raw_sym in symbols[:12]:
        sym = clean_symbol(raw_sym)
        data = provider.get_candles(sym, range_str=range_str, interval="1d", cache_ttl=600, market=mkt)
        bars = data.get("bars", [])
        if len(bars) < 35:
            errors.append(f"{sym}: insufficient daily bars ({len(bars)})")
            continue
        tested_symbols.append(sym)
        comp_name = provider.get_company_name(sym, market=mkt)
        open_trade: Optional[Dict[str, Any]] = None
        cooldown_until = 0

        for i in range(26, len(bars) - 1):
            cur, nxt = bars[i], bars[i + 1]
            if open_trade is not None:
                open_trade["bars_held"] += 1
                sl, t1 = open_trade["stop_loss"], open_trade["target1"]
                exit_price, exit_code, exit_reason = None, None, None
                if cur["low"] <= sl:
                    fill_sl = cur["open"] if cur["open"] <= sl else sl
                    exit_price, exit_code, exit_reason = fill_sl, "STOP_LOSS", f"Swing SL hit at {cur_sym}{fill_sl:.2f}"
                elif cur["high"] >= t1:
                    exit_price, exit_code, exit_reason = t1, "TARGET_1", f"Swing Target 1 hit at {cur_sym}{t1:.2f}"
                elif open_trade["bars_held"] >= 6:
                    exit_price, exit_code, exit_reason = cur["close"], "TIME_STOP", "6-day max swing hold reached"

                if exit_price is not None:
                    calc = calculate_charges(open_trade["entry_price"], exit_price, open_trade["qty"], direction="LONG", product="DELIVERY", market=mkt)
                    all_trades.append({
                        "market": mkt, "currency_symbol": cur_sym, "symbol": sym, "company_name": comp_name,
                        "direction": "LONG", "action": "BUY", "case_id": "PREMARKET_SWING", "case_label": "8 AM Swing Outperformer",
                        "conviction": open_trade["conviction"], "entry_date": open_trade["entry_date"], "entry_time": "OPEN",
                        "exit_date": cur["date"], "exit_time": "CLOSE",
                        "entry_price": round(open_trade["entry_price"], 2), "exit_price": round(exit_price, 2),
                        "stop_loss": round(sl, 2), "target1": round(t1, 2), "qty": open_trade["qty"],
                        "bars_held": open_trade["bars_held"], "hold_minutes_actual": open_trade["bars_held"] * 375,
                        "exit_reason_code": exit_code, "exit_reason": exit_reason,
                        "gross_pnl": calc["gross_pnl"], "charges": calc["total_charges"], "net_pnl": calc["net_pnl"],
                        "why": open_trade["why"],
                    })
                    open_trade = None
                    cooldown_until = i + 2
                continue

            if i < cooldown_until:
                continue
            sig = evaluate_swing_daily(sym, bars, i, idx_daily, rules, company_name=comp_name, include_chart=True, market=mkt)
            if sig and sig["action"] == "BUY":
                fill_entry = nxt["open"]
                sl_dist = abs(sig["entry"] - sig["stop_loss"])
                t1_dist = abs(sig["target1"] - sig["entry"])
                open_trade = {
                    "conviction": sig["conviction"], "entry_date": nxt["date"], "entry_price": fill_entry,
                    "stop_loss": fill_entry - sl_dist, "target1": fill_entry + t1_dist,
                    "qty": sig["qty"], "bars_held": 0, "why": sig,
                }

    all_trades.sort(key=lambda x: x["entry_date"])
    cap = capital_for_market(rules, mkt)
    return {
        "market": mkt, "currency_symbol": cur_sym, "initial_capital": cap,
        "mode": "SWING", "range": range_str, "interval": "1d",
        "symbols_tested": tested_symbols, "errors": errors,
        "data_note": f"Real {cfg['label']} daily candles via Yahoo Finance. 8 AM signal enters next open; {cfg['charge_label']} deducted.",
        "summary": _summarize_trades(all_trades, cap),
        "trades": list(reversed(all_trades))[:120],
    }


def build_session_replay(
    provider: YahooMarketProvider,
    symbols: List[str],
    rules: Dict[str, Any],
    date_str: Optional[str] = None,
    market: str = "IN",
) -> Dict[str, Any]:
    mkt = norm_market(market)
    cfg = get_market_cfg(mkt)
    idx_data = provider.get_candles(cfg["index_symbol"], range_str="15d", interval="5m", cache_ttl=300, market=mkt)
    idx_bars = idx_data.get("bars", [])
    if not idx_bars:
        return {"error": f"No real {cfg['label']} 5m bars available for replay."}

    available_dates = sorted({b["date"] for b in idx_bars})
    target_date = date_str if (date_str in available_dates) else available_dates[-1]
    idx_map = {f"{b['date']} {b['time']}": b for b in idx_bars}
    day_idx = [b for b in idx_bars if b["date"] == target_date]

    sym_bars: Dict[str, List[Dict[str, Any]]] = {}
    sym_names: Dict[str, str] = {}
    sym_idx_map: Dict[str, Dict[str, int]] = {}
    for s in symbols[:6]:
        cs = clean_symbol(s)
        d = provider.get_candles(cs, range_str="15d", interval="5m", cache_ttl=300, market=mkt)
        bs = d.get("bars", [])
        if len(bs) >= 30:
            sym_bars[cs] = bs
            sym_names[cs] = provider.get_company_name(cs, market=mkt)
            sym_idx_map[cs] = {f"{b['date']} {b['time']}": idx for idx, b in enumerate(bs)}

    leaders_map = get_leaders(mkt)
    frames: List[Dict[str, Any]] = []
    fired_keys = set()
    relaxed = dict(rules)
    relaxed["min_conviction"] = max(55, int(rules.get("min_conviction", 60)) - 4)

    for step, nb in enumerate(day_idx):
        key = f"{nb['date']} {nb['time']}"
        n_hist = [b for b in idx_bars if b["ts"] <= nb["ts"]][-25:]
        regime = compute_market_regime(n_hist, market=mkt)
        prices: Dict[str, Dict[str, Any]] = {}
        events: List[Dict[str, Any]] = []

        leader_chg: Dict[str, Any] = {}
        for sec, leaders in leaders_map.items():
            for lsym in leaders:
                if lsym in sym_bars and key in sym_idx_map[lsym]:
                    lidx = sym_idx_map[lsym][key]
                    if lidx >= 6:
                        old_c = sym_bars[lsym][lidx - 6]["close"]
                        cur_c = sym_bars[lsym][lidx]["close"]
                        leader_chg[sec] = (lsym, ((cur_c - old_c) / max(old_c, 1)) * 100.0)
                        break

        for cs, bs in sym_bars.items():
            idx = sym_idx_map[cs].get(key)
            if idx is None:
                continue
            b = bs[idx]
            day_open = next((x["open"] for x in bs if x["date"] == target_date), b["open"])
            chg = ((b["close"] - day_open) / max(day_open, 1.0)) * 100.0
            prices[cs] = {"close": round(b["close"], 2), "chg_pct": round(chg, 2), "vol": b.get("volume", 0)}
            if step >= 3:
                l_info = leader_chg.get(get_sector(cs, mkt))
                sig = evaluate_intraday_bar(
                    cs, bs, idx, idx_map, relaxed,
                    company_name=sym_names[cs],
                    leader_symbol=l_info[0] if l_info else None,
                    leader_change_pct=l_info[1] if l_info else None,
                    market_regime=regime, include_chart=True, market=mkt,
                )
                if sig and sig["action"] in ("BUY", "SHORT"):
                    dedup = f"{cs}:{sig['case_id']}:{sig['action']}"
                    if dedup not in fired_keys:
                        fired_keys.add(dedup)
                        events.append(sig)

        n_open = day_idx[0]["open"]
        frames.append({
            "time": nb["time"], "date": target_date, "tz_abbr": cfg["tz_abbr"],
            "nifty": round(nb["close"], 2), "index_label": cfg["index_label"],
            "nifty_chg_pct": round(((nb["close"] - n_open) / max(n_open, 1.0)) * 100.0, 2),
            "regime": regime, "prices": prices, "events": events,
        })

    return {
        "market": mkt, "currency_symbol": cfg["symbol_prefix"], "tz_abbr": cfg["tz_abbr"],
        "index_label": cfg["index_label"], "date": target_date,
        "available_dates": available_dates[-10:], "symbols": list(sym_bars.keys()),
        "frames": frames, "total_events": sum(len(f["events"]) for f in frames),
    }

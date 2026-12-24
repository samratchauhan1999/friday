"""Pure-Python quantitative technical & microstructure indicators for Friday.

Includes time-of-day normalized RVOL, session VWAP + slope, Opening Range
Breakout levels, relative strength vs Nifty 50, wick rejection ratios,
efficiency/chop ratio, and NR/range compression detection.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple


def ema(values: List[float], period: int) -> List[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def sma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period or period <= 0:
        return None
    return sum(values[-period:]) / period


def rsi(closes: List[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains, losses = 0.0, 0.0
    for i in range(-period, 0):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses += -diff
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    rs = (gains / period) / (losses / period)
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def atr(bars: List[Dict[str, Any]], period: int = 14) -> float:
    if len(bars) < 2:
        return max(bars[-1]["high"] - bars[-1]["low"], bars[-1]["close"] * 0.004) if bars else 1.0
    trs: List[float] = []
    start = max(1, len(bars) - period)
    for i in range(start, len(bars)):
        b, prev = bars[i], bars[i - 1]
        tr = max(
            b["high"] - b["low"],
            abs(b["high"] - prev["close"]),
            abs(b["low"] - prev["close"]),
        )
        trs.append(tr)
    val = sum(trs) / max(len(trs), 1)
    return max(val, bars[-1]["close"] * 0.001)


def session_bars_by_date(bars: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for b in bars:
        grouped.setdefault(b["date"], []).append(b)
    return grouped


def compute_session_vwap_series(session_bars: List[Dict[str, Any]]) -> List[float]:
    cum_pv = 0.0
    cum_v = 0.0
    out: List[float] = []
    for b in session_bars:
        tp = (b["high"] + b["low"] + b["close"]) / 3.0
        vol = max(float(b.get("volume", 0)), 1.0)
        cum_pv += tp * vol
        cum_v += vol
        out.append(cum_pv / cum_v)
    return out


def time_of_day_rvol(
    all_bars_up_to_idx: List[Dict[str, Any]],
    current_idx: int,
    lookback_days: int = 15,
) -> float:
    """Compare current bar's volume to the SAME minute-of-day average over prior days.

    Solves the classic mistake of getting fooled by the 9:15-9:30 AM opening rush.
    """
    cur = all_bars_up_to_idx[current_idx]
    cur_date = cur["date"]
    cur_min = cur["minute_of_day"]
    cur_vol = float(cur.get("volume", 0))
    if cur_vol <= 0:
        return 1.0

    hist_vols: List[float] = []
    seen_dates = set()
    for i in range(current_idx - 1, -1, -1):
        b = all_bars_up_to_idx[i]
        if b["date"] == cur_date:
            continue
        if abs(b["minute_of_day"] - cur_min) <= 5 and b["date"] not in seen_dates:
            v = float(b.get("volume", 0))
            if v > 0:
                hist_vols.append(v)
                seen_dates.add(b["date"])
                if len(hist_vols) >= lookback_days:
                    break

    if len(hist_vols) >= 3:
        avg_v = sum(hist_vols) / len(hist_vols)
        return round(cur_vol / max(avg_v, 1.0), 2)

    # Fallback: compare to recent session rolling avg if fewer historical days
    recent = [float(b.get("volume", 0)) for b in all_bars_up_to_idx[max(0, current_idx - 20):current_idx] if b.get("volume", 0) > 0]
    if not recent:
        return 1.0
    return round(cur_vol / max(sum(recent) / len(recent), 1.0), 2)


def efficiency_ratio(closes: List[float], period: int = 12) -> float:
    """Kaufman Efficiency Ratio: 1.0 = clean directional trend, 0.0 = pure chop."""
    if len(closes) < period + 1:
        return 0.5
    segment = closes[-(period + 1):]
    net_move = abs(segment[-1] - segment[0])
    total_path = sum(abs(segment[i] - segment[i - 1]) for i in range(1, len(segment)))
    if total_path == 0:
        return 0.0
    return round(net_move / total_path, 3)


def wick_metrics(bar: Dict[str, Any]) -> Dict[str, float]:
    rng = max(bar["high"] - bar["low"], 0.01)
    body = abs(bar["close"] - bar["open"])
    upper_wick = bar["high"] - max(bar["open"], bar["close"])
    lower_wick = min(bar["open"], bar["close"]) - bar["low"]
    return {
        "range": rng,
        "body_pct": round(body / rng, 3),
        "upper_wick_pct": round(upper_wick / rng, 3),
        "lower_wick_pct": round(lower_wick / rng, 3),
        "bullish": bar["close"] >= bar["open"],
    }


def opening_range(session_bars: List[Dict[str, Any]], bars_count: int = 3) -> Tuple[float, float]:
    """First 15 min opening range on 5m bars (3 bars = 9:15..9:30)."""
    subset = session_bars[:bars_count]
    if not subset:
        return (0.0, 0.0)
    return (max(b["high"] for b in subset), min(b["low"] for b in subset))


def price_change_pct(bars: List[Dict[str, Any]], lookback: int) -> float:
    if len(bars) <= lookback:
        return 0.0
    old = bars[-(lookback + 1)]["close"]
    cur = bars[-1]["close"]
    if old <= 0:
        return 0.0
    return round(((cur - old) / old) * 100.0, 3)


def volume_pressure(bars: List[Dict[str, Any]], lookback: int = 6) -> float:
    """Order-flow proxy: +1.0 = all aggressive buying pressure, -1.0 = all selling."""
    subset = bars[-lookback:] if len(bars) >= lookback else bars
    buy_v, sell_v = 0.0, 0.0
    for b in subset:
        rng = max(b["high"] - b["low"], 0.0001)
        pos = (b["close"] - b["low"]) / rng  # 0..1 close position within bar
        v = max(float(b.get("volume", 0)), 1.0)
        buy_v += v * pos
        sell_v += v * (1.0 - pos)
    tot = buy_v + sell_v
    if tot <= 0:
        return 0.0
    return round((buy_v - sell_v) / tot, 3)


def compression_ratio(bars: List[Dict[str, Any]], short_n: int = 5, long_n: int = 20) -> float:
    """Measures volatility squeeze (<0.70 means tightly coiled, ready for expansion)."""
    if len(bars) < long_n:
        return 1.0
    avg_short = sum((b["high"] - b["low"]) / max(b["close"], 0.01) for b in bars[-short_n:]) / short_n
    avg_long = sum((b["high"] - b["low"]) / max(b["close"], 0.01) for b in bars[-long_n:]) / long_n
    if avg_long <= 0:
        return 1.0
    return round(avg_short / avg_long, 2)


def align_index_change(
    index_bars_by_ts: Dict[str, Dict[str, Any]],
    date_str: str,
    start_time: str,
    end_time: str,
) -> Optional[float]:
    b1 = index_bars_by_ts.get(f"{date_str} {start_time}")
    b2 = index_bars_by_ts.get(f"{date_str} {end_time}")
    if not b1 or not b2 or b1["close"] <= 0:
        return None
    return round(((b2["close"] - b1["close"]) / b1["close"]) * 100.0, 3)


def stddev(vals: List[float]) -> float:
    if len(vals) < 2:
        return 0.0
    m = sum(vals) / len(vals)
    return math.sqrt(sum((x - m) ** 2 for x in vals) / len(vals))

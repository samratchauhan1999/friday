"""Pluggable IN (NSE) & US (NYSE/NASDAQ) data provider adapter.

Uses real Yahoo Finance OHLCV candles, NSE EQUITY_L.csv (all 2,659 listed
Indian equities), curated US leaders + live Yahoo US ticker search, and
locale-matched Google News RSS feeds with SQLite caching.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .markets import (
    IST,
    US_COMPANY_NAMES,
    US_DEFAULT_SCAN_UNIVERSE,
    US_SECTOR_LEADERS,
    US_SECTOR_MAP,
    get_market_cfg,
    get_market_session_status,
    norm_market,
)
from .storage import cache_get, cache_set

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

EQUITY_CSV_CACHE = Path(__file__).resolve().parent.parent / "data" / "nse_equity_list.json"

SECTOR_MAP: Dict[str, str] = {
    "RELIANCE": "Energy", "ONGC": "Energy", "BPCL": "Energy", "IOC": "Energy",
    "NTPC": "Power", "POWERGRID": "Power", "TATAPOWER": "Power",
    "HDFCBANK": "Banking", "ICICIBANK": "Banking", "SBIN": "Banking",
    "AXISBANK": "Banking", "KOTAKBANK": "Banking", "INDUSINDBK": "Banking",
    "BANKBARODA": "Banking", "PNB": "Banking",
    "BAJFINANCE": "Finance", "BAJAJFINSV": "Finance", "JIOFIN": "Finance",
    "TCS": "IT", "INFY": "IT", "HCLTECH": "IT", "WIPRO": "IT",
    "TECHM": "IT", "LTIM": "IT", "PERSISTENT": "IT",
    "MARUTI": "Auto", "TATAMOTORS": "Auto", "M&M": "Auto", "BAJAJ-AUTO": "Auto",
    "HEROMOTOCO": "Auto", "EICHERMOT": "Auto",
    "SUNPHARMA": "Pharma", "DRREDDY": "Pharma", "CIPLA": "Pharma",
    "DIVISLAB": "Pharma", "LUPIN": "Pharma",
    "TATASTEEL": "Metals", "HINDALCO": "Metals", "JSWSTEEL": "Metals",
    "VEDL": "Metals", "COALINDIA": "Metals",
    "ITC": "FMCG", "HINDUNILVR": "FMCG", "NESTLEIND": "FMCG",
    "BRITANNIA": "FMCG", "TATACONSUM": "FMCG",
    "LT": "Infra", "ADANIENT": "Infra", "ADANIPORTS": "Infra",
    "ULTRACEMCO": "Cement", "GRASIM": "Cement", "BHARTIARTL": "Telecom",
    "TITAN": "Consumer", "TRENT": "Consumer", "ASIANPAINT": "Consumer",
    "BEL": "Defence", "HAL": "Defence", "ZOMATO": "Internet", "DMART": "Retail",
}

SECTOR_LEADERS: Dict[str, List[str]] = {
    "Banking": ["HDFCBANK", "ICICIBANK", "SBIN"],
    "IT": ["TCS", "INFY", "HCLTECH"],
    "Auto": ["MARUTI", "M&M", "TATAMOTORS"],
    "Energy": ["RELIANCE", "ONGC"],
    "Metals": ["TATASTEEL", "HINDALCO", "JSWSTEEL"],
    "Pharma": ["SUNPHARMA", "DRREDDY"],
    "FMCG": ["ITC", "HINDUNILVR"],
    "Infra": ["LT", "ADANIPORTS"],
    "Finance": ["BAJFINANCE", "BAJAJFINSV"],
    "Power": ["NTPC", "TATAPOWER"],
    "Defence": ["HAL", "BEL"],
}

DEFAULT_SCAN_UNIVERSE: List[str] = [
    "RELIANCE", "HDFCBANK", "ICICIBANK", "SBIN", "TCS", "INFY", "HCLTECH",
    "BHARTIARTL", "LT", "ITC", "M&M", "MARUTI", "BAJFINANCE", "SUNPHARMA",
    "TATASTEEL", "HINDALCO", "AXISBANK", "KOTAKBANK", "NTPC", "TATAPOWER",
    "BEL", "HAL", "TRENT", "TITAN", "ADANIPORTS", "ADANIENT", "CIPLA",
    "JSWSTEEL", "WIPRO", "TECHM", "BANKBARODA", "ONGC", "COALINDIA",
]

POSITIVE_WORDS = (
    "surge", "rally", "jump", "beats", "beat", "profit rises", "order win", "wins order",
    "bagged", "bags", "upgrade", "buy rating", "record high", "breakout", "growth",
    "outperform", "expands", "expansion", "strong q", "raises guidance", "dividend",
    "stake buy", "approval", "launch", "partnership", "deal", "positive", "bullish",
    "soars", "gains", "recovery", "turnaround", "ebitda rises", "margin improves",
)

NEGATIVE_WORDS = (
    "plunge", "slump", "falls", "drop", "tumbles", "misses", "miss", "loss widens",
    "downgrade", "sell rating", "penalty", "probe", "sebi notice", "raid", "fraud",
    "pledge", "resigns", "resignation", "weak q", "cuts guidance", "fire", "shutdown",
    "recall", "blocks", "stake sale", "offer for sale", "ofs", "bearish", "concern",
    "warning", "margin pressure", "crash", "decline", "lawsuit", "default", "ban",
)

CATALYST_TAGS = {
    "EARNINGS": ("q1", "q2", "q3", "q4", "results", "profit", "revenue", "ebitda", "earnings"),
    "ORDER/DEAL": ("order", "contract", "bagged", "deal", "mou", "acquisition", "merger"),
    "RATING": ("upgrade", "downgrade", "target price", "analyst", "jefferies", "morgan", "clsa", "goldman"),
    "REGULATORY": ("sebi", "sec", "fda", "rbi", "penalty", "notice", "approval", "usfda", "court", "tax"),
    "BLOCK/STAKE": ("bulk deal", "block deal", "stake", "ofs", "promoter", "fii", "dii", "insider"),
}


def to_yahoo_symbol(symbol: str, market: str = "IN") -> str:
    s = symbol.strip().upper()
    if s.startswith("^") or s.endswith(".NS") or s.endswith(".BO"):
        return s
    return s if norm_market(market) == "US" else f"{s}.NS"


def clean_symbol(symbol: str) -> str:
    s = symbol.strip().upper()
    return s.replace(".NS", "").replace(".BO", "")


def get_sector(symbol: str, market: str = "IN") -> str:
    cs = clean_symbol(symbol)
    if norm_market(market) == "US":
        return US_SECTOR_MAP.get(cs, "US Equity")
    return SECTOR_MAP.get(cs, "Broad NSE")


def get_leaders(market: str = "IN") -> Dict[str, List[str]]:
    return US_SECTOR_LEADERS if norm_market(market) == "US" else SECTOR_LEADERS


def get_default_scan_universe(market: str = "IN") -> List[str]:
    return US_DEFAULT_SCAN_UNIVERSE if norm_market(market) == "US" else DEFAULT_SCAN_UNIVERSE


def get_session_status(market: str = "IN", dt: Optional[datetime] = None) -> Dict[str, Any]:
    return get_market_session_status(market=market, dt=dt)


class DataAdapter(ABC):
    adapter_name: str = "BASE"

    @abstractmethod
    def get_candles(self, symbol: str, range_str: str = "10d", interval: str = "5m", market: str = "IN") -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def get_universe(self, market: str = "IN") -> List[Dict[str, str]]:
        raise NotImplementedError

    @abstractmethod
    def get_news(self, symbol: str, limit: int = 6, market: str = "IN") -> List[Dict[str, Any]]:
        raise NotImplementedError


def _http_get(url: str, timeout: int = 10, accept: str = "*/*") -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": accept, "Accept-Language": "en-US,en;q=0.9"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


class YahooMarketProvider(DataAdapter):
    """Unified real OHLCV, universe, and news provider for both India (NSE) and US (NYSE/NASDAQ)."""

    adapter_name = "YAHOO_DELAYED"

    def get_candles(
        self,
        symbol: str,
        range_str: str = "10d",
        interval: str = "5m",
        cache_ttl: Optional[int] = None,
        market: str = "IN",
    ) -> Dict[str, Any]:
        mkt = norm_market(market)
        cfg = get_market_cfg(mkt)
        tz = cfg["tz"]
        ysym = to_yahoo_symbol(symbol, market=mkt)
        if cache_ttl is None:
            cache_ttl = 90 if interval in ("1m", "2m", "5m") and range_str in ("1d", "5d", "10d") else 600
        ckey = f"candles:{mkt}:{ysym}:{range_str}:{interval}"
        now_ts = time.time()
        cached = cache_get(ckey, now_ts)
        if cached:
            return json.loads(cached)

        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/"
            f"{urllib.parse.quote(ysym)}?range={range_str}&interval={interval}&includePrePost=false"
        )
        try:
            raw = _http_get(url, timeout=10, accept="application/json")
            data = json.loads(raw.decode("utf-8"))
            result = (data.get("chart") or {}).get("result")
            if not result:
                return {"symbol": clean_symbol(symbol), "market": mkt, "yahoo_symbol": ysym, "bars": [], "meta": {}, "error": "No chart data"}
            res = result[0]
            meta = res.get("meta") or {}
            timestamps = res.get("timestamp") or []
            quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
            opens = quote.get("open") or []
            highs = quote.get("high") or []
            lows = quote.get("low") or []
            closes = quote.get("close") or []
            volumes = quote.get("volume") or []

            bars: List[Dict[str, Any]] = []
            for i, ts in enumerate(timestamps):
                o = opens[i] if i < len(opens) else None
                h = highs[i] if i < len(highs) else None
                l = lows[i] if i < len(lows) else None
                c = closes[i] if i < len(closes) else None
                v = volumes[i] if i < len(volumes) else 0
                if o is None or h is None or l is None or c is None or c <= 0 or h <= 0 or l <= 0:
                    continue
                dt_loc = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(tz)
                bars.append({
                    "ts": int(ts),
                    "iso": dt_loc.isoformat(),
                    "date": dt_loc.strftime("%Y-%m-%d"),
                    "time": dt_loc.strftime("%H:%M"),
                    "minute_of_day": dt_loc.hour * 60 + dt_loc.minute,
                    "open": round(float(o), 2),
                    "high": round(float(h), 2),
                    "low": round(float(l), 2),
                    "close": round(float(c), 2),
                    "volume": int(v or 0),
                })

            payload = {
                "symbol": clean_symbol(symbol),
                "market": mkt,
                "yahoo_symbol": ysym,
                "interval": interval,
                "range": range_str,
                "source": f"Yahoo {cfg['label']} (real historical/delayed OHLCV)",
                "meta": {
                    "price": meta.get("regularMarketPrice"),
                    "prev_close": meta.get("chartPreviousClose") or meta.get("previousClose"),
                    "exchange": meta.get("exchangeName", mkt),
                    "currency": meta.get("currency", cfg["currency"]),
                    "fifty_two_week_high": meta.get("fiftyTwoWeekHigh"),
                    "fifty_two_week_low": meta.get("fiftyTwoWeekLow"),
                },
                "bars": bars,
                "fetched_at": datetime.now(tz).isoformat(),
            }
            if bars:
                cache_set(ckey, json.dumps(payload), now_ts + cache_ttl)
            return payload
        except Exception as exc:
            stale = cache_get(ckey, 0)
            if stale:
                out = json.loads(stale)
                out["stale"] = True
                return out
            return {"symbol": clean_symbol(symbol), "market": mkt, "yahoo_symbol": ysym, "bars": [], "meta": {}, "error": str(exc)}

    def get_universe(self, market: str = "IN") -> List[Dict[str, str]]:
        if norm_market(market) == "US":
            return [
                {
                    "symbol": sym,
                    "name": US_COMPANY_NAMES.get(sym, sym),
                    "sector": US_SECTOR_MAP.get(sym, "US Equity"),
                    "series": "US",
                    "core": sym in US_DEFAULT_SCAN_UNIVERSE,
                }
                for sym in sorted(US_COMPANY_NAMES.keys())
            ]

        if EQUITY_CSV_CACHE.exists():
            try:
                if time.time() - EQUITY_CSV_CACHE.stat().st_mtime < 7 * 86400:
                    return json.loads(EQUITY_CSV_CACHE.read_text(encoding="utf-8"))
            except Exception:
                pass

        try:
            raw = _http_get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv", timeout=12, accept="text/csv")
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8", errors="ignore")))
            items: List[Dict[str, str]] = []
            for row in reader:
                sym = (row.get("SYMBOL") or "").strip().upper()
                name = (row.get("NAME OF COMPANY") or "").strip()
                series = (row.get("SERIES") or "").strip().upper()
                if not sym or series not in ("EQ", "BE", ""):
                    continue
                items.append({
                    "symbol": sym,
                    "name": name or sym,
                    "sector": SECTOR_MAP.get(sym, "Broad NSE"),
                    "series": series or "EQ",
                    "core": sym in SECTOR_MAP,
                })
            if len(items) > 100:
                EQUITY_CSV_CACHE.parent.mkdir(parents=True, exist_ok=True)
                EQUITY_CSV_CACHE.write_text(json.dumps(items), encoding="utf-8")
                return items
        except Exception:
            pass

        return [
            {"symbol": s, "name": s, "sector": SECTOR_MAP.get(s, "NSE"), "series": "EQ", "core": True}
            for s in sorted(set(DEFAULT_SCAN_UNIVERSE + list(SECTOR_MAP.keys())))
        ]

    def search_universe(self, query: str, limit: int = 25, market: str = "IN") -> List[Dict[str, str]]:
        mkt = norm_market(market)
        q = query.strip().upper()
        universe = self.get_universe(mkt)
        if not q:
            core = [u for u in universe if u.get("core")]
            return core[:limit]

        exact, prefix, contains = [], [], []
        for u in universe:
            sym = u["symbol"]
            nm = u["name"].upper()
            if sym == q:
                exact.append(u)
            elif sym.startswith(q):
                prefix.append(u)
            elif q in sym or q in nm:
                contains.append(u)
        local = (exact + prefix + contains)[:limit]

        # For US market, augment with live Yahoo Finance search so ANY NYSE/NASDAQ ticker works!
        if mkt == "US" and len(local) < limit:
            seen = {u["symbol"] for u in local}
            try:
                url = f"https://query1.finance.yahoo.com/v1/finance/search?q={urllib.parse.quote(query)}&quotesCount=12&newsCount=0"
                raw = _http_get(url, timeout=5, accept="application/json")
                quotes = json.loads(raw.decode("utf-8")).get("quotes") or []
                for qt in quotes:
                    sym = (qt.get("symbol") or "").upper()
                    qtype = (qt.get("quoteType") or "").upper()
                    exch = (qt.get("exchange") or "").upper()
                    if not sym or sym in seen or "." in sym or qtype not in ("EQUITY", "ETF"):
                        continue
                    if exch and exch not in ("NYQ", "NMS", "NGM", "NCM", "ASE", "PCX", "BTS", "NAS", "NYSE", "ARCA"):
                        continue
                    local.append({
                        "symbol": sym,
                        "name": qt.get("shortname") or qt.get("longname") or sym,
                        "sector": US_SECTOR_MAP.get(sym, exch or "US"),
                        "series": qtype,
                        "core": False,
                    })
                    seen.add(sym)
                    if len(local) >= limit:
                        break
            except Exception:
                pass
        return local[:limit]

    def get_news(self, symbol: str, limit: int = 6, market: str = "IN") -> List[Dict[str, Any]]:
        mkt = norm_market(market)
        cfg = get_market_cfg(mkt)
        tz = cfg["tz"]
        sym = clean_symbol(symbol)
        ckey = f"news:{mkt}:{sym}"
        now_ts = time.time()
        cached = cache_get(ckey, now_ts)
        if cached:
            return json.loads(cached)[:limit]

        if sym in ("^NSEI", "NIFTY", "^GSPC", "SPX", "MARKET"):
            q_term = cfg["news_market_query"]
        elif mkt == "US":
            q_term = f"{sym} stock market NASDAQ NYSE"
        else:
            q_term = f"{sym} NSE share stock India"

        url = (
            f"https://news.google.com/rss/search?q={urllib.parse.quote(q_term)}"
            f"&hl={cfg['news_hl']}&gl={cfg['news_gl']}&ceid={cfg['news_ceid']}"
        )
        items: List[Dict[str, Any]] = []
        try:
            raw = _http_get(url, timeout=8, accept="application/xml")
            root = ET.fromstring(raw)
            for node in root.findall(".//item")[:10]:
                title_raw = (node.findtext("title") or "").strip()
                link = (node.findtext("link") or "").strip()
                pub = (node.findtext("pubDate") or "").strip()
                if " - " in title_raw:
                    title_clean, src = title_raw.rsplit(" - ", 1)
                    title_clean, src = title_clean.strip(), src.strip()
                else:
                    title_clean, src = title_raw, f"Google News {mkt}"

                tl = title_clean.lower()
                pos = sum(1 for w in POSITIVE_WORDS if w in tl)
                neg = sum(1 for w in NEGATIVE_WORDS if w in tl)
                sentiment = "POSITIVE" if pos > neg else ("NEGATIVE" if neg > pos else "NEUTRAL")
                tags = [tag for tag, kws in CATALYST_TAGS.items() if any(k in tl for k in kws)]

                pub_str = ""
                age_hours = 999.0
                if pub:
                    try:
                        dt = parsedate_to_datetime(pub).astimezone(tz)
                        pub_str = dt.strftime(f"%d %b, %H:%M {cfg['tz_abbr']}")
                        age_hours = max(0.0, (datetime.now(tz) - dt).total_seconds() / 3600.0)
                    except Exception:
                        pub_str = pub[:22]

                items.append({
                    "title": title_clean,
                    "source": src,
                    "link": link,
                    "published_ist": pub_str,
                    "age_hours": round(age_hours, 1),
                    "sentiment": sentiment,
                    "score": pos - neg,
                    "tags": tags[:2],
                })
            if items:
                cache_set(ckey, json.dumps(items), now_ts + 900)
        except Exception:
            pass
        return items[:limit]

    def get_company_name(self, symbol: str, market: str = "IN") -> str:
        sym = clean_symbol(symbol)
        if norm_market(market) == "US":
            return US_COMPANY_NAMES.get(sym, sym)
        for u in self.get_universe("IN"):
            if u["symbol"] == sym:
                return u["name"]
        return sym


# Backwards alias
YahooNSEProvider = YahooMarketProvider


def sanitize_symbol(raw: str) -> str:
    return re.sub(r"[^A-Z0-9&\-^.]", "", raw.strip().upper())

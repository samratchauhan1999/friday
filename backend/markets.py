"""Unified market configuration & session clocks for India (NSE) and US (NYSE/NASDAQ)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ET = ZoneInfo("America/New_York")

MARKET_CONFIG: Dict[str, Dict[str, Any]] = {
    "IN": {
        "code": "IN",
        "label": "India (NSE)",
        "short_label": "IN",
        "flag": "🇮🇳",
        "currency": "INR",
        "symbol_prefix": "₹",
        "tz_name": "Asia/Kolkata",
        "tz_abbr": "IST",
        "tz": IST,
        "index_symbol": "^NSEI",
        "index_label": "NIFTY",
        "secondary_index": "^NSEBANK",
        "secondary_label": "BANKNIFTY",
        "vix_symbol": "^INDIAVIX",
        "broker_label": "Groww",
        "charge_label": "Groww/NSE taxes",
        "default_capital": 50000.0,
        "liquidity_unit": "Cr/day",
        "opening_start_min": 9 * 60 + 16,
        "opening_end_min": 9 * 60 + 30,
        "active_end_min": 14 * 60 + 45,
        "winddown_end_min": 15 * 60 + 15,
        "close_min": 15 * 60 + 30,
        "review_end_min": 15 * 60 + 45,
        "default_cutoff_str": "14:45",
        "default_squareoff_str": "15:10",
        "news_hl": "en-IN",
        "news_gl": "IN",
        "news_ceid": "IN:en",
        "news_market_query": "Nifty 50 NSE India stock market",
        "default_basket": ["RELIANCE", "HDFCBANK", "ICICIBANK", "TCS", "INFY", "SBIN"],
        "presets": [
            {"label": "Nifty Core", "symbols": "RELIANCE, HDFCBANK, ICICIBANK, TCS, INFY, SBIN"},
            {"label": "Banks", "symbols": "HDFCBANK, ICICIBANK, SBIN, AXISBANK, KOTAKBANK"},
            {"label": "IT", "symbols": "TCS, INFY, HCLTECH, WIPRO, TECHM"},
            {"label": "Cyclicals", "symbols": "TATASTEEL, HINDALCO, JSWSTEEL, ONGC, NTPC"},
        ],
    },
    "US": {
        "code": "US",
        "label": "US (NYSE/NASDAQ)",
        "short_label": "US",
        "flag": "🇺🇸",
        "currency": "USD",
        "symbol_prefix": "$",
        "tz_name": "America/New_York",
        "tz_abbr": "ET",
        "tz": ET,
        "index_symbol": "^GSPC",
        "index_label": "S&P 500",
        "secondary_index": "^IXIC",
        "secondary_label": "NASDAQ",
        "vix_symbol": "^VIX",
        "broker_label": "US Broker",
        "charge_label": "SEC/TAF + slippage",
        "default_capital": 5000.0,
        "liquidity_unit": "M/day",
        "opening_start_min": 9 * 60 + 30,
        "opening_end_min": 9 * 60 + 45,
        "active_end_min": 15 * 60 + 15,
        "winddown_end_min": 15 * 60 + 50,
        "close_min": 16 * 60,
        "review_end_min": 16 * 60 + 15,
        "default_cutoff_str": "15:15",
        "default_squareoff_str": "15:50",
        "news_hl": "en-US",
        "news_gl": "US",
        "news_ceid": "US:en",
        "news_market_query": "S&P 500 NASDAQ US stock market today",
        "default_basket": ["NVDA", "AAPL", "MSFT", "AMZN", "META", "TSLA"],
        "presets": [
            {"label": "Mag 6", "symbols": "NVDA, AAPL, MSFT, AMZN, META, TSLA"},
            {"label": "Semis", "symbols": "NVDA, AMD, AVGO, TSM, QCOM, MU"},
            {"label": "Finance", "symbols": "JPM, BAC, GS, V, MA, MS"},
            {"label": "Growth", "symbols": "PLTR, COIN, NFLX, CRM, UBER, SNOW"},
        ],
    },
}


def norm_market(market: Optional[str]) -> str:
    m = (market or "IN").strip().upper()
    return "US" if m == "US" else "IN"


def get_market_cfg(market: Optional[str]) -> Dict[str, Any]:
    return MARKET_CONFIG[norm_market(market)]


def get_market_session_status(market: Optional[str] = "IN", dt: Optional[datetime] = None) -> Dict[str, Any]:
    """Return Friday's operating phase in the selected market's local timezone (IST or ET)."""
    cfg = get_market_cfg(market)
    tz = cfg["tz"]
    abbr = cfg["tz_abbr"]
    code = cfg["code"]
    now = (dt or datetime.now(tz)).astimezone(tz)
    weekday = now.weekday()  # 0=Mon .. 6=Sun
    hhmm = now.hour * 60 + now.minute

    o_start = cfg["opening_start_min"]
    o_end = cfg["opening_end_min"]
    a_end = cfg["active_end_min"]
    w_end = cfg["winddown_end_min"]
    c_min = cfg["close_min"]
    r_end = cfg["review_end_min"]
    broker = cfg["broker_label"]

    if weekday >= 5:
        phase, label, allow_new = "CLOSED", "Weekend • Validation Mode", False
        detail = f"{cfg['label']} is closed. Run Validate (Real Backtest & Replay) or review Swing setups."
    elif hhmm < 8 * 60:
        phase, label, allow_new = "OVERNIGHT", "Overnight Quiet", False
        detail = f"Waiting for 08:00 {abbr} Pre-Market Brief."
    elif hhmm < o_start:
        phase, label, allow_new = "PREMARKET", f"8 AM Pre-Market Brief ({abbr})", False
        open_str = f"{o_start // 60:02d}:{o_start % 60:02d}"
        detail = f"Scanning multi-day swing setups (2–7 days) ahead of the {open_str} {abbr} bell."
    elif hhmm < o_end:
        phase, label, allow_new = "OPENING_TRAP", f"Opening Discovery ({o_start//60}:{o_start%60:02d}–{o_end//60}:{o_end%60:02d} {abbr})", True
        detail = "High opening volatility & fakeout risk. Only high-conviction ORB/trap signals."
    elif hhmm < a_end:
        phase, label, allow_new = "ACTIVE", f"Active Live Engine ({o_end//60}:{o_end%60:02d}–{a_end//60}:{a_end%60:02d} {abbr})", True
        detail = "Full BUY, SHORT, EXIT & Swing evaluation active."
    elif hhmm < w_end:
        phase, label, allow_new = "WIND_DOWN", f"Wind-Down & Exit ({abbr})", False
        detail = f"New intraday entries paused. Close day-trade positions before {broker} EOD cutoff."
    elif hhmm < c_min:
        phase, label, allow_new = "CLOSING", f"Closing Auction ({abbr})", False
        detail = "Continuous session wrapping up. Manage swing holds only."
    elif hhmm <= r_end:
        phase, label, allow_new = "REVIEW", f"Post-Close Review ({abbr})", False
        detail = "Scoring today's signals, net P&L after fees, and tomorrow's watchlist."
    else:
        phase, label, allow_new = "CLOSED", "Market Closed • Replay Ready", False
        detail = f"{cfg['label']} closed. Switch markets or run Validate for real backtests & replay."

    return {
        "market": code,
        "tz_abbr": abbr,
        "tz_name": cfg["tz_name"],
        "local_time": now.strftime("%H:%M:%S"),
        "local_date": now.strftime("%a, %d %b %Y"),
        "local_short": now.strftime("%H:%M"),
        "phase": phase,
        "label": label,
        "detail": detail,
        "allow_new_intraday": allow_new,
        "is_active_window": (weekday < 5) and (o_start <= hhmm <= r_end),
        "is_premarket": (weekday < 5) and (8 * 60 <= hhmm < o_start),
    }


US_SECTOR_MAP: Dict[str, str] = {
    "AAPL": "Tech", "MSFT": "Tech", "GOOGL": "Tech", "GOOG": "Tech", "META": "Tech",
    "NVDA": "Semis", "AMD": "Semis", "AVGO": "Semis", "INTC": "Semis", "QCOM": "Semis",
    "MU": "Semis", "TSM": "Semis", "ASML": "Semis", "ARM": "Semis", "MRVL": "Semis",
    "AMZN": "Consumer", "TSLA": "Auto", "NFLX": "Media", "DIS": "Media", "COST": "Retail",
    "WMT": "Retail", "HD": "Retail", "NKE": "Consumer", "SBUX": "Consumer", "MCD": "Consumer",
    "JPM": "Banking", "BAC": "Banking", "GS": "Banking", "MS": "Banking", "C": "Banking",
    "WFC": "Banking", "V": "Payments", "MA": "Payments", "PYPL": "Payments", "COIN": "Crypto",
    "PLTR": "Software", "CRM": "Software", "ORCL": "Software", "NOW": "Software", "ADBE": "Software",
    "SNOW": "Software", "PANW": "Cyber", "CRWD": "Cyber", "ZS": "Cyber", "NET": "Cloud",
    "UBER": "Mobility", "ABNB": "Travel", "BA": "Aero", "LMT": "Defence", "RTX": "Defence",
    "CAT": "Industrial", "GE": "Industrial", "DE": "Industrial", "UNP": "Transport",
    "XOM": "Energy", "CVX": "Energy", "COP": "Energy", "SLB": "Energy", "OXY": "Energy",
    "LLY": "Pharma", "UNH": "Health", "JNJ": "Pharma", "PFE": "Pharma", "MRK": "Pharma",
    "ABBV": "Pharma", "TMO": "Health", "ISRG": "Health", "KO": "Staples", "PEP": "Staples",
    "PG": "Staples", "T": "Telecom", "VZ": "Telecom", "TMUS": "Telecom", "INTU": "Software",
    "SPOT": "Media", "SHOP": "Ecommerce", "MELI": "Ecommerce", "SMCI": "Hardware", "DELL": "Hardware",
    "IBM": "Tech", "CSCO": "Tech", "TXN": "Semis", "AMAT": "Semis", "LRCX": "Semis",
    "BLK": "Finance", "SCHW": "Finance", "AXP": "Payments", "SOFI": "Fintech", "HOOD": "Fintech",
    "RIVN": "Auto", "F": "Auto", "GM": "Auto", "SPY": "ETF", "QQQ": "ETF", "IWM": "ETF",
}

US_SECTOR_LEADERS: Dict[str, List[str]] = {
    "Tech": ["AAPL", "MSFT", "GOOGL"],
    "Semis": ["NVDA", "AVGO", "AMD"],
    "Banking": ["JPM", "BAC", "GS"],
    "Payments": ["V", "MA"],
    "Software": ["CRM", "ORCL", "PLTR"],
    "Energy": ["XOM", "CVX"],
    "Pharma": ["LLY", "JNJ"],
    "Retail": ["WMT", "COST"],
}

US_DEFAULT_SCAN_UNIVERSE: List[str] = [
    "NVDA", "AAPL", "MSFT", "AMZN", "META", "GOOGL", "TSLA", "AVGO", "AMD",
    "JPM", "V", "MA", "NFLX", "PLTR", "CRM", "ORCL", "COST", "WMT", "XOM",
    "LLY", "UNH", "BAC", "GS", "COIN", "UBER", "CRWD", "MU", "QCOM", "SHOP",
    "SPY", "QQQ",
]

US_COMPANY_NAMES: Dict[str, str] = {
    "AAPL": "Apple Inc.", "MSFT": "Microsoft Corporation", "NVDA": "NVIDIA Corporation",
    "AMZN": "Amazon.com Inc.", "GOOGL": "Alphabet Inc.", "GOOG": "Alphabet Inc. Class C",
    "META": "Meta Platforms Inc.", "TSLA": "Tesla Inc.", "AVGO": "Broadcom Inc.",
    "AMD": "Advanced Micro Devices", "INTC": "Intel Corporation", "QCOM": "QUALCOMM Inc.",
    "MU": "Micron Technology", "TSM": "Taiwan Semiconductor ADR", "ASML": "ASML Holding ADR",
    "ARM": "Arm Holdings plc", "MRVL": "Marvell Technology", "NFLX": "Netflix Inc.",
    "DIS": "Walt Disney Company", "COST": "Costco Wholesale", "WMT": "Walmart Inc.",
    "HD": "Home Depot Inc.", "NKE": "NIKE Inc.", "SBUX": "Starbucks Corp.",
    "MCD": "McDonald's Corp.", "JPM": "JPMorgan Chase & Co.", "BAC": "Bank of America",
    "GS": "Goldman Sachs Group", "MS": "Morgan Stanley", "C": "Citigroup Inc.",
    "WFC": "Wells Fargo & Co.", "V": "Visa Inc.", "MA": "Mastercard Inc.",
    "PYPL": "PayPal Holdings", "COIN": "Coinbase Global", "PLTR": "Palantir Technologies",
    "CRM": "Salesforce Inc.", "ORCL": "Oracle Corporation", "NOW": "ServiceNow Inc.",
    "ADBE": "Adobe Inc.", "SNOW": "Snowflake Inc.", "PANW": "Palo Alto Networks",
    "CRWD": "CrowdStrike Holdings", "ZS": "Zscaler Inc.", "NET": "Cloudflare Inc.",
    "UBER": "Uber Technologies", "ABNB": "Airbnb Inc.", "BA": "Boeing Company",
    "LMT": "Lockheed Martin", "RTX": "RTX Corporation", "CAT": "Caterpillar Inc.",
    "GE": "GE Aerospace", "DE": "Deere & Company", "UNP": "Union Pacific",
    "XOM": "Exxon Mobil Corp.", "CVX": "Chevron Corporation", "COP": "ConocoPhillips",
    "SLB": "SLB (Schlumberger)", "OXY": "Occidental Petroleum", "LLY": "Eli Lilly and Co.",
    "UNH": "UnitedHealth Group", "JNJ": "Johnson & Johnson", "PFE": "Pfizer Inc.",
    "MRK": "Merck & Co.", "ABBV": "AbbVie Inc.", "TMO": "Thermo Fisher Scientific",
    "ISRG": "Intuitive Surgical", "KO": "Coca-Cola Company", "PEP": "PepsiCo Inc.",
    "PG": "Procter & Gamble", "T": "AT&T Inc.", "VZ": "Verizon Communications",
    "TMUS": "T-Mobile US", "INTU": "Intuit Inc.", "SPOT": "Spotify Technology",
    "SHOP": "Shopify Inc.", "MELI": "MercadoLibre Inc.", "SMCI": "Super Micro Computer",
    "DELL": "Dell Technologies", "IBM": "IBM Corporation", "CSCO": "Cisco Systems",
    "TXN": "Texas Instruments", "AMAT": "Applied Materials", "LRCX": "Lam Research",
    "BLK": "BlackRock Inc.", "SCHW": "Charles Schwab", "AXP": "American Express",
    "SOFI": "SoFi Technologies", "HOOD": "Robinhood Markets", "RIVN": "Rivian Automotive",
    "F": "Ford Motor Company", "GM": "General Motors", "SPY": "SPDR S&P 500 ETF",
    "QQQ": "Invesco QQQ Trust", "IWM": "iShares Russell 2000 ETF",
}

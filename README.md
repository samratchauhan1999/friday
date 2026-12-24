# Friday — IN (NSE) & US (NYSE/NASDAQ) AI Market Companion

Mobile-first decision companion with real OHLCV data, Safety Gate, Multi-Case Playbook engine, zero-look-ahead backtesting, bar-by-bar Session Replay, and SQLite Paper Trade tracking.

## Quick Start (Windows / macOS / Linux)

Requires **Python 3.10+**.

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Run Friday locally
```bash
python3 -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```
*(On Windows, use `python` instead of `python3`.)*

### 3. Open Friday
- **On your laptop:** open `http://localhost:8000` in your browser.
- **On your phone (same Wi-Fi):** find your laptop's local IP (`ipconfig` on Windows, `ifconfig` or `ip a` on macOS/Linux) and open `http://<YOUR_LAPTOP_IP>:8000`. Tap **Add to Home Screen** to install it as a PWA.

## Data Sources
- **OHLCV Candles & US Search:** Yahoo Finance (real historical/delayed feeds)
- **India NSE Universe:** Official NSE `EQUITY_L.csv` (cached locally after first run)
- **News Catalysts:** Google News India / US RSS
- **Execution:** Manual only (Groww / your US broker). Friday does not place orders.

## Switching Markets
Use the **`IN | US`** toggle pill in the top header to switch clocks (`IST` ↔ `ET`), benchmarks (`NIFTY` ↔ `S&P 500`), currencies (`₹` ↔ `$`), fee models, Radar search, Paper Trades, Alerts, and Validation history.

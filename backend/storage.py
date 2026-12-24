"""SQLite persistence layer for Friday (rules, paper trades, alerts, backtests, cache).

Supports both India (IN) and US (US) markets cleanly with separate isolation.
"""

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

_DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "friday.db"
DB_PATH = Path(os.getenv("FRIDAY_DB_PATH", str(_DEFAULT_DB_PATH)))

DEFAULT_RULES: Dict[str, Any] = {
    "capital_per_trade": 50000.0,       # INR for IN market
    "capital_per_trade_us": 5000.0,     # USD for US market
    "max_loss_per_trade_pct": 1.0,
    "max_daily_loss_pct": 2.5,
    "min_conviction": 60,
    "min_net_rr": 1.1,
    "max_open_trades": 3,
    "allow_long": True,
    "allow_short": True,
    "horizon_mode": "BOTH",  # BOTH | INTRADAY | SWING
    "intraday_cutoff_ist": "14:45",
    "squareoff_reminder_ist": "15:10",
    "notify_sound": True,
    "notify_push": True,
    "notify_min_conviction": 68,
    "product_default": "INTRADAY",
    "enabled_cases": {
        "PREMARKET_SWING": True,
        "ORB_TRAP_DRIVE": True,
        "QUIET_SURGE_RVOL": True,
        "HIDDEN_RS": True,
        "LEADER_LAGGARD": True,
        "STOP_HUNT_REVERSAL": True,
        "PRICED_IN_CATALYST": True,
        "EXIT_GUARDIAN": True,
    },
    "broker_adapter": {
        "active": "YAHOO_DELAYED",
        "broker_name": "Groww / US Broker (Manual Execution)",
        "live_feed_configured": False,
        "notes": "Execution stays manual in your broker app. Plug in a read-only live API token later (Angel One, Upstox, Dhan, Fyers, Groww, Alpaca, Polygon) for tick-by-tick feeds.",
    },
}

_lock = threading.Lock()


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL;")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _ensure_column(con: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = [r["name"] for r in con.execute(f"PRAGMA table_info({table})").fetchall()]
    if col not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init_db() -> None:
    with _lock, _conn() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                market TEXT NOT NULL DEFAULT 'IN',
                symbol TEXT NOT NULL,
                company_name TEXT,
                sector TEXT,
                source TEXT NOT NULL DEFAULT 'PAPER',
                direction TEXT NOT NULL,
                product TEXT NOT NULL DEFAULT 'INTRADAY',
                case_id TEXT NOT NULL,
                case_label TEXT NOT NULL,
                horizon_label TEXT NOT NULL,
                entry_price REAL NOT NULL,
                current_price REAL,
                stop_loss REAL NOT NULL,
                target1 REAL NOT NULL,
                target2 REAL,
                qty INTEGER NOT NULL,
                conviction INTEGER NOT NULL,
                hold_minutes INTEGER NOT NULL,
                hard_exit_ist TEXT,
                entry_time_iso TEXT NOT NULL,
                exit_time_iso TEXT,
                exit_price REAL,
                exit_reason TEXT,
                status TEXT NOT NULL DEFAULT 'OPEN',
                gross_pnl REAL DEFAULT 0,
                charges REAL DEFAULT 0,
                net_pnl REAL DEFAULT 0,
                why_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                market TEXT NOT NULL DEFAULT 'IN',
                symbol TEXT NOT NULL,
                action TEXT NOT NULL,
                case_id TEXT NOT NULL,
                case_label TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                conviction INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                is_read INTEGER NOT NULL DEFAULT 0,
                signal_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS backtest_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                market TEXT NOT NULL DEFAULT 'IN',
                name TEXT NOT NULL,
                mode TEXT NOT NULL,
                symbols_json TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                params_json TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS kv_cache (
                cache_key TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            """
        )
        # Safe migrations for pre-US existing SQLite databases
        _ensure_column(con, "paper_trades", "market", "TEXT NOT NULL DEFAULT 'IN'")
        _ensure_column(con, "notifications", "market", "TEXT NOT NULL DEFAULT 'IN'")
        _ensure_column(con, "backtest_runs", "market", "TEXT NOT NULL DEFAULT 'IN'")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_rules() -> Dict[str, Any]:
    with _lock, _conn() as con:
        row = con.execute("SELECT value FROM settings WHERE key = 'rules'").fetchone()
    if not row:
        return json.loads(json.dumps(DEFAULT_RULES))
    saved = json.loads(row["value"])
    merged = json.loads(json.dumps(DEFAULT_RULES))
    for k, v in saved.items():
        if k == "enabled_cases" and isinstance(v, dict):
            merged["enabled_cases"].update(v)
        elif k == "broker_adapter" and isinstance(v, dict):
            merged["broker_adapter"].update(v)
        else:
            merged[k] = v
    return merged


def save_rules(rules: Dict[str, Any]) -> Dict[str, Any]:
    current = get_rules()
    for k, v in rules.items():
        if k == "enabled_cases" and isinstance(v, dict):
            current["enabled_cases"].update(v)
        elif k == "broker_adapter" and isinstance(v, dict):
            current["broker_adapter"].update(v)
        elif k in current:
            current[k] = v
    with _lock, _conn() as con:
        con.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES ('rules', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (json.dumps(current), now_iso()),
        )
    return current


def capital_for_market(rules: Dict[str, Any], market: str = "IN") -> float:
    if (market or "IN").upper() == "US":
        return float(rules.get("capital_per_trade_us", 5000.0))
    return float(rules.get("capital_per_trade", 50000.0))


def cache_get(key: str, now_ts: float) -> Optional[str]:
    with _lock, _conn() as con:
        row = con.execute(
            "SELECT payload, expires_at FROM kv_cache WHERE cache_key = ?", (key,)
        ).fetchone()
    if not row or row["expires_at"] < now_ts:
        return None
    return row["payload"]


def cache_set(key: str, payload: str, expires_at: float) -> None:
    now_ts = time.time()
    with _lock, _conn() as con:
        con.execute("DELETE FROM kv_cache WHERE expires_at < ?", (now_ts,))
        con.execute(
            "INSERT INTO kv_cache (cache_key, payload, expires_at) VALUES (?, ?, ?) "
            "ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload, expires_at=excluded.expires_at",
            (key, payload, expires_at),
        )


def insert_paper_trade(trade: Dict[str, Any]) -> Dict[str, Any]:
    mkt = "US" if str(trade.get("market", "IN")).upper() == "US" else "IN"
    with _lock, _conn() as con:
        cur = con.execute(
            """
            INSERT INTO paper_trades (
                market, symbol, company_name, sector, source, direction, product,
                case_id, case_label, horizon_label, entry_price, current_price,
                stop_loss, target1, target2, qty, conviction, hold_minutes,
                hard_exit_ist, entry_time_iso, status, why_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
            """,
            (
                mkt,
                trade["symbol"],
                trade.get("company_name", trade["symbol"]),
                trade.get("sector", mkt),
                trade.get("source", "PAPER"),
                trade["direction"],
                trade.get("product", "INTRADAY"),
                trade["case_id"],
                trade["case_label"],
                trade.get("horizon_label", "30-60 min"),
                float(trade["entry_price"]),
                float(trade.get("current_price", trade["entry_price"])),
                float(trade["stop_loss"]),
                float(trade["target1"]),
                float(trade.get("target2") or trade["target1"]),
                int(trade["qty"]),
                int(trade["conviction"]),
                int(trade.get("hold_minutes", 45)),
                trade.get("hard_exit_ist", "15:10"),
                trade.get("entry_time_iso", now_iso()),
                json.dumps(trade.get("why", {})),
            ),
        )
        tid = cur.lastrowid
        row = con.execute("SELECT * FROM paper_trades WHERE id = ?", (tid,)).fetchone()
    return _trade_row_to_dict(row)


def list_paper_trades(status: Optional[str] = None, market: Optional[str] = None) -> List[Dict[str, Any]]:
    clauses, params = [], []
    if status:
        clauses.append("status = ?")
        params.append(status.upper())
    if market:
        clauses.append("market = ?")
        params.append("US" if market.upper() == "US" else "IN")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _lock, _conn() as con:
        rows = con.execute(f"SELECT * FROM paper_trades {where} ORDER BY id DESC", params).fetchall()
    return [_trade_row_to_dict(r) for r in rows]


def get_paper_trade(trade_id: int) -> Optional[Dict[str, Any]]:
    with _lock, _conn() as con:
        row = con.execute("SELECT * FROM paper_trades WHERE id = ?", (trade_id,)).fetchone()
    return _trade_row_to_dict(row) if row else None


def update_paper_trade(trade_id: int, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    allowed = {
        "current_price", "status", "exit_price", "exit_time_iso",
        "exit_reason", "gross_pnl", "charges", "net_pnl", "stop_loss"
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_paper_trade(trade_id)
    set_sql = ", ".join(f"{k} = ?" for k in updates.keys())
    vals = list(updates.values()) + [trade_id]
    with _lock, _conn() as con:
        con.execute(f"UPDATE paper_trades SET {set_sql} WHERE id = ?", vals)
        row = con.execute("SELECT * FROM paper_trades WHERE id = ?", (trade_id,)).fetchone()
    return _trade_row_to_dict(row) if row else None


def delete_paper_trade(trade_id: int) -> bool:
    with _lock, _conn() as con:
        cur = con.execute("DELETE FROM paper_trades WHERE id = ?", (trade_id,))
        return cur.rowcount > 0


def _trade_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    try:
        d["why"] = json.loads(d.pop("why_json", "{}"))
    except Exception:
        d["why"] = {}
    return d


def add_notification(notif: Dict[str, Any]) -> Dict[str, Any]:
    mkt = "US" if str(notif.get("market", "IN")).upper() == "US" else "IN"
    cutoff_iso = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    with _lock, _conn() as con:
        existing = con.execute(
            "SELECT id FROM notifications WHERE market = ? AND symbol = ? AND case_id = ? AND action = ? "
            "AND created_at > ?",
            (mkt, notif["symbol"], notif["case_id"], notif["action"], cutoff_iso),
        ).fetchone()
        if existing:
            row = con.execute("SELECT * FROM notifications WHERE id = ?", (existing["id"],)).fetchone()
            return _notif_row_to_dict(row)
        cur = con.execute(
            """
            INSERT INTO notifications (
                market, symbol, action, case_id, case_label, title, summary,
                conviction, created_at, is_read, signal_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                mkt,
                notif["symbol"],
                notif["action"],
                notif["case_id"],
                notif["case_label"],
                notif["title"],
                notif["summary"],
                int(notif["conviction"]),
                notif.get("created_at", now_iso()),
                json.dumps(notif.get("signal", {})),
            ),
        )
        row = con.execute("SELECT * FROM notifications WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _notif_row_to_dict(row)


def list_notifications(limit: int = 40, market: Optional[str] = None) -> List[Dict[str, Any]]:
    with _lock, _conn() as con:
        if market:
            mkt = "US" if market.upper() == "US" else "IN"
            rows = con.execute(
                "SELECT * FROM notifications WHERE market = ? ORDER BY id DESC LIMIT ?", (mkt, limit)
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    return [_notif_row_to_dict(r) for r in rows]


def mark_notifications_read(notif_id: Optional[int] = None, market: Optional[str] = None) -> None:
    with _lock, _conn() as con:
        if notif_id:
            con.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notif_id,))
        elif market:
            mkt = "US" if market.upper() == "US" else "IN"
            con.execute("UPDATE notifications SET is_read = 1 WHERE market = ?", (mkt,))
        else:
            con.execute("UPDATE notifications SET is_read = 1")


def _notif_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["is_read"] = bool(d["is_read"])
    try:
        d["signal"] = json.loads(d.pop("signal_json", "{}"))
    except Exception:
        d["signal"] = {}
    return d


def save_backtest_run(run: Dict[str, Any]) -> Dict[str, Any]:
    mkt = "US" if str(run.get("market", "IN")).upper() == "US" else "IN"
    with _lock, _conn() as con:
        cur = con.execute(
            """
            INSERT INTO backtest_runs (market, name, mode, symbols_json, timeframe, params_json, summary_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mkt,
                run["name"],
                run["mode"],
                json.dumps(run["symbols"]),
                run["timeframe"],
                json.dumps(run["params"]),
                json.dumps(run["summary"]),
                now_iso(),
            ),
        )
        rid = cur.lastrowid
    return {"id": rid, "market": mkt, **run}


def list_backtest_runs(limit: int = 12, market: Optional[str] = None) -> List[Dict[str, Any]]:
    with _lock, _conn() as con:
        if market:
            mkt = "US" if market.upper() == "US" else "IN"
            rows = con.execute(
                "SELECT * FROM backtest_runs WHERE market = ? ORDER BY id DESC LIMIT ?", (mkt, limit)
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM backtest_runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    out = []
    for r in rows:
        out.append({
            "id": r["id"],
            "market": r["market"],
            "name": r["name"],
            "mode": r["mode"],
            "symbols": json.loads(r["symbols_json"]),
            "timeframe": r["timeframe"],
            "params": json.loads(r["params_json"]),
            "summary": json.loads(r["summary_json"]),
            "created_at": r["created_at"],
        })
    return out

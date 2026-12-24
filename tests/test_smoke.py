"""Fast, offline smoke tests for Friday (runs safely in CI with no live network calls)."""

from __future__ import annotations

import importlib
import os
import pathlib
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from backend import charges, engine, indicators, main, markets, storage, validator

ROOT = pathlib.Path(__file__).resolve().parent.parent


class FridaySmokeTests(unittest.TestCase):
    def test_static_assets_present(self) -> None:
        for rel in ("static/index.html", "static/styles.css", "static/app.js", "static/manifest.json"):
            path = ROOT / rel
            self.assertTrue(path.exists(), f"Missing static asset: {rel}")
            self.assertGreater(path.stat().st_size, 0, f"Empty static asset: {rel}")

    def test_no_hardcoded_machine_paths(self) -> None:
        for folder in ("backend", "static"):
            for file in (ROOT / folder).rglob("*"):
                if file.is_file() and file.suffix in {".py", ".js", ".html", ".css"}:
                    text = file.read_text(encoding="utf-8", errors="ignore")
                    self.assertNotIn("/home/antigravity", text, f"Hardcoded path in {file}")

    def test_market_configs_in_and_us(self) -> None:
        self.assertEqual(markets.norm_market("in"), "IN")
        self.assertEqual(markets.norm_market("us"), "US")
        self.assertEqual(markets.norm_market("invalid"), "IN")
        for code in ("IN", "US"):
            cfg = markets.get_market_cfg(code)
            self.assertEqual(cfg["code"], code)
            self.assertIn("index_symbol", cfg)
            self.assertIn("default_basket", cfg)
            self.assertGreater(len(cfg["default_basket"]), 0)

    def test_charge_calculator_in_and_us(self) -> None:
        in_res = charges.calculate_charges(1000.0, 1020.0, 10, direction="LONG", product="INTRADAY", market="IN")
        self.assertEqual(in_res["market"], "IN")
        self.assertAlmostEqual(in_res["gross_pnl"], 200.0, places=2)
        self.assertGreater(in_res["total_charges"], 0)
        self.assertAlmostEqual(in_res["net_pnl"], in_res["gross_pnl"] - in_res["total_charges"], places=2)

        in_del = charges.calculate_charges(1000.0, 1050.0, 5, direction="LONG", product="DELIVERY", market="IN")
        self.assertGreater(in_del["total_charges"], 0)

        us_res = charges.calculate_charges(100.0, 105.0, 10, direction="LONG", product="INTRADAY", market="US")
        self.assertEqual(us_res["market"], "US")
        self.assertAlmostEqual(us_res["gross_pnl"], 50.0, places=2)
        self.assertGreater(us_res["total_charges"], 0)
        self.assertAlmostEqual(us_res["net_pnl"], us_res["gross_pnl"] - us_res["total_charges"], places=2)

    def test_indicators_basic(self) -> None:
        vals = [100.0 + i for i in range(25)]
        ema_vals = indicators.ema(vals, 10)
        self.assertEqual(len(ema_vals), len(vals))
        self.assertAlmostEqual(indicators.sma(vals, 5), 122.0, places=4)
        self.assertEqual(indicators.rsi(vals, 14), 100.0)
        bars = [{"high": v + 1, "low": v - 1, "close": v, "volume": 1000} for v in vals]
        self.assertGreater(indicators.atr(bars, 14), 0)
        vwap = indicators.compute_session_vwap_series(bars)
        self.assertEqual(len(vwap), len(bars))

    def test_storage_isolated_sqlite_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = pathlib.Path(tmpdir) / "test_friday.db"
            with patch.object(storage, "DB_PATH", tmp_db):
                storage.init_db()
                rules = storage.get_rules()
                self.assertIn("capital_per_trade", rules)
                updated = storage.save_rules({"min_conviction": 65})
                self.assertEqual(updated["min_conviction"], 65)

                trade = storage.insert_paper_trade(
                    {
                        "market": "IN",
                        "symbol": "RELIANCE",
                        "direction": "LONG",
                        "product": "INTRADAY",
                        "case_id": "ORB",
                        "case_label": "Opening Range Breakout",
                        "entry_price": 2500.0,
                        "stop_loss": 2480.0,
                        "target1": 2540.0,
                        "qty": 2,
                        "conviction": 72,
                    }
                )
                self.assertIn("id", trade)
                open_trades = storage.list_paper_trades(status="OPEN", market="IN")
                self.assertEqual(len(open_trades), 1)
                self.assertEqual(open_trades[0]["symbol"], "RELIANCE")

    def test_fastapi_routes_registered(self) -> None:
        paths = {route.path for route in main.app.routes}
        for required in ("/", "/health", "/api/status", "/api/scan", "/api/rules", "/api/paper-trades", "/api/validate/backtest"):
            self.assertIn(required, paths, f"Missing FastAPI route: {required}")

    def test_health_endpoint_payload(self) -> None:
        res = main.health_check()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["app"], "Friday")
        self.assertEqual(res["version"], main.APP_VERSION)
        self.assertIn("env", res)
        self.assertIn("timestamp", res)

    def test_storage_db_path_env_override(self) -> None:
        custom = "/tmp/friday-env-test.db"
        with patch.dict(os.environ, {"FRIDAY_DB_PATH": custom}):
            importlib.reload(storage)
            self.assertEqual(str(storage.DB_PATH), custom)
        importlib.reload(storage)

    def test_notification_dedup_respects_30_min_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = pathlib.Path(tmpdir) / "test_notif.db"
            with patch.object(storage, "DB_PATH", tmp_db):
                storage.init_db()
                base = {
                    "market": "IN",
                    "symbol": "TCS",
                    "action": "BUY",
                    "case_id": "ORB_TRAP_DRIVE",
                    "case_label": "Opening Drive",
                    "title": "BUY TCS",
                    "summary": "Test",
                    "conviction": 72,
                    "signal": {},
                }
                # Insert an alert timestamped 2 hours ago (outside 30-min window)
                old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
                first = storage.add_notification({**base, "created_at": old_ts})
                # A fresh alert must NOT be suppressed by the 2-hour-old ISO timestamp
                second = storage.add_notification(base)
                self.assertNotEqual(first["id"], second["id"])
                # A duplicate immediately after SHOULD be deduplicated
                third = storage.add_notification(base)
                self.assertEqual(second["id"], third["id"])

    def test_cache_set_prunes_expired_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = pathlib.Path(tmpdir) / "test_cache.db"
            with patch.object(storage, "DB_PATH", tmp_db):
                storage.init_db()
                now_ts = time.time()
                storage.cache_set("expired-key", "{}", now_ts - 10)
                storage.cache_set("fresh-key", '{"ok":true}', now_ts + 300)
                self.assertIsNone(storage.cache_get("expired-key", 0))
                self.assertEqual(storage.cache_get("fresh-key", now_ts), '{"ok":true}')

    def test_is_same_local_day_converts_utc_to_market_tz(self) -> None:
        ist = markets.get_market_cfg("IN")["tz"]
        # 2026-12-23T20:00:00+00:00 == 2026-12-24 01:30 IST
        self.assertTrue(main._is_same_local_day("2026-12-23T20:00:00+00:00", "2026-12-24", ist))
        self.assertFalse(main._is_same_local_day("2026-12-23T20:00:00+00:00", "2026-12-23", ist))

    def test_analyze_deep_dive_respects_swing_toggle(self) -> None:
        rules = storage.DEFAULT_RULES.copy()
        rules["enabled_cases"] = {**storage.DEFAULT_RULES["enabled_cases"], "PREMARKET_SWING": False}
        daily_bars = [
            {"date": f"2026-11-{i + 1:02d}", "time": "00:00", "minute_of_day": 0, "open": 100 + i, "high": 102 + i, "low": 99 + i, "close": 101 + i, "volume": 100000}
            for i in range(30)
        ]
        with patch.object(engine, "evaluate_swing_daily") as mock_swing:
            engine.analyze_deep_dive("RELIANCE", "Reliance", [], daily_bars, {}, daily_bars, rules, [], {"regime": "NORMAL"}, market="IN")
            mock_swing.assert_not_called()

    def test_intraday_backtest_fills_gap_stop_at_open(self) -> None:
        bars = []
        base_ts = 1766000000
        for i in range(45):
            m = 9 * 60 + 15 + i * 5
            bars.append({
                "ts": base_ts + i * 300,
                "iso": "2026-12-23T09:15:00+05:30",
                "date": "2026-12-23",
                "time": f"{m // 60:02d}:{m % 60:02d}",
                "minute_of_day": m,
                "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 50000,
            })
        # Entry bar (index 26) opens at 100, then gap-down bar (index 27) opens at 90 (below SL 98)
        bars[26]["open"] = 100.0
        bars[27]["open"] = 90.0
        bars[27]["high"] = 91.0
        bars[27]["low"] = 89.0
        bars[27]["close"] = 90.0

        class FakeProvider:
            def get_candles(self, symbol, range_str="20d", interval="5m", cache_ttl=300, market="IN"):
                return {"bars": bars}

            def get_company_name(self, symbol, market="IN"):
                return symbol

        fake_sig = {
            "action": "BUY", "direction": "LONG", "case_id": "ORB_TRAP_DRIVE",
            "case_label": "ORB", "conviction": 80, "entry": 100.0,
            "stop_loss": 98.0, "target1": 106.0, "qty": 10, "hold_minutes": 45,
        }
        with patch.object(validator, "evaluate_intraday_bar", side_effect=[fake_sig] + [None] * 20):
            res = validator.run_intraday_backtest(FakeProvider(), ["TEST"], storage.DEFAULT_RULES, range_str="20d", interval="5m", market="IN")
        self.assertEqual(len(res["trades"]), 1)
        self.assertEqual(res["trades"][0]["exit_reason_code"], "STOP_LOSS")
        self.assertEqual(res["trades"][0]["exit_price"], 90.0)


if __name__ == "__main__":
    unittest.main()

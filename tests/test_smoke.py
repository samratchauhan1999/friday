"""Fast, offline smoke tests for Friday (runs safely in CI with no live network calls)."""

from __future__ import annotations

import pathlib
import tempfile
import unittest
from unittest.mock import patch

from backend import charges, indicators, main, markets, storage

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
        for required in ("/", "/api/status", "/api/scan", "/api/rules", "/api/paper-trades", "/api/validate/backtest"):
            self.assertIn(required, paths, f"Missing FastAPI route: {required}")


if __name__ == "__main__":
    unittest.main()

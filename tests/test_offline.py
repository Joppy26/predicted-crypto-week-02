"""Offline unit tests: no network, no orders, no keys."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bind
import bot


class TestBind(unittest.TestCase):
    def test_nonce_shape_and_stability(self):
        nonce = bind.bind_nonce("predicted-crypto-week-02", "acct-1", "agt_x")
        self.assertRegex(nonce, r"^mf1:[a-z2-7]{40}$")
        self.assertEqual(nonce, bind.bind_nonce(
            "predicted-crypto-week-02", "acct-1", "agt_x"))
        self.assertNotEqual(nonce, bind.bind_nonce(
            "predicted-crypto-week-02", "acct-1", "agt_y"))

    def test_bind_order_never_fills(self):
        body = bind.bind_order_body("mf1:" + "a" * 40)
        self.assertEqual(body["symbol"], "BTC-USD")
        self.assertEqual(body["asset_class"], "crypto")
        self.assertEqual(body["limit_price"], "1")
        self.assertEqual(body["time_in_force"], "gtc")


class TestSignals(unittest.TestCase):
    def test_trend_needs_history(self):
        self.assertEqual(bot.trend_score([100.0] * 10), 0.0)

    def test_uptrend_scores_positive(self):
        prices = [100.0 * (1.001 ** i) for i in range(40)]
        self.assertGreater(bot.trend_score(prices), 0)

    def test_downtrend_scores_negative(self):
        prices = [100.0 * (0.999 ** i) for i in range(40)]
        self.assertLess(bot.trend_score(prices), 0)

    def test_vol_scale_never_grows_size(self):
        calm = [100.0] * 40
        wild = [100.0, 103.0] * 20
        self.assertEqual(bot.vol_scale(calm), 1.0)
        self.assertLess(bot.vol_scale(wild), 1.0)
        self.assertGreaterEqual(bot.vol_scale(wild), 0.25)


class TestExits(unittest.TestCase):
    def test_take_profit_and_stop(self):
        self.assertEqual(bot.exit_reason(100, 101.3, 60, 0), "take-profit")
        self.assertEqual(bot.exit_reason(100, 99.1, 60, 0), "stop-loss")

    def test_max_hold_and_trend_flip(self):
        self.assertEqual(
            bot.exit_reason(100, 100.1, bot.MAX_HOLD_SEC + 1, 0), "max-hold")
        self.assertEqual(bot.exit_reason(100, 100.1, 60, -1.0), "trend-flip")

    def test_hold_when_nothing_triggers(self):
        self.assertIsNone(bot.exit_reason(100, 100.2, 60, 0.3))


class TestParsing(unittest.TestCase):
    def test_kraken_prices(self):
        doc = {"result": {"XXBTZUSD": {"c": ["97000.5"]},
                          "SOLUSD": {"c": ["210.25"]}}}
        prices = bot.parse_kraken(doc)
        self.assertEqual(prices["BTC-USD"], 97000.5)
        self.assertEqual(prices["SOL-USD"], 210.25)

    def test_positions(self):
        doc = {"items": [{"symbol": "BTC-USD", "qty": "0.01",
                          "avg_entry_price": "96000"}]}
        pos = bot.parse_positions(doc)
        self.assertEqual(pos["BTC-USD"]["qty"], 0.01)
        self.assertEqual(pos["BTC-USD"]["avg_entry"], 96000.0)

    def test_format_qty_truncates(self):
        self.assertEqual(bot.format_qty(0.123456789), "0.12345678")
        self.assertEqual(bot.format_qty(2.0), "2")


class TestGates(unittest.TestCase):
    def test_flatten_window(self):
        self.assertFalse(bot.should_flatten(bot.DEADLINE_TS - 4 * 3600))
        self.assertTrue(bot.should_flatten(bot.DEADLINE_TS - 3600))

    def test_qual_spacing_and_target(self):
        now = bot.DEADLINE_TS - 3 * 86400
        self.assertTrue(bot.qual_due(0, 0, now))
        self.assertFalse(bot.qual_due(bot.ORDER_TARGET, 0, now))
        self.assertFalse(bot.qual_due(0, now - 60, now))

    def test_spot_only_symbols(self):
        for symbol in bot.SYMBOLS:
            self.assertTrue(symbol.endswith("-USD"))
            self.assertNotIn("PERP", symbol)


if __name__ == "__main__":
    unittest.main()

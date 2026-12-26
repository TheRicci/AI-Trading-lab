import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "functions-aws", "shared"))

import macro_features as mf


def _make_bars(closes, start_vol=1_000_000):
    bars = []
    for i, c in enumerate(closes):
        bars.append({
            "date": f"2026-10-{(i % 28) + 1:02d}",
            "open": c - 0.5,
            "high": c + 1.0,
            "low": c - 1.0,
            "close": float(c),
            "volume": start_vol + (i * 10_000),
        })
    return bars


class TestMacroFeatures(unittest.TestCase):
    def test_compute_ticker_technicals_equity(self):
        closes = [100.0 + i * 0.5 for i in range(60)]
        bars = _make_bars(closes)
        tech = mf.compute_ticker_technicals(bars, is_yield=False)
        self.assertIsNotNone(tech)
        self.assertEqual(tech["last_close"], closes[-1])
        self.assertGreater(tech["ret_1d_pct"], 0)
        self.assertGreater(tech["ret_5d_pct"], 0)
        self.assertGreater(tech["ret_20d_pct"], 0)
        self.assertGreater(tech["dist_sma20_pct"], 0)
        self.assertGreater(tech["dist_sma50_pct"], 0)
        self.assertGreater(tech["rsi_14"], 70.0)
        self.assertGreater(tech["atr_14_pct"], 0)
        self.assertGreater(tech["rel_volume"], 1.0)
        self.assertAlmostEqual(tech["range_pos_20d"], 1.0 - (1.0 / (closes[-1] - closes[-20] + 2.0)), places=1)

    def test_compute_ticker_technicals_yield(self):
        closes = [4.0 + i * 0.02 for i in range(25)]
        bars = _make_bars(closes)
        tech = mf.compute_ticker_technicals(bars, is_yield=True)
        self.assertEqual(tech["last_close"], round(closes[-1], 4))
        self.assertAlmostEqual(tech["chg_1d_bps"], 2.0, places=1)
        self.assertAlmostEqual(tech["chg_5d_bps"], 10.0, places=1)
        self.assertAlmostEqual(tech["chg_20d_bps"], 40.0, places=1)
        self.assertNotIn("rsi_14", tech)

    def test_classify_vix_regime(self):
        self.assertEqual(mf.classify_vix_regime(1.08), "backwardation")
        self.assertEqual(mf.classify_vix_regime(0.95), "elevated")
        self.assertEqual(mf.classify_vix_regime(0.88), "normal")
        self.assertEqual(mf.classify_vix_regime(0.80), "contango")
        self.assertEqual(mf.classify_vix_regime(None), "unknown")

    def test_format_macro_context_compact(self):
        sample = {
            "as_of": "2026-12-26T17:00:00Z",
            "vix_vix3m_ratio": 1.04,
            "vix_regime": "backwardation",
            "hyg_lqd_5d_diff_pct": -0.6,
            "curve_10y_3m_bps": 45.0,
            "macro": {
                "vix": {"last_close": 22.4, "ret_1d_pct": 8.5},
                "vix3m": {"last_close": 21.5},
                "us3m": {"last_close": 4.10, "chg_5d_bps": -5.0},
                "us5y": {"last_close": 4.25, "chg_5d_bps": 12.0},
                "us10y": {"last_close": 4.55, "chg_5d_bps": 15.0},
                "dxy": {"last_close": 106.2, "ret_1d_pct": 0.4, "ret_5d_pct": 1.1},
                "wti": {"last_close": 71.5, "ret_1d_pct": -1.2, "ret_5d_pct": 2.0},
                "gold": {"last_close": 2650.0, "ret_1d_pct": 0.5, "ret_5d_pct": -0.3},
                "spy": {"last_close": 600.0, "ret_1d_pct": -0.5, "ret_5d_pct": -1.2, "ret_20d_pct": 2.1, "dist_sma20_pct": -0.8, "dist_sma50_pct": 1.5, "rsi_14": 46.0, "atr_14_pct": 1.1, "rel_volume": 1.2},
            },
            "ticker_technicals": {
                "NVDA": {"last_close": 140.0, "ret_5d_pct": 3.2, "ret_20d_pct": 8.4, "dist_sma20_pct": 2.1, "rsi_14": 62.0, "atr_14_pct": 3.4, "rel_volume": 1.5},
            },
        }
        txt_full = mf.format_macro_context(sample, is_groq=False, tickers=["NVDA"])
        txt_groq = mf.format_macro_context(sample, is_groq=True, tickers=["NVDA"])
        self.assertIn("VIX/VIX3M=1.04 [backwardation]", txt_full)
        self.assertIn("10Y=4.55% (+15bp 5d)", txt_full)
        self.assertIn("10Y-3M=+45bp", txt_full)
        self.assertIn("NVDA=$140.0", txt_full)
        self.assertLess(len(txt_groq), len(txt_full) + 40)


if __name__ == "__main__":
    unittest.main()

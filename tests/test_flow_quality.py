"""
test_flow_quality.py - Unit tests for the pure flow-quality helpers in
functions-aws/flow-scraper/flow_quality.py.

The flow-scraper directory is gitignored/deployed locally, so these tests skip
cleanly when that local module is not present.
"""

import importlib.util
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FLOW_QUALITY_PATH = REPO_ROOT / "functions-aws" / "flow-scraper" / "flow_quality.py"


def _load_flow_quality():
    spec = importlib.util.spec_from_file_location("flow_quality", FLOW_QUALITY_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(FLOW_QUALITY_PATH.exists(), "local flow-scraper module not present")
class TestFlowQuality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fq = _load_flow_quality()

    def _print(self, **overrides):
        base = {
            "ticker": "TEST",
            "category": "single_stock",
            "type": "call",
            "strike": 100.0,
            "expiry": "2026-12-24",
            "dte": 5,
            "time_ny": "10:00:00",
            "exec_type": "SWEEP",
            "side": "ASK",
            "side_confidence": "high",
            "trade_usd": 300_000.0,
            "print_oi_ratio": 2.0,
            "vol_oi_ratio": 4.0,
            "pct_of_day_vol": 5.0,
            "stock_price": 100.0,
            "print_id": f"TEST|{overrides.get('time_ny', '10:00:00')}|{overrides.get('type', 'call')}",
        }
        base.update(overrides)
        return base

    def _pipeline(self, prints, ticker_flow=None, as_of_minute=None):
        flow = [dict(p) for p in prints]
        self.fq.attach_det_tags(flow)
        digest = self.fq.classify_flow_structures(flow, ticker_flow)
        self.fq.score_whale_prints(flow, ticker_flow, data_as_of_minute=as_of_minute)
        return flow, digest

    # ── Side inference ────────────────────────────────────────────────
    def test_side_inference_confidence(self):
        fq = self.fq
        self.assertEqual(fq.infer_trade_side_detail(2.10, 1.90, 2.10)[:2], ("ASK", "high"))
        self.assertEqual(fq.infer_trade_side_detail(2.05, 1.90, 2.10)[:2], ("ASK", "medium"))
        self.assertEqual(fq.infer_trade_side_detail(2.00, 1.90, 2.10)[:2], ("MID", "low"))
        self.assertEqual(fq.infer_trade_side_detail(1.95, 1.90, 2.10)[:2], ("BID", "medium"))
        self.assertEqual(fq.infer_trade_side_detail(1.90, 1.90, 2.10)[:2], ("BID", "high"))
        side, conf, _src, _as_of = fq.infer_trade_side_detail(0, 0, 0)
        self.assertIsNone(side)
        self.assertEqual(conf, "unknown")
        self.assertEqual(fq.infer_trade_side(2.10, 1.90, 2.10), "ASK")

    def test_expiry_buckets_and_opening_proxy(self):
        fq = self.fq
        self.assertEqual(fq.expiry_bucket(0), "0-2d")
        self.assertEqual(fq.expiry_bucket(2), "0-2d")
        self.assertEqual(fq.expiry_bucket(3), "3-7d")
        self.assertEqual(fq.expiry_bucket(7), "3-7d")
        self.assertEqual(fq.expiry_bucket(8), "8-45d")
        self.assertEqual(fq.expiry_bucket(45), "8-45d")
        self.assertEqual(fq.expiry_bucket(46), "46-180d")
        self.assertEqual(fq.expiry_bucket(180), "46-180d")
        self.assertEqual(fq.expiry_bucket(181), "181d+")
        self.assertEqual(fq.expiry_bucket(None), "unknown")
        self.assertEqual(fq.opening_proxy(1.0, 1.0), "high")
        self.assertEqual(fq.opening_proxy(0.5, 1.0), "medium")
        self.assertEqual(fq.opening_proxy(0.1, 5.0), "medium")
        self.assertEqual(fq.opening_proxy(0.1, 1.0), "low")

    # ── Deterministic tags ────────────────────────────────────────────
    def test_attach_det_tags_symmetric_and_side_aware(self):
        fq = self.fq
        prints = [
            self._print(side="BID", type="call"),
            self._print(side="BID", type="put"),
            self._print(ticker="SPY", category="index_etf", side="ASK", type="put"),
            self._print(side="ASK", type="call", exec_type="SWEEP"),
            self._print(side="ASK", type="call", exec_type="BLOCK", vol_oi_ratio=3.0),
            self._print(side="BID", type="call", exec_type="SWEEP"),
            self._print(side="MID", type="put", exec_type="SWEEP"),
        ]
        fq.attach_det_tags(prints)
        self.assertEqual(prints[0]["det_tag"], "CALL_SOLD_AT_BID")
        self.assertEqual(prints[1]["det_tag"], "PUT_SOLD_AT_BID")
        self.assertEqual(prints[2]["det_tag"], "ETF_PUT_HEDGE?")
        self.assertEqual(prints[3]["det_tag"], "ASK_SWEEP")
        self.assertEqual(prints[4]["det_tag"], "ASK_BLOCK")
        # BID/MID prints must never become ASK directional tags.
        self.assertNotIn(prints[5]["det_tag"], ("ASK_SWEEP", "ASK_BLOCK"))
        self.assertNotIn(prints[6]["det_tag"], ("ASK_SWEEP", "ASK_BLOCK"))

    # ── Structure / hedge classification ──────────────────────────────
    def test_risk_reversal_structure_flagged(self):
        prints = [
            self._print(type="call", side="ASK", time_ny="10:00:00", expiry="2026-12-24", print_id="rr1"),
            self._print(type="put", side="BID", time_ny="10:04:00", expiry="2026-12-24", print_id="rr2"),
        ]
        flow, digest = self._pipeline(prints)
        d = digest[0]
        self.assertEqual(d["structure_guess"], "risk_reversal_or_synthetic_long")
        self.assertEqual(d["hedge_risk"], "medium")
        self.assertTrue(any("risk reversal" in n for n in d["notes"]))
        by_id = {r["print_id"]: r for r in flow}
        self.assertEqual(by_id["rr1"]["flow_category"], "directional_long")
        self.assertEqual(by_id["rr1"]["hedge_risk"], "medium")
        self.assertEqual(by_id["rr2"]["flow_category"], "support")
        self.assertFalse(by_id["rr2"]["directional_lead"])
        # Ask leg can be a lead but a hedged/structured print must not alarm.
        self.assertFalse(by_id["rr1"]["unusual_alarm"])

    def test_far_apart_legs_are_not_risk_reversal(self):
        prints = [
            self._print(type="call", side="ASK", time_ny="10:00:00", expiry="2026-12-24", print_id="far1"),
            self._print(type="put", side="BID", time_ny="13:00:00", expiry="2026-12-24", print_id="far2"),
        ]
        _flow, digest = self._pipeline(prints)
        self.assertNotIn("risk_reversal", digest[0]["structure_guess"])

    def test_long_straddle_is_vol_structure_not_direction(self):
        prints = [
            self._print(type="call", side="ASK", time_ny="10:00:00", expiry="2026-12-24", print_id="st1"),
            self._print(type="put", side="ASK", time_ny="10:02:00", expiry="2026-12-24", print_id="st2"),
        ]
        flow, digest = self._pipeline(prints)
        d = digest[0]
        self.assertEqual(d["structure_guess"], "long_straddle_or_strangle")
        self.assertGreater(d["vol_structure_premium_usd"], 0)
        self.assertEqual(d["directional_long_premium_usd"], 0)
        for r in flow:
            self.assertEqual(r["flow_category"], "vol_structure")
            self.assertFalse(r["directional_lead"])
            self.assertFalse(r["unusual_alarm"])

    def test_index_etf_put_is_hedge_macro(self):
        prints = [
            self._print(ticker="SPY", category="index_etf", type="put", side="ASK", trade_usd=900_000.0, print_id="spy1"),
        ]
        flow, digest = self._pipeline(prints)
        r = flow[0]
        self.assertEqual(r["det_tag"], "ETF_PUT_HEDGE?")
        self.assertEqual(r["flow_category"], "hedge_or_macro")
        self.assertEqual(r["hedge_risk"], "high")
        self.assertFalse(r["directional_lead"])
        self.assertFalse(r["unusual_alarm"])
        self.assertLessEqual(r["whale_score"], 5.5)
        self.assertEqual(digest[0]["structure_guess"], "index_put_hedge_or_macro")
        self.assertEqual(digest[0]["hedge_risk"], "high")

    # ── Scoring / ranking / alarms ────────────────────────────────────
    def test_clean_ask_sweep_can_alarm(self):
        prints = [
            self._print(
                type="call", side="ASK", side_confidence="high", exec_type="SWEEP",
                trade_usd=1_000_000.0, print_oi_ratio=5.0, pct_of_day_vol=10.0, print_id="lead1",
            ),
        ]
        tf = [{"ticker": "TEST", "call_premium_usd": 1_000_000, "put_premium_usd": 0}]
        flow, _digest = self._pipeline(prints, ticker_flow=tf, as_of_minute=10 * 60 + 30)
        r = flow[0]
        self.assertEqual(r["det_tag"], "ASK_SWEEP")
        self.assertEqual(r["flow_category"], "directional_long")
        self.assertTrue(r["directional_lead"])
        self.assertGreaterEqual(r["whale_score"], 6.3)
        self.assertTrue(r["unusual_alarm"])
        self.assertEqual(r["age_min"], 30)
        self.assertEqual(r["lead_rank"], 1)
        self.assertEqual(r["day_rank"], 1)

    def test_overwrite_cannot_lead_or_alarm_and_ranks_after_lead(self):
        prints = [
            self._print(
                type="call", side="BID", exec_type="SWEEP", time_ny="15:50:00",
                expiry="2026-12-18", trade_usd=2_000_000.0, print_oi_ratio=5.0,
                pct_of_day_vol=12.0, print_id="ovw1",
            ),
            self._print(
                type="call", side="ASK", side_confidence="high", exec_type="SWEEP", time_ny="10:00:00",
                expiry="2026-12-24", trade_usd=120_000.0, print_oi_ratio=1.0, pct_of_day_vol=5.0,
                print_id="lead2",
            ),
        ]
        tf = [{"ticker": "TEST", "call_premium_usd": 500_000, "put_premium_usd": 500_000}]
        flow, _digest = self._pipeline(prints, ticker_flow=tf)
        by_id = {r["print_id"]: r for r in flow}
        ovw = by_id["ovw1"]
        self.assertEqual(ovw["flow_category"], "overwrite")
        self.assertEqual(ovw["det_tag"], "CALL_SOLD_AT_BID")
        self.assertFalse(ovw["directional_lead"])
        self.assertFalse(ovw["unusual_alarm"])
        self.assertLessEqual(ovw["whale_score"], 5.5)
        lead = by_id["lead2"]
        self.assertTrue(lead["directional_lead"])
        self.assertEqual(lead["lead_rank"], 1)
        self.assertEqual(lead["day_rank"], 1)
        self.assertEqual(ovw["day_rank"], 2)

    def test_low_confidence_or_mid_ask_not_lead(self):
        prints = [
            self._print(exec_type="SWEEP", side="ASK", side_confidence="low", print_id="lowc"),
            self._print(exec_type="SWEEP", side="MID", side_confidence="high", print_id="midc"),
        ]
        flow, _digest = self._pipeline(prints)
        for r in flow:
            self.assertFalse(r["directional_lead"])
            self.assertFalse(r["unusual_alarm"])
            self.assertEqual(r["flow_category"], "unclear")

    def test_missing_ticker_flow_uses_feed_premium_not_dollar_one(self):
        prints = [
            self._print(type="call", side="ASK", exec_type="SWEEP", trade_usd=100_000.0, print_id="m1"),
            self._print(type="call", side="BID", exec_type="BLOCK", trade_usd=100_000.0, print_id="m2"),
        ]
        flow, _digest = self._pipeline(prints, ticker_flow=None)
        by_id = {r["print_id"]: r for r in flow}
        # Fallback denominator is the ticker's feed premium (200k), not $1.
        self.assertAlmostEqual(by_id["m1"]["pct_ticker_prem"], 50.0, places=1)

    def test_multi_leg_is_not_ranked_or_alarmed(self):
        prints = [
            self._print(exec_type="MULTI-LEG", multi_leg="MULTI-LEG", trade_usd=2_000_000.0, print_id="ml1"),
            self._print(type="call", side="ASK", exec_type="SWEEP", trade_usd=500_000.0, print_id="ml2"),
        ]
        flow, digest = self._pipeline(prints)
        by_id = {r["print_id"]: r for r in flow}
        self.assertEqual(by_id["ml1"]["whale_score"], 0.0)
        self.assertFalse(by_id["ml1"]["unusual_alarm"])
        self.assertIsNone(by_id["ml1"]["lead_rank"])
        self.assertNotIn("day_rank", by_id["ml1"])
        self.assertEqual(by_id["ml2"]["day_rank"], 1)
        stats = self.fq.compute_flow_stats(flow, digest)
        self.assertEqual(stats["multi_leg_prints"], 1)
        self.assertEqual(stats["single_leg_prints"], 1)
        self.assertEqual(stats["directional_leads"], 1)


if __name__ == "__main__":
    unittest.main()

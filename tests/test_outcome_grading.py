import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import grade_outcomes as go


def _bars(pairs):
    return [{"date": d, "close": float(c)} for d, c in pairs]


class TestOutcomeGrading(unittest.TestCase):
    def test_forward_returns_long_and_short(self):
        bars = _bars([
            ("2026-12-01", 100),
            ("2026-12-02", 102),
            ("2026-12-03", 105),
            ("2026-12-04", 104),
            ("2026-12-07", 110),
        ])
        fwd_long = go.compute_forward_returns(bars, "2026-12-01", direction=1, horizons=(1, 3, 4))
        fwd_short = go.compute_forward_returns(bars, "2026-12-01", direction=-1, horizons=(1, 3, 4))
        self.assertEqual(fwd_long[1], 2.0)
        self.assertEqual(fwd_long[3], 4.0)
        self.assertEqual(fwd_long[4], 10.0)
        self.assertEqual(fwd_short[1], -2.0)
        self.assertEqual(fwd_short[4], -10.0)

    def test_summarize_groups(self):
        rows = [
            {"bot": "a", "fwd": {1: 2.0, 3: -1.0}},
            {"bot": "a", "fwd": {1: 4.0, 3: 3.0}},
            {"bot": "b", "fwd": {1: -2.0}},
        ]
        s = go.summarize_groups(rows, lambda r: r["bot"], horizons=(1, 3))
        self.assertEqual(s["a"]["horizons"]["1d"]["win_rate_pct"], 100.0)
        self.assertEqual(s["a"]["horizons"]["1d"]["median_pct"], 3.0)
        self.assertEqual(s["a"]["horizons"]["3d"]["win_rate_pct"], 50.0)
        self.assertEqual(s["b"]["horizons"]["1d"]["win_rate_pct"], 0.0)

    def test_grade_trades_and_flow_leads(self):
        bars = {"SPY": _bars([("2026-12-01", 100), ("2026-12-02", 101), ("2026-12-03", 103), ("2026-12-04", 104)])}
        trades = [
            {"botName": "flow_gemini", "usedModel": "gemini-3.6-flash", "ticker": "SPY", "position": "long", "timestamp": "2026-12-01T15:10:00Z"},
            {"botName": "fed_gptoss", "usedModel": "openai/gpt-oss-120b", "ticker": "SPY", "position": "short", "timestamp": "2026-12-01T15:10:00Z"},
        ]
        gt = go.grade_trades(trades, bars)
        self.assertEqual(len(gt), 2)
        self.assertEqual(gt[0]["fwd"][1], 1.0)
        self.assertEqual(gt[1]["fwd"][1], -1.0)

        flow_docs = [{
            "date": "2026-12-01",
            "flow_feed": [
                {"ticker": "SPY", "type": "call", "directional_lead": True, "det_tag": "ASK_SWEEP", "expiry_bucket": "8-45d", "side_confidence": "high", "unusual_alarm": True, "whale_score": 7.5},
                {"ticker": "SPY", "type": "call", "directional_lead": False, "det_tag": "CALL_SOLD_AT_BID"},
            ],
        }]
        gl = go.grade_flow_leads(flow_docs, bars)
        self.assertEqual(len(gl), 1)
        self.assertEqual(gl[0]["fwd"][3], 4.0)


if __name__ == "__main__":
    unittest.main()

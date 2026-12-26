from datetime import datetime, timezone
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "functions-aws", "shared"))
import specialists as sp


class TestSpecialists(unittest.TestCase):
    def test_should_refresh_flow_brief_windows(self):
        # 2026-12-28 is Monday. 10:05 EST = 15:05 UTC.
        in_window = datetime(2026, 12, 28, 15, 5, tzinfo=timezone.utc)
        out_of_window = datetime(2026, 12, 28, 16, 20, tzinfo=timezone.utc)
        weekend = datetime(2026, 12, 26, 15, 5, tzinfo=timezone.utc)

        self.assertTrue(sp.should_refresh_flow_brief(None, now_dt=in_window))
        self.assertFalse(sp.should_refresh_flow_brief(None, now_dt=out_of_window))
        self.assertFalse(sp.should_refresh_flow_brief(None, now_dt=weekend))
        self.assertTrue(sp.should_refresh_flow_brief(None, now_dt=weekend, force=True))

        # Cooldown blocks repeat call in same window
        recent = {"generated_at": "2026-12-28T14:55:00Z"}
        self.assertFalse(sp.should_refresh_flow_brief(recent, now_dt=in_window))

    def test_format_fed_and_flow_briefs(self):
        fed_b = {
            "generated_at": "2026-12-28T14:50:00Z",
            "stance": "priced_in",
            "surprise_score": 0,
            "priced_in_assessment": "Futures already discount hold.",
            "new_vs_repeated": ["Warsh repeated patience"],
            "conflicts": ["Daly sounded softer on labor"],
            "invalidation": "Hot CPI shifts 2Y +15bp",
            "must_see_raw": ["Warsh", "QT"],
        }
        txt_fed = sp.format_fed_brief(fed_b)
        self.assertIn("Stance: priced_in", txt_fed)
        self.assertIn("get_fed_detail", txt_fed)

        flow_b = {
            "generated_at": "2026-12-28T15:05:00Z",
            "directional_candidates": [{"ticker": "NVDA", "direction": "long", "conviction": "high", "why": "Repeated 30d ask sweeps"}],
            "hedges_or_noise": ["SPY 0DTE puts"],
            "multi_expiry_notes": ["NVDA Jan+Feb call build"],
            "conflicts": ["RSI near 72"],
            "invalidation": "Break below SMA20",
            "must_see_raw": ["NVDA"],
        }
        txt_flow = sp.format_flow_brief(flow_b)
        self.assertIn("NVDA LONG (high:", txt_flow)
        self.assertIn("get_flow_detail", txt_flow)

    def test_format_empty_brief(self):
        self.assertEqual(sp.format_fed_brief(None), "")
        self.assertEqual(sp.format_flow_brief({}), "")


if __name__ == "__main__":
    unittest.main()

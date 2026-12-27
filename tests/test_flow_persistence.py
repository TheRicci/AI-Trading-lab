import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "functions-aws", "shared"))
import flow_persistence as fp


class TestFlowPersistence(unittest.TestCase):
    def test_compute_persistence_and_repeat_alarms(self):
        docs = [
            {
                "date": "2026-12-21",
                "flow_digest": [
                    {"ticker": "NVDA", "dir_long_usd": 2_000_000, "dir_short_usd": 200_000, "alarm_count": 1},
                    {"ticker": "QQQ", "dir_long_usd": 100_000, "dir_short_usd": 1_500_000, "alarm_count": 0},
                ],
            },
            {
                "date": "2026-12-22",
                "flow_digest": [
                    {"ticker": "NVDA", "dir_long_usd": 1_800_000, "dir_short_usd": 100_000, "alarm_count": 1},
                ],
            },
            {
                "date": "2026-12-23",
                "flow_digest": [
                    {"ticker": "NVDA", "dir_long_usd": 900_000, "dir_short_usd": 0, "alarm_count": 0},
                    {"ticker": "MU", "dir_long_usd": 4_000_000, "dir_short_usd": 0, "alarm_count": 1},
                ],
            },
        ]
        res = fp.compute_flow_persistence(docs, window_days=5)
        self.assertEqual(res["NVDA"]["direction"], "LONG")
        self.assertEqual(res["NVDA"]["persist_days"], 3)
        self.assertEqual(res["NVDA"]["window_days"], 3)
        self.assertEqual(res["NVDA"]["repeat_alarms"], 2)
        self.assertEqual(res["QQQ"]["direction"], "SHORT")
        self.assertEqual(res["QQQ"]["persist_days"], 1)
        self.assertEqual(fp.format_persistence_tag(res["NVDA"]), "persist=3/3d LONG repeat_alarms=2")

        block = fp.format_persistence_block(res)
        self.assertIn("NVDA: persist=3/3d LONG", block)
        self.assertNotIn("MU:", block)  # single-day print stays in tape, not repeated block

    def test_fallback_to_flow_feed_when_digest_missing(self):
        docs = [
            {
                "date": "2026-12-22",
                "flow_feed": [
                    {"ticker": "AMD", "type": "put", "directional_lead": True, "trade_usd": 500_000, "unusual_alarm": True},
                    {"ticker": "AMD", "type": "call", "directional_lead": False, "trade_usd": 999_000},
                ],
            },
            {
                "date": "2026-12-23",
                "flow_feed": [
                    {"ticker": "AMD", "type": "put", "directional_lead": True, "trade_usd": 700_000, "unusual_alarm": True},
                ],
            },
        ]
        res = fp.compute_flow_persistence(docs, window_days=5)
        self.assertEqual(res["AMD"]["direction"], "SHORT")
        self.assertEqual(res["AMD"]["persist_days"], 2)
        self.assertEqual(res["AMD"]["repeat_alarms"], 2)


if __name__ == "__main__":
    unittest.main()

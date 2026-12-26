import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import event_study as es


class TestEventStudy(unittest.TestCase):
    def test_select_non_overlapping(self):
        self.assertEqual(es.select_non_overlapping([2, 4, 8, 12, 25, 26], min_gap=10), [2, 12, 25])

    def test_bootstrap_median_ci(self):
        vals = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
        lo, hi = es.bootstrap_median_ci(vals, n_boot=200, seed=1)
        self.assertLessEqual(lo, 4.0)
        self.assertGreaterEqual(hi, 4.0)

    def test_evaluate_event_on_etf_split(self):
        bars = [{"date": f"2020-01-{i+1:02d}", "close": 100.0 + i} for i in range(60)]
        res = es.evaluate_event_on_etf(bars, [5, 6, 20, 45], horizons=(5,), min_gap=10, train_frac=0.7)
        # Non-overlapping keeps 5, 20, 45 (split at 42)
        self.assertEqual(res["event_count"], 3)
        h5 = res["horizons"]["5d"]
        self.assertEqual(h5["full"]["n"], 3)
        self.assertEqual(h5["train"]["n"], 2)
        self.assertEqual(h5["test_oos"]["n"], 1)
        self.assertEqual(h5["full"]["win_rate_pct"], 100.0)


if __name__ == "__main__":
    unittest.main()

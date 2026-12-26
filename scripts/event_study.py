"""
Historical Event-Study Engine v0 (Phase 4 — Standalone, Deterministic Python).

Uses pure stdlib + requests (reuses functions-aws/shared/macro_features.py) over
multi-year Yahoo Finance daily history to measure conditional forward returns
vs. unconditional baselines for clean price/volatility/rates regimes.

Guardrails:
  - Non-overlapping event selection (min_gap trading days between signals)
  - Minimum sample check (MIN_N = 20)
  - Chronological train/test (70% / 30% out-of-sample) split
  - Median, p10/p90 tails, win-rate uplift vs baseline, bootstrap 95% CI

Usage:
  python scripts/event_study.py
  python scripts/event_study.py --range 15y --out docs/event_study_v0.json
"""
import argparse
import json
import os
import random
import statistics
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "functions-aws", "shared"))

import macro_features as mf

TARGET_ETFS = ("SPY", "QQQ", "TLT", "GLD", "UUP", "XLF", "XLE")
DRIVER_SYMBOLS = ("^VIX", "^VIX3M", "^TNX", "DX-Y.NYB")
HORIZONS = (5, 10, 20)
MIN_N = 20


def _index_by_date(bars):
    return {b["date"]: b["close"] for b in bars}


def _sma(closes, idx, window):
    if idx + 1 < window:
        return None
    return sum(closes[idx + 1 - window : idx + 1]) / float(window)


def _rsi_series(closes, period=14):
    """Return list of Wilder RSI(period) aligned to closes (None until warmed up)."""
    out = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, period + 1)]
    losses = [max(-(closes[i] - closes[i - 1]), 0.0) for i in range(1, period + 1)]
    avg_g = sum(gains) / period
    avg_l = sum(losses) / period
    out[period] = 100.0 if avg_l == 0 else round(100.0 - 100.0 / (1.0 + avg_g / avg_l), 2)
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0.0)) / period
        out[i] = 100.0 if avg_l == 0 else round(100.0 - 100.0 / (1.0 + avg_g / avg_l), 2)
    return out


def select_non_overlapping(indices, min_gap=10):
    """Greedily keep indices separated by at least `min_gap` bars."""
    kept = []
    last = -min_gap - 1
    for i in sorted(indices):
        if i - last >= min_gap:
            kept.append(i)
            last = i
    return kept


def _quantile(sorted_vals, q):
    if not sorted_vals:
        return None
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac, 2)


def bootstrap_median_ci(vals, n_boot=400, seed=42):
    if len(vals) < 5:
        return [None, None]
    rng = random.Random(seed)
    n = len(vals)
    meds = []
    for _ in range(n_boot):
        sample = [vals[rng.randrange(n)] for _ in range(n)]
        meds.append(statistics.median(sample))
    meds.sort()
    return [_quantile(meds, 0.025), _quantile(meds, 0.975)]


def compute_stats(vals, baseline_vals):
    if not vals:
        return None
    sv = sorted(vals)
    win = sum(1 for v in vals if v > 0) / len(vals) * 100.0
    base_win = (sum(1 for v in baseline_vals if v > 0) / len(baseline_vals) * 100.0) if baseline_vals else None
    base_med = statistics.median(baseline_vals) if baseline_vals else None
    return {
        "n": len(vals),
        "low_sample": len(vals) < MIN_N,
        "win_rate_pct": round(win, 1),
        "baseline_win_pct": round(base_win, 1) if base_win is not None else None,
        "uplift_pp": round(win - base_win, 1) if base_win is not None else None,
        "median_pct": round(statistics.median(vals), 2),
        "baseline_median_pct": round(base_med, 2) if base_med is not None else None,
        "p10_pct": _quantile(sv, 0.10),
        "p90_pct": _quantile(sv, 0.90),
        "median_ci95": bootstrap_median_ci(vals),
    }


def evaluate_event_on_etf(etf_bars, event_indices, horizons=HORIZONS, min_gap=10, train_frac=0.7):
    """Evaluate forward returns (full + chronological train/test) for event indices."""
    closes = [b["close"] for b in etf_bars]
    clean_idx = select_non_overlapping([i for i in event_indices if 0 <= i < len(closes)], min_gap=min_gap)
    split_pos = int(len(closes) * train_frac)

    out = {"event_count": len(clean_idx), "horizons": {}}
    for h in horizons:
        all_base = [(closes[i + h] / closes[i] - 1.0) * 100.0 for i in range(len(closes) - h) if closes[i] > 0]
        full_vals = [(closes[i + h] / closes[i] - 1.0) * 100.0 for i in clean_idx if i + h < len(closes) and closes[i] > 0]
        train_vals = [(closes[i + h] / closes[i] - 1.0) * 100.0 for i in clean_idx if i < split_pos and i + h < split_pos and closes[i] > 0]
        test_vals = [(closes[i + h] / closes[i] - 1.0) * 100.0 for i in clean_idx if i >= split_pos and i + h < len(closes) and closes[i] > 0]

        train_base = [(closes[i + h] / closes[i] - 1.0) * 100.0 for i in range(max(0, split_pos - h)) if closes[i] > 0]
        test_base = [(closes[i + h] / closes[i] - 1.0) * 100.0 for i in range(split_pos, max(split_pos, len(closes) - h)) if closes[i] > 0]

        out["horizons"][f"{h}d"] = {
            "full": compute_stats(full_vals, all_base),
            "train": compute_stats(train_vals, train_base),
            "test_oos": compute_stats(test_vals, test_base),
        }
    return out


def build_event_indices(etf_bars, drivers, spy_bars):
    """Return dict of event_name -> list of matching indices in etf_bars."""
    vix_map = _index_by_date(drivers.get("^VIX", []))
    vix3m_map = _index_by_date(drivers.get("^VIX3M", []))
    tnx_bars = drivers.get("^TNX", [])
    tnx_pos = {b["date"]: i for i, b in enumerate(tnx_bars)}
    dxy_bars = drivers.get("DX-Y.NYB", [])
    dxy_pos = {b["date"]: i for i, b in enumerate(dxy_bars)}

    spy_closes = [b["close"] for b in spy_bars]
    spy_sma20 = {spy_bars[i]["date"]: _sma(spy_closes, i, 20) for i in range(len(spy_bars))}
    spy_close_map = _index_by_date(spy_bars)

    etf_closes = [b["close"] for b in etf_bars]
    etf_rsi = _rsi_series(etf_closes, 14)

    events = {
        "vix_backwardation_weak_spy": [],
        "tnx_spike_5d_20bp": [],
        "dxy_impulse_5d_1p5pct": [],
        "rsi_oversold_lt35": [],
    }

    for i, b in enumerate(etf_bars):
        d = b["date"]
        # 1. VIX/VIX3M > 1.0 AND SPY < SMA20
        v, v3 = vix_map.get(d), vix3m_map.get(d)
        sc, ss = spy_close_map.get(d), spy_sma20.get(d)
        if v and v3 and v3 > 0 and (v / v3) > 1.0 and sc and ss and sc < ss:
            events["vix_backwardation_weak_spy"].append(i)

        # 2. ^TNX 5-day jump >= +20 bps (0.20 percentage points)
        ti = tnx_pos.get(d)
        if ti is not None and ti >= 5 and (tnx_bars[ti]["close"] - tnx_bars[ti - 5]["close"]) >= 0.20:
            events["tnx_spike_5d_20bp"].append(i)

        # 3. DXY 5-day rally >= +1.5%
        di = dxy_pos.get(d)
        if di is not None and di >= 5 and dxy_bars[di - 5]["close"] > 0:
            if (dxy_bars[di]["close"] / dxy_bars[di - 5]["close"] - 1.0) >= 0.015:
                events["dxy_impulse_5d_1p5pct"].append(i)

        # 4. Target ETF RSI(14) < 35
        if etf_rsi[i] is not None and etf_rsi[i] < 35.0:
            events["rsi_oversold_lt35"].append(i)

    return events


def main():
    parser = argparse.ArgumentParser(description="Standalone Historical Event-Study Engine v0.")
    parser.add_argument("--range", dest="range_str", default="15y", help="Yahoo Finance range (e.g. 10y, 15y, max).")
    parser.add_argument("--min-gap", type=int, default=10, help="Min trading days between non-overlapping events.")
    parser.add_argument("--out", type=str, default="", help="Optional JSON output path.")
    args = parser.parse_args()

    print(f"Fetching {args.range_str} daily bars from Yahoo Finance...")
    drivers = {}
    for sym in DRIVER_SYMBOLS:
        drivers[sym] = mf.fetch_yahoo_daily(sym, range_str=args.range_str, timeout=20)
        print(f"  driver {sym:8s}: {len(drivers[sym])} bars ({drivers[sym][0]['date']} -> {drivers[sym][-1]['date']})")

    etf_data = {}
    for sym in TARGET_ETFS:
        etf_data[sym] = mf.fetch_yahoo_daily(sym, range_str=args.range_str, timeout=20)
        print(f"  etf    {sym:8s}: {len(etf_data[sym])} bars ({etf_data[sym][0]['date']} -> {etf_data[sym][-1]['date']})")

    spy_bars = etf_data["SPY"]
    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "range": args.range_str,
        "min_gap": args.min_gap,
        "min_n": MIN_N,
        "results": {},
    }

    print("\n=== EVENT STUDY v0 SUMMARY (10d forward, full vs OOS) ===")
    for sym in TARGET_ETFS:
        events = build_event_indices(etf_data[sym], drivers, spy_bars)
        report["results"][sym] = {}
        for ev_name, idxs in events.items():
            res = evaluate_event_on_etf(etf_data[sym], idxs, horizons=HORIZONS, min_gap=args.min_gap)
            report["results"][sym][ev_name] = res
            h10 = res["horizons"]["10d"]
            f, oos = h10["full"], h10["test_oos"]
            if f:
                oos_str = (
                    f"OOS n={oos['n']} win={oos['win_rate_pct']}% med={oos['median_pct']:+.2f}%"
                    if oos else "OOS n=0"
                )
                flag = " [LOW_N]" if f["low_sample"] else ""
                print(
                    f"  {sym:4s} | {ev_name:26s} | n={f['n']:3d}{flag} | "
                    f"win={f['win_rate_pct']:4.1f}% (base {f['baseline_win_pct']:4.1f}%, {f['uplift_pp']:+5.1f}pp) | "
                    f"med={f['median_pct']:+5.2f}% CI={f['median_ci95']} | {oos_str}"
                )

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"\nSaved JSON report to {args.out}")


if __name__ == "__main__":
    main()

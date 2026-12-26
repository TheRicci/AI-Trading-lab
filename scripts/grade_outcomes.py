"""
Outcome & Forward-Return Grading Script (Phase 2 — Measurement Foundation).

Measures +1d / +3d / +5d / +10d forward UNDERLYING returns for:
  1. Executed bot trades from Cosmos DB `Trades`
  2. Directional options flow leads from Cosmos DB `FlowSignals`
  3. Centralized monthly Tavily usage from Cosmos DB `ServiceUsage`

Pure stdlib + requests + azure-cosmos (reuses functions-aws/shared/macro_features.py).
Usage:
  python scripts/grade_outcomes.py --days 14
  python scripts/grade_outcomes.py --days 14 --out docs/outcomes_latest.json
"""
import argparse
import bisect
import json
import os
import re
import statistics
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "functions-aws", "shared"))

import macro_features as mf

HORIZONS = (1, 3, 5, 10)


def compute_forward_returns(bars, entry_date, direction=1, horizons=HORIZONS):
    """Compute direction-aligned forward close-to-close % returns from entry_date.

    `bars` must be ascending list of {"date": "YYYY-MM-DD", "close": float}.
    If entry_date is non-trading, uses the next available trading bar.
    """
    if not bars or not entry_date:
        return {}
    dates = [b["date"] for b in bars]
    idx = bisect.bisect_left(dates, entry_date)
    if idx >= len(bars):
        return {}
    entry_px = bars[idx]["close"]
    if not entry_px or entry_px <= 0:
        return {}
    out = {}
    for h in horizons:
        t_idx = idx + h
        if t_idx < len(bars):
            raw_pct = (bars[t_idx]["close"] / entry_px - 1.0) * 100.0
            out[h] = round(raw_pct * (1 if direction >= 0 else -1), 2)
    return out


def summarize_groups(rows, group_key_fn, horizons=HORIZONS):
    """Aggregate N, hit-rate %, and median % return per group and horizon."""
    buckets = {}
    for row in rows:
        gk = group_key_fn(row)
        buckets.setdefault(gk, []).append(row)
    summary = {}
    for gk, items in sorted(buckets.items(), key=lambda kv: str(kv[0])):
        entry = {"n": len(items), "horizons": {}}
        for h in horizons:
            vals = [it["fwd"].get(h) for it in items if h in (it.get("fwd") or {})]
            if not vals:
                continue
            wins = sum(1 for v in vals if v > 0)
            entry["horizons"][f"{h}d"] = {
                "n": len(vals),
                "win_rate_pct": round((wins / len(vals)) * 100.0, 1),
                "median_pct": round(statistics.median(vals), 2),
                "mean_pct": round(sum(vals) / len(vals), 2),
            }
        summary[str(gk)] = entry
    return summary


def grade_trades(trades, bars_by_ticker):
    graded = []
    for t in trades:
        tk = (t.get("ticker") or "").upper()
        ts = t.get("timestamp") or ""
        entry_date = ts[:10]
        if not tk or not entry_date or tk not in bars_by_ticker:
            continue
        pos = (t.get("position") or t.get("action") or "").lower()
        direction = -1 if pos in ("short", "sell") else 1
        fwd = compute_forward_returns(bars_by_ticker[tk], entry_date, direction=direction)
        if not fwd:
            continue
        graded.append({
            "botName": t.get("botName", "?"),
            "usedModel": t.get("usedModel") or t.get("llmModel") or "?",
            "ticker": tk,
            "date": entry_date,
            "direction": direction,
            "fwd": fwd,
        })
    return graded


def grade_flow_leads(flow_docs, bars_by_ticker):
    graded = []
    for doc in flow_docs:
        d = doc.get("date") or ""
        for r in (doc.get("flow_feed") or []):
            if not r.get("directional_lead"):
                continue
            tk = (r.get("ticker") or "").upper()
            if not tk or tk not in bars_by_ticker:
                continue
            opt_t = (r.get("type") or "").lower()
            if opt_t not in ("call", "put"):
                continue
            direction = 1 if opt_t == "call" else -1
            fwd = compute_forward_returns(bars_by_ticker[tk], d, direction=direction)
            if not fwd:
                continue
            graded.append({
                "date": d,
                "ticker": tk,
                "det_tag": r.get("det_tag") or r.get("exec_type") or "?",
                "expiry_bucket": r.get("expiry_bucket") or "unknown",
                "side_confidence": r.get("side_confidence") or "unknown",
                "unusual_alarm": bool(r.get("unusual_alarm")),
                "whale_score": float(r.get("whale_score") or 0),
                "fwd": fwd,
            })
    return graded


def _load_cosmos_creds():
    ep = os.environ.get("COSMOS_ENDPOINT")
    key = os.environ.get("COSMOS_KEY")
    if ep and key:
        return ep, key
    tfvars_path = os.path.join(ROOT, "terraform-aws", "terraform.tfvars")
    txt = open(tfvars_path, encoding="utf-8").read()
    ep = re.search(r'cosmos_endpoint\s*=\s*"([^"]+)"', txt).group(1)
    key = re.search(r'cosmos_key\s*=\s*"([^"]+)"', txt).group(1)
    return ep, key


def _print_summary(title, summary):
    print(f"\n=== {title} ===")
    if not summary:
        print("  (no graded samples with completed forward horizons yet)")
        return
    for k, v in summary.items():
        parts = []
        for h in HORIZONS:
            hs = v["horizons"].get(f"{h}d")
            if hs:
                parts.append(f"{h}d: {hs['win_rate_pct']}% win, med {hs['median_pct']:+.2f}% (n={hs['n']})")
        print(f"  {k:26s} | n={v['n']:3d} | " + (" | ".join(parts) if parts else "pending"))


def main():
    parser = argparse.ArgumentParser(description="Grade bot trades and directional flow leads.")
    parser.add_argument("--days", type=int, default=21, help="Lookback window in calendar days.")
    parser.add_argument("--out", type=str, default="", help="Optional path to write JSON report.")
    args = parser.parse_args()

    from azure.cosmos import CosmosClient
    ep, key = _load_cosmos_creds()
    db = CosmosClient(ep, key).get_database_client("TradingBots")
    since = (datetime.now(timezone.utc) - timedelta(days=args.days)).strftime("%Y-%m-%d")

    trades = list(db.get_container_client("Trades").query_items(
        f"SELECT c.botName, c.usedModel, c.llmModel, c.ticker, c.position, c.action, c.timestamp "
        f"FROM c WHERE c.timestamp >= '{since}'",
        enable_cross_partition_query=True,
    ))
    flow_docs = list(db.get_container_client("FlowSignals").query_items(
        f"SELECT c.date, c.flow_feed FROM c WHERE c.date >= '{since}'",
        enable_cross_partition_query=True,
    ))

    tickers = sorted({
        (t.get("ticker") or "").upper() for t in trades if t.get("ticker")
    } | {
        (r.get("ticker") or "").upper()
        for doc in flow_docs
        for r in (doc.get("flow_feed") or [])
        if r.get("directional_lead") and r.get("ticker")
    })
    print(f"Loaded {len(trades)} trades, {len(flow_docs)} flow docs, {len(tickers)} unique tickers since {since}")

    bars_by_ticker = {}
    for tk in tickers:
        try:
            bars_by_ticker[tk] = mf.fetch_yahoo_daily(tk, range_str="3mo", timeout=10)
        except Exception:
            pass

    g_trades = grade_trades(trades, bars_by_ticker)
    g_leads = grade_flow_leads(flow_docs, bars_by_ticker)

    by_bot = summarize_groups(g_trades, lambda r: r["botName"])
    by_tag = summarize_groups(g_leads, lambda r: r["det_tag"])
    by_alarm = summarize_groups(g_leads, lambda r: "ALARM" if r["unusual_alarm"] else "lead_no_alarm")
    by_dte = summarize_groups(g_leads, lambda r: r["expiry_bucket"])

    _print_summary("BOT TRADES (DIRECTION-ALIGNED)", by_bot)
    _print_summary("FLOW LEADS BY TAG", by_tag)
    _print_summary("FLOW LEADS: ALARM VS NON-ALARM", by_alarm)
    _print_summary("FLOW LEADS BY EXPIRY BUCKET", by_dte)

    # Centralized service usage if present
    try:
        usage_rows = list(db.get_container_client("ServiceUsage").query_items(
            "SELECT c.id, c.month, c.service, c.cloud, c.keyRole, c.used, c.updatedAt FROM c",
            enable_cross_partition_query=True,
        ))
        if usage_rows:
            print("\n=== SERVICE USAGE (CENTRALIZED) ===")
            for u in sorted(usage_rows, key=lambda x: x.get("id", "")):
                print(f"  {u.get('id'):32s} | used={u.get('used')} | updated={u.get('updatedAt')}")
    except Exception:
        pass

    if args.out:
        report = {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "since": since,
            "by_bot": by_bot,
            "flow_by_tag": by_tag,
            "flow_by_alarm": by_alarm,
            "flow_by_dte": by_dte,
        }
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"\nWrote report to {args.out}")


if __name__ == "__main__":
    main()

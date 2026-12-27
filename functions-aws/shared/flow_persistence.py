"""
Multi-Day Options Flow Persistence (pure stdlib).

Computes 3-5 day directional ASK-side accumulation & repeat-alarm counts
from recent daily FlowSignals / S3 flow_signals/*.json snapshots.
Zero external API calls or LLM quota cost.
"""


def _daily_ticker_stats(doc):
    """Return {ticker: {'long_usd': float, 'short_usd': float, 'alarms': int}} for one day."""
    out = {}
    for d in (doc.get("flow_digest") or []):
        tk = (d.get("ticker") or "").strip().upper()
        if not tk:
            continue
        rec = out.setdefault(tk, {"long_usd": 0.0, "short_usd": 0.0, "alarms": 0})
        rec["long_usd"] += float(d.get("dir_long_usd") or 0)
        rec["short_usd"] += float(d.get("dir_short_usd") or 0)
        rec["alarms"] += int(d.get("alarm_count") or 0)

    # Supplement / fallback from flow_feed if digest lacked directional totals or alarm counts
    feed_seen = {}
    for r in (doc.get("flow_feed") or []):
        if not r.get("directional_lead"):
            continue
        tk = (r.get("ticker") or "").strip().upper()
        if not tk:
            continue
        usd = float(r.get("trade_usd") or 0)
        opt_t = (r.get("type") or "").lower()
        fr = feed_seen.setdefault(tk, {"long_usd": 0.0, "short_usd": 0.0, "alarms": 0})
        if opt_t == "call":
            fr["long_usd"] += usd
        elif opt_t == "put":
            fr["short_usd"] += usd
        if r.get("unusual_alarm"):
            fr["alarms"] += 1

    for tk, fr in feed_seen.items():
        rec = out.setdefault(tk, {"long_usd": 0.0, "short_usd": 0.0, "alarms": 0})
        if rec["long_usd"] == 0 and rec["short_usd"] == 0:
            rec["long_usd"] = fr["long_usd"]
            rec["short_usd"] = fr["short_usd"]
        if rec["alarms"] == 0 and fr["alarms"] > 0:
            rec["alarms"] = fr["alarms"]

    return out


def compute_flow_persistence(daily_docs, window_days=5):
    """Aggregate directional persistence over the most recent `window_days` trading days.

    Returns {ticker: {
        'direction': 'LONG'|'SHORT',
        'persist_days': int,
        'window_days': int,
        'days_long': int,
        'days_short': int,
        'repeat_alarms': int,
        'net_dir_usd': float,
    }}.
    """
    if not daily_docs:
        return {}

    by_date = {}
    for doc in daily_docs:
        if not isinstance(doc, dict):
            continue
        d = str(doc.get("session_date") or doc.get("date") or "")[:10]
        if not d:
            continue
        by_date[d] = doc

    ordered_dates = sorted(by_date.keys())[-max(1, int(window_days)):]
    window_n = len(ordered_dates)
    if window_n == 0:
        return {}

    agg = {}
    for d in ordered_dates:
        stats = _daily_ticker_stats(by_date[d])
        for tk, st in stats.items():
            long_u = st["long_usd"]
            short_u = st["short_usd"]
            alarms = st["alarms"]
            if long_u == 0 and short_u == 0 and alarms == 0:
                continue
            rec = agg.setdefault(tk, {
                "days_long": 0,
                "days_short": 0,
                "repeat_alarms": 0,
                "long_usd": 0.0,
                "short_usd": 0.0,
            })
            if long_u > short_u:
                rec["days_long"] += 1
            elif short_u > long_u:
                rec["days_short"] += 1
            rec["repeat_alarms"] += alarms
            rec["long_usd"] += long_u
            rec["short_usd"] += short_u

    out = {}
    for tk, rec in agg.items():
        net_usd = rec["long_usd"] - rec["short_usd"]
        if rec["days_long"] > rec["days_short"]:
            direction = "LONG"
            persist_days = rec["days_long"]
        elif rec["days_short"] > rec["days_long"]:
            direction = "SHORT"
            persist_days = rec["days_short"]
        elif net_usd >= 0 and rec["days_long"] > 0:
            direction = "LONG"
            persist_days = rec["days_long"]
        elif rec["days_short"] > 0:
            direction = "SHORT"
            persist_days = rec["days_short"]
        else:
            continue
        out[tk] = {
            "direction": direction,
            "persist_days": persist_days,
            "window_days": window_n,
            "days_long": rec["days_long"],
            "days_short": rec["days_short"],
            "repeat_alarms": rec["repeat_alarms"],
            "net_dir_usd": round(net_usd, 0),
        }
    return out


def format_persistence_tag(info):
    """Compact inline badge for tape rows, e.g. 'persist=3/5d LONG repeat_alarms=2'."""
    if not info:
        return ""
    bits = [f"persist={info['persist_days']}/{info['window_days']}d {info['direction']}"]
    if info.get("repeat_alarms", 0) >= 2:
        bits.append(f"repeat_alarms={info['repeat_alarms']}")
    return " ".join(bits)


def format_persistence_block(persist_map, max_tickers=6):
    """Render concise multi-day accumulation summary for prompt injection."""
    if not persist_map:
        return ""
    # Only surface tickers showing genuine multi-day persistence (>=2 days) or repeat alarms (>=2)
    ranked = [
        (tk, info) for tk, info in persist_map.items()
        if info.get("persist_days", 0) >= 2 or info.get("repeat_alarms", 0) >= 2
    ]
    if not ranked:
        return ""
    ranked.sort(
        key=lambda kv: (kv[1]["persist_days"], kv[1]["repeat_alarms"], abs(kv[1]["net_dir_usd"])),
        reverse=True,
    )
    window_n = ranked[0][1]["window_days"]
    lines = [f"Multi-Day Flow Persistence (last {window_n}d — boost over 1-day prints, do not block Day-1 [ALARM]):"]
    for tk, info in ranked[:max_tickers]:
        net_m = info["net_dir_usd"] / 1_000_000.0
        alarm_s = f" | alarms={info['repeat_alarms']}" if info["repeat_alarms"] > 0 else ""
        lines.append(
            f"  - {tk}: persist={info['persist_days']}/{info['window_days']}d {info['direction']} "
            f"(net=${net_m:+.1f}M{alarm_s})"
        )
    return "\n".join(lines) + "\n"

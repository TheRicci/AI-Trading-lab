"""
Domain Specialist LLM Briefs (Phase 3b — Progressive Disclosure).

Uses Groq `openai/gpt-oss-120b` by default to avoid Gemini free-tier 429/503 spikes.
Generates strict, validated JSON briefs once per Fed scrape (4x/day) and throttled
to pre-session windows for Flow (~3x/day: ~10:05, 12:40, 15:30 ET).
All calls are non-fatal: on any error, bots seamlessly fall back to raw signals.
"""
from datetime import datetime, timedelta, timezone
import json
import logging
import re
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

DEFAULT_SPECIALIST_MODEL = "openai/gpt-oss-120b"
NY_TZ = ZoneInfo("America/New_York")

# Pre-session ET windows (hour, minute) where a fresh flow_brief is allowed.
FLOW_BRIEF_WINDOWS_ET = ((10, 5), (12, 40), (15, 30))
FLOW_BRIEF_WINDOW_TOL_MIN = 15
FLOW_BRIEF_MIN_COOLDOWN_MIN = 45


def _call_groq_json(prompt, api_key, model=DEFAULT_SPECIALIST_MODEL, timeout=30, max_tokens=1200):
    if not api_key:
        return None
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    base_messages = [
        {"role": "system", "content": "You are a concise, factual financial research analyst. Return ONLY valid JSON with all requested keys."},
        {"role": "user", "content": prompt},
    ]
    for use_json_mode in (True, False):
        body = {
            "model": model,
            "messages": base_messages,
            "temperature": 0.2,
            "max_tokens": max_tokens,
        }
        if use_json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            resp = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=body,
                timeout=timeout,
            )
            if not resp.ok:
                logger.warning(
                    f"[specialists] Groq HTTP {resp.status_code} (json_mode={use_json_mode}): {resp.text[:180]}"
                )
                if resp.status_code == 400 and use_json_mode:
                    continue
                return None
            content = resp.json()["choices"][0]["message"].get("content") or ""
            m = re.search(r"\{.*\}", content, re.DOTALL)
            if not m:
                if use_json_mode:
                    continue
                return None
            return json.loads(m.group(0))
        except Exception as e:
            logger.warning(f"[specialists] Groq brief call failed (json_mode={use_json_mode}, non-fatal): {e}")
            if use_json_mode:
                continue
            return None
    return None


def should_refresh_flow_brief(existing_brief, now_dt=None, force=False):
    """Throttle flow_brief to ~3x/day near pre-session ET windows (10:05, 12:40, 15:30)."""
    if force:
        return True
    now_utc = now_dt or datetime.now(timezone.utc)
    if existing_brief and existing_brief.get("generated_at"):
        try:
            prev = datetime.strptime(existing_brief["generated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if (now_utc - prev) < timedelta(minutes=FLOW_BRIEF_MIN_COOLDOWN_MIN):
                return False
        except Exception:
            pass
    now_ny = now_utc.astimezone(NY_TZ)
    if now_ny.weekday() >= 5:
        return False
    cur_min = now_ny.hour * 60 + now_ny.minute
    for h, m in FLOW_BRIEF_WINDOWS_ET:
        if abs(cur_min - (h * 60 + m)) <= FLOW_BRIEF_WINDOW_TOL_MIN:
            return True
    return False


def build_fed_brief(signal, api_key, model=DEFAULT_SPECIALIST_MODEL):
    """Generate structured JSON Fed Specialist brief from scraped speeches + macro rates."""
    if not signal or not api_key:
        return None
    parts = []
    mc = signal.get("macro_context") or {}
    if mc.get("macro"):
        m = mc["macro"]
        rate_bits = []
        for k, lbl in (("us3m", "3M"), ("us5y", "5Y"), ("us10y", "10Y")):
            r = m.get(k) or {}
            if r.get("last_close") is not None:
                rate_bits.append(f"{lbl}={r['last_close']:.2f}% (5d {r.get('chg_5d_bps')}bp)")
        for k, lbl in (("dxy", "DXY"), ("tlt", "TLT"), ("shy", "SHY")):
            x = m.get(k) or {}
            if x.get("last_close") is not None:
                rate_bits.append(f"{lbl}={x['last_close']:.2f} (5d {x.get('ret_5d_pct')}%)")
        parts.append("RATES/MACRO: " + " | ".join(rate_bits))

    for ts in (signal.get("tavily_summaries") or [])[:3]:
        if ts.get("summary"):
            parts.append(f"BASELINE [{ts.get('tag', '')}]: {ts['summary'][:300]}")
    for s in (signal.get("speeches") or [])[:6]:
        ex = (s.get("excerpt") or "")[:300]
        parts.append(f"SPEECH {s.get('speaker', '?')} ({s.get('date', '?')}): {s.get('title', '?')} | {ex}")
    if signal.get("financialjuice_headlines"):
        parts.append("LIVE HEADLINES:\n- " + "\n- ".join(signal["financialjuice_headlines"][:14]))

    prompt = (
        "Analyze ONLY the Federal Reserve data below. Do NOT invent numbers or events.\n"
        "Focus on incremental FORWARD policy surprise (future rate path + QE/QT) vs what rates already price in.\n"
        "Return ONLY valid JSON with ALL keys present (use [] if none, \"\" if not applicable):\n"
        "{\n"
        '  "stance": "hawkish_surprise" | "dovish_surprise" | "priced_in" | "mixed",\n'
        '  "surprise_score": int (-5 to +5, 0 if priced in),\n'
        '  "priced_in_assessment": "<=25 words",\n'
        '  "new_vs_repeated": ["up to 3 short bullets citing speaker/date"],\n'
        '  "conflicts": ["up to 2 contradictions or caveats"],\n'
        '  "invalidation": "<=18 words",\n'
        '  "must_see_raw": ["up to 2 exact speakers/topics worth drilling into"]\n'
        "}\n\n"
        + "\n".join(parts)
    )
    data = _call_groq_json(prompt, api_key, model=model, max_tokens=1200)
    if not isinstance(data, dict) or "stance" not in data:
        return None
    data.setdefault("priced_in_assessment", "")
    data.setdefault("new_vs_repeated", [])
    data.setdefault("conflicts", [])
    data.setdefault("invalidation", "")
    data.setdefault("must_see_raw", [])
    data["version"] = "specialist_v1"
    data["model"] = model
    data["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return data


def build_flow_brief(flow_digest, top_leads, macro_context, api_key, model=DEFAULT_SPECIALIST_MODEL):
    """Generate structured JSON Flow Specialist brief from digest + top leads + technicals."""
    if (not flow_digest and not top_leads) or not api_key:
        return None
    parts = []
    tt = (macro_context or {}).get("ticker_technicals") or {}
    if flow_digest:
        dig_lines = []
        for d in flow_digest[:12]:
            tk = d.get("ticker", "?")
            t = tt.get(tk) or {}
            trend = f"vsSMA20={t.get('dist_sma20_pct')}% RSI={t.get('rsi_14')}" if t else "trend=n/a"
            earn = f" EARNINGS {d.get('earnings_days_until')}d" if d.get("earnings_near") else ""
            dig_lines.append(
                f"{tk}: struct={d.get('structure_guess')} hedge_risk={d.get('hedge_risk')} "
                f"dir_long=${d.get('dir_long_usd', 0):,} dir_short=${d.get('dir_short_usd', 0):,} "
                f"ow=${d.get('overwrite_usd', 0):,} {trend}{earn}"
            )
        parts.append("FLOW DIGEST:\n- " + "\n- ".join(dig_lines))

    if top_leads:
        lead_lines = []
        for r in top_leads[:12]:
            lead_lines.append(
                f"{r.get('ticker')} {str(r.get('type', '?')).upper()} ${r.get('strike')} ({r.get('dte')}d) "
                f"W={r.get('whale_score')} {r.get('det_tag')} side_conf={r.get('side_confidence')} "
                f"struct={r.get('structure_guess')} hedge={r.get('hedge_risk')} ${r.get('trade_usd', 0):,} "
                f"tkPrem%={r.get('pct_ticker_prem')} print/OI={r.get('print_oi_ratio')}"
            )
        parts.append("TOP DIRECTIONAL LEADS:\n- " + "\n- ".join(lead_lines))

    prompt = (
        "Analyze ONLY the options flow data below. Do NOT invent prints, strikes, or prices.\n"
        "Highlight multi-expiry accumulation, cross-ticker rotation, hedges/overwrites to ignore, and trend/earnings conflicts.\n"
        "Return ONLY valid JSON with ALL keys present (use [] if none, \"\" if not applicable):\n"
        "{\n"
        '  "directional_candidates": [{"ticker": "SYM", "direction": "long"|"short", "conviction": "high"|"med"|"low", "why": "<=16 words"}],\n'
        '  "hedges_or_noise": ["up to 3 short items"],\n'
        '  "multi_expiry_notes": ["up to 2 observations"],\n'
        '  "conflicts": ["up to 2 trend/earnings/structure conflicts"],\n'
        '  "invalidation": "<=18 words",\n'
        '  "must_see_raw": ["up to 3 ticker symbols worth drilling into via get_flow_detail"]\n'
        "}\n\n"
        + "\n".join(parts)
    )
    data = _call_groq_json(prompt, api_key, model=model, max_tokens=1200)
    if not isinstance(data, dict) or "directional_candidates" not in data:
        return None
    data.setdefault("hedges_or_noise", [])
    data.setdefault("multi_expiry_notes", [])
    data.setdefault("conflicts", [])
    data.setdefault("invalidation", "")
    data.setdefault("must_see_raw", [])
    data["version"] = "specialist_v1"
    data["model"] = model
    data["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return data


def format_fed_brief(brief):
    if not brief or not isinstance(brief, dict):
        return ""
    lines = [
        f"\n[FED SPECIALIST BRIEF v1 | {brief.get('generated_at', '?')}]",
        f"Stance: {brief.get('stance', '?')} | Surprise Score: {brief.get('surprise_score', '?')}/5",
        f"Priced-In Check: {brief.get('priced_in_assessment', '?')}",
    ]
    if brief.get("new_vs_repeated"):
        lines.append("New vs Repeated: " + "; ".join(str(x) for x in brief["new_vs_repeated"][:3]))
    if brief.get("conflicts"):
        lines.append("Conflicts: " + "; ".join(str(x) for x in brief["conflicts"][:2]))
    if brief.get("invalidation"):
        lines.append(f"Invalidation: {brief['invalidation']}")
    if brief.get("must_see_raw"):
        lines.append("Drill-down suggested (`get_fed_detail`): " + ", ".join(str(x) for x in brief["must_see_raw"][:2]))
    return "\n".join(lines) + "\n"


def format_flow_brief(brief):
    if not brief or not isinstance(brief, dict):
        return ""
    lines = [f"\n[FLOW SPECIALIST BRIEF v1 | {brief.get('generated_at', '?')}]"]
    cands = brief.get("directional_candidates") or []
    if cands:
        fmt_c = [
            f"{c.get('ticker')} {str(c.get('direction', '?')).upper()} ({c.get('conviction', '?')}: {c.get('why', '')})"
            for c in cands[:4] if isinstance(c, dict)
        ]
        if fmt_c:
            lines.append("Candidates: " + " | ".join(fmt_c))
    if brief.get("hedges_or_noise"):
        lines.append("Hedges/Noise: " + "; ".join(str(x) for x in brief["hedges_or_noise"][:3]))
    if brief.get("multi_expiry_notes"):
        lines.append("Multi-Expiry: " + "; ".join(str(x) for x in brief["multi_expiry_notes"][:2]))
    if brief.get("conflicts"):
        lines.append("Conflicts: " + "; ".join(str(x) for x in brief["conflicts"][:2]))
    if brief.get("invalidation"):
        lines.append(f"Invalidation: {brief['invalidation']}")
    if brief.get("must_see_raw"):
        lines.append("Drill-down suggested (`get_flow_detail`): " + ", ".join(str(x) for x in brief["must_see_raw"][:3]))
    return "\n".join(lines) + "\n"

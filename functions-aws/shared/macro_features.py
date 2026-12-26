"""
Shared Macro & Minimal Trend Feature Layer (pure requests + stdlib).

Zero heavy deps (no yfinance/pandas/numpy) so AWS Lambdas stay tiny and fast.
Fetches ~3 months of daily OHLCV from Yahoo Finance's public v8 chart JSON API
and computes deterministic macro regime ratios + minimal per-ticker technicals.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import logging

import requests

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# Core macro, volatility, rates, FX, commodities, credit, and broad equity proxies.
MACRO_SYMBOLS = {
    "^VIX": ("vix", "VIX"),
    "^VIX3M": ("vix3m", "VIX3M"),
    "^TNX": ("us10y", "10Y"),
    "^FVX": ("us5y", "5Y"),
    "^IRX": ("us3m", "3M"),
    "DX-Y.NYB": ("dxy", "DXY"),
    "CL=F": ("wti", "WTI"),
    "GC=F": ("gold", "Gold"),
    "HYG": ("hyg", "HYG"),
    "LQD": ("lqd", "LQD"),
    "SPY": ("spy", "SPY"),
    "QQQ": ("qqq", "QQQ"),
    "TLT": ("tlt", "TLT"),
    "SHY": ("shy", "SHY"),
}

# Yield tickers whose Yahoo close is already quoted in percentage points (e.g. 4.35 = 4.35%).
YIELD_KEYS = {"us10y", "us5y", "us3m"}


def fetch_yahoo_daily(symbol, range_str="3mo", timeout=10, session=None):
    """Fetch daily OHLCV bars from Yahoo Finance v8 chart JSON endpoint.

    Returns a list of dicts sorted ascending by date:
      {"date": "YYYY-MM-DD", "open": float, "high": float, "low": float, "close": float, "volume": int}
    """
    encoded = requests.utils.quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}"
    params = {"range": range_str, "interval": "1d", "includePrePost": "false"}
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    http = session or requests
    r = http.get(url, params=params, headers=headers, timeout=timeout)
    if not r.ok:
        raise RuntimeError(f"Yahoo HTTP {r.status_code} for {symbol}")

    data = r.json()
    results = (data.get("chart") or {}).get("result") or []
    if not results:
        raise RuntimeError(f"Empty Yahoo chart result for {symbol}")

    res = results[0]
    timestamps = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    bars = []
    for i, ts in enumerate(timestamps):
        c = closes[i] if i < len(closes) else None
        if c is None:
            continue
        dt_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        h = highs[i] if i < len(highs) and highs[i] is not None else c
        l = lows[i] if i < len(lows) and lows[i] is not None else c
        o = opens[i] if i < len(opens) and opens[i] is not None else c
        v = volumes[i] if i < len(volumes) and volumes[i] is not None else 0
        bars.append({
            "date": dt_str,
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "volume": int(v),
        })
    return bars


def _pct_change(curr, prev):
    if curr is None or prev is None or prev == 0:
        return None
    return round((curr / prev - 1.0) * 100.0, 2)


def _compute_rsi(closes, period=14):
    """Wilder's RSI(14) on ascending close list."""
    if len(closes) <= period:
        return None
    gains = []
    losses = []
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(delta, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-delta, 0.0)) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _compute_atr_pct(bars, period=14):
    """14-day Wilder ATR expressed as percentage of last close."""
    if len(bars) <= period or bars[-1]["close"] <= 0:
        return None
    trs = []
    for i in range(1, len(bars)):
        h = bars[i]["high"]
        l = bars[i]["low"]
        pc = bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(trs) < period:
        return None
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return round((atr / bars[-1]["close"]) * 100.0, 2)


def compute_ticker_technicals(bars, is_yield=False):
    """Compute minimal deterministic technical context from daily OHLCV bars."""
    if not bars:
        return None
    closes = [b["close"] for b in bars]
    last = closes[-1]
    out = {
        "date": bars[-1]["date"],
        "last_close": round(last, 4 if is_yield else 2),
        "ret_1d_pct": _pct_change(last, closes[-2]) if len(closes) >= 2 else None,
        "ret_5d_pct": _pct_change(last, closes[-6]) if len(closes) >= 6 else None,
        "ret_20d_pct": _pct_change(last, closes[-21]) if len(closes) >= 21 else None,
    }
    if is_yield:
        out["chg_1d_bps"] = round((last - closes[-2]) * 100.0, 1) if len(closes) >= 2 else None
        out["chg_5d_bps"] = round((last - closes[-6]) * 100.0, 1) if len(closes) >= 6 else None
        out["chg_20d_bps"] = round((last - closes[-21]) * 100.0, 1) if len(closes) >= 21 else None
        return out

    if len(closes) >= 20:
        sma20 = sum(closes[-20:]) / 20.0
        out["dist_sma20_pct"] = _pct_change(last, sma20)
        high20 = max(b["high"] for b in bars[-20:])
        low20 = min(b["low"] for b in bars[-20:])
        if high20 > low20:
            out["range_pos_20d"] = round((last - low20) / (high20 - low20), 2)
    else:
        out["dist_sma20_pct"] = None
        out["range_pos_20d"] = None

    if len(closes) >= 50:
        sma50 = sum(closes[-50:]) / 50.0
        out["dist_sma50_pct"] = _pct_change(last, sma50)
    else:
        out["dist_sma50_pct"] = None

    out["rsi_14"] = _compute_rsi(closes, 14)
    out["atr_14_pct"] = _compute_atr_pct(bars, 14)

    vols = [b["volume"] for b in bars]
    if len(vols) >= 21:
        avg_vol20 = sum(vols[-21:-1]) / 20.0
        out["rel_volume"] = round(vols[-1] / avg_vol20, 2) if avg_vol20 > 0 else None
    else:
        out["rel_volume"] = None

    return out


def classify_vix_regime(vix_vix3m_ratio):
    if vix_vix3m_ratio is None:
        return "unknown"
    if vix_vix3m_ratio >= 1.0:
        return "backwardation"
    if vix_vix3m_ratio >= 0.92:
        return "elevated"
    if vix_vix3m_ratio <= 0.85:
        return "contango"
    return "normal"


def fetch_macro_snapshot(extra_tickers=None, max_workers=6, timeout=10):
    """Fetch macro regime indicators + optional per-ticker technicals concurrently."""
    now = datetime.now(timezone.utc)
    jobs = [(sym, key, sym in ("^TNX", "^FVX", "^IRX"), True) for sym, (key, _) in MACRO_SYMBOLS.items()]
    seen_extra = set()
    for tk in (extra_tickers or []):
        t = (tk or "").strip().upper()
        if not t or t in MACRO_SYMBOLS or t in seen_extra:
            continue
        seen_extra.add(t)
        jobs.append((t, t, False, False))

    macro = {}
    ticker_technicals = {}
    missing = []

    def _run_job(sym, key, is_yield, is_macro):
        bars = fetch_yahoo_daily(sym, range_str="3mo", timeout=timeout)
        tech = compute_ticker_technicals(bars, is_yield=is_yield)
        return sym, key, is_macro, tech

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_run_job, *j) for j in jobs]
        for fut in as_completed(futures):
            try:
                sym, key, is_macro, tech = fut.result()
                if tech is None:
                    missing.append(sym)
                    continue
                if is_macro:
                    macro[key] = tech
                else:
                    ticker_technicals[key] = tech
            except Exception as e:
                logger.warning(f"[macro_features] fetch failed: {e}")

    # Derived regime ratios
    vix = (macro.get("vix") or {}).get("last_close")
    vix3m = (macro.get("vix3m") or {}).get("last_close")
    ratio = round(vix / vix3m, 3) if vix and vix3m and vix3m > 0 else None

    hyg_5d = (macro.get("hyg") or {}).get("ret_5d_pct")
    lqd_5d = (macro.get("lqd") or {}).get("ret_5d_pct")
    hyg_lqd_5d = round(hyg_5d - lqd_5d, 2) if hyg_5d is not None and lqd_5d is not None else None

    us10y = (macro.get("us10y") or {}).get("last_close")
    us3m = (macro.get("us3m") or {}).get("last_close")
    curve_10y_3m_bps = round((us10y - us3m) * 100.0, 1) if us10y is not None and us3m is not None else None

    return {
        "as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "vix_vix3m_ratio": ratio,
        "vix_regime": classify_vix_regime(ratio),
        "hyg_lqd_5d_diff_pct": hyg_lqd_5d,
        "curve_10y_3m_bps": curve_10y_3m_bps,
        "macro": macro,
        "ticker_technicals": ticker_technicals,
        "missing_symbols": sorted(missing),
    }


def _fmt_pct(val):
    if val is None:
        return "n/a"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.1f}%"


def _fmt_bps(val):
    if val is None:
        return "n/a"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.0f}bp"


def format_ticker_trend_line(ticker, tech):
    if not tech:
        return ""
    parts = [f"{ticker}=${tech.get('last_close', '?')}"]
    if tech.get("ret_5d_pct") is not None:
        parts.append(f"5d={_fmt_pct(tech['ret_5d_pct'])}")
    if tech.get("ret_20d_pct") is not None:
        parts.append(f"20d={_fmt_pct(tech['ret_20d_pct'])}")
    if tech.get("dist_sma20_pct") is not None:
        parts.append(f"vsSMA20={_fmt_pct(tech['dist_sma20_pct'])}")
    if tech.get("dist_sma50_pct") is not None:
        parts.append(f"vsSMA50={_fmt_pct(tech['dist_sma50_pct'])}")
    if tech.get("rsi_14") is not None:
        parts.append(f"RSI={tech['rsi_14']:.0f}")
    if tech.get("atr_14_pct") is not None:
        parts.append(f"ATR={tech['atr_14_pct']:.1f}%")
    if tech.get("rel_volume") is not None:
        parts.append(f"rVol={tech['rel_volume']:.1f}x")
    return " | ".join(parts)


def format_macro_context(macro_data, is_groq=False, tickers=None):
    """Render a compact, deterministic macro + minimal trend block for LLM prompts."""
    if not macro_data or not macro_data.get("macro"):
        return ""

    m = macro_data["macro"]
    lines = ["\n\n=== MACRO & VOLATILITY REGIME ==="]
    lines.append(f"As Of: {macro_data.get('as_of', 'unknown')}")

    # Line 1: Volatility & credit
    vix = m.get("vix") or {}
    vix3m = m.get("vix3m") or {}
    ratio = macro_data.get("vix_vix3m_ratio")
    regime = macro_data.get("vix_regime", "unknown")
    vol_parts = []
    if vix.get("last_close") is not None:
        vol_parts.append(f"VIX={vix['last_close']:.1f} ({_fmt_pct(vix.get('ret_1d_pct'))} 1d)")
    if vix3m.get("last_close") is not None:
        vol_parts.append(f"VIX3M={vix3m['last_close']:.1f}")
    if ratio is not None:
        vol_parts.append(f"VIX/VIX3M={ratio:.2f} [{regime}]")
    hyg_diff = macro_data.get("hyg_lqd_5d_diff_pct")
    if hyg_diff is not None:
        vol_parts.append(f"HYG-LQD 5d={_fmt_pct(hyg_diff)}")
    if vol_parts:
        lines.append("Vol/Credit: " + " | ".join(vol_parts))

    # Line 2: Rates & curve
    rate_parts = []
    for k, lbl in (("us3m", "3M"), ("us5y", "5Y"), ("us10y", "10Y")):
        r = m.get(k) or {}
        if r.get("last_close") is not None:
            rate_parts.append(f"{lbl}={r['last_close']:.2f}% ({_fmt_bps(r.get('chg_5d_bps'))} 5d)")
    if macro_data.get("curve_10y_3m_bps") is not None:
        rate_parts.append(f"10Y-3M={macro_data['curve_10y_3m_bps']:+.0f}bp")
    if rate_parts:
        lines.append("Rates: " + " | ".join(rate_parts))

    # Line 3: FX & commodities
    fx_parts = []
    for k, lbl in (("dxy", "DXY"), ("wti", "WTI"), ("gold", "Gold")):
        x = m.get(k) or {}
        if x.get("last_close") is not None:
            fx_parts.append(f"{lbl}={x['last_close']:.1f} (1d {_fmt_pct(x.get('ret_1d_pct'))}, 5d {_fmt_pct(x.get('ret_5d_pct'))})")
    if fx_parts:
        lines.append("FX/Cmdty: " + " | ".join(fx_parts))

    # Line 4: Broad benchmark trends
    bench_limit = 4
    bench_lines = []
    for k, lbl in (("spy", "SPY"), ("qqq", "QQQ"), ("tlt", "TLT"), ("shy", "SHY"))[:bench_limit]:
        b = m.get(k)
        if b:
            if is_groq:
                bench_lines.append(
                    f"{lbl} {_fmt_pct(b.get('ret_1d_pct'))}/1d {_fmt_pct(b.get('ret_5d_pct'))}/5d "
                    f"vsSMA20={_fmt_pct(b.get('dist_sma20_pct'))} RSI={b.get('rsi_14') or '?'}"
                )
            else:
                bench_lines.append(format_ticker_trend_line(lbl, b))
    if bench_lines:
        lines.append("Trend: " + (" | ".join(bench_lines) if is_groq else "\n  - " + "\n  - ".join(bench_lines)))

    # Optional extra ticker technicals
    tt = macro_data.get("ticker_technicals") or {}
    if tickers and tt:
        cap = 5 if is_groq else 10
        tk_lines = [format_ticker_trend_line(t, tt[t]) for t in tickers if t in tt][:cap]
        if tk_lines:
            lines.append("Watchlist Trend:\n  - " + "\n  - ".join(tk_lines))

    return "\n".join(lines) + "\n"

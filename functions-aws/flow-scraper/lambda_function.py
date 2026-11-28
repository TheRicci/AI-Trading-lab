"""
Flow Scraper — gathers free options flow intelligence from:
  1. CBOE Delayed Options CDN (all expirations, Vol/OI spikes, dollar notional,
     IV30, Net GEX, Call/Put Walls) — with Yahoo Finance 2-step crumb fallback
  2. CBOE Daily Market Statistics (Total, Equity, Index, ETP, VIX, SPX P/C ratios)
  3. FINRA RegSHO Daily Short Sale Volume (latest trading day off-exchange short %)
Caches a structured JSON summary in S3 for the flow/confluence trading bots.
Runs every 2 hours (offset from fed-scraper) via EventBridge Scheduler.
"""
import gc
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

import boto3
import requests

logger = logging.getLogger()
logger.setLevel(logging.INFO)

S3_BUCKET = os.environ.get("S3_SIGNAL_BUCKET", "")

# Top 20 most liquid tickers for options chain analysis. Covers major
# indices, mega-cap tech, sector ETFs, and high-volume crypto-adjacent equities.
TOP_TICKERS = [
    "SPY", "QQQ", "NVDA", "AAPL", "TSLA", "AMD", "META", "MSFT",
    "AMZN", "GOOGL", "XLF", "XLE", "XLK", "GLD", "TLT", "IWM",
    "SMH", "SOXX", "COIN", "MARA",
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

OCC_TAIL_RE = re.compile(r"(\d{6})([CP])(\d{8})$")


# ── Lambda entry point ───────────────────────────────────────────────

def lambda_handler(event, context):
    cboe_ratios = scrape_cboe_market_ratios()
    finra_short = scrape_finra_short_volume(set(TOP_TICKERS))
    options_data, source_counts = scrape_options_flow(TOP_TICKERS, finra_short)
    signal = build_flow_signal(options_data, cboe_ratios, source_counts)
    key = write_to_s3(signal)
    logger.info(
        f"Flow signal written to s3://{S3_BUCKET}/{key} — "
        f"{len(options_data)} tickers scanned (sources={source_counts}), "
        f"cboe_ratios={len(cboe_ratios)}, finra_tickers={len(finra_short)}"
    )
    return {
        "statusCode": 200,
        "body": json.dumps({
            "tickers_scanned": len(options_data),
            "source_counts": source_counts,
            "cboe_ratios_count": len(cboe_ratios),
            "finra_tickers": len(finra_short),
            "s3_key": key,
        }),
    }


# ── CBOE Daily Market Statistics (Market-Wide Put/Call Ratios) ───────

def scrape_cboe_market_ratios():
    """Extract CBOE daily Total/Equity/Index/ETP/VIX/SPX Put/Call ratios."""
    ratios = {}
    try:
        r = requests.get(
            "https://www.cboe.com/us/options/market_statistics/daily/",
            headers={"User-Agent": USER_AGENT},
            timeout=15,
        )
        if not r.ok:
            logger.warning(f"CBOE market stats returned HTTP {r.status_code}")
            return ratios

        # Embedded Next.js payload has {"name":"TOTAL PUT/CALL RATIO","value":"0.83"}
        # (sometimes with escaped quotes \"name\":\"...\")
        cleaned = r.text.replace('\\"', '"')
        for m in re.finditer(
            r'\{"name":"([^"]*PUT/CALL RATIO[^"]*)","value":"([0-9.]+)"\}',
            cleaned,
        ):
            name = m.group(1).strip()
            try:
                ratios[name] = float(m.group(2))
            except ValueError:
                pass
    except Exception as e:
        logger.warning(f"Failed to scrape CBOE market ratios: {e}")
    return ratios


# ── FINRA RegSHO Daily Short Sale Volume ─────────────────────────────

def scrape_finra_short_volume(target_tickers):
    """Fetch latest available FINRA consolidated daily short sale volume."""
    now = datetime.now(timezone.utc)
    for offset in range(0, 6):
        dt = (now - timedelta(days=offset)).strftime("%Y%m%d")
        url = f"https://cdn.finra.org/equity/regsho/daily/CNMSshvol{dt}.txt"
        try:
            r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=15)
            if not r.ok:
                continue
            out = {}
            for line in r.text.splitlines()[1:]:
                parts = line.split("|")
                if len(parts) < 5:
                    continue
                sym = parts[1].strip()
                if sym not in target_tickers:
                    continue
                try:
                    short_vol = float(parts[2])
                    total_vol = float(parts[4])
                    if total_vol > 0:
                        out[sym] = {
                            "date": dt,
                            "short_pct": round(100.0 * short_vol / total_vol, 2),
                            "total_volume": int(total_vol),
                        }
                except ValueError:
                    continue
            if out:
                logger.info(f"FINRA short volume loaded for {dt} ({len(out)} tickers)")
                return out
        except Exception as e:
            logger.warning(f"FINRA fetch failed for {dt}: {e}")
    return {}


# ── CBOE Delayed Options CDN + Yahoo 2-Step Crumb Fallback ───────────

def _parse_occ_symbol(opt_sym):
    m = OCC_TAIL_RE.search(opt_sym or "")
    if not m:
        return None, None, None
    yymmdd, cp, strike_raw = m.group(1), m.group(2), m.group(3)
    expiry = f"20{yymmdd[:2]}-{yymmdd[2:4]}-{yymmdd[4:6]}"
    opt_type = "call" if cp == "C" else "put"
    strike = round(int(strike_raw) / 1000.0, 2)
    return expiry, opt_type, strike


def _fetch_cboe_chain(session, ticker):
    """Fetch full multi-expiry options chain from CBOE CDN."""
    url = f"https://cdn.cboe.com/api/global/delayed_quotes/options/{ticker}.json"
    r = session.get(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.cboe.com/",
            "Origin": "https://www.cboe.com",
        },
        timeout=15,
    )
    if not r.ok:
        logger.warning(f"CBOE CDN {ticker}: HTTP {r.status_code}")
        return None

    payload = r.json()
    data = payload.get("data") or {}
    opts = data.get("options") or []
    if not opts:
        return None

    spot = float(data.get("current_price") or 0.0)
    iv30 = data.get("iv30")
    iv30_chg = data.get("iv30_change_percent")
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    total_call_vol = 0
    total_put_vol = 0
    call_prem = 0.0
    put_prem = 0.0
    net_gex = 0.0
    call_oi_by_strike = {}
    put_oi_by_strike = {}
    forward_spikes = []
    near_spikes = []

    for o in opts:
        expiry, opt_type, strike = _parse_occ_symbol(o.get("option", ""))
        if not opt_type:
            continue

        vol = int(o.get("volume") or 0)
        oi = int(o.get("open_interest") or 0)
        bid = float(o.get("bid") or 0.0)
        ask = float(o.get("ask") or 0.0)
        last_px = float(o.get("last_trade_price") or 0.0)
        theo = float(o.get("theo") or 0.0)
        gamma = float(o.get("gamma") or 0.0)

        if bid > 0 and ask > 0:
            price = (bid + ask) / 2.0
        elif last_px > 0:
            price = last_px
        elif theo > 0:
            price = theo
        else:
            price = 0.0

        notional = vol * price * 100.0
        in_wall_band = (spot <= 0) or (0.6 * spot <= strike <= 1.4 * spot)

        if opt_type == "call":
            total_call_vol += vol
            call_prem += notional
            if oi > 0 and in_wall_band:
                call_oi_by_strike[strike] = call_oi_by_strike.get(strike, 0) + oi
        else:
            total_put_vol += vol
            put_prem += notional
            if oi > 0 and in_wall_band:
                put_oi_by_strike[strike] = put_oi_by_strike.get(strike, 0) + oi

        if spot > 0 and oi > 0 and gamma > 0:
            gex_val = gamma * oi * 100.0 * (spot ** 2) * 0.01
            net_gex += gex_val if opt_type == "call" else -gex_val

        is_spike = (
            (oi > 0 and vol >= 2.5 * oi and vol >= 500 and notional >= 25_000)
            or (oi == 0 and vol >= 2000 and notional >= 50_000)
        )
        if is_spike:
            spike_obj = {
                "strike": strike,
                "expiry": expiry,
                "type": opt_type,
                "volume": vol,
                "open_interest": oi,
                "vol_oi_ratio": round(vol / oi, 1) if oi > 0 else float(vol),
                "notional_usd": round(notional),
                "last_price": round(price, 2),
            }
            if expiry > today_str:
                forward_spikes.append(spike_obj)
            else:
                near_spikes.append(spike_obj)

    del r, payload, data, opts

    # Prefer multi-day positioning (expiry > today) over 0DTE churn
    forward_spikes.sort(key=lambda x: x.get("notional_usd", 0), reverse=True)
    near_spikes.sort(key=lambda x: x.get("notional_usd", 0), reverse=True)
    spikes = forward_spikes if forward_spikes else near_spikes
    call_wall = max(call_oi_by_strike, key=call_oi_by_strike.get) if call_oi_by_strike else None
    put_wall = max(put_oi_by_strike, key=put_oi_by_strike.get) if put_oi_by_strike else None
    pc_vol = round(total_put_vol / total_call_vol, 3) if total_call_vol > 0 else 0.0

    return {
        "ticker": ticker,
        "source": "cboe_cdn",
        "spot_price": round(spot, 2) if spot else None,
        "iv30": round(float(iv30), 2) if iv30 is not None else None,
        "iv30_change_pct": round(float(iv30_chg), 2) if iv30_chg is not None else None,
        "total_call_volume": total_call_vol,
        "total_put_volume": total_put_vol,
        "ticker_pc_ratio": pc_vol,
        "call_premium_usd": round(call_prem),
        "put_premium_usd": round(put_prem),
        "net_gex_millions": round(net_gex / 1_000_000.0, 2) if spot else None,
        "call_wall": call_wall,
        "put_wall": put_wall,
        "volume_spikes": spikes[:5],
    }


def _init_yahoo_crumb():
    """Obtain Yahoo Finance cookie + crumb for v7/finance/options fallback."""
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    try:
        s.get("https://fc.yahoo.com", timeout=10)
        rc = s.get("https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=10)
        if rc.ok and rc.text.strip():
            return s, rc.text.strip()
    except Exception as e:
        logger.warning(f"Yahoo crumb init failed: {e}")
    return None, None


def _fetch_yahoo_chain(yf_session, crumb, ticker):
    """Fallback: fetch near-term options chain from Yahoo Finance with crumb."""
    if not yf_session or not crumb:
        return None
    url = f"https://query2.finance.yahoo.com/v7/finance/options/{ticker}?crumb={crumb}"
    r = yf_session.get(url, timeout=10)
    if not r.ok:
        logger.warning(f"Yahoo options {ticker}: HTTP {r.status_code}")
        return None

    chain_result = r.json().get("optionChain", {}).get("result", [])
    if not chain_result:
        return None
    options = chain_result[0].get("options", [])
    if not options:
        return None

    spot = (chain_result[0].get("quote") or {}).get("regularMarketPrice")
    calls = options[0].get("calls", [])
    puts = options[0].get("puts", [])

    total_call_vol = 0
    total_put_vol = 0
    call_prem = 0.0
    put_prem = 0.0
    spikes = []

    for opt_list, opt_type in [(calls, "call"), (puts, "put")]:
        for opt in opt_list:
            vol = int(opt.get("volume", 0) or 0)
            oi = int(opt.get("openInterest", 0) or 0)
            px = float(opt.get("lastPrice", 0) or 0.0)
            notional = vol * px * 100.0
            if opt_type == "call":
                total_call_vol += vol
                call_prem += notional
            else:
                total_put_vol += vol
                put_prem += notional
            if oi > 0 and vol > 2.5 * oi and vol >= 500:
                exp_ts = opt.get("expiration", 0)
                exp_str = (
                    datetime.fromtimestamp(exp_ts, tz=timezone.utc).strftime("%Y-%m-%d")
                    if exp_ts else "unknown"
                )
                spikes.append({
                    "strike": opt.get("strike", 0),
                    "expiry": exp_str,
                    "type": opt_type,
                    "volume": vol,
                    "open_interest": oi,
                    "vol_oi_ratio": round(vol / oi, 1),
                    "notional_usd": round(notional),
                    "last_price": round(px, 2),
                })

    spikes.sort(key=lambda x: x.get("notional_usd", 0), reverse=True)
    pc_ratio = round(total_put_vol / total_call_vol, 3) if total_call_vol > 0 else 0.0

    return {
        "ticker": ticker,
        "source": "yahoo_fallback",
        "spot_price": round(float(spot), 2) if spot else None,
        "total_call_volume": total_call_vol,
        "total_put_volume": total_put_vol,
        "ticker_pc_ratio": pc_ratio,
        "call_premium_usd": round(call_prem),
        "put_premium_usd": round(put_prem),
        "volume_spikes": spikes[:5],
    }


def scrape_options_flow(tickers, finra_short):
    """Fetch per-ticker options flow via CBOE CDN (primary) or Yahoo (fallback)."""
    results = []
    source_counts = {"cboe_cdn": 0, "yahoo_fallback": 0, "failed": 0}
    cboe_session = requests.Session()
    yf_session = None
    yf_crumb = None
    cboe_blocked = False

    for idx, ticker in enumerate(tickers):
        entry = None
        if not cboe_blocked:
            try:
                entry = _fetch_cboe_chain(cboe_session, ticker)
            except Exception as e:
                logger.warning(f"CBOE CDN {ticker} failed: {e}")

        if entry is None:
            # If first two tickers fail on CBOE, switch remaining directly to Yahoo
            if idx <= 1 and source_counts["cboe_cdn"] == 0:
                cboe_blocked = True
            if yf_crumb is None:
                yf_session, yf_crumb = _init_yahoo_crumb()
            try:
                entry = _fetch_yahoo_chain(yf_session, yf_crumb, ticker)
            except Exception as e:
                logger.warning(f"Yahoo fallback {ticker} failed: {e}")

        if entry:
            source_counts[entry["source"]] += 1
            if ticker in finra_short:
                entry["finra_short_pct"] = finra_short[ticker]["short_pct"]
                entry["finra_short_date"] = finra_short[ticker]["date"]
            results.append(entry)
        else:
            source_counts["failed"] += 1

        if idx % 4 == 3:
            gc.collect()
        time.sleep(0.15)

    # Sort so the tickers with largest institutional spike notional appear first
    results.sort(
        key=lambda t: (
            t["volume_spikes"][0].get("notional_usd", 0) if t.get("volume_spikes") else 0,
            t.get("call_premium_usd", 0) + t.get("put_premium_usd", 0),
        ),
        reverse=True,
    )
    return results, source_counts


# ── Build + write signal ─────────────────────────────────────────────

def build_flow_signal(options_data, cboe_ratios, source_counts):
    now = datetime.now(timezone.utc)

    total_calls = sum(t.get("total_call_volume", 0) for t in options_data)
    total_puts = sum(t.get("total_put_volume", 0) for t in options_data)
    total_call_prem = sum(t.get("call_premium_usd", 0) for t in options_data)
    total_put_prem = sum(t.get("put_premium_usd", 0) for t in options_data)

    if total_calls > 0:
        agg_pc = round(total_puts / total_calls, 3)
        if agg_pc > 1.2:
            direction = "extremely_bearish_contrarian_opportunity"
        elif agg_pc > 0.9:
            direction = "moderately_bearish"
        elif agg_pc > 0.6:
            direction = "neutral"
        elif agg_pc > 0.4:
            direction = "moderately_bullish"
        else:
            direction = "extremely_bullish_caution"
    elif "EQUITY PUT/CALL RATIO" in cboe_ratios:
        agg_pc = cboe_ratios["EQUITY PUT/CALL RATIO"]
        if agg_pc > 0.85:
            direction = "bearish_hedging_elevated"
        elif agg_pc < 0.50:
            direction = "bullish_speculative_call_heavy"
        else:
            direction = "neutral"
    else:
        agg_pc = None
        direction = "no_data"

    return {
        "date": now.strftime("%Y-%m-%d"),
        "scraped_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "aggregate_put_call_ratio": agg_pc,
        "cboe_market_ratios": cboe_ratios,
        "source_counts": source_counts,
        "ticker_flow": options_data,
        "market_sentiment": {
            "overall_direction": direction,
            "total_call_volume": total_calls,
            "total_put_volume": total_puts,
            "total_call_premium_usd": total_call_prem,
            "total_put_premium_usd": total_put_prem,
        },
    }


def write_to_s3(signal):
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    key = f"flow_signals/{today}.json"
    s3 = boto3.client("s3")
    s3.put_object(
        Bucket=S3_BUCKET,
        Key=key,
        Body=json.dumps(signal, indent=2),
        ContentType="application/json",
    )
    return key

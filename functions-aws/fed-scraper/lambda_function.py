"""
Fed Scraper — pre-fetches Federal Reserve Board & FOMC member speeches,
official monetary policy press releases, and FinancialJuice Fed headlines,
caching a merged daily JSON summary in S3 for the trading bots.
Runs every 2 hours during US market hours via EventBridge Scheduler.
"""
import json
import os
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import boto3
import requests
from botocore.exceptions import ClientError

try:
    from macro_features import fetch_macro_snapshot
except ImportError:
    fetch_macro_snapshot = None

try:
    from specialists import build_fed_brief
except ImportError:
    build_fed_brief = None

logger = logging.getLogger()
logger.setLevel(logging.INFO)

S3_BUCKET = os.environ.get("S3_SIGNAL_BUCKET", "")
TAVILY_KEY = os.environ.get("TAVILY_RESEARCH_API_KEY", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")

# All 19 FOMC participants (7 Board of Governors + 12 Regional Fed Presidents)
# Update at the start of each calendar year or on leadership changes.
FED_MEMBERS = [
    # Board of Governors (7)
    "Kevin Warsh",          # Chair (took office May 2026)
    "Philip Jefferson",     # Vice Chair
    "Michelle Bowman",      # Vice Chair for Supervision
    "Michael Barr",         # Governor
    "Lisa Cook",            # Governor
    "Jerome Powell",        # Governor (former Chair)
    "Christopher Waller",   # Governor
    # Regional Federal Reserve Bank Presidents (12)
    "John Williams",        # New York (permanent voter)
    "Susan Collins",        # Boston
    "Anna Paulson",         # Philadelphia
    "Beth Hammack",         # Cleveland
    "Thomas Barkin",        # Richmond
    "Cheryl Venable",       # Atlanta (Interim)
    "Austan Goolsbee",      # Chicago
    "Alberto Musalem",      # St. Louis
    "Neel Kashkari",        # Minneapolis
    "Jeffrey Schmid",       # Kansas City
    "Lorie Logan",          # Dallas
    "Mary Daly",            # San Francisco
]

TAVILY_EXCLUDE_DOMAINS = [
    "tavily.com",
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "reddit.com",
    "x.com",
    "twitter.com",
    "youtube.com",
    "pinterest.com",
    "albert.io",
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


# ── Lambda entry point ───────────────────────────────────────────────

def lambda_handler(event, context):
    speeches = scrape_fed_rss()
    fj_headlines = scrape_financialjuice_rss()
    tavily_results = run_tavily_searches()

    existing = load_existing_from_s3()
    macro_context = None
    if fetch_macro_snapshot is not None:
        try:
            macro_context = fetch_macro_snapshot()
        except Exception as e:
            logger.warning(f"Macro snapshot fetch failed (non-fatal): {e}")
    if not macro_context:
        macro_context = existing.get("macro_context")

    signal = build_signal(speeches, fj_headlines, tavily_results, existing=existing, macro_context=macro_context)
    fed_brief = None
    if build_fed_brief is not None and GROQ_API_KEY:
        try:
            fed_brief = build_fed_brief(signal, GROQ_API_KEY)
        except Exception as e:
            logger.warning(f"Fed specialist brief failed (non-fatal): {e}")
    if fed_brief:
        signal["fed_brief"] = fed_brief
    elif existing.get("fed_brief"):
        signal["fed_brief"] = existing["fed_brief"]

    key = write_to_s3(signal)
    logger.info(
        f"Fed signal written to s3://{S3_BUCKET}/{key} — "
        f"{len(signal['speeches'])} speeches, "
        f"{len(signal['financialjuice_headlines'])} FJ headlines, "
        f"{len(tavily_results)} tavily results, "
        f"macro={'yes' if macro_context else 'no'}, "
        f"fed_brief={'yes' if signal.get('fed_brief') else 'no'}"
    )
    return {"statusCode": 200, "body": json.dumps({
        "scraped_speeches": len(signal["speeches"]),
        "financialjuice_headlines": len(signal["financialjuice_headlines"]),
        "tavily_results": len(tavily_results),
        "has_macro_context": bool(macro_context),
        "has_fed_brief": bool(signal.get("fed_brief")),
        "s3_key": key,
    })}


# ── Official Federal Reserve RSS feeds ───────────────────────────────

def _parse_rss_items(url):
    """Fetch an RSS URL and return list of (title, pub_date, link, description)."""
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=15)
    if not r.ok:
        logger.warning(f"RSS {url} returned HTTP {r.status_code}")
        return []
    raw = r.content.lstrip(b"\xef\xbb\xbf \t\r\n")
    root = ET.fromstring(raw)
    out = []
    for it in root.findall(".//item"):
        out.append((
            (it.findtext("title") or "").strip(),
            (it.findtext("pubDate") or "").strip(),
            (it.findtext("link") or "").strip(),
            (it.findtext("description") or "").strip(),
        ))
    return out


def _parse_pub_dt(date_str):
    try:
        dt = parsedate_to_datetime(date_str or "")
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _fetch_speech_excerpt(url):
    """Extract clean <p> speech paragraphs from federalreserve.gov."""
    if not url or not url.startswith("https://www.federalreserve.gov"):
        return ""
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=12)
        if not r.ok:
            return ""
        m = re.search(r'<div id="article"[^>]*>(.*?)<div[^>]+id="lastUpdate"', r.text, re.S)
        body = m.group(1) if m else r.text
        paras = re.findall(r"<p[^>]*>(.*?)</p>", body, re.S | re.I)
        cleaned = []
        for p in paras:
            txt = re.sub(r"<[^>]+>", " ", p)
            txt = re.sub(r"&nbsp;|&#160;", " ", txt)
            txt = re.sub(r"\s+", " ", txt).strip()
            # Skip date/location/share/footnote boilerplate lines
            if len(txt) < 60 or txt.startswith("Share") or "Return to text" in txt:
                continue
            cleaned.append(txt)
            if sum(len(x) for x in cleaned) >= 750:
                break
        return " ".join(cleaned)[:800]
    except Exception as e:
        logger.debug(f"Speech excerpt fetch failed for {url}: {e}")
        return ""


def scrape_fed_rss():
    """Pull recent speeches (with body excerpts) and FOMC releases from official Fed RSS."""
    speeches = []
    now = datetime.now(timezone.utc)
    try:
        for title, pub_date, link, desc in _parse_rss_items(
            "https://www.federalreserve.gov/feeds/speeches.xml"
        )[:15]:
            dt = _parse_pub_dt(pub_date)
            if dt and (now - dt) > timedelta(days=14):
                continue
            speaker = _identify_speaker(f"{title} {desc}")
            excerpt = _fetch_speech_excerpt(link) if (dt and (now - dt) <= timedelta(days=14) and len(speeches) < 4) else ""
            speeches.append({
                "speaker": speaker or "Unknown",
                "title": title,
                "date": pub_date,
                "url": link,
                "excerpt": excerpt,
                "source": "federalreserve.gov/feeds/speeches.xml",
            })
    except Exception as e:
        logger.error(f"Failed to parse Fed speeches RSS: {e}")

    try:
        fomc_count = 0
        for title, pub_date, link, _ in _parse_rss_items(
            "https://www.federalreserve.gov/feeds/press_monetary.xml"
        )[:10]:
            dt = _parse_pub_dt(pub_date)
            if dt and (now - dt) > timedelta(days=21):
                continue
            excerpt = _fetch_speech_excerpt(link) if fomc_count < 2 else ""
            fomc_count += 1
            speeches.append({
                "speaker": "FOMC",
                "title": title,
                "date": pub_date,
                "url": link,
                "excerpt": excerpt,
                "source": "federalreserve.gov/feeds/press_monetary.xml",
            })
    except Exception as e:
        logger.warning(f"Failed to parse Fed monetary RSS: {e}")

    return speeches[:25]


def _identify_speaker(text):
    """Match a Fed member's full name or word-bounded last name in text."""
    lower = text.lower()
    for name in FED_MEMBERS:
        if name.lower() in lower:
            return name
    for name in FED_MEMBERS:
        last = name.split()[-1]
        if re.search(rf"\b{re.escape(last)}\b", text, re.IGNORECASE):
            return name
    return None


# ── FinancialJuice RSS feed ──────────────────────────────────────────

def scrape_financialjuice_rss():
    """Pull real-time Fed / FOMC / Fed-member headlines from FinancialJuice RSS."""
    headlines = []
    try:
        items = _parse_rss_items("https://www.financialjuice.com/feed.ashx?xy=rss")
        member_lasts = [m.split()[-1] for m in FED_MEMBERS]
        member_pat = re.compile(
            r"\b(" + "|".join(re.escape(last) for last in member_lasts) + r")\b",
            re.IGNORECASE,
        )
        fed_pat = re.compile(
            r"\b(fed's|fomc|federal reserve|fed funds|beige book|jackson hole)\b",
            re.IGNORECASE,
        )
        for title, pub_date, _, _ in items:
            clean_title = re.sub(r"^FinancialJuice:\s*", "", title).strip()
            if fed_pat.search(clean_title) or member_pat.search(clean_title):
                headlines.append(f"[{pub_date}] {clean_title}")
    except Exception as e:
        logger.error(f"Failed to parse FinancialJuice RSS: {e}")
    return headlines


# ── Tavily searches (news-filtered, 1 credit each) ───────────────────

def _tavily_search(query, tag="research", days=3):
    """Run a single fresh-news Tavily search and return structured results."""
    if not TAVILY_KEY:
        return {"tag": tag, "query": query, "summary": "TAVILY_KEY not configured", "snippets": []}
    try:
        r = requests.post(
            "https://api.tavily.com/search",
            json={
                "api_key": TAVILY_KEY,
                "query": query,
                "search_depth": "basic",
                "topic": "news",
                "days": days,
                "exclude_domains": TAVILY_EXCLUDE_DOMAINS,
                "include_answer": True,
                "max_results": 3,
            },
            timeout=15,
        )
        if not r.ok:
            return {"tag": tag, "query": query, "summary": f"HTTP {r.status_code}", "snippets": []}
        data = r.json()
        snippets = []
        for res in data.get("results", [])[:3]:
            pub = res.get("published_date") or "undated"
            snippets.append(f"[{pub}] {res.get('title', '')}: {(res.get('content') or '')[:200]}")
        return {
            "tag": tag,
            "query": query,
            "summary": (data.get("answer") or "")[:450],
            "snippets": snippets,
        }
    except Exception as e:
        return {"tag": tag, "query": query, "summary": f"Error: {e}", "snippets": []}


def run_tavily_searches():
    now = datetime.now(timezone.utc)
    month_year = now.strftime("%B %Y")
    queries = [
        ("market_pricing", f"Federal funds futures FOMC rate hike cut probability priced in {month_year}"),
        ("balance_sheet_qe_qt", f"Federal Reserve balance sheet QT quantitative tightening QE Treasury bills reserves {month_year}"),
        ("forward_guidance", f"Federal Reserve FOMC speeches monetary policy forward guidance {month_year}"),
    ]
    results = []
    for tag, q in queries:
        results.append(_tavily_search(q, tag=tag, days=3))
        time.sleep(0.3)
    return results


# ── Build + merge + write signal ─────────────────────────────────────

def _dedupe_speeches(new_speeches, old_speeches):
    seen = set()
    merged = []
    for s in new_speeches + old_speeches:
        key = s.get("url") or s.get("title")
        if key and key not in seen:
            seen.add(key)
            merged.append(s)
    return merged[:30]


def _dedupe_lines(new_lines, old_lines):
    seen = set()
    merged = []
    for line in new_lines + old_lines:
        if line and line not in seen:
            seen.add(line)
            merged.append(line)
    return merged[:50]


def build_signal(speeches, fj_headlines, tavily_results, existing=None, macro_context=None):
    now = datetime.now(timezone.utc)
    existing = existing or {}

    merged_speeches = _dedupe_speeches(speeches, existing.get("speeches", []))
    merged_fj = _dedupe_lines(fj_headlines, existing.get("financialjuice_headlines", []))

    all_text = " ".join(
        [s.get("title", "") for s in merged_speeches]
        + merged_fj
        + [tr.get("summary", "") for tr in tavily_results]
    )
    mentioned = []
    for m in FED_MEMBERS:
        last = m.split()[-1]
        if m.lower() in all_text.lower() or re.search(rf"\b{re.escape(last)}\b", all_text, re.IGNORECASE):
            mentioned.append(m)

    payload = {
        "date": now.strftime("%Y-%m-%d"),
        "scraped_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "speeches": merged_speeches,
        "fomc_headlines": [
            s["title"] for s in merged_speeches if s.get("speaker") == "FOMC"
        ],
        "tavily_summaries": tavily_results,
        "financialjuice_headlines": merged_fj,
        "members_mentioned": sorted(set(mentioned)),
    }
    if macro_context:
        payload["macro_context"] = macro_context
    return payload


def _today_s3_key():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"fed_signals/{today}.json"


def load_existing_from_s3():
    if not S3_BUCKET:
        return {}
    s3 = boto3.client("s3")
    try:
        obj = s3.get_object(Bucket=S3_BUCKET, Key=_today_s3_key())
        return json.loads(obj["Body"].read().decode("utf-8"))
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return {}
        logger.warning(f"Could not load existing S3 signal: {e}")
        return {}
    except Exception as e:
        logger.warning(f"Could not parse existing S3 signal: {e}")
        return {}


def write_to_s3(signal):
    key = _today_s3_key()
    s3 = boto3.client("s3")
    s3.put_object(
        Bucket=S3_BUCKET,
        Key=key,
        Body=json.dumps(signal, indent=2),
        ContentType="application/json",
    )
    return key

"""
AWS Lambda bot handler — port of the Azure Functions bot (functions/bot/function_app.py).
Runs 7 trading bots (fed_gemini, fed_gptoss, flow_gemini, flow_qwen, conf_gemini,
conf_gptoss, conf_qwen) with identical portfolio/margin/trade-execution logic.

Key differences from Azure version:
  - Lambda handler entry point (not Event Grid trigger)
  - Reads pre-scraped signal data from S3 and injects into LLM prompt
  - Cosmos DB uses lazy initialization
  - No Web PubSub real-time broadcast (writes to Cosmos DB only)
"""
import datetime
import json
import logging
import math
import os
import re
import tempfile
import time
import uuid

import boto3
import requests
from azure.cosmos import CosmosClient

try:
    from macro_features import format_macro_context
except ImportError:
    format_macro_context = None

try:
    from specialists import format_fed_brief, format_flow_brief
except ImportError:
    format_fed_brief = None
    format_flow_brief = None

try:
    from flow_persistence import (
        compute_flow_persistence,
        format_persistence_block,
        format_persistence_tag,
    )
except ImportError:
    compute_flow_persistence = None
    format_persistence_block = None
    format_persistence_tag = None

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# ── Configuration from Lambda environment variables ──────────────────

BOT_NAME = os.environ.get("BOT_NAME", "unnamed-bot")
BOT_STRATEGY_PROMPT = os.environ.get("BOT_STRATEGY_PROMPT", "You are a trading bot.")
BOT_STARTING_CASH = float(os.environ.get("BOT_STARTING_CASH", "100000"))
BOT_LLM_PROVIDER = os.environ.get("BOT_LLM_PROVIDER", "gemini")
BOT_LLM_MODEL = os.environ.get("BOT_LLM_MODEL", "gemini-3.8-flash")


def _env_leverage_cap(default=3.0):
    raw = os.environ.get("MAX_LEVERAGE", str(default))
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return min(10.0, max(1.0, val))


MAX_LEVERAGE = _env_leverage_cap()
try:
    BOT_MAX_POSITIONS = max(1, int(os.environ.get("BOT_MAX_POSITIONS", "4")))
except (TypeError, ValueError):
    BOT_MAX_POSITIONS = 4
USE_SPECIALIST_BRIEF = os.environ.get("USE_SPECIALIST_BRIEF", "false").strip().lower() in ("1", "true", "yes")
BRIEF_VERSION = "specialist_v1" if USE_SPECIALIST_BRIEF else "raw"
_LAST_USED_MODEL = BOT_LLM_MODEL

FINNHUB_API_KEY = os.environ.get("FINNHUB_API_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_BACKUP_API_KEY = os.environ.get("GEMINI_BACKUP_API_KEY")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
CURRENT_TAVILY_KEY = (
    os.environ.get("TAVILY_API_KEY")
    or os.environ.get("TAVILY_CLOSE_API_KEY")
    or os.environ.get("TAVILY_OPEN_API_KEY")
)

COSMOS_ENDPOINT = os.environ.get("COSMOS_ENDPOINT")
COSMOS_KEY = os.environ.get("COSMOS_KEY")
S3_SIGNAL_BUCKET = os.environ.get("S3_SIGNAL_BUCKET", "")

# ── Lazy-init Cosmos DB ──────────────────────────────────────────────

_cosmos_client = None
_database = None
_trades = None
_history = None
_ACTIVE_POSITIONS_META = {}


def _get_trade_history(ticker=None, limit=5):
    """Fetch open position entryReasoning and recent Cosmos trades on demand."""
    try:
        lim = max(1, min(int(limit or 5), 8))
    except Exception:
        lim = 5
    tk_filter = str(ticker or "").strip().upper()
    out = {"openPositions": [], "recentTrades": []}

    for tk, pos in (_ACTIVE_POSITIONS_META or {}).items():
        if tk_filter and tk.upper() != tk_filter:
            continue
        out["openPositions"].append({
            "ticker": tk,
            "side": pos.get("direction"),
            "openedAt": pos.get("openedAt"),
            "entryReasoning": (pos.get("entryReasoning") or "")[:240],
        })

    try:
        _ensure_cosmos()
        if tk_filter:
            q = ("SELECT c.timestamp, c.ticker, c.action, c.position, c.leverage, "
                 "c.price, c.realizedPnl, c.reasoning, c.trigger "
                 "FROM c WHERE c.botName = @b AND c.ticker = @tk "
                 "ORDER BY c.timestamp DESC OFFSET 0 LIMIT @lim")
            params = [
                {"name": "@b", "value": BOT_NAME},
                {"name": "@tk", "value": tk_filter},
                {"name": "@lim", "value": lim},
            ]
        else:
            q = ("SELECT c.timestamp, c.ticker, c.action, c.position, c.leverage, "
                 "c.price, c.realizedPnl, c.reasoning, c.trigger "
                 "FROM c WHERE c.botName = @b "
                 "ORDER BY c.timestamp DESC OFFSET 0 LIMIT @lim")
            params = [
                {"name": "@b", "value": BOT_NAME},
                {"name": "@lim", "value": lim},
            ]
        rows = list(_trades.query_items(query=q, parameters=params, partition_key=BOT_NAME))
        for r in rows[:lim]:
            out["recentTrades"].append({
                "ts": (r.get("timestamp") or "")[:16],
                "ticker": r.get("ticker"),
                "action": r.get("action"),
                "pos": f"{r.get('position')} {r.get('leverage', 1)}x",
                "price": r.get("price"),
                "pnl": r.get("realizedPnl"),
                "reason": (r.get("reasoning") or "")[:180],
            })
    except Exception as e:
        out["tradeHistoryNote"] = f"History unavailable ({e})"

    return json.dumps(out, separators=(",", ":"))[:1400]


def _get_flow_detail(ticker):
    """On-demand drill-down for one ticker's raw prints, digest, and technicals."""
    tk = (ticker or "").strip().upper()
    if not tk:
        return "Provide a ticker symbol."
    flow_data = read_signal("flow")
    if not flow_data:
        return "No flow signal available today."
    digest = next((d for d in (flow_data.get("flow_digest") or []) if (d.get("ticker") or "").upper() == tk), None)
    prints = [
        {
            "t": (r.get("timestamp_ny") or "")[-12:],
            "type": r.get("type"),
            "strike": r.get("strike"),
            "dte": r.get("dte"),
            "usd": r.get("trade_usd"),
            "exec": r.get("exec_type"),
            "side": r.get("side"),
            "conf": r.get("side_confidence"),
            "tag": r.get("det_tag"),
            "w": r.get("whale_score"),
            "struct": r.get("structure_guess"),
        }
        for r in (flow_data.get("flow_feed") or [])
        if (r.get("ticker") or "").upper() == tk and r.get("exec_type") != "MULTI-LEG"
    ]
    prints.sort(key=lambda x: float(x.get("usd") or 0), reverse=True)
    tech = ((flow_data.get("macro_context") or {}).get("ticker_technicals") or {}).get(tk)
    out = {"ticker": tk, "digest": digest, "technicals": tech, "top_prints": prints[:8]}
    return json.dumps(out, separators=(",", ":"))[:1600]


def _get_fed_detail(topic):
    """On-demand drill-down for matching Fed speeches and headlines."""
    q = (topic or "").strip().lower()
    fed_data = read_signal("fed")
    if not fed_data:
        return "No Fed signal available today."
    speeches = [
        {"speaker": s.get("speaker"), "date": s.get("date"), "title": s.get("title"), "excerpt": (s.get("excerpt") or "")[:360]}
        for s in (fed_data.get("speeches") or [])
        if not q or q in (s.get("speaker") or "").lower() or q in (s.get("title") or "").lower() or q in (s.get("excerpt") or "").lower()
    ]
    headlines = [
        h for h in (fed_data.get("financialjuice_headlines") or [])
        if not q or q in str(h).lower()
    ]
    out = {"topic": topic or "all", "speeches": speeches[:3], "headlines": headlines[:8]}
    return json.dumps(out, separators=(",", ":"))[:1600]


def _run_tool(name, args):
    args = args if isinstance(args, dict) else {}
    if name == "web_search":
        q = str(args.get("query") or "").strip()
        return search_tavily(q) if q else "No usable query."
    if name == "get_trade_history":
        return _get_trade_history(ticker=args.get("ticker"), limit=args.get("limit", 5))
    if name == "get_flow_detail":
        return _get_flow_detail(args.get("ticker"))
    if name == "get_fed_detail":
        return _get_fed_detail(args.get("topic"))
    return f"Unknown tool: {name}"

def _ensure_cosmos():
    global _cosmos_client, _database, _trades, _history
    if _cosmos_client is None:
        _cosmos_client = CosmosClient(COSMOS_ENDPOINT, COSMOS_KEY)
        _database = _cosmos_client.get_database_client("TradingBots")
        _trades = _database.get_container_client("Trades")
        _history = _database.get_container_client("PortfolioHistory")

# ── S3 signal reader ────────────────────────────────────────────────

_s3 = None

def read_signal(signal_type):
    """Read today's pre-scraped signal JSON from S3."""
    global _s3
    if not S3_SIGNAL_BUCKET:
        return None
    if _s3 is None:
        _s3 = boto3.client("s3")
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    key = f"{signal_type}_signals/{today}.json"
    try:
        response = _s3.get_object(Bucket=S3_SIGNAL_BUCKET, Key=key)
        return json.loads(response["Body"].read().decode("utf-8"))
    except Exception:
        return None


def read_recent_flow_signals(window_days=5, current_doc=None):
    """Read up to the last `window_days` daily flow JSONs from S3 (non-fatal)."""
    global _s3
    docs = []
    if current_doc:
        docs.append(current_doc)
    if not S3_SIGNAL_BUCKET:
        return docs
    try:
        if _s3 is None:
            _s3 = boto3.client("s3")
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        today_key = f"flow_signals/{today}.json"
        resp = _s3.list_objects_v2(Bucket=S3_SIGNAL_BUCKET, Prefix="flow_signals/")
        keys = sorted(
            obj["Key"] for obj in (resp.get("Contents") or [])
            if re.fullmatch(r"flow_signals/\d{4}-\d{2}-\d{2}\.json", obj.get("Key", ""))
            and obj["Key"] != today_key
        )
        need = max(0, int(window_days) - len(docs))
        for k in keys[-need:] if need > 0 else []:
            try:
                obj = _s3.get_object(Bucket=S3_SIGNAL_BUCKET, Key=k)
                docs.append(json.loads(obj["Body"].read().decode("utf-8")))
            except Exception:
                continue
    except Exception as e:
        logger.warning(f"[{BOT_NAME}] Could not list recent flow signals (non-fatal): {e}")
    return docs


def _signal_age_minutes(scraped_at):
    if not scraped_at:
        return None
    try:
        dt = datetime.datetime.strptime(str(scraped_at)[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=datetime.timezone.utc
        )
        return int(round((datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 60.0))
    except Exception:
        return None


def _fallback_flow_category(r):
    tag = r.get("det_tag") or ""
    side = r.get("side") or ""
    typ = (r.get("type") or "").lower()
    if tag == "MULTI_LEG":
        return "multi_leg"
    if tag == "CALL_SOLD_AT_BID":
        return "overwrite"
    if tag == "PUT_SOLD_AT_BID":
        return "support"
    if tag == "ETF_PUT_HEDGE?":
        return "hedge_or_macro"
    if side == "ASK" and typ == "call":
        return "directional_long"
    if side == "ASK" and typ == "put":
        return "directional_short"
    return "unclear"


def _bot_row_score(r, tf_map):
    """Use scraper-scored values when present; otherwise approximate the same rules."""
    if (
        r.get("whale_score") is not None
        and r.get("pct_ticker_prem") is not None
        and r.get("flow_category") is not None
    ):
        return float(r["whale_score"]), float(r["pct_ticker_prem"]), bool(r.get("unusual_alarm"))
    tk = r.get("ticker") or ""
    tf = tf_map.get(tk) or {}
    usd = float(r.get("trade_usd") or r.get("largest_trade_usd") or 0)
    tf_total = float((tf.get("call_premium_usd") or 0) + (tf.get("put_premium_usd") or 0))
    tk_prem = max(tf_total, usd, 1.0)
    pct_tk = min(100.0, (usd / tk_prem) * 100.0) if usd > 0 else 0.0
    poi = float(r.get("print_oi_ratio") or 0.0)
    vol_oi = float(r.get("vol_oi_ratio") or 0.0)
    poi_eff = poi if poi > 0 else min(vol_oi, 10.0) * 0.45
    dvol = float(r.get("pct_of_day_vol") or 0.0)
    dvol_eff = dvol if r.get("pct_of_day_vol") is not None else (22.0 if usd >= 1_000_000 else 0.0)
    et = r.get("exec_type") or ""
    side = r.get("side") or ""
    typ = (r.get("type") or "").lower()
    dtag = r.get("det_tag") or ""
    cat = r.get("flow_category") or _fallback_flow_category(r)
    conf = (r.get("side_confidence") or "").lower()
    if side == "MID" or not side:
        conf = "low"
    elif conf not in ("high", "medium", "low"):
        conf = "medium"
    if side == "ASK":
        exec_base = 0.9 if et == "SWEEP" else (0.7 if usd >= 750_000 else 0.35)
        s_exec = exec_base + (0.5 if conf in ("high", "medium") else 0.0)
    elif side == "BID":
        s_exec = 0.1 if et in ("SWEEP", "BLOCK") else 0.0
    else:
        s_exec = 0.0
    cat_pen = {
        "directional_long": 0.0, "directional_short": 0.0,
        "overwrite": -1.8, "support": -1.2, "hedge_or_macro": -1.4,
        "vol_structure": -1.4, "unclear": -0.9, "multi_leg": -0.5,
    }.get(cat, -0.5)
    structured = {
        "risk_reversal_or_synthetic_long", "risk_reversal_or_synthetic_short",
        "call_spread_or_overwrite", "put_spread_or_hedge",
        "long_straddle_or_strangle", "short_vol_or_overwrite", "mixed_risk_reversals",
    }
    struct_pen = -0.4 if (r.get("structure_guess") or "") in structured else 0.0
    hedge_pen = -0.4 if dtag == "ETF_PUT_HEDGE?" else 0.0
    s_rel = min(2.7, pct_tk * 5.4)
    s_raw = min(2.7, max(0.0, math.log10(max(usd, 10_000.0) / 25_000.0) * 1.18))
    s_poi = min(2.3, math.sqrt(max(poi_eff, 0.0)) * 1.2)
    s_dvol = min(0.9, dvol_eff / 44.4)
    w_sc = round(min(10.0, max(0.0, s_rel + s_raw + s_poi + s_dvol + s_exec + cat_pen + struct_pen + hedge_pen)), 1)
    hedge_risk = r.get("hedge_risk") or (
        "high" if cat == "hedge_or_macro" else "medium" if cat in ("vol_structure", "unclear") else "low"
    )
    is_lead = bool(cat in ("directional_long", "directional_short") and side == "ASK" and conf in ("high", "medium"))
    if not is_lead:
        w_sc = min(w_sc, 5.5)
    alarm = bool(
        w_sc >= 6.3 and is_lead and et in ("SWEEP", "BLOCK") and hedge_risk == "low"
        and dtag not in ("ETF_PUT_HEDGE?", "CALL_SOLD_AT_BID", "PUT_SOLD_AT_BID", "MULTI_LEG")
    )
    return w_sc, round(pct_tk, 3), alarm

# ── Tavily Budget ────────────────────────────────────────────────────

MONTHLY_LIMIT = int(os.environ.get("TAVILY_MONTHLY_LIMIT", "1000"))
WARN_AT = int(os.environ.get("TAVILY_WARN_AT", "850"))

class TavilyBudget:
    def __init__(self, path=None):
        self.path = path or os.path.join(tempfile.gettempdir(), "tavily_budget.json")
        self.month = datetime.date.today().strftime("%Y-%m")
        self.used = self._load()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("month") != self.month:
                return 0
            return int(data.get("used", 0))
        except Exception:
            return 0

    def _save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump({"month": self.month, "used": self.used}, fh)
        except Exception:
            pass

    def allowance(self, n=1):
        return (self.used + n) <= MONTHLY_LIMIT

    def spend(self, n=1):
        self.used += n
        self._save()
        if self.used >= MONTHLY_LIMIT:
            logger.warning(f"[TavilyBudget] Monthly limit ({MONTHLY_LIMIT}) reached ({self.used}).")
        elif self.used >= WARN_AT:
            logger.warning(f"[TavilyBudget] Approaching limit: {self.used}/{MONTHLY_LIMIT}.")
        return self.used

    def status(self):
        return f"{self.used}/{MONTHLY_LIMIT} Tavily credits used ({self.month})"

BUDGET = TavilyBudget()


# ── Lambda entry point ──────────────────────────────────────────────

def _nyse_holidays(year):
    """Return NYSE market holidays for *year* as a set of 'YYYY-MM-DD' strings.
    Uses observed-day rules (Mon when holiday falls on Sun, Fri when Sat).
    No external packages — pure stdlib."""
    import calendar as _cal

    def observed(d):
        if d.weekday() == 5:
            return datetime.date(d.year, d.month, d.day - 1)
        if d.weekday() == 6:
            return datetime.date(d.year, d.month, d.day + 1)
        return d

    def nth_weekday(y, m, wd, n):
        first = datetime.date(y, m, 1)
        delta = (wd - first.weekday()) % 7
        return datetime.date(y, m, 1 + delta + (n - 1) * 7)

    def last_weekday(y, m, wd):
        last_day = _cal.monthrange(y, m)[1]
        last = datetime.date(y, m, last_day)
        return datetime.date(y, m, last_day - (last.weekday() - wd) % 7)

    holidays = {
        observed(datetime.date(year, 1, 1)),    # New Year's Day
        observed(datetime.date(year, 6, 19)),   # Juneteenth
        observed(datetime.date(year, 7, 4)),    # Independence Day
        observed(datetime.date(year, 12, 25)),  # Christmas Day
        nth_weekday(year, 1, 0, 3),             # MLK Day (3rd Mon Jan)
        nth_weekday(year, 2, 0, 3),             # Presidents' Day (3rd Mon Feb)
        last_weekday(year, 5, 0),               # Memorial Day (last Mon May)
        nth_weekday(year, 9, 0, 1),             # Labor Day (1st Mon Sep)
        nth_weekday(year, 11, 3, 4),            # Thanksgiving (4th Thu Nov)
    }
    # Good Friday (Easter Sunday - 2) via Butcher-Meeus algorithm
    a = year % 19
    b, c = divmod(year, 100)
    d_v, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d_v - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m_v = (a + 11 * h + 22 * l) // 451
    e_month = (h + l - 7 * m_v + 114) // 31
    e_day = ((h + l - 7 * m_v + 114) % 31) + 1
    easter = datetime.date(year, e_month, e_day)
    holidays.add(easter - datetime.timedelta(days=2))
    return {d.strftime("%Y-%m-%d") for d in holidays}


def is_nyse_holiday(d=None):
    """Return True if *d* (default: today UTC) is a NYSE market holiday."""
    if d is None:
        d = datetime.datetime.now(datetime.timezone.utc).date()
    return d.strftime("%Y-%m-%d") in _nyse_holidays(d.year)


def lambda_handler(event, context):
    session = event.get("session", "close")
    logger.info(f"[{BOT_NAME}] Lambda invoked for session={session}")

    # ── Holiday guard ────────────────────────────────────────────────────────
    if is_nyse_holiday():
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        logger.info(f"[{BOT_NAME}] {today} is a NYSE holiday — skipping {session} session.")
        return {"statusCode": 200, "body": json.dumps({"bot": BOT_NAME, "skipped": "holiday", "date": today})}

    decide_and_trade(session)
    return {"statusCode": 200, "body": json.dumps({"bot": BOT_NAME, "session": session})}


# ── HTTP retry helper ───────────────────────────────────────────────

def post_with_retry(url, headers=None, json_body=None, timeout=60, max_retries=4):
    for attempt in range(max_retries):
        try:
            r = requests.post(url, headers=headers, json=json_body, timeout=timeout)
            if r.status_code in (429, 503):
                err_msg = ""
                try:
                    err_body = r.json()
                    err_msg = str(err_body.get("error", {}).get("message", ""))
                    # Only fast-bail on permanent daily quota limits that cannot
                    # recover within a single Lambda run. Temporary 503 "high demand"
                    # and transient 429 RPM spikes DO retry with backoff below.
                    if "GenerateRequestsPerDay" in str(err_body) or (
                        "RESOURCE_EXHAUSTED" in str(err_body) and "limit: 20" in str(err_body)
                    ):
                        logger.warning(f"[{BOT_NAME}] Daily quota exhausted ({r.status_code}) — "
                                       f"returning immediately for model fallback: {err_msg[:120]}")
                        return r
                except Exception:
                    err_body = {}

                if attempt == max_retries - 1:
                    return r

                # Longer backoff (10s -> 20s -> 40s) to ride out 503 demand spikes & RPM windows
                wait = min(45.0, 10.0 * (2 ** attempt))
                retry_after = r.headers.get("Retry-After")
                if retry_after:
                    try:
                        wait = min(45.0, max(float(retry_after) + 0.5, wait))
                    except (ValueError, TypeError):
                        pass
                else:
                    m = re.search(
                        r"(?:try again in|retry in|please retry in|retrydelay)"
                        r"\s*[:\" ]*\s*([0-9.]+)", err_msg, re.IGNORECASE
                    )
                    if m:
                        wait = min(45.0, max(float(m.group(1)) + 0.5, 10.0))

                logger.warning(f"[{BOT_NAME}] {r.status_code}. Retrying in {wait:.1f}s "
                               f"(attempt {attempt + 1}/{max_retries})")
                time.sleep(wait)
                continue
            return r
        except requests.RequestException as e:
            if attempt == max_retries - 1:
                raise
            logger.warning(f"[{BOT_NAME}] Request error: {e}. Retrying in 5s...")
            time.sleep(5.0)
    return r


# ── LLM provider dispatch ──────────────────────────────────────────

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
]


def _compute_days_held(opened_at, now_dt=None):
    """Return elapsed days since ISO UTC openedAt timestamp, or None."""
    if not opened_at:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(opened_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        ref = now_dt or datetime.datetime.now(datetime.timezone.utc)
        return round(max(0.0, (ref - dt).total_seconds() / 86400.0), 1)
    except Exception:
        return None


_CURRENT_TAVILY_ROLE = "default"
_service_usage_container = None


def _record_service_usage(service, cloud, key_role, count=1):
    """Best-effort centralized monthly usage counter in Cosmos ServiceUsage."""
    global _service_usage_container
    try:
        _ensure_cosmos()
        if _database is None:
            return
        if _service_usage_container is None:
            from azure.cosmos import PartitionKey
            _service_usage_container = _database.create_container_if_not_exists(
                id="ServiceUsage",
                partition_key=PartitionKey(path="/month"),
            )
        month = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")
        doc_id = f"{service}-{cloud}-{key_role}-{month}"
        try:
            doc = _service_usage_container.read_item(item=doc_id, partition_key=month)
        except Exception:
            doc = {"id": doc_id, "month": month, "service": service, "cloud": cloud, "keyRole": key_role, "used": 0, "byBot": {}}
        doc["used"] = int(doc.get("used", 0)) + int(count)
        by_bot = doc.get("byBot") or {}
        by_bot[BOT_NAME] = int(by_bot.get(BOT_NAME, 0)) + int(count)
        doc["byBot"] = by_bot
        doc["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _service_usage_container.upsert_item(doc)
    except Exception as e:
        logger.warning(f"[{BOT_NAME}] ServiceUsage update failed (non-fatal): {e}")


def search_tavily(query):
    if not CURRENT_TAVILY_KEY:
        return "Error: TAVILY_API_KEY not configured."
    if not BUDGET.allowance(1):
        logger.warning(f"[{BOT_NAME}] Tavily limit reached; skipping: {BUDGET.status()}")
        return "Search skipped: monthly Tavily budget exhausted."
    BUDGET.spend(1)
    _record_service_usage("tavily", "aws", _CURRENT_TAVILY_ROLE, 1)
    body = {
        "api_key": CURRENT_TAVILY_KEY,
        "query": query,
        "search_depth": "basic",
        "topic": "news",
        "days": 5,
        "exclude_domains": TAVILY_EXCLUDE_DOMAINS,
        "include_answer": True,
        "max_results": 3,
    }
    try:
        res = post_with_retry("https://api.tavily.com/search", json_body=body, timeout=15)
        if not res.ok:
            return f"Tavily search HTTP {res.status_code}"
        data = res.json()
        answer = data.get("answer")
        results = data.get("results", [])
        snippets = []
        if answer:
            snippets.append(f"Summary: {answer[:250]}")
        for r in results[:3]:
            pub = r.get("published_date") or "undated"
            title = r.get("title", "")
            content = (r.get("content") or "")[:200]
            snippets.append(f"- [{pub}] {title}: {content}")
        return "\n".join(snippets) if snippets else "No results found."
    except Exception as e:
        logger.error(f"[{BOT_NAME}] Tavily search failed: {e}")
        return f"Search error: {e}"


def call_gemini(prompt):
    global _LAST_USED_MODEL
    primary_key = (GEMINI_API_KEY or "").strip().strip('"').strip("'")
    backup_key = (GEMINI_BACKUP_API_KEY or "").strip().strip('"').strip("'")
    candidate_keys = [k for k in dict.fromkeys([primary_key, backup_key]) if k]
    if not candidate_keys:
        raise RuntimeError("GEMINI_API_KEY is not configured.")
    primary_model = (BOT_LLM_MODEL or "gemini-3.8-flash").strip().strip('"').strip("'")

    # Full-flash fallback chain strictly top-to-bottom (never downgrade ahead of newer models).
    _GEMINI_FALLBACKS = [
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-2.5-flash",
    ]
    candidate_models = [primary_model]
    for alt in _GEMINI_FALLBACKS:
        if alt not in candidate_models:
            candidate_models.append(alt)

    tools = [{"functionDeclarations": [
        {
            "name": "web_search",
            "description": "Search the live web for recent financial news, macro updates, and market data.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Search query"}},
                "required": ["query"],
            },
        },
        {
            "name": "get_trade_history",
            "description": "Retrieve original entry reasoning for open positions and recent closed/executed trades. Call only when prior thesis/history is needed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "Optional ticker symbol filter (e.g. NVDA)."},
                    "limit": {"type": "integer", "description": "Max recent trades to fetch (1-8, default 5)."},
                },
            },
        },
        {
            "name": "get_flow_detail",
            "description": "Inspect top raw single-leg options prints, structure digest, and technicals for ONE ticker.",
            "parameters": {
                "type": "object",
                "properties": {"ticker": {"type": "string", "description": "Ticker symbol (e.g. NVDA)."}},
                "required": ["ticker"],
            },
        },
        {
            "name": "get_fed_detail",
            "description": "Inspect matching raw Fed speech excerpts and headlines for ONE speaker or topic.",
            "parameters": {
                "type": "object",
                "properties": {"topic": {"type": "string", "description": "Speaker surname or topic keyword (e.g. Warsh, QT)."}},
            },
        },
    ]}]

    # Model-first, key-second: exhaust all keys on the top model before stepping down.
    for model_idx, model in enumerate(candidate_models):
        for key_idx, key in enumerate(candidate_keys):
            has_more = (model_idx < len(candidate_models) - 1) or (key_idx < len(candidate_keys) - 1)
            # Fail over faster while backup keys/models remain so we never blow Lambda's timeout.
            req_retries = 2 if has_more else 4
            req_timeout = 40 if has_more else 60
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
            contents = [{"role": "user", "parts": [{
                "text": prompt + "\n\nUse web_search calls to gather live context only when needed. "
                        "Minimize the number of searches: do as few as you need, then produce your final JSON decision."
            }]}]

            try:
                response = None
                for turn in range(2):
                    body = {"contents": contents, "tools": tools,
                            "generationConfig": {"temperature": 0.7}}
                    response = post_with_retry(url, json_body=body, timeout=req_timeout, max_retries=req_retries)
                    if not response.ok:
                        logger.warning(f"[{BOT_NAME}] Gemini error ({response.status_code}) on '{model}' key#{key_idx+1}: {response.text[:200]}")
                        if response.status_code in (404, 429, 503):
                            logger.warning(f"[{BOT_NAME}] Switching off '{model}' key#{key_idx+1}...")
                            break
                        response.raise_for_status()

                    data = response.json()
                    candidates = data.get("candidates") or []
                    if not candidates:
                        break
                    parts = (candidates[0].get("content") or {}).get("parts") or []

                    calls = [pt for pt in parts if "functionCall" in pt]
                    if calls:
                        contents.append({"role": "model", "parts": [dict(c) for c in calls]})
                        for call in calls:
                            fc = call["functionCall"]
                            name = fc.get("name", "")
                            args = fc.get("args") or {}
                            result_str = _run_tool(name, args)
                            contents.append({"role": "user", "parts": [{
                                "functionResponse": {"name": name, "response": {"result": result_str}}
                            }]})
                        continue

                    texts = [pt.get("text", "") for pt in parts if "text" in pt]
                    if texts:
                        _LAST_USED_MODEL = model
                        return "\n".join(t.strip() for t in texts if t.strip())

                if response is not None and response.ok:
                    last = {
                        "contents": contents + [{"role": "user", "parts": [{
                            "text": "Produce your final JSON decision now without further searching."
                        }]}],
                        "generationConfig": {"temperature": 0.7},
                    }
                    final_resp = post_with_retry(url, json_body=last, timeout=req_timeout, max_retries=req_retries)
                    if final_resp.ok:
                        data = final_resp.json()
                        candidates = data.get("candidates") or []
                        if candidates:
                            parts = (candidates[0].get("content") or {}).get("parts") or []
                            texts = [p.get("text", "") for p in parts if "text" in p]
                            if texts:
                                _LAST_USED_MODEL = model
                                return "\n".join(t.strip() for t in texts if t.strip())
                    else:
                        logger.warning(f"[{BOT_NAME}] Gemini final-turn error ({final_resp.status_code}) on '{model}' key#{key_idx+1}: {final_resp.text[:200]}")
            except Exception as e:
                if has_more:
                    logger.warning(f"[{BOT_NAME}] {model} key#{key_idx+1} failed ({e}), falling back...")
                    continue
                raise

    raise RuntimeError(f"Gemini could not obtain final decision from any model/key: {candidate_models}")


def _extract_text_tool_calls(text):
    calls = []
    cleaned = text.strip()

    candidates_list = []
    for m in re.finditer(r"```(?:json)?\s*(\[.*?\]|\{.*?\})\s*```", cleaned, re.DOTALL | re.IGNORECASE):
        candidates_list.append(m.group(1))

    start_bracket = cleaned.find('[')
    end_bracket = cleaned.rfind(']')
    if start_bracket != -1 and end_bracket > start_bracket:
        candidates_list.append(cleaned[start_bracket:end_bracket+1])

    start_brace = cleaned.find('{')
    end_brace = cleaned.rfind('}')
    if start_brace != -1 and end_brace > start_brace:
        candidates_list.append(cleaned[start_brace:end_brace+1])

    candidates_list.append(cleaned)

    for cand in candidates_list:
        try:
            data = json.loads(cand)
            items = data if isinstance(data, list) else [data]
            for it in items:
                if isinstance(it, dict):
                    fn = it.get("name") or it.get("function", {}).get("name")
                    raw_args = it.get("arguments") or it.get("function", {}).get("arguments", {})
                    if isinstance(raw_args, str):
                        try:
                            args = json.loads(raw_args)
                        except Exception:
                            args = {"query": raw_args} if fn == "web_search" else {}
                    elif isinstance(raw_args, dict):
                        args = raw_args
                    else:
                        args = {}
                    if fn == "web_search" and args.get("query"):
                        item = ("web_search", {"query": str(args["query"])})
                        if item not in calls:
                            calls.append(item)
                    elif fn == "get_trade_history":
                        item = ("get_trade_history", {"ticker": args.get("ticker", ""), "limit": args.get("limit", 5)})
                        if item not in calls:
                            calls.append(item)
            if calls:
                return calls
        except Exception:
            continue

    if "web_search" in text:
        query_matches = re.findall(r'["\']query["\']\s*:\s*["\']([^"\']+)["\']', text)
        for q in query_matches:
            item = ("web_search", {"query": q})
            if item not in calls:
                calls.append(item)
        if calls:
            return calls
        regex_matches = re.findall(r"web_search\s*\(\s*(?:query\s*=\s*)?[\"']([^\"']+)[\"']\s*\)", text)
        for q in regex_matches:
            item = ("web_search", {"query": q})
            if item not in calls:
                calls.append(item)
        if calls:
            return calls
        xml_matches = re.findall(
            r"<\s*function\s*=\s*web_search\s*>.*?<\s*parameter\s*=\s*query\s*>(.*?)</\s*parameter\s*>",
            text,
            re.DOTALL | re.IGNORECASE,
        )
        for q in xml_matches:
            q_clean = q.strip().strip('"').strip("'")
            if q_clean:
                item = ("web_search", {"query": q_clean})
                if item not in calls:
                    calls.append(item)

    return calls


def call_openai_compatible(base_url, api_key, prompt):
    url = f"{base_url}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body = {
        "model": BOT_LLM_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.7,
        "response_format": {"type": "json_object"},
    }
    response = post_with_retry(url, headers=headers, json_body=body, timeout=60)
    if not response.ok:
        logger.error(f"[{BOT_NAME}] Groq API error ({response.status_code}): {response.text}")
        response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


def call_groq_with_tavily(prompt, max_turns=3):
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    tools = [
        {"type": "function", "function": {
            "name": "web_search",
            "description": "Search the live web for recent financial news and data.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Search query"}},
                "required": ["query"],
            },
        }},
        {"type": "function", "function": {
            "name": "get_trade_history",
            "description": "Retrieve original entry reasoning for open positions and recent closed/executed trades. Call only if you need prior thesis/decision context.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "Optional ticker filter (e.g. NVDA)."},
                    "limit": {"type": "integer", "description": "Max recent trades (1-8, default 5)."},
                },
            },
        }},
        {"type": "function", "function": {
            "name": "get_flow_detail",
            "description": "Inspect top raw single-leg options prints, structure digest, and technicals for ONE ticker.",
            "parameters": {
                "type": "object",
                "properties": {"ticker": {"type": "string", "description": "Ticker symbol (e.g. NVDA)."}},
                "required": ["ticker"],
            },
        }},
        {"type": "function", "function": {
            "name": "get_fed_detail",
            "description": "Inspect matching raw Fed speech excerpts and headlines for ONE speaker or topic.",
            "parameters": {
                "type": "object",
                "properties": {"topic": {"type": "string", "description": "Speaker surname or topic keyword (e.g. Warsh, QT)."}},
            },
        }},
    ]
    messages = [
        {"role": "system", "content": "You are a professional trading analyst. You may call tools if needed, then immediately formulate your final JSON decision."},
        {"role": "user", "content": prompt},
    ]

    def _compact_for_413(base_prompt):
        head = base_prompt[:9200]
        return [
            {"role": "system", "content": "Return ONLY a valid JSON array of trading decisions starting with [ and ending with ]. No prose or tools."},
            {"role": "user", "content": head + "\n\n[Prompt compacted due to size limit.] Output ONLY your final JSON array now."},
        ]

    for turn in range(max_turns):
        # Guard against >8k TPM 413 errors by stopping extra tool loops if context grew large
        if turn > 0 and sum(len(json.dumps(m)) for m in messages) > 14_000:
            logger.info(f"[{BOT_NAME}] Stopping Groq tool loop at turn={turn} to avoid HTTP 413.")
            break
        body = {"model": BOT_LLM_MODEL, "messages": messages, "tools": tools,
                "tool_choice": "auto", "temperature": 0.7}
        response = post_with_retry(url, headers=headers, json_body=body, timeout=60)
        if not response.ok:
            if response.status_code == 413:
                logger.warning(f"[{BOT_NAME}] Groq HTTP 413 on turn={turn}; retrying compacted without tools.")
                messages = _compact_for_413(prompt)
                break
            err_code = ""
            failed_gen = ""
            try:
                err_obj = response.json().get("error", {})
                err_code = err_obj.get("code", "")
                failed_gen = err_obj.get("failed_generation", "") or ""
                if "{" in failed_gen and ("position" in failed_gen or "decisions" in failed_gen):
                    return failed_gen
            except Exception:
                pass
            if response.status_code == 400 and err_code == "tool_use_failed":
                text_calls = _extract_text_tool_calls(failed_gen)
                if text_calls:
                    logger.warning(f"[{BOT_NAME}] Groq tool_use_failed recovered via text extraction: {text_calls}")
                    for fn_name, fn_args in text_calls:
                        result_str = _run_tool(fn_name, fn_args)[:1200]
                        messages.append({
                            "role": "user",
                            "content": f"Tool results ({fn_name}):\n{result_str}\n\nNow produce your final JSON decision without calling tools."
                        })
                    continue
                logger.warning(f"[{BOT_NAME}] Groq tool_use_failed ({failed_gen[:120]}), falling back to no-tools completion.")
                break
            logger.error(f"[{BOT_NAME}] Groq Tavily error ({response.status_code}): {response.text}")
            response.raise_for_status()

        choice = response.json()["choices"][0]
        msg = choice["message"]
        tool_calls = msg.get("tool_calls")
        content = msg.get("content") or ""

        if not tool_calls:
            text_calls = _extract_text_tool_calls(content)
            if text_calls:
                logger.info(f"[{BOT_NAME}] Text-encoded tool calls: {text_calls}")
                messages.append({"role": "assistant", "content": content})
                for fn_name, fn_args in text_calls:
                    result_str = _run_tool(fn_name, fn_args)[:1200]
                    messages.append({
                        "role": "user",
                        "content": f"Tool results ({fn_name}):\n{result_str}\n\nPlease formulate your portfolio decisions now."
                    })
                continue
            elif content.strip():
                return content
            messages.append({"role": "user", "content": "Please output the final JSON decision now."})
            continue

        messages.append(msg)
        for tool_call in tool_calls:
            func_name = tool_call["function"]["name"]
            func_args_str = tool_call["function"].get("arguments", "{}")
            try:
                func_args = json.loads(func_args_str)
            except Exception:
                func_args = {}
            result_str = _run_tool(func_name, func_args)[:1200]
            messages.append({"role": "tool", "tool_call_id": tool_call["id"], "content": result_str})

        if turn >= max_turns - 2:
            messages.append({"role": "user", "content": "You have completed your research. Now produce your final decision JSON object immediately."})

    # Final attempt
    messages.append({"role": "user", "content": "Output ONLY your final JSON array now, starting with [ and ending with ]. Do not call any tools."})
    body = {"model": BOT_LLM_MODEL, "messages": messages, "tools": tools,
            "tool_choice": "none", "temperature": 0.7}
    response = post_with_retry(url, headers=headers, json_body=body, timeout=60)
    if not response.ok:
        try:
            err_data = response.json()
            failed_gen = err_data.get("error", {}).get("failed_generation", "")
            if "[" in failed_gen or "{" in failed_gen:
                return failed_gen
        except Exception:
            pass
        fallback_msgs = _compact_for_413(prompt) if response.status_code == 413 else messages
        body_no_tools = {"model": BOT_LLM_MODEL, "messages": fallback_msgs, "temperature": 0.7}
        response = post_with_retry(url, headers=headers, json_body=body_no_tools, timeout=60)
        if not response.ok and response.status_code == 413:
            body_no_tools = {"model": BOT_LLM_MODEL, "messages": _compact_for_413(prompt), "temperature": 0.5}
            response = post_with_retry(url, headers=headers, json_body=body_no_tools, timeout=60)

    if response.ok:
        choice = response.json()["choices"][0]
        msg_out = choice.get("message", {})
        content = msg_out.get("content") or msg_out.get("reasoning") or ""
        final_text_calls = _extract_text_tool_calls(content)
        if final_text_calls:
            logger.info(f"[{BOT_NAME}] Final attempt text tool call: {final_text_calls}")
            messages.append({"role": "assistant", "content": content})
            for fn_name, fn_args in final_text_calls:
                result_str = _run_tool(fn_name, fn_args)
                messages.append({"role": "user", "content": f"Tool results ({fn_name}):\n{result_str}\n\nOutput ONLY your final JSON decision array now. No more tools."})
            fb_body = {"model": BOT_LLM_MODEL, "messages": messages, "tools": tools,
                       "tool_choice": "none", "temperature": 0.5}
            fb_res = post_with_retry(url, headers=headers, json_body=fb_body, timeout=60)
            if fb_res.ok:
                fb_msg = fb_res.json()["choices"][0].get("message", {})
                fb_content = fb_msg.get("content") or fb_msg.get("reasoning") or ""
                if fb_content.strip() and not _extract_text_tool_calls(fb_content):
                    return fb_content
            return "[]"
        if content.strip():
            return content

    raise RuntimeError(f"Groq Tavily could not obtain final decision from {BOT_LLM_MODEL}")


def call_llm(prompt):
    global _LAST_USED_MODEL
    _LAST_USED_MODEL = BOT_LLM_MODEL
    if BOT_LLM_PROVIDER == "gemini":
        return call_gemini(prompt)
    elif BOT_LLM_PROVIDER == "groq":
        return call_openai_compatible("https://api.groq.com/openai/v1", GROQ_API_KEY, prompt)
    elif BOT_LLM_PROVIDER == "groq_tavily":
        return call_groq_with_tavily(prompt)
    else:
        raise ValueError(f"Unknown BOT_LLM_PROVIDER: {BOT_LLM_PROVIDER}")


# ── Multi-Market Data Engine ────────────────────────────────────────

CRYPTO_SYMBOLS = {
    "BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX", "LINK",
    "DOT", "MATIC", "POL", "NEAR", "SUI", "APT", "UNI", "LTC", "BCH",
    "SHIB", "PEPE", "RENDER", "FET", "TAO", "AAVE", "MKR", "ARB", "OP",
}
_crypto_universe_cache = {"t": 0.0, "symbols": None}
_CRYPTO_UNIVERSE_TTL = 6 * 3600.0


def _coinbase_universe():
    try:
        r = requests.get("https://api.coinbase.com/v2/currencies", timeout=8)
        if r.ok:
            return {c.get("id", "").upper() for c in r.json().get("data", []) if c.get("id")}
    except Exception:
        pass
    return set()


def _binance_universe():
    try:
        r = requests.get("https://api.binance.com/api/v3/exchangeInfo", timeout=8)
        if r.ok:
            return {s.get("baseAsset", "").upper() for s in r.json().get("symbols", [])
                    if s.get("quoteAsset") == "USDT" and s.get("baseAsset")}
    except Exception:
        pass
    return set()


def fetch_crypto_universe():
    now = time.time()
    if _crypto_universe_cache["symbols"] is not None and (now - _crypto_universe_cache["t"]) < _CRYPTO_UNIVERSE_TTL:
        return _crypto_universe_cache["symbols"]
    combined = _coinbase_universe() | _binance_universe()
    if combined:
        combined |= CRYPTO_SYMBOLS
        _crypto_universe_cache["symbols"] = combined
        _crypto_universe_cache["t"] = now
        return combined
    return CRYPTO_SYMBOLS


def get_crypto_price(ticker):
    raw = ticker.upper().replace(" ", "").replace("-", "").replace("/", "")
    if raw.endswith("USD"):
        base = raw[:-3]
    elif raw.endswith("USDT"):
        base = raw[:-4]
    else:
        base = raw

    if base not in fetch_crypto_universe() and "/" not in ticker and "-USD" not in ticker and "USD" not in ticker:
        return None

    try:
        url = f"https://api.coinbase.com/v2/prices/{base}-USD/spot"
        r = requests.get(url, timeout=6)
        if r.ok:
            price = float(r.json().get("data", {}).get("amount") or 0.0)
            if price > 0:
                return {"c": price, "symbol": f"{base}/USD", "source": "coinbase"}
    except Exception:
        pass
    try:
        url = f"https://api.binance.com/api/v3/ticker/price?symbol={base}USDT"
        r = requests.get(url, timeout=6)
        if r.ok:
            price = float(r.json().get("price") or 0.0)
            if price > 0:
                return {"c": price, "symbol": f"{base}/USD", "source": "binance"}
    except Exception:
        pass
    return None


def get_yahoo_price(ticker):
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        r = requests.get(url, headers=headers, timeout=8)
        if r.ok:
            data = r.json()
            meta = data.get("chart", {}).get("result", [{}])[0].get("meta", {})
            price = float(meta.get("regularMarketPrice") or 0.0)
            prev_close = float(meta.get("previousClose") or meta.get("chartPreviousClose") or price)
            if price > 0:
                return {"c": price, "pc": prev_close, "d": price - prev_close,
                        "dp": ((price - prev_close) / prev_close) * 100 if prev_close else 0.0,
                        "symbol": ticker, "source": "yahoo"}
    except Exception:
        pass
    return None


def get_quote(ticker, asset_type=None):
    clean = str(ticker or "").strip().upper()
    if not clean:
        raise ValueError("Empty ticker symbol provided")
    t = str(asset_type or "").strip().lower()

    if t not in ("stock", "etf", "brazil", "forex"):
        c_quote = get_crypto_price(clean)
        if c_quote and c_quote.get("c", 0) > 0:
            return c_quote

    if re.fullmatch(r"[A-Z]{4}[0-9]{1,2}", clean) and not clean.endswith(".SA"):
        b3_quote = get_yahoo_price(f"{clean}.SA")
        if b3_quote and b3_quote.get("c", 0) > 0:
            return b3_quote

    if "." in clean or "=" in clean:
        y_quote = get_yahoo_price(clean)
        if y_quote and y_quote.get("c", 0) > 0:
            return y_quote

    if FINNHUB_API_KEY:
        try:
            r = requests.get("https://finnhub.io/api/v1/quote",
                             params={"symbol": clean, "token": FINNHUB_API_KEY}, timeout=8)
            if r.ok:
                data = r.json()
                price = float(data.get("c") or 0.0)
                if price > 0:
                    return data
        except Exception:
            pass

    y_quote = get_yahoo_price(clean)
    if y_quote and y_quote.get("c", 0) > 0:
        return y_quote

    raise ValueError(f"No usable live market price found for {clean}")


def normalise_ticker(value, asset_type=None):
    raw = str(value or "").strip().upper()
    if not raw:
        raise ValueError("Model did not provide a valid ticker")
    t = str(asset_type or "").strip().lower()

    if t == "crypto":
        clean = raw.replace(" ", "").replace("-", "").replace("/", "")
        if clean.endswith("USDT"):
            clean = clean[:-4]
        elif clean.endswith("USD"):
            clean = clean[:-3]
        return f"{clean}/USD"
    if t == "brazil":
        return raw if raw.endswith(".SA") else f"{raw}.SA"
    if t == "forex":
        return raw if raw.endswith("=X") else f"{raw}=X"
    if t in ("stock", "etf"):
        return raw.replace("/USD", "").replace("-USD", "").replace("USDT", "")

    # Heuristic fallback
    clean_crypto = raw.replace(" ", "").replace("-", "").replace("/", "")
    universe = fetch_crypto_universe()
    base = None
    if clean_crypto.endswith("USDT"):
        base = clean_crypto[:-4]
    elif clean_crypto.endswith("USD"):
        base = clean_crypto[:-3]
    if base is not None and base in universe:
        return f"{base}/USD"
    if raw in universe and ("/" in raw or "-USD" in raw.upper()):
        return f"{raw}/USD"
    if re.fullmatch(r"[A-Z]{4}[0-9]{1,2}", raw):
        return f"{raw}.SA"
    if re.fullmatch(r"(EUR|GBP|USD|JPY|AUD|CAD|CHF|NZD|BRL){2}", raw) and not raw.endswith("=X"):
        return f"{raw}=X"
    return raw


# ── Portfolio + market data ─────────────────────────────────────────

def _normalise_positions(portfolio):
    for ticker, pos in portfolio.get("positions", {}).items():
        if pos.get("shares") is not None:
            continue
        notional_val = pos.get("notional", 0)
        ep = pos.get("entryPrice", 0)
        is_frac = "/" in ticker or "-USD" in ticker
        if ep > 0 and notional_val > 0:
            raw = notional_val / ep
            s = round(raw, 6) if is_frac else int(raw)
            s *= 1 if pos.get("direction") == "long" else -1
        else:
            s = 0
        pos["shares"] = s


def get_portfolio():
    _ensure_cosmos()
    try:
        query = ("SELECT * FROM c WHERE c.botName = @name "
                 "ORDER BY c.timestamp DESC OFFSET 0 LIMIT 10")
        params = [{"name": "@name", "value": BOT_NAME}]
        items = list(_history.query_items(query=query, parameters=params, partition_key=BOT_NAME))
        if items:
            portfolio = items[0]
            _normalise_positions(portfolio)
            today_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
            prev_day_item = None
            for it in items[1:]:
                ts = it.get("timestamp", "")
                if ts and not ts.startswith(today_str):
                    prev_day_item = it
                    break
            portfolio["_prevSnapshot"] = items[1] if len(items) > 1 else None
            portfolio["_prevDaySnapshot"] = prev_day_item
            return portfolio
    except Exception as e:
        logger.warning(f"[{BOT_NAME}] Could not read portfolio, starting fresh: {e}")

    return {
        "id": BOT_NAME,
        "botName": BOT_NAME,
        "cash": BOT_STARTING_CASH,
        "positions": {},
        "startingCash": BOT_STARTING_CASH,
        "strategyPrompt": BOT_STRATEGY_PROMPT,
        "llmProvider": BOT_LLM_PROVIDER,
        "llmModel": BOT_LLM_MODEL,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def save_portfolio_snapshot(portfolio, total_value, session_id=None, extra_audit=None):
    _ensure_cosmos()
    portfolio.pop("_prevSnapshot", None)
    portfolio.pop("_prevDaySnapshot", None)
    snapshot = {
        "id": str(uuid.uuid4()),
        "botName": BOT_NAME,
        "cash": round(float(portfolio.get("cash", 0)), 2),
        "positions": portfolio.get("positions", {}),
        "totalValue": round(total_value, 2),
        "startingCash": round(float(portfolio.get("startingCash", BOT_STARTING_CASH)), 2),
        "strategyPrompt": portfolio.get("strategyPrompt", BOT_STRATEGY_PROMPT),
        "llmProvider": portfolio.get("llmProvider", BOT_LLM_PROVIDER),
        "llmModel": portfolio.get("llmModel", BOT_LLM_MODEL),
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if session_id:
        snapshot["sessionId"] = session_id
    if extra_audit:
        snapshot.update(extra_audit)
    _history.create_item(snapshot)


def build_portfolio_snapshot(portfolio):
    global _ACTIVE_POSITIONS_META
    positions = []
    quotes = {}
    free_cash = max(0.0, float(portfolio.get("cash", 0)))
    total_value = free_cash
    total_margin_used = 0.0
    _ACTIVE_POSITIONS_META = dict(portfolio.get("positions") or {})

    for ticker, pos_meta in portfolio.get("positions", {}).items():
        shares = pos_meta.get("shares")
        if shares is None:
            notional_val = pos_meta.get("notional", 0)
            ep = pos_meta.get("entryPrice", 0)
            is_frac = "/" in ticker or "-USD" in ticker
            if ep > 0 and notional_val > 0:
                raw = notional_val / ep
                shares = round(raw, 6) if is_frac else int(raw)
                shares *= 1 if pos_meta.get("direction") == "long" else -1
            else:
                shares = 0
        if not shares:
            continue
        quote = get_quote(ticker, asset_type=pos_meta.get("assetType"))
        price = float(quote.get("c") or 0)
        if price <= 0:
            raise ValueError(f"No usable live price for held symbol {ticker}")
        quotes[ticker] = quote

        entry_price = pos_meta.get("entryPrice", price)
        margin_used = pos_meta.get("marginUsed", 0)
        notional = pos_meta.get("notional", abs(shares) * entry_price)
        direction = 1 if pos_meta.get("direction") == "long" else -1
        unreal_pnl = direction * notional * (price / entry_price - 1) if entry_price > 0 else 0

        position_equity = margin_used + unreal_pnl
        total_value += position_equity
        total_margin_used += margin_used

        pos_entry = {
            "ticker": ticker, "side": "long" if shares > 0 else "short",
            "shares": shares, "markPrice": round(price, 4),
            "entryPrice": round(entry_price, 4), "marginUsed": round(margin_used, 2),
            "unrealizedPnl": round(unreal_pnl, 2), "positionEquity": round(position_equity, 2),
        }
        if pos_meta.get("openedAt"):
            pos_entry["openedAt"] = pos_meta["openedAt"]
            dh = _compute_days_held(pos_meta["openedAt"])
            if dh is not None:
                pos_entry["daysHeld"] = dh
        if pos_meta.get("entryReasoning"):
            pos_entry["entryReasoning"] = pos_meta["entryReasoning"]
        positions.append(pos_entry)

    snapshot = {
        "freeCash": round(free_cash, 2), "marginUsed": round(total_margin_used, 2),
        "positions": positions, "totalNetLiquidationValue": round(total_value, 2),
        "valuationTimestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return snapshot, quotes


def compute_nav(portfolio, quote_cache=None):
    quote_cache = quote_cache if quote_cache is not None else {}
    total = float(portfolio.get("cash", 0))
    for ticker, pos in portfolio.get("positions", {}).items():
        price = quote_cache.get(ticker)
        if price is None:
            try:
                price = float(get_quote(ticker, asset_type=pos.get("assetType")).get("c") or 0)
                quote_cache[ticker] = price
            except Exception:
                price = 0
        entry = pos.get("entryPrice", 0)
        margin = pos.get("marginUsed", 0)
        notional = pos.get("notional", 0)
        if (not price <= 0) and (not entry <= 0):
            pdir = 1 if pos.get("direction") == "long" else -1
            unreal = pdir * notional * (price / entry - 1)
            total = total + margin + unreal
        else:
            total = total + margin
    return total


def _liquidate_margin_calls(portfolio):
    liquidations = []
    for ticker in list(portfolio.get("positions", {}).keys()):
        pos = portfolio["positions"][ticker]
        try:
            q = get_quote(ticker, asset_type=pos.get("assetType"))
            live_px = float(q.get("c") or 0)
        except Exception:
            continue
        if live_px <= 0:
            continue
        pos_dir = 1 if pos.get("direction") == "long" else -1
        entry = pos.get("entryPrice", live_px)
        margin = pos.get("marginUsed", 0)
        notional = pos.get("notional", 0)
        unreal = pos_dir * notional * (live_px / entry - 1) if entry > 0 else 0
        if unreal <= -margin:
            logger.warning(f"[{BOT_NAME}] MARGIN CALL: {ticker} | Loss ${-unreal:,.2f} wiped margin ${margin:,.2f}")
            del portfolio["positions"][ticker]
            liquidations.append({
                "id": str(uuid.uuid4()), "botName": BOT_NAME,
                "llmProvider": BOT_LLM_PROVIDER, "llmModel": BOT_LLM_MODEL,
                "ticker": ticker, "action": "sell" if pos_dir == 1 else "buy",
                "position": "flat", "closedDirection": "long" if pos_dir == 1 else "short",
                "closedLeverage": pos.get("leverage", 1.0), "leverage": pos.get("leverage", 1.0),
                "shares": abs(pos.get("shares", 0)), "price": live_px,
                "reasoning": "MARGIN CALL — position liquidated automatically.",
                "trigger": "margin-call",
                "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "cash": round(float(portfolio["cash"]), 2),
                "realizedPnl": -round(margin, 2),
            })
    return liquidations


def _build_trade_record(
    *,
    bot_name,
    llm_provider,
    llm_model,
    ticker,
    asset_type,
    action,
    position,
    leverage,
    shares,
    price,
    reasoning,
    session,
    session_id,
    nav_after,
    cash_after,
    closed_direction=None,
    closed_leverage=None,
    realized_pnl=None,
    partial=False,
):
    """Construct a Trades container record for an open, add, reduce, or close."""
    record = {
        "id": str(uuid.uuid4()),
        "botName": bot_name,
        "llmProvider": llm_provider,
        "llmModel": llm_model,
        "usedModel": _LAST_USED_MODEL or llm_model,
        "briefVersion": BRIEF_VERSION,
        "ticker": ticker,
        "assetType": asset_type or None,
        "action": action,
        "position": position,
        "leverage": leverage,
        "shares": shares,
        "price": price,
        "reasoning": reasoning,
        "trigger": f"session-{session}",
        "sessionId": session_id,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "totalValue": round(nav_after, 2),
        "cash": round(float(cash_after), 2),
    }
    if position == "flat" and closed_direction is not None:
        record["closedDirection"] = closed_direction
        record["closedLeverage"] = closed_leverage
        if realized_pnl is not None:
            record["realizedPnl"] = realized_pnl
        if partial:
            record["partial"] = True
    return record


def _execute_ticker_decision(
    *,
    portfolio,
    ticker,
    asset_type,
    position,
    leverage,
    cash_amount,
    price,
    reasoning,
    session,
    session_id,
    nav_cache,
    fallback_nav,
):
    """Apply one portfolio decision in-place and return (trade_records, realized_pnl_delta).

    Rules (single active position per ticker):
    - Same direction & same leverage:
      * Target == current shares (or within 2% notional): implicit hold -> no-op.
      * Target > current shares: add incremental shares with weighted-average
        entryPrice without realizing phantom P&L on existing shares.
      * 0 < Target < current shares: partially close the delta, realizing
        proportional P&L and keeping remaining shares at their original entryPrice.
    - Close (cash_amount == 0 / target_shares == 0), direction flip, or leverage change:
      * Close and settle the existing position first (emitting an explicit close
        record with realizedPnl), then open the new target position (emitting an
        open record).
    """
    records = []
    realized_total = 0.0

    def _snap_nav():
        try:
            return compute_nav(portfolio, nav_cache)
        except Exception:
            return float(fallback_nav)

    if cash_amount == 0.0:
        position = "flat"

    existing_pos = portfolio.get("positions", {}).get(ticker)
    ex_margin = float(existing_pos.get("marginUsed", 0) or 0) if existing_pos else 0.0
    if existing_pos is not None and ex_margin <= 0:
        portfolio.get("positions", {}).pop(ticker, None)
        existing_pos = None

    # Implicit-hold guard: only discard when direction AND leverage match.
    if existing_pos is not None and position == existing_pos.get("direction"):
        ex_leverage = float(existing_pos.get("leverage", 1.0) or 1.0)
        ex_notional = float(existing_pos.get("notional", ex_margin * ex_leverage))
        if abs(leverage - ex_leverage) <= 1e-6:
            target_notional = cash_amount * leverage
            if ex_notional > 0 and abs(target_notional - ex_notional) / ex_notional < 0.02:
                logger.info(f"[{BOT_NAME}] Discarding duplicate trade for {ticker} (implicit hold).")
                return records, realized_total

    is_fractional = "/" in ticker or "-USD" in ticker
    if price > 0 and position in ("long", "short"):
        target_notional = cash_amount * leverage
        raw_target = target_notional / price
        target_shares = (
            round(raw_target, 6) if is_fractional else int(raw_target)
        ) * (1 if position == "long" else -1)
        if target_shares == 0:
            position = "flat"
    else:
        target_shares = 0

    current_shares = existing_pos.get("shares", 0) if existing_pos else 0
    ex_leverage = float(existing_pos.get("leverage", 1.0) or 1.0) if existing_pos else 1.0
    same_side_and_leverage = (
        existing_pos is not None
        and current_shares != 0
        and position in ("long", "short")
        and target_shares != 0
        and position == existing_pos.get("direction")
        and abs(leverage - ex_leverage) <= 1e-6
    )

    # ── Branch 1: Same direction & same leverage (add or partial reduce) ─────
    if same_side_and_leverage:
        cur_abs = abs(current_shares)
        tgt_abs = abs(target_shares)
        if tgt_abs == cur_abs:
            return records, realized_total

        pos_dir = 1 if position == "long" else -1
        ex_entry = float(existing_pos.get("entryPrice", price) or price)
        ex_notional = float(existing_pos.get("notional", ex_margin * ex_leverage))

        if tgt_abs > cur_abs:
            added_abs = round(tgt_abs - cur_abs, 6) if is_fractional else (tgt_abs - cur_abs)
            if added_abs <= 0:
                return records, realized_total
            added_notional = added_abs * price
            added_margin = added_notional / leverage
            free_cash = max(0.0, float(portfolio["cash"]))
            if added_margin > free_cash:
                affordable = free_cash * leverage
                added_abs = (
                    round(affordable / price, 6) if is_fractional else int(affordable / price)
                )
                if added_abs <= 0:
                    logger.info(f"[{BOT_NAME}] Insufficient free cash (${free_cash:.2f}) to add to {ticker}.")
                    return records, realized_total
                added_notional = added_abs * price
                added_margin = added_notional / leverage

            portfolio["cash"] -= added_margin
            new_abs = round(cur_abs + added_abs, 6) if is_fractional else (cur_abs + added_abs)
            new_notional = ex_notional + added_notional
            new_margin = ex_margin + added_margin
            weighted_entry = new_notional / new_abs if new_abs > 0 else price

            portfolio["positions"][ticker] = {
                "direction": position,
                "shares": new_abs * pos_dir,
                "entryPrice": round(weighted_entry, 4),
                "leverage": leverage,
                "notional": round(new_notional, 2),
                "marginUsed": round(new_margin, 2),
                "assetType": asset_type or existing_pos.get("assetType") or None,
                "openedAt": existing_pos.get("openedAt") or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "entryReasoning": (reasoning or existing_pos.get("entryReasoning") or "")[:240],
            }
            records.append(_build_trade_record(
                bot_name=BOT_NAME,
                llm_provider=BOT_LLM_PROVIDER,
                llm_model=BOT_LLM_MODEL,
                ticker=ticker,
                asset_type=asset_type or existing_pos.get("assetType") or "",
                action="buy" if pos_dir == 1 else "sell",
                position=position,
                leverage=leverage,
                shares=added_abs,
                price=price,
                reasoning=reasoning,
                session=session,
                session_id=session_id,
                nav_after=_snap_nav(),
                cash_after=portfolio["cash"],
            ))
            return records, realized_total

        # Partial reduce: realize P&L only on the closed slice.
        reduced_abs = round(cur_abs - tgt_abs, 6) if is_fractional else (cur_abs - tgt_abs)
        if reduced_abs <= 0:
            return records, realized_total
        frac = reduced_abs / cur_abs
        closed_margin = ex_margin * frac
        closed_notional = ex_notional * frac
        realized = pos_dir * closed_notional * ((price / ex_entry) - 1) if ex_entry > 0 else 0.0
        returned_cash = max(0.0, closed_margin + realized)
        realized_pnl = round(returned_cash - closed_margin, 2)
        realized_total += realized_pnl
        portfolio["cash"] += returned_cash

        rem_abs = round(tgt_abs, 6) if is_fractional else tgt_abs
        portfolio["positions"][ticker] = {
            "direction": position,
            "shares": rem_abs * pos_dir,
            "entryPrice": ex_entry,
            "leverage": leverage,
            "notional": round(max(0.0, ex_notional - closed_notional), 2),
            "marginUsed": round(max(0.0, ex_margin - closed_margin), 2),
            "assetType": asset_type or existing_pos.get("assetType") or None,
            "openedAt": existing_pos.get("openedAt"),
            "entryReasoning": existing_pos.get("entryReasoning"),
        }
        records.append(_build_trade_record(
            bot_name=BOT_NAME,
            llm_provider=BOT_LLM_PROVIDER,
            llm_model=BOT_LLM_MODEL,
            ticker=ticker,
            asset_type=asset_type or existing_pos.get("assetType") or "",
            action="sell" if pos_dir == 1 else "buy",
            position="flat",
            leverage=leverage,
            shares=reduced_abs,
            price=price,
            reasoning=f"Partial reduce ({cur_abs}→{rem_abs} sh): {reasoning}",
            session=session,
            session_id=session_id,
            nav_after=_snap_nav(),
            cash_after=portfolio["cash"],
            closed_direction=position,
            closed_leverage=leverage,
            realized_pnl=realized_pnl,
            partial=True,
        ))
        return records, realized_total

    # ── Branch 2: Full close, fresh open, or replace (direction/leverage change) ─
    will_reopen = target_shares != 0 and price > 0 and position in ("long", "short")
    if existing_pos is not None:
        closed_direction = existing_pos.get("direction")
        closed_leverage = ex_leverage
        ex_entry = float(existing_pos.get("entryPrice", price) or price)
        ex_notional = float(existing_pos.get("notional", ex_margin))
        ex_dir = 1 if closed_direction == "long" else -1
        realized = ex_dir * ex_notional * ((price / ex_entry) - 1) if ex_entry > 0 else 0.0
        returned_cash = max(0.0, ex_margin + realized)
        realized_pnl = round(returned_cash - ex_margin, 2)
        realized_total += realized_pnl
        portfolio["cash"] += returned_cash
        portfolio.get("positions", {}).pop(ticker, None)

        close_shares = abs(current_shares)
        if close_shares == 0 and ex_entry > 0 and ex_notional > 0:
            raw_s = ex_notional / ex_entry
            close_shares = round(raw_s, 6) if is_fractional else int(raw_s)

        close_reason = (
            f"Closed prior {closed_leverage:g}x {closed_direction} before opening "
            f"{leverage:g}x {position}: {reasoning}"
            if will_reopen
            else reasoning
        )
        records.append(_build_trade_record(
            bot_name=BOT_NAME,
            llm_provider=BOT_LLM_PROVIDER,
            llm_model=BOT_LLM_MODEL,
            ticker=ticker,
            asset_type=asset_type or existing_pos.get("assetType") or "",
            action="sell" if ex_dir == 1 else "buy",
            position="flat",
            leverage=closed_leverage,
            shares=close_shares,
            price=price,
            reasoning=close_reason,
            session=session,
            session_id=session_id,
            nav_after=_snap_nav(),
            cash_after=portfolio["cash"],
            closed_direction=closed_direction,
            closed_leverage=closed_leverage,
            realized_pnl=realized_pnl,
        ))

    if will_reopen:
        new_notional = abs(target_shares) * price
        new_margin = new_notional / leverage
        free_cash = max(0.0, float(portfolio["cash"]))
        if new_margin > free_cash:
            affordable = free_cash * leverage
            target_shares = (
                round(affordable / price, 6) if is_fractional else int(affordable / price)
            ) * (1 if position == "long" else -1)
            new_notional = abs(target_shares) * price
            new_margin = new_notional / leverage

        if target_shares != 0:
            portfolio["cash"] -= new_margin
            portfolio.setdefault("positions", {})[ticker] = {
                "direction": position,
                "shares": target_shares,
                "entryPrice": round(price, 4),
                "leverage": leverage,
                "notional": round(new_notional, 2),
                "marginUsed": round(new_margin, 2),
                "assetType": asset_type or None,
                "openedAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "entryReasoning": (reasoning or "")[:240],
            }
            records.append(_build_trade_record(
                bot_name=BOT_NAME,
                llm_provider=BOT_LLM_PROVIDER,
                llm_model=BOT_LLM_MODEL,
                ticker=ticker,
                asset_type=asset_type,
                action="buy" if position == "long" else "sell",
                position=position,
                leverage=leverage,
                shares=abs(target_shares),
                price=price,
                reasoning=reasoning,
                session=session,
                session_id=session_id,
                nav_after=_snap_nav(),
                cash_after=portfolio["cash"],
            ))

    return records, realized_total


# ── Signal data injection ───────────────────────────────────────────

def _build_signal_context():
    """Read pre-scraped S3 signals and format concisely for LLM prompt injection."""
    signal_context = ""
    fed_data = None
    flow_data = None
    bot_lower = BOT_NAME.lower()
    is_groq = (
        BOT_LLM_PROVIDER in ("groq", "groq_tavily")
        or "qwen" in bot_lower
        or "gptoss" in bot_lower
        or "qwen" in (BOT_LLM_MODEL or "").lower()
    )
    is_qwen = "qwen" in bot_lower or "qwen" in (BOT_LLM_MODEL or "").lower()
    is_conf = "conf" in bot_lower

    if "fed" in bot_lower or is_conf:
        fed_data = read_signal("fed")
        if fed_data:
            signal_context += "\n\n=== FEDERAL RESERVE SIGNAL DATA (Forward Policy & Speeches) ===\n"
            if USE_SPECIALIST_BRIEF and format_fed_brief is not None and fed_data.get("fed_brief"):
                signal_context += format_fed_brief(fed_data["fed_brief"])
            signal_context += f"Date: {fed_data.get('date', 'unknown')}\n"
            if fed_data.get("tavily_summaries"):
                signal_context += "1) Market Pricing Baseline & Balance Sheet (QE/QT):\n"
                for ts in fed_data["tavily_summaries"][:3]:
                    summary = (ts.get("summary") or "")[:(260 if is_groq else 450)]
                    if summary:
                        lbl = ts.get("tag") or ts.get("query", "")
                        signal_context += f"  - [{lbl}] {summary}\n"
                    if not is_groq:
                        for sn in (ts.get("snippets") or [])[:2]:
                            signal_context += f"    * {sn}\n"
            if fed_data.get("speeches"):
                signal_context += "2) Recent Official Fed Speeches:\n"
                for s in fed_data["speeches"][:(5 if is_groq else 8)]:
                    ex = (s.get("excerpt") or "").strip()
                    ex_str = f" | Excerpt: {ex[:(280 if is_groq else 550)]}" if ex else ""
                    signal_context += f"  - {s.get('speaker', '?')}: {s.get('title', '?')} ({s.get('date', '?')}){ex_str}\n"
            if fed_data.get("fomc_headlines"):
                signal_context += "3) FOMC releases: " + "; ".join(fed_data["fomc_headlines"][:(2 if is_groq else 4)]) + "\n"
            if fed_data.get("financialjuice_headlines"):
                signal_context += "4) Live Member Remarks:\n"
                for fj in fed_data["financialjuice_headlines"][:(12 if is_groq else 18)]:
                    signal_context += f"  - {fj}\n"
            if fed_data.get("members_mentioned"):
                signal_context += "Members active: " + ", ".join(fed_data["members_mentioned"]) + "\n"

    if "flow" in bot_lower or is_conf:
        flow_data = read_signal("flow")
        if not flow_data:
            signal_context += (
                "\n\n=== OPTIONS FLOW SIGNAL DATA ===\n"
                "DATA UNAVAILABLE: no flow signal was found for today. Do NOT open new flow-based trades; "
                "only manage existing positions or return [].\n"
            )
        else:
            signal_context += "\n\n=== OPTIONS FLOW SIGNAL DATA (Directional Leads + Hedge/Structure Context) ===\n"
            if USE_SPECIALIST_BRIEF and format_flow_brief is not None and flow_data.get("flow_brief"):
                signal_context += format_flow_brief(flow_data["flow_brief"])
            as_of = flow_data.get("data_as_of_ny") or flow_data.get("scraped_at") or "unknown"
            age_min = _signal_age_minutes(flow_data.get("scraped_at"))
            age_s = f"{age_min} min" if age_min is not None else "unknown"
            signal_context += (
                f"Date: {flow_data.get('session_date') or flow_data.get('date', 'unknown')} | "
                f"As Of: {as_of} | Signal Age: {age_s}\n"
            )
            if age_min is not None and age_min > 30:
                signal_context += (
                    "WARNING: FLOW SIGNAL IS STALE (>30 min old). Treat it as background context only; "
                    "do NOT initiate new positions from stale flow.\n"
                )
            stats = flow_data.get("flow_stats") or {}
            if stats:
                signal_context += (
                    f"Flow Stats: total={stats.get('total_feed_prints', 0)} | single-leg={stats.get('single_leg_prints', 0)} | "
                    f"directional leads={stats.get('directional_leads', 0)} | alarms={stats.get('alarm_count', 0)} | "
                    f"overwrite={stats.get('overwrite_prints', 0)} | hedge/macro={stats.get('hedge_or_macro_prints', 0)} | "
                    f"support={stats.get('support_prints', 0)} | vol-structure={stats.get('vol_structure_prints', 0)} | "
                    f"unclear={stats.get('unclear_prints', 0)}\n"
                )
            cboe_ratios = flow_data.get("market_ratios") or flow_data.get("cboe_market_ratios") or {}
            if cboe_ratios:
                parts = [
                    f"{k.replace('CBOE ', '')}={v}"
                    for k, v in cboe_ratios.items()
                    if any(w in k for w in ("TOTAL", "EQUITY", "INDEX", "VIX", "SPX"))
                ]
                if parts:
                    signal_context += "Market Put/Call Ratios: " + ", ".join(parts) + "\n"
            for label, key in (
                ("Single-Stock Flow (directional gauge)", "single_stock_sentiment"),
                ("Index/Macro ETF Flow (includes hedging)", "index_etf_sentiment"),
            ):
                grp = flow_data.get(key)
                if grp and grp.get("put_call_ratio") is not None:
                    signal_context += (
                        f"{label}: P/C={grp['put_call_ratio']} ({grp.get('overall_direction', 'unknown')}) | "
                        f"Calls=${grp.get('total_call_premium_usd', 0):,} vs Puts=${grp.get('total_put_premium_usd', 0):,}\n"
                    )

            digest = flow_data.get("flow_digest") or []
            if digest:
                signal_context += "Flow Digest (deterministic grouping; hedge/structure caveats matter):\n"
                d_cap = 4 if is_qwen else (5 if (is_conf and is_groq) else (8 if is_groq else 12))
                for dg in digest[:d_cap]:
                    parts = []
                    if dg.get("directional_long_premium_usd"):
                        parts.append(f"DIR_LONG=${dg['directional_long_premium_usd']:,.0f}")
                    if dg.get("directional_short_premium_usd"):
                        parts.append(f"DIR_SHORT=${dg['directional_short_premium_usd']:,.0f}")
                    if dg.get("hedge_or_macro_premium_usd"):
                        parts.append(f"HEDGE/MACRO=${dg['hedge_or_macro_premium_usd']:,.0f}")
                    if dg.get("overwrite_premium_usd"):
                        parts.append(f"OVERWRITE=${dg['overwrite_premium_usd']:,.0f}")
                    if dg.get("support_premium_usd"):
                        parts.append(f"PUT-SELL/SUPPORT=${dg['support_premium_usd']:,.0f}")
                    if dg.get("vol_structure_premium_usd"):
                        parts.append(f"VOL-STRUCT=${dg['vol_structure_premium_usd']:,.0f}")
                    if dg.get("unclear_premium_usd"):
                        parts.append(f"UNCLEAR=${dg['unclear_premium_usd']:,.0f}")
                    if not parts:
                        parts.append(f"TOTAL=${dg.get('total_premium_usd', 0):,.0f}")
                    extras = []
                    if dg.get("structure_guess"):
                        extras.append(f"structure={dg['structure_guess']}")
                    if dg.get("hedge_risk"):
                        extras.append(f"hedge_risk={dg['hedge_risk']}")
                    if dg.get("earnings_near"):
                        extras.append(f"EARNINGS in {dg.get('earnings_days_until')}d")
                    if dg.get("spot_price") is not None:
                        extras.append(f"spot=${dg['spot_price']}")
                    signal_context += f"  - {dg.get('ticker', '?')}: " + " ".join(parts) + " | " + " ".join(extras) + "\n"
                    if not is_qwen:
                        for note in (dg.get("notes") or [])[:(1 if (is_groq or is_conf) else 2)]:
                            signal_context += f"      note: {note}\n"

            all_tf = flow_data.get("ticker_flow") or []
            tf_map = {t.get("ticker"): t for t in all_tf if t.get("ticker")}

            short_dte_env = (os.environ.get("FLOW_DTE_MAX") or "").strip()
            dte_max = int(short_dte_env) if short_dte_env.isdigit() else (7 if "short" in bot_lower else None)

            single_whales = []
            for r in flow_data.get("flow_feed") or []:
                if r.get("exec_type") == "MULTI-LEG" or r.get("multi_leg") == "MULTI-LEG":
                    continue
                usd = r.get("trade_usd") or r.get("largest_trade_usd") or 0
                if usd <= 0:
                    continue
                dte_val = r.get("dte")
                if dte_max is not None and (dte_val is None or dte_val > dte_max):
                    continue
                w_sc, pct_tk, alarm = _bot_row_score(r, tf_map)
                rc = dict(r)
                rc["_w"] = w_sc
                rc["_pct_tk"] = pct_tk
                rc["_alarm"] = alarm
                rc["_category"] = r.get("flow_category") or _fallback_flow_category(r)
                side_conf = (r.get("side_confidence") or "").lower()
                if r.get("side") == "MID" or not r.get("side"):
                    side_conf = "low"
                elif side_conf not in ("high", "medium", "low"):
                    side_conf = "medium"
                rc["_side_conf"] = side_conf
                rc["_is_lead"] = bool(
                    rc["_category"] in ("directional_long", "directional_short")
                    and r.get("side") == "ASK"
                    and side_conf in ("high", "medium")
                )
                single_whales.append(rc)

            single_whales.sort(
                key=lambda r: (r["_w"], r.get("trade_usd") or r.get("largest_trade_usd") or 0),
                reverse=True,
            )
            leads = [r for r in single_whales if r["_is_lead"]]
            excluded_count = len(single_whales) - len(leads)

            strong_tickers = {r.get("ticker") for r in leads if r["_w"] >= 6.0}
            max_per_tk = 2 if len(strong_tickers) >= 6 else 4
            tape_cap = 6 if is_qwen else (10 if (is_conf and is_groq) else (12 if is_groq else 18))

            pool = leads if leads else single_whales[:min(4, tape_cap)]
            tape = []
            seen_tk = {}
            for r in pool:
                tk = r.get("ticker")
                if seen_tk.get(tk, 0) >= max_per_tk:
                    continue
                seen_tk[tk] = seen_tk.get(tk, 0) + 1
                tape.append(r)
                if len(tape) >= tape_cap:
                    break

            # Ticker structure: include tape/digest tickers first so every lead has context.
            tape_tickers = list(dict.fromkeys(r.get("ticker") for r in tape if r.get("ticker")))
            digest_tickers = [dg.get("ticker") for dg in digest if dg.get("ticker")]
            priority = set(tape_tickers + digest_tickers)

            def _fmt_ticker_struct(items):
                out = ""
                for tf in items:
                    extras = []
                    if tf.get("spot_price") is not None:
                        extras.append(f"spot=${tf['spot_price']}")
                    if tf.get("iv30") is not None:
                        chg = tf.get("iv30_change_pct")
                        extras.append(f"IV30={tf['iv30']}%" + (f" ({chg:+.1f}%)" if chg is not None else ""))
                    if tf.get("net_gex_millions") is not None:
                        extras.append(f"GEX=${tf['net_gex_millions']:+.1f}M")
                    if tf.get("call_wall") or tf.get("put_wall"):
                        extras.append(f"Walls(P={tf.get('put_wall')}/C={tf.get('call_wall')})")
                    short_v = tf.get("finra_short_pct")
                    if short_v is not None:
                        extras.append(f"ShortVol={short_v}%")
                    if tf.get("earnings_near"):
                        extras.append(f"EARNINGS in {tf.get('earnings_days_until')}d")
                    extra_str = (" " + " ".join(extras)) if extras else ""
                    out += f"  {tf.get('ticker', '?')} ({tf.get('category', '?')}) P/C={tf.get('ticker_pc_ratio', 0):.2f}{extra_str}\n"
                return out

            if all_tf:
                stock_tf = [t for t in all_tf if t.get("category") == "single_stock"]
                etf_tf = [t for t in all_tf if t.get("category") == "index_etf"]
                s_cap = 5 if is_qwen else (8 if (is_groq or is_conf) else 12)
                e_cap = 2 if is_qwen else (4 if (is_groq or is_conf) else 6)
                tape_stock = [tk for tk in tape_tickers if (tf_map.get(tk) or {}).get("category") != "index_etf"]
                tape_etf = [tk for tk in tape_tickers if (tf_map.get(tk) or {}).get("category") == "index_etf"]
                s_cap = min(6 if is_qwen else 16, max(s_cap, len(tape_stock)))
                e_cap = min(3 if is_qwen else 8, max(e_cap, len(tape_etf)))
                ordered_stock = (
                    [t for t in stock_tf if t.get("ticker") in priority]
                    + [t for t in stock_tf if t.get("ticker") not in priority]
                )[:s_cap]
                ordered_etf = (
                    [t for t in etf_tf if t.get("ticker") in priority]
                    + [t for t in etf_tf if t.get("ticker") not in priority]
                )[:e_cap]
                signal_context += "Top Ticker Structure:\n"
                signal_context += _fmt_ticker_struct(ordered_stock + ordered_etf)

            persist_map = {}
            if (
                "short" not in bot_lower
                and compute_flow_persistence is not None
                and format_persistence_block is not None
            ):
                recent_docs = read_recent_flow_signals(window_days=5, current_doc=flow_data)
                persist_map = compute_flow_persistence(recent_docs, window_days=5)
                p_block = format_persistence_block(persist_map, max_tickers=3 if is_qwen else (5 if is_groq else 8))
                if p_block:
                    signal_context += p_block

            if tape:
                if leads:
                    signal_context += (
                        f"Directional single-leg leads shown: {len(tape)} of {len(leads)} "
                        f"(single-leg total {len(single_whales)}; {excluded_count} overwrite/hedge/support/vol/unclear/low-confidence excluded from ranking).\n"
                    )
                else:
                    signal_context += (
                        "NO CLEAN DIRECTIONAL ASK-SIDE LEADS FOUND. Showing top raw prints only for context — "
                        "DO NOT open new trades from overwrite/hedge/MID/unclear flow.\n"
                    )
                dte_note = f"0-{dte_max}d Short-DTE" if dte_max is not None else "All DTEs — weigh 0-2d gamma/lag risk vs 3-45d swings vs 46d+ positioning"
                header = (
                    "Top Directional Single-Leg Leads"
                    if leads else
                    "Top Raw Prints (NON-DIRECTIONAL FALLBACK — do not chase)"
                )
                signal_context += (
                    f"{header} ({dte_note}; W=0..10 directional score; side is a snapshot estimate, check side_conf):\n"
                )
                for fr in tape:
                    ts = fr.get("time_ny") or fr.get("largest_trade_time_ny") or "-"
                    usd = fr.get("trade_usd") or fr.get("largest_trade_usd") or 0
                    cts = fr.get("trade_contracts") or fr.get("largest_trade_contracts") or 0
                    px = fr.get("trade_price") or fr.get("largest_trade_price") or 0
                    exec_t = fr.get("exec_type") or "BLOCK"
                    side_s = f"[{fr['side']}]" if fr.get("side") else ""
                    side_conf_s = f" side_conf={fr.get('_side_conf')}" if fr.get("_side_conf") else ""
                    tag_s = f"[{fr['det_tag']}]" if fr.get("det_tag") else ""
                    alarm_s = " [ALARM]" if fr.get("_alarm") else ""
                    rank = fr.get("lead_rank") if fr.get("_is_lead") else fr.get("day_rank")
                    rank_s = f"#{rank} " if rank else ""
                    age_s = f" age={fr['age_min']}m" if fr.get("age_min") is not None else ""
                    new_s = " NEW" if fr.get("is_new_this_scrape") else ""
                    itm_s = f", ITM={fr['itm_pct']}%" if fr.get("itm_pct") is not None else ""
                    spot_s = f", spot=${fr['stock_price']}" if fr.get("stock_price") is not None else ""
                    dvol_s = f", dayVol%={fr['pct_of_day_vol']}%" if fr.get("pct_of_day_vol") is not None else ""
                    poi_s = f", print/OI={fr['print_oi_ratio']}x" if fr.get("print_oi_ratio") is not None else ""
                    open_s = f", open_proxy={fr['opening_proxy']}" if fr.get("opening_proxy") else ""
                    struct_s = f", struct={fr['structure_guess']}" if fr.get("structure_guess") else ""
                    hedge_s = f", hedge_risk={fr['hedge_risk']}" if fr.get("hedge_risk") else ""
                    earn_s = (
                        f", EARNINGS in {fr['earnings_days_until']}d"
                        if fr.get("earnings_near") and fr.get("earnings_days_until") is not None else ""
                    )
                    persist_s = ""
                    if persist_map and format_persistence_tag is not None:
                        pinfo = persist_map.get((fr.get("ticker") or "").upper())
                        ptag = format_persistence_tag(pinfo)
                        if ptag:
                            persist_s = f", {ptag}"
                    signal_context += (
                        f"  * {rank_s}W={fr['_w']}/10{alarm_s}{new_s}{age_s} | {ts} | "
                        f"{fr.get('ticker', '?')} {fr.get('type', '?').upper()} ${fr.get('strike', '?')} "
                        f"exp={fr.get('expiry', '?')} ({fr.get('dte', '?')}d{itm_s}{spot_s}) "
                        f"[{exec_t}]{side_s}{side_conf_s}{tag_s}{struct_s}{hedge_s} | trade=${usd:,} ({cts:,}@${px}), "
                        f"tkPrem%={fr['_pct_tk']}%, vol/OI={fr.get('vol_oi_ratio', 0)}x{poi_s}{dvol_s}{open_s}{earn_s}{persist_s}\n"
                    )
            if flow_data.get("tavily_flow_intel"):
                for ti in flow_data["tavily_flow_intel"][:2]:
                    signal_context += f"Flow Intel: {ti.get('summary', '')[:250]}\n"

    # Shared Macro & Volatility Regime context (fresher of flow_data / fed_data)
    if format_macro_context is not None:
        macro_candidates = []
        if flow_data and flow_data.get("macro_context"):
            macro_candidates.append(flow_data["macro_context"])
        if fed_data and fed_data.get("macro_context"):
            macro_candidates.append(fed_data["macro_context"])
        if not macro_candidates and fed_data is None:
            fallback_fed = read_signal("fed")
            if fallback_fed and fallback_fed.get("macro_context"):
                macro_candidates.append(fallback_fed["macro_context"])
        if macro_candidates:
            best_macro = max(macro_candidates, key=lambda mc: mc.get("as_of", ""))
            lead_tickers = []
            if flow_data:
                lead_tickers = list(dict.fromkeys(
                    [d.get("ticker") for d in (flow_data.get("flow_digest") or []) if d.get("ticker")]
                    + [t.get("ticker") for t in (flow_data.get("ticker_flow") or []) if t.get("ticker")]
                ))
            macro_block = format_macro_context(
                best_macro,
                is_groq=is_groq,
                tickers=None if is_qwen else lead_tickers,
            )
            if macro_block:
                signal_context = macro_block + signal_context

    return signal_context


# ── Decision + execution ────────────────────────────────────────────

def ask_llm_for_decision(portfolio_snapshot, session):
    signal_context = _build_signal_context()
    is_groq = BOT_LLM_PROVIDER in ("groq", "groq_tavily") or "qwen" in BOT_NAME.lower() or "gptoss" in BOT_NAME.lower()

    def _build_prompt_text(snap, reason_note=""):
        return f"""{BOT_STRATEGY_PROMPT}
{signal_context}

Use live web search if you need breaking news/filings. You also have `get_trade_history` to inspect closed decisions or full entry theses on demand.{reason_note}

SUPPORTED MARKETS & TICKER FORMATS:
1. US Equities & ETFs: Use standard ticker (e.g. NVDA, AAPL, SPY, QQQ, TSLA, GLD, TLT)
2. Brazilian Equities (B3): Use .SA suffix (e.g. PETR4.SA, VALE3.SA)
3. Cryptocurrencies in USD: Use COIN/USD format (e.g. BTC/USD, ETH/USD)
4. Currencies / Forex: Use YAHOO format (e.g. GBPUSD=X, EURUSD=X)

This is your complete portfolio marked to live prices:
{json.dumps(snap, separators=(',', ':'))}

Trigger: market {session} (a scheduled review)

Choose deliberate portfolio adjustments. Output up to {BOT_MAX_POSITIONS} decisions (max {BOT_MAX_POSITIONS} open positions).
For each: ticker, type ("stock"/"etf"/"crypto"/"forex"/"brazil"), position ("long"/"short"),
cash_amount (margin to allocate; 0 to close), leverage (1.0 to {MAX_LEVERAGE:g}x),
reasoning (format: "Thesis | Key signal | Macro/Trend | Invalidation").

Holding is implicit — omit tickers you want to keep (return [] to hold all current positions unchanged, or remain idle if in cash).
"No new signal" applies ONLY to opening NEW trades — never close an open position just because today is quiet. Close (cash_amount: 0) only if its thesis invalidated, reversed, or reached target/horizon.
One active position per ticker: to add/reduce, output the new total `cash_amount` with the SAME `position` and `leverage`. Changing `position` or `leverage` closes and replaces it.
List closes first.

Respond with ONLY a JSON array. Start with [ and end with ].
Example:
[
  {{"ticker": "SPY", "type": "etf", "position": "long", "cash_amount": 0, "leverage": 1.0, "reasoning": "Exit | Original thesis invalidated | SPY below SMA20 | n/a"}},
  {{"ticker": "NVDA", "type": "stock", "position": "long", "cash_amount": 25000, "leverage": 1.5, "reasoning": "Swing long | ASK_SWEEP W=7.8 21d | Above SMA20, VIX contango | Break below $132 or opposing flow"}}
]
"""

    prompt = _build_prompt_text(portfolio_snapshot)
    has_reasoning = any("entryReasoning" in p for p in (portfolio_snapshot.get("positions") or []))
    # Only strip inline entryReasoning from Turn 1 if Turn 1 is getting tight for Groq's 8k TPM limit (~2,600+ tok)
    if is_groq and has_reasoning and len(prompt) > 10_400:
        compact_snap = dict(portfolio_snapshot)
        compact_snap["positions"] = [
            {k: v for k, v in p.items() if k != "entryReasoning"}
            for p in (portfolio_snapshot.get("positions") or [])
        ]
        prompt = _build_prompt_text(
            compact_snap,
            reason_note="\n(Open position entryReasonings omitted to keep Turn 1 lean; call get_trade_history if needed.)",
        )
        logger.info(f"[{BOT_NAME}] Compacted Turn 1 snapshot (omitted inline entryReasoning, prompt chars={len(prompt)})")

    def _parse_json_decisions(raw):
        md_match = re.search(r"```(?:json)?\s*(\[.*?\]|\{.*?\})\s*```", raw, re.DOTALL | re.IGNORECASE)
        if md_match:
            text_to_parse = md_match.group(1)
        else:
            start_idx = raw.find('[')
            end_idx = raw.rfind(']')
            if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
                text_to_parse = raw[start_idx:end_idx+1]
            else:
                text_to_parse = raw
        data = json.loads(text_to_parse)
        items = data if isinstance(data, list) else [data]
        return [d for d in items if isinstance(d, dict) and ("ticker" in d or "position" in d)]

    text = call_llm(prompt).strip()
    try:
        return _parse_json_decisions(text)
    except json.JSONDecodeError:
        logger.warning(f"[{BOT_NAME}] Prose/invalid JSON returned; attempting 1 JSON-repair call...")
        repair_prompt = (
            "Convert ONLY your final trading decisions from the analysis below into a valid JSON array "
            "starting with [ and ending with ]. If no trades should execute (hold/idle), return []. "
            "Output ONLY the JSON array with no prose.\n\n"
            + text[:2500]
        )
        repaired = call_llm(repair_prompt).strip()
        try:
            return _parse_json_decisions(repaired)
        except json.JSONDecodeError:
            raise ValueError(f"Could not parse JSON from LLM: {text}")


def _has_direction_contradiction(position, reasoning):
    """Return a short reason string if an entry's thesis prefix clearly opposes `position`."""
    pos = (position or "").strip().lower()
    if pos not in ("long", "short"):
        return None
    text = (reasoning or "").strip()
    if not text:
        return None
    first_clause = text.split("|", 1)[0].strip().lower()
    # Skip exit/cover/close phrasing
    if re.search(r"\b(exit|close|cover|flat|invalidat)\b", first_clause):
        return None
    if pos == "long" and re.match(r"^(?:bearish\b|short\b(?![\s-]*(?:squeeze|covering|term|dte)))", first_clause):
        return f"position='long' contradicts thesis prefix '{first_clause[:50]}'"
    if pos == "short" and re.match(r"^(?:bullish\b|long\b(?![\s-]*(?:term|dated)))", first_clause):
        return f"position='short' contradicts thesis prefix '{first_clause[:50]}'"
    return None


def decide_and_trade(session):
    global CURRENT_TAVILY_KEY, _CURRENT_TAVILY_ROLE
    if os.environ.get("TAVILY_API_KEY"):
        CURRENT_TAVILY_KEY = os.environ.get("TAVILY_API_KEY")
        _CURRENT_TAVILY_ROLE = "override"
    elif session == "open":
        CURRENT_TAVILY_KEY = os.environ.get("TAVILY_OPEN_API_KEY")
        _CURRENT_TAVILY_ROLE = "open"
    elif session == "close":
        CURRENT_TAVILY_KEY = os.environ.get("TAVILY_CLOSE_API_KEY")
        _CURRENT_TAVILY_ROLE = "close"
    else:
        CURRENT_TAVILY_KEY = os.environ.get("TAVILY_OPEN_API_KEY") or os.environ.get("TAVILY_CLOSE_API_KEY")
        _CURRENT_TAVILY_ROLE = "open" if os.environ.get("TAVILY_OPEN_API_KEY") else "close"

    # Stagger Groq bots to prevent TPM collisions (solo short-DTE schedule needs no extra sleep)
    if BOT_LLM_PROVIDER in ("groq", "groq_tavily") and "short" not in BOT_NAME.lower():
        if "qwen" in BOT_NAME.lower():
            logger.info(f"[{BOT_NAME}] Staggering Groq start by 15s...")
            time.sleep(15.0)
        elif "gptoss" in BOT_NAME.lower():
            logger.info(f"[{BOT_NAME}] Staggering Groq start by 30s...")
            time.sleep(30.0)

    portfolio = get_portfolio()

    session_id = f"{session}-{datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d')}"
    _ensure_cosmos()
    try:
        _query = 'SELECT VALUE COUNT(1) FROM c WHERE c.botName = @b AND c.sessionId = @sid'
        check = list(_history.query_items(
            query=_query,
            parameters=[{"name": "@b", "value": BOT_NAME}, {"name": "@sid", "value": session_id}],
            partition_key=BOT_NAME,
        ))
        if check and check[0] and check[0] > 0:
            logger.info(f"[{BOT_NAME}] Session {session_id} already handled; skipping.")
            return
    except Exception as e:
        logger.warning(f"[{BOT_NAME}] Idempotency check failed: {e}")

    # Migrate old negative-cash portfolios
    if float(portfolio.get("cash", 0)) < 0:
        total_margin_posted = sum(pos.get("marginUsed", 0) for pos in portfolio.get("positions", {}).values())
        current_total = float(portfolio.get("totalValue", portfolio.get("startingCash", BOT_STARTING_CASH)))
        portfolio["cash"] = max(0.0, current_total - total_margin_posted)

    liquidations = _liquidate_margin_calls(portfolio)
    session_realized_pnl = sum(float(liq.get("realizedPnl", 0.0)) for liq in liquidations)
    if liquidations:
        try:
            liq_snapshot, _ = build_portfolio_snapshot(portfolio)
            liq_nav = liq_snapshot["totalNetLiquidationValue"]
        except Exception:
            liq_nav = float(portfolio.get("totalValue", portfolio.get("cash", 0)))
        for liq in liquidations:
            liq["totalValue"] = round(liq_nav, 2)

    try:
        portfolio_snapshot, _ = build_portfolio_snapshot(portfolio)
    except Exception as e:
        logger.error(f"[{BOT_NAME}] Could not value positions; skipping: {e}")
        return

    try:
        decisions = ask_llm_for_decision(portfolio_snapshot, session)
        logger.info(f"[{BOT_NAME}] Decisions: {decisions}")
    except Exception as e:
        logger.error(f"[{BOT_NAME}] LLM call failed: {e}")
        return

    if not isinstance(decisions, list):
        logger.error(f"[{BOT_NAME}] Model response was not a JSON list")
        return

    try:
        execution_snapshot, exec_quotes = build_portfolio_snapshot(portfolio)
    except Exception as e:
        logger.error(f"[{BOT_NAME}] Could not revalue before execution: {e}")
        return
    portfolio_value = execution_snapshot["totalNetLiquidationValue"]
    nav_cache = {t: float(q.get("c") or 0) for t, q in exec_quotes.items() if q.get("c")}

    trade_records = list(liquidations)
    decisions.sort(key=lambda d: 0 if float(d.get("cash_amount", 0) or 0) == 0 else 1)

    for decision in decisions:
        if not isinstance(decision, dict):
            continue
        if "name" in decision and "ticker" not in decision:
            continue

        position = str(decision.get("position", "")).strip().lower()
        if position not in {"long", "short", "none"}:
            continue
        if position == "none":
            continue

        try:
            asset_type = str(decision.get("type", "") or "").strip().lower()
            ticker = normalise_ticker(decision.get("ticker"), asset_type=asset_type or None)
            quote = get_quote(ticker, asset_type=asset_type or None)
            if float(quote.get("c") or 0) <= 0:
                raise ValueError(f"No usable live price for {ticker}")
        except Exception as e:
            logger.error(f"[{BOT_NAME}] Cannot execute ticker: {e}")
            continue

        try:
            requested_leverage = float(decision.get("leverage", 1.0) or 1.0)
        except (ValueError, TypeError):
            requested_leverage = 1.0
        if requested_leverage > MAX_LEVERAGE:
            logger.warning(
                f"[{BOT_NAME}] Leverage {requested_leverage:g}x for {ticker} exceeds "
                f"MAX_LEVERAGE {MAX_LEVERAGE:g}x; capping to {MAX_LEVERAGE:g}x."
            )
        leverage = max(1.0, min(MAX_LEVERAGE, requested_leverage))

        try:
            cash_amount = float(decision.get("cash_amount", 0.0) or 0.0)
        except (ValueError, TypeError):
            cash_amount = 0.0
        cash_amount = max(0.0, cash_amount)

        reasoning = str(decision.get("reasoning", ""))
        if cash_amount > 0:
            contra = _has_direction_contradiction(position, reasoning)
            if contra:
                logger.warning(f"[{BOT_NAME}] Skipping {ticker}: {contra}")
                continue
        price = float(quote.get("c") or 0)
        nav_cache[ticker] = price

        emitted_records, realized_delta = _execute_ticker_decision(
            portfolio=portfolio,
            ticker=ticker,
            asset_type=asset_type,
            position=position,
            leverage=leverage,
            cash_amount=cash_amount,
            price=price,
            reasoning=reasoning,
            session=session,
            session_id=session_id,
            nav_cache=nav_cache,
            fallback_nav=portfolio_value,
        )
        session_realized_pnl += realized_delta
        trade_records.extend(emitted_records)

    # Cleanup zero-share positions
    for tk in list(portfolio.get("positions", {}).keys()):
        if not portfolio["positions"][tk].get("shares"):
            portfolio["positions"].pop(tk, None)

    # Final NAV
    free_cash = round(float(portfolio.get("cash", 0)), 2)
    total_margin_used = 0.0
    total_unrealized_pnl = 0.0
    for pos_ticker, pos in portfolio.get("positions", {}).items():
        live_px = nav_cache.get(pos_ticker) if nav_cache else None
        if live_px is None or live_px <= 0:
            try:
                live_px = float(get_quote(pos_ticker, asset_type=pos.get("assetType")).get("c") or 0)
            except Exception:
                live_px = 0
        entry = float(pos.get("entryPrice", 0) or 0)
        margin = float(pos.get("marginUsed", 0) or 0)
        notional = float(pos.get("notional", 0) or 0)
        if live_px > 0 and entry > 0:
            pos_dir = 1 if pos.get("direction") == "long" else -1
            unreal = pos_dir * notional * (live_px / entry - 1)
        else:
            live_px = entry
            unreal = 0.0
        pos_equity = margin + unreal
        total_margin_used += margin
        total_unrealized_pnl += unreal
        pos["markPrice"] = round(live_px, 4)
        pos["unrealizedPnl"] = round(unreal, 2)
        pos["unrealizedPct"] = round((unreal / margin) * 100, 2) if margin > 0 else 0.0
        pos["positionEquity"] = round(pos_equity, 2)

    total_value = round(free_cash + total_margin_used + total_unrealized_pnl, 2)

    # PnL tracking
    prev_snapshot = portfolio.get("_prevSnapshot")
    prev_day_snapshot = portfolio.get("_prevDaySnapshot")
    prev_total = float(prev_snapshot.get("totalValue", portfolio.get("startingCash", BOT_STARTING_CASH))) if prev_snapshot else float(portfolio.get("startingCash", BOT_STARTING_CASH))
    session_pnl = round(total_value - prev_total, 2)
    session_pnl_pct = round((session_pnl / prev_total) * 100, 2) if prev_total > 0 else 0.0

    if prev_day_snapshot:
        prev_day_total = float(prev_day_snapshot.get("totalValue", prev_total))
        daily_pnl = round(total_value - prev_day_total, 2)
        daily_pnl_pct = round((daily_pnl / prev_day_total) * 100, 2) if prev_day_total > 0 else 0.0
    else:
        daily_pnl = session_pnl
        daily_pnl_pct = session_pnl_pct

    prev_cumulative = float(prev_snapshot.get("totalRealizedPnlCumulative", 0.0)) if prev_snapshot else 0.0
    total_cumulative_realized = round(prev_cumulative + session_realized_pnl, 2)

    extra_audit = {
        "freeCash": free_cash, "marginUsed": round(total_margin_used, 2),
        "totalUnrealizedPnl": round(total_unrealized_pnl, 2),
        "sessionRealizedPnl": round(session_realized_pnl, 2),
        "totalRealizedPnlCumulative": total_cumulative_realized,
        "sessionPnL": session_pnl, "sessionPnLPct": session_pnl_pct,
        "dailyPnL": daily_pnl, "dailyPnLPct": daily_pnl_pct,
    }

    used_model = _LAST_USED_MODEL or BOT_LLM_MODEL
    portfolio["strategyPrompt"] = BOT_STRATEGY_PROMPT
    portfolio["llmProvider"] = BOT_LLM_PROVIDER
    portfolio["llmModel"] = BOT_LLM_MODEL
    portfolio["usedModel"] = used_model
    portfolio["totalValue"] = total_value
    portfolio.setdefault("startingCash", BOT_STARTING_CASH)

    save_portfolio_snapshot(portfolio, total_value, session_id, extra_audit=extra_audit)

    _ensure_cosmos()
    for record in trade_records:
        _trades.create_item(record)

    # TODO: Add SNS/WebSocket notification for real-time dashboard updates
    # (Azure version uses Web PubSub; AWS equivalent would be API Gateway WebSocket or SNS)

    if trade_records:
        for rec in trade_records:
            logger.info(
                f"[{BOT_NAME}/{BOT_LLM_PROVIDER}/{used_model}] "
                f"{rec['action']} {rec['shares']} {rec['ticker']} @ {rec['price']} -- {rec['reasoning']} "
                f"(Position: {rec['position']} {rec['leverage']}x)"
            )
    else:
        logger.info(f"[{BOT_NAME}/{BOT_LLM_PROVIDER}/{used_model}] Review complete -- no decisions to execute.")

import azure.functions as func
import logging
import os
import json
import datetime
import re
import threading
import time
import requests
from azure.cosmos import CosmosClient
from azure.messaging.webpubsubservice import WebPubSubServiceClient

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)

COSMOS_ENDPOINT = os.environ.get("COSMOS_ENDPOINT")
COSMOS_KEY = os.environ.get("COSMOS_KEY")
WEBPUBSUB_CONNECTION_STRING = os.environ.get("WEBPUBSUB_CONNECTION_STRING")
FINNHUB_API_KEY = os.environ.get("FINNHUB_API_KEY")
FLOW_API_KEY = (os.environ.get("FLOW_API_KEY") or "").strip()

cosmos_client = CosmosClient(COSMOS_ENDPOINT, COSMOS_KEY)
database = cosmos_client.get_database_client("TradingBots")
trades = database.get_container_client("Trades")
history = database.get_container_client("PortfolioHistory")
analyses = database.get_container_client("Analyses")
flow_signals = database.get_container_client("FlowSignals")
# Deliberately exposing only Analyses here. The bots' internal inputs
# stay private.

webpubsub_client = WebPubSubServiceClient.from_connection_string(
    WEBPUBSUB_CONNECTION_STRING, hub="tradingbots"
)

# ── In-memory TTL cache (per warm Azure Function worker) ────────────────────
# Prevents repeated Finnhub / Yahoo / Coinbase / Cosmos DB calls when users
# refresh the dashboard or when multiple bots hold the same ticker.
_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, object]] = {}

_PRICE_TTL_SEC = 60.0
_PRICE_NEG_TTL_SEC = 15.0
_CANDLE_TTL_SEC = 300.0
_LEADERBOARD_TTL_SEC = 60.0
_TRADES_TTL_SEC = 60.0
_HISTORY_TTL_SEC = 120.0
_ANALYSIS_TTL_SEC = 300.0
_OUTCOMES_TTL_SEC = 120.0
_FLOW_TTL_SEC = 60.0


def _cache_get(key: str, ttl_seconds: float):
    now = time.monotonic()
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry and (now - entry[0]) < ttl_seconds:
            return True, entry[1]
    return False, None


def _cache_set(key: str, value) -> None:
    now = time.monotonic()
    with _CACHE_LOCK:
        if len(_CACHE) > 500:
            expired = [k for k, (ts, _) in _CACHE.items() if (now - ts) > 600.0]
            for k in expired:
                _CACHE.pop(k, None)
        _CACHE[key] = (now, value)


def _json_response(
    payload,
    *,
    status_code: int = 200,
    max_age: int = 30,
    swr: int = 60,
    cache_status: str = "MISS",
    extra_headers: dict | None = None,
) -> func.HttpResponse:
    body = payload if isinstance(payload, str) else json.dumps(payload)
    resp = func.HttpResponse(body, mimetype="application/json", status_code=status_code)
    if status_code == 200 and max_age > 0:
        resp.headers["Cache-Control"] = f"public, max-age={max_age}, stale-while-revalidate={swr}"
    else:
        resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Cache"] = cache_status
    if extra_headers:
        for k, v in extra_headers.items():
            resp.headers[k] = v
    return resp


def _is_fresh_requested(req: func.HttpRequest) -> bool:
    return str(req.params.get("fresh") or "").strip().lower() in ("1", "true", "yes")


def fetch_live_price(ticker: str, asset_type: str | None = None) -> float | None:
    """Fetch a live price for a single ticker (with short in-memory TTL cache).

    asset_type is the stored 'assetType' field from the position:
      'stock' | 'etf' | 'brazil' | 'forex' | 'crypto'

    Routing order:
      - Crypto only: Coinbase (never for stocks/ETFs/forex/brazil — prevents
        single-letter tickers like T or S colliding with same-named crypto tokens)
      - Stocks/ETFs: Finnhub → Yahoo Finance
      - Brazil (.SA): Yahoo Finance
      - Forex (=X): Yahoo Finance
    """
    clean = ticker.upper().strip()
    t = str(asset_type or "").strip().lower()
    cache_key = f"price:{clean}:{t}"

    hit, cached = _cache_get(cache_key, _PRICE_TTL_SEC)
    if hit:
        if cached is not None:
            return cached
        # Negative cache uses a shorter TTL so transient blips recover quickly
        neg_hit, _ = _cache_get(cache_key, _PRICE_NEG_TTL_SEC)
        if neg_hit:
            return None

    price = _fetch_live_price_uncached(ticker, clean, t)
    _cache_set(cache_key, price)
    return price


def _fetch_live_price_uncached(ticker: str, clean: str, t: str) -> float | None:

    # Only query Coinbase when we know (or strongly suspect) the asset is crypto.
    # Never do this for stocks/ETFs/forex/brazil — single-letter tickers like
    # 'T' (AT&T), 'S' (SentinelOne), or 'C' (Citigroup) have same-named crypto
    # tokens that Coinbase happily returns at fractions of a cent.
    is_crypto = (
        t == "crypto"
        or "/" in ticker
        or "-USD" in ticker.upper()
        or (t not in ("stock", "etf", "brazil", "forex") and t == "")
    )
    if is_crypto and t not in ("stock", "etf", "brazil", "forex"):
        try:
            base = clean.replace("/USD", "").replace("-USD", "").replace("USD", "")
            r = requests.get(f"https://api.coinbase.com/v2/prices/{base}-USD/spot", timeout=5)
            if r.ok:
                price = float(r.json().get("data", {}).get("amount") or 0)
                if price > 0:
                    return price
        except Exception:
            pass

    # Finnhub for US equities / ETFs
    if t not in ("crypto", "brazil", "forex") and FINNHUB_API_KEY:
        try:
            r = requests.get("https://finnhub.io/api/v1/quote",
                             params={"symbol": clean, "token": FINNHUB_API_KEY}, timeout=5)
            if r.ok:
                price = float(r.json().get("c") or 0)
                if price > 0:
                    return price
        except Exception:
            pass

    # Yahoo Finance for B3, forex, global, and Finnhub fallback
    if t != "crypto":
        try:
            if t == "brazil" and not clean.endswith(".SA"):
                ticker_yf = f"{clean}.SA"
            elif re.fullmatch(r"[A-Z]{4}[0-9]{1,2}", clean) and not clean.endswith(".SA"):
                ticker_yf = f"{clean}.SA"
            else:
                ticker_yf = clean
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            }
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker_yf}",
                             headers=headers, timeout=6)
            if r.ok:
                meta = r.json().get("chart", {}).get("result", [{}])[0].get("meta", {})
                price = float(meta.get("regularMarketPrice") or 0)
                if price > 0:
                    return price
        except Exception:
            pass

    return None


def _latest_portfolio_snapshots() -> list:
    """Return the newest portfolio snapshot for every known bot.

    Current state is just the latest row per bot in the single history
    container -- there is no separate "current portfolio" table to keep in
    sync with the snapshots anymore.
    """
    names_query = "SELECT DISTINCT VALUE c.botName FROM c"
    names = list(history.query_items(query=names_query, enable_cross_partition_query=True))

    snapshots = []
    for name in names:
        query = (
            "SELECT * FROM c WHERE c.botName = @name "
            "ORDER BY c.timestamp DESC OFFSET 0 LIMIT 1"
        )
        params = [{"name": "@name", "value": name}]
        found = list(history.query_items(query=query, parameters=params, partition_key=name))
        if found:
            snapshots.append(found[0])
    return snapshots


@app.route(route="leaderboard", methods=["GET"])
def leaderboard(req: func.HttpRequest) -> func.HttpResponse:
    cache_key = "resp:leaderboard"
    if not _is_fresh_requested(req):
        hit, cached_body = _cache_get(cache_key, _LEADERBOARD_TTL_SEC)
        if hit:
            return _json_response(
                cached_body,
                max_age=30,
                swr=60,
                cache_status="HIT",
                extra_headers={"X-API-Version": "2026-11-12-v3"},
            )

    items = _latest_portfolio_snapshots()
    result = []
    for p in items:
        starting_cash = p.get("startingCash", 100_000)
        raw_cash = p.get("cash", starting_cash)

        # In the new margin model, cash is always >= 0 (it's free, undeployed capital).
        # Support old docs that still have negative cash by clamping.
        free_cash   = max(0.0, raw_cash)
        # Margin used = sum of per-position margins (accurate in new model),
        # or fall back to abs(negative cash) for legacy portfolios.
        positions_data = p.get("positions", {})
        margin_used = sum(pos.get("marginUsed", 0) for pos in positions_data.values()) \
                      if positions_data else abs(min(0.0, raw_cash))

        # Enrich positions with live price and unrealized P&L.
        # NAV contribution per position = marginUsed + unrealizedPnL.
        enriched_positions = {}
        positions_equity = 0.0
        for ticker, pos in positions_data.items():
            # Skip positions that aren't actually open. Require BOTH a non-zero
            # share count AND deployed margin. Using 'and' (old code) allowed
            # stale positions with marginUsed > 0 but shares = 0 to slip through.
            if not pos.get("shares") or not pos.get("marginUsed"):
                continue
            entry_price = pos.get("entryPrice", 0)
            pos_margin  = pos.get("marginUsed", 0)
            notional    = pos.get("notional", 0)
            direction   = 1 if pos.get("direction") == "long" else -1
            asset_type  = pos.get("assetType")
            live_price  = fetch_live_price(ticker, asset_type=asset_type) if entry_price > 0 else None
            # Sanity check: if live quote represents an impossible >85% crash compared to entry
            # on non-crypto assets (often ticker collision or bad quote feed), reject it and fall back
            # to the snapshot markPrice.
            is_crypto_asset = str(asset_type or "").lower() == "crypto" or "/" in ticker
            if live_price and entry_price > 0:
                if not is_crypto_asset and (live_price / entry_price < 0.15 or live_price <= 0):
                    live_price = None

            if live_price and entry_price > 0:
                unreal_pnl = direction * notional * (live_price / entry_price - 1)
                unreal_pct = (unreal_pnl / pos_margin) * 100 if pos_margin > 0 else 0.0
                positions_equity += pos_margin + unreal_pnl
            else:
                live_price = pos.get("markPrice")
                unreal_pnl = pos.get("unrealizedPnl")
                unreal_pct = pos.get("unrealizedPct")
                positions_equity += pos_margin + (unreal_pnl if unreal_pnl is not None else 0.0)
            enriched_positions[ticker] = {
                **pos,
                "currentPrice":  round(live_price, 4) if live_price is not None else None,
                "unrealizedPnl": round(unreal_pnl, 2) if unreal_pnl is not None else None,
                "unrealizedPct": round(unreal_pct, 2) if unreal_pct is not None else None,
            }

        # Live NAV = free cash + equity locked in positions
        live_total_value = free_cash + positions_equity

        result.append({
            "botName":                    p["botName"],
            "cash":                       raw_cash,
            "availableMargin":            free_cash,
            "marginUsed":                 round(margin_used, 2),
            "positions":                  enriched_positions,
            "totalValue":                 round(live_total_value, 2),
            "startingCash":               starting_cash,
            "strategyPrompt":             p.get("strategyPrompt", ""),
            "llmProvider":                p.get("llmProvider", "unknown"),
            "llmModel":                   p.get("llmModel", "unknown"),
            "dailyPnL":                   p.get("dailyPnL"),
            "dailyPnLPct":                p.get("dailyPnLPct"),
            "sessionPnL":                 p.get("sessionPnL"),
            "sessionPnLPct":              p.get("sessionPnLPct"),
            "totalRealizedPnlCumulative": p.get("totalRealizedPnlCumulative"),
            "api_version":                "2026-11-12-v3",
        })
    body = json.dumps(result)
    _cache_set(cache_key, body)
    return _json_response(
        body,
        max_age=30,
        swr=60,
        cache_status="MISS",
        extra_headers={"X-API-Version": "2026-11-12-v3"},
    )


@app.route(route="trades", methods=["GET"])
def recent_trades(req: func.HttpRequest) -> func.HttpResponse:
    bot = req.params.get("bot")
    try:
        limit = min(max(1, int(req.params.get("limit", 250))), 500)
    except (ValueError, TypeError):
        limit = 250

    cache_key = f"resp:trades:{bot or 'all'}:{limit}"
    if not _is_fresh_requested(req):
        hit, cached_body = _cache_get(cache_key, _TRADES_TTL_SEC)
        if hit:
            return _json_response(cached_body, max_age=30, swr=60, cache_status="HIT")

    if bot:
        query = f"SELECT * FROM c WHERE c.botName = @bot ORDER BY c.timestamp DESC OFFSET 0 LIMIT {limit}"
        params = [{"name": "@bot", "value": bot}]
    else:
        query = f"SELECT * FROM c ORDER BY c.timestamp DESC OFFSET 0 LIMIT {limit}"
        params = []
    items = list(trades.query_items(query=query, parameters=params, enable_cross_partition_query=True))
    body = json.dumps(items)
    _cache_set(cache_key, body)
    return _json_response(body, max_age=30, swr=60, cache_status="MISS")


@app.route(route="portfolio-history", methods=["GET"])
def portfolio_history(req: func.HttpRequest) -> func.HttpResponse:
    # Returns every bot's history in one call, grouped by bot name, so the
    # frontend can plot them as separate lines on one comparison chart.
    cache_key = "resp:portfolio_history"
    if not _is_fresh_requested(req):
        hit, cached_body = _cache_get(cache_key, _HISTORY_TTL_SEC)
        if hit:
            return _json_response(cached_body, max_age=60, swr=120, cache_status="HIT")

    query = "SELECT c.botName, c.totalValue, c.timestamp FROM c ORDER BY c.timestamp ASC"
    items = list(history.query_items(query=query, enable_cross_partition_query=True))

    grouped: dict = {}
    for item in items:
        grouped.setdefault(item["botName"], []).append({
            "timestamp": item["timestamp"],
            "totalValue": item["totalValue"],
        })
    body = json.dumps(grouped)
    _cache_set(cache_key, body)
    return _json_response(body, max_age=60, swr=120, cache_status="MISS")


@app.route(route="analysis", methods=["GET"])
def analysis(req: func.HttpRequest) -> func.HttpResponse:
    date_param = req.params.get("date") or datetime.date.today().isoformat()
    cache_key = f"resp:analysis:{date_param}"
    if not _is_fresh_requested(req):
        hit, cached_body = _cache_get(cache_key, _ANALYSIS_TTL_SEC)
        if hit:
            return _json_response(cached_body, max_age=120, swr=300, cache_status="HIT")

    try:
        # Query by reportDate to get all models for this date
        query = "SELECT * FROM c WHERE c.reportDate = @date"
        params = [{"name": "@date", "value": date_param}]
        items = list(analyses.query_items(query=query, parameters=params, enable_cross_partition_query=True))

        if not items:
            return _json_response(
                {"reportDate": date_param, "overview": "", "ideas": [], "notFound": True},
                status_code=404,
                max_age=0,
                cache_status="MISS",
            )

        # Group them into a dictionary by provider
        result = {}
        for item in items:
            provider = item.get("provider") or item.get("model", "unknown")
            result[provider] = item

        body = json.dumps(result)
        _cache_set(cache_key, body)
        return _json_response(body, max_age=120, swr=300, cache_status="MISS")
    except Exception as e:
        logging.error(f"Error reading analysis for {date_param}: {e}")
        return _json_response(
            {"reportDate": date_param, "overview": "", "ideas": [], "notFound": True},
            status_code=404,
            max_age=0,
            cache_status="MISS",
        )


@app.route(route="analysis/dates", methods=["GET"])
def analysis_dates(req: func.HttpRequest) -> func.HttpResponse:
    cache_key = "resp:analysis_dates"
    if not _is_fresh_requested(req):
        hit, cached_body = _cache_get(cache_key, _ANALYSIS_TTL_SEC)
        if hit:
            return _json_response(cached_body, max_age=120, swr=300, cache_status="HIT")

    query = "SELECT DISTINCT VALUE c.reportDate FROM c ORDER BY c.reportDate DESC"
    dates = list(analyses.query_items(query=query, enable_cross_partition_query=True))
    body = json.dumps(dates)
    _cache_set(cache_key, body)
    return _json_response(body, max_age=120, swr=300, cache_status="MISS")


@app.route(route="analysis/outcomes", methods=["GET"])
def analysis_outcomes(req: func.HttpRequest) -> func.HttpResponse:
    """Return post-publication price movement for every valid ticker in a report.

    Price history is deliberately fetched at read time. That means a report's
    original thesis remains immutable while its scorecard keeps improving as
    more sessions pass, without a second scheduled write pipeline.
    """
    date_param = req.params.get("date") or datetime.date.today().isoformat()
    cache_key = f"resp:outcomes:{date_param}"
    if not _is_fresh_requested(req):
        hit, cached_body = _cache_get(cache_key, _OUTCOMES_TTL_SEC)
        if hit:
            return _json_response(cached_body, max_age=60, swr=120, cache_status="HIT")

    try:
        query = "SELECT * FROM c WHERE c.reportDate = @date"
        params = [{"name": "@date", "value": date_param}]
        items = list(analyses.query_items(query=query, parameters=params, enable_cross_partition_query=True))

        if not items:
            return _json_response([], status_code=404, max_age=0, cache_status="MISS")
    except Exception:
        return _json_response([], status_code=404, max_age=0, cache_status="MISS")

    outcomes = []
    seen_tickers = set()
    for report in items:
        for idea in report.get("ideas", []):
            ticker = str(idea.get("ticker_or_asset", "")).upper().strip()
            if ticker in seen_tickers:
                continue
            seen_tickers.add(ticker)
            if not re.fullmatch(r"[A-Z0-9]{1,6}(?:\.[A-Z0-9]+)?", ticker):
                outcomes.append({"ticker_or_asset": ticker, "history": []})
                continue
            outcomes.append(build_outcome(ticker, date_param, idea.get("price_at_analysis")))
    body = json.dumps(outcomes)
    _cache_set(cache_key, body)
    return _json_response(body, max_age=60, swr=120, cache_status="MISS")


def fetch_candle_history(ticker: str, start: datetime.datetime, end: datetime.datetime) -> list:
    """Return [{date, price}] candle history (with 5-minute in-memory TTL cache)."""
    cache_key = f"candles:{ticker.upper().strip()}:{start.date().isoformat()}:{end.date().isoformat()}"
    hit, cached = _cache_get(cache_key, _CANDLE_TTL_SEC)
    if hit:
        return cached
    result = _fetch_candle_history_uncached(ticker, start, end)
    if result:
        _cache_set(cache_key, result)
    return result


def _fetch_candle_history_uncached(ticker: str, start: datetime.datetime, end: datetime.datetime) -> list:
    """Return [{date, price}] candle history. Tries Finnhub first, then Yahoo
    Finance, then Coinbase/Binance for crypto pairs — so assets that aren't on
    Finnhub (crypto, B3, forex, many global listings) still get chart history.
    """
    result = []

    # 1. Finnhub candles (US / most listed equities)
    try:
        response = requests.get("https://finnhub.io/api/v1/stock/candle", params={
            "symbol": ticker,
            "resolution": "60",
            "from": int(start.timestamp()),
            "to": int(end.timestamp()),
            "token": FINNHUB_API_KEY,
        }, timeout=8)
        candle = response.json()
        if response.ok and candle.get("s") == "ok" and candle.get("c"):
            result = [
                {"date": datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M"), "price": close}
                for ts, close in zip(candle.get("t", []), candle.get("c", []))
            ]
            if result:
                return result
    except requests.RequestException:
        pass

    # 2. Crypto pairs via Coinbase spot candles, then Binance klines
    is_crypto = "/" in ticker or "-USD" in ticker or ticker.endswith("USD")
    if is_crypto:
        base = ticker.split("/")[0].split("-")[0]
        try:
            # Coinbase candlestick endpoint (granularity=86400 = 1 day)
            url = f"https://api.exchange.coinbase.com/products/{base}-USD/candles?granularity=86400"
            r = requests.get(url, timeout=8)
            if r.ok:
                candles = r.json()
                if isinstance(candles, list) and candles:
                    result = [
                        {"date": datetime.datetime.fromtimestamp(int(c[0]), datetime.timezone.utc).date().isoformat(),
                         "price": float(c[4])}
                        for c in candles
                    ]
                    result.sort(key=lambda p: p["date"])
                    start_date = start.date().isoformat()
                    result = [p for p in result if p["date"] >= start_date]
                    if result:
                        return result
        except requests.RequestException:
            pass
        try:
            url = f"https://api.binance.com/api/v3/klines?symbol={base}USDT&interval=1d&startTime={int(start.timestamp()*1000)}&endTime={int(end.timestamp()*1000)}&limit=500"
            r = requests.get(url, timeout=8)
            if r.ok:
                klines = r.json()
                if isinstance(klines, list) and klines:
                    result = [
                        {"date": datetime.datetime.fromtimestamp(int(k[0]) / 1000, datetime.timezone.utc).date().isoformat(),
                         "price": float(k[4])}
                        for k in klines
                    ]
                    result.sort(key=lambda p: p["date"])
                    if result:
                        return result
        except requests.RequestException:
            pass

    # 3. Yahoo Finance chart endpoint (B3 .SA, forex =X, global, and most US)
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        if r.ok:
            data = r.json()
            chart_result = (data.get("chart") or {}).get("result") or []
            if chart_result:
                ts_list = chart_result[0].get("timestamp", [])
                close_list = (chart_result[0].get("indicators") or {}).get("quote", [{}])[0].get("close", [])
                if ts_list and close_list:
                    filtered = [
                        (ts, close)
                        for ts, close in zip(ts_list, close_list)
                        if close is not None and ts >= int(start.timestamp())
                    ]
                    result = [
                        {"date": datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M"), "price": close}
                        for ts, close in filtered
                    ]
                    if result:
                        return result
    except requests.RequestException:
        pass

    return result


def build_outcome(ticker: str, report_date: str, entry_price) -> dict:
    start = datetime.datetime.fromisoformat(report_date).replace(tzinfo=datetime.timezone.utc)
    end = datetime.datetime.now(datetime.timezone.utc)

    price_history = fetch_candle_history(ticker, start, end)

    baseline = float(entry_price) if entry_price else (price_history[0]["price"] if price_history else None)
    current = price_history[-1]["price"] if price_history else None

    # Candle data may not include the in-progress current session, so try to add a
    # fresh quote as the final point when it differs from the last close.
    try:
        live_price = fetch_live_price(ticker)
        if live_price:
            current = live_price
            now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M")
            if not price_history or price_history[-1]["date"] != now_str:
                price_history.append({"date": now_str, "price": current})
    except Exception:
        pass

    return {
        "ticker_or_asset": ticker,
        "initialPrice": baseline,
        "currentPrice": current,
        "returnPct": ((current / baseline) - 1) * 100 if baseline and current else None,
        "history": price_history,
        "asOf": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


def _check_flow_auth(req: func.HttpRequest) -> func.HttpResponse | None:
    if not FLOW_API_KEY:
        return None
    supplied = (req.params.get("key") or req.headers.get("X-Flow-Key") or "").strip()
    if supplied != FLOW_API_KEY:
        return _json_response({"error": "Unauthorized"}, status_code=401, max_age=0, cache_status="BYPASS")
    return None


def _sanitize_flow_doc(doc: dict) -> dict:
    """Strip internal data-provider names before returning /api/flow to clients."""
    clean = dict(doc)
    clean.pop("ai_print_tags", None)
    ratios = clean.pop("cboe_market_ratios", None)
    if ratios is not None:
        clean["market_ratios"] = {
            ("VIX PUT/CALL RATIO" if "VIX" in k else k.replace("CBOE ", "")): v
            for k, v in ratios.items()
        }
    scraped = clean.pop("cboe_scraped_at", None)
    if scraped is not None:
        clean["ratios_updated_at"] = scraped

    # Rename/strip provider-specific keys on ticker_flow & flow_feed
    cleaned_tickers = []
    for tf in clean.get("ticker_flow") or []:
        t = dict(tf)
        t.pop("source", None)
        t.pop("finra_short_date", None)
        short_pct = t.pop("finra_short_pct", None)
        if short_pct is not None:
            t["short_vol_pct"] = short_pct
        t["volume_spikes"] = [
            {k: v for k, v in vs.items() if k not in ("source", "side_source")}
            for vs in (t.get("volume_spikes") or [])
        ]
        cleaned_tickers.append(t)
    clean["ticker_flow"] = cleaned_tickers

    clean["flow_feed"] = [
        {k: v for k, v in row.items() if k not in ("source", "side_source")}
        for row in (clean.get("flow_feed") or [])
    ]
    return clean


@app.route(route="flow", methods=["GET"])
def flow_latest_or_date(req: func.HttpRequest) -> func.HttpResponse:
    auth_err = _check_flow_auth(req)
    if auth_err is not None:
        return auth_err

    date_param = (req.params.get("date") or "").strip()
    cache_key = f"resp:flow:{date_param or 'latest'}"
    if not _is_fresh_requested(req):
        hit, cached_body = _cache_get(cache_key, _FLOW_TTL_SEC)
        if hit:
            return _json_response(cached_body, max_age=30, swr=60, cache_status="HIT")

    try:
        if date_param:
            query = "SELECT * FROM c WHERE c.date = @date"
            params = [{"name": "@date", "value": date_param}]
            items = list(flow_signals.query_items(query=query, parameters=params, partition_key=date_param))
        else:
            query = "SELECT TOP 1 * FROM c ORDER BY c.date DESC"
            items = list(flow_signals.query_items(query=query, enable_cross_partition_query=True))

        if not items:
            return _json_response({"notFound": True, "flow_feed": [], "ticker_flow": []}, status_code=404, max_age=0, cache_status="MISS")

        body = json.dumps(_sanitize_flow_doc(items[0]))
        _cache_set(cache_key, body)
        return _json_response(body, max_age=30, swr=60, cache_status="MISS")
    except Exception as e:
        logging.error(f"Error reading flow signals ({date_param or 'latest'}): {e}")
        return _json_response({"notFound": True, "flow_feed": [], "ticker_flow": []}, status_code=404, max_age=0, cache_status="MISS")


@app.route(route="flow/dates", methods=["GET"])
def flow_dates(req: func.HttpRequest) -> func.HttpResponse:
    auth_err = _check_flow_auth(req)
    if auth_err is not None:
        return auth_err

    cache_key = "resp:flow_dates"
    if not _is_fresh_requested(req):
        hit, cached_body = _cache_get(cache_key, _FLOW_TTL_SEC)
        if hit:
            return _json_response(cached_body, max_age=30, swr=60, cache_status="HIT")

    try:
        query = "SELECT DISTINCT VALUE c.date FROM c ORDER BY c.date DESC"
        dates = list(flow_signals.query_items(query=query, enable_cross_partition_query=True))
        body = json.dumps(dates)
        _cache_set(cache_key, body)
        return _json_response(body, max_age=30, swr=60, cache_status="MISS")
    except Exception as e:
        logging.error(f"Error reading flow dates: {e}")
        return _json_response([], max_age=0, cache_status="MISS")


@app.route(route="negotiate", methods=["GET"])
def negotiate(req: func.HttpRequest) -> func.HttpResponse:
    token = webpubsub_client.get_client_access_token()
    return func.HttpResponse(json.dumps({"url": token["url"]}), mimetype="application/json")

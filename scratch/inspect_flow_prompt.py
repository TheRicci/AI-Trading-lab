import json, re, subprocess, datetime
from azure.cosmos import CosmosClient

# 1. Fetch today's flow_signals JSON from S3
raw_flow = subprocess.check_output(
    ["aws", "s3", "cp", "s3://trading-bots-signals-2ed3gq/flow_signals/2026-12-04.json", "-"],
    text=True,
)
flow_data = json.loads(raw_flow)

print("=== 1. S3 flow_signals/2026-12-04.json metadata & top-level keys ===")
print("keys:", list(flow_data.keys()))
print("date:", flow_data.get("date"))
print("scraped_at:", flow_data.get("scraped_at"))
print("aggregate_put_call_ratio:", flow_data.get("aggregate_put_call_ratio"))
print("source_counts:", flow_data.get("source_counts"))
print("market_sentiment:", flow_data.get("market_sentiment"))
print("cboe_market_ratios:", flow_data.get("cboe_market_ratios"))
print("ticker_flow count:", len(flow_data.get("ticker_flow", [])))
print("ticker_flow order:", [t.get("ticker") for t in flow_data.get("ticker_flow", [])])

# 2. Check flow-scraper CloudWatch runs today
start_ms = int(datetime.datetime(2026, 12, 4, 10, 0, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)
logs_out = subprocess.check_output(
    ["aws", "logs", "filter-log-events", "--log-group-name", "/aws/lambda/flow-scraper-2ed3gq", "--start-time", str(start_ms), "--region", "us-east-1", "--output", "json"],
    text=True,
)
print("\n=== 2. flow-scraper runs today (2026-12-04) ===")
for ev in json.loads(logs_out).get("events", []):
    msg = ev.get("message", "").strip()
    if "Flow signal written" in msg or "REPORT" in msg or "ERROR" in msg or "WARNING" in msg:
        ts = datetime.datetime.fromtimestamp(ev["timestamp"] / 1000, datetime.timezone.utc).strftime("%H:%M:%S")
        print(f"  [{ts}] {msg[:200]}")

# 3. Fetch flow_gemini & flow_qwen latest Cosmos snapshots + strategy prompts
tfvars = open("terraform-aws/terraform.tfvars", encoding="utf-8").read()
cosmos_endpoint = re.search(r'cosmos_endpoint\s*=\s*"([^"]+)"', tfvars).group(1)
cosmos_key = re.search(r'cosmos_key\s*=\s*"([^"]+)"', tfvars).group(1)
client = CosmosClient(cosmos_endpoint, cosmos_key)
db = client.get_database_client("TradingBots")
history = db.get_container_client("PortfolioHistory")

for bot in ("flow_gemini", "flow_qwen"):
    q = "SELECT TOP 1 c.cash, c.totalValue, c.positions, c.strategyPrompt, c.llmModel FROM c WHERE c.botName = @b ORDER BY c.timestamp DESC"
    rows = list(history.query_items(query=q, parameters=[{"name": "@b", "value": bot}], partition_key=bot))
    if rows:
        r = rows[0]
        print(f"\n=== 3. {bot} Portfolio Snapshot ===")
        print(json.dumps({"cash": r.get("cash"), "totalValue": r.get("totalValue"), "positions": r.get("positions")}, indent=2))

# 4. Format the exact _build_signal_context() output for both flow_gemini (full) and flow_qwen (compact)
def format_flow_context(flow_data, is_qwen=False):
    signal_context = "\n\n=== OPTIONS FLOW SIGNAL DATA (pre-scraped) ===\n"
    signal_context += f"Date: {flow_data.get('date', 'unknown')}\n"
    signal_context += f"Aggregate Put/Call Ratio: {flow_data.get('aggregate_put_call_ratio', 'N/A')}\n"
    cboe_ratios = flow_data.get("cboe_market_ratios") or {}
    if cboe_ratios:
        parts = [f"{k}={v}" for k, v in cboe_ratios.items() if any(w in k for w in ("TOTAL", "EQUITY", "INDEX", "ETP", "VIX", "SPX"))]
        if parts:
            signal_context += "CBOE Market Ratios: " + ", ".join(parts) + "\n"
    sentiment = flow_data.get("market_sentiment", {})
    if sentiment:
        signal_context += f"Market Direction: {sentiment.get('overall_direction', 'unknown')}\n"
        signal_context += (
            f"Total Call Vol: {sentiment.get('total_call_volume', 0):,} "
            f"(${sentiment.get('total_call_premium_usd', 0):,}) | "
            f"Total Put Vol: {sentiment.get('total_put_volume', 0):,} "
            f"(${sentiment.get('total_put_premium_usd', 0):,})\n"
        )
    if flow_data.get("ticker_flow"):
        signal_context += "Notable ticker flow (sorted by unusual dollar premium):\n"
        for tf in flow_data["ticker_flow"][:(10 if is_qwen else 20)]:
            extras = []
            if tf.get("spot_price") is not None:
                extras.append(f"spot=${tf['spot_price']}")
            if tf.get("iv30") is not None:
                chg = tf.get("iv30_change_pct")
                extras.append(f"IV30={tf['iv30']}%" + (f" ({chg:+.1f}%)" if chg is not None else ""))
            if tf.get("net_gex_millions") is not None:
                extras.append(f"NetGEX=${tf['net_gex_millions']:+.1f}M")
            if tf.get("call_wall") or tf.get("put_wall"):
                extras.append(f"Walls(P={tf.get('put_wall')}/C={tf.get('call_wall')})")
            if tf.get("finra_short_pct") is not None:
                extras.append(f"FINRA_Short={tf['finra_short_pct']}%")
            extra_str = (" | " + ", ".join(extras)) if extras else ""
            signal_context += (
                f"  - {tf.get('ticker', '?')}: Calls={tf.get('total_call_volume', 0):,} (${tf.get('call_premium_usd', 0):,}), "
                f"Puts={tf.get('total_put_volume', 0):,} (${tf.get('put_premium_usd', 0):,}), "
                f"P/C={tf.get('ticker_pc_ratio', 0):.2f}{extra_str}\n"
            )
            for vs in tf.get("volume_spikes", [])[:(1 if is_qwen else 2)]:
                notional_str = f" (~${vs['notional_usd']:,})" if vs.get("notional_usd") else ""
                signal_context += (
                    f"    SPIKE: {vs.get('type', '?')} ${vs.get('strike', '?')} "
                    f"exp={vs.get('expiry', '?')} vol={vs.get('volume', 0):,} "
                    f"vs OI={vs.get('open_interest', 0):,} "
                    f"({vs.get('vol_oi_ratio', 0):.1f}x){notional_str}\n"
                )
    return signal_context

print("\n=== 4. Exact Signal Block Seen by flow_gemini (all 20 tickers, 2 spikes) ===")
print(format_flow_context(flow_data, is_qwen=False))

print("\n=== 5. Exact Signal Block Seen by flow_qwen (10 tickers, 1 spike) ===")
print(format_flow_context(flow_data, is_qwen=True))

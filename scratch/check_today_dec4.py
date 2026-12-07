import json, re, subprocess, datetime
from azure.cosmos import CosmosClient

AWS_BOTS = [
    "fed_gemini", "fed_gptoss",
    "flow_gemini", "flow_qwen",
    "conf_gemini", "conf_gptoss", "conf_qwen",
]
AZURE_BOTS = [
    "open_gemini", "open_gptoss", "open_qwen",
    "close_gemini", "close_gptoss", "close_qwen",
]

tfvars = open("terraform-aws/terraform.tfvars", encoding="utf-8").read()
cosmos_endpoint = re.search(r'cosmos_endpoint\s*=\s*"([^"]+)"', tfvars).group(1)
cosmos_key = re.search(r'cosmos_key\s*=\s*"([^"]+)"', tfvars).group(1)
client = CosmosClient(cosmos_endpoint, cosmos_key)
db = client.get_database_client("TradingBots")
history = db.get_container_client("PortfolioHistory")

print("=== 1. Cosmos DB Today (2026-12-04) — All 13 Bots ===")
for group, bots in [("AWS", AWS_BOTS), ("Azure", AZURE_BOTS)]:
    print(f"\n[{group}]")
    for bot in bots:
        q = "SELECT TOP 3 c.timestamp, c.sessionId, c.totalValue FROM c WHERE c.botName = @b ORDER BY c.timestamp DESC"
        rows = list(history.query_items(query=q, parameters=[{"name": "@b", "value": bot}], partition_key=bot))
        today_rows = [(r["sessionId"], r["timestamp"], r["totalValue"]) for r in rows if "2026-12-04" in r.get("timestamp", "")]
        latest = (rows[0]["sessionId"], rows[0]["timestamp"]) if rows else "NONE"
        print(f"  {bot:13s} | today={today_rows if today_rows else 'MISSING'} | latest={latest}")

print("\n=== 2. AWS CloudWatch Logs Today (since 2026-12-04 14:00 UTC) ===")
start_ms = int(datetime.datetime(2026, 12, 4, 14, 0, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)
KEYWORDS = (
    "Lambda invoked", "WARNING", "ERROR", "429", "503", "413",
    "Quota", "Decisions:", "Review complete", "Position:",
    "REPORT", "timeout", "failed", "Exception"
)

for bot in AWS_BOTS:
    lg = f"/aws/lambda/bot-{bot.replace('_', '-')}-2ed3gq"
    print(f"\n--- {bot} ---")
    out = subprocess.check_output(
        ["aws", "logs", "filter-log-events", "--log-group-name", lg, "--start-time", str(start_ms), "--region", "us-east-1", "--output", "json"],
        text=True,
    )
    events = json.loads(out).get("events", [])
    if not events:
        print("  (no events)")
        continue
    for ev in events:
        msg = ev.get("message", "").strip()
        if any(k in msg for k in KEYWORDS):
            ts = datetime.datetime.fromtimestamp(ev["timestamp"] / 1000, datetime.timezone.utc).strftime("%H:%M:%S")
            print(f"  [{ts}] {msg[:220]}")

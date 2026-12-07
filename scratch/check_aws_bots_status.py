import json, re, subprocess, datetime
from azure.cosmos import CosmosClient

BOTS = [
    "fed_gemini",
    "fed_gptoss",
    "flow_gemini",
    "flow_qwen",
    "conf_gemini",
    "conf_gptoss",
    "conf_qwen",
]

# Start from 2026-12-02T18:00:00Z
start_dt = datetime.datetime(2026, 12, 2, 18, 0, 0, tzinfo=datetime.timezone.utc)
start_ms = int(start_dt.timestamp() * 1000)

print("=== 1. Cosmos DB Latest PortfolioHistory (all 7 AWS bots) ===")
tfvars = open("terraform-aws/terraform.tfvars", encoding="utf-8").read()
cosmos_endpoint = re.search(r'cosmos_endpoint\s*=\s*"([^"]+)"', tfvars).group(1)
cosmos_key = re.search(r'cosmos_key\s*=\s*"([^"]+)"', tfvars).group(1)
client = CosmosClient(cosmos_endpoint, cosmos_key)
db = client.get_database_client("TradingBots")
history = db.get_container_client("PortfolioHistory")

for bot in BOTS:
    q = "SELECT TOP 3 c.timestamp, c.sessionId, c.totalValue FROM c WHERE c.botName = @b ORDER BY c.timestamp DESC"
    rows = list(history.query_items(query=q, parameters=[{"name": "@b", "value": bot}], partition_key=bot))
    print(f"  {bot:12s} -> {[(r['sessionId'], r['timestamp'], r['totalValue']) for r in rows]}")

print("\n=== 2. CloudWatch Logs (since 2026-12-02 18:00 UTC) ===")
KEYWORDS = (
    "Lambda invoked", "Staggering", "WARNING", "ERROR", "429", "503",
    "Quota", "falling back", "Decisions:", "Review complete", "Position:",
    "REPORT", "timeout", "Task timed out", "failed", "Exception", "Traceback"
)

for bot in BOTS:
    lg = f"/aws/lambda/bot-{bot.replace('_', '-')}-2ed3gq"
    print(f"\n--- {bot} ({lg}) ---")
    try:
        out = subprocess.check_output(
            [
                "aws", "logs", "filter-log-events",
                "--log-group-name", lg,
                "--start-time", str(start_ms),
                "--region", "us-east-1",
                "--output", "json",
            ],
            text=True,
            stderr=subprocess.STDOUT,
        )
        events = json.loads(out).get("events", [])
        if not events:
            print("  (no log events found)")
            continue
        for ev in events:
            msg = ev.get("message", "").strip()
            if any(k in msg for k in KEYWORDS):
                ts = datetime.datetime.fromtimestamp(ev["timestamp"] / 1000, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                print(f"  [{ts}] {msg[:240]}")
    except subprocess.CalledProcessError as e:
        print(f"  ERROR fetching logs: {e.output[:200]}")

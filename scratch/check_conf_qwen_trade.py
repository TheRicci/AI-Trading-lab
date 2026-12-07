import json, subprocess

try:
    import re
    from azure.cosmos import CosmosClient
    tfvars = open("terraform-aws/terraform.tfvars", encoding="utf-8").read()
    cosmos_endpoint = re.search(r'cosmos_endpoint\s*=\s*"([^"]+)"', tfvars).group(1)
    cosmos_key = re.search(r'cosmos_key\s*=\s*"([^"]+)"', tfvars).group(1)
    client = CosmosClient(cosmos_endpoint, cosmos_key)
    db = client.get_database_client("TradingBots")
    trades = db.get_container_client("Trades")
    print("=== Recent conf_qwen Trades ===")
    q = "SELECT TOP 10 c.timestamp, c.sessionId, c.ticker, c.action, c.position, c.leverage, c.price, c.reasoning FROM c WHERE c.botName = 'conf_qwen' ORDER BY c.timestamp DESC"
    for item in trades.query_items(query=q, enable_cross_partition_query=True):
        print(json.dumps(item, indent=2))
except Exception as e:
    print("Cosmos skipped:", e)

print("\n=== S3 fed_signals files ===")
ls = subprocess.check_output(["aws", "s3", "ls", "s3://trading-bots-signals-2ed3gq/fed_signals/"], text=True)
print(ls)
lines = [l.strip().split()[-1] for l in ls.strip().splitlines() if l.strip()]
for fname in sorted(lines, reverse=True)[:4]:
    print(f"\n--- fed_signals/{fname} ---")
    raw = subprocess.check_output(["aws", "s3", "cp", f"s3://trading-bots-signals-2ed3gq/fed_signals/{fname}", "-"], text=True)
    body = json.loads(raw)
    print("scraped_at:", body.get("scraped_at"))
    print("speeches (all):")
    for s in body.get("speeches", [])[:15]:
        print(f"  [{s.get('date')}] {s.get('speaker')}: {s.get('title')}")
    print("fomc_headlines:", body.get("fomc_headlines", []))
    print("financialjuice (top 5):", body.get("financialjuice_headlines", [])[:5])
    print("tavily_summaries:")
    for ts in body.get("tavily_summaries", []):
        print("  Q:", ts.get("query"))
        print("  A:", (ts.get("summary") or "")[:300])
        for sn in ts.get("snippets", [])[:3]:
            print("   ", sn[:200])

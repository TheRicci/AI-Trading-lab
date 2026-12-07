import json, re
from azure.cosmos import CosmosClient

tfvars = open("terraform-aws/terraform.tfvars", encoding="utf-8").read()
cosmos_endpoint = re.search(r'cosmos_endpoint\s*=\s*"([^"]+)"', tfvars).group(1)
cosmos_key = re.search(r'cosmos_key\s*=\s*"([^"]+)"', tfvars).group(1)
client = CosmosClient(cosmos_endpoint, cosmos_key)
db = client.get_database_client("TradingBots")
history = db.get_container_client("PortfolioHistory")

q = "SELECT TOP 5 c.timestamp, c.sessionId, c.totalValue, c.positions FROM c WHERE c.botName = 'conf_qwen' ORDER BY c.timestamp DESC"
for item in history.query_items(query=q, partition_key="conf_qwen"):
    print(json.dumps(item, indent=2))

import json, subprocess

raw = subprocess.check_output(
    ["aws", "s3", "cp", "s3://trading-bots-signals-2ed3gq/flow_signals/2026-12-05.json", "-"],
    text=True,
)
d = json.loads(raw)
print("aggregate_put_call_ratio:", d.get("aggregate_put_call_ratio"))
print("single_stock_sentiment:", d.get("single_stock_sentiment"))
print("index_etf_sentiment:", d.get("index_etf_sentiment"))
print("\nTop 4 single_stock spikes:")
for tf in [t for t in d.get("ticker_flow", []) if t.get("category") == "single_stock"][:4]:
    print(f"  {tf['ticker']} (spot=${tf.get('spot_price')}, P/C={tf.get('ticker_pc_ratio')}):")
    for vs in tf.get("volume_spikes", [])[:2]:
        print(f"    {vs.get('type')} ${vs.get('strike')} exp={vs.get('expiry')} ({vs.get('dte')}d) [{vs.get('side')}] vol={vs.get('volume')} vs OI={vs.get('open_interest')} (~${vs.get('notional_usd'):,})")
print("\nTop 4 index_etf spikes:")
for tf in [t for t in d.get("ticker_flow", []) if t.get("category") == "index_etf"][:4]:
    print(f"  {tf['ticker']} (spot=${tf.get('spot_price')}, P/C={tf.get('ticker_pc_ratio')}):")
    for vs in tf.get("volume_spikes", [])[:2]:
        print(f"    {vs.get('type')} ${vs.get('strike')} exp={vs.get('expiry')} ({vs.get('dte')}d) [{vs.get('side')}] vol={vs.get('volume')} vs OI={vs.get('open_interest')} (~${vs.get('notional_usd'):,})")

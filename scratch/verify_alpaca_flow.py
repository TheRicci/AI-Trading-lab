import json, subprocess

raw = subprocess.check_output(
    ["aws", "s3", "cp", "s3://trading-bots-signals-2ed3gq/flow_signals/2026-12-07.json", "-"],
    text=True,
)
d = json.loads(raw)
print("session_date:", d.get("session_date"), "| data_as_of_ny:", d.get("data_as_of_ny"))
print("single_stock_sentiment:", d.get("single_stock_sentiment"))
print("index_etf_sentiment:", d.get("index_etf_sentiment"))
print("\nTop 10 flow_feed rows:")
for r in d.get("flow_feed", [])[:10]:
    print(
        f"  {r.get('largest_trade_time_ny','-')} NY | {r.get('ticker'):5s} {r.get('type','?').upper():4s} "
        f"${r.get('strike')} exp={r.get('expiry')} ({r.get('dte')}d) side={r.get('side')} "
        f"| big=${r.get('largest_trade_usd',0):,} ({r.get('largest_trade_contracts',0)} cts) "
        f"| tv=${r.get('time_value_usd',0):,} | vol/oi={r.get('vol_oi_ratio')}x | {r.get('multi_leg','')}"
    )

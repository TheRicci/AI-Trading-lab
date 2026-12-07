import requests

s = requests.Session()
s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})

for scr_id in ("most_actives", "day_gainers", "day_losers"):
    url = f"https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?formatted=false&scrIds={scr_id}&count=15"
    try:
        r = s.get(url, timeout=10)
        print(scr_id, "HTTP", r.status_code)
        if r.ok:
            quotes = (r.json().get("finance", {}).get("result") or [{}])[0].get("quotes", [])
            syms = [q.get("symbol") for q in quotes if q.get("symbol")]
            print("  symbols:", syms[:15])
        else:
            print("  body:", r.text[:150])
    except Exception as e:
        print(scr_id, "ERR:", e)

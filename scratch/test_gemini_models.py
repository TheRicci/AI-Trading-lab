"""
Quick smoke test: call each new fallback model directly with a minimal prompt
to prove they respond (not 404, not 503) before tomorrow's real run.
"""
import re, requests, json

tfvars = open("terraform-aws/terraform.tfvars").read()
key = re.search(r'gemini_api_key\s*=\s*"([^"]+)"', tfvars).group(1)

models_to_test = [
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
]

prompt = "Reply with exactly one word: working"

for model in models_to_test:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 10},
    }
    try:
        r = requests.post(url, json=body, timeout=20)
        if r.ok:
            data = r.json()
            text = data["candidates"][0]["content"]["parts"][0].get("text", "").strip()
            print(f"  ✅ {model}: HTTP {r.status_code} → '{text}'")
        else:
            print(f"  ❌ {model}: HTTP {r.status_code} → {r.text[:200]}")
    except Exception as e:
        print(f"  ❌ {model}: EXCEPTION → {e}")

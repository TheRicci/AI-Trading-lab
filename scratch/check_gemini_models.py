import re, requests, json

tfvars = open("terraform-aws/terraform.tfvars").read()
key = re.search(r'gemini_api_key\s*=\s*"([^"]+)"', tfvars).group(1)
print(f"Key prefix: {key[:20]}...")

r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}", timeout=15)
print(f"Status: {r.status_code}")

data = r.json()
print("\nAll Gemini models supporting generateContent:")
for m in data.get("models", []):
    if "generateContent" in m.get("supportedGenerationMethods", []) and "gemini" in m["name"].lower():
        print(f"  {m['name']}  |  {m.get('displayName', '')}  |  inputTokenLimit={m.get('inputTokenLimit')}")

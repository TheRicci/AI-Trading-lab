import re
from pathlib import Path

env_text = Path(r"C:\Users\Ricci\flow\.env").read_text(encoding="utf-8")
key_id = re.search(r'^\s*APCA_API_KEY_ID\s*=\s*["\']?([^"\'\r\n]+)', env_text, re.M).group(1).strip()
secret = re.search(r'^\s*APCA_API_SECRET_KEY\s*=\s*["\']?([^"\'\r\n]+)', env_text, re.M).group(1).strip()

tfvars_path = Path(r"c:\Users\Ricci\Documents\GitHub\AI-Trading-bots\terraform-aws\terraform.tfvars")
text = tfvars_path.read_text(encoding="utf-8")

def upsert_tfvar(src, name, val):
    line = f'{name} = "{val}"'
    pat = re.compile(rf'^\s*{re.escape(name)}\s*=.*$', re.M)
    if pat.search(src):
        return pat.sub(line, src)
    return src.rstrip() + "\n" + line + "\n"

text = upsert_tfvar(text, "alpaca_api_key_id", key_id)
text = upsert_tfvar(text, "alpaca_api_secret_key", secret)
tfvars_path.write_text(text, encoding="utf-8")
print("Updated terraform.tfvars with Alpaca keys (lengths:", len(key_id), len(secret), ")")

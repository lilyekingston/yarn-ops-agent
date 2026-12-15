import os
import requests
from dotenv import load_dotenv

load_dotenv()
username = os.environ.get("RAVELRY_USERNAME", "")
password = os.environ.get("RAVELRY_PASSWORD", "")

# Safe check: shows only whether values loaded, never the values themselves
print("username loaded:", bool(username), "| length:", len(username))
print("password loaded:", bool(password), "| length:", len(password))

resp = requests.get(
    "https://api.ravelry.com/yarns/search.json",
    params={"query": "merino", "page_size": 5},
    auth=(username, password),
    headers={"User-Agent": "yarn-ops-agent/0.1"},
    timeout=10,
)
print("status:", resp.status_code)
print("response:", resp.text[:500])

resp.raise_for_status()

for yarn in resp.json()["yarns"]:
    print(yarn["id"], yarn["name"], "|", yarn.get("yarn_company_name"))
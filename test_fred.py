import os
import requests
from dotenv import load_dotenv

load_dotenv()
api_key = os.environ.get("FRED_API_KEY", "")
print("key loaded:", bool(api_key), "| length:", len(api_key))

SERIES = {
    "PCU313313": "Textile Mills",
    "PCU314314": "Textile Product Mills",
}

for series_id, name in SERIES.items():
    resp = requests.get(
        "https://api.stlouisfed.org/fred/series/observations",
        params={
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "sort_order": "desc",  # newest first
            "limit": 6,            # last 6 months
        },
        timeout=10,
    )

    print(f"\n{name} ({series_id}) - status: {resp.status_code}")

    # Don't use raise_for_status() here: its error message includes the full URL,
    # and the URL contains your API key. Print FRED's own message instead.
    if resp.status_code != 200:
        print("error:", resp.json().get("error_message"))
        continue

    for obs in resp.json()["observations"]:
        print(f"  {obs['date']}  value={obs['value']}  published={obs['realtime_start']}")
"""Write a 50-request mixed burst plan (reads, paging, new releases) for factory/tools/burst.py
against a service that has played a quarter.  usage: burst_plan.py <base_url> <out.json>"""
import json
import sys

import httpx

base, out = sys.argv[1], sys.argv[2]
state = httpx.get(f"{base}/_test/export", timeout=10).json()["state"]
ops, feed, day = state["caller_token"]["ops"], state["caller_token"]["feed"], state["highest_day"]
auth = {"Authorization": f"Bearer {ops}"}
plan = []
for i in range(50):
    kind = i % 5
    if kind == 0:
        plan.append({"method": "GET", "url": f"{base}/exposures?limit=500", "headers": auth, "body": None})
    elif kind == 1:
        plan.append({"method": "GET", "url": f"{base}/summary", "headers": auth, "body": None})
    elif kind == 2:
        plan.append({"method": "GET", "url": f"{base}/deployments/d{i + 1:03}", "headers": auth, "body": None})
    elif kind == 3:
        plan.append({"method": "POST", "url": f"{base}/releases", "body": {
            "package": f"burst{i}", "version": "1.0.0", "day": day}, "headers": {
            "Authorization": f"Bearer {feed}", "Idempotency-Key": f"burst-{i}",
            "Content-Type": "application/json"}})
    else:
        plan.append({"method": "GET", "url": f"{base}/exposures?limit=500&after=d150/A0001",
                     "headers": auth, "body": None})
with open(out, "w", encoding="utf-8") as f:
    json.dump(plan, f)
print(f"open exposures {len(state['open'])}, day {day}, {len(plan)} requests")

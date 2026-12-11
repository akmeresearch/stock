import requests, json, time
time.sleep(70)
r = requests.get("https://akme-sitewatch.akme.workers.dev/", timeout=30); j = r.json()
print(json.dumps({"lastRun": j.get("lastRun"), "lastDispatch": j.get("lastDispatch"), "sites": j.get("sites")}, ensure_ascii=False, indent=1)[:1800])

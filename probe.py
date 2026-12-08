import json, urllib.request
for ep in ("arg_notes","arg_bonds"):
    j=json.load(urllib.request.urlopen(urllib.request.Request("https://data912.com/live/"+ep,headers={"User-Agent":"m"}),timeout=20))
    print(ep, " ".join(sorted(f'{r["symbol"]}:{r.get("c")}:{r.get("px_bid")}:{r.get("px_ask")}' for r in j)))
for t in ("S29E7","TZXD8"):
    j=json.load(urllib.request.urlopen(urllib.request.Request("https://data912.com/historical/bonds/"+t,headers={"User-Agent":"m"}),timeout=20))
    print(t, len(j), j[:2], j[-2:])

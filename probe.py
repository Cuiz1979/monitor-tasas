import json, urllib.request
for ep in ("arg_bonds","arg_corp"):
    j=json.load(urllib.request.urlopen(urllib.request.Request("https://data912.com/live/"+ep,headers={"User-Agent":"m"}),timeout=20))
    if ep=="arg_bonds": print("PROBE", ep, " ".join(sorted(f'{r["symbol"]}:{r.get("c")}:{r.get("v")}' for r in j)))
    else: print("PROBE", ep, " ".join(sorted(r["symbol"] for r in j if r["symbol"].startswith(("BP","BO")))))

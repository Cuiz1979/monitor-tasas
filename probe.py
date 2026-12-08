import json, urllib.request
for t in ("S29E7","TZXD8","T30J7"):
    j=json.load(urllib.request.urlopen(urllib.request.Request("https://data912.com/historical/bonds/"+t,headers={"User-Agent":"m"}),timeout=20))
    print("HIST",t,type(j).__name__, str(j)[:500])
    if isinstance(j,dict):
        for k,v in j.items(): print("HIST",t,k,type(v).__name__, (len(v) if hasattr(v,'__len__') else v), str(v)[:200], str(v)[-200:])

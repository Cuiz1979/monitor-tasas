import json, urllib.request, time
now=int(time.time()); fr=now-200*86400
H={"User-Agent":"Mozilla/5.0","Accept":"application/json"}
for t in ("S29E7","TZXD8"):
    u=f"https://open.bymadata.com.ar/vanoms-be-core/rest/api/bymadata/free/chart/historical-series/history?symbol={t}%2024HS&resolution=D&from={fr}&to={now}"
    try:
        b=urllib.request.urlopen(urllib.request.Request(u,headers=H),timeout=25).read()
        print("HIST ok", t, b[:400])
    except Exception as e: print("HIST err", t, repr(e)[:200])

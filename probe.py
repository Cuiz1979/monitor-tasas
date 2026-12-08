import historia as H
from datetime import date
for t in ("GD30D","AO27D","AO28D"):
    s=H.byma(t, date(2026,6,20))
    print("PROBE", t, " ".join(f"{k[5:]}:{v}" for k,v in sorted(s.items()) if k[5:7] in ("07",) and k[8:10]<="20" or k[5:7]=="10" and k[8:]>="24" or k[5:7]=="11" and k[8:]<="04" or k[5:7]=="12"))

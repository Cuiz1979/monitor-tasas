#!/usr/bin/env python3
"""Histórico diario del monitor.

  python historia.py guardar site/data.json     agrega/reemplaza la fila del día en data/historico.csv
  python historia.py reconstruir 2026-06-01     recalcula días pasados con cierres de BYMA y CER del BCRA
  python historia.py stats                      escribe site/historico.json (serie + media, desvío, z-score)
"""
import csv, json, math, os, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
import monitor as M

BASE = os.path.dirname(os.path.abspath(__file__))
CSV = os.path.join(BASE, "data", "historico.csv")
SERIES = ["ipc_impl_3m", "ipc_impl_6m", "ipc_mes_1", "tea_fija_3m", "tea_fija_6m", "real_cer_6m", "real_cer_1a", "real_cer_2a",
          "fwd_real_1a1a", "fwd_real_TZXD7_TZXD8", "spread_TZXD8_TZXD7", "fwd_real_TZX27_TZX28", "spread_TZX28_TZX27",
          "tir_AO27", "tir_AO28", "tir_AO29", "fwd_AO27_AO28", "spread_AO28_AO27", "fwd_AO28_AO29", "spread_AO29_AO28",
          "tir_GD30", "tir_GD35", "tir_GD38", "tir_GD41", "fwd_GD30_GD35", "spread_GD35_GD30", "spread_AL30_GD30"]
NOMBRES = {
    "ipc_impl_3m": "IPC implícito mensual, promedio 3 meses", "ipc_impl_6m": "IPC implícito mensual, promedio 6 meses",
    "ipc_mes_1": "IPC implícito del primer mes no conocido", "tea_fija_3m": "TEA tasa fija a 3 meses (curva)",
    "tea_fija_6m": "TEA tasa fija a 6 meses (curva)", "real_cer_6m": "TIR real CER a 6 meses (curva)",
    "real_cer_1a": "TIR real CER a 1 año (curva)", "real_cer_2a": "TIR real CER a 2 años (curva)",
    "fwd_real_1a1a": "Forward real CER 1 año dentro de 1 año (curva)",
    "fwd_real_TZXD7_TZXD8": "Forward real dic-27 a dic-28 (TZXD7 → TZXD8)", "spread_TZXD8_TZXD7": "Spread TIR TZXD8 − TZXD7 (pp)",
    "fwd_real_TZX27_TZX28": "Forward real jun-27 a jun-28 (TZX27 → TZX28)", "spread_TZX28_TZX27": "Spread TIR TZX28 − TZX27 (pp)",
    "tir_AO27": "TIR AO27 (USD)", "tir_AO28": "TIR AO28 (USD)", "tir_AO29": "TIR AO29 (USD)",
    "fwd_AO27_AO28": "Forward USD AO27 → AO28", "spread_AO28_AO27": "Spread TIR AO28 − AO27 (pp)",
    "fwd_AO28_AO29": "Forward USD AO28 → AO29", "spread_AO29_AO28": "Spread TIR AO29 − AO28 (pp)",
    "tir_GD30": "TIR GD30", "tir_GD35": "TIR GD35", "tir_GD38": "TIR GD38", "tir_GD41": "TIR GD41",
    "fwd_GD30_GD35": "Forward USD GD30 → GD35", "spread_GD35_GD30": "Spread TIR GD35 − GD30 (pp)",
    "spread_AL30_GD30": "Spread ley local − NY: AL30 − GD30 (pp)",
}

def leer():
    if not os.path.exists(CSV): return {}
    with open(CSV, encoding="utf-8") as f:
        return {r["fecha"]: r for r in csv.DictReader(f)}

def escribir(rows):
    os.makedirs(os.path.dirname(CSV), exist_ok=True)
    with open(CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["fecha", "origen"] + SERIES); w.writeheader()
        for k in sorted(rows): w.writerow({c: rows[k].get(c, "") for c in ["fecha", "origen"] + SERIES})

def fila(d, origen):
    r = {"fecha": d["fecha"], "origen": origen}
    for k in SERIES:
        v = (d.get("series") or {}).get(k)
        r[k] = "" if v is None else f"{v:.4f}"
    return r

def guardar(path):
    d = json.load(open(path, encoding="utf-8"))
    if not M.habil(date.fromisoformat(d["fecha"]), set(M.load_inst()["feriados"])):
        print("hoy no es día hábil: no guardo"); return
    rows = leer(); rows[d["fecha"]] = fila(d, "en vivo (data912)"); escribir(rows)
    print("histórico:", len(rows), "días; guardado", d["fecha"])

def byma(ticker, desde):
    q = urllib.parse.urlencode({"symbol": f"{ticker} 24HS", "resolution": "D",
                                "from": int(datetime.combine(desde, datetime.min.time()).timestamp()), "to": int(time.time())})
    url = "https://open.bymadata.com.ar/vanoms-be-core/rest/api/bymadata/free/chart/historical-series/history?" + q
    j = json.loads(M.http(url, {"User-Agent": "Mozilla/5.0", "Accept": "application/json"})[0])
    if j.get("s") != "ok": return {}
    tz = timezone(timedelta(hours=-3))
    return {datetime.fromtimestamp(t, tz).date().isoformat(): c for t, c in zip(j["t"], j["c"]) if c}

def reconstruir(desde_s):
    desde = date.fromisoformat(desde_s); inst = M.load_inst()
    tick = [x["ticker"] for k in ("fija", "cer", "hd") for x in inst.get(k, [])]
    px = {}
    for t in tick:
        try: px[t] = byma(t, desde); print(t, len(px[t]), "días")
        except Exception as e: print(t, "sin histórico:", e)
        time.sleep(0.3)
    # BYMA ajusta hacia atrás los precios por cada pago (cupón y amortización), como un dividendo.
    # Para los bonos en dólares hay que deshacer ese ajuste y volver al precio que se operó ese día.
    fer = set(inst["feriados"])
    for x in inst.get("hd", []):
        s = px.get(x["ticker"]) or {}
        if not s: continue
        fechas = sorted(s); raw = dict(s); G = 1.0
        pagos = [(c, a) for c, a in M.hd_flujos(x) if fechas[0] < c.isoformat() <= fechas[-1]]
        for c, amt in sorted(pagos, reverse=True):
            cum = [f for f in fechas if M.add_habiles(date.fromisoformat(f), 1, fer) <= c]  # liquida antes o el día del pago
            if not cum: continue
            r_before = s[cum[-1]] / G + amt; fk = (r_before - amt) / r_before; G *= fk
            for f in cum: raw[f] = s[f] / G
        px[x["ticker"]] = raw
    cer = M.bcra_series(30, (desde - timedelta(days=40)).isoformat(), (date.today() + timedelta(days=45)).isoformat())
    rows = leer(); n = 0
    for f in sorted({f for s in px.values() for f in s}):
        if f < desde_s or f >= date.today().isoformat() or rows.get(f, {}).get("origen", "").startswith("en vivo"): continue
        p = {t: s[f] for t, s in px.items() if f in s}
        # Solo días con casi toda la curva: con pocos bonos el ajuste no es confiable.
        nf = sum(1 for x in inst["fija"] if x["ticker"] in p); nc = sum(1 for x in inst["cer"] if x["ticker"] in p)
        pesos_ok = nf >= 5 and nc >= len(inst["cer"]) - 1
        if not pesos_ok and not any(x["ticker"] in p for x in inst.get("hd", [])): continue
        try:
            d = M.compute({"hoy": date.fromisoformat(f), "px": p, "cer": cer})
            r = fila(d, "reconstruido (cierre BYMA)")
            if not pesos_ok:  # con pocos bonos en pesos la curva no es confiable: solo se guardan los de dólares
                for k in SERIES:
                    if not k.startswith(("tir_", "fwd_AO", "fwd_GD", "spread_AO", "spread_GD", "spread_AL")): r[k] = ""
            rows[f] = r; n += 1
        except Exception as e:
            print(f, "error:", e)
    escribir(rows); print("reconstruidos", n, "días; total", len(rows))

def stats():
    rows = leer(); fechas = sorted(rows); out = {"fechas": fechas, "series": {}}
    for k in SERIES:
        v = [float(rows[f][k]) if rows[f].get(k) else None for f in fechas]
        xs = [x for x in v if x is not None]
        st = None
        if len(xs) >= 2:
            m = sum(xs) / len(xs); sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))
            st = {"n": len(xs), "media": m, "desvio": sd, "min": min(xs), "max": max(xs), "ultimo": xs[-1],
                  "z": (xs[-1] - m) / sd if sd > 0 else None}
        out["series"][k] = {"nombre": NOMBRES[k], "valores": v, "stats": st}
    os.makedirs(os.path.join(BASE, "site"), exist_ok=True)
    with open(os.path.join(BASE, "site", "historico.json"), "w", encoding="utf-8") as f: json.dump(out, f, ensure_ascii=False)
    print("historico.json:", len(fechas), "días")

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "guardar": guardar(sys.argv[2])
    elif cmd == "reconstruir": reconstruir(sys.argv[2])
    elif cmd == "stats": stats()
    else: print(__doc__)

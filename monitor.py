#!/usr/bin/env python3
"""Monitor tasa fija vs CER vs TAMAR — servidor local.

Uso:  python monitor.py            (abre http://localhost:8050)
      python monitor.py --offline  (usa precios de referencia, sin internet)

Precios: API de 1816 (Primary/xOMS) si config.ini tiene usuario; si falla, data912.com.
CER, TAMAR, plazo fijo e IPC: API de estadísticas del BCRA.
Solo usa la librería estándar de Python (no hace falta instalar nada).
"""
import configparser, json, math, os, ssl, sys, threading, time, urllib.parse, urllib.request, webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
OFFLINE = "--offline" in sys.argv

cfg = configparser.ConfigParser()
cfg.read(os.path.join(BASE, "config.ini"), encoding="utf-8")
# En GitHub las claves vienen de Secrets como variables de entorno (MONITOR_API_URL, etc.).
C = lambda k, d="": (os.environ.get("MONITOR_" + k.upper()) or cfg.get("monitor", k, fallback=d)).strip()
API_URL = C("api_url").rstrip("/")
API_USER, API_PASS = C("api_usuario"), C("api_clave")
PLAZO = C("plazo_liquidacion", "24hs")
PORT = int(C("puerto", "8050"))
REFRESH = int(C("refresco_segundos", "60"))

def load_inst():
    with open(os.path.join(BASE, "instrumentos.json"), encoding="utf-8") as f:
        return json.load(f)

def D(s): return datetime.strptime(s, "%Y-%m-%d").date()

# ---------------- HTTP ----------------
CTX = ssl.create_default_context()
def http(url, headers=None, data=None, method=None, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "monitor-tasas/1.0", **(headers or {})}, data=data, method=method)
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        return r.read(), dict(r.headers)

# ---------------- Precios ----------------
_token = {"v": None, "t": 0}
def token_1816():
    if _token["v"] and time.time() - _token["t"] < 20 * 3600:
        return _token["v"]
    _, h = http(API_URL + "/auth/getToken", {"X-Username": API_USER, "X-Password": API_PASS}, data=b"", method="POST")
    tok = next((v for k, v in h.items() if k.lower() == "x-auth-token"), None)
    if not tok:
        raise RuntimeError("1816 no devolvió token (revisá usuario/clave/URL)")
    _token.update(v=tok, t=time.time())
    return tok

def px_from_md(md):
    la = (md.get("LA") or {}).get("price") if isinstance(md.get("LA"), dict) else None
    bi = md.get("BI") or []; of = md.get("OF") or []
    b = bi[0]["price"] if bi else None; a = of[0]["price"] if of else None
    cl = (md.get("CL") or {}).get("price") if isinstance(md.get("CL"), dict) else None
    return {"last": la, "bid": b, "ask": a, "close": cl}

def prices_1816(tickers):
    tok = token_1816(); out = {}
    for t in tickers:
        sym = f"MERV - XMEV - {t} - {PLAZO}"
        q = urllib.parse.urlencode({"marketId": "ROFX", "symbol": sym, "entries": "LA,BI,OF,CL", "depth": 1})
        try:
            body, _ = http(f"{API_URL}/rest/marketdata/get?{q}", {"X-Auth-Token": tok})
            j = json.loads(body)
            if j.get("status") == "OK":
                out[t] = px_from_md(j.get("marketData") or {})
        except Exception as e:
            out.setdefault("_errores", []).append(f"{t}: {e}")
    return out

def prices_data912():
    out = {}
    for ep in ("arg_notes", "arg_bonds"):
        body, _ = http("https://data912.com/live/" + ep)
        for r in json.loads(body):
            out[r.get("symbol")] = {"last": r.get("c") or None, "bid": r.get("px_bid") or None, "ask": r.get("px_ask") or None, "close": None}
    return out

def pick(p):
    if not p: return None, None
    b, a = p.get("bid"), p.get("ask")
    if b and a and a >= b and (a - b) / ((a + b) / 2) < 0.015:  # puntas razonables: más robusto que un último operado suelto
        return (b + a) / 2, "punta media"
    if p.get("last"): return p["last"], "último"
    if b and a: return (b + a) / 2, "punta media"
    if p.get("close"): return p["close"], "cierre anterior"
    return None, None

# ---------------- BCRA ----------------
def bcra_series(var_id, desde, hasta):
    url = f"https://api.bcra.gob.ar/estadisticas/v4.0/monetarias/{var_id}?desde={desde}&hasta={hasta}&limit=3000"
    body, _ = http(url)
    rows = []
    def walk(x):
        if isinstance(x, dict):
            if "fecha" in x and "valor" in x:
                rows.append((x["fecha"][:10], float(x["valor"])))
            else:
                for v in x.values(): walk(v)
        elif isinstance(x, list):
            for v in x: walk(v)
    walk(json.loads(body))
    return dict(sorted(rows))

# ---------------- Fechas ----------------
def habil(d, fer): return d.weekday() < 5 and d.isoformat() not in fer
def add_habiles(d, n, fer):
    step = 1 if n >= 0 else -1; k = 0
    while k < abs(n):
        d += timedelta(days=step)
        if habil(d, fer): k += 1
    return d
def liquidacion(hoy, fer):
    if PLAZO.upper() == "CI":
        return hoy if habil(hoy, fer) else add_habiles(hoy, 1, fer)
    return add_habiles(hoy, 1, fer)

# ---------------- Cálculo ----------------
def interp(xs, ys, x):
    if not xs: return None
    if x <= xs[0]: return ys[0]
    if x >= xs[-1]: return ys[-1]
    for i in range(1, len(xs)):
        if x <= xs[i]:
            w = (x - xs[i-1]) / (xs[i] - xs[i-1]); return ys[i-1] + w * (ys[i] - ys[i-1])

def cer_conocido_hasta(hoy):
    # El INDEC publica el IPC a mitad de mes; con eso el BCRA fija el CER hasta el 15 del mes siguiente.
    if hoy.day >= 15:
        y, m = (hoy.year, hoy.month + 1) if hoy.month < 12 else (hoy.year + 1, 1)
        return date(y, m, 15)
    return date(hoy.year, hoy.month, 15)

# ---------------- Bonos en dólares ----------------
def _addm(d, k, day):
    y, m = d.year, d.month + k
    while m > 12: m -= 12; y += 1
    while m < 1: m += 12; y -= 1
    import calendar
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))

def hd_flujos(x):
    """Todos los pagos del bono (fecha, cupón + amortización por 100 VN original)."""
    v = D(x["vence"]); step = 12 // x["frec"]; fechas = []; k = 0
    while True:
        c = _addm(v, -step * k, v.day)
        if c <= D("2020-09-04"): break
        fechas.append(c); k += 1
    fechas.sort(); am = {D(a): p for a, p in x["amort"]}; res = 100.0; out = []
    for c in fechas:
        t = next(t for h, t in x["cupones"] if c <= D(h))
        out.append((c, res * t / 100 / x["frec"] + am.get(c, 0.0))); res -= am.get(c, 0.0)
    return out

def hd_bono(x, precio, liq):
    """TIR efectiva anual (act/365), duración Macaulay, residual y corrido. Precio limpio por 100 VN original."""
    v = D(x["vence"]); step = 12 // x["frec"]
    fechas = []; k = 0
    while True:
        c = _addm(v, -step * k, v.day)
        if c <= D("2020-09-04"): break
        fechas.append(c); k += 1
    fechas.sort()
    am = {D(a): p for a, p in x["amort"]}
    def tasa(c): return next(t for h, t in x["cupones"] if c <= D(h))
    res = 100.0; flujos = []; prev = None
    for c in fechas:
        cup = res * tasa(c) / 100 / x["frec"]; amo = am.get(c, 0.0)
        if c > liq: flujos.append((c, cup + amo))
        elif c <= liq: prev = c
        res_ant = res; res -= amo
        if c <= liq: res_liq = res
    res_liq = 100.0 - sum(p for a, p in am.items() if a <= liq)
    if not flujos or res_liq <= 0: return None
    prev = prev or _addm(flujos[0][0], -step, flujos[0][0].day)
    d360 = (liq.year - prev.year) * 360 + (liq.month - prev.month) * 30 + (min(liq.day, 30) - min(prev.day, 30))
    corrido = res_liq * tasa(flujos[0][0]) / 100 * d360 / 360
    sucio = precio + corrido
    ts = [((c - liq).days / 365, f) for c, f in flujos]
    def pv(y): return sum(f / (1 + y) ** t for t, f in ts)
    lo, hi = -0.5, 3.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if pv(mid) > sucio: lo = mid
        else: hi = mid
    y = (lo + hi) / 2
    dur = sum(t * f / (1 + y) ** t for t, f in ts) / pv(y)
    return {"tir": y * 100, "dur": dur, "md": dur / (1 + y), "residual": res_liq, "corrido": corrido, "paridad": sucio / (res_liq + corrido) * 100 if res_liq else None}

def compute(hist=None):
    """hist = {"hoy": date, "px": {ticker: precio}, "cer": serie CER completa} para recalcular días pasados."""
    inst = load_inst(); fer = set(inst["feriados"]); hoy = hist["hoy"] if hist else date.today()
    liq = liquidacion(hoy, fer); liq0 = D(inst["liquidacion_ref"])
    avisos = []
    allt = [x["ticker"] for k in ("fija", "cer", "tamar", "hd") for x in inst.get(k, [])]
    # precios
    src = "referencia 4/12/2026"; px = {}
    if hist:
        px = {t: {"last": p} for t, p in hist["px"].items()}; src = "cierre BYMA"
    elif not OFFLINE:
        if API_URL and API_USER:
            try:
                px = prices_1816(allt); src = "1816 (tiempo real)"
                for e in px.pop("_errores", [])[:5]: avisos.append("1816 " + e)
            except Exception as e:
                avisos.append(f"1816 no respondió ({e}); uso data912")
        if len([t for t in allt if pick(px.get(t))[0]]) < len(allt) // 2:
            try:
                d9 = prices_data912()
                for t in allt:
                    if not pick(px.get(t))[0] and t in d9: px[t] = d9[t]
                src = src + " + data912" if src.startswith("1816") else "data912 (con demora)"
            except Exception as e:
                avisos.append(f"data912 no respondió ({e})")
    # BCRA
    ref0 = add_habiles(liq0, -10, fer); reft = add_habiles(liq, -10, fer)
    bc = {"cer": None, "cer_fecha": None, "uva": None, "pf30": None, "tamar": None, "tamar_fecha": None, "ipc": None, "ipc_fecha": None}
    ratio = None; cer_s = {}
    if hist:
        full = hist["cer"]; lim = cer_conocido_hasta(hoy).isoformat()
        cer_s = {k: v for k, v in full.items() if k <= lim}
        if cer_s:
            f_last = max(cer_s); bc["cer"], bc["cer_fecha"] = cer_s[f_last], f_last
        a, b = full.get(ref0.isoformat()), full.get(reft.isoformat())
        if a and b: ratio = b / a
    elif not OFFLINE:
        try:
            s = bcra_series(30, (ref0 - timedelta(days=5)).isoformat(), (hoy + timedelta(days=40)).isoformat())
            if s:
                cer_s = s
                f_last = max(s); bc["cer"], bc["cer_fecha"] = s[f_last], f_last
                a, b = s.get(ref0.isoformat()), s.get(reft.isoformat())
                if a and b: ratio = b / a
        except Exception as e:
            avisos.append(f"BCRA CER no respondió ({e})")
        for key, vid, dias in (("tamar", 44, 20), ("pf30", 12, 20), ("uva", 31, 10), ("ipc", 27, 120)):
            try:
                s = bcra_series(vid, (hoy - timedelta(days=dias)).isoformat(), hoy.isoformat())
                if s:
                    f_last = max(s); bc[key] = s[f_last]
                    if key in ("tamar", "ipc"): bc[key + "_fecha"] = f_last
            except Exception as e:
                avisos.append(f"BCRA serie {vid} no respondió ({e})")
    if ratio is None:
        ratio = (1.022) ** ((reft - ref0).days / 30.4)
        if reft != ref0: avisos.append("CER estimado con 2,2% mensual (no pude leer la serie del BCRA)")
    tamar_hoy = bc["tamar"] or 24.75
    # CER
    cer_rows = []
    for x in inst["cer"]:
        v = D(x["vence"]); d = (v - liq).days
        p, ptipo = pick(px.get(x["ticker"]))
        if not p: p, ptipo = x["precio_ref"], "referencia"
        if d <= 0: continue
        vt = 100 * x["k_ref"] * ratio
        r = ((vt / p) ** (365 / d) - 1) * 100
        cer_rows.append({"t": x["ticker"], "v": x["vence"], "d": d, "p": p, "pt": ptipo, "vt": vt, "r": r})
    cer_rows.sort(key=lambda r: r["d"])
    xs = [r["d"] for r in cer_rows]; ys = [r["r"] for r in cer_rows]
    # Curva CER ajustada: TIR real = a + b*ln(días), con bonos de 3 meses a 2 años.
    # Los muy cortos se excluyen: casi todo su CER ya está fijado y su TIR real distorsiona.
    pts = [(math.log(r["d"]), r["r"]) for r in cer_rows if 85 <= r["d"] <= 730]
    fit = None
    if len(pts) >= 3:
        n = len(pts); mx = sum(p[0] for p in pts) / n; my = sum(p[1] for p in pts) / n
        sxx = sum((p[0] - mx) ** 2 for p in pts)
        if sxx > 0:
            b_ = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx; a_ = my - b_ * mx
            fit_log = lambda d: a_ + b_ * math.log(max(d, 1))
            # Debajo de 85 días la curva se toma plana (como hace 1816, que deja afuera al X29E7).
            fit = lambda d: fit_log(max(d, 85))
    for r in cer_rows: r["r_fit"] = fit(r["d"]) if fit else None
    # Rezago del CER: el CER de un día del período 16/m a 15/m+1 sale del IPC del mes m-1.
    # El bono CER ajusta por CER de 10 hábiles antes de liquidación y de vencimiento.
    MES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"]
    def ipc_mes(d):  # mes de IPC que determina el CER del día d
        y, m = d.year, d.month - (1 if d.day >= 16 else 2)
        while m < 1: m += 12; y -= 1
        return y, m
    def lbl(ym): return f"{MES[ym[1]-1]}-{str(ym[0])[2:]}"
    cer_last = D(bc["cer_fecha"]) if bc["cer_fecha"] else None
    cer_base = cer_s.get(reft.isoformat()) if cer_s else None
    # REM TAMAR path
    path = [(liq, tamar_hoy)] + [(D(a), b) for a, b in inst["rem"]["tamar"]]
    def tamar_rem(dd):
        pts = [((d - liq).days, v) for d, v in path]
        n = max(1, (dd - liq).days); acc = 0
        for i in range(0, n, 5): acc += interp([p[0] for p in pts], [p[1] for p in pts], i)
        return acc / len(range(0, n, 5))
    # Fija
    fix = []
    for x in inst["fija"]:
        v = D(x["vence"]); d = (v - liq).days
        if d <= 0: continue
        p, ptipo = pick(px.get(x["ticker"]))
        if not p: p, ptipo = x["precio_ref"], "referencia"
        g = x["pago_final"] / p
        tea = (g ** (365 / d) - 1) * 100; tem = (g ** (30 / d) - 1) * 100
        tna = (g - 1) * 365 / d * 100; tna_m = ((1 + tea / 100) ** (32 / 365) - 1) * 365 / 32 * 100
        r_par = interp(xs, ys, d)
        r = fit(d) if fit else r_par
        be = ((1 + tea / 100) / (1 + r / 100) - 1) * 100 if r is not None else None
        fix.append({"t": x["ticker"], "v": x["vence"], "d": d, "p": p, "pt": ptipo, "pf": x["pago_final"], "ok": x["verificado"],
                    "tna": tna, "tem": tem, "tea": tea, "tna_m": tna_m, "r": r,
                    "be": be, "bem": ((1 + be / 100) ** (1 / 12) - 1) * 100 if be is not None else None,
                    "ba": ((1 + be / 100) ** (d / 365) - 1) * 100 if be is not None else None,
                    "tamar_rem": tamar_rem(v), "r_par": r_par})
        row = fix[-1]; row["bem_cer"] = row["bem"]; row["ipc_m"] = None
        # IPC mensual implícito, descontando el CER que ya se conoce
        if r is not None and cer_base and cer_last:
            v10 = add_habiles(v, -10, fer); unk = (v10 - cer_last).days
            k_known = cer_s[max(f for f in cer_s if f <= min(cer_last, v10).isoformat())] / cer_base
            need = g / (1 + r / 100) ** (d / 365)  # CER(vto-10) / CER(liq-10) que iguala ambas inversiones
            if unk >= 15:
                ipc = ((need / k_known) ** (30.4 / unk) - 1) * 100
                row.update(ipc_m=ipc, bem=ipc, ipc_desde=lbl(ipc_mes(cer_last + timedelta(days=1))), ipc_hasta=lbl(ipc_mes(v10)), ipc_hasta_key="%d-%02d" % ipc_mes(v10))
    fxs = [r["d"] for r in fix]; fys = [r["tna_m"] for r in fix]
    tam = []
    for x in inst["tamar"]:
        p, ptipo = pick(px.get(x["ticker"]))
        row = {"t": x["ticker"], "v": x["vence"], "m": x["margen"], "mf": x.get("margen_fecha"), "tipo": x.get("tipo", "tamar"), "p": p, "pt": ptipo}
        if x["vence"]:
            d = (D(x["vence"]) - liq).days; row["d"] = d
            if d > 0:
                row["tamar_rem"] = tamar_rem(D(x["vence"]))
                if x["margen"] is not None:
                    row["tna_flat"] = tamar_hoy + x["margen"]; row["tna_rem"] = row["tamar_rem"] + x["margen"]
                if fxs and d <= fxs[-1] * 1.15:
                    fija = interp(fxs, fys, d); row["fija_tna"] = fija
                    if x["margen"] is not None: row["tamar_eq"] = fija - x["margen"]
        tam.append(row)
    # ---- Curva fija ajustada: TEA = a + b*ln(días) ----
    fpts = [(math.log(r["d"]), r["tea"]) for r in fix if r["d"] >= 20]
    fija_fit = None
    if len(fpts) >= 3:
        n = len(fpts); mx = sum(p[0] for p in fpts) / n; my = sum(p[1] for p in fpts) / n
        sxx = sum((p[0] - mx) ** 2 for p in fpts)
        if sxx > 0:
            fb = sum((p[0] - mx) * (p[1] - my) for p in fpts) / sxx; fa = my - fb * mx
            fija_fit = lambda d: fa + fb * math.log(max(d, 1))
    for r in fix: r["tea_fit"] = fija_fit(r["d"]) if fija_fit else None
    dmin_f = min((r["d"] for r in fix), default=None); dmax_f = max((r["d"] for r in fix), default=None)
    dmax_c = max((r["d"] for r in cer_rows), default=None)
    dmin_c = min((r["d"] for r in cer_rows if r["d"] >= 85), default=None)
    k0 = cer_s[max(cer_s)] / cer_base if (cer_s and cer_base) else None
    def need_d(d):  # CER(vto-10)/CER(liq-10) de equilibrio, desde las curvas ajustadas
        return ((1 + fija_fit(d) / 100) / (1 + fit(d) / 100)) ** (d / 365)
    def ipc_prom(d):  # IPC mensual promedio implícito hasta un plazo, sin el CER ya conocido
        if not (fija_fit and fit and k0 and cer_last) or not (dmin_f <= d <= dmax_f * 1.02): return None
        if d < (dmin_c or 85) * 0.9 and d > 85: return None
        v10 = add_habiles(liq + timedelta(days=d), -10, fer); unk = (v10 - cer_last).days
        if unk < 15: return None
        return ((need_d(d) / k0) ** (30.4 / unk) - 1) * 100
    # ---- Inflación implícita mes a mes (como la tabla de 1816) ----
    mensual = []
    if fija_fit and fit and k0 and cer_last:
        rem_m = inst["rem"].get("mensual", {})
        def L(X):  # log del CER desconocido acumulado entre cer_last y X (fecha de CER)
            if X <= cer_last: return 0.0
            v = add_habiles(X, 10, fer); d = (v - liq).days
            if d > dmax_f * 1.02 or d < dmin_f * 0.9: return None  # sin extrapolar fuera de la curva
            return math.log(need_d(d) / k0)
        y, m = ipc_mes(cer_last + timedelta(days=1))
        for _ in range(18):
            y1, m1 = (y, m + 1) if m < 12 else (y + 1, 1)
            y2, m2 = (y1, m1 + 1) if m1 < 12 else (y1 + 1, 1)
            la, lb = L(date(y1, m1, 15)), L(date(y2, m2, 15))
            if la is None or lb is None: break
            key = f"{y}-{m:02d}"
            mensual.append({"mes": key, "lbl": lbl((y, m)), "ipc": (math.exp(lb - la) - 1) * 100, "rem": rem_m.get(key)})
            y, m = y1, m1
    # ---- Forwards ----
    def fwd(r1, d1, r2, d2):
        return (((1 + r2 / 100) ** (d2 / 365) / (1 + r1 / 100) ** (d1 / 365)) ** (365 / (d2 - d1)) - 1) * 100
    fw_cer = [{"de": a["t"], "a": b["t"], "desde": a["v"], "hasta": b["v"], "fwd": fwd(a["r"], a["d"], b["r"], b["d"]), "spread": b["r"] - a["r"]}
              for a, b in zip(cer_rows, cer_rows[1:]) if a["d"] >= 85 and b["d"] - a["d"] >= 20]
    fw_fija = [{"de": a["t"], "a": b["t"], "desde": a["v"], "hasta": b["v"], "fwd": fwd(a["tea"], a["d"], b["tea"], b["d"]), "spread": b["tea"] - a["tea"]}
               for a, b in zip(fix, fix[1:]) if b["d"] - a["d"] >= 20]
    cr = {r["t"]: r for r in cer_rows}
    def par(t1, t2):
        if t1 in cr and t2 in cr and cr[t2]["d"] > cr[t1]["d"]:
            return fwd(cr[t1]["r"], cr[t1]["d"], cr[t2]["r"], cr[t2]["d"]), cr[t2]["r"] - cr[t1]["r"]
        return None, None
    # ---- Series a plazo constante (para el histórico y las estadísticas) ----
    H_ = {}
    H_["ipc_impl_3m"] = ipc_prom(91); H_["ipc_impl_6m"] = ipc_prom(182)
    H_["tea_fija_3m"] = fija_fit(91) if fija_fit and dmin_f <= 91 <= dmax_f else None
    H_["tea_fija_6m"] = fija_fit(182) if fija_fit and dmin_f <= 182 <= dmax_f * 1.02 else None
    for k, dd in (("real_cer_6m", 182), ("real_cer_1a", 365), ("real_cer_2a", 730)):
        H_[k] = fit(dd) if fit and dmax_c and dd <= dmax_c * 1.02 and dd >= (dmin_c or 0) * 0.9 else None
    H_["fwd_real_1a1a"] = fwd(fit(365), 365, fit(730), 730) if fit and dmax_c and dmax_c >= 715 else None
    H_["fwd_real_TZXD7_TZXD8"], H_["spread_TZXD8_TZXD7"] = par("TZXD7", "TZXD8")
    H_["fwd_real_TZX27_TZX28"], H_["spread_TZX28_TZX27"] = par("TZX27", "TZX28")
    H_["ipc_mes_1"] = mensual[0]["ipc"] if mensual else None
    # ---- Hard dollar ----
    hd = []
    for x in inst.get("hd", []):
        p, ptipo = pick(px.get(x["ticker"]))
        if not p: continue
        try: r_ = hd_bono(x, p, liq)
        except Exception as e: r_ = None; avisos.append(f"{x['ticker']}: {e}")
        if r_: hd.append(dict(r_, t=x["ticker"][:-1] if x["ticker"].endswith("D") else x["ticker"], nombre=x["nombre"], ley=x["ley"], v=x["vence"], p=p, pt=ptipo, ok=x.get("verificado", True)))
    hd.sort(key=lambda r: r["dur"])
    def fwd_d(a, b): return (((1 + b["tir"] / 100) ** b["dur"] / (1 + a["tir"] / 100) ** a["dur"]) ** (1 / (b["dur"] - a["dur"])) - 1) * 100
    fw_hd = []
    for ley in ("local", "NY"):
        g = [r for r in hd if r["ley"] == ley]
        for a, b in zip(g, g[1:]):
            if b["dur"] - a["dur"] > 0.15:
                fw_hd.append({"de": a["t"], "a": b["t"], "ley": ley, "dur_de": a["dur"], "dur_a": b["dur"], "fwd": fwd_d(a, b), "spread": b["tir"] - a["tir"]})
    hb = {r["t"]: r for r in hd}
    def hpair(t1, t2):
        if t1 in hb and t2 in hb and hb[t2]["dur"] > hb[t1]["dur"]: return fwd_d(hb[t1], hb[t2]), hb[t2]["tir"] - hb[t1]["tir"]
        return None, None
    for t in ("AO27", "AO28", "AO29", "GD30", "GD35", "GD38", "GD41"):
        H_["tir_" + t] = hb[t]["tir"] if t in hb else None
    H_["fwd_AO27_AO28"], H_["spread_AO28_AO27"] = hpair("AO27", "AO28")
    H_["fwd_AO28_AO29"], H_["spread_AO29_AO28"] = hpair("AO28", "AO29")
    H_["fwd_GD30_GD35"], H_["spread_GD35_GD30"] = hpair("GD30", "GD35")
    H_["spread_AL30_GD30"] = hb["AL30"]["tir"] - hb["GD30"]["tir"] if "AL30" in hb and "GD30" in hb else None
    rem = inst["rem"]
    return {"fecha": hoy.isoformat(), "hd": hd, "fwd_hd": fw_hd, "mensual": mensual, "fwd_cer": fw_cer, "fwd_fija": fw_fija, "series": H_,"hora": datetime.now().strftime("%d/%m/%Y %H:%M:%S"), "liq": liq.isoformat(), "fuente_precios": src,
            "offline": OFFLINE, "avisos": avisos, "bcra": bc, "cer_ratio": ratio, "tamar_hoy": tamar_hoy,
            "fija": fix, "cer": cer_rows, "curva_cer": "ajustada a+b·ln(días), 3m-2a" if fit else "interpolada par a par", "tamar": tam, "rem": rem,
            "calendario": [c for c in inst["calendario"] if c[0] >= hoy.isoformat()]}

# ---------------- Servidor ----------------
_cache = {"t": 0, "data": None}; _lock = threading.Lock()
def get_data(force=False):
    with _lock:
        if force or not _cache["data"] or time.time() - _cache["t"] > REFRESH - 2:
            try:
                _cache["data"] = compute()
            except Exception as e:
                d = _cache["data"] or {}
                d = dict(d, avisos=(d.get("avisos") or []) + [f"Error al calcular: {e}"])
                _cache["data"] = d
            _cache["t"] = time.time()
        return _cache["data"]

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body, ctype):
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path.startswith("/data.json"):
            self.send(json.dumps(get_data("force" in self.path), ensure_ascii=False).encode(), "application/json; charset=utf-8")
        elif self.path in ("/", "/index.html"):
            with open(os.path.join(BASE, "dashboard.html"), "rb") as f: self.send(f.read(), "text/html; charset=utf-8")
        else:
            self.send_response(404); self.end_headers()

if __name__ == "__main__":
    if "--json" in sys.argv:
        print(json.dumps(compute(), ensure_ascii=False, indent=1)); sys.exit()
    if "--out" in sys.argv:  # modo web: escribe el JSON que lee la página publicada
        out = sys.argv[sys.argv.index("--out") + 1]
        d = compute(); d["generado_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(out, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
        print("OK", out, "| precios:", d["fuente_precios"], "| avisos:", d["avisos"])
        print("BCRA", d["bcra"], "| ratio CER", round(d["cer_ratio"], 6), "| liq", d["liq"])
        for r in d["fija"]: print("FIJA", r["t"], r["d"], r["p"], r["pt"], "TEA", round(r["tea"], 2), "real", round(r["r"], 2), "par", round(r["r_par"], 2), "BE", round(r["be"], 2), "BEm_cer", round(r["bem_cer"], 3), "IPCm", r["ipc_m"] and round(r["ipc_m"], 3), r.get("ipc_desde"), r.get("ipc_hasta"))
        for r in d.get("hd", []): print("HD", r["t"], r["p"], "TIR", round(r["tir"], 2), "dur", round(r["dur"], 2), "res", r["residual"], "corr", round(r["corrido"], 3))
        for r in d["cer"]: print("CER", r["t"], r["d"], r["p"], r["pt"], "VT", round(r["vt"], 3), "real", round(r["r"], 2), "fit", r["r_fit"] and round(r["r_fit"], 2))
        sys.exit()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    url = f"http://localhost:{PORT}"
    print(f"Monitor corriendo en {url}  (Ctrl+C para cortar)")
    print("Precios:", "1816" if API_URL and API_USER and not OFFLINE else ("referencia" if OFFLINE else "data912"))
    threading.Timer(1, lambda: webbrowser.open(url)).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass

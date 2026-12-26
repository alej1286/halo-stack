"""Plazos y pagos: fechas limite, citas y cobros que salen de tu memoria (datos ya comprobados, con su fuente).

- Plazos: un dato con una fecha futura y una palabra de plazo o cita ("vence", "hasta el", "fecha limite", "cita",
  "audiencia", "entrevista", "deadline"...). Halo avisa 7 dias antes, 2 dias antes y el mismo dia (una vez cada uno).
- Pagos del mes: un dato que dice que pagas algo "el dia 8" (pago automatico, prestamo, renta...). Sale en el
  resumen de la manana el dia que toca y el dia antes.
Todo sale de la memoria: nada se adivina. Lo ya avisado se guarda en HaloStack/plazos.json."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
PALABRAS_PLAZO = re.compile(
    r"\b(vence|vencimiento|vencera|hasta el|antes del|fecha limite|limite|plazo|deadline|due|cita|citado|citada|"
    r"audiencia|entrevista|biometri|presentarse|reportarse|check-?in|inscribirse|renovar|renovacion|expira|"
    r"caduca|tiene hasta|debe|tienes que|programad[ao])", re.I)
PALABRAS_PAGO = re.compile(r"\b(paga|pago|pagos|cobra|cobro|cargo|autopay|pago automatico|renta|prestamo|cuota)\b",
                           re.I)
AVISOS = (7, 2, 0)
# un pago que se repite cada mes y un cobro ya hecho con fecha (para estimar el proximo)
RECURRENTE = re.compile(r"\b(prestamo|autopay|pago automatico|al mes|mensual|plan de pago|seguro de auto|cuota)\b")
COBRO_HECHO = re.compile(r"\b(paga|pago|pagos|se cargo|se cargaron|cargo|cobro|cobraron|debito)\b")


def _plano(t: str) -> str:
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()


def fechas(texto: str) -> list[date]:
    """Fechas de un texto: 31/01/2027 (dia/mes), 2027-01-31 y "31 de enero de 2027"."""
    t = _plano(texto)
    out = []
    for d, m, a in re.findall(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t):
        try:
            out.append(date(int(a), int(m), int(d)))
        except ValueError:
            pass
    for a, m, d in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", t):
        try:
            out.append(date(int(a), int(m), int(d)))
        except ValueError:
            pass
    for d, mes, a in re.findall(r"\b(\d{1,2}) de (" + "|".join(MESES) + r") (?:de |del )?(\d{4})\b", t):
        try:
            out.append(date(int(a), MESES.index(mes) + 1, int(d)))
        except ValueError:
            pass
    return out


def plazos(recuerdos: list[dict], hoy: date | None = None, dias: int = 60) -> list[dict]:
    """Los plazos de los proximos `dias` dias, el mas cercano primero: {fecha, faltan, texto, id, ref}."""
    hoy = hoy or date.today()
    out, vistos = [], set()
    for r in recuerdos:
        t = r.get("texto") or ""
        if not PALABRAS_PLAZO.search(_plano(t)):
            continue
        for f in fechas(t):
            faltan = (f - hoy).days
            if 0 <= faltan <= dias and (f, t) not in vistos:
                vistos.add((f, t))
                out.append({"fecha": f.isoformat(), "faltan": faltan, "texto": t, "id": r.get("id"),
                            "ref": r.get("ref") or ""})
    return sorted(out, key=lambda x: (x["faltan"], x["texto"]))


def pagos_del_mes(recuerdos: list[dict], hoy: date | None = None) -> list[dict]:
    """Pagos que dicen un dia del mes ("paga ... el dia 8") y tocan hoy o manana."""
    hoy = hoy or date.today()
    manana = hoy + timedelta(days=1)
    out = []
    for r in recuerdos:
        t = r.get("texto") or ""
        p = _plano(t)
        if not PALABRAS_PAGO.search(p):
            continue
        # "el dia 8" o "el dia 27 de cada mes" (no "el dia 27 de enero": eso es una fecha, no un pago del mes)
        m = re.search(r"\b(?:el )?dia (\d{1,2})\b(?! de (?:" + "|".join(MESES) + r"))", p)
        if not m:
            continue
        dia = int(m.group(1))
        if dia == hoy.day:
            out.append({"cuando": "hoy", "dia": dia, "texto": t, "id": r.get("id")})
        elif dia == manana.day:
            out.append({"cuando": "mañana", "dia": dia, "texto": t, "id": r.get("id")})
    return out


def _clave(p: dict) -> str:
    return hashlib.sha1(f"{p['fecha']}|{p['texto']}".encode()).hexdigest()[:16]


def por_avisar(lista: list[dict], carpeta: Path) -> list[dict]:
    """Los plazos que hoy tocan aviso (7 dias, 2 dias o el mismo dia) y todavia no se avisaron. Los marca."""
    ruta = Path(carpeta) / "plazos.json"
    try:
        hechos = json.loads(ruta.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        hechos = {}
    out = []
    for p in lista:
        marca = next((a for a in AVISOS if p["faltan"] == a), None)
        if marca is None:
            continue
        k = f"{_clave(p)}:{marca}"
        if k in hechos:
            continue
        hechos[k] = p["fecha"]
        out.append(p)
    hoy = date.today().isoformat()
    hechos = {k: v for k, v in hechos.items() if v >= hoy}  # lo vencido se olvida
    ruta.write_text(json.dumps(hechos, ensure_ascii=False), encoding="utf-8")
    return out


def cuando(faltan: int) -> str:
    return "hoy" if faltan == 0 else "mañana" if faltan == 1 else f"en {faltan} días"


def leer_recuerdos(mem) -> list[dict]:
    """Solo datos comprobados (lo por confirmar no avisa)."""
    with mem._lock:
        return [dict(f) for f in mem.db.execute(
            "SELECT id, texto, ref FROM recuerdos WHERE confianza != 'por_confirmar'")]


def proximos(recuerdos: list[dict], hoy: date | None = None, dias: int = 7) -> list[dict]:
    """Plazos con fecha y pagos de cada mes ("el dia 8") que caen en los proximos `dias` dias, el mas cercano
    primero: {fecha (date), texto, tipo: 'plazo'|'pago'}."""
    hoy = hoy or date.today()
    out = [{"fecha": date.fromisoformat(p["fecha"]), "texto": p["texto"], "tipo": "plazo"}
           for p in plazos(recuerdos, hoy, dias)]
    for r in recuerdos:
        t = r.get("texto") or ""
        p = _plano(t)
        if not PALABRAS_PAGO.search(p):
            continue
        m = re.search(r"\b(?:el )?dia (\d{1,2})\b(?! de (?:" + "|".join(MESES) + r"))", p)
        if not m:
            continue
        dia = int(m.group(1))
        for k in range(dias + 1):
            f = hoy + timedelta(days=k)
            fin_de_mes = (f + timedelta(days=1)).day == 1
            if f.day == dia or (fin_de_mes and dia > f.day):  # "el dia 31" en un mes de 30 cae el 30
                out.append({"fecha": f, "texto": t, "tipo": "pago"})
                break
    # pagos de cada mes sin "dia N" escrito, pero con la fecha del ultimo cobro (prestamo, autopay, seguro, plan de
    # pago): el proximo cae el mismo dia del mes siguiente. Se dice como ESTIMADO, con el ultimo cobro como prueba.
    dias_fijos = {x["fecha"].day for x in out if x["tipo"] == "pago"}
    for r in recuerdos:
        t = r.get("texto") or ""
        p = _plano(t)
        if not (RECURRENTE.search(p) and COBRO_HECHO.search(p)):
            continue
        pasadas = [f for f in fechas(t) if 0 < (hoy - f).days <= 40]
        if not pasadas:
            continue
        ultimo = max(pasadas)
        mes, anio = (ultimo.month % 12) + 1, ultimo.year + (ultimo.month == 12)
        try:
            prox = date(anio, mes, ultimo.day)
        except ValueError:  # 31 de un mes que no lo tiene: el ultimo dia
            prox = date(anio, mes + 1, 1) - timedelta(days=1) if mes < 12 else date(anio, 12, 31)
        if 0 <= (prox - hoy).days <= dias and prox.day not in dias_fijos:
            out.append({"fecha": prox, "texto": t, "tipo": "estimado", "ultimo": ultimo})
    return sorted(out, key=lambda x: (x["fecha"], x["texto"]))

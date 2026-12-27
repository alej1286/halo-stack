"""Habitos: cada noche (con la PC tranquila) aprende tus rutinas a partir de datos reales.

- Correos que llegan cada mes (facturas, estados de cuenta, nomina...): remitente y dia de siempre.
  Con eso el asistente te avisa si este mes no llego ("lo que estas esperando").
- De tus conversaciones con Halo: que sueles preguntar o hacer y cuando. Solo se guarda un habito si
  se repite de verdad (al menos 3 veces); el modelo propone y el codigo comprueba.
- Se guardan en tu memoria (tipo "habito") y en ~/HaloStack/habitos.json.
"""
from __future__ import annotations

import asyncio
import email.utils
import json
import logging
import re
import statistics
import time
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

log = logging.getLogger("cerebro")
DIAS = ["lun", "mar", "mie", "jue", "vie", "sab", "dom"]
VACIAS = {"que", "como", "cual", "cuando", "donde", "para", "por", "con", "una", "uno", "los", "las", "del",
          "mis", "tus", "este", "esta", "esto", "eso", "tengo", "tiene", "hay", "dime", "sobre", "usuario",
          "suele", "sueles", "preguntar", "pregunta", "dias", "veces", "habito", "siempre"}


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def leer(carpeta: Path) -> dict:
    try:
        return json.loads((Path(carpeta) / "habitos.json").read_text("utf-8"))
    except Exception:
        return {}


def _guardar(carpeta: Path, datos: dict):
    ruta = Path(carpeta) / "habitos.json"
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(ruta)


# ---------------------------------------------------------------------------- correos de cada mes
async def correos_mensuales(h, dias: int = 120) -> list[dict]:
    """Remitentes que te escriben ~el mismo dia de cada mes (al menos 3 meses distintos)."""
    r = await h.google.api("GET", f"{h.GMAIL}/messages", params={
        "q": f"newer_than:{dias}d -category:promotions -category:social -category:forums", "maxResults": 250})
    ids = [m["id"] for m in r.json().get("messages", [])]
    limite = asyncio.Semaphore(8)  # pocas a la vez: no satura ni la red ni la cuota de Google

    async def cabecera(i):
        async with limite:
            m = (await h.google.api("GET", f"{h.GMAIL}/messages/{i}", params={
                "format": "metadata", "metadataHeaders": ["From", "Date"]})).json()
            return {x["name"]: x["value"] for x in m.get("payload", {}).get("headers", [])}

    cabeceras = await asyncio.gather(*[cabecera(i) for i in ids], return_exceptions=True)
    por_remitente: dict[str, list[datetime]] = defaultdict(list)
    nombres: dict[str, str] = {}
    for c in cabeceras:
        if not isinstance(c, dict) or not c.get("From") or not c.get("Date"):
            continue
        nombre, correo = email.utils.parseaddr(c["From"])
        try:
            fecha = email.utils.parsedate_to_datetime(c["Date"])
        except (TypeError, ValueError):
            continue
        correo = correo.lower()
        por_remitente[correo].append(fecha)
        nombres.setdefault(correo, nombre or correo)
    salida = []
    for correo, fechas in por_remitente.items():
        meses = {}
        for f in sorted(fechas):
            meses.setdefault(f.strftime("%Y-%m"), f.day)  # el primero de cada mes
        if len(meses) < 3:
            continue
        dias_mes = list(meses.values())
        if max(dias_mes) - min(dias_mes) > 6:  # no llega en una fecha fija
            continue
        salida.append({"remitente": nombres[correo], "correo": correo, "dia": int(statistics.median(dias_mes)),
                       "meses": len(meses)})
    return sorted(salida, key=lambda x: -x["meses"])[:15]


# ---------------------------------------------------------------------------- rutinas en el chat
PROMPT = """Estas son preguntas que el usuario le hizo a su asistente en el ultimo mes (dia, hora | pregunta).
Encuentra RUTINAS que se repiten: cosas que pregunta o pide seguido, o en el mismo dia/hora.
Reglas: cada rutina debe verse al menos 3 veces en la lista; no inventes; escribe en espanol, en tercera
persona ("El usuario suele..."), corto. Para cada una da 1 a 3 palabras clave que aparecen en esas preguntas.
Si no hay rutinas claras, devuelve la lista vacia.

{lineas}

Responde SOLO JSON: {{"habitos": [{{"texto": "...", "palabras": ["...", "..."]}}]}}"""


def _comprobar(habito: dict, preguntas: list[str], minimo: int = 3) -> bool:
    """El codigo verifica lo que propuso el modelo: alguna palabra clave aparece en >= 3 preguntas."""
    claves = [_plano(p).strip() for p in habito.get("palabras", []) if isinstance(p, str)]
    claves = [c for c in claves if len(c) > 3 and c not in VACIAS]
    planas = [_plano(p) for p in preguntas]
    return any(sum(1 for p in planas if re.search(rf"\b{re.escape(c)}", p)) >= minimo for c in claves)


async def rutinas_del_chat(estado, dias: int = 30) -> list[str]:
    desde = time.time() - dias * 86400
    filas = [f for f in estado.mem.historial(400) if f["ts"] >= desde and f["origen"] != "aviso"
             and len(f["pregunta"] or "") > 3]
    if len(filas) < 8:
        return []
    preguntas = [f["pregunta"] for f in filas]
    lineas = "\n".join(f"{DIAS[datetime.fromtimestamp(f['ts']).weekday()]} "
                       f"{datetime.fromtimestamp(f['ts']):%H:%M} | {f['pregunta'][:100]}" for f in reversed(filas))
    crudo = await estado.asistente.completar(PROMPT.format(lineas=lineas[:12000]), max_tokens=500, formato="json")
    try:
        d = json.loads(re.search(r"\{.*\}", crudo, re.S).group(0))
    except Exception:
        return []
    return [str(h["texto"]).strip() for h in d.get("habitos", [])
            if isinstance(h, dict) and h.get("texto") and _comprobar(h, preguntas)][:6]


# lo que se pregunta para probar a Halo o de pasada no es una rutina que valga recordar
BANAL = re.compile(r"\b(oir|oirlo|oye|escucha|escucharlo|me escuchas|calculos?|calcula|matematic|hora es|"
                   r"probar|prueba)\b")


def es_banal(t: str) -> bool:
    return bool(BANAL.search(_plano(t)))


def _pal(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", _plano(t)) if w not in ("usuario", "suele", "sobre", "preguntar",
                                                                        "consultar", "revisar", "pedir")}


def ya_esta(t: str, existentes: list[str]) -> bool:
    """El mismo habito con otras palabras ("suele pedir informacion de su pedido" = "suele consultar el estado de su
    pedido"): comparten un tercio o mas de las palabras con contenido."""
    a = _pal(t)
    return bool(a) and any(len(a & (b := _pal(e))) / max(1, min(len(a), len(b))) >= 0.33 for e in existentes)


# ---------------------------------------------------------------------------- todo junto
async def aprender(estado) -> dict:
    t0 = time.perf_counter()
    datos = leer(estado.cfg.carpeta)
    h = estado.herramientas
    if h is not None and h.google.conectada:
        try:
            datos["mensuales"] = await correos_mensuales(h)
        except Exception as e:
            log.warning("[habitos] correos: %s", e)
    try:
        datos["rutinas"] = await rutinas_del_chat(estado)
    except Exception as e:
        log.warning("[habitos] chat: %s", e)
    datos["actualizado"] = time.time()
    _guardar(estado.cfg.carpeta, datos)
    # a la memoria: asi el asistente los usa al responder (la memoria evita duplicados)
    textos = [f"El usuario suele recibir un correo de {m['remitente']} cerca del dia {m['dia']} de cada mes"
              for m in datos.get("mensuales", [])[:8]] + list(datos.get("rutinas", []))
    with estado.mem._lock:
        existentes = [f[0] for f in estado.mem.db.execute("SELECT texto FROM recuerdos WHERE tipo='habito'")]
    for t in textos:
        if es_banal(t) or ya_esta(t, existentes):
            continue  # "suele preguntar si lo oye" no es un habito util; el mismo con otras palabras tampoco
        existentes.append(t)
        try:
            await estado.mem.agregar(t, origen="habitos", tipo="habito")
        except Exception as e:
            log.warning("[habitos] memoria: %s", e)
    log.info("[habitos] %s mensuales, %s rutinas en %.1f s", len(datos.get("mensuales", [])),
             len(datos.get("rutinas", [])), time.perf_counter() - t0)
    return datos

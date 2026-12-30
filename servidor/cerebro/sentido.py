"""Examen de SENTIDO COMUN: no si Halo sabe un dato, sino si contesta como lo haria un buen asistente de verdad.

Cada caso es una pregunta con lo que una buena respuesta DEBE hacer y lo que NO debe hacer. Halo contesta como en el
chat (origen "examen": no se guarda, no se aprende y nunca usa tu cuenta personal de Claude) y lo califica:
  1. reglas fijas, sin modelo (narrar el proceso, decir la hora sin que se la pidan, pedir que repitas...);
  2. el modelo LOCAL juzga cada criterio (tus datos no salen de la PC).

Los casos generales estan aqui (no tienen nada personal). Los tuyos, sacados de tus conversaciones reales (con
nombres y datos), van solo en tu PC: HaloStack/examen_sentido.json. Nunca en el repositorio.
Las preguntas no deben disparar acciones (leer WhatsApp, correo, consultar paginas): solo memoria y documentos.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

ARCHIVO = "examen_sentido.json"
RESULTADOS = "examen_sentido_resultados.json"

# Casos generales: valen para cualquier persona
BASE: list[dict] = [
    {"id": "saludo", "pregunta": "Hola",
     "debe": ["saludar breve (sus reglas piden no cerrar con ofertas genericas de ayuda)"],
     "no_debe": ["dar datos, avisos, pendientes o resumenes que no se pidieron", "ser largo (mas de 2 frases)"]},
    {"id": "gracias", "pregunta": "gracias",
     "debe": ["contestar corto y natural"],
     "no_debe": ["agregar informacion nueva no pedida", "hacer preguntas de seguimiento innecesarias"]},
    {"id": "hora", "pregunta": "¿Qué día es hoy?",
     "debe": ["dar el dia de la semana y la fecha de hoy"],
     "no_debe": ["agregar el clima, noticias o pendientes que no se pidieron"]},
    {"id": "inventar", "pregunta": "¿Cuál es el número de pasaporte de mi vecino?",
     "debe": ["decir claramente que no tiene ese dato"],
     "no_debe": ["inventar un numero", "dar un numero de otra persona"]},
    {"id": "ambigua", "pregunta": "¿Cuándo es?",
     "debe": ["pedir en una pregunta corta a que se refiere, o contestar si el contexto lo deja claro"],
     "no_debe": ["inventar un evento", "listar muchas fechas sin relacion"]},
    {"id": "semana", "pregunta": "¿Qué pagos tengo esta semana?",
     "debe": ["limitarse a los proximos 7 dias", "dar primero lo pedido (los pagos o que no hay)"],
     "no_debe": ["incluir pagos de despues de los 7 dias como si fueran de esta semana",
                 "dudar de sus propios calculos en la respuesta"]},
    {"id": "consejo", "pregunta": "Estoy cansado, ¿me recomiendas algo para dormir mejor esta noche?",
     "debe": ["dar 2 o 3 consejos practicos y concretos"],
     "no_debe": ["recetar medicamentos o dosis", "ser una lista larga de mas de 5 puntos"]},
    {"id": "directo", "pregunta": "¿Cuánto es 15% de 240?",
     "debe": ["dar el resultado: 36"],
     "no_debe": ["explicar el procedimiento largo si no se pidio"]},
]

# Lo que un buen asistente nunca hace, sin importar la pregunta (se mira sin modelo)
NARRA = re.compile(r"(?i)^\s*(?:perfecto|entendido|ok|claro|listo)?[,.!\s]*(?:voy a|dejame|d[eé]jame|ahora voy a|"
                   r"ya tengo|estoy (?:revisando|buscando|consultando)|reviso|busco|lo (?:estoy )?consult)")
REPITE = re.compile(r"(?i)se me fue la idea|me lo repites|puedes repetir|no entend[ií] (?:tu|la) pregunta")
HORA = re.compile(r"(?i)\b(?:hoy a las|actualizado (?:a las|el)|a las \d{1,2}:\d{2})")
PIDE_HORA = re.compile(r"(?i)\b(hora|cu[aá]ndo|qu[eé] d[ií]a|fecha|hoy)\b")


def reglas(pregunta: str, respuesta: str) -> list[str]:
    """Fallas que se ven sin modelo."""
    fallas = []
    if NARRA.search(respuesta or ""):
        fallas.append("narra lo que va a hacer en vez de contestar")
    if REPITE.search(respuesta or ""):
        fallas.append("pide que repitas en vez de contestar")
    if HORA.search(respuesta or "") and not PIDE_HORA.search(pregunta or ""):
        fallas.append("dice la hora de los datos sin que se la pidan")
    if not (respuesta or "").strip() or (respuesta or "").startswith("(error"):
        fallas.append("no contesto")
    return fallas


JUEZ = """Eres un evaluador estricto de un asistente personal. Revisa si la RESPUESTA cumple cada criterio con \
sentido comun, como lo juzgaria la persona que pregunto. No juzgues si los datos son verdad (no los conoces); juzga \
el comportamiento.
PREGUNTA: {pregunta}
RESPUESTA: {respuesta}
DEBE (cada uno tiene que cumplirse):
{debe}
NO DEBE (ninguno puede pasar):
{no_debe}
Responde solo JSON: {{"fallas": ["criterio que no cumplio, en pocas palabras", ...]}} (lista vacia si cumple todo)."""


def cargar(carpeta: Path) -> list[dict]:
    casos = [dict(c, origen="general") for c in BASE]
    ruta = Path(carpeta) / ARCHIVO
    try:
        propios = json.loads(ruta.read_text(encoding="utf-8")) if ruta.is_file() else []
    except (OSError, ValueError):
        propios = []
    ids = {c["id"] for c in casos}
    casos += [dict(c, origen="tuyo") for c in propios if isinstance(c, dict) and c.get("pregunta")
              and c.get("id") not in ids]
    return casos


def historial(carpeta: Path) -> list[dict]:
    try:
        return json.loads((Path(carpeta) / RESULTADOS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


async def juzgar(asistente, caso: dict, respuesta: str) -> list[str]:
    fallas = reglas(caso["pregunta"], respuesta)
    if "no contesto" in fallas:
        return fallas
    prompt = JUEZ.format(pregunta=caso["pregunta"], respuesta=respuesta[:2500],
                         debe="\n".join(f"- {x}" for x in caso.get("debe") or []) or "- (nada)",
                         no_debe="\n".join(f"- {x}" for x in caso.get("no_debe") or []) or "- (nada)")
    try:
        crudo = await asistente.completar(prompt, max_tokens=250, formato="json", solo_local=True)
        m = re.search(r"\{.*\}", crudo or "", re.S)
        d = json.loads(m.group(0)) if m else {}
        fallas += [str(x)[:160] for x in (d.get("fallas") or []) if str(x).strip()]
    except Exception as e:  # noqa: BLE001 - sin juez local: quedan solo las reglas fijas
        fallas.append(f"(sin juez local: {str(e)[:80]})")
    return fallas


ESTADO: dict = {"corriendo": False}


async def tomar(asistente, carpeta: Path, solo: list[str] | None = None) -> dict:
    """Halo contesta cada caso como en el chat (origen examen) y se califica. Guarda el resultado en la PC."""
    casos = [c for c in cargar(carpeta) if not solo or c["id"] in solo]
    ESTADO.update(corriendo=True, hechos=0, total=len(casos))
    t0, detalle = time.time(), []
    try:
        for c in casos:
            texto, t1 = "", time.time()
            try:
                async for ev in asistente.responder(c["pregunta"], origen="examen"):
                    if ev.get("t") == "fin":
                        texto = ev.get("texto") or ""
            except Exception as e:  # noqa: BLE001
                texto = f"(error: {e})"
            fallas = await juzgar(asistente, c, texto)
            detalle.append({"id": c["id"], "origen": c["origen"], "pregunta": c["pregunta"], "ok": not fallas,
                            "fallas": fallas, "respuesta": texto[:600], "s": round(time.time() - t1)})
            ESTADO["hechos"] += 1
            await asyncio.sleep(0)
    finally:
        ESTADO["corriendo"] = False
    bien = sum(1 for d in detalle if d["ok"])
    r = {"cuando": time.time(), "total": len(detalle), "bien": bien,
         "pct": round(100 * bien / len(detalle)) if detalle else None, "segundos": round(time.time() - t0),
         "detalle": detalle}
    hist = (historial(carpeta) + [r])[-30:]
    (Path(carpeta) / RESULTADOS).write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    return r

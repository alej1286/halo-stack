"""Examen nocturno del buscador: ¿encuentra la memoria el dato correcto cuando preguntas con otras palabras?

Un modelo escribe, a partir de un dato tuyo comprobado, la pregunta que harias para saberlo PERO con otras palabras
(sinonimos, sin copiar las del dato: asi se prueba que busca por significado y no solo por palabras). Se guardan en
tu PC (HaloStack/examen_busqueda.json, nunca en el repositorio), hasta 50. Cada noche se busca cada una como busca
Halo al contestar y se cuenta cuantas traen su dato entre los 6 primeros. Si baja mas de 8 puntos o queda bajo 75%,
te avisa: un cambio empeoro la busqueda (como paso el 26/12 con el grafo: de 88% a 65%)."""
from __future__ import annotations

import json
import logging
import random
import re
import time
import unicodedata
from pathlib import Path

from .examen import _elegibles

log = logging.getLogger("cerebro")

ARCHIVO = "examen_busqueda.json"
RESULTADOS = "examen_busqueda_resultados.json"
CUANTAS = 50

PROMPT = """Con SOLO este dato, escribe la pregunta corta y natural, en primera persona, que el usuario le haria a \
su asistente para saberlo, PERO con otras palabras: usa sinonimos o como lo diria en la calle, y no copies las \
palabras importantes del dato (ni nombres propios). Tiene que entenderse sola, sin "ese", "esa", "eso" ni "ese \
documento" (di de que se trata), y no puede contestarse con si o no.
Responde solo JSON: {{"pregunta": "..."}}

Dato: {dato}"""


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", t))


def cargar(carpeta) -> list[dict]:
    try:
        return json.loads((Path(carpeta) / ARCHIVO).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def historial(carpeta) -> list[dict]:
    try:
        return json.loads((Path(carpeta) / RESULTADOS).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


# "¿que dice ese documento?", "¿cuando se firmo eso?": no se entienden solas (ni una persona sabria cual)
AMBIGUA = re.compile(r"\b(ese|esa|eso|esos|esas|este|esta|esto|aquel|aquella|dicho|dicha|mencionad[oa]s?|"
                     r"anterior|lo de|el mismo|la misma)\b")


def ambigua(pregunta: str) -> bool:
    p = re.sub(r"\b(este|esta) (mes|semana|ano|año|noche|lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b",
               "", _plano(pregunta))
    return bool(AMBIGUA.search(p)) or len(p.split()) < 4


def _copia_demasiado(pregunta: str, dato: str) -> bool:
    """Si la pregunta repite casi todas sus palabras largas del dato, no prueba la busqueda por significado."""
    largas = [w for w in _plano(pregunta).split() if len(w) > 4]
    if not largas:
        return True
    d = set(_plano(dato).split())
    return sum(w in d for w in largas) / len(largas) > 0.6


def _mismo_dato(a: str, b: str) -> bool:
    """Otro recuerdo que dice lo mismo ("trabaja en X" guardado dos veces) tambien es encontrar el dato."""
    wa = {w for w in _plano(a).split() if len(w) > 3}
    wb = {w for w in _plano(b).split() if len(w) > 3}
    return bool(wb) and len(wa & wb) / len(wb) >= 0.8


async def generar(mem, completar, carpeta, cuantas: int = CUANTAS) -> list[dict]:
    actuales = cargar(carpeta)
    vivos = {f["id"] for f in _elegibles(mem)}
    actuales = [p for p in actuales if p.get("manual") or (p.get("dato_id") in vivos and not ambigua(p["pregunta"]))]
    usados = {p.get("dato_id") for p in actuales}
    candidatos = [f for f in _elegibles(mem) if f["id"] not in usados]
    random.Random(len(candidatos)).shuffle(candidatos)
    intentos = 0
    for f in candidatos:
        if len(actuales) >= cuantas or intentos >= cuantas:
            break  # tope de llamadas por noche: lo que falte se completa la proxima
        intentos += 1
        try:
            crudo = await completar(PROMPT.format(dato=f["texto"]))
            m = re.search(r"\{.*\}", crudo or "", re.S)
            pregunta = str((json.loads(m.group(0)) if m else {}).get("pregunta") or "").strip()
        except Exception as e:  # noqa: BLE001
            log.info("[examen-busqueda] no pude armar una pregunta: %s", str(e)[:100])
            continue
        if len(pregunta) < 8 or ambigua(pregunta) or _copia_demasiado(pregunta, f["texto"]):
            continue
        actuales.append({"pregunta": pregunta, "dato_id": f["id"], "dato": f["texto"]})
    (Path(carpeta) / ARCHIVO).write_text(json.dumps(actuales, ensure_ascii=False, indent=1), encoding="utf-8")
    return actuales


async def tomar(mem, carpeta, k: int = 6) -> dict:
    preguntas = cargar(carpeta)
    t0 = time.time()
    bien, fallas = 0, []
    for p in preguntas:
        try:
            r, _ = await mem.buscar_hibrido(p["pregunta"], k, pesos={})  # pesos={}: no cuenta como uso
        except Exception as e:  # noqa: BLE001
            r = []
            log.info("[examen-busqueda] %s", str(e)[:100])
        if any(x["id"] == p["dato_id"] or _mismo_dato(x.get("texto", ""), p["dato"]) for x in r):
            bien += 1
        else:
            fallas.append({"pregunta": p["pregunta"], "dato": p["dato"][:160]})
    res = {"cuando": time.time(), "total": len(preguntas), "bien": bien,
           "pct": round(100 * bien / len(preguntas)) if preguntas else None, "fallas": fallas[:10],
           "segundos": round(time.time() - t0, 1)}
    hist = (historial(carpeta) + [res])[-30:]
    (Path(carpeta) / RESULTADOS).write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def empeoro(hist: list[dict]) -> bool:
    if not hist or hist[-1].get("pct") is None or hist[-1].get("total", 0) < 10:
        return False
    ult = hist[-1]["pct"]
    previas = [h["pct"] for h in hist[:-1] if h.get("pct") is not None and h.get("total", 0) >= 10]
    return ult < 75 or (bool(previas) and ult < previas[-1] - 8)


def aviso(r: dict) -> tuple[str, str]:
    lineas = [f"- {f['pregunta']}" for f in r["fallas"][:5]]
    return (f"🛠️ Examen del buscador: {r['bien']} de {r['total']} ({r['pct']}%)",
            "La memoria encontró menos datos que antes con preguntas dichas con otras palabras. Algunas que no "
            "encontró:\n" + "\n".join(lineas))

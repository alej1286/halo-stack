"""Examen nocturno: preguntas de control con respuesta conocida, para saber si Halo contesta peor despues de un cambio.

Las preguntas salen de datos tuyos ya comprobados (con su fuente). Un modelo escribe la pregunta y las palabras
exactas que debe tener la respuesta, y cada palabra se comprueba en el dato (si no esta, la pregunta no entra: el
examen no puede inventar). Se guardan en tu PC (HaloStack/examen.json), nunca en el repositorio, y puedes editarlas.

Cada noche Halo contesta todas como contesta en el chat, pero sin guardarlas en el historial ni aprender de ellas.
Si saca menos que la vez anterior (o menos de 80%), te avisa en Ajustes con las que fallo.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
import unicodedata
from pathlib import Path

log = logging.getLogger("cerebro")

ARCHIVO = "examen.json"
RESULTADOS = "examen_resultados.json"
CUANTAS = 20

PROMPT = """Con SOLO este dato, escribe una pregunta corta y natural, en primera persona, que el usuario le haria \
a su asistente para saber ese dato. Tiene que entenderse sola (sin "que mencionas", "esa nota", "anterior") y no \
puede contestarse con si o no. Y la respuesta clave: de 1 a 3 nombres, fechas, montos o lugares EXACTOS copiados del \
dato (cada uno de 1 a 4 palabras) que una respuesta correcta tiene que decir. No inventes nada que no este en el dato.
Responde solo JSON: {{"pregunta": "...", "clave": ["...", "..."]}}

Dato: {dato}"""


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w/.$%-]", " ", t)).strip()


def _formas(clave: str) -> list[str]:
    """Una clave con fecha vale escrita de varias formas (10/09/2021 = 10 de septiembre de 2021)."""
    out = [_plano(clave)]
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", clave.strip())
    if m:
        from .verdad import MESES  # noqa: PLC0415
        d, mes, a = int(m.group(1)), int(m.group(2)), m.group(3)
        if 1 <= mes <= 12:
            out.append(_plano(f"{d} de {MESES[mes - 1]} de {a}"))
            out.append(_plano(f"{d} de {MESES[mes - 1]} del {a}"))
    num = re.sub(r"[,$\s]", "", clave)
    if re.fullmatch(r"\d+(\.\d+)?", num):
        out.append(num)
    return out


def _esta(c: str, r: str, r_num: str) -> bool:
    if any(f and (f in r or f in r_num) for f in _formas(c)):
        return True
    # una clave larga (una direccion) vale si dice casi todas sus partes, escritas a su manera
    partes = [x for x in re.split(r"[\s,]+", _plano(c)) if len(x) > 1]
    if len(partes) >= 4 and sum(x in r for x in partes) >= 0.8 * len(partes):
        return True
    # una frase corta dicha con otra conjugacion ("no tenia corte" / "no tenias corte"): cada palabra por su raiz
    if 2 <= len(partes) <= 6:
        palabras = set(re.split(r"\s+", r))
        return all(any(p[:5] == w[:5] and abs(len(p) - len(w)) <= 3 for w in palabras) if len(p) > 3 else p in palabras
                   for p in partes)
    return False


def acierta(respuesta: str, clave: list[str]) -> tuple[bool, list[str]]:
    """(acerto, claves que faltan). Se compara sin acentos ni mayusculas; las cifras tambien sin comas ni $."""
    r = _plano(respuesta)
    r_num = re.sub(r"[,$]", "", r)
    faltan = [c for c in clave if not _esta(c, r, r_num)]
    return not faltan, faltan


MALA_PREGUNTA = re.compile(r"mencionas|anterior|esa nota|ese dato|este dato|\bel usuario\b|^¿?(es|tiene|hay|se |"
                           r"cubriria|puede|podria|existe|esta|estoy|soy)\b", re.I)


def _elegibles(mem) -> list[dict]:
    """Datos buenos para preguntar: comprobados (con fuente real), sin datos protegidos, ni muy largos."""
    with mem._lock:
        filas = [dict(f) for f in mem.db.execute(
            "SELECT id, texto, origen, ref FROM recuerdos WHERE confianza != 'por_confirmar' AND tipo='hecho' "
            "AND length(texto) BETWEEN 40 AND 260 AND instr(texto, '‹B') = 0")]
    malos = ("sin fuente", "no encontr", "deducido")
    return [f for f in filas if f["ref"] and not str(f["ref"]).startswith(malos)]


async def generar(mem, completar, carpeta: Path, cuantas: int = CUANTAS) -> list[dict]:
    """Arma (o completa) las preguntas del examen. completar(prompt) -> texto del modelo."""
    ruta = Path(carpeta) / ARCHIVO
    actuales = cargar(carpeta)
    usados = {p.get("dato_id") for p in actuales}
    vivos = {f["id"] for f in _elegibles(mem)}
    # fuera las del dato que ya no existe y las preguntas mal hechas (las que pusiste tu a mano se quedan)
    actuales = [p for p in actuales if p.get("manual") or (p.get("dato_id") in vivos
                                                            and not MALA_PREGUNTA.search(_plano(p["pregunta"])))]
    candidatos = [f for f in _elegibles(mem) if f["id"] not in usados]
    random.Random(len(candidatos)).shuffle(candidatos)
    intentos = 0
    for f in candidatos:
        if len(actuales) >= cuantas or intentos >= 2 * cuantas:
            break  # tope de llamadas al modelo por vez (lo que falte se completa la proxima)
        intentos += 1
        try:
            crudo = await completar(PROMPT.format(dato=f["texto"]))
            m = re.search(r"\{.*\}", crudo or "", re.S)
            d = json.loads(m.group(0)) if m else {}
        except Exception as e:  # noqa: BLE001
            log.info("[examen] no pude armar una pregunta: %s", str(e)[:100])
            continue
        pregunta = str(d.get("pregunta") or "").strip()
        clave = [str(c).strip() for c in (d.get("clave") or []) if str(c).strip()][:3]
        dato = _plano(f["texto"])
        if not pregunta or not clave or any(_plano(c) not in dato for c in clave):
            continue  # la clave tiene que estar tal cual en el dato: el examen no inventa
        if MALA_PREGUNTA.search(_plano(pregunta)) or any(len(c.split()) > 6 for c in clave):
            continue  # pregunta que no se entiende sola, de si o no, o clave que es una frase entera
        actuales.append({"pregunta": pregunta, "clave": clave, "dato_id": f["id"], "dato": f["texto"]})
    ruta.write_text(json.dumps(actuales, ensure_ascii=False, indent=1), encoding="utf-8")
    return actuales


def cargar(carpeta: Path) -> list[dict]:
    try:
        return json.loads((Path(carpeta) / ARCHIVO).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def historial(carpeta: Path) -> list[dict]:
    try:
        return json.loads((Path(carpeta) / RESULTADOS).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


async def tomar(asistente, carpeta: Path) -> dict:
    """Halo contesta cada pregunta como en el chat (origen "examen": no se guarda ni se aprende)."""
    preguntas = cargar(carpeta)
    t0 = time.time()
    fallas, bien = [], 0
    for p in preguntas:
        texto = ""
        try:
            async for ev in asistente.responder(p["pregunta"], origen="examen"):
                if ev.get("t") == "fin":
                    texto = ev.get("texto") or ""
        except Exception as e:  # noqa: BLE001
            texto = f"(error: {e})"
        ok, faltan = acierta(texto, p["clave"])
        if ok:
            bien += 1
        else:
            fallas.append({"pregunta": p["pregunta"], "faltan": faltan, "respuesta": texto[:300]})
    hist = historial(carpeta)
    r = {"cuando": time.time(), "total": len(preguntas), "bien": bien,
         "pct": round(100 * bien / len(preguntas)) if preguntas else None, "fallas": fallas,
         "segundos": round(time.time() - t0)}
    hist = (hist + [r])[-30:]
    (Path(carpeta) / RESULTADOS).write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    return r


def empeoro(hist: list[dict]) -> bool:
    """Avisar si la ultima nota bajo mas de 10 puntos o quedo bajo 80%."""
    if not hist or hist[-1].get("pct") is None:
        return False
    ult = hist[-1]["pct"]
    previas = [h["pct"] for h in hist[:-1] if h.get("pct") is not None]
    return ult < 80 or (bool(previas) and ult < previas[-1] - 10)


def aviso(r: dict) -> tuple[str, str]:
    """(titulo, texto) del aviso cuando empeoro."""
    lineas = [f"- {f['pregunta']} (faltó: {', '.join(f['faltan'])})" for f in r["fallas"][:5]]
    return (f"🛠️ Examen nocturno: {r['bien']} de {r['total']} ({r['pct']}%)",
            "Halo contestó peor que antes. Las que falló:\n" + "\n".join(lineas))

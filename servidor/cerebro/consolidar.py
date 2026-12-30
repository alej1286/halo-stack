"""Une los recuerdos que dicen lo mismo, o lo mismo en pedazos, en uno solo sin perder ningun dato.

Primero se buscan grupos por significado (vectores). Lo que esta contenido entero en otro recuerdo se borra sin
preguntar. Lo demas se le da a un modelo de la nube (nunca uno que entrena con tus datos) para que lo una; la union
solo se aplica si conserva todos los numeros, marcadores protegidos, enlaces y nombres de los originales y no trae
nada nuevo. Lo que escribiste tu nunca se reescribe: solo se le juntan los repetidos que caben enteros en lo tuyo.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re

import numpy as np

from .memoria import _clave

log = logging.getLogger("cerebro")

UMBRAL = 0.84
MAX_GRUPO = 6
TOPE_UNION = 500  # caracteres: mas largo ya mezcla temas

PROMPT = """Estos recuerdos de la memoria de un asistente personal parecen repetidos o partes de una misma cosa.

{lista}

Si dicen lo mismo, o son partes de un mismo tema que se lee mejor en UNA sola frase o parrafo corto, unelos.
Reglas:
- No pierdas ningun dato: cada numero, fecha, nombre, direccion, enlace y marcador como ‹B3› tiene que quedar igual.
- No agregues nada que no este en los recuerdos. No expliques ni opines.
- Escribe en espanol, en tercera persona ("El usuario ...") como los originales.
- Si hablan de cosas distintas que conviene tener separadas, no los unas.

Responde solo JSON: {{"unir": true, "texto": "..."}} o {{"unir": false}}"""


def _intocable(f) -> bool:
    return (f["origen"] or "") == "usuario" or bool(f["fijo"])


def _datos_duros(t: str) -> set[str]:
    """Lo que nunca se puede perder ni inventar al unir: numeros, marcadores, enlaces y correos."""
    return (set(re.findall(r"‹B\d+›", t)) | set(re.findall(r"https?://\S+?(?=[\s,;)]|$|\.\s|\.$)", t))
            | set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", t)) | set(re.findall(r"\d+", re.sub(r"‹B\d+›", "", t))))


def _nombres(t: str) -> set[str]:
    """Palabras con mayuscula que no van al inicio de una oracion (nombres propios)."""
    out = set()
    for m in re.finditer(r"(?<![.!?:]\s)(?<!^)\b([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{2,})", t):
        out.add(m.group(1).lower())
    return out


def union_valida(originales: list[str], unido: str) -> tuple[bool, str]:
    antes = set().union(*(_datos_duros(t) for t in originales))
    ahora = _datos_duros(unido)
    if faltan := antes - ahora:
        return False, f"pierde {len(faltan)} datos"
    if sobran := ahora - antes:
        return False, f"agrega {len(sobran)} datos"
    palabras = set().union(*(set(re.findall(r"[a-záéíóúñ]+", t.lower())) for t in originales))
    if nuevos := _nombres(unido) - palabras:
        return False, "agrega nombres: " + ", ".join(sorted(nuevos)[:4])
    if len(unido) > sum(len(t) for t in originales) + 40:
        return False, "mas largo que todos juntos"
    if len(unido) > TOPE_UNION:
        # un bloque que mezcla temas confunde la busqueda (salia el examen medico con la cita del urologo y el
        # asilo con el FBI): mejor datos sueltos
        return False, "quedaria muy largo: mejor separados"
    return True, ""


def grupos(mem, umbral: float = UMBRAL) -> list[list[dict]]:
    with mem._lock:
        filas = [dict(f) for f in mem.db.execute(
            "SELECT id, texto, origen, fijo, peso, confianza, vec FROM recuerdos WHERE vec IS NOT NULL "
            "AND vigente_hasta IS NULL AND coalesce(clase,'')!='oculto'")]
    if len(filas) < 2:
        return []
    largo = max({len(f["vec"]) for f in filas}, key=[len(f["vec"]) for f in filas].count)
    filas = [f for f in filas if len(f["vec"]) == largo]
    V = np.stack([np.frombuffer(f["vec"], dtype=np.int8).astype(np.float32) for f in filas])
    V /= np.linalg.norm(V, axis=1, keepdims=True) + 1e-9
    S = V @ V.T
    np.fill_diagonal(S, 0)
    padre = list(range(len(filas)))

    def raiz(x):
        while padre[x] != x:
            padre[x] = padre[padre[x]]
            x = padre[x]
        return x

    a, b = np.where(np.triu(S, 1) >= umbral)
    for x, y in sorted(zip(a.tolist(), b.tolist()), key=lambda p: -S[p[0], p[1]]):
        rx, ry = raiz(x), raiz(y)
        if rx != ry and sum(raiz(i) in (rx, ry) for i in range(len(filas))) <= MAX_GRUPO:
            padre[ry] = rx
    por: dict[int, list[dict]] = {}
    for i, f in enumerate(filas):
        f.pop("vec")
        por.setdefault(raiz(i), []).append(f)
    return [g for g in por.values() if len(g) > 1]


def _mover_menciones(mem, va: int, queda: int):
    with mem._lock:
        mem.db.execute("UPDATE OR IGNORE menciones SET recuerdo=? WHERE recuerdo=?", (queda, va))
        mem.db.execute("DELETE FROM menciones WHERE recuerdo=?", (va,))


def contenidos(mem, g: list[dict]) -> int:
    """Lo que esta entero dentro de otro recuerdo del grupo (mismas palabras con contenido) se borra."""
    n = 0
    vivos = list(g)
    for f in sorted(g, key=lambda f: len(_clave(f["texto"]))):
        if _intocable(f) and not any((o["origen"] or "") == "usuario" for o in vivos if o is not f):
            continue  # lo tuyo solo se junta con otra cosa tuya
        k = _clave(f["texto"])
        otro = next((o for o in vivos if o is not f and k <= _clave(o["texto"])
                     and _datos_duros(f["texto"]) <= _datos_duros(o["texto"])), None)
        if otro and not (f["fijo"] and not otro["fijo"]):
            _mover_menciones(mem, f["id"], otro["id"])
            if mem.ocultar(f["id"], f"repetido: todo esta en el recuerdo {otro['id']}"):
                vivos.remove(f)
                n += 1
    g[:] = vivos
    return n


async def consolidar(asist, maximo: int = 25) -> dict:
    """Une repetidos y pedazos del mismo tema. Devuelve cuantos borro por repetidos y cuantos grupos unio."""
    mem = asist.mem
    with __import__("contextlib").suppress(Exception):
        await asist.esperar_calma()
    vistos = set(json.loads(mem.meta("consolidar_vistos") or "[]"))
    rep = {"repetidos": 0, "unidos": 0, "rechazados": 0}
    pedidos = 0
    for g in grupos(mem):
        rep["repetidos"] += contenidos(mem, g)
        libres = [f for f in g if not _intocable(f)]
        if len(libres) < 2 or pedidos >= maximo:
            continue
        huella = hashlib.sha1("|".join(sorted(f["texto"] for f in libres)).encode()).hexdigest()[:16]
        if huella in vistos:
            continue
        pedidos += 1
        lista = "\n".join(f"- {f['texto']}" for f in libres)
        try:
            r = await asist._completar_nube(PROMPT.format(lista=lista), 700, 60)
            m = re.search(r"\{.*\}", r or "", re.S)
            d = json.loads(m.group(0)) if m else {}
        except Exception as e:
            log.warning("[consolidar] no pude preguntar: %s", e)
            continue
        vistos.add(huella)
        if not d.get("unir") or not (texto := (d.get("texto") or "").strip()):
            continue
        originales = [f["texto"] for f in libres]
        ok, por_que = union_valida(originales, texto)
        if not ok:
            rep["rechazados"] += 1
            log.info("[consolidar] union rechazada (%s)", por_que)
            continue
        queda = max(libres, key=lambda f: (f["peso"] or 0, len(f["texto"])))
        if not await mem.editar(queda["id"], texto, queda["origen"] or "auto",
                                "unido con " + ", ".join(str(f["id"]) for f in libres if f is not queda),
                                queda["confianza"], fuente="\n".join(originales)):
            rep["rechazados"] += 1
            continue
        for f in libres:
            if f is not queda:
                _mover_menciones(mem, f["id"], queda["id"])
                mem.ocultar(f["id"], f"unido en el recuerdo {queda['id']}")
        rep["unidos"] += 1
    mem.meta("consolidar_vistos", json.dumps(sorted(vistos)[-2000:]))
    if rep["repetidos"] or rep["unidos"]:
        log.info("[consolidar] %d repetidos borrados, %d grupos unidos, %d uniones rechazadas",
                 rep["repetidos"], rep["unidos"], rep["rechazados"])
    return rep

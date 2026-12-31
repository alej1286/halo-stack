"""Datos de tu memoria que chocan entre si: dos datos que dicen como es algo AHORA y no pueden ser verdad a la vez
(por ejemplo dos direcciones "actuales", dos medicos de cabecera, dos telefonos tuyos).

1) Se buscan parejas candidatas sin modelo: datos comprobados del mismo tema (direccion, trabajo, telefono, correo,
   medico, seguro, banco...) sobre la misma persona, con valores distintos (otra direccion, otro numero, otro nombre).
2) Un modelo mira cada pareja y dice si de verdad se contradicen (un dato viejo con fechas, "antes vivia...", no
   choca con el actual).
3) Tu decides en Memoria > Mas > Datos que chocan: te quedas con uno (el otro se borra, con su motivo en el
   registro) o dices que los dos estan bien (no se vuelve a preguntar).
"""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata

log = logging.getLogger("cerebro")

TEMAS = {
    "direccion": r"direccion actual|vive en|viven en|reside en|domicilio|su casa (?:esta|queda)",
    "trabajo": r"trabaja (?:en|como|de)|su (?:puesto|cargo|trabajo) es|es (?:gerente|manager|warehouse)",
    "telefono": r"telefono(?: del usuario| de| es)|su numero(?: de telefono)? es|celular",
    "correo": r"correo(?: electronico)?(?: del usuario| de| es)|email",
    "medico": r"medic[oa] de cabecera|pediatra|dermatolog|urolog",
    "seguro": r"seguro (?:medico|de salud|de auto)|plan (?:medico|de salud)",
    "banco": r"banco principal|cuenta (?:de cheques|de ahorro)|su banco",
    "carro": r"su (?:carro|auto|vehiculo)|compro (?:su|un) (?:carro|auto)",
    "escuela": r"daycare|escuela|guarderia",
}
PERSONAS_ROL = ("esposa", "esposo", "hijo", "hija", "madre", "padre", "suegro", "suegra", "hermana", "hermano",
                "tio", "tia", "abogad", "jefe")
PROMPT = """Mira estos dos datos de la memoria de una persona. ¿Se CONTRADICEN, es decir, los dos dicen como es algo \
ahora mismo y no pueden ser verdad a la vez? Si uno es del pasado (tiene fechas viejas, "antes", "hasta", "primera \
direccion"), si hablan de personas distintas o si se complementan, NO se contradicen.
Responde solo JSON: {{"contradicen": true|false, "por_que": "una frase corta"}}

A: {a}
B: {b}"""


def _plano(t: str) -> str:
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()


_MESES = r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre"
PASADO = re.compile(rf"\b(antes|anterior|anteriormente|primera direccion|segunda direccion|en una nota|ya no|"
                    rf"hasta (?:el |la )?(?:\d|{_MESES}))", re.I)
# "el telefono de Ramiro Perez", "numero de Marta": el dato es de OTRA persona aunque nombre al usuario
_DE_OTRO = re.compile(r"(?:telefono|numero|celular|correo|email|direccion|casa|trabajo)(?: de telefono)? de "
                      r"([A-Z][a-z]+(?: [A-Z][a-z]+)?)")


def _quien(t: str) -> str:
    """De quien habla el dato: otra persona nombrada, un familiar por su rol, o el usuario."""
    sin_acentos = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    if (m := _DE_OTRO.search(sin_acentos)) and m.group(1).lower() not in ("el", "la", "su", "mi", "tu"):
        return m.group(1).lower()
    p = _plano(t)
    for rol in PERSONAS_ROL:
        if re.search(rf"\b{rol}", p[:80]):
            return rol
    return "usuario"


def _valores(t: str) -> set[str]:
    """Lo que distingue un valor de otro: numeros largos, direcciones, correos y nombres propios."""
    p = _plano(t)
    out = set(re.findall(r"\b\d{3,}\b", p)) | set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", p))
    out |= {w.lower() for w in re.findall(r"\b[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{2,}\b", t)} - {
        "el", "la", "los", "las", "en", "su", "sus", "del", "usuario", "miami", "florida"}
    return out


def _numeros(t: str) -> set[str]:
    p = _plano(t)
    return set(re.findall(r"\b\d{3,}\b", re.sub(r"\b(19|20)\d{2}\b", " ", p))) | \
        set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", p))


def candidatos(recuerdos: list[dict], ya_vistos: set[tuple[int, int]], maximo: int = 30) -> list[tuple[dict, dict, str]]:
    por_tema: dict[tuple[str, str], list[dict]] = {}
    for r in recuerdos:
        p = _plano(r["texto"])
        if PASADO.search(p):
            continue  # un dato del pasado ("hasta agosto de 2025", "antes vivia") no choca con el de hoy
        for tema, rx in TEMAS.items():
            if re.search(rx, p):
                por_tema.setdefault((tema, _quien(r["texto"])), []).append(r)
    out = []
    for (tema, _), lista in por_tema.items():
        for i, a in enumerate(lista):
            for b in lista[i + 1:]:
                par = (min(a["id"], b["id"]), max(a["id"], b["id"]))
                if par in ya_vistos:
                    continue
                # con numeros (direccion, telefono, cuenta) manda que no compartan ninguno; si no, los nombres
                na, nb = _numeros(a["texto"]), _numeros(b["texto"])
                if na and nb:
                    distintos = na.isdisjoint(nb)
                else:
                    va, vb = _valores(a["texto"]), _valores(b["texto"])
                    distintos = bool(va and vb and not (va & vb) and len(va ^ vb) >= 2)
                if distintos:
                    out.append((a, b, tema))
                if len(out) >= maximo:
                    return out
    return out


def preparar_tabla(mem) -> None:
    with mem._lock:
        mem.db.execute("CREATE TABLE IF NOT EXISTS contradicciones (id INTEGER PRIMARY KEY, a INTEGER, b INTEGER, "
                       "tema TEXT, por_que TEXT, estado TEXT DEFAULT 'abierta', creado REAL, UNIQUE(a, b))")


def vistos(mem) -> set[tuple[int, int]]:
    preparar_tabla(mem)
    with mem._lock:
        return {(f[0], f[1]) for f in mem.db.execute("SELECT a, b FROM contradicciones")}


async def buscar(mem, completar, maximo: int = 30) -> dict:
    """Busca parejas nuevas y guarda las que el modelo confirma. Las descartadas tambien se guardan (como 'no'),
    asi no se vuelven a preguntar al modelo."""
    preparar_tabla(mem)
    with mem._lock:
        rec = [dict(f) for f in mem.db.execute(
            "SELECT id, texto FROM recuerdos WHERE confianza != 'por_confirmar' AND tipo='hecho' "
            "AND vigente_hasta IS NULL AND coalesce(clase,'')!='oculto'")]  # lo que ya es historia no contradice a lo de hoy
    # las abiertas que con las reglas de hoy ya no son pareja (un falso aviso) se cierran solas
    por_id = {r["id"]: r for r in rec}
    with mem._lock:
        abiertas_ = mem.db.execute("SELECT id, a, b FROM contradicciones WHERE estado='abierta'").fetchall()
    for cid, ia, ib in abiertas_:
        ra, rb = por_id.get(ia), por_id.get(ib)
        if ra and rb and not candidatos([ra, rb], set(), 1):
            with mem._lock:
                mem.db.execute("UPDATE contradicciones SET estado='no', por_que=por_que || ' (revisado: no chocan)' "
                               "WHERE id=?", (cid,))
    pares = candidatos(rec, vistos(mem), maximo)
    nuevas = 0
    for a, b, tema in pares:
        try:
            crudo = await completar(PROMPT.format(a=a["texto"], b=b["texto"]))
            m = re.search(r"\{.*\}", crudo or "", re.S)
            d = json.loads(m.group(0)) if m else {}
        except Exception as e:  # noqa: BLE001
            log.info("[contradicciones] no pude preguntar: %s", str(e)[:100])
            continue
        choca = d.get("contradicen") is True
        nuevas += choca
        with mem._lock:
            mem.db.execute("INSERT OR IGNORE INTO contradicciones (a, b, tema, por_que, estado, creado) "
                           "VALUES (?, ?, ?, ?, ?, ?)", (min(a["id"], b["id"]), max(a["id"], b["id"]), tema,
                                                         str(d.get("por_que") or "")[:300],
                                                         "abierta" if choca else "no", time.time()))
    return {"revisadas": len(pares), "nuevas": nuevas}


def abiertas(mem) -> list[dict]:
    """Las que esperan tu decision, con el texto de los dos datos (si alguno ya no existe o ya no es vigente, se cierra sola)."""
    preparar_tabla(mem)
    out = []
    with mem._lock:
        filas = [dict(f) for f in mem.db.execute("SELECT * FROM contradicciones WHERE estado='abierta'")]
        for f in filas:
            ta, tb = (mem.db.execute("SELECT texto, ref FROM recuerdos WHERE id=? AND vigente_hasta IS NULL "
                                     "AND coalesce(clase,'')!='oculto'", (f[x],)).fetchone() for x in ("a", "b"))
            if ta is None or tb is None:
                mem.db.execute("UPDATE contradicciones SET estado='cerrada' WHERE id=?", (f["id"],))
                continue
            out.append({**f, "texto_a": ta["texto"], "ref_a": ta["ref"], "texto_b": tb["texto"], "ref_b": tb["ref"]})
    return out


def decidir(mem, id_: int, eleccion: str) -> dict:
    """eleccion: 'a' o 'b' (te quedas con ese; el otro se borra con su motivo) o 'ambos' (los dos estan bien)."""
    preparar_tabla(mem)
    with mem._lock:
        f = mem.db.execute("SELECT * FROM contradicciones WHERE id=?", (id_,)).fetchone()
    if f is None or f["estado"] != "abierta":
        return {"ok": False}
    borrado = None
    if eleccion in ("a", "b"):
        quitar, queda = (f["b"], f["a"]) if eleccion == "a" else (f["a"], f["b"])
        if mem.retirar(quitar, f"elegiste el otro dato (chocaba con el recuerdo {queda})"):
            borrado = quitar
    with mem._lock:
        mem.db.execute("UPDATE contradicciones SET estado=? WHERE id=?",
                       ("ambos_bien" if eleccion == "ambos" else "resuelta", id_))
    return {"ok": True, "borrado": borrado}

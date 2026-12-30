"""Separa los recuerdos-bloque (que mezclan varios temas) en datos sueltos, sin perder ni inventar nada.

Un bloque de 2,000 letras con el examen medico, una cita del urologo y lo que declaro en la frontera confunde la
busqueda: sale entero para cualquier pregunta y el modelo mezcla. Aqui el modelo LOCAL lo parte en datos de un solo
tema y se comprueba sin modelo:
  - cada nombre, fecha, cifra y marcador del original tiene que quedar en algun pedazo;
  - ningun pedazo puede traer algo que no este en el original;
  - cada pedazo se entiende solo (dice de quien habla) y es corto.
Si algo no cuadra, ese recuerdo no se toca. El original no se borra: queda oculto (se puede volver atras) y los
pedazos guardan su mismo origen, fuente y confianza. Lo que escribiste tu no se reescribe.
"""
from __future__ import annotations

import json
import logging
import re

from . import auditar_memoria, verdad

log = logging.getLogger("cerebro")

LARGO = 600     # desde aqui un recuerdo ya suele mezclar temas
TOPE = 450      # largo maximo de cada pedazo

PROMPT = """Este recuerdo de la memoria de un asistente personal mezcla varios temas en un solo bloque:

{texto}

Separalo en datos sueltos, uno por tema (un tramite, una cita, un documento, una persona...).
Reglas:
- Cada dato se entiende solo: di de quien habla ("El usuario...", "Su esposa...") y de que tramite o documento.
- No pierdas nada: cada numero, fecha, nombre, direccion y marcador como ‹B3› queda escrito igual en algun dato.
- No agregues nada que no este en el recuerdo. No expliques ni resumas.
- Cada dato en 1 o 2 frases (menos de 400 letras). Entre 2 y 8 datos.
- Escribe en espanol, en tercera persona, como el original.

Responde solo JSON: {{"datos": ["...", "..."]}}"""


def valida(original: str, pedazos: list[str]) -> tuple[bool, str]:
    if not 2 <= len(pedazos) <= 10:
        return False, f"{len(pedazos)} pedazos"
    if any(len(p) > TOPE for p in pedazos):
        return False, "un pedazo quedo largo"
    juntos = "\n".join(pedazos)
    # anclas() saca nombres, cifras y fechas del original; cada una tiene que estar en los pedazos
    faltan = [a for a in auditar_memoria.anclas(original) if verdad.sin_respaldo(a, juntos)]
    if faltan:
        return False, "pierde: " + ", ".join(faltan[:4])
    for p in pedazos:
        if raros := verdad.sin_respaldo(p, original):
            return False, "agrega: " + ", ".join(raros[:4])
    return True, ""


def candidatos(mem, largo: int = LARGO) -> list[dict]:
    with mem._lock:
        return [dict(f) for f in mem.db.execute(
            "SELECT id, texto, origen, tipo, fijo, confianza, ref, cita FROM recuerdos WHERE vigente_hasta IS NULL "
            "AND coalesce(clase,'')!='oculto' AND length(texto) >= ? AND coalesce(origen,'')!='usuario' "
            "ORDER BY length(texto) DESC", (largo,))]


async def dividir(asist, aplicar: bool = False, maximo: int = 25, solo: list[int] | None = None) -> dict:
    """Propone (o aplica) la division de los recuerdos largos. Devuelve que se hizo con cada uno."""
    mem = asist.mem
    rep = {"revisados": 0, "divididos": 0, "rechazados": 0, "detalle": []}
    for f in candidatos(mem)[:maximo]:
        if solo and f["id"] not in solo:
            continue
        if f["fijo"]:
            continue  # lo fijado va siempre en el mensaje del modelo: se deja como esta
        rep["revisados"] += 1
        try:
            crudo = await asist.completar(PROMPT.format(texto=f["texto"]), max_tokens=1400, formato="json",
                                          solo_local=True)
            m = re.search(r"\{.*\}", crudo or "", re.S)
            pedazos = [str(x).strip() for x in (json.loads(m.group(0)).get("datos") or [])] if m else []
        except Exception as e:  # noqa: BLE001
            rep["detalle"].append({"id": f["id"], "ok": False, "por_que": f"sin modelo local: {str(e)[:80]}"})
            rep["rechazados"] += 1
            continue
        pedazos = [p for p in pedazos if p]
        ok, por_que = valida(f["texto"], pedazos)
        fila = {"id": f["id"], "ok": ok, "por_que": por_que, "pedazos": pedazos, "largo": len(f["texto"])}
        if not ok:
            rep["rechazados"] += 1
            rep["detalle"].append(fila)
            continue
        if aplicar:
            # primero se oculta el original: si no, cada pedazo "ya esta" en el y la memoria no lo guarda
            mem.ocultar(f["id"], "dividiendo en datos sueltos")
            nuevos = []
            for p in pedazos:
                id_ = await mem.agregar(p, origen=f["origen"] or "auto", tipo=f["tipo"] or "hecho", fuente=f["texto"],
                                        ref=f["ref"])
                if id_ is None:  # ya estaba igual (no hace falta) o una regla no lo dejo: se mira si esta visible
                    with mem._lock:
                        igual = mem.db.execute("SELECT id FROM recuerdos WHERE lower(texto)=lower(?) AND "
                                               "coalesce(clase,'')!='oculto'", (p,)).fetchone()
                    if igual is None:
                        break
                    id_ = igual[0]
                nuevos.append(id_)
            if len(nuevos) != len(pedazos):
                for i in nuevos:  # no quedo completo: se deshace y el original vuelve como estaba
                    if i != f["id"]:
                        mem.ocultar(i, f"division incompleta del recuerdo {f['id']}")
                mem.mostrar(f["id"])
                fila.update(ok=False, por_que="un pedazo no se pudo guardar")
                rep["rechazados"] += 1
                rep["detalle"].append(fila)
                continue
            with mem._lock:
                for i in nuevos:  # mismos datos, misma confianza y la misma cita de donde salio
                    mem.db.execute("UPDATE recuerdos SET confianza=coalesce(?, confianza), cita=coalesce(cita, ?) "
                                   "WHERE id=?", (f["confianza"], f["cita"], i))
            with mem._lock:
                mem._motivo(f["id"], "oculto", "dividido en " + ", ".join(map(str, nuevos)))
            fila["nuevos"] = nuevos
            log.info("[dividir] recuerdo %s (%d letras) en %d datos: %s", f["id"], len(f["texto"]), len(nuevos),
                     nuevos)
        rep["divididos"] += 1
        rep["detalle"].append(fila)
    return rep

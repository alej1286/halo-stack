"""Auditoria de la memoria: cada dato tiene que decir de donde sale.

Para cada recuerdo busca, sin ningun modelo, el pedazo de una fuente que lo respalda:
- lo que tu escribiste o dijiste en el chat o en una llamada (tus mensajes, no las respuestas de Halo),
- los avisos que Halo te mando con lo que leyo (correos, grupos, documentos),
- tus notas de Google Keep,
- los documentos de tu biblioteca.

Un recuerdo queda respaldado si TODOS sus nombres, fechas y cifras estan en ese pedazo (la misma regla con la que se
revisa antes de guardar, verdad.sin_respaldo) y ademas comparte la mayoria de sus palabras importantes. Se guarda
la referencia y la cita en el recuerdo (columnas ref y cita) para poder ver siempre de donde salio.

Lo que no tiene respaldo en ninguna fuente no se borra: pasa a la cuarentena (se puede rescatar) con el motivo.
Los habitos ("suele preguntar por...") son deducciones de tus preguntas por diseno: se marcan como deducidos.
"""
from __future__ import annotations

import gzip
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

from . import verdad

log = logging.getLogger("cerebro")

ORIGENES_TUYOS = ("telefono", "web", "reloj", "llamada", "voz", "halo", "app")
VACIAS = set("""el la los las un una unos unas de del al a en y o u que se su sus mi mis tu tus es son fue ser
esta este esto estos estas ese esa eso para por con sin sobre como mas pero ya le les lo no si al usuario usuaria
tiene tienen tenia hay entre desde hasta cuando donde quien cual cuales muy tambien otro otra otros otras dijo
segun fecha numero nombre caso dato datos parte""".split())
VENTANA = 700
PASO = 350


def _pal(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9ñ]+", verdad.plano(t or "").lower())]


def _clave(t: str) -> set[str]:
    return {w for w in _pal(t) if (len(w) >= 4 or w.isdigit()) and w not in VACIAS}


class Corpus:
    """Todas las fuentes en pedazos con un indice de palabras (para no comparar cada recuerdo con todo)."""

    def __init__(self):
        self.trozos: list[tuple[str, str]] = []  # (ref, texto)
        self.indice: dict[str, set[int]] = {}

    def agregar(self, ref: str, texto: str):
        texto = (texto or "").strip()
        if not texto:
            return
        pasos = range(0, max(1, len(texto) - VENTANA // 2), PASO) if len(texto) > VENTANA else [0]
        for i in pasos:
            t = texto[i:i + VENTANA]
            n = len(self.trozos)
            self.trozos.append((ref, t))
            for w in _clave(t):
                self.indice.setdefault(w, set()).add(n)

    def respaldo(self, texto: str) -> tuple[str, str, float] | None:
        """(ref, cita, parecido) del mejor pedazo que respalda el texto, o None."""
        claves = _clave(texto)
        if not claves:
            return None
        votos: dict[int, int] = {}
        for w in claves:
            for n in self.indice.get(w, ()):
                votos[n] = votos.get(n, 0) + 1
        mejores = sorted(votos.items(), key=lambda x: -x[1])[:40]
        for n, v in mejores:
            parecido = v / len(claves)
            if parecido < 0.5:
                break
            ref, t = self.trozos[n]
            if not verdad.sin_respaldo(texto, t):
                return ref, _cita(texto, t), round(parecido, 2)
        return None


def _cita(texto: str, trozo: str, largo: int = 280) -> str:
    """El pedazo del trozo (de ~280 letras) que mas palabras comparte con el texto."""
    claves = _clave(texto)
    if len(trozo) <= largo:
        return trozo.strip()
    mejor, pos = -1, 0
    for i in range(0, len(trozo) - largo + 1, 40):
        v = len(claves & _clave(trozo[i:i + largo]))
        if v > mejor:
            mejor, pos = v, i
    return trozo[pos:pos + largo].strip()


def armar_corpus(mem, carpeta: Path, boveda=None) -> Corpus:
    c = Corpus()
    tapar = (lambda t: boveda.tapar(t or "")) if boveda is not None else (lambda t: t or "")
    with mem._lock:
        conv = mem.db.execute("SELECT id, ts, origen, pregunta, respuesta FROM conversaciones").fetchall()
        try:
            keep = mem.db.execute("SELECT titulo, texto FROM keep_notas").fetchall()
        except Exception:  # todavia no se leyo Keep
            keep = []
    for r in conv:
        fecha = datetime.fromtimestamp(r["ts"]).strftime("%d/%m/%Y")
        if r["origen"] == "aviso":
            # lo que Halo te aviso que leyo (correo, grupo, documento): la pregunta es el titulo del aviso
            c.agregar(f"aviso del {fecha}: {(r['pregunta'] or '')[:60]}", f"{r['pregunta']}\n{r['respuesta']}")
        elif r["origen"] in ORIGENES_TUYOS or r["origen"] not in ("aviso", "sistema"):
            c.agregar(f"lo dijiste el {fecha} ({r['origen']})", tapar(r["pregunta"]))
    for r in keep:
        c.agregar(f"Keep: {(r['titulo'] or 'nota')[:60]}", r["texto"])
    bib = Path(carpeta) / "biblioteca"
    if bib.exists():
        for f in sorted(bib.glob("*.txt.gz")):
            try:
                t = gzip.open(f, "rt", encoding="utf-8", errors="replace").read()
            except Exception:
                continue
            c.agregar(f"documento: {f.name[:-7]}", t)
    return c


def auditar(mem, carpeta: Path, boveda=None, aplicar: bool = False) -> dict:
    """Revisa todos los recuerdos. Con aplicar=True guarda la referencia y la cita de los respaldados y pasa a la
    cuarentena los que no tienen respaldo en ninguna fuente."""
    t0 = time.time()
    corpus = armar_corpus(mem, carpeta, boveda)
    with mem._lock:
        filas = mem.db.execute("SELECT id, texto, origen, tipo, ref, cita FROM recuerdos").fetchall()
    rep = {"total": len(filas), "respaldados": 0, "ya_tenian": 0, "deducidos": 0, "sin_respaldo": [],
           "por_origen": {}, "trozos": len(corpus.trozos)}
    cambios: list[tuple[int, str, str]] = []
    for r in filas:
        o = r["origen"] or "?"
        po = rep["por_origen"].setdefault(o, {"total": 0, "respaldados": 0, "sin_respaldo": 0})
        po["total"] += 1
        if r["ref"] and r["cita"]:
            rep["ya_tenian"] += 1
            po["respaldados"] += 1
            continue
        if o == "habitos" or r["tipo"] in ("habito",):
            rep["deducidos"] += 1
            po["respaldados"] += 1
            cambios.append((r["id"], "deducido de tus preguntas (hábito)", ""))
            continue
        texto = r["texto"]
        if r["tipo"] == "diario":
            # "24/12/2026: resumen del dia": el resumen de tus conversaciones de ese dia
            texto = texto.split(":", 1)[-1]
        hallado = corpus.respaldo(texto)
        if hallado is None and len(texto) > 160:
            # recuerdos largos: alcanza con que cada frase este respaldada
            frases = [f for f in re.split(r"(?<=[.;])\s+", texto) if len(f) > 20]
            partes = [corpus.respaldo(f) for f in frases]
            if partes and all(partes):
                hallado = (partes[0][0], " … ".join(p[1][:120] for p in partes[:3]), 0.5)
        if hallado:
            rep["respaldados"] += 1
            po["respaldados"] += 1
            cambios.append((r["id"], hallado[0], hallado[1]))
        else:
            po["sin_respaldo"] += 1
            rep["sin_respaldo"].append({"id": r["id"], "origen": o, "texto": r["texto"]})
    rep["segundos"] = round(time.time() - t0, 1)
    if aplicar:
        with mem._lock:
            for id_, ref, cita in cambios:
                mem.db.execute("UPDATE recuerdos SET ref=?, cita=? WHERE id=?", (ref[:120], cita[:400], id_))
        for x in rep["sin_respaldo"]:
            mem.a_cuarentena(x["texto"], x["origen"], "auditoría: no encontré de dónde sale (ni en tus mensajes, "
                                                     "avisos, Keep ni documentos)")
            mem.borrar(x["id"], motivo="auditoría: sin respaldo en ninguna fuente; pasó a la cuarentena")
        rep["aplicado"] = True
    return rep


def guardar_reporte(carpeta: Path, rep: dict):
    (Path(carpeta) / "auditoria_memoria.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")

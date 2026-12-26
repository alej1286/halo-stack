"""Tope de trabajo de fondo por modelo gratis durante el dia.

Los planes gratis tienen un cupo diario. Si el archivero, el grafo o los examenes lo gastan de dia, cuando tu
preguntas algo ya no queda y todo cae en Claude o en el modelo local. Por eso, de dia cada modelo gratis acepta
pocas tareas de fondo; lo que pase del tope va al modelo local (que no tiene cupo) o espera a la madrugada,
cuando no hay tope y el cupo del dia siguiente ya esta por renovarse.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from threading import RLock

log = logging.getLogger(__name__)
ARCHIVO = "tope_fondo.json"
TOPE = 25          # tareas de fondo por modelo gratis entre las 7:00 y la medianoche
MADRUGADA = range(0, 7)  # de 0:00 a 6:59 no hay tope
_lock = RLock()


def de_dia(ahora: datetime | None = None) -> bool:
    return (ahora or datetime.now()).hour not in MADRUGADA


def _leer(carpeta) -> dict:
    try:
        return json.loads((Path(carpeta) / ARCHIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def usados(carpeta, nombre: str, ahora: datetime | None = None) -> int:
    hoy = (ahora or datetime.now()).date().isoformat()
    d = _leer(carpeta)
    return int(d.get(hoy, {}).get(nombre, 0)) if isinstance(d.get(hoy), dict) else 0


def puede(carpeta, nombre: str, tope: int = TOPE, ahora: datetime | None = None) -> bool:
    """¿Este modelo gratis acepta otra tarea de fondo ahora? De madrugada siempre."""
    if not de_dia(ahora) or tope < 0:  # tope negativo: sin tope (lo eliges en config)
        return True
    return usados(carpeta, nombre, ahora) < tope


def contar(carpeta, nombre: str, ahora: datetime | None = None) -> None:
    """Anota una tarea de fondo de dia (las de madrugada no gastan el tope del dia)."""
    if not de_dia(ahora):
        return
    hoy = (ahora or datetime.now()).date().isoformat()
    with _lock:
        d = _leer(carpeta)
        d = {hoy: d.get(hoy, {}) if isinstance(d.get(hoy), dict) else {}}  # solo el dia de hoy
        d[hoy][nombre] = int(d[hoy].get(nombre, 0)) + 1
        try:
            (Path(carpeta) / ARCHIVO).write_text(json.dumps(d), encoding="utf-8")
        except OSError:
            log.warning("[tope-fondo] no pude guardar el contador")


def estado(carpeta, ahora: datetime | None = None) -> dict:
    hoy = (ahora or datetime.now()).date().isoformat()
    d = _leer(carpeta)
    return {"de_dia": de_dia(ahora), "usados": d.get(hoy, {}) if isinstance(d.get(hoy), dict) else {}}

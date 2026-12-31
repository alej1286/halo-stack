"""Antes de una llamada y despues de colgar, la PC acomoda la tarjeta de video (8 GB) y la RAM.

En una llamada mandan tu voz y el oido (Whisper): el modelo local grande se aparta para que la voz no se
entrecorte. Al colgar se suelta la voz y el modelo grande vuelve. La app muestra cada paso con una barra.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from . import local_moe

log = logging.getLogger("cerebro")

ESTADO: dict = {"fase": "normal", "pasos": [], "desde": 0.0, "hasta": 0.0}
LLAMADA = {"activa": False, "colgada_en": 0.0}
TAREA = {"entrenando": False}  # entrenando tu voz de noche: la tarjeta de video es para eso
_tarea: asyncio.Task | None = None


def todo_cargado(cfg) -> bool:
    """Opcion de Ajustes: dejar todo cargado en la tarjeta (modelo grande, voz y oido) aunque la llamada pueda
    entrecortarse. Por defecto no: se acomoda al llamar y al colgar."""
    try:
        return bool(cfg["voz"].get("todo_cargado", False))
    except Exception:
        return False


def en_llamada(asist) -> bool:
    """Hay una llamada (o le hablaste a Halo hace menos de 10 min y no colgaste despues). Con "todo cargado"
    nunca se aparta nada."""
    if TAREA["entrenando"]:
        return True  # el modelo grande no vuelve hasta que termine el entrenamiento
    if todo_cargado(getattr(asist, "cfg", None)):
        return False
    if LLAMADA["activa"]:
        return True
    ultima = float(getattr(asist, "_ultima", 0) or 0)
    return (time.monotonic() - ultima < 600 and ultima > LLAMADA["colgada_en"]
            and getattr(asist, "_ultimo_origen", "") in ("llamada", "voz", "halo"))


# que modulo carga cada paso (para medir cuanto falta de verdad) y lo que tarda un paso sin modulo
_MODULOS = {"Preparar tu voz": "voz", "Preparar el oído (Whisper)": "whisper", "Cargar el modelo grande": "local_moe"}
_FIJO = 3.0


def estado() -> dict:
    """Los pasos y una barra por TIEMPO: lo hecho y lo que falta de cada paso, medido (la voz tarda unos 2 minutos,
    el oido unos 20 s); antes la barra iba por pasos (un tercio cada uno) y no decia cuanto faltaba."""
    from . import cargas
    pasos = ESTADO["pasos"]
    if not pasos:
        return {**ESTADO, "progreso": 1.0, "faltan_s": 0, "lista": ESTADO["fase"] in ("lista", "normal")}
    activos = {x["que"]: x for x in cargas.estado()}
    lleva = max(0.0, time.time() - (ESTADO.get("desde") or time.time()))
    faltan = 0.0
    vista = []
    for p in pasos:
        if p["hecho"]:
            vista.append(p)
            continue
        m = _MODULOS.get(p["texto"])
        este = (activos[m]["faltan_s"] if m in activos else cargas.esperado(m)) if m else _FIJO
        faltan += este
        # en la app, junto a cada paso: cuanto le falta (la app ya muestra la nota de cada paso)
        vista.append({**p, "nota": f"~{_tiempo(este)}"})
    terminado = ESTADO["fase"] in ("lista", "normal")
    progreso = 1.0 if terminado else min(lleva / (lleva + faltan), 0.97) if (lleva + faltan) else 0.0
    return {**ESTADO, "pasos": vista, "progreso": round(progreso, 2),
            "faltan_s": 0 if terminado else int(round(faltan)), "lista": terminado}


def _tiempo(s: float) -> str:
    s = int(round(s))
    return f"{s} s" if s < 90 else f"{s // 60} min {s % 60:02d} s"


def _pasos(*textos: str):
    ESTADO["pasos"] = [{"texto": t, "hecho": False, "nota": ""} for t in textos]


def _hecho(i: int, nota: str = ""):
    with contextlib.suppress(IndexError):
        ESTADO["pasos"][i].update(hecho=True, nota=nota)


def _lanzar(coro):
    global _tarea
    if _tarea and not _tarea.done():
        _tarea.cancel()
    _tarea = asyncio.create_task(coro)


def preparar(estado_srv) -> dict:
    LLAMADA["activa"] = True
    with contextlib.suppress(Exception):
        estado_srv.asistente.ocupado("llamada")
    ESTADO.update(fase="preparando", desde=time.time(), hasta=0.0)
    _pasos("Apartar el modelo grande de la tarjeta de video", "Preparar tu voz", "Preparar el oído (Whisper)")
    _lanzar(_preparar(estado_srv))
    return estado()


async def _preparar(e):
    try:
        if todo_cargado(e.cfg):
            _hecho(0, "todo queda cargado (Ajustes)")
        elif await asyncio.to_thread(local_moe.apartar):
            await local_moe._vaciar_ollama()
            await asyncio.sleep(2)  # que la tarjeta suelte la memoria
            _hecho(0, "apartado")
        else:
            _hecho(0, "no estaba cargado")
        from .habla import es_local
        if e.habla and es_local(e.habla.voz_elegida):
            await e.habla.local.asegurar()
            for _ in range(120):
                if e.habla.local.listo or e.habla.local.error:
                    break
                await asyncio.sleep(1)
            _hecho(1, "lista" if e.habla.local.listo else "usa la voz de respaldo un momento")
        else:
            _hecho(1, "voz en la nube")
        with contextlib.suppress(Exception):
            await asyncio.wait_for(e.whisper.precargar(), 120)
        _hecho(2, "listo")
    except asyncio.CancelledError:
        raise
    except Exception as ex:
        log.warning("[llamada] preparando: %s", ex)
    ESTADO.update(fase="lista", hasta=time.time())
    log.info("[llamada] lista en %.1f s", ESTADO["hasta"] - ESTADO["desde"])


def soltar(estado_srv) -> dict:
    LLAMADA.update(activa=False, colgada_en=time.monotonic())
    if not local_moe.definitivo(estado_srv.cfg) or todo_cargado(estado_srv.cfg):
        ESTADO.update(fase="normal", pasos=[], hasta=time.time())
        return estado()
    ESTADO.update(fase="volviendo", desde=time.time(), hasta=0.0)
    _pasos("Soltar la voz de la llamada", "Cargar el modelo grande", "Dejarlo listo")
    _lanzar(_soltar(estado_srv))
    return estado()


async def _soltar(e):
    try:
        from .habla import es_local
        if e.habla and es_local(e.habla.voz_elegida):
            await e.habla.local.apagar()  # se vuelve a cargar sola en la proxima llamada
        _hecho(0)
        if not local_moe.corriendo():
            await local_moe._liberar(e.asistente)
            ok = await local_moe.iniciar(e.asistente)
            _hecho(1, "" if ok else "no arranco: contesta el de respaldo")
        else:
            _hecho(1, "ya estaba")
        _hecho(2)
    except asyncio.CancelledError:
        raise
    except Exception as ex:
        log.warning("[llamada] volviendo: %s", ex)
    ESTADO.update(fase="normal", hasta=time.time())
    log.info("[llamada] todo de vuelta en %.1f s", ESTADO["hasta"] - ESTADO["desde"])

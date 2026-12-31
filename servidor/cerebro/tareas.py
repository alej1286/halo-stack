"""Tareas en segundo plano que nadie espera. asyncio solo guarda una referencia debil: sin esto, una tarea suelta puede
desaparecer a medias, y si falla no se entera nadie."""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger("cerebro")
_VIVAS: set[asyncio.Task] = set()


def _al_terminar(t: asyncio.Task):
    _VIVAS.discard(t)
    if not t.cancelled() and (e := t.exception()) is not None:
        log.warning("[tarea] %s fallo: %s", t.get_name(), str(e)[:200] or e.__class__.__name__)


def lanzar(coro, nombre: str = "") -> asyncio.Task:
    t = asyncio.get_running_loop().create_task(coro, name=nombre or getattr(coro, "__qualname__", "") or None)
    _VIVAS.add(t)
    t.add_done_callback(_al_terminar)
    return t

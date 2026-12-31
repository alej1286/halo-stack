"""Vigilante: se da cuenta solo de lo que falla. Lineas de registro inventadas."""
import asyncio

from cerebro import vigilante as V
from cerebro.charla import filtros
from test_cerebro import entorno  # noqa: F401

LOG = """2026-12-23 10:00:01,1 WARNING cerebro: [whatsapp] no pude descargar la nota 123 del chat 'Ana'
2026-12-23 10:05:01,1 WARNING cerebro: [whatsapp] no pude descargar la nota 456 del chat 'Luis'
2026-12-23 10:06:01,1 INFO cerebro: [cerebro] listo
2026-12-23 10:07:01,1 WARNING cerebro: falta un permiso de Google: en la app toca Ajustes
Traceback (most recent call last):
  File "x.py", line 1, in <module>
ValueError: algo raro 77
"""


def test_agrupa_y_avisa_una_vez(entorno):
    _, est, _, _ = entorno
    avisos = []

    async def avisar(texto, titulo=""):
        avisos.append(texto)
    v = V.Vigilante(est.mem, est.mem.carpeta, None, avisar)
    vistos = v.revisar(LOG.splitlines())
    assert len(vistos) == 3  # las dos notas son el mismo problema
    assert max(n for n, _ in vistos.values()) == 2
    asyncio.run(v.actuar(vistos))
    asyncio.run(v.actuar(v.revisar(LOG.splitlines())))
    assert len(avisos) == 1 and "Dar permisos nuevos" in avisos[0]  # se avisa una sola vez
    assert {x["estado"] for x in v.lista()} >= {"avisado", "abierto"}


def test_repetir_la_pregunta_cuenta_como_queja():
    import time
    previa = {"ts": time.time() - 120, "pregunta": "a que hora es mi cita con el dentista manana"}
    assert filtros._repite(previa, "a que hora es la cita del dentista manana?")
    assert not filtros._repite(previa, "cuanto debo en la tarjeta")
    assert not filtros._repite({**previa, "ts": time.time() - 3600}, previa["pregunta"])

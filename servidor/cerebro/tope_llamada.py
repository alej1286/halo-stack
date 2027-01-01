"""En una llamada nadie espera callado: si la respuesta tarda, se dice y llega despues por mensaje."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from .charla.textos import ESPERAS_LLAMADA

# en una llamada, si a los 22 s no hay respuesta, Halo lo dice y la manda por mensaje al terminar
TOPE_LLAMADA = 22.0
_TAREAS_LLAMADA: set = set()
_ESPERAS = {x.strip() for x in ESPERAS_LLAMADA}
log = logging.getLogger("cerebro")


async def con_tope_de_llamada(eventos, pregunta: str, avisar, tope: float | None = None):
    """En una llamada nadie espera callado un minuto: si a los `tope` s todavia no hay respuesta (sin contar
    el "dame un segundo"), Halo lo dice, la llamada sigue, y la respuesta te llega como mensaje al terminar."""
    tope = TOPE_LLAMADA if tope is None else tope
    cola_ev: asyncio.Queue = asyncio.Queue()

    async def bombear():
        try:
            async for e in eventos:
                await cola_ev.put(e)
        except Exception as e:  # noqa: BLE001
            await cola_ev.put({"t": "error", "mensaje": str(e) or e.__class__.__name__})
        await cola_ev.put(None)

    bomba = asyncio.create_task(bombear())
    limite = time.monotonic() + tope
    respondio = False
    try:
        while True:
            falta = limite - time.monotonic()
            if respondio or falta > 0:
                try:
                    e = await (cola_ev.get() if respondio else asyncio.wait_for(cola_ev.get(), falta))
                except asyncio.TimeoutError:
                    continue
                if e is None:
                    return
                # "dame un segundo", "reviso tu WhatsApp" (frases de espera) no cuentan como respuesta
                if e.get("t") == "delta" and not e.get("espera") and e.get("texto", "").strip() not in ("", *_ESPERAS):
                    respondio = True
                elif e.get("t") == "reinicia":  # lo contestado no vale: otro modelo empieza, con su plazo
                    respondio, limite = False, time.monotonic() + tope
                yield e
                continue
            aviso = "Eso me va a tomar un poco más. Te lo mando por mensaje apenas lo tenga."
            yield {"t": "delta", "texto": aviso}
            yield {"t": "fin", "texto": aviso, "proveedor": "espera", "ms": int(tope * 1000)}

            async def terminar():
                texto = ""
                while (e := await cola_ev.get()) is not None:
                    if e.get("t") == "fin":
                        texto = e.get("texto") or texto
                    elif e.get("t") == "reinicia":
                        texto = ""
                    elif e.get("t") == "delta" and not e.get("espera"):
                        texto += e.get("texto", "")
                    elif e.get("t") == "error":
                        log.warning("[llamada] la respuesta prometida fallo: %s", str(e.get("mensaje"))[:200])
                # se prometio un mensaje: si no se consiguio, tambien se dice
                texto = texto.strip() or "Esto no lo pude conseguir. Pregúntamelo otra vez en un rato."
                with contextlib.suppress(Exception):
                    await avisar(f"{pregunta[:120]}\n\n{texto}", "📞 Lo que me preguntaste en la llamada",
                                 urgente=True)
            t = asyncio.create_task(terminar())
            _TAREAS_LLAMADA.add(t)
            t.add_done_callback(_TAREAS_LLAMADA.discard)
            _TAREAS_LLAMADA.add(bomba)  # sigue trabajando por su cuenta (con referencia, que no se pierda)
            bomba.add_done_callback(_TAREAS_LLAMADA.discard)
            bomba = None
            return
    finally:
        if bomba is not None and not bomba.done():
            bomba.cancel()

"""Una pregunta sobrevive a un corte de red. Al cambiar de wifi a datos la app vuelve por otra conexion y pide seguir ("retomar"),
o manda otra vez lo que no supo si llego, con el mismo id. Antes la PC lo hacia todo de nuevo ("recuerdame..." dejaba dos
recordatorios); ahora sigue con la que ya tenia y manda por la conexion nueva lo que falto."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict

from .tareas import lanzar

log = logging.getLogger("cerebro")
GUARDA = 180.0  # s que se recuerda una pregunta ya contestada, por si vuelve
ESPERA = 60.0   # s que sigue trabajando sin nadie conectado
MAXIMO = 12


class Vuelta:
    """Una pregunta en curso o recien contestada. Se usa como la funcion de enviar: guarda lo que se va diciendo, y aparte lo
    entrega a la conexion que toque. Quien contesta nunca espera a la red: una conexion muerta sin cerrar puede no devolver."""

    def __init__(self, firma):
        self.firma, self.enviar = firma, None
        self.dicho: list[dict] = []
        self.tarea: asyncio.Task | None = None
        self.ultimo = time.monotonic()
        self._entrega: asyncio.Task | None = None
        self._parada = False
        self._hay = asyncio.Event()

    async def __call__(self, d: dict):
        self.dicho.append(d)
        self.ultimo = time.monotonic()
        self._hay.set()
        await asyncio.sleep(0)

    def empezar(self, trabajo):
        self.tarea = asyncio.create_task(trabajo)
        self.tarea.add_done_callback(lambda _: self._hay.set())

    def entregar(self, enviar, desde: int = 0):
        """Lo que se diga va a esta conexion, desde el evento numero [desde] (los anteriores ya los tiene)."""
        self.dejar()
        self.enviar = enviar
        self._entrega = lanzar(self._entregar(enviar, max(0, desde)), "entregar")

    def parar(self):
        """Tocaste Parar o hablaste encima: la voz que faltaba mandar ya no se manda (ocupaba la red de la respuesta nueva)."""
        self._parada = True
        self.tarea.cancel()

    def dejar(self):
        if self._entrega is not None:
            self._entrega.cancel()

    async def _entregar(self, enviar, i: int):
        while True:
            self._hay.clear()
            while i < len(self.dicho):
                if self._parada and self.dicho[i].get("t") != "cancelado":
                    i += 1
                    continue
                try:
                    await enviar(self.dicho[i])
                except Exception as e:  # noqa: BLE001 - esa conexion murio (cada libreria lo dice a su modo); lo dicho queda guardado
                    log.info("[ws] respuesta sin entregar, por si vuelve: %s", e.__class__.__name__)
                    return
                i += 1
            if self.tarea.done() and i >= len(self.dicho):
                return
            await self._hay.wait()


class Vueltas:
    def __init__(self):
        self._de: OrderedDict[str, Vuelta] = OrderedDict()

    def nueva(self, id_: str, firma) -> Vuelta:
        v = self._de[id_] = Vuelta(firma)
        self._de.move_to_end(id_)
        while len(self._de) > MAXIMO:
            self._de.popitem(last=False)
        return v

    def buscar(self, id_: str) -> Vuelta | None:
        for k in [k for k, v in self._de.items() if time.monotonic() - v.ultimo > GUARDA and v.tarea.done()]:
            del self._de[k]
        return self._de.get(id_)

    def conocida(self, id_: str, firma, enviar) -> Vuelta | None:
        """La misma pregunta (mismo id y mismo contenido) que ya llego por otra conexion hace poco."""
        v = self.buscar(id_)
        return v if v is not None and v.firma == firma and v.enviar is not enviar else None

    def cancelar(self, id_: str):
        """Tocaste Parar. Tambien si fue sin conexion y el aviso llega despues, por otra."""
        if (v := self._de.pop(id_, None)) is not None:
            v.parar()

    def cerrar(self):
        """Se apaga el cerebro: nada queda trabajando."""
        for v in self._de.values():
            v.tarea.cancel()

    async def soltar(self, v: Vuelta, enviar, espera: float | None = None):
        """Se cerro su conexion: sigue un rato por si la app vuelve; si no, se cancela y se olvida."""
        if v.enviar is not enviar:
            return
        v.dejar()
        await asyncio.wait({v.tarea}, timeout=ESPERA if espera is None else espera)
        if not v.tarea.done() and v.enviar is enviar:
            v.tarea.cancel()
            for k in [k for k, x in self._de.items() if x is v]:
                del self._de[k]

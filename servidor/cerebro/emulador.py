"""Lentes virtuales: emulador de los Halo para desarrollar sin tenerlos.

El celular hace de lentes (su camara, su microfono y un boton en pantalla) y manda todo a la PC. Una pagina en la
PC del servidor (/emulador, solo desde esta PC) muestra en vivo:
  - lo que ve la camara del celular y lo que oye su microfono,
  - la pantalla de los Halo simulada (256 x 256, la misma caja de texto que usan sus scripts),
  - lo que Halo entendio (la transcripcion), lo que contesta y lo que va haciendo (ruta, herramientas, modelo),
  - la voz de la respuesta (como si saliera del altavoz de los lentes).
Desde la pagina tambien se puede "tocar" el boton (toque y toque largo) y elegir el modo (boton o siempre
escuchando): eso viaja al celular.

Para Halo una pregunta de los lentes virtuales es igual que una de los reales (origen "halo"): contesta igual.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
from collections import deque

from .tareas import lanzar

log = logging.getLogger("cerebro")

# lineas del registro que cuentan "lo que hace Halo" (solo mientras hay una pagina abierta)
PREFIJOS = ("[ruta]", "[agente]", "[herramienta", "[respuesta]", "[fiabilidad]", "[investigar]", "[documentos]",
            "[asistente]", "[revision]", "[composio]")
EVENTOS_ESPEJO = {"transcripcion", "delta", "fin", "herramienta", "audio", "audio_fin", "error", "cancelado",
                  "respaldo", "tarda"}


PESADOS = {"emu_cuadro", "app_cuadro", "obj_vistos"}  # no viajan a una pagina que esta en segundo plano
SOLO_EL_ULTIMO = {"emu_cuadro", "app_cuadro", "obj_vistos", "sub_texto", "casa_estado", "apr_estado"}


class Emulador:
    def __init__(self):
        self.paginas: set = set()       # funciones async enviar(dict) de cada pagina abierta
        self._colas: dict = {}          # lo que espera cada pagina: una lenta no frena al celular ni a las demas
        self._tareas: dict = {}
        self._como = ("", "")           # la app a la vista o en el fondo, y su error
        self._cargando: dict = {}       # pagina -> hasta cuando se espera que diga que ya pinto la ultima imagen
        self._guardado: dict = {}       # la imagen mas nueva que espera a que termine esa
        self._cuenta = {"n": 0, "hueco": 0.0, "ult": 0.0, "desde": 0.0}
        self.ocultas: set = set()       # paginas en segundo plano: no necesitan video
        self.celular = {"conectado": False, "modo": "boton", "estado": "", "oir": True, "visto": 0.0}
        self.ultimo_cuadro: str | None = None  # JPEG en base64
        self.hud = ""
        self.pide_detener = False  # pulsaste Detener en la PC: se repite hasta que el celular lo confirme
        self._registro = _AlRegistro(self)
        self.al_foto = None  # la foto grande que se pidio para leer un papel
        self.al_cuadro = self.al_mic = None  # reconocer objetos y las apps de los lentes tambien reciben esto

    @property
    def activo(self) -> bool:
        return bool(self.paginas)

    async def difundir(self, d: dict):
        """Manda algo a todas las paginas abiertas, sin esperar por ellas. Antes el celular se quedaba hasta 5 s parado por cada
        pagina lenta, y al vencerse esa espera la pagina seguia abierta pero congelada."""
        t = d.get("t")
        for enviar in list(self.paginas):
            if t in PESADOS and enviar in self.ocultas:
                continue
            if t == "emu_cuadro" and enviar in self._cargando:
                if time.monotonic() < self._cargando[enviar]:
                    self._guardado[enviar] = d  # con la red floja las imagenes hacian fila y se veian cada vez mas tarde
                    continue
                self._cargando[enviar] = time.monotonic() + 4
                self._guardado.pop(enviar, None)
            cola = self._colas.setdefault(enviar, deque())
            if t in SOLO_EL_ULTIMO:
                for x in [x for x in cola if x.get("t") == t]:
                    cola.remove(x)  # una imagen vieja ya no sirve
            elif t == "emu_mic" and sum(x.get("t") == t for x in cola) >= 10:
                cola.remove(next(x for x in cola if x.get("t") == t))
            elif len(cola) > 500:
                cola.popleft()
            cola.append(d)
            tarea = self._tareas.get(enviar)
            if tarea is None or tarea.done():
                self._tareas[enviar] = asyncio.get_running_loop().create_task(self._vaciar(enviar, cola))
        await asyncio.sleep(0)

    async def pinto(self, enviar):
        """La pagina ya pinto la ultima imagen: puede recibir la siguiente. Solo lo hacen las paginas que avisan."""
        self._cargando[enviar] = 0.0
        if (d := self._guardado.pop(enviar, None)) is not None and enviar not in self.ocultas:
            self._cargando[enviar] = time.monotonic() + 4
            self._colas.setdefault(enviar, deque()).append(d)
            tarea = self._tareas.get(enviar)
            if tarea is None or tarea.done():
                self._tareas[enviar] = asyncio.get_running_loop().create_task(self._vaciar(enviar, self._colas[enviar]))

    def _medir_llegada(self):
        """Cada 10 s, cuantas imagenes manda el celular y el hueco mas largo: si algo se traba, el registro dice donde."""
        ahora, c = time.monotonic(), self._cuenta
        if ahora - c["ult"] > 30:  # se acaba de encender
            c.update(n=0, hueco=0.0, desde=ahora, ult=ahora)
        c["hueco"] = max(c["hueco"], ahora - c["ult"])
        c["ult"], c["n"] = ahora, c["n"] + 1
        if ahora - c["desde"] >= 10:
            log.info("[lentes] el celular mando %d imagenes en %.0f s, hueco mayor %.1f s, paginas %d (%d en segundo plano)",
                     c["n"], ahora - c["desde"], c["hueco"], len(self.paginas), len(self.ocultas))
            c.update(n=0, hueco=0.0, desde=ahora)

    async def _vaciar(self, enviar, cola: deque):
        while cola and enviar in self.paginas:
            try:
                await asyncio.wait_for(enviar(cola.popleft()), timeout=20)
            except Exception:  # noqa: BLE001 - pagina cerrada o colgada
                self.quitar_pagina(enviar)
                if (cerrar := getattr(enviar, "cerrar", None)) is not None:
                    with contextlib.suppress(Exception):
                        await cerrar()  # asi la pagina se da cuenta y vuelve a conectarse
                return

    def agregar_pagina(self, enviar):
        self.paginas.add(enviar)
        if self._registro not in log.handlers:
            log.addHandler(self._registro)

    def quitar_pagina(self, enviar):
        self.paginas.discard(enviar)
        self.ocultas.discard(enviar)
        self._colas.pop(enviar, None)
        self._tareas.pop(enviar, None)
        self._cargando.pop(enviar, None)
        self._guardado.pop(enviar, None)
        if not self.paginas:
            log.removeHandler(self._registro)

    def resumen(self) -> dict:
        return {"t": "emu_estado", **self.celular, "hud": self.hud, "hay_cuadro": self.ultimo_cuadro is not None}

    async def del_celular(self, d: dict) -> bool:
        """Mensajes del celular (lentes virtuales). Devuelve True si era uno de estos."""
        t = d.get("t") or ""
        if not t.startswith("emu_"):
            return False
        if d.get("inicio") or t == "emu_salir":
            self.pide_detener = False
        self.celular["conectado"], self.celular["visto"] = True, time.time()
        if t == "emu_cuadro":
            jpeg = str(d.get("jpeg") or "")
            if jpeg and len(jpeg) < 600_000:  # una imagen chica de camara; nada enorme
                self.ultimo_cuadro = jpeg
                self._medir_llegada()
                if self.al_cuadro:
                    self.al_cuadro(jpeg)
                await self.difundir({"t": "emu_cuadro", "jpeg": jpeg})
        elif t == "emu_foto":
            if self.al_foto and len(str(d.get("jpeg") or "")) < 12_000_000:
                self.al_foto(d)
        elif t == "emu_mic":
            pcm = str(d.get("pcm") or "")
            if pcm and len(pcm) < 200_000:
                if self.al_mic:
                    self.al_mic(pcm)
                await self.difundir({"t": "emu_mic", "pcm": pcm, "tasa": 16000})
        elif t == "emu_hud":
            self.hud = str(d.get("texto") or "")[:600]
            await self.difundir({"t": "emu_hud", "texto": self.hud})
        elif t == "emu_estado":
            for k in ("modo", "estado"):
                if k in d:
                    self.celular[k] = str(d[k])[:40]
            como = (str(d.get("app") or "")[:20], str(d.get("error") or "")[:150])
            if "app" in d and como != self._como:
                self._como = como
                log.info("[lentes] app del celular: %s%s", como[0] or "?", f", {como[1]}" if como[1] else "")
            if "oir" in d:
                self.celular["oir"] = bool(d["oir"])
            await self.difundir(self.resumen())
        elif t == "emu_salir":
            self.celular["conectado"] = False
            self.ultimo_cuadro, self.hud = None, ""  # sin celular no se deja una imagen congelada
            await self.difundir(self.resumen())
        return True

    async def espejo(self, ev: dict):
        """Lo que la PC le contesta a los lentes virtuales tambien va a la pagina (transcripcion, respuesta, voz)."""
        if self.paginas and ev.get("t") in EVENTOS_ESPEJO:
            await self.difundir({**ev, "espejo": True})


class _AlRegistro(logging.Handler):
    """Copia a la pagina las lineas del registro que cuentan que esta haciendo Halo."""

    def __init__(self, emu: Emulador):
        super().__init__(level=logging.INFO)
        self.emu = emu

    def emit(self, record: logging.LogRecord):
        try:
            msg = record.getMessage()
            if not msg.startswith(PREFIJOS):
                return
            asyncio.get_running_loop()
        except RuntimeError:  # desde un hilo: no se puede mandar desde aqui
            return
        except Exception:  # noqa: BLE001
            return
        with contextlib.suppress(Exception):
            lanzar(self.emu.difundir({"t": "emu_actividad", "texto": msg[:300],
                                                 "hora": time.strftime("%H:%M:%S")}))


def a_json(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False)


def pcm_b64(pcm: bytes) -> str:
    return base64.b64encode(pcm).decode()

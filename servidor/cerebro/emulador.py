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

log = logging.getLogger("cerebro")

# lineas del registro que cuentan "lo que hace Halo" (solo mientras hay una pagina abierta)
PREFIJOS = ("[ruta]", "[agente]", "[herramienta", "[respuesta]", "[fiabilidad]", "[investigar]", "[documentos]",
            "[asistente]", "[revision]", "[composio]")
EVENTOS_ESPEJO = {"transcripcion", "delta", "fin", "herramienta", "audio", "audio_fin", "error", "cancelado",
                  "respaldo", "tarda"}


class Emulador:
    def __init__(self):
        self.paginas: set = set()       # funciones async enviar(dict) de cada pagina abierta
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
        """Manda algo a todas las paginas abiertas; una pagina que no contesta se saca."""
        if not self.paginas:
            return
        for enviar in list(self.paginas):
            try:
                await asyncio.wait_for(enviar(d), timeout=5)
            except Exception:  # noqa: BLE001 - pagina cerrada o colgada
                self.paginas.discard(enviar)

    def agregar_pagina(self, enviar):
        self.paginas.add(enviar)
        if self._registro not in log.handlers:
            log.addHandler(self._registro)

    def quitar_pagina(self, enviar):
        self.paginas.discard(enviar)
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
            bucle = asyncio.get_running_loop()
        except RuntimeError:  # desde un hilo: no se puede mandar desde aqui
            return
        except Exception:  # noqa: BLE001
            return
        with contextlib.suppress(Exception):
            bucle.create_task(self.emu.difundir({"t": "emu_actividad", "texto": msg[:300],
                                                 "hora": time.strftime("%H:%M:%S")}))


def a_json(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False)


def pcm_b64(pcm: bytes) -> str:
    return base64.b64encode(pcm).decode()

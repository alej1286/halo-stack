"""Guardian del modelo local: si Ollama se cae (o se cierra solo), lo vuelve a arrancar.

Sin Ollama fallan las respuestas rapidas y privadas, los avisos de correo y los habitos, asi que el
cerebro lo revisa cada minuto. Si no contesta dos veces seguidas, lo arranca (oculto, como tu usuario)
y vuelve a cargar el modelo en la GPU.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import proveedores

log = logging.getLogger("cerebro")

CADA = 60  # segundos entre revisiones
ESPERA_ENTRE_ARRANQUES = 300  # no reintentar arrancarlo mas de una vez cada 5 minutos
AJUSTES = {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0",
           "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_KEEP_ALIVE": "-1"}


def ejecutable_ollama() -> str | None:
    """ollama.exe: en el PATH o donde lo instala Windows."""
    for c in (shutil.which("ollama"),
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"):
        if c and Path(c).is_file():
            return str(c)
    return None


def _es_local(url: str) -> bool:
    return (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1")


async def vivo(url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            r = await c.get(f"{url.rstrip('/')}/api/version")
            return r.status_code == 200
    except Exception:
        return False


def arrancar(exe: str) -> None:
    banderas = 0
    if os.name == "nt":
        banderas = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([exe, "serve"], env={**os.environ, **AJUSTES}, creationflags=banderas,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True)


class Guardian:
    def __init__(self, cfg, comprobar=vivo, lanzar=arrancar, buscar=ejecutable_ollama, precalentar=None):
        self.cfg = cfg
        self.comprobar, self.lanzar, self.buscar = comprobar, lanzar, buscar
        self.precalentar = precalentar or proveedores.precalentar
        self.fallos = 0
        self.ultimo_arranque: float | None = None  # nunca lo ha arrancado

    def _locales(self) -> list[dict]:
        return [p for p in self.cfg.proveedores_activos().values()
                if p["tipo"] == "ollama" and p.get("motor") != "llamacpp" and _es_local(p.get("url", ""))]

    async def revisar(self) -> str:
        """Una revision. Devuelve que paso: 'ok', 'sin_ollama', 'esperando', 'arrancado' o 'no_arranco'."""
        locales = self._locales()
        if not locales:
            return "sin_ollama"
        url = locales[0]["url"]
        if await self.comprobar(url):
            self.fallos = 0
            return "ok"
        self.fallos += 1
        if self.fallos < 2 or (self.ultimo_arranque is not None
                                and time.monotonic() - self.ultimo_arranque < ESPERA_ENTRE_ARRANQUES):
            return "esperando"
        exe = self.buscar()
        if not exe:
            log.warning("[guardian] Ollama no contesta y no encuentro ollama.exe para arrancarlo")
            return "no_arranco"
        log.warning("[guardian] Ollama no contestaba: lo arranco de nuevo")
        self.ultimo_arranque = time.monotonic()
        try:
            self.lanzar(exe)
        except Exception as e:
            log.warning("[guardian] no pude arrancar Ollama: %s", e)
            return "no_arranco"
        for _ in range(30):
            if await self.comprobar(url):
                break
            await asyncio.sleep(1)
        else:
            log.warning("[guardian] arranque Ollama pero todavia no contesta")
            return "no_arranco"
        self.fallos = 0
        principal = self.cfg["modelo"].get("local_preferido", "local")
        p = self.cfg.proveedores_activos().get(principal) or locales[0]
        await self.precalentar(p)  # el modelo otra vez en la GPU: la proxima respuesta sale rapido
        log.info("[guardian] Ollama de vuelta con %s", p.get("modelo"))
        return "arrancado"

    async def programar(self):
        await asyncio.sleep(90)  # al arrancar la PC, Ollama tarda un poco en levantarse solo
        while True:
            try:
                await self.revisar()
            except Exception as e:
                log.warning("[guardian] %s", e)
            await asyncio.sleep(CADA)

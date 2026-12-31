"""Subtitulos en vivo para los lentes: si alguien habla en ingles, lo que dice sale escrito en la pantalla de Halo mientras
habla. El sonido se queda en la PC (Whisper local) y no se guarda: ni el audio ni el texto.

- Mientras se habla se transcribe lo que va de la frase cada medio segundo; al callar, la frase queda fija.
- En silencio no usa la tarjeta grafica. Lo que no es ingles se ignora hasta la siguiente pausa.
- Una frase muy larga se corta en su momento mas callado, para no transcribir cada vez mas audio."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections import deque
from pathlib import Path

import numpy as np

log = logging.getLogger("cerebro")

TASA = 16000
TROZO = 480            # 30 ms
CADA = 0.5             # cada cuanto se actualiza la frase que va
MINIMO = 0.7           # segundos de voz antes del primer intento
SILENCIO = 0.6         # callado este tiempo: la frase termino
LARGA = 9.0            # frase muy larga: se corta
SEGUIDO = 20.0         # hubo ingles hace menos de esto: basta con que lo parezca
EN_PANTALLA = 8.0      # cuanto queda la ultima frase
CABEN = 120            # letras que caben en la pantalla de los Halo sin apretar

PRENDER = re.compile(r"\b(?:activa|activame|pon|ponme|prende|prendeme|enciende|enciendeme|abre|quiero|empieza|muestrame|dame)\b(?: \w+){0,3} subtitulos?\b")
APAGAR = re.compile(r"\b(?:apaga|apagame|quita|quitame|cierra|desactiva|para|deten|termina|sin)\b(?: \w+){0,3} subtitulos?\b")
_INGLES = set("the and is are was were you your i'm it's that this what how why with have has do does did don't can can't will would "
              "they we he she of to for from not just be been my me at if there here about know think going get got".split())
_ESPANOL = set("el la los las de que y en un una es no se por con para mi tu su lo le esta este eso como pero si ya muy hay del al "
               "yo me te cuando donde porque".split())


def es_ingles(texto: str) -> bool:
    """Una frase ya escrita: ¿esta en ingles? (para que el asistente no le conteste a otra persona)"""
    p = re.findall(r"[a-záéíóúñ']+", (texto or "").lower().replace("’", "'"))
    en, es = sum(w in _INGLES for w in p), sum(w in _ESPANOL for w in p)
    return en > es and en >= max(1, len(p) * .15) and not re.search(r"[áéíóúñ¿¡]", texto or "")


def en_pantalla(anteriores: list[str], actual: str, caben: int = CABEN) -> str:
    """Lo ultimo que se dijo, sin cortar palabras: cabe en la pantalla de los lentes."""
    t = " ".join([*anteriores, actual]).strip()
    if len(t) <= caben:
        return t
    t = t[-caben:]
    return t[t.find(" ") + 1:]


class Subtitulos:
    def __init__(self, carpeta: Path, oir, difundir, al_celular=None, preparar=None):
        """oir(audio, seguro, seguido) -> (es ingles, texto); difundir(dict) a la pagina; al_celular(texto) a los lentes."""
        self.oir, self.difundir, self.al_celular = oir, difundir, al_celular
        self._ajustes = Path(carpeta) / "subtitulos.json"
        self.activa = False
        with contextlib.suppress(Exception):
            self.activa = bool(json.loads(self._ajustes.read_text(encoding="utf-8")).get("activa"))
        self.error, self.ms = "", 0
        self._tarea = None
        self._preparar, self._prep = preparar, None  # cargar Whisper antes de que alguien hable: tarda ~8 s la primera vez
        self._limpiar()

    def calentar(self):
        if self.activa and self._preparar is not None and (self._prep is None or self._prep.done()):
            async def cargar():
                with contextlib.suppress(Exception):
                    await self._preparar()
            self._prep = asyncio.get_running_loop().create_task(cargar())

    def _limpiar(self):
        self._cola = bytearray()
        self._previo: deque = deque(maxlen=10)   # 300 ms antes de la voz: no se pierde la primera silaba
        self._frase: list = []
        self._voz = 0.0                          # segundos con voz en la frase
        self._callado = 0.0
        self._ingles: bool | None = None         # None: todavia no se sabe
        self._niveles: deque = deque(maxlen=170)  # ~5 s
        self._dichas: deque = deque(maxlen=4)
        self._ultimo_ingles = -999.
        self._hecho = 0
        self._mostrado = ""
        self._visto = 0.0

    def estado(self) -> dict:
        return {"activa": self.activa, "error": self.error, "ms": self.ms}

    async def poner(self, activa: bool) -> dict:
        self.activa = bool(activa)
        with contextlib.suppress(OSError):
            self._ajustes.parent.mkdir(parents=True, exist_ok=True)
            self._ajustes.write_text(json.dumps({"activa": self.activa}), encoding="utf-8")
        self._limpiar()
        self.error = ""
        if not self.activa and self._tarea:
            self._tarea.cancel()
            self._tarea = None
        self.calentar()
        await self.difundir({"t": "sub_texto", "texto": "", "final": True})
        await self.difundir({"t": "sub_estado", **self.estado()})
        return self.estado()

    # ------------------------------------------------------------------ el sonido de los lentes
    def llego(self, pcm16: bytes):
        """Audio de 16 kHz, 16 bits, a medida que llega."""
        if not self.activa:
            return
        if self._prep is None:
            self.calentar()  # quedo encendido de antes: al llegar el primer sonido
        self._cola += pcm16
        n = len(self._cola) // (TROZO * 2)
        if n > 330:  # la PC estuvo ocupada mas de 10 s: lo viejo ya no sirve como subtitulo
            del self._cola[:(n - 100) * TROZO * 2]
            n = 100
        if n:
            datos = np.frombuffer(bytes(self._cola[:n * TROZO * 2]), np.int16).astype(np.float32).reshape(n, TROZO) / 32768
            del self._cola[:n * TROZO * 2]
            for t in datos:
                self._trozo(t)
        if self._tarea is None or self._tarea.done():
            self._tarea = asyncio.get_running_loop().create_task(self._trabajar())

    def _trozo(self, t):
        nivel = float(np.sqrt((t * t).mean()))
        self._niveles.append(nivel)
        piso = float(np.percentile(self._niveles, 15)) if len(self._niveles) > 10 else .004
        hay = nivel > max(.006, min(piso, .03) * 2.5)
        if hay:
            self._voz += .03
            self._callado = 0
        elif self._frase:
            self._callado += .03
        if self._frase or hay:
            if not self._frase:
                self._frase = list(self._previo)
            self._frase.append(t)
        self._previo.append(t)

    def _cortar(self) -> list:
        """La frase que termina. Si es por larga, hasta su momento mas callado del final; lo demas sigue en la proxima."""
        f = self._frase
        if self._callado >= SILENCIO:
            self._frase, self._voz, self._callado, self._hecho = [], 0., 0., 0
            return f
        ini = len(f) - int(2.5 / .03)
        energia = np.convolve([float((t * t).mean()) for t in f[ini:-5]], np.ones(4), "same")
        c = ini + int(energia.argmin())
        self._frase, self._voz, self._hecho = f[c:], (len(f) - c) * .03, 0
        return f[:c]

    async def _trabajar(self):
        while self.activa:
            await asyncio.sleep(.05)
            if self._mostrado and not self._frase and time.monotonic() - self._visto > EN_PANTALLA:
                self._dichas.clear()
                await self._mostrar("", True)
            if not self._frase:
                if not self._mostrado:
                    return  # nadie habla: la proxima voz lo despierta
                continue
            fin = self._callado >= SILENCIO or len(self._frase) * .03 >= LARGA
            if not fin and (self._voz < MINIMO or (len(self._frase) - self._hecho) * .03 < CADA or self._ingles is False):
                continue
            voz, sabia = self._voz, self._ingles
            trozos = self._cortar() if fin else list(self._frase)
            if fin and not self._frase:
                self._ingles = None
            if not fin:
                self._hecho = len(self._frase)
            if voz < .3 or sabia is False:
                continue  # un golpe, o una frase que no era en ingles
            t0 = time.perf_counter()
            try:
                si, texto = await self.oir(np.concatenate(trozos), sabia is True, time.monotonic() - self._ultimo_ingles < SEGUIDO)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.error = str(e)[:150] or e.__class__.__name__
                log.warning("[subtitulos] %s", self.error)
                await self.difundir({"t": "sub_estado", **self.estado()})
                await asyncio.sleep(5)
                continue
            self.ms = int((time.perf_counter() - t0) * 1000)
            if not fin or self._frase:
                self._ingles = si if (si or voz > 1.5) else None  # con poca voz todavia puede equivocarse
            if not si or not texto:
                continue
            self._ultimo_ingles = time.monotonic()
            await self._mostrar(texto, fin)
            if fin:
                self._dichas.append(texto)

    async def _mostrar(self, texto: str, final: bool):
        t = en_pantalla(list(self._dichas), texto) if texto else ""
        self._visto = time.monotonic()
        if t == self._mostrado and not final:
            return
        self._mostrado = t
        await self.difundir({"t": "sub_texto", "texto": t, "frase": texto, "final": final, "ms": self.ms})
        if self.al_celular is not None:
            with contextlib.suppress(Exception):
                await self.al_celular(t)

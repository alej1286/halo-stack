"""Voz natural para las respuestas.

- Voces neuronales de Microsoft (las de Edge, gratis): espanol latino muy natural. El texto que
  Halo dice se manda a Microsoft para convertirlo en voz; si falla, se usa Kokoro.
- Kokoro (modelo libre, corre en tu PC, sin internet): respaldo, o principal si eliges una voz de Kokoro.

Se sintetiza frase por frase mientras el modelo escribe, asi Halo empieza a hablar con la
primera frase y no espera la respuesta completa. Audio: PCM 16 bits mono 24 kHz.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import costo_cero, numeros, tarjeta, uso_modelos
from .tareas import lanzar

log = logging.getLogger("cerebro")
TASA = 24000
URL_MODELO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
URL_VOCES = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
VOCES_MICROSOFT = {
    "es-CU-BelkysNeural": "Belkys (mujer, cubana)",
    "es-CU-ManuelNeural": "Manuel (hombre, cubano)",
    "es-US-PalomaNeural": "Paloma (mujer, latina EE.UU.)",
    "es-US-AlonsoNeural": "Alonso (hombre, latino EE.UU.)",
    "es-MX-DaliaNeural": "Dalia (mujer, mexicana)",
    "es-MX-JorgeNeural": "Jorge (hombre, mexicano)",
}
VOCES_KOKORO = {"ef_dora": "Dora (mujer, local)", "em_alex": "Alex (hombre, local)",
                "em_santa": "Santa (hombre grave, local)"}
# Gemini TTS (Google, gratis con la clave de Gemini): la mas natural, pronuncia bien el ingles y llega en
# streaming (empieza a sonar antes de terminar la frase). La voz concreta (catalogo con acentos o una disenada)
# es "gemini:<id del catalogo>". Si falla o se acaba la cuota gratis, esa frase sale con Belkys (Microsoft).
# (catalogo de Google, dic. 2026: no hay acento cubano; remezclar el acento exige cuenta de pago)
VOCES_GEMINI = {
    "gemini:es-419-podcaster-15": "Gemini · latina de EE.UU. (mujer, muy natural, buen ingles)",
    "gemini:es-419-concierge-12": "Gemini · latino de EE.UU. (hombre, muy natural, buen ingles)",
    "gemini:es-419-podcaster-13": "Gemini · colombiana (mujer)",
    "gemini:es-419-assistant-2": "Gemini · mexicana (mujer, cercana)",
}
# Voz local (Qwen3-TTS en la GPU, servicio aparte): natural, buen ingles, sin internet ni cuota. Son voces
# ORIGINALES disenadas por descripcion (voz-local/referencia-*.wav). Si el servicio no esta listo o falla, esa
# frase sale con la voz de respaldo (voz.respaldo_local, por defecto la Gemini mexicana) y luego Microsoft.
VOCES_LOCAL = {
    "local:mexicana-cercana": "Local · latina cercana (sin internet ni cuota)",
    "local:cubana-cercana": "Local · cubana (sin internet ni cuota)",
}
RESPALDO_LOCAL = "gemini:es-419-assistant-2"
# frases que se repiten (saludo de la llamada y esperas): se guardan ya hechas por voz y suenan al instante
FRASES_FIJAS = ("Hola, te escucho.", "Dame un segundo.", "Déjame ver.", "Un momento.", "Ya te digo.", "A ver.")
VOCES = {**VOCES_LOCAL, **VOCES_GEMINI, **VOCES_MICROSOFT, **VOCES_KOKORO}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_TTS = "gemini-3.8-flash-lite-tts"  # la de menos latencia para conversar (ai.google.dev, dic. 2026)
GEMINI_ESTILO = ("Natural, calida y conversacional, como una persona real hablando por telefono, con ritmo agil. "
                 "Las palabras y nombres en ingles se pronuncian en ingles, como alguien bilingue de Miami.")
VOZ_POR_DEFECTO = "es-CU-BelkysNeural"
KOKORO_RESPALDO = {"es-CU-ManuelNeural": "em_alex", "es-US-AlonsoNeural": "em_alex", "es-MX-JorgeNeural": "em_alex"}

def es_gemini(v: str) -> bool:
    return v.startswith("gemini:") and len(v) > 7


def es_local(v: str) -> bool:
    return v in VOCES_LOCAL


_EN = set("the and you your is are to of for with what how can will this that it in on at my me please "
          "sure yes no do does have has i'm it's don't thanks hello hi".split())
_ES = set("el la los las de que y en un una es por para con no se lo mi tu te como está qué sí hola gracias "
          "del al pero muy ya hay".split())


def idioma_frase(texto: str) -> str:
    """'English' si la frase es claramente en ingles; si no, 'Spanish' (los nombres en ingles dentro de una
    frase en espanol los resuelve el modelo)."""
    t = texto.lower()
    if re.search(r"[áéíóúñ¿¡]", t):
        return "Spanish"
    palabras = re.findall(r"[a-z']+", t)
    en, es = sum(p in _EN for p in palabras), sum(p in _ES for p in palabras)
    return "English" if en >= 2 and en > es else "Spanish"


class ServicioLocal:
    """El proceso de voz local (voz_local_servicio.py en su propio entorno de uv). Se reutiliza entre reinicios
    del cerebro: si ya responde en el puerto con el mismo token, no se vuelve a cargar el modelo."""

    PUERTO = 8766

    def __init__(self, carpeta_halo: Path):
        self.dir = Path(carpeta_halo) / "voz-local"
        self.listo = False
        self.error = ""
        self._tarea: asyncio.Task | None = None
        self._pausa = 0.0
        self.al_listo = None  # se llama cuando el servicio queda listo (la Habla prepara las frases fijas)
        self.usado = 0.0  # ultima frase dicha con la voz local (para soltarla si nadie habla)

    def _token(self) -> str:
        import secrets
        self.dir.mkdir(parents=True, exist_ok=True)
        f = self.dir / "servicio.token"
        if not f.exists():
            f.write_text(secrets.token_hex(16), encoding="utf-8")
        return f.read_text(encoding="utf-8").strip()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.PUERTO}"

    async def _estado(self) -> dict | None:
        import httpx
        try:
            async with httpx.AsyncClient(timeout=3) as cli:
                r = await cli.get(f"{self.url}/estado", headers={"X-Token": self._token()})
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None

    def _lanzar(self):
        import shutil
        uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
        script = str(Path(__file__).with_name("voz_local_servicio.py"))
        orden = [uv, "run", "--no-project", "--python", "3.12", "--with", "faster-qwen3-tts", "--with",
                 "transformers==4.57.3", "--with", "soundfile", "--with", "psutil", "--with", "torch", "--with",
                 "torchaudio", "--index", "https://download.pytorch.org/whl/cu128", "python", script,
                 str(self.dir), str(self.PUERTO)]
        registro = open(self.dir / "servicio-uv.log", "ab")
        extra = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}  # sin ventana
        subprocess.Popen(orden, cwd=str(self.dir), stdout=registro, stderr=subprocess.STDOUT, **extra)

    async def asegurar(self):
        """Arranca (o reutiliza) el servicio en segundo plano; mientras carga, habla el respaldo."""
        if self.listo or (self._tarea and not self._tarea.done()) or time.monotonic() < self._pausa:
            return
        self.usado = time.monotonic()  # recien pedida: si no, la vigilancia la soltaba antes de terminar de cargar (~80 s)
        self._tarea = asyncio.create_task(self._arrancar())

    async def _arrancar(self):
        if not any(self.dir.glob("referencia-*.wav")):
            self.error = "faltan las voces disenadas (voz-local/referencia-*.wav)"
            log.warning("[habla] voz local: %s", self.error)
            return
        e = await self._estado()
        from . import cargas
        if e is None or not e.get("listo"):
            cargas.empezar("voz")
        if e is None:
            log.info("[habla] voz local: arrancando el servicio")
            await asyncio.to_thread(self._lanzar)
        for _ in range(240):  # hasta 8 min (la primera vez baja paquetes)
            e = await self._estado()
            if e and e.get("ram_mb"):
                cargas.avance("voz", e.get("ram_mb"))  # lo que lleva cargado de verdad (para la barra)
            if e and e.get("listo"):
                cargas.terminar("voz")
                self.listo, self.error = True, ""
                log.info("[habla] voz local lista: %s (RAM %s MB)", e.get("voces"), e.get("ram_mb"))
                if self.al_listo:
                    lanzar(self.al_listo())
                return
            if e and e.get("error"):
                break
            await asyncio.sleep(2)
        cargas.terminar("voz", ok=False)
        self.error = (e or {}).get("error") or "el servicio de voz local no arranco"
        self._pausa = time.monotonic() + 600  # se reintenta en 10 min
        log.warning("[habla] voz local no disponible: %s", self.error)

    async def flujo(self, texto: str, voz: str):
        import httpx
        self.usado = time.monotonic()
        nombre = voz.split(":", 1)[1]
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=2)) as cli:
            async with cli.stream("POST", f"{self.url}/hablar", headers={"X-Token": self._token()},
                                  json={"texto": texto, "voz": nombre, "idioma": idioma_frase(texto)}) as r:
                if r.status_code != 200:
                    detalle = (await r.aread()).decode(errors="ignore")[:200]
                    raise RuntimeError(f"voz local {r.status_code}: {detalle}")
                resto = b""
                async for b in r.aiter_bytes():
                    b = resto + b
                    par = len(b) // 2 * 2
                    resto = b[par:]
                    if par:
                        yield b[:par]

    def fallo(self):
        self.listo = False  # se revisa de nuevo en la proxima frase
        self._pausa = time.monotonic() + 10

    async def revivir(self) -> bool:
        """Si el servicio sigue vivo y listo (solo se trabo una frase o se reinicio), se vuelve a usar enseguida en
        vez de cambiar de voz."""
        e = await self._estado()
        if e and e.get("listo"):
            self.listo, self.error = True, ""
            return True
        return False

    async def vigilar(self, quedarse) -> None:
        """Cada minuto: si la voz local lleva 10 min sin decir nada, no hay llamada y no pediste dejar todo cargado
        (quedarse() da True), se suelta: ocupaba ~2,4 GB de RAM y parte de la tarjeta todo el dia aunque nadie
        hablara (la RAM se acababa y el modelo grande se apagaba)."""
        await asyncio.sleep(90)
        while True:
            try:
                ocioso = time.monotonic() - (self.usado or 0) > 600
                if ocioso and not quedarse() and (self.listo or await self._estado() is not None):
                    log.info("[habla] voz local: 10 min sin hablar, la suelto (vuelve sola al llamar)")
                    await self.apagar()
            except Exception as e:  # noqa: BLE001
                log.debug("[habla] vigilando la voz local: %s", e)
            await asyncio.sleep(60)

    async def apagar(self):
        import httpx
        self.listo = False
        try:
            async with httpx.AsyncClient(timeout=3) as cli:
                await cli.post(f"{self.url}/apagar", headers={"X-Token": self._token()})
        except Exception:
            pass


_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿️]")


def limpiar(texto: str) -> str:
    t = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", texto)       # enlaces markdown
    t = re.sub(r"https?://\S+", "", t)                    # direcciones web no se leen
    t = re.sub(r"[*_#`>|~]", "", t)
    t = _EMOJI.sub("", t)
    return re.sub(r"\s+", " ", t).strip()


class Frases:
    """Corta el texto que llega en streaming en frases para hablar cuanto antes.
    La primera puede cortarse en una coma (si ya es larga) para empezar mas rapido."""

    def __init__(self):
        self.buf = ""
        self.primera = True

    def agregar(self, trozo: str) -> list[str]:
        self.buf += trozo
        salida = []
        while True:
            # solo corta si despues viene un espacio: "47.300" o "Sr." a mitad de llegada no se parten
            m = re.search(r"(?<!\d)[.!?…:;](\s)|\n", self.buf)
            corte = m.end() if m else None
            # solo la primera se corta en una coma (desde 45 letras) para empezar rapido; las demas van
            # completas (hasta ~200 letras): cortar a media frase reinicia la entonacion y suena robotico
            limite = 45 if self.primera else 200
            if (corte is None or corte > limite + 40) and len(self.buf) > limite and \
                    not (m and corte <= limite + 40):
                c = re.search(r",\s", self.buf[20:]) if self.primera else None
                if c and 20 + c.end() < (corte or 10**9):
                    corte = 20 + c.end()
                elif (corte is None or corte > 130) and len(self.buf) > (130 if self.primera else 260):
                    # frase muy larga sin comas: corta antes de una conjuncion ("... campeon | tras vencer ...")
                    cs = list(re.finditer(r"\s(?=(?:y|e|o|que|tras|para|porque|pero|aunque|despu[eé]s|cuando|"
                                          r"con|sin|donde|mientras|seg[uú]n)\s)", self.buf[40:120]))
                    if cs:
                        corte = 40 + cs[-1].end()
                    elif corte is None and len(self.buf) > 160:
                        corte = self.buf.rfind(" ", 0, 140) + 1 or None
            if corte and not self.primera and corte < 120:
                # despues de la primera, se juntan frases cortas (hasta ~280 letras): cada corte reinicia la
                # entonacion, y muchas frases sueltas suenan a maquina leyendo
                finales = [x.end() for x in re.finditer(r"(?<!\d)[.!?…:;](\s)|\n", self.buf)]
                largo = [f for f in finales if 120 <= f <= 280]
                if largo:
                    corte = largo[0]
                elif len(self.buf) < 280:
                    break  # espera mas texto (lo anterior sigue sonando); al final sale con resto()
                else:
                    corte = max([f for f in finales if f <= 280] or [corte])
            if not corte:
                break
            salida.append(self.buf[:corte])
            self.buf = self.buf[corte:]
            self.primera = False
        return [f for f in (limpiar(x) for x in salida) if f]

    def resto(self) -> list[str]:
        r, self.buf = limpiar(self.buf), ""
        return [r] if r else []


class Habla:
    def __init__(self, cfg: dict, carpeta: Path):
        self.cfg = cfg
        self.carpeta = Path(carpeta) / "kokoro"
        self._k = None
        self._por_fallo = False  # Kokoro cargado en el procesador porque la tarjeta fallo
        self._k_en_gpu = False
        self.dispositivo = "sin cargar"
        self._error: str | None = None
        self.tiempos: list[str] = []  # ultimas sintesis: "ms/segundos de audio" (diagnostico)
        self._lock = asyncio.Lock()
        # En Windows Kokoro corre en su propio proceso: dentro del servidor ya estan cargadas otras
        # librerias de CUDA/ONNX (Whisper, embeddings) y Kokoro terminaba en la CPU (lento).
        self.usar_proceso = bool(cfg.get("habla_proceso", sys.platform == "win32"))
        self._proc: subprocess.Popen | None = None
        self._proc_no_antes = 0.0  # el proceso de voz fallo: se vuelve a probar pasado este momento
        self._plock = threading.Lock()
        self._ms_fallos = 0
        self._ms_pausa = 0.0  # hasta cuando no se intenta Microsoft (tras varios fallos seguidos)
        self.clave_gemini = None  # funcion que da la clave de Gemini (la pone el servidor; nunca se guarda aqui)
        self._g_pausa = 0.0       # hasta cuando no se intenta Gemini (cuota gratis agotada o fallos)
        self._g_fallos = 0
        self._g_voz_campo = "voice"  # como se llama el campo de la voz en la API (se ajusta solo si cambia)
        self.local = ServicioLocal(Path(carpeta))
        self.local.al_listo = self._llenar_fijas
        self._fijas: dict[tuple[str, str], bytes] = {}

    @property
    def archivos(self) -> tuple[Path, Path]:
        return self.carpeta / "kokoro-v1.0.onnx", self.carpeta / "voices-v1.0.bin"

    @property
    def kokoro_listo(self) -> bool:
        m, v = self.archivos
        return not self._error and m.exists() and v.exists()

    @property
    def microsoft(self) -> bool:
        """Usa las voces de Microsoft (salvo que esten fallando ahora mismo: entonces Kokoro un rato)."""
        return (self.voz_elegida in VOCES_MICROSOFT or es_gemini(self.voz_elegida)
                or es_local(self.voz_elegida)) and time.monotonic() >= self._ms_pausa

    @property
    def disponible(self) -> bool:
        if not self.cfg.get("voz_pc", True):
            return False
        return (self.voz_elegida in VOCES_MICROSOFT or es_gemini(self.voz_elegida) or es_local(self.voz_elegida)
                or self.kokoro_listo)

    def descargar(self):
        """La usa el actualizador: baja el modelo (~330 MB) una sola vez."""
        import httpx

        self.carpeta.mkdir(parents=True, exist_ok=True)
        for url, destino in zip((URL_MODELO, URL_VOCES), self.archivos):
            if destino.exists() and destino.stat().st_size > 1_000_000:
                continue
            tmp = destino.with_suffix(".parcial")
            with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for trozo in r.iter_bytes(1 << 20):
                        f.write(trozo)
            tmp.replace(destino)

    def _cargar(self):
        if self._por_fallo and not tarjeta.en_reposo():
            self._k = None  # paso el reposo: de vuelta a la tarjeta
        if self._k is None:
            try:
                self._k = self._abrir()
            except Exception as e:
                if not (tarjeta.es_de_onnx(e) and self._k_en_gpu):
                    raise
                tarjeta.fallo()  # fallo al cargar o al calentar en la tarjeta: en esta misma llamada, al procesador
                log.warning("[habla] Kokoro no cargo en la tarjeta (%s): uso el procesador", str(e)[:200])
                self._k = self._abrir()
        return self._k

    def _abrir(self):
        """Un Kokoro nuevo y caliente: en la tarjeta si se puede."""
        import onnxruntime as ort
        from kokoro_onnx import Kokoro

        m, v = self.archivos
        proveedores = ["CPUExecutionProvider"]
        self._por_fallo, self._k_en_gpu = tarjeta.en_reposo(), False
        if self.cfg.get("habla_gpu", True) and not self._por_fallo \
                and "CUDAExecutionProvider" in ort.get_available_providers():
            tarjeta.preparar()
            try:
                ort.preload_dlls()  # usa las DLL de CUDA que vienen con pip
            except Exception:
                pass
            # HEURISTIC: sin esto CUDA vuelve a probar algoritmos con cada largo de frase nuevo
            # (rapido en la prueba con la misma frase, lentisimo en una llamada real)
            proveedores.insert(0, ("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC",
                                                             "do_copy_in_default_stream": "1"}))
            self._k_en_gpu = True
        opciones = ort.SessionOptions()
        opciones.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        try:
            sesion = ort.InferenceSession(str(m), sess_options=opciones, providers=proveedores)
        except Exception as e:  # sin CUDA: CPU
            log.warning("[habla] GPU no disponible para Kokoro (%s); uso la CPU", e)
            if self._k_en_gpu and tarjeta.es_de_onnx(e):
                tarjeta.fallo()
                self._por_fallo = True
            sesion = ort.InferenceSession(str(m), sess_options=opciones, providers=["CPUExecutionProvider"])
        sesion.disable_fallback()  # ver tarjeta.py
        k = Kokoro.from_session(sesion, str(v))
        self._k_en_gpu = "CUDAExecutionProvider" in sesion.get_providers()
        self.dispositivo = "GPU" if self._k_en_gpu else "CPU"
        for frase in ("Hola.", "Hola, ¿cómo estás?", "Claro, ahora mismo lo reviso y te cuento lo que encuentre."):
            k.create(frase, voice=self.voz_kokoro, speed=1.0, lang="es")  # calienta con largos distintos
        log.info("[habla] Kokoro listo (%s, %s)", self.voz_kokoro, self.dispositivo)
        return k

    @property
    def voz_elegida(self) -> str:
        v = str(self.cfg.get("kokoro_voz", VOZ_POR_DEFECTO))
        return v if v in VOCES or es_gemini(v) else VOZ_POR_DEFECTO

    @property
    def voz(self) -> str:
        """La voz que suena ahora (la elegida, o la de Kokoro que la reemplaza si Microsoft falla)."""
        v = self.voz_elegida
        if es_local(v):
            if self.local.listo:
                return v
            v = self.voz_gemini or VOZ_POR_DEFECTO
        if es_gemini(v):
            if self.gemini:
                return v
            v = self.voz_microsoft
        if v in VOCES_MICROSOFT and not self.microsoft:
            return KOKORO_RESPALDO.get(v, "ef_dora")
        return v

    @property
    def voz_gemini(self) -> str:
        """La voz de Gemini que toca: la elegida, o el respaldo de la voz local."""
        v = self.voz_elegida
        if es_gemini(v):
            return v
        if es_local(v):
            r = str(self.cfg.get("respaldo_local") or RESPALDO_LOCAL)
            return r if es_gemini(r) else ""
        return ""

    @property
    def gemini(self) -> bool:
        """Gemini elegida (o de respaldo de la local), con clave y sin pausa por cuota o fallos."""
        return (bool(self.voz_gemini) and time.monotonic() >= self._g_pausa
                and bool(self.clave_gemini and self.clave_gemini()) and costo_cero.permitido(self._perfil_gemini()))

    def _perfil_gemini(self) -> dict:
        return costo_cero.voz(self.clave_gemini() if self.clave_gemini else "",
                              str(self.cfg.get("gemini_modelo") or GEMINI_TTS))

    @property
    def voz_kokoro(self) -> str:
        v = self.voz_elegida
        return v if v in VOCES_KOKORO else KOKORO_RESPALDO.get(v, "ef_dora")

    # ------------------------------------------------------------------ Gemini
    def _gemini_cuerpo(self, texto: str) -> dict:
        voz = self.voz_gemini.split(":", 1)[1] if self.voz_gemini else "Kore"
        if self._g_voz_campo == "voice":
            vc = {"voice": voz}
        else:  # forma anterior de la API
            vc = {"prebuiltVoiceConfig": {"voiceName": voz}}
        return {"contents": [{"role": "user", "parts": [
                    {"text": texto, "speechMetadata": {"style": str(self.cfg.get("gemini_estilo") or GEMINI_ESTILO)}}]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": vc}}}

    async def _gemini_flujo(self, texto: str):
        """PCM 24 kHz en trozos a medida que Google lo genera (streaming)."""
        import base64
        import httpx

        clave = self.clave_gemini() if self.clave_gemini else ""
        perfil = self._perfil_gemini()
        modelo = perfil["modelo"]
        costo_cero.exigir(perfil)
        url = f"{GEMINI_URL}/models/{modelo}:streamGenerateContent?alt=sse"
        t0 = time.perf_counter()
        primero, total, buf = None, 0, bytearray()
        async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as cli:
            for intento in range(2):
                uso_modelos.intentar(GEMINI_URL, modelo)
                async with cli.stream("POST", url, json=self._gemini_cuerpo(texto),
                                      headers={"x-goog-api-key": clave}) as r:
                    if r.status_code == 400 and intento == 0 and self._g_voz_campo == "voice":
                        detalle = (await r.aread()).decode(errors="ignore")
                        if "voice" in detalle.lower():  # la API usa el campo anterior: se prueba con el
                            self._g_voz_campo = "prebuilt"
                            continue
                        raise RuntimeError(f"Gemini 400: {detalle[:200]}")
                    if r.status_code != 200:
                        detalle = (await r.aread()).decode(errors="ignore")[:200]
                        costo_cero.ver_error(perfil, detalle, r.status_code)
                        if r.status_code == 429:
                            self._g_pausa = time.monotonic() + 900  # cuota gratis: Microsoft por 15 min
                        raise RuntimeError(f"Gemini {r.status_code}: {detalle}")
                    async for linea in r.aiter_lines():
                        if not linea.startswith("data:"):
                            continue
                        try:
                            d = json.loads(linea[5:])
                        except ValueError:
                            continue
                        for c in d.get("candidates") or []:
                            for parte in (c.get("content") or {}).get("parts") or []:
                                dato = (parte.get("inlineData") or parte.get("inline_data") or {}).get("data")
                                if dato:
                                    buf.extend(base64.b64decode(dato))
                        # el primer trozo en cuanto hay 0.3 s (empieza a sonar ya); los demas de 1 s (Google genera
                        # mas rapido que el tiempo real, asi no hay huecos y la version web no suena entrecortada)
                        if len(buf) >= (14400 if primero is None else 48000):
                            if buf[:4] == b"RIFF":  # por si llega con cabecera WAV
                                del buf[:44]
                            trozo = bytes(buf[: len(buf) // 2 * 2])
                            del buf[: len(trozo)]
                            primero = primero or (time.perf_counter() - t0) * 1000
                            total += len(trozo)
                            yield trozo
                    break
        if buf:
            if buf[:4] == b"RIFF":
                del buf[:44]
            total += len(buf) // 2 * 2
            yield bytes(buf[: len(buf) // 2 * 2])
        if not total:
            raise RuntimeError("Gemini no devolvio audio")
        self._g_fallos = 0
        ms, seg = (time.perf_counter() - t0) * 1000, total / 2 / TASA
        self.tiempos = (self.tiempos + [f"{primero or ms:.0f}/{ms:.0f} ms / {seg:.1f} s"])[-10:]
        log.info("[habla] gemini %.0f ms al primer sonido, %.0f ms para %.1f s: %s", primero or ms, ms, seg,
                 texto[:50])

    def _fallo_gemini(self, e: Exception):
        self._g_fallos += 1
        log.warning("[habla] voz de Gemini fallo (%s); esta frase con Microsoft", str(e)[:200])
        if self._g_fallos >= 2 and time.monotonic() >= self._g_pausa:
            self._g_pausa = time.monotonic() + 300
            self._g_fallos = 0

    async def _llenar_fijas(self):
        """Deja hechas las frases fijas con la voz local (al quedar lista)."""
        voz = self.voz_elegida  # la local ya esta lista: se cachea con su clave, no con la del respaldo
        for f in FRASES_FIJAS:
            try:
                partes = [t async for t in self._flujo(f)]
                if partes and self.voz == voz:  # si la local fallo a medias, no se guarda el respaldo con su clave
                    self._fijas[(voz, f.strip())] = b"".join(partes)
            except Exception as e:
                log.warning("[habla] no pude preparar '%s': %s", f, e)
                return
        log.info("[habla] frases fijas listas con %s", voz)

    async def flujo(self, texto: str):
        """Como _flujo, pero las frases fijas salen ya hechas (y se guardan la primera vez)."""
        clave = (self.voz, texto.strip())
        if clave[1] in FRASES_FIJAS and not os.environ.get("HALO_HABLA_FALSA"):
            if clave in self._fijas:
                yield self._fijas[clave]
                return
            partes = []
            async for t in self._flujo(texto):
                partes.append(t)
                yield t
            if partes and self.voz == clave[0]:  # solo si salio con esa voz (no con un respaldo a medias)
                self._fijas[clave] = b"".join(partes)
            return
        async for t in self._flujo(texto):
            yield t

    async def _flujo(self, texto: str):
        """La voz de una frase en trozos (local o Gemini en streaming) o de una vez (Microsoft/Kokoro)."""
        if es_local(self.voz_elegida) and not os.environ.get("HALO_HABLA_FALSA"):
            if not self.local.listo and await self.local.revivir():
                log.info("[habla] voz local respondio de nuevo: sigue la misma voz")
            if self.local.listo:
                # cifras y abreviaturas en palabras: la voz local leia mal "9480" o "SW" en una direccion
                decir = numeros.para_voz(texto) if idioma_frase(texto) == "Spanish" else texto
                for intento in (1, 2):  # una frase lenta o un tropiezo no cambia la voz: se reintenta con la misma
                    dio, t0, primero, total = False, time.perf_counter(), None, 0
                    try:
                        async for trozo in self.local.flujo(decir, self.voz_elegida):
                            dio = True
                            primero = primero or (time.perf_counter() - t0) * 1000
                            total += len(trozo)
                            yield trozo
                        self.dispositivo = "local (GPU)"
                        ms = (time.perf_counter() - t0) * 1000
                        self.tiempos = (self.tiempos + [f"{primero or ms:.0f}/{ms:.0f} ms / {total / 2 / TASA:.1f} s"])[-10:]
                        log.info("[habla] local %.0f ms al primer sonido, %.0f ms para %.1f s: %s", primero or ms, ms,
                                 total / 2 / TASA, texto[:50])
                        return
                    except Exception as e:
                        if dio:
                            return
                        if intento == 1 and await self.local.revivir():
                            log.info("[habla] voz local tropezo (%s): reintento con la misma voz",
                                     type(e).__name__)
                            continue
                        log.warning("[habla] voz local fallo (%s: %s); esta frase con el respaldo", type(e).__name__,
                                    str(e)[:200])
                        self.local.fallo()
                        break
            else:
                await self.local.asegurar()
        if self.gemini and not os.environ.get("HALO_HABLA_FALSA"):
            dio = False
            try:
                async for trozo in self._gemini_flujo(texto):
                    dio = True
                    yield trozo
                self.dispositivo = "Gemini (internet)"
                return
            except Exception as e:
                self._fallo_gemini(e)
                if dio:
                    return  # ya sono parte: no se repite la frase con otra voz
        yield await self.sintetizar(texto, sin_gemini=True)

    # ------------------------------------------------------------------ Microsoft
    @property
    def voz_microsoft(self) -> str:
        v = self.voz_elegida
        return v if v in VOCES_MICROSOFT else VOZ_POR_DEFECTO

    def _velocidad_ms(self) -> str:
        return f"{round((float(self.cfg.get('velocidad', 1.05)) - 1) * 100):+d}%"

    async def _microsoft(self, texto: str) -> bytes:
        import edge_tts
        import miniaudio

        t0 = time.perf_counter()
        mp3 = bytearray()
        async def bajar():
            async for c in edge_tts.Communicate(texto, self.voz_microsoft, rate=self._velocidad_ms()).stream():
                if c.get("type") == "audio":
                    mp3.extend(c["data"])
        await asyncio.wait_for(bajar(), timeout=8)
        if not mp3:
            raise RuntimeError("Microsoft no devolvio audio")
        d = await asyncio.to_thread(miniaudio.decode, bytes(mp3), output_format=miniaudio.SampleFormat.SIGNED16,
                                    nchannels=1, sample_rate=TASA)
        pcm = d.samples.tobytes()
        self._anotar(t0, len(pcm) / 2, texto)
        return pcm

    # ------------------------------------------------------------------ proceso aparte
    def _iniciar_proceso(self):
        with self._plock:
            if self._proc and self._proc.poll() is None:
                return
            self.carpeta.mkdir(parents=True, exist_ok=True)
            registro = open(self.carpeta / "kokoro.log", "ab")
            raiz = str(Path(__file__).resolve().parent.parent)
            extra = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # sin ventana
            self._proc = subprocess.Popen(
                [sys.executable, "-m", "cerebro.habla", "--proceso", str(self.carpeta.parent)],
                cwd=raiz, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=registro,
                env={**os.environ, "PYTHONPATH": raiz}, **extra)
            linea = self._proc.stdout.readline()
            if not linea:
                raise RuntimeError("el proceso de voz no arranco (ver kokoro.log)")
            listo = json.loads(linea)
            if not listo.get("listo"):
                raise RuntimeError(listo.get("error") or "el proceso de voz fallo")
            self.dispositivo = f"{listo.get('dispositivo')} (proceso aparte)"
            log.info("[habla] Kokoro en proceso aparte: %s", self.dispositivo)

    def _pedir_al_proceso(self, texto: str) -> bytes:
        with self._plock:
            p = self._proc
            pedido = {"texto": texto, "voz": self.voz_kokoro, "velocidad": float(self.cfg.get("velocidad", 1.05))}
            p.stdin.write((json.dumps(pedido) + "\n").encode())
            p.stdin.flush()
            cab = json.loads(p.stdout.readline() or b"{}")
            if not cab.get("ok"):
                raise RuntimeError(cab.get("error") or "el proceso de voz se cerro")
            pcm = p.stdout.read(int(cab["n"]))
            if len(pcm) != int(cab["n"]):
                raise RuntimeError("el proceso de voz se corto")
            return pcm

    def cerrar(self):
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    async def precargar(self):
        if not self.disponible:
            return
        if es_local(self.voz_elegida) and not os.environ.get("HALO_HABLA_FALSA") \
                and self.cfg.get("todo_cargado", False):
            # solo con "dejar todo cargado": por defecto la voz local se carga al llamar (pantalla de preparacion)
            await self.local.asegurar()  # en segundo plano; mientras carga habla el respaldo
        if (self.voz_elegida in VOCES_MICROSOFT or es_gemini(self.voz_elegida) or es_local(self.voz_elegida)) \
                and not os.environ.get("HALO_HABLA_FALSA"):
            try:  # prueba la conexion; Kokoro no se carga (deja libre la memoria de la GPU)
                await self._microsoft("Hola.")
                self.dispositivo = "Microsoft (internet)"
                log.info("[habla] voz de Microsoft lista: %s%s", self.voz_microsoft,
                         " (respaldo de Gemini)" if es_gemini(self.voz_elegida) else "")
                return
            except Exception as e:
                log.warning("[habla] voz de Microsoft no disponible (%s); uso Kokoro", e)
                self._fallo_microsoft()
        if not self.kokoro_listo:
            return
        if self.usar_proceso:
            try:
                await asyncio.to_thread(self._iniciar_proceso)
                return
            except Exception as e:
                log.warning("[habla] proceso de voz no disponible (%s); Kokoro va dentro del servidor", e)
                self._dejar_proceso()
        try:
            await asyncio.to_thread(self._cargar)
        except Exception as e:
            self._error = str(e)
            log.warning("[habla] Kokoro no pudo cargar, se usa la voz del telefono: %s", e)

    def _sintetizar(self, texto: str) -> bytes:
        if self.usar_proceso and time.monotonic() >= self._proc_no_antes:
            t0 = time.perf_counter()
            try:
                if not (self._proc and self._proc.poll() is None):
                    self._iniciar_proceso()  # se cerro: vuelve a arrancar
                pcm = self._pedir_al_proceso(texto)
                self._k = None  # si hubo que cargarlo aqui mientras tanto, ya no hace falta
                self._anotar(t0, len(pcm) / 2, texto)
                return pcm
            except Exception as e:
                log.warning("[habla] proceso de voz fallo (%s); sigo dentro del servidor", e)
                self.cerrar()
                self._dejar_proceso()
        return self._sintetizar_aqui(texto)

    def _dejar_proceso(self):
        """Sin el proceso de voz un rato (Kokoro va dentro del servidor); despues se vuelve a probar."""
        self._proc_no_antes = time.monotonic() + tarjeta.REPOSO

    def _anotar(self, t0: float, muestras: float, texto: str):
        ms, seg = (time.perf_counter() - t0) * 1000, muestras / TASA
        self.tiempos = (self.tiempos + [f"{ms:.0f} ms / {seg:.1f} s"])[-10:]
        log.info("[habla] %.0f ms para %.1f s: %s", ms, seg, texto[:50])

    def _sintetizar_aqui(self, texto: str, voz: str | None = None, velocidad: float | None = None) -> bytes:
        t0 = time.perf_counter()
        if os.environ.get("HALO_HABLA_FALSA"):  # pruebas: silencio del largo del texto
            return b"\0\0" * (len(texto) * 100)
        for intento in (1, 2):
            k = self._cargar()
            try:
                muestras, tasa = k.create(texto, voice=voz or self.voz_kokoro,
                                          speed=velocidad or float(self.cfg.get("velocidad", 1.05)), lang="es")
                break
            except Exception as e:
                if not tarjeta.es_de_onnx(e):
                    raise
                if self._k is k:
                    self._k = None
                if self._k_en_gpu:
                    tarjeta.fallo()
                if intento == 2:
                    raise
                log.warning("[habla] Kokoro fallo (%s): lo cargo de nuevo", str(e)[:200])
        muestras = np.asarray(muestras, dtype=np.float32)
        if tasa != TASA:  # por si cambia el modelo
            idx = np.linspace(0, len(muestras) - 1, int(len(muestras) * TASA / tasa))
            muestras = np.interp(idx, np.arange(len(muestras)), muestras).astype(np.float32)
        pcm = (np.clip(muestras, -1, 1) * 32767).astype(np.int16).tobytes()
        self._anotar(t0, len(muestras), texto)
        return pcm

    def _fallo_microsoft(self):
        self._ms_fallos += 1
        if self._ms_fallos >= 2:  # dos seguidos: Kokoro por 10 minutos y se vuelve a probar
            self._ms_pausa = time.monotonic() + 600
            self._ms_fallos = 0

    async def sintetizar(self, texto: str, sin_gemini: bool = False) -> bytes:
        if not sin_gemini and (self.gemini or (es_local(self.voz_elegida) and self.local.listo)) and \
                not os.environ.get("HALO_HABLA_FALSA"):
            return b"".join([t async for t in self.flujo(texto)])
        async with self._lock:
            if os.environ.get("HALO_HABLA_FALSA"):
                return b"\0\0" * (len(texto) * 100)
            if self.microsoft:
                try:
                    pcm = await self._microsoft(texto)
                    self._ms_fallos = 0
                    self.dispositivo = "Microsoft (internet)"
                    return pcm
                except Exception as e:
                    log.warning("[habla] voz de Microsoft fallo (%s); esta frase con Kokoro", e)
                    self._fallo_microsoft()
                    if not self.kokoro_listo:
                        raise
            return await asyncio.to_thread(self._sintetizar, texto)


def _proceso(carpeta: str):
    """Proceso de voz: lee pedidos JSON por stdin y devuelve PCM por stdout (lo usa Habla)."""
    salida = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)          # cualquier print (por ejemplo avisos de ONNX) va al registro, no al canal
    sys.stdout = sys.stderr
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(message)s")
    h = Habla({"voz_pc": True, "habla_proceso": False}, Path(carpeta))
    try:
        if os.environ.get("HALO_HABLA_FALSA"):
            h.dispositivo = "prueba"
        else:
            h._cargar()
        salida.write((json.dumps({"listo": True, "dispositivo": h.dispositivo}) + "\n").encode())
    except Exception as e:
        salida.write((json.dumps({"listo": False, "error": str(e)}) + "\n").encode())
        salida.flush()
        return
    salida.flush()
    for linea in sys.stdin.buffer:
        try:
            d = json.loads(linea)
            voz = d.get("voz") if d.get("voz") in VOCES_KOKORO else None
            pcm = h._sintetizar_aqui(str(d.get("texto", ""))[:2000], voz, float(d.get("velocidad", 1.05)))
            salida.write((json.dumps({"ok": True, "n": len(pcm)}) + "\n").encode() + pcm)
        except Exception as e:
            salida.write((json.dumps({"ok": False, "error": str(e)}) + "\n").encode())
        salida.flush()


if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--proceso":
    _proceso(sys.argv[2])

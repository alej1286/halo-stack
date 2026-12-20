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
VOCES = {**VOCES_GEMINI, **VOCES_MICROSOFT, **VOCES_KOKORO}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_TTS = "gemini-3.8-flash-lite-tts"  # la de menos latencia para conversar (ai.google.dev, dic. 2026)
GEMINI_ESTILO = ("Natural, calida y conversacional, como una persona real hablando por telefono, con ritmo agil. "
                 "Las palabras y nombres en ingles se pronuncian en ingles, como alguien bilingue de Miami.")
VOZ_POR_DEFECTO = "es-CU-BelkysNeural"
KOKORO_RESPALDO = {"es-CU-ManuelNeural": "em_alex", "es-US-AlonsoNeural": "em_alex", "es-MX-JorgeNeural": "em_alex"}

def es_gemini(v: str) -> bool:
    return v.startswith("gemini:") and len(v) > 7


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
        self.dispositivo = "sin cargar"
        self._error: str | None = None
        self.tiempos: list[str] = []  # ultimas sintesis: "ms/segundos de audio" (diagnostico)
        self._lock = asyncio.Lock()
        # En Windows Kokoro corre en su propio proceso: dentro del servidor ya estan cargadas otras
        # librerias de CUDA/ONNX (Whisper, embeddings) y Kokoro terminaba en la CPU (lento).
        self.usar_proceso = bool(cfg.get("habla_proceso", sys.platform == "win32"))
        self._proc: subprocess.Popen | None = None
        self._plock = threading.Lock()
        self._ms_fallos = 0
        self._ms_pausa = 0.0  # hasta cuando no se intenta Microsoft (tras varios fallos seguidos)
        self.clave_gemini = None  # funcion que da la clave de Gemini (la pone el servidor; nunca se guarda aqui)
        self._g_pausa = 0.0       # hasta cuando no se intenta Gemini (cuota gratis agotada o fallos)
        self._g_fallos = 0
        self._g_voz_campo = "voice"  # como se llama el campo de la voz en la API (se ajusta solo si cambia)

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
        return (self.voz_elegida in VOCES_MICROSOFT or es_gemini(self.voz_elegida)) and \
            time.monotonic() >= self._ms_pausa

    @property
    def disponible(self) -> bool:
        if not self.cfg.get("voz_pc", True):
            return False
        return self.voz_elegida in VOCES_MICROSOFT or es_gemini(self.voz_elegida) or self.kokoro_listo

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
        if self._k is None:
            import onnxruntime as ort
            from kokoro_onnx import Kokoro

            from .voz import _preparar_cuda

            m, v = self.archivos
            proveedores = ["CPUExecutionProvider"]
            if self.cfg.get("habla_gpu", True) and "CUDAExecutionProvider" in ort.get_available_providers():
                _preparar_cuda()
                try:
                    ort.preload_dlls()  # usa las DLL de CUDA que vienen con pip
                except Exception:
                    pass
                # HEURISTIC: sin esto CUDA vuelve a probar algoritmos con cada largo de frase nuevo
                # (rapido en la prueba con la misma frase, lentisimo en una llamada real)
                proveedores.insert(0, ("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC",
                                                                 "do_copy_in_default_stream": "1"}))
            opciones = ort.SessionOptions()
            opciones.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            try:
                sesion = ort.InferenceSession(str(m), sess_options=opciones, providers=proveedores)
            except Exception as e:  # sin CUDA: CPU
                log.warning("[habla] GPU no disponible para Kokoro (%s); uso la CPU", e)
                sesion = ort.InferenceSession(str(m), sess_options=opciones, providers=["CPUExecutionProvider"])
            self._k = Kokoro.from_session(sesion, str(v))
            self.dispositivo = "GPU" if "CUDAExecutionProvider" in sesion.get_providers() else "CPU"
            for frase in ("Hola.", "Hola, ¿cómo estás?", "Claro, ahora mismo lo reviso y te cuento lo que encuentre."):
                self._k.create(frase, voice=self.voz_kokoro, speed=1.0, lang="es")  # calienta con largos distintos
            log.info("[habla] Kokoro listo (%s, %s)", self.voz_kokoro, self.dispositivo)
        return self._k

    @property
    def voz_elegida(self) -> str:
        v = str(self.cfg.get("kokoro_voz", VOZ_POR_DEFECTO))
        return v if v in VOCES or es_gemini(v) else VOZ_POR_DEFECTO

    @property
    def voz(self) -> str:
        """La voz que suena ahora (la elegida, o la de Kokoro que la reemplaza si Microsoft falla)."""
        v = self.voz_elegida
        if es_gemini(v):
            if self.gemini:
                return v
            v = self.voz_microsoft
        if v in VOCES_MICROSOFT and not self.microsoft:
            return KOKORO_RESPALDO.get(v, "ef_dora")
        return v

    @property
    def gemini(self) -> bool:
        """Gemini elegida, con clave y sin pausa por cuota o fallos."""
        return (es_gemini(self.voz_elegida) and time.monotonic() >= self._g_pausa
                and bool(self.clave_gemini and self.clave_gemini()))

    @property
    def voz_kokoro(self) -> str:
        v = self.voz_elegida
        return v if v in VOCES_KOKORO else KOKORO_RESPALDO.get(v, "ef_dora")

    # ------------------------------------------------------------------ Gemini
    def _gemini_cuerpo(self, texto: str) -> dict:
        voz = self.voz_elegida.split(":", 1)[1] if es_gemini(self.voz_elegida) else "Kore"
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
        modelo = str(self.cfg.get("gemini_modelo") or GEMINI_TTS)
        url = f"{GEMINI_URL}/models/{modelo}:streamGenerateContent?alt=sse"
        t0 = time.perf_counter()
        primero, total, buf = None, 0, bytearray()
        async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as cli:
            for intento in range(2):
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

    async def flujo(self, texto: str):
        """La voz de una frase en trozos (Gemini en streaming) o de una vez (Microsoft/Kokoro)."""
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
        if (self.voz_elegida in VOCES_MICROSOFT or es_gemini(self.voz_elegida)) and \
                not os.environ.get("HALO_HABLA_FALSA"):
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
                self.usar_proceso = False
        try:
            await asyncio.to_thread(self._cargar)
        except Exception as e:
            self._error = str(e)
            log.warning("[habla] Kokoro no pudo cargar, se usa la voz del telefono: %s", e)

    def _sintetizar(self, texto: str) -> bytes:
        if self.usar_proceso:
            t0 = time.perf_counter()
            try:
                if not (self._proc and self._proc.poll() is None):
                    self._iniciar_proceso()  # se cerro: vuelve a arrancar
                pcm = self._pedir_al_proceso(texto)
                self._anotar(t0, len(pcm) / 2, texto)
                return pcm
            except Exception as e:
                log.warning("[habla] proceso de voz fallo (%s); sigo dentro del servidor", e)
                self.cerrar()
                self.usar_proceso = False
        return self._sintetizar_aqui(texto)

    def _anotar(self, t0: float, muestras: float, texto: str):
        ms, seg = (time.perf_counter() - t0) * 1000, muestras / TASA
        self.tiempos = (self.tiempos + [f"{ms:.0f} ms / {seg:.1f} s"])[-10:]
        log.info("[habla] %.0f ms para %.1f s: %s", ms, seg, texto[:50])

    def _sintetizar_aqui(self, texto: str, voz: str | None = None, velocidad: float | None = None) -> bytes:
        t0 = time.perf_counter()
        if os.environ.get("HALO_HABLA_FALSA"):  # pruebas: silencio del largo del texto
            return b"\0\0" * (len(texto) * 100)
        muestras, tasa = self._cargar().create(texto, voice=voz or self.voz_kokoro,
                                               speed=velocidad or float(self.cfg.get("velocidad", 1.05)), lang="es")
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
        if not sin_gemini and self.gemini and not os.environ.get("HALO_HABLA_FALSA"):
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

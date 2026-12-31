"""Voz a texto con Whisper local (faster-whisper). Recibe PCM 16 bits mono 16 kHz.

- En la GPU (RTX) usa large-v3-turbo: entiende mucho mejor el espanol y tarda ~0.3 s.
- Si la GPU no esta disponible, cae solo a 'small' en la CPU (no se rompe nada).
- Le pasa a Whisper los nombres que ya conoce (tu esposa, tu trabajo...) para que los
  escriba bien, y descarta las "alucinaciones" tipicas de Whisper en silencio.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import contextlib
import glob
import logging
import os
import re
import sys
import time

import numpy as np

TASA = 16000
log = logging.getLogger("cerebro")

ALUCINACIONES = re.compile(
    r"(subt[ií]tulo|amara\.org|gracias por ver|suscr[ií]bete|dale like|gracias por su atenci[oó]n|"
    r"m[uú]sica de fondo|♪|\[m[uú]sica\]|transcripci[oó]n)", re.I)

# lo que Whisper "oye" en ingles cuando nadie habla
ALUCINACIONES_EN = re.compile(r"(?:thank you\.?|thanks for watching[.!]?|you|bye\.?|\.|subtitles by .*|\[.*\]|\(.*\))$", re.I)


# medidos con tus grabaciones reales: en silencio el sonido mas fuerte (percentil 90 de ventanas de 30 ms) queda
# por debajo de ~250; al hablar pasa de 500. Una o dos palabras con menos de 0.3 s de voz son ruido.
NIVEL_MINIMO = 300.0
VOZ_MINIMA_S = 0.3


def energia(audio) -> tuple[float, float]:
    """(nivel: percentil 90 del volumen por ventanas de 30 ms en escala de 16 bits, segundos con voz)."""
    a = np.asarray(audio, dtype=np.float32)
    v = 480
    n = len(a) // v
    if n == 0:
        return 0.0, 0.0
    rms = np.sqrt(np.mean((a[: n * v].reshape(n, v) * 32768.0) ** 2, axis=1))
    piso = float(np.percentile(rms, 10))  # el ruido de fondo (lo mas bajo del audio)
    nivel = float(np.percentile(rms, 90))
    con_voz = float(np.sum(rms > max(600.0, piso * 3)) * v / TASA)
    return nivel, con_voz


def _preparar_cuda():
    """En Windows las DLL de CUDA vienen en los paquetes nvidia-* de pip: se agregan a la busqueda."""
    if sys.platform != "win32":
        return
    for base in list(sys.path):
        for carpeta in glob.glob(os.path.join(base, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(carpeta)
            except (OSError, AttributeError):
                pass
            if carpeta not in os.environ.get("PATH", ""):
                os.environ["PATH"] = carpeta + os.pathsep + os.environ.get("PATH", "")


class Whisper:
    def __init__(self, cfg: dict, nombres=None, vocabulario=None, carpeta=None):
        self.cfg = cfg
        self.nombres = nombres  # funcion que devuelve nombres conocidos (para escribirlos bien)
        self.vocabulario = vocabulario  # funcion: tus palabras (familia, lugares, tramites) que Whisper debe conocer
        self.carpeta = carpeta  # donde guardar las ultimas frases (para comparar motores de voz con tu voz real)
        self._m = None
        self.descripcion = "sin cargar"
        self._lock = asyncio.Lock()
        self._carga = None

    def _intentos(self) -> list[tuple[str, str, str]]:
        disp = self.cfg.get("dispositivo", "auto")
        modelo = self.cfg.get("whisper", "large-v3-turbo")
        intentos = []
        if disp in ("auto", "cuda"):
            intentos.append((modelo, "cuda", "int8_float16"))
        if disp in ("auto", "cpu"):
            intentos.append((modelo if disp == "cpu" else self.cfg.get("whisper_cpu", "small"), "cpu", "int8"))
        return intentos

    def _cargar(self):
        if self._m is not None:
            return self._m
        from faster_whisper import WhisperModel

        from . import cargas
        cargas.empezar("whisper")
        try:
            return self._cargar_de_verdad(WhisperModel)
        finally:
            cargas.terminar("whisper", ok=self._m is not None)

    def _cargar_de_verdad(self, WhisperModel):  # noqa: N803
        errores = []
        for nombre, disp, tipo in self._intentos():
            try:
                if disp == "cuda":
                    _preparar_cuda()
                    import ctranslate2

                    if ctranslate2.get_cuda_device_count() == 0:
                        raise RuntimeError("no hay GPU CUDA")
                m = WhisperModel(nombre, device=disp, compute_type=tipo, cpu_threads=6 if disp == "cpu" else 0)
                # prueba real: las DLL de CUDA a veces fallan recien al usarlas
                list(m.transcribe(np.zeros(TASA, dtype=np.float32), language="es", beam_size=1)[0])
                self._m, self.descripcion = m, f"{nombre} en {'GPU' if disp == 'cuda' else 'CPU'}"
                log.info("[voz] whisper listo: %s", self.descripcion)
                return m
            except Exception as e:  # sigue con la siguiente opcion
                errores.append(f"{nombre}/{disp}: {e}")
                log.warning("[voz] no pude usar %s en %s: %s", nombre, disp, e)
        raise RuntimeError("Whisper no pudo cargar: " + " | ".join(errores))

    async def precargar(self):
        if self._carga is None:
            self._carga = asyncio.ensure_future(asyncio.to_thread(self._cargar))
        try:
            await self._carga
        except Exception:
            self._carga = None
            raise

    def _prompt(self) -> str:
        # en Miami se mezclan nombres y frases en ingles: el ejemplo le ensena a Whisper a escribirlos en ingles
        # (antes los nombres en ingles salian como palabras inventadas). Tus nombres y las palabras de tramites
        # van aqui mismo: pasarlas ademas como hotwords cortaba la transcripcion a media frase (probado 24/12).
        base = ("Conversación en español latino con Halo, el asistente, en Miami. A veces digo nombres o frases "
                "en inglés, por ejemplo: busca Home Depot en Bird Road, o Walgreens Pharmacy.")
        lista = self._palabras_clave()
        return base + (" Palabras: " + lista + "." if lista else "")

    # palabras de tramites y apps que se dicen en voz alta y Whisper escribia mal (siglas, formularios)
    TERMINOS = ["USCIS", "I-589", "I-131", "I-765", "I-485", "I-130", "EOIR", "ICE", "parole", "asilo",
                "Medicaid", "Medicare", "Social Security", "Seguro Social", "A-Number", "Google Keep", "Gmail",
                "Google Drive", "WhatsApp", "Zelle", "Halo"]

    def _palabras_clave(self) -> str:
        """Tus nombres (familia primero), lugares y tramites para la pista de Whisper. Corto: Whisper solo mira
        ~220 tokens de pista y el resto se lo come la respuesta."""
        try:
            propias = list(self.vocabulario() if self.vocabulario else [])
        except Exception:
            propias = []
        try:
            nombres = [n for n in (self.nombres() if self.nombres else []) if n and n != "Tú"]
        except Exception:
            nombres = []
        extra: list[str] = []
        with contextlib.suppress(Exception):
            if self.carpeta:
                from . import entrenar_voz
                extra = entrenar_voz.palabras_extra(self.carpeta)  # las que estas practicando ("llevo")
        vistas, out, largo = set(), [], 0
        for w in extra + propias + nombres[:30] + self.TERMINOS:
            k = (w or "").lower()
            if w and k not in vistas and largo + len(w) + 2 <= 420:
                vistas.add(k)
                out.append(w)
                largo += len(w) + 2
        return ", ".join(out)

    @staticmethod
    def _espanol_o_ingles(m, audio) -> str:
        """'en' solo si Whisper esta claramente seguro de que hablaste en ingles; si no, 'es' (los nombres en
        ingles dentro de una frase en espanol los resuelve el prompt)."""
        try:
            _, _, probs = m.detect_language(audio)
            p = dict(probs)
            return "en" if p.get("en", 0) > 0.6 and p.get("en", 0) > 2 * p.get("es", 0) else "es"
        except Exception:
            return "es"

    async def transcribir(self, pcm16: bytes, idioma: str | None = "config", guardar: bool = True) -> str:
        """idioma: "config" (el de los ajustes), None para detectarlo solo (notas de voz en ingles o espanol).
        Solo tu propia voz (idioma "config": llamadas y dictado) se guarda para pruebas y entrenamiento; las notas
        de voz de otras personas (idioma None) nunca."""
        if len(pcm16) < TASA * 2 * 0.25:
            return ""
        audio = np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
        if float(np.sqrt(np.mean(audio ** 2))) < 0.002:  # silencio total
            return ""
        prompt = self._prompt()
        claves = ""  # todo va en el prompt (ver _prompt)
        async with self._lock:
            await self.precargar()
            texto = await asyncio.to_thread(self._transcribir, audio, prompt, idioma, claves)
            seguridad = getattr(self, "_seguridad", None)
        if guardar and idioma == "config":
            with contextlib.suppress(Exception):
                self._guardar_muestra(pcm16, texto)
            with contextlib.suppress(Exception):
                from . import entrenar_voz
                entrenar_voz.guardar_de_llamada(self.carpeta, pcm16, texto, seguridad)
        return texto

    async def con_tiempos(self, audio) -> list[tuple[float, float, str]]:
        """El sonido de un video del usuario: (inicio, fin, lo que dice). No guarda nada."""
        def hacer():
            segs, _ = self._cargar().transcribe(audio, language=self.cfg.get("idioma") or "es", beam_size=1, temperature=0.0, vad_filter=True,
                                                condition_on_previous_text=False)
            return [(s.start, s.end, s.text.strip()) for s in segs if s.text.strip() and not (s.no_speech_prob > .6 and s.avg_logprob < -1)
                    and s.avg_logprob > -1.2 and not (ALUCINACIONES.search(s.text) and len(s.text) < 80)]
        async with self._lock:
            await self.precargar()
            return await asyncio.to_thread(hacer)

    async def oir_ingles(self, audio, seguro: bool = False, seguido: bool = False) -> tuple[bool, str]:
        """Para los subtitulos en vivo: (se habla en ingles, lo que dice). seguro: ya se sabe que es ingles; seguido: hubo
        ingles hace poco. No guarda nada ni usa tus palabras: puede ser la voz de otra persona."""
        def hacer():
            m = self._cargar()
            pico = float(np.abs(audio).max()) or 1.
            a = np.clip(audio * min(8., .6 / pico), -1, 1).astype(np.float32)  # quien habla puede estar lejos
            if not seguro:
                p = dict(m.detect_language(a)[2])
                en = p.get("en", 0)
                if not (en > .35 if seguido else en > .6) or en < 1.5 * p.get("es", 0):
                    return False, ""
            segs, _ = m.transcribe(a, language="en", beam_size=1, temperature=0.0, condition_on_previous_text=False,
                                   without_timestamps=True, vad_filter=False)
            t = " ".join(s.text.strip() for s in segs if not (s.no_speech_prob > .6 and s.avg_logprob < -1) and s.compression_ratio < 2.4)
            t = re.sub(r"\s+", " ", t).strip()
            if ALUCINACIONES_EN.match(t):
                t = ""
            return True, t
        async with self._lock:
            await self.precargar()
            return await asyncio.to_thread(hacer)

    def _guardar_muestra(self, pcm16: bytes, texto: str):
        """Guarda las ultimas 40 frases (audio y lo que entendio Whisper), solo en esta PC y por 7 dias, para
        probar otros motores de voz con tu voz real. Se apaga con voz.guardar_muestras = false."""
        if not self.carpeta or not self.cfg.get("guardar_muestras", True) or len(pcm16) < TASA * 2:
            return
        import wave
        d = Path(self.carpeta) / "voz_muestras"
        d.mkdir(parents=True, exist_ok=True)
        nombre = d / f"{int(time.time() * 1000)}"
        with wave.open(str(nombre) + ".wav", "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(TASA)
            w.writeframes(pcm16)
        Path(str(nombre) + ".txt").write_text(texto or "", "utf-8")
        viejas = sorted(d.glob("*.wav"))
        limite = time.time() - 7 * 86400
        for i, f in enumerate(viejas):
            if i < len(viejas) - 40 or f.stat().st_mtime < limite:
                for g in (f, f.with_suffix(".txt")):
                    with contextlib.suppress(OSError):
                        g.unlink()

    def _transcribir(self, audio, prompt: str, idioma: str | None = "config", claves: str = "") -> str:
        t0 = time.perf_counter()
        nivel, con_voz = energia(audio)
        propia = idioma == "config"  # tu voz en llamada o dictado; las notas de voz de otros pueden venir bajas
        if propia and nivel < float(self.cfg.get("nivel_minimo", NIVEL_MINIMO)):
            # silencio o un ruido muy bajo: Whisper (sobre todo el entrenado con tu voz) "oye" un "¿Qué?" o un
            # "Gracias" que nadie dijo, y eso cortaba la respuesta en curso
            self._seguridad = 0.0
            log.info("[voz] silencio (nivel %.0f, %.1f s de audio): no se transcribe", nivel, len(audio) / TASA)
            return ""
        m = self._cargar()
        lengua = (self.cfg.get("idioma") or None) if idioma == "config" else idioma
        if lengua == "es":
            # espanol por defecto, pero si hablas en ingles se transcribe en ingles (antes lo forzaba a espanol
            # y una frase en ingles salia como palabras inventadas). Detectarlo cuesta ~50 ms en la GPU.
            lengua = self._espanol_o_ingles(m, audio)
        segs, _ = m.transcribe(
            audio, language=lengua, beam_size=int(self.cfg.get("beam", 1)),
            # el telefono ya recorta los silencios: sin VAD extra y en una sola pasada (temperature=0),
            # asi no hay re-decodificaciones que tripliquen el tiempo
            vad_filter=bool(self.cfg.get("vad", False)), temperature=0.0,
            condition_on_previous_text=False, initial_prompt=prompt or None, without_timestamps=True,
            hotwords=claves or None)
        partes = []
        probs = []
        for s in segs:
            probs.append(s.avg_logprob)
            if s.no_speech_prob > 0.6 and s.avg_logprob < -1.0:
                continue  # Whisper no esta seguro de que haya voz
            t = s.text.strip()
            if t and not (ALUCINACIONES.search(t) and len(t) < 80):
                partes.append(t)
        texto = " ".join(partes).strip()
        if texto and texto.strip(" .,¿?¡!") == "":
            texto = ""
        palabras = [w for w in re.split(r"[\s,.;:¿?¡!]+", texto) if w]
        if propia and texto and len(palabras) <= 2 and con_voz < float(self.cfg.get("voz_minima_s", VOZ_MINIMA_S)):
            # una o dos palabras con apenas un golpe de sonido: es ruido que Whisper convirtio en palabra
            log.info("[voz] descartado por ruido (%.2f s con voz): %s", con_voz, texto[:40])
            texto = ""
        # que tan seguro estuvo Whisper (0 a 1): sirve para mostrarte solo las frases que pudieron salir mal
        self._seguridad = round(float(np.exp(min(probs))), 2) if probs else 0.0
        log.info("[voz] %.0f ms (%.1f s de audio): %s", (time.perf_counter() - t0) * 1000, len(audio) / TASA,
                 texto[:80])
        return texto

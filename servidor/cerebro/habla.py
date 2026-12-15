"""Voz natural para las respuestas: Kokoro (modelo libre, corre en tu PC, sin internet).

Se sintetiza frase por frase mientras el modelo escribe, asi Halo empieza a hablar con la
primera frase y no espera la respuesta completa. Audio: PCM 16 bits mono 24 kHz.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("cerebro")
TASA = 24000
URL_MODELO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
URL_VOCES = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
VOCES = {"ef_dora": "Dora (mujer)", "em_alex": "Alex (hombre)", "em_santa": "Santa (hombre, grave)"}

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
            if not m and self.primera and len(self.buf) > 60:
                m = re.search(r",\s", self.buf[20:])
                if m:
                    corte = 20 + m.end()
                    salida.append(self.buf[:corte])
                    self.buf = self.buf[corte:]
                    self.primera = False
                    continue
            if not m:
                break
            salida.append(self.buf[:m.end()])
            self.buf = self.buf[m.end():]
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
        self._lock = asyncio.Lock()

    @property
    def archivos(self) -> tuple[Path, Path]:
        return self.carpeta / "kokoro-v1.0.onnx", self.carpeta / "voices-v1.0.bin"

    @property
    def disponible(self) -> bool:
        if not self.cfg.get("voz_pc", True) or self._error:
            return False
        m, v = self.archivos
        return m.exists() and v.exists()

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
                proveedores.insert(0, "CUDAExecutionProvider")
            opciones = ort.SessionOptions()
            opciones.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            try:
                sesion = ort.InferenceSession(str(m), sess_options=opciones, providers=proveedores)
            except Exception as e:  # sin CUDA: CPU
                log.warning("[habla] GPU no disponible para Kokoro (%s); uso la CPU", e)
                sesion = ort.InferenceSession(str(m), sess_options=opciones, providers=["CPUExecutionProvider"])
            self._k = Kokoro.from_session(sesion, str(v))
            self.dispositivo = "GPU" if "CUDAExecutionProvider" in sesion.get_providers() else "CPU"
            for _ in range(2):  # calienta (la primera vez CUDA prepara sus kernels)
                self._k.create("Hola, ¿cómo estás?", voice=self.voz, speed=1.0, lang="es")
            log.info("[habla] Kokoro listo (%s, %s)", self.voz, self.dispositivo)
        return self._k

    @property
    def voz(self) -> str:
        v = self.cfg.get("kokoro_voz", "ef_dora")
        return v if v in VOCES else "ef_dora"

    async def precargar(self):
        if not self.disponible:
            return
        try:
            await asyncio.to_thread(self._cargar)
        except Exception as e:
            self._error = str(e)
            log.warning("[habla] Kokoro no pudo cargar, se usa la voz del telefono: %s", e)

    def _sintetizar(self, texto: str) -> bytes:
        t0 = time.perf_counter()
        muestras, tasa = self._cargar().create(texto, voice=self.voz, speed=float(self.cfg.get("velocidad", 1.05)),
                                               lang="es")
        muestras = np.asarray(muestras, dtype=np.float32)
        if tasa != TASA:  # por si cambia el modelo
            idx = np.linspace(0, len(muestras) - 1, int(len(muestras) * TASA / tasa))
            muestras = np.interp(idx, np.arange(len(muestras)), muestras).astype(np.float32)
        pcm = (np.clip(muestras, -1, 1) * 32767).astype(np.int16).tobytes()
        log.info("[habla] %.0f ms para %.1f s: %s", (time.perf_counter() - t0) * 1000, len(muestras) / TASA,
                 texto[:50])
        return pcm

    async def sintetizar(self, texto: str) -> bytes:
        async with self._lock:
            return await asyncio.to_thread(self._sintetizar, texto)

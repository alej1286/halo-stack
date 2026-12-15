"""Vectores para buscar recuerdos por significado.

Por defecto corre en el CPU con fastembed (ONNX, ~220 MB, multilingue) para no
quitarle VRAM al modelo. Los vectores se guardan en int8 normalizado: 4 veces
menos espacio que float32 y la busqueda es igual de buena.
"""
from __future__ import annotations

import asyncio
import hashlib
import time

import httpx
import numpy as np


def cuantizar(v: np.ndarray) -> bytes:
    """float -> int8 (vector unitario escalado a 127)."""
    n = np.linalg.norm(v)
    if n:
        v = v / n
    return np.clip(np.round(v * 127), -127, 127).astype(np.int8).tobytes()


def _sin_giro(crear):
    """ONNX deja sus hilos "girando" (ocupando nucleos) un rato despues de cada calculo para responder
    antes al siguiente; dentro del servidor eso frenaba todo lo demas ~1 s. Se crea la sesion sin giro."""
    import onnxruntime as ort

    original = ort.SessionOptions

    def opciones():
        so = original()
        so.add_session_config_entry("session.intra_op.allow_spinning", "0")
        so.add_session_config_entry("session.inter_op.allow_spinning", "0")
        return so

    ort.SessionOptions = opciones
    try:
        return crear()
    finally:
        ort.SessionOptions = original


class Embeddings:
    def __init__(self, spec: str):
        self.spec = spec or ""
        self.tipo, _, self.modelo = self.spec.partition(":")
        self._fe = None
        self._lock = asyncio.Lock()
        self._pausa_hasta = 0.0  # si fallan, no reintentar en cada pregunta
        self.ultimo_error: str | None = None
        # pocos hilos: en CPUs con nucleos rapidos y lentos (Intel 12a gen+) ONNX espera al mas lento
        # (medido en tu PC: 4 hilos = 6.8 ms por frase; todos = 39 ms)
        self.hilos: int | None = 4

    @property
    def nombre(self) -> str:
        return self.spec

    @property
    def activo(self) -> bool:
        return bool(self.modelo)

    async def precargar(self):
        if self.tipo == "fastembed":
            try:
                await asyncio.to_thread(self._cargar_fe)
            except Exception as e:
                print(f"[embeddings] no pude cargar {self.modelo}: {e}")
                self._pausa_hasta = time.time() + 600

    def _cargar_fe(self):
        if self._fe is None:
            from fastembed import TextEmbedding

            # Siempre en la CPU: con onnxruntime-gpu instalado (para la voz) fastembed intentaba la GPU y
            # chocaba con las librerias de CUDA de Whisper (CUDNN_STATUS_SUBLIBRARY_VERSION_MISMATCH).
            self._fe = _sin_giro(lambda: TextEmbedding(self.modelo, providers=["CPUExecutionProvider"],
                                                       threads=self.hilos))
        return self._fe

    def medir(self) -> dict:
        """Diagnostico: cuanto tarda una frase corta con distinta cantidad de hilos (en este proceso)."""
        from fastembed import TextEmbedding

        out = {"hilos_actuales": self.hilos}
        frases = ["hola", "cuanto pago del prestamo de SoFi", "quien es la dermatologa de mi hijo"]
        for hilos in (1, 2, 4, None):
            try:
                fe = _sin_giro(lambda: TextEmbedding(self.modelo, providers=["CPUExecutionProvider"], threads=hilos))
                list(fe.embed(["calentar"]))
                t0 = time.perf_counter()
                for f in frases * 2:
                    list(fe.embed([f]))
                out[f"hilos_{hilos or 'todos'}_ms"] = round((time.perf_counter() - t0) * 1000 / 6, 1)
            except Exception as e:
                out[f"hilos_{hilos}_error"] = str(e)[:200]
        return out

    async def vectores(self, textos: list[str]) -> np.ndarray | None:
        if not self.activo or not textos or time.time() < self._pausa_hasta:
            return None
        try:
            if self.tipo == "fastembed":
                async with self._lock:  # onnx usa todos los nucleos: uno a la vez
                    m = await asyncio.to_thread(lambda: np.stack(list(self._cargar_fe().embed(textos))))
            elif self.tipo == "ollama":
                async with httpx.AsyncClient(timeout=30) as c:
                    r = await c.post("http://127.0.0.1:11434/api/embed",
                                     json={"model": self.modelo, "input": textos, "keep_alive": -1})
                    r.raise_for_status()
                    m = np.asarray(r.json()["embeddings"], dtype=np.float32)
            elif self.tipo == "prueba":  # para pruebas: bolsa de palabras con hash
                m = np.stack([_hash_vec(t) for t in textos])
            else:
                return None
        except Exception as e:
            print(f"[embeddings] no disponibles por ahora ({e}); busco por palabras")
            self.ultimo_error = str(e)[:300]
            self._pausa_hasta = time.time() + 60
            return None
        m = m.astype(np.float32)
        m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
        return m


def _hash_vec(t: str, dim: int = 128) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    for p in "".join(c.lower() if c.isalnum() else " " for c in t).split():
        v[int(hashlib.md5(p.encode()).hexdigest(), 16) % dim] += 1
    return v

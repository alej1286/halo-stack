"""Voz a texto con Whisper local (faster-whisper). Recibe PCM 16 bits mono 16 kHz.
El telefono ya decodifica el audio de los lentes (LC3) antes de mandarlo."""
from __future__ import annotations

import asyncio

import numpy as np

TASA = 16000


class Whisper:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._m = None
        self._lock = asyncio.Lock()

    def _cargar(self):
        if self._m is None:
            from faster_whisper import WhisperModel

            disp = self.cfg.get("dispositivo", "cpu")
            tipo = "int8" if disp == "cpu" else "int8_float16"
            self._m = WhisperModel(self.cfg.get("whisper", "small"), device=disp, compute_type=tipo,
                                   cpu_threads=6 if disp == "cpu" else 0)
        return self._m

    async def precargar(self):
        await asyncio.to_thread(self._cargar)

    async def transcribir(self, pcm16: bytes) -> str:
        if len(pcm16) < TASA * 2 * 0.3:
            return ""
        audio = np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
        async with self._lock:
            return await asyncio.to_thread(self._transcribir, audio)

    def _transcribir(self, audio) -> str:
        segs, _ = self._cargar().transcribe(
            audio, language=self.cfg.get("idioma") or None, vad_filter=True, beam_size=1,
            condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segs).strip()

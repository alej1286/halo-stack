"""Solo esta PC: medir la voz, el oido y los subtitulos."""
from __future__ import annotations

import asyncio
import contextlib
import re
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np
from fastapi import APIRouter, Body, HTTPException, Request

from .. import entrenar_voz
from ..limites import CODIGO
from ..tareas import lanzar
from .comun import solo_esta_pc


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    @r.post("/interno/voz/comparar")
    async def interno_voz_comparar(request: Request, datos: dict = Body(default={})):
        """Prueba otro reconocedor con tus ultimas frases guardadas, aparte (no cambia lo instalado).
        motor: "cohere" (Cohere Transcribe 2 Nano) o "qwen" (Qwen3-ASR-1.7B, con tus palabras como contexto)."""
        solo_esta_pc(request)
        uv = shutil.which("uv")
        if not uv:
            raise HTTPException(400, "no encuentro uv")
        app_dir = CODIGO.parent
        d = cfg.carpeta / "voz_muestras"
        d.mkdir(parents=True, exist_ok=True)
        motor = str((datos or {}).get("motor") or "cohere")
        if motor == "qwen":
            with contextlib.suppress(Exception):  # tus nombres y tramites: se quedan en la PC
                (d / "contexto.txt").write_text("Palabras: " + estado.whisper._palabras_clave() + ".", "utf-8")
            # torch con CUDA (el de PyPI en Windows es solo procesador), igual que la voz local: entorno aparte
            # y el indice de PyTorch sin "unsafe-best-match" (con eso uv elegia el torch sin GPU)
            orden = ["--no-project", "--python", "3.12", "--with", "qwen-asr", "--with", "soundfile",
                     "--with", "torch", "--index", "https://download.pytorch.org/whl/cu128",
                     "python", str(CODIGO / "comparar_qwen.py"), str(cfg.carpeta)]
        elif motor == "whisper":  # versiones de Whisper con la misma pista que usa Halo
            with contextlib.suppress(Exception):
                (d / "prompt.txt").write_text(estado.whisper._prompt(), "utf-8")
            orden = ["--with", "transformers", "--with", "peft", "--with", "torch", "python", "-m",
                     "cerebro.comparar_whisper", str(cfg.carpeta), str((datos or {}).get("modelos") or "")]
        else:
            orden = ["--with", "transformers @ git+https://github.com/huggingface/transformers",
                     "--with", "librosa", "--with", "soundfile", "--with", "sentencepiece", "--with", "accelerate",
                     "--with", "protobuf", "python", "-m", "cerebro.comparar_voz", str(cfg.carpeta)]
        log_f = open(d / f"comparacion{'' if motor == 'cohere' else '_' + motor}.log", "w", encoding="utf-8")
        await asyncio.create_subprocess_exec(
            uv, "run", *orden, cwd=str(app_dir), stdout=log_f, stderr=log_f,
            creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        return {"ok": True, "motor": motor, "muestras": len(list(d.glob("*.wav")))}

    @r.get("/interno/voz/comparacion")
    async def interno_voz_comparacion(request: Request):
        """Resultado de la prueba (lo que entendio cada motor), con los numeros tapados."""
        solo_esta_pc(request)
        import json as _json
        motor = request.query_params.get("motor") or ""
        f = cfg.carpeta / "voz_muestras" / (f"comparacion_{motor}.json" if motor in ("qwen", "whisper") else "comparacion.json")
        if not f.exists():
            return {"estado": "sin resultado"}
        d = _json.loads(f.read_text("utf-8"))
        for x in d.get("frases", []):
            for k in ("whisper", "cohere_nano", "qwen", "qwen_contexto"):
                if isinstance(x.get(k), str):
                    x[k] = re.sub(r"\d", "#", x.get(k) or "")
        return d

    @r.post("/interno/voz/entreno/ensayo")
    async def interno_voz_entreno_ensayo(request: Request, datos: dict = Body(default={})):
        """Prueba el proceso completo con pocas frases (no cambia nada). Solo desde esta PC."""
        solo_esta_pc(request)
        ev = entrenar_voz
        if ev.ESTADO["entrenando"]:
            return {"ok": False, "detalle": "ya está entrenando"}
        ensayo = {k: datos[k] for k in ("base", "epocas", "permitir_cpu", "carpeta") if k in datos} or {"epocas": 1}
        lanzar(ev.entrenar(estado, forzar=True, ensayo=ensayo))
        return {"ok": True, "ensayo": ensayo}

    @r.post("/interno/subtitulos/medir")
    async def interno_subtitulos_medir(request: Request, d: dict):
        """Mide los subtitulos con frases inventadas dichas por una voz de Microsoft (inglesa o la que se pida), a la velocidad real
        de una conversacion. No toca lo que esta en la pantalla ni guarda nada."""
        solo_esta_pc(request)

        import edge_tts
        import miniaudio

        from ..subtitulos import Subtitulos
        salida = []
        for voz, frase in (d.get("frases") or [])[:12]:
            mp3 = bytearray()
            async for c in edge_tts.Communicate(str(frase)[:400], str(voz)).stream():
                if c.get("type") == "audio":
                    mp3.extend(c["data"])
            a = await asyncio.to_thread(miniaudio.decode, bytes(mp3), output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=16000)
            pcm = (np.frombuffer(a.samples.tobytes(), np.int16) * float(d.get("volumen") or 1)).astype(np.int16)
            pcm = np.concatenate([pcm, np.zeros(24000, np.int16)])
            pcm = (pcm + np.random.default_rng(1).normal(0, float(d.get("ruido") or 20), len(pcm))).clip(-32768, 32767).astype(np.int16).tobytes()
            visto, t0 = [], time.perf_counter()

            async def anotar(x, visto=visto, t0=t0):
                if x["t"] == "sub_texto" and x["texto"]:
                    visto.append([round(time.perf_counter() - t0, 2), x["final"], x["texto"], x["ms"]])
            s = Subtitulos(Path(tempfile.mkdtemp()), estado.whisper.oir_ingles, anotar)
            s.activa = True
            await estado.whisper.precargar()
            for i in range(0, len(pcm), 3200):
                await asyncio.sleep(max(0, i / 32000 - (time.perf_counter() - t0)))
                s.llego(pcm[i:i + 3200])
            await asyncio.sleep(1.5)
            s.activa = False
            salida.append({"dijo": frase, "segundos": round(len(pcm) / 32000 - 1.5, 1), "primero_s": visto[0][0] if visto else None,
                           "quedo": visto[-1][2] if visto else "", "pasos": visto if d.get("pasos") else len(visto),
                           "ms": round(sum(v[3] for v in visto) / len(visto)) if visto else None})
        return {"frases": salida, "modelo": estado.whisper.descripcion}

    return r

"""Prueba Qwen3-ASR-1.7B con tus ultimas frases guardadas (voz_muestras) y lo compara con lo que entendio
Whisper. Corre aparte (con su propia version de transformers) para no tocar lo instalado:

    uv run --no-project --with qwen-asr --with torch --index <pytorch cu128> python comparar_qwen.py <carpeta>

Cada frase se prueba dos veces: sin contexto y con tus nombres y palabras de tramites como contexto
(voz_muestras/contexto.txt, lo escribe el cerebro; no sale de la PC). Usa la tarjeta de video si hay
memoria libre (mejor durante una llamada, con el modelo grande apartado); si no, el procesador.
Escribe <carpeta>/voz_muestras/comparacion_qwen.json.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

MODELO = "Qwen/Qwen3-ASR-1.7B"


def muestras_unicas(d: Path) -> list[Path]:
    """La misma grabacion puede estar guardada varias veces: queda la copia mas nueva (con lo ultimo que
    entendio Whisper)."""
    vistas: dict[str, Path] = {}
    for wav in sorted(d.glob("*.wav")):  # el nombre es la hora: la ultima gana
        vistas[hashlib.md5(wav.read_bytes()).hexdigest()] = wav
    return sorted(vistas.values())


def main(carpeta: str) -> None:
    d = Path(carpeta) / "voz_muestras"
    salida = d / "comparacion_qwen.json"
    rep: dict = {"modelo": MODELO, "inicio": time.time(), "frases": [], "error": ""}
    try:
        import numpy as np
        import soundfile as sf
        import torch
        from qwen_asr import Qwen3ASRModel
        contexto = (d / "contexto.txt").read_text("utf-8") if (d / "contexto.txt").exists() else ""
        libre = 0
        rep["torch"] = f"{torch.__version__} cuda={torch.cuda.is_available()}"
        if torch.cuda.is_available():
            libre = torch.cuda.mem_get_info()[0] / 2**30
        gpu = libre >= 5
        rep["donde"] = f"tarjeta de video ({libre:.1f} GB libres)" if gpu else f"procesador ({libre:.1f} GB libres en la tarjeta)"
        t0 = time.perf_counter()
        modelo = Qwen3ASRModel.from_pretrained(
            MODELO, dtype=torch.bfloat16 if gpu else torch.float32, device_map="cuda:0" if gpu else "cpu",
            max_inference_batch_size=1, max_new_tokens=256)
        rep["carga_ms"] = round((time.perf_counter() - t0) * 1000)
        for wav in muestras_unicas(d):
            audio, tasa = sf.read(str(wav), dtype="float32")
            fila = {"archivo": wav.name, "segundos": round(len(audio) / tasa, 1),
                    "whisper": wav.with_suffix(".txt").read_text("utf-8") if wav.with_suffix(".txt").exists() else ""}
            for clave, ctx in (("qwen", ""), ("qwen_contexto", contexto)):
                t1 = time.perf_counter()
                r = modelo.transcribe(audio=(np.asarray(audio), tasa), language="Spanish", context=ctx)
                fila[clave] = (r[0].text if isinstance(r, list) else r.text).strip()
                fila[clave + "_ms"] = round((time.perf_counter() - t1) * 1000)
            rep["frases"].append(fila)
            salida.write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")
    except Exception as e:  # noqa: BLE001
        rep["error"] = f"{type(e).__name__}: {e}"
    rep["fin"] = time.time()
    salida.write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    main(sys.argv[1])

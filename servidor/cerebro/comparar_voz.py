"""Prueba Cohere Transcribe 2 Nano con tus ultimas frases guardadas (voz_muestras) y lo compara con lo que
entendio Whisper. Corre aparte (con su propia version de transformers) para no tocar lo instalado:

    uv run --with "transformers @ git+https://github.com/huggingface/transformers" --with librosa \
        --with soundfile --with sentencepiece --with accelerate python -m cerebro.comparar_voz <carpeta>

Escribe <carpeta>/voz_muestras/comparacion.json. Usa el procesador (CPU) para no quitarle la tarjeta a la voz.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

MODELO = "CohereLabs/cohere-transcribe-2.0-nano"


def main(carpeta: str) -> None:
    d = Path(carpeta) / "voz_muestras"
    salida = d / "comparacion.json"
    rep: dict = {"modelo": MODELO, "inicio": time.time(), "frases": [], "error": ""}
    try:
        import numpy as np
        import soundfile as sf
        import torch
        from transformers import AutoProcessor
        # la version 2 (cohere_asr_v2) se carga con la clase automatica; la clase CohereAsr es de la version 1
        from transformers import AutoModelForSpeechSeq2Seq as Clase
        t0 = time.perf_counter()
        proc = AutoProcessor.from_pretrained(MODELO)
        modelo = Clase.from_pretrained(MODELO, torch_dtype=torch.float32).to("cpu").eval()
        rep["carga_ms"] = round((time.perf_counter() - t0) * 1000)
        for wav in sorted(d.glob("*.wav")):
            audio, tasa = sf.read(str(wav), dtype="float32")
            if tasa != 16000:
                import librosa
                audio = librosa.resample(np.asarray(audio), orig_sr=tasa, target_sr=16000)
            t1 = time.perf_counter()
            # la version 2 necesita el pedido con idioma y modo (lo arma apply_transcription_request)
            entrada = proc.apply_transcription_request(np.asarray(audio, dtype=np.float32), language="es")
            trozos = entrada.pop("audio_chunk_index", None)
            entrada = entrada.to("cpu") if hasattr(entrada, "to") else entrada
            with torch.inference_mode():
                ids = modelo.generate(**entrada, max_new_tokens=256)
            try:
                res = proc.decode(ids, skip_special_tokens=True, audio_chunk_index=trozos)
            except TypeError:
                res = proc.batch_decode(ids, skip_special_tokens=True)
            texto = (res[0] if isinstance(res, list) else str(res)).strip()
            whisper = wav.with_suffix(".txt").read_text("utf-8") if wav.with_suffix(".txt").exists() else ""
            rep["frases"].append({"archivo": wav.name, "segundos": round(len(audio) / 16000, 1),
                                  "whisper": whisper, "cohere_nano": texto,
                                  "cohere_ms": round((time.perf_counter() - t1) * 1000)})
            salida.write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")
    except Exception as e:  # noqa: BLE001
        rep["error"] = f"{type(e).__name__}: {e}"
    rep["fin"] = time.time()
    salida.write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    main(sys.argv[1])

"""Compara versiones de Whisper con las mismas frases de prueba y la misma pista de vocabulario:

- actual:    large-v3-turbo (el que usa Halo)
- turbo_es:  adriszmar/whisper-large-v3-turbo-es (reentrenado con Common Voice 17 en espanol)
- dina:      chengyili2005/whisper-medium-DINA (medium + adaptador ingles/espanol/Bangor Miami)

Corre en el entorno del cerebro (faster-whisper y las DLL de CUDA ya estan) con transformers, peft y torch
solo para convertir los modelos al formato de faster-whisper (CTranslate2), una vez:

    uv run --with transformers --with peft --with torch python -m cerebro.comparar_whisper <carpeta>

Frases: <carpeta>/voces-muestra/*.wav que esten en referencias.json ({"archivo": {"texto": ..., "claves": [...]}}).
Pista: <carpeta>/voz_muestras/prompt.txt (la escribe el cerebro, no sale de la PC).
Escribe <carpeta>/voz_muestras/comparacion_whisper.json.
"""
from __future__ import annotations

import gc
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

MODELOS = {
    "actual": "large-v3-turbo",
    "turbo_es": "adriszmar/whisper-large-v3-turbo-es",
    "dina": "chengyili2005/whisper-medium-DINA",
}
NUMEROS = {"cero": "0", "uno": "1", "una": "1", "dos": "2", "tres": "3", "cuatro": "4", "cinco": "5", "seis": "6",
           "siete": "7", "ocho": "8", "nueve": "9", "diez": "10", "once": "11", "doce": "12"}


def normal(t: str) -> list[str]:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\b([a-z])[- ](?=\d)", r"\1", t)  # I-765 / I 765 -> i765
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    return [NUMEROS.get(w, w) for w in t.split()]


def wer(ref: str, hip: str) -> float:
    r, h = normal(ref), normal(hip)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
    return round(d[len(h)] / max(1, len(r)) * 100, 1)


def acierta(clave: str, hip: str) -> bool:
    return " ".join(normal(clave)) in " ".join(normal(hip))


def convertir(repo: str, destino: Path) -> str:
    """Convierte (y si es un adaptador, primero lo une al modelo base) al formato de faster-whisper."""
    if (destino / "model.bin").exists():
        return str(destino)
    import ctranslate2
    from huggingface_hub import list_repo_files
    archivos = list_repo_files(repo)
    origen = repo
    if "adapter_config.json" in archivos:
        import torch
        from peft import PeftConfig, PeftModel
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
        base = PeftConfig.from_pretrained(repo).base_model_name_or_path
        m = WhisperForConditionalGeneration.from_pretrained(base, torch_dtype=torch.float32)
        m = PeftModel.from_pretrained(m, repo).merge_and_unload()
        unido = destino.parent / (destino.name + "-unido")
        m.save_pretrained(unido)
        try:
            WhisperProcessor.from_pretrained(repo).save_pretrained(unido)
        except Exception:  # noqa: BLE001  (el adaptador no trae procesador: el del modelo base)
            WhisperProcessor.from_pretrained(base).save_pretrained(unido)
        if not (unido / "preprocessor_config.json").exists():  # transformers nuevo lo guarda dentro de otro archivo
            import shutil
            from huggingface_hub import hf_hub_download
            for r in (repo, base):
                try:
                    shutil.copy(hf_hub_download(r, "preprocessor_config.json"), unido / "preprocessor_config.json")
                    break
                except Exception:  # noqa: BLE001
                    continue
        origen = str(unido)
        del m
        gc.collect()
    ctranslate2.converters.TransformersConverter(
        origen, copy_files=["tokenizer.json", "preprocessor_config.json"], load_as_float16=True,
    ).convert(str(destino), quantization="float16", force=True)
    return str(destino)


def main(carpeta: str) -> None:  # argv[2] opcional: "dina" o "actual,turbo_es" para repetir solo esos
    base = Path(carpeta)
    salida = base / "voz_muestras" / "comparacion_whisper.json"
    rep: dict = {"inicio": time.time(), "modelos": {}, "frases": [], "error": ""}
    try:
        import numpy as np
        import wave
        from faster_whisper import WhisperModel

        from cerebro.voz import _preparar_cuda
        _preparar_cuda()
        refs = json.loads((base / "voces-muestra" / "referencias.json").read_text("utf-8"))
        prompt = (base / "voz_muestras" / "prompt.txt").read_text("utf-8") if (base / "voz_muestras" / "prompt.txt").exists() else None
        audios = {}
        for nombre in refs:
            with wave.open(str(base / "voces-muestra" / nombre)) as w:
                tasa = w.getframerate()
                a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            if tasa != 16000:
                idx = np.linspace(0, len(a) - 1, int(len(a) * 16000 / tasa))
                a = np.interp(idx, np.arange(len(a)), a).astype(np.float32)
            audios[nombre] = a
        rep["frases"] = [{"archivo": n, "referencia": r["texto"]} for n, r in refs.items()]
        carpeta_m = base / "voz_muestras" / "modelos_prueba"
        carpeta_m.mkdir(parents=True, exist_ok=True)
        solo = set(sys.argv[2].split(",")) if len(sys.argv) > 2 and sys.argv[2] else set(MODELOS)
        anterior = json.loads(salida.read_text("utf-8")) if salida.exists() and solo != set(MODELOS) else {}
        if anterior.get("frases"):  # repetir solo algunos: se conserva lo ya medido de los demas
            rep["modelos"] = anterior.get("modelos", {})
            rep["frases"] = [f for f in anterior["frases"] if f["archivo"] in refs] or rep["frases"]
        for clave, repo in MODELOS.items():
            if clave not in solo:
                continue
            info: dict = {"repo": repo}
            rep["modelos"][clave] = info
            try:
                t0 = time.perf_counter()
                ruta = repo if clave == "actual" else convertir(repo, carpeta_m / clave)
                info["preparar_ms"] = round((time.perf_counter() - t0) * 1000)
                m = WhisperModel(ruta, device="cuda", compute_type="int8_float16")
                list(m.transcribe(np.zeros(16000, dtype=np.float32), language="es", beam_size=1)[0])  # calentar
                aciertos = total = 0
                wers, tiempos = [], []
                for fila in rep["frases"]:
                    t1 = time.perf_counter()
                    segs, _ = m.transcribe(audios[fila["archivo"]], language="es", beam_size=1, temperature=0.0,
                                           condition_on_previous_text=False, initial_prompt=prompt,
                                           without_timestamps=True, vad_filter=False)
                    texto = " ".join(s.text.strip() for s in segs).strip()
                    ms = round((time.perf_counter() - t1) * 1000)
                    claves = refs[fila["archivo"]].get("claves", [])
                    bien = [c for c in claves if acierta(c, texto)]
                    aciertos += len(bien)
                    total += len(claves)
                    w = wer(fila["referencia"], texto)
                    wers.append(w)
                    tiempos.append(ms)
                    fila[clave] = {"texto": texto, "ms": ms, "wer": w, "fallas": [c for c in claves if c not in bien]}
                info.update(aciertos=f"{aciertos}/{total}", wer_medio=round(sum(wers) / len(wers), 1),
                            ms_medio=round(sum(tiempos) / len(tiempos)))
                del m
                gc.collect()
            except Exception as e:  # noqa: BLE001
                info["error"] = f"{type(e).__name__}: {e}"
            salida.write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")
    except Exception as e:  # noqa: BLE001
        rep["error"] = f"{type(e).__name__}: {e}"
    rep["fin"] = time.time()
    salida.write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    main(sys.argv[1])

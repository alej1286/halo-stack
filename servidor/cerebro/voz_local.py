"""Prueba de voz local (Qwen3-TTS, Apache-2.0) en un entorno aparte: no toca el cerebro.

Se ejecuta con uv en su propio entorno (torch + qwen-tts), lanzado por el servidor:
    python voz_local.py disenar <carpeta>   -> crea voces ORIGINALES desde una descripcion (sin audio de nadie)
    python voz_local.py medir <carpeta>     -> habla con esas voces usando el modelo ligero y mide la velocidad

Todo queda en <carpeta>: referencia-*.wav, muestra-*.wav, resultados.json y prueba.log.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

DISENO = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
LIGERO = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"

# descripciones propias (estilo parecido a la voz que eligio: mujer latina cercana y relajada)
VOCES = {
    "mexicana-cercana": ("A warm, friendly Latin American woman in her late thirties speaking Spanish with a soft "
                         "Mexican accent. Relaxed, encouraging, laid-back conversational tone, like a close friend "
                         "talking on the phone. Natural pace, clear diction, smiling voice."),
    "cubana-cercana": ("A warm, friendly woman in her late thirties from Havana, Cuba, living in Miami, speaking "
                       "Spanish with a natural Cuban accent. Relaxed, encouraging, conversational tone, like a close "
                       "friend talking on the phone. Natural pace, smiling voice."),
}
REFERENCIA = ("Hola, ¿cómo estás? Aquí estoy para ayudarte con lo que necesites: tus citas, tus mensajes o "
              "cualquier cosa que se te ocurra. Dime y lo resolvemos juntos, sin apuro.")
PRUEBAS = [
    "Hola. Tu cita es el lunes a las diez en Walgreens Pharmacy, en Bird Road. "
    "¿Quieres que te lo recuerde por la mañana?",
    "Sí, te oigo bien. ¿En qué te ayudo?",
    "Dame un segundo, que lo busco.",
]


def log(carpeta: Path, msg: str):
    linea = f"{time.strftime('%H:%M:%S')} {msg}"
    print(linea, flush=True)
    with open(carpeta / "prueba.log", "a", encoding="utf-8") as f:
        f.write(linea + "\n")


def guardar(carpeta: Path, nombre: str, wav, sr: int) -> float:
    import soundfile as sf
    sf.write(str(carpeta / nombre), wav, sr)
    return len(wav) / sr


def dispositivo(minimo_gb: float):
    import torch
    if torch.cuda.is_available():
        libre, total = torch.cuda.mem_get_info()
        info = {"gpu": torch.cuda.get_device_name(0), "libre_gb": round(libre / 2**30, 2),
                "total_gb": round(total / 2**30, 2)}
        if libre / 2**30 >= minimo_gb:
            return "cuda:0", torch.bfloat16, info
        return "cpu", torch.float32, {**info, "motivo_cpu": f"menos de {minimo_gb} GB libres en la GPU"}
    return "cpu", torch.float32, {"gpu": None}


def resultados(carpeta: Path) -> dict:
    try:
        return json.loads((carpeta / "resultados.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def escribir(carpeta: Path, datos: dict):
    (carpeta / "resultados.json").write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")


def disenar(carpeta: Path):
    import torch
    from qwen_tts import Qwen3TTSModel

    disp, tipo, info = dispositivo(6.0)
    log(carpeta, f"diseno en {disp} ({info})")
    t0 = time.perf_counter()
    m = Qwen3TTSModel.from_pretrained(DISENO, device_map=disp, dtype=tipo)
    log(carpeta, f"modelo de diseno cargado en {time.perf_counter() - t0:.0f} s")
    r = resultados(carpeta)
    r["diseno"] = {"dispositivo": disp, **info, "voces": {}}
    for nombre, descripcion in VOCES.items():
        t1 = time.perf_counter()
        with torch.inference_mode():
            wavs, sr = m.generate_voice_design(text=REFERENCIA, language="Spanish", instruct=descripcion)
        seg = guardar(carpeta, f"referencia-{nombre}.wav", wavs[0], sr)
        with torch.inference_mode():
            wavs, sr = m.generate_voice_design(text=PRUEBAS[0], language="Spanish", instruct=descripcion)
        guardar(carpeta, f"muestra-diseno-{nombre}.wav", wavs[0], sr)
        ms = (time.perf_counter() - t1) * 1000
        r["diseno"]["voces"][nombre] = {"segundos_referencia": round(seg, 1), "ms": round(ms)}
        log(carpeta, f"voz {nombre}: referencia de {seg:.1f} s y muestra en {ms / 1000:.0f} s")
        escribir(carpeta, r)
    log(carpeta, "diseno listo")


def medir(carpeta: Path):
    import torch
    from qwen_tts import Qwen3TTSModel

    disp, tipo, info = dispositivo(2.5)
    log(carpeta, f"modelo ligero en {disp} ({info})")
    t0 = time.perf_counter()
    try:
        m = Qwen3TTSModel.from_pretrained(LIGERO, device_map=disp, dtype=tipo)
    except torch.cuda.OutOfMemoryError:
        disp, tipo = "cpu", torch.float32
        info["motivo_cpu"] = "no cupo en la GPU"
        torch.cuda.empty_cache()
        m = Qwen3TTSModel.from_pretrained(LIGERO, device_map=disp, dtype=tipo)
    log(carpeta, f"modelo ligero cargado en {time.perf_counter() - t0:.0f} s")
    r = resultados(carpeta)
    r["ligero"] = {"dispositivo": disp, **info, "voces": {}}
    for nombre in VOCES:
        ref = carpeta / f"referencia-{nombre}.wav"
        if not ref.exists():
            continue
        prompt = m.create_voice_clone_prompt(ref_audio=str(ref), ref_text=REFERENCIA, x_vector_only_mode=False)
        tiempos = []
        for i, texto in enumerate(PRUEBAS):
            t1 = time.perf_counter()
            with torch.inference_mode():
                wavs, sr = m.generate_voice_clone(text=texto, language="Spanish", voice_clone_prompt=prompt)
            ms = (time.perf_counter() - t1) * 1000
            seg = guardar(carpeta, f"muestra-local-{nombre}-{i + 1}.wav", wavs[0], sr)
            tiempos.append({"texto": texto[:40], "ms": round(ms), "segundos_audio": round(seg, 1),
                            "rtf": round(ms / 1000 / max(seg, 0.1), 2)})
            log(carpeta, f"{nombre} frase {i + 1}: {seg:.1f} s de audio en {ms:.0f} ms")
        r["ligero"]["voces"][nombre] = tiempos
        escribir(carpeta, r)
    if disp.startswith("cuda"):
        r["ligero"]["vram_pico_gb"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
        escribir(carpeta, r)
    log(carpeta, "medicion lista")


def rapido(carpeta: Path):
    """Lo mismo con faster-qwen3-tts (CUDA graphs) en streaming: mide el tiempo al primer sonido."""
    import numpy as np
    import torch
    from faster_qwen3_tts import FasterQwen3TTS

    libre = torch.cuda.mem_get_info()[0] / 2**30 if torch.cuda.is_available() else 0
    log(carpeta, f"rapido: GPU libre {libre:.2f} GB")
    t0 = time.perf_counter()
    m = FasterQwen3TTS.from_pretrained(LIGERO)
    log(carpeta, f"modelo rapido cargado en {time.perf_counter() - t0:.0f} s {_ram_mb()}")
    r = resultados(carpeta)
    r["rapido"] = {"gpu_libre_gb": round(libre, 2), "carga": _ram_mb(), "voces": {}}
    for nombre in VOCES:
        ref = carpeta / f"referencia-{nombre}.wav"
        if not ref.exists():
            continue
        tiempos = []
        for ronda in range(2):  # la primera calienta (captura los graficos de CUDA)
            for i, texto in enumerate(PRUEBAS):
                t1 = time.perf_counter()
                primero, trozos, sr = None, [], 24000
                for chunk, sr, _ in m.generate_voice_clone_streaming(
                        text=texto, language="Spanish", ref_audio=str(ref), ref_text=REFERENCIA, chunk_size=8):
                    primero = primero or (time.perf_counter() - t1) * 1000
                    trozos.append(np.asarray(chunk, dtype=np.float32).reshape(-1))
                ms = (time.perf_counter() - t1) * 1000
                wav = np.concatenate(trozos) if trozos else np.zeros(1, dtype=np.float32)
                seg = guardar(carpeta, f"muestra-rapida-{nombre}-{i + 1}.wav", wav, sr)
                if ronda == 1:
                    tiempos.append({"texto": texto[:40], "ms_primer_sonido": round(primero or ms), "ms": round(ms),
                                    "segundos_audio": round(seg, 1), "veces_tiempo_real": round(seg / (ms / 1000), 2)})
                log(carpeta, f"{nombre} r{ronda} frase {i + 1}: primer sonido {primero or ms:.0f} ms, "
                             f"{seg:.1f} s de audio en {ms:.0f} ms")
        r["rapido"]["voces"][nombre] = tiempos
        escribir(carpeta, r)
    r["rapido"]["vram_pico_gb"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
    r["rapido"]["final"] = _ram_mb()
    log(carpeta, f"RAM al terminar {_ram_mb()}")
    escribir(carpeta, r)
    log(carpeta, "medicion rapida lista")


LIVIANAS = {
    "es": "Hola. Tu cita es el lunes a las diez en Walgreens Pharmacy, en Bird Road. "
          "¿Quieres que te la recuerde por la mañana?",
    "en": "Sure, I can check your email from Home Depot and tell you what time the delivery is.",
    "corta": "Sí, te oigo bien. ¿En qué te ayudo?",
}


def _ram_mb() -> dict:
    import psutil
    m = psutil.Process().memory_info()
    return {"ram_mb": round(m.rss / 2**20), "ram_pico_mb": round(getattr(m, "peak_wset", m.rss) / 2**20)}


def _copiar_a_muestras(carpeta: Path, nombre: str):
    destino = carpeta.parent / "voces-muestra"
    destino.mkdir(exist_ok=True)
    (destino / nombre).write_bytes((carpeta / nombre).read_bytes())


def supertonic(carpeta: Path):
    """Supertonic 3: ONNX en CPU, sin torch ni GPU."""
    from supertonic import TTS

    t0 = time.perf_counter()
    tts = TTS(auto_download=True)
    log(carpeta, f"supertonic cargado en {time.perf_counter() - t0:.0f} s {_ram_mb()}")
    r = resultados(carpeta)
    r["supertonic"] = {"carga": _ram_mb(), "voces": {}}
    for voz in ("F1", "F3", "F5"):
        estilo = tts.get_voice_style(voice_name=voz)
        filas = []
        for clave, texto in LIVIANAS.items():
            lang = "en" if clave == "en" else "es"
            t1 = time.perf_counter()
            wav, dur = tts.synthesize(texto, voice_style=estilo, lang=lang, total_steps=8, speed=1.05)
            ms = (time.perf_counter() - t1) * 1000
            nombre = f"supertonic-{voz}-{clave}.wav"
            tts.save_audio(wav, str(carpeta / nombre))
            _copiar_a_muestras(carpeta, nombre)
            seg = float(dur[0]) if hasattr(dur, "__len__") else float(dur)
            filas.append({"frase": clave, "ms": round(ms), "segundos_audio": round(seg, 1), **_ram_mb()})
            log(carpeta, f"supertonic {voz} {clave}: {seg:.1f} s de audio en {ms:.0f} ms")
        r["supertonic"]["voces"][voz] = filas
        escribir(carpeta, r)
    log(carpeta, "supertonic listo")


def pocket(carpeta: Path):
    """Pocket TTS (Kyutai): 100M, CPU, en streaming. Voz de su catalogo (clonar exige permiso en su cuenta)."""
    import numpy as np
    import soundfile as sf
    from pocket_tts import TTSModel

    r = resultados(carpeta)
    r["pocket"] = {"modelos": {}}
    for idioma, frases in (("spanish", ("es", "corta")), ("english", ("en",))):
        t0 = time.perf_counter()
        m = TTSModel.load_model(language=idioma, quantize=True)
        log(carpeta, f"pocket {idioma} cargado en {time.perf_counter() - t0:.0f} s {_ram_mb()}")
        voces = {"spanish": ["lola"], "english": ["lola", "alba"]}[idioma]  # la misma voz en los dos idiomas
        filas = []
        for voz in voces:
            try:
                estado = m.get_state_for_audio_prompt(voz)
            except Exception as e:
                log(carpeta, f"pocket sin voz {voz}: {e!r}")
                continue
            for clave in frases:
                t1 = time.perf_counter()
                primero, trozos = None, []
                for ch in m.generate_audio_stream(estado, LIVIANAS[clave]):
                    primero = primero or (time.perf_counter() - t1) * 1000
                    trozos.append(np.asarray(ch, dtype=np.float32).reshape(-1))
                ms = (time.perf_counter() - t1) * 1000
                wav = np.concatenate(trozos)
                nombre = f"pocket-{voz}-{clave}.wav"
                sf.write(str(carpeta / nombre), wav, m.sample_rate)
                _copiar_a_muestras(carpeta, nombre)
                seg = len(wav) / m.sample_rate
                filas.append({"voz": voz, "frase": clave, "ms_primer_sonido": round(primero or ms), "ms": round(ms),
                              "segundos_audio": round(seg, 1), **_ram_mb()})
                log(carpeta, f"pocket {voz} {clave}: primer sonido {primero or ms:.0f} ms, {seg:.1f} s en {ms:.0f} ms")
        r["pocket"]["modelos"][idioma] = filas
        escribir(carpeta, r)
        del m
    log(carpeta, "pocket listo")


if __name__ == "__main__":
    fase, carpeta = sys.argv[1], Path(sys.argv[2])
    carpeta.mkdir(parents=True, exist_ok=True)
    try:
        {"disenar": disenar, "medir": medir, "rapido": rapido, "supertonic": supertonic,
         "pocket": pocket}[fase](carpeta)
    except Exception as e:  # queda en el registro para verlo desde el cerebro
        import traceback
        log(carpeta, f"ERROR en {fase}: {e!r}\n{traceback.format_exc()}")
        sys.exit(1)

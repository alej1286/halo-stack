"""Entrena una capa pequena (LoRA) encima de Whisper large-v3-turbo con tus grabaciones y la deja lista para
faster-whisper. Corre aparte, con torch para la tarjeta de video:

    uv run --no-project --python 3.12 --with torch --with transformers --with peft --with accelerate \
        --with ctranslate2 --with huggingface_hub --index https://download.pytorch.org/whl/cu128 \
        python entrenar_whisper.py <datos.json> <carpeta_salida>

datos.json: {"entreno": [{"wav", "texto"}], "prueba": [...], "prompt": "..."} (lo escribe entrenar_voz.py).
Escribe <carpeta_salida>/model.bin (CTranslate2) y resultado_entreno.json. No toca el Whisper en uso.
"""
from __future__ import annotations

import gc
import json
import math
import random
import shutil
import sys
import time
import wave
from pathlib import Path

BASE = "openai/whisper-large-v3-turbo"
TASA = 16000


def leer_wav(ruta: str):
    import numpy as np
    with wave.open(ruta) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        tasa = w.getframerate()
    if tasa != TASA:
        idx = np.linspace(0, len(a) - 1, int(len(a) * TASA / tasa))
        a = np.interp(idx, np.arange(len(a)), a).astype(np.float32)
    return a


def secuencia(tok, texto: str, prompt: str | None) -> tuple[list[int], int]:
    """Tokens que ve el decodificador: [pista] + inicio/idioma/tarea + texto + fin. Devuelve tambien cuantos
    tokens del principio NO se aprenden (la pista y el inicio)."""
    pre: list[int] = []
    if prompt:
        p = tok.encode(" " + prompt.strip(), add_special_tokens=False)[-200:]
        pre = [tok.convert_tokens_to_ids("<|startofprev|>")] + p
    inicio = [tok.convert_tokens_to_ids(t) for t in
              ("<|startoftranscript|>", "<|es|>", "<|transcribe|>", "<|notimestamps|>")]
    cuerpo = tok.encode(" " + texto.strip(), add_special_tokens=False) + [tok.eos_token_id]
    return pre + inicio + cuerpo, len(pre) + len(inicio)


_PROGRESO: dict = {"ruta": None}


def avance(fraccion: float, texto: str, falta_s: float | None = None):
    """Escribe por donde va (0 a 1) para la barra de progreso de la app."""
    if not _PROGRESO["ruta"]:
        return
    try:
        Path(_PROGRESO["ruta"]).write_text(json.dumps(
            {"fraccion": round(max(0.0, min(1.0, fraccion)), 3), "texto": texto,
             "falta_s": None if falta_s is None else round(falta_s), "t": time.time()}, ensure_ascii=False), "utf-8")
    except OSError:
        pass


def main(ruta_datos: str, salida: str) -> int:
    salida_p = Path(salida)
    salida_p.mkdir(parents=True, exist_ok=True)
    res: dict = {"inicio": time.time()}
    try:
        import torch
        from peft import LoraConfig, get_peft_model
        from transformers import WhisperForConditionalGeneration, WhisperProcessor

        d = json.loads(Path(ruta_datos).read_text("utf-8"))
        _PROGRESO["ruta"] = d.get("progreso")
        avance(0.01, "cargando Whisper")
        entreno, prompt = d["entreno"], d.get("prompt") or ""
        base = d.get("base") or BASE  # (para pruebas se puede usar uno chico)
        if torch.cuda.is_available():
            dev = "cuda"
        elif d.get("permitir_cpu"):
            dev = "cpu"
        else:
            raise RuntimeError("torch no ve la tarjeta de video")
        res["torch"] = torch.__version__
        res["base"] = base
        proc = WhisperProcessor.from_pretrained(base)
        tok, fe = proc.tokenizer, proc.feature_extractor
        # el modelo base va en float16 y quieto (la mitad de memoria); solo la capa nueva aprende, en float32
        modelo = WhisperForConditionalGeneration.from_pretrained(
            base, torch_dtype=torch.float16 if dev == "cuda" else torch.float32)
        modelo.config.use_cache = False
        lora = LoraConfig(r=32, lora_alpha=64, lora_dropout=0.05, bias="none",
                          target_modules=["q_proj", "k_proj", "v_proj", "out_proj", "fc1", "fc2"])
        modelo = get_peft_model(modelo, lora)
        for q in modelo.parameters():
            if q.requires_grad:
                q.data = q.data.float()
        modelo.print_trainable_parameters()
        avance(0.03, "preparando tus grabaciones")
        modelo.to(dev)
        if dev == "cuda":
            modelo.gradient_checkpointing_enable()
        with __import__("contextlib").suppress(Exception):
            modelo.enable_input_require_grads()

        # audio -> caracteristicas una sola vez (rapido y sin leer el disco en cada vuelta)
        muestras = []
        for p in entreno:
            a = leer_wav(p["wav"])
            feats = fe(a, sampling_rate=TASA, return_tensors="pt").input_features[0].to(torch.float16)
            muestras.append((feats, p["texto"]))
        rnd = random.Random(11)
        epocas = int(d.get("epocas") or (4 if len(muestras) < 400 else 3))
        lote, acumular = 2, 4  # 8 frases por paso sin pasarse de la memoria de la tarjeta
        pasos_total = math.ceil(len(muestras) / lote) * epocas // acumular
        lotes_total = math.ceil(len(muestras) / lote) * epocas
        hechos = 0
        opt = torch.optim.AdamW([q for q in modelo.parameters() if q.requires_grad], lr=3e-4, weight_decay=0.01)
        calentar = max(5, pasos_total // 10)
        sched = torch.optim.lr_scheduler.LambdaLR(
            opt, lambda s: min(1.0, (s + 1) / calentar) * max(0.05, 1 - s / max(1, pasos_total)))
        escala = torch.amp.GradScaler(dev, enabled=dev == "cuda")
        modelo.train()
        paso, perdidas = 0, []
        t0 = time.perf_counter()
        for ep in range(epocas):
            rnd.shuffle(muestras)
            for i in range(0, len(muestras), lote):
                grupo = muestras[i:i + lote]
                feats = torch.stack([g[0] for g in grupo]).to(dev, torch.float16 if dev == "cuda" else torch.float32)
                seqs = []
                for _, texto in grupo:
                    # la mitad de las veces con tu pista de vocabulario (asi la usa Halo) y la mitad sin ella
                    seqs.append(secuencia(tok, texto, prompt if rnd.random() < 0.5 else None))
                largo = max(len(s) for s, _ in seqs) - 1
                ent = torch.full((len(seqs), largo), tok.eos_token_id, dtype=torch.long)
                eti = torch.full((len(seqs), largo), -100, dtype=torch.long)
                for k, (s, sin) in enumerate(seqs):
                    x, y = s[:-1], s[1:]
                    ent[k, :len(x)] = torch.tensor(x)
                    y_t = torch.tensor(y)
                    y_t[: max(0, sin - 1)] = -100  # la pista y el inicio no se aprenden
                    eti[k, :len(y)] = y_t
                tipo = torch.float16 if dev == "cuda" else torch.bfloat16
                with torch.autocast(dev, dtype=tipo, enabled=dev == "cuda"):
                    out = modelo(input_features=feats, decoder_input_ids=ent.to(dev), labels=eti.to(dev))
                    perdida = out.loss / acumular
                escala.scale(perdida).backward()
                perdidas.append(float(out.loss.detach()))
                lotes = i // lote + 1
                hechos += 1
                if hechos % 3 == 0 or hechos == lotes_total:
                    paso_s = (time.perf_counter() - t0) / hechos
                    avance(0.05 + 0.85 * hechos / lotes_total, f"aprendiendo tu voz: vuelta {ep + 1} de {epocas}",
                           paso_s * (lotes_total - hechos) + 90)
                if lotes in (1, 5) or lotes % 25 == 0:
                    print(f"[entreno] epoca {ep + 1} lote {lotes}: {time.perf_counter() - t0:.0f} s, "
                          f"memoria {torch.cuda.max_memory_allocated() / 2**30 if dev == 'cuda' else 0:.1f} GB",
                          flush=True)
                if (i // lote + 1) % acumular == 0:
                    escala.unscale_(opt)
                    torch.nn.utils.clip_grad_norm_([q for q in modelo.parameters() if q.requires_grad], 1.0)
                    escala.step(opt)
                    escala.update()
                    opt.zero_grad(set_to_none=True)
                    sched.step()
                    paso += 1
            media = sum(perdidas[-50:]) / max(1, len(perdidas[-50:]))
            print(f"[entreno] epoca {ep + 1}/{epocas} perdida {media:.3f} ({time.perf_counter() - t0:.0f} s)",
                  flush=True)
        res.update(epocas=epocas, pasos=paso, perdida_final=round(sum(perdidas[-50:]) / max(1, len(perdidas[-50:])), 4),
                   segundos_entreno=round(time.perf_counter() - t0))

        # unir la capa al modelo y pasarlo al formato de faster-whisper
        avance(0.91, "guardando el Whisper entrenado", 80)
        modelo = modelo.merge_and_unload()
        modelo.to("cpu").to(torch.float16)
        unido = salida_p.parent / (salida_p.name + "-unido")
        modelo.save_pretrained(unido, safe_serialization=True)
        proc.save_pretrained(unido)
        if not (unido / "preprocessor_config.json").exists():  # transformers nuevo lo guarda en otro archivo
            from huggingface_hub import hf_hub_download
            shutil.copy(hf_hub_download(base, "preprocessor_config.json"), unido / "preprocessor_config.json")
        if not (unido / "tokenizer.json").exists():
            from huggingface_hub import hf_hub_download
            shutil.copy(hf_hub_download(base, "tokenizer.json"), unido / "tokenizer.json")
        del modelo
        gc.collect()
        torch.cuda.empty_cache()
        import ctranslate2
        avance(0.95, "convirtiéndolo para usarlo", 40)
        ctranslate2.converters.TransformersConverter(
            str(unido), copy_files=["tokenizer.json", "preprocessor_config.json"], load_as_float16=True,
        ).convert(str(salida_p), quantization="float16", force=True)
        shutil.rmtree(unido, ignore_errors=True)
        res["ok"] = True
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        res["error"] = f"{type(e).__name__}: {e}"[:500]
    res["fin"] = time.time()
    (salida_p / "resultado_entreno.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), "utf-8")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))

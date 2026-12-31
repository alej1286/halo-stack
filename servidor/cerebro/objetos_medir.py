"""Mide varios detectores de objetos con las mismas fotos (aciertos y tiempo), para elegir con numeros y no a ojo.

Corre aparte, con torch para la tarjeta de video:
    uv run --no-project --python 3.12 --with torch --with torchvision --with transformers --with pillow --with httpx \
        --index https://download.pytorch.org/whl/cu128 python objetos_medir.py <carpeta>
En <carpeta>: fotos.json = [{"id", "url" o "archivo"}]. Escribe resultado.json y las fotos con las cajas dibujadas.
No toca el reconocedor en uso.
"""
from __future__ import annotations

import gc
import io
import json
import sys
import time
from pathlib import Path

PALABRAS = ["keys", "car key", "wallet", "eyeglasses", "remote control", "cell phone", "wristwatch", "cup", "laptop"]
CERRADOS = {"dfine-m": "ustc-community/dfine-medium-obj365",
            "dfine-x": "ustc-community/dfine-xlarge-obj365"}
ABIERTOS = {"llmdet-base": "iSEE-Laboratory/llmdet_base",
            "gdino-base": "IDEA-Research/grounding-dino-base", "owlv2-base": "google/owlv2-base-patch16-ensemble",
            "owlv2-large": "google/owlv2-large-patch14-ensemble"}


def pedazos(im):
    """La imagen entera y cuatro partes que se pisan: una cosa chica se ve el doble de grande."""
    W, H = im.size
    w, h = int(W * .6), int(H * .6)
    yield 0, 0, im
    for x in (0, W - w):
        for y in (0, H - h):
            yield x, y, im.crop((x, y, x + w, y + h))


def main(carpeta: str) -> int:
    d = Path(carpeta)
    res: dict = {"inicio": time.time(), "modelos": {}, "errores": {}}

    def escribir():
        (d / "resultado.json").write_text(json.dumps(res, ensure_ascii=False), "utf-8")
    import httpx
    import torch
    from PIL import Image, ImageDraw
    fotos = []
    for f in json.loads((d / "fotos.json").read_text("utf-8")):
        a = d / f"{f['id']}.jpg"
        try:
            if not a.exists():
                r = httpx.get(f["url"], timeout=40, follow_redirects=True, headers={"User-Agent": "halo-stack"})
                r.raise_for_status()
                a.write_bytes(r.content)
            im = Image.open(io.BytesIO(a.read_bytes())).convert("RGB")
            im.thumbnail((640, 640))
            fotos.append((f["id"], im))
        except Exception as e:  # noqa: BLE001
            res["errores"][f["id"]] = str(e)[:120]
    gpu = torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 2.2 * 2**30
    donde = "cuda" if gpu else "cpu"
    res.update(donde=donde, libre_mb=int(torch.cuda.mem_get_info()[0] / 2**20) if torch.cuda.is_available() else 0,
               fotos=len(fotos))
    escribir()

    def probar(nombre, mirar, liberar):
        filas, t = {}, []
        for i, (id_, im) in enumerate(fotos):
            t0 = time.perf_counter()
            cajas = mirar(im)
            if i:
                t.append(time.perf_counter() - t0)
            filas[id_] = sorted(({"n": n, "p": round(float(p), 2), "c": [round(float(v)) for v in c]} for n, p, c in cajas),
                                key=lambda x: -x["p"])[:12]
            dib = im.copy()
            g = ImageDraw.Draw(dib)
            for o in filas[id_][:8]:
                g.rectangle(o["c"], outline=(255, 220, 0), width=2)
                g.text((o["c"][0] + 3, o["c"][1] + 2), f"{o['n']} {o['p']}", fill=(255, 0, 0))
            (d / nombre).mkdir(exist_ok=True)
            dib.save(d / nombre / f"{id_}.jpg", quality=70)
        res["modelos"][nombre] = {"ms": round(1000 * sum(t) / max(1, len(t))), "filas": filas,
                                  "vram_mb": int(torch.cuda.max_memory_allocated() / 2**20) if gpu else 0}
        escribir()
        liberar()

    def limpiar():
        gc.collect()
        if gpu:
            torch.cuda.empty_cache()
            torch.cuda.reset_peak_memory_stats()

    from transformers import AutoImageProcessor, AutoModelForObjectDetection, AutoModelForZeroShotObjectDetection, AutoProcessor
    for nombre, repo in CERRADOS.items():
        try:
            pr = AutoImageProcessor.from_pretrained(repo)
            m = AutoModelForObjectDetection.from_pretrained(repo).to(donde).eval()

            def uno(im, piso=.2):
                e = pr(images=im, return_tensors="pt").to(donde)
                with torch.no_grad():
                    s = m(**e)
                r = pr.post_process_object_detection(s, target_sizes=[(im.height, im.width)], threshold=piso)[0]
                return [(m.config.id2label[int(a)], float(p), c.tolist()) for p, a, c in zip(r["scores"], r["labels"], r["boxes"])]

            def partes(im):
                s = []
                for x, y, p in pedazos(im):
                    s += [(n, v, [c[0] + x, c[1] + y, c[2] + x, c[3] + y]) for n, v, c in uno(p)]
                return s
            probar(nombre, uno, limpiar)
            probar(nombre + "-partes", partes, limpiar)
            m = None  # suelta la memoria de la tarjeta
        except Exception as e:  # noqa: BLE001
            res["errores"][nombre] = f"{e.__class__.__name__}: {str(e)[:300]}"
            escribir()
        limpiar()
    for nombre, repo in ABIERTOS.items():
        try:
            pr = AutoProcessor.from_pretrained(repo)
            tipo = torch.float16 if gpu and "large" in nombre and "owl" in nombre else torch.float32
            m = AutoModelForZeroShotObjectDetection.from_pretrained(repo, dtype=tipo).to(donde).eval()
            owl = "owl" in nombre
            texto = [[f"a photo of {p}" for p in PALABRAS]] if owl else ". ".join(PALABRAS) + "."

            def ver(im):
                e = pr(images=im, text=texto, return_tensors="pt").to(donde)
                if tipo == torch.float16:
                    e["pixel_values"] = e["pixel_values"].half()
                with torch.no_grad():
                    s = m(**e)
                tam = [(im.height, im.width)]
                if owl:
                    lado = max(im.size)  # OWLv2 rellena la imagen hasta hacerla cuadrada
                    r = pr.post_process_grounded_object_detection(s, target_sizes=[(lado, lado)], threshold=.12)[0]
                    return [(PALABRAS[int(a)], p, c.tolist()) for p, a, c in zip(r["scores"], r["labels"], r["boxes"])]
                r = pr.post_process_grounded_object_detection(s, e["input_ids"], threshold=.2, text_threshold=.2, target_sizes=tam)[0]
                etiquetas = r.get("text_labels", r["labels"])
                return [(str(a), p, c.tolist()) for p, a, c in zip(r["scores"], etiquetas, r["boxes"])]
            probar(nombre, ver, limpiar)
            m = None  # suelta la memoria de la tarjeta
        except Exception as e:  # noqa: BLE001
            res["errores"][nombre] = f"{e.__class__.__name__}: {str(e)[:300]}"
            escribir()
        limpiar()
    res["fin"] = time.time()
    escribir()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

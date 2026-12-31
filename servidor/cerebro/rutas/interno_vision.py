"""Solo esta PC: medir lo que reconoce la camara."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException, Request

from ..limites import CODIGO
from .comun import solo_esta_pc


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    @r.post("/interno/ensenar/marcar")
    async def interno_ensenar_marcar(request: Request, d: dict):
        """Guarda las cajas propuestas para las fotos del usuario; quedan "por revisar" hasta que el diga que si."""
        solo_esta_pc(request)
        try:
            n = await asyncio.to_thread(estado.ensenar.marcar, d.get("marcas") or {}, str(d.get("quien") or ""))
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(400, str(e)) from None
        await estado.emulador.difundir({"t": "ens_estado", **await asyncio.to_thread(estado.ensenar.estado)})
        return {"marcadas": n, **await asyncio.to_thread(estado.ensenar.estado)}

    @r.post("/interno/objetos/examen")
    async def interno_objetos_examen(request: Request):
        """El reconocedor en uso, con las fotos de vision/medir: que ve en cada una y cuanto tarda."""
        solo_esta_pc(request)
        from ..objetos import nombre_es
        o = estado.objetos
        await o.preparar()
        filas, juntos, ms, ms_juntos = {}, {}, [], []
        for f in sorted((cfg.carpeta / "vision" / "medir").glob("*.jpg"))[:100]:
            if f.name.startswith("hoja"):
                continue
            t0 = time.perf_counter()
            if o.buscador is not None:
                filas[f.stem] = [[v["n"], v["p"]] for v in await asyncio.to_thread(o.buscador.mirar, f.read_bytes(), .15)]
            ms.append(round((time.perf_counter() - t0) * 1000))
            o._busco, t0 = 0.0, time.perf_counter()
            juntos[f.stem] = [[nombre_es(v["n"]), v["p"]] for v in await asyncio.to_thread(o.reconocer, f.read_bytes())]
            ms_juntos.append(round((time.perf_counter() - t0) * 1000))
        o._halladas = []
        gpu, grande = bool(o.buscador and o.buscador.en_gpu), bool(getattr(o.detector, "en_gpu", False))
        if not o.activa:
            o._soltar()
        return {"filas": filas, "ms": ms, "gpu": gpu, "juntos": juntos, "ms_juntos": ms_juntos, "grande": grande}

    @r.post("/interno/objetos/pregunta")
    async def interno_objetos_pregunta(request: Request, d: dict):
        """Preguntas sueltas con cosas vistas de mentira, en una carpeta temporal y sin guardar nada."""
        solo_esta_pc(request)

        from ..objetos import Objetos
        o, salida = Objetos(Path(tempfile.mkdtemp())), []
        for v in d.get("vistos") or []:
            v = {"p": .9, **v}
            o._anotar([v, *(v.get("junto") or [])], b"", True)
        antes, estado.asistente.objetos = estado.asistente.objetos, o
        try:
            for q in (d.get("preguntas") or [])[:8]:
                t0, fin, primero = time.perf_counter(), {}, None
                async for ev in estado.asistente.responder(str(q), origen="prueba"):
                    if ev["t"] == "delta" and primero is None:
                        primero = round(time.perf_counter() - t0, 1)
                    fin = ev if ev["t"] == "fin" else fin
                salida.append([q, fin.get("texto"), fin.get("proveedor"), primero, round(time.perf_counter() - t0, 1)])
        finally:
            estado.asistente.objetos = antes
            o.cerrar()
        return salida

    @r.post("/interno/papeles/leer")
    async def interno_papeles_leer(request: Request, d: dict):
        """Lee una foto de vision/medir como si la mostraran a la camara, en una carpeta temporal. claude: con la cuenta de trabajo."""
        solo_esta_pc(request)

        from ..papeles import Papeles
        p = Papeles(Path(tempfile.mkdtemp()))
        if d.get("claude"):
            p.preguntar_claude = estado.papeles.preguntar_claude
        foto = await asyncio.to_thread((cfg.carpeta / "vision" / "medir" / Path(str(d.get("foto"))).name).read_bytes)
        t0 = time.perf_counter()
        r = await asyncio.to_thread(p.lector.leer, foto)
        t1 = time.perf_counter()
        papel = await p.leer_ahora(foto=foto)
        t2 = time.perf_counter()
        antes, estado.asistente.papeles = estado.asistente.papeles, p
        salida = []
        try:
            for q in (d.get("preguntas") or [])[:6]:
                t3, fin = time.perf_counter(), {}
                async for ev in estado.asistente.responder(str(q), origen="prueba"):
                    fin = ev if ev["t"] == "fin" else fin
                salida.append([q, fin.get("texto"), fin.get("proveedor"), round(time.perf_counter() - t3, 1)])
        finally:
            estado.asistente.papeles = antes
            p.cerrar()
        return {"ocr": r["texto"][:3000], "letras": r["letras"], "confianza": round(r["confianza"], 2), "ocr_s": round(t1 - t0, 1),
                "leer_s": round(t2 - t1, 1), "aviso": p.aviso, "papel": papel, "respuestas": salida}

    @r.post("/interno/aprender/huellas")
    async def interno_aprender_huellas(request: Request, d: dict):
        """Cuanto se parecen los recortes de las fotos publicas entre si, con cada modelo de huellas: la misma cosa (movida,
        girada, con otra luz y mas borrosa) contra cosas de otras fotos."""
        solo_esta_pc(request)
        from ..aprender import Aprender, Huellas
        from ..objetos import nombre_es
        o = estado.objetos
        await o.preparar()

        def medir():
            import io

            from PIL import Image, ImageEnhance
            una, dos, quien = [], [], []
            for f in sorted((cfg.carpeta / "vision" / "medir").glob("*.jpg"))[:60]:
                if f.name.startswith("hoja"):
                    continue
                j, o._busco = f.read_bytes(), 0.0
                im = Image.open(io.BytesIO(j)).convert("RGB")
                for c in Aprender.candidatas(o.reconocer(j, .12)):
                    x, y, w, h = c["caja"]
                    girada = im.rotate(12, center=((x + w / 2) * im.width, (y + h / 2) * im.height), resample=Image.BICUBIC, fillcolor=(120, 115, 110))
                    otra = [min(.98, max(0, x + w * .07)), min(.98, max(0, y - h * .07)), w, h]
                    r = ImageEnhance.Brightness(Aprender._recortar(None, girada, otra)).enhance(.7)
                    r = r.resize((max(8, r.width // 2), max(8, r.height // 2)), Image.BILINEAR)
                    una.append(Aprender._recortar(None, im, c["caja"]))
                    dos.append(r)
                    quien.append([f.stem, nombre_es(c["n"]), c["p"]])
            salida = {"cosas": quien}
            for modelo in d.get("modelos") or ["dinov2-small"]:
                hu = Huellas(cfg.carpeta / "vision", modelo)
                hu.calcular(una[:1])
                t0 = time.perf_counter()
                hu.calcular(una[:6])
                ms = round((time.perf_counter() - t0) * 1000)
                a0, b0 = (np.concatenate([hu.calcular(x[i:i + 16]) for i in range(0, len(x), 16)]) for x in (una, dos))
                m = a0.shape[1] // 2
                for que, corte, k2 in (("cls", slice(0, m), 2), ("resto", slice(m, None), 2), ("todo", slice(None), 1)):
                    a, b = a0[:, corte] * k2 ** .5, b0[:, corte] * k2 ** .5
                    igual, s = (a * b).sum(1), a @ a.T
                    distinta = np.array([[q[0] != p[0] for p in quien] for q in quien])
                    pares = sorted(((float(s[i, k]), int(i), int(k)) for i, k in zip(*np.where(np.triu(distinta)))), reverse=True)
                    salida[f"{modelo} {que}"] = {"ms_6": ms, "igual": [round(float(np.percentile(igual, q)), 3) for q in (5, 10, 25, 50, 75)],
                                                 "distintas": [[round(v, 3), i, k] for v, i, k in pares[:40]],
                                                 "reconoce": {str(u): round(float((igual >= u).mean()), 2) for u in (.5, .55, .6, .65, .7, .75, .8, .85, .9)}}
                hu.soltar()
            (cfg.carpeta / "vision" / "medir" / "huellas.json").write_text(json.dumps(salida), "utf-8")
            return salida
        r = await asyncio.to_thread(medir)
        o._halladas = []
        if not o.activa:
            o._soltar()
        return r

    @r.post("/interno/aprender/examen")
    async def interno_aprender_examen(request: Request, d: dict):
        """El modo entrenamiento con las fotos publicas de vision/medir, en una carpeta aparte y, solo si se pide, UNA hoja a
        la cuenta de Claude de trabajo."""
        solo_esta_pc(request)
        from ..aprender import Aprender
        from ..objetos import afirmable, nombre_es
        o, raiz = estado.objetos, cfg.carpeta / "vision" / "medir" / ("examen-" + time.strftime("%H%M%S"))
        await o.preparar()
        a = Aprender(raiz, huellas=estado.aprender.huellas)
        a.preguntar_claude = estado._claude_mira if d.get("claude") else None

        def recoger():
            ms = []
            for f in sorted((cfg.carpeta / "vision" / "medir").glob("*.jpg"))[:60]:
                if f.name.startswith("hoja"):
                    continue
                j, o._busco = f.read_bytes(), 0.0
                vistos = o.reconocer(j, .12)
                t0 = time.perf_counter()
                a.mirar(j, vistos, nombre_es, afirmable)
                ms.append(round((time.perf_counter() - t0) * 1000))
            return {"ms": ms, "carpeta": raiz.name}
        r = await asyncio.to_thread(recoger)
        if d.get("claude"):
            t0 = time.perf_counter()
            r["hechas"] = await a.identificar()
            r["claude_s"] = round(time.perf_counter() - t0, 1)
        if d.get("entrenar"):
            def probar():
                for g in a.lista("pendientes", 200):
                    if g["idea"]:
                        a.ensenar(g["id"], g["idea"])
                imagenes = lambda: sum(f.stat().st_size for f in a.raiz.rglob("*.jpg"))  # noqa: E731
                antes, t0 = imagenes(), time.perf_counter()
                return {**a.entrenar(), "s": round(time.perf_counter() - t0, 2), "kb_antes": antes // 1024, "kb_despues": imagenes() // 1024,
                        "kb_base": (a.raiz / "aprender.db").stat().st_size // 1024}
            r["entreno"] = await asyncio.to_thread(probar)
        r["estado"], r["pendientes"], r["identificadas"] = a.estado(), a.lista("pendientes", 60), a.lista("identificada", 60)
        a.cerrar()
        o._halladas = []
        if not o.activa:
            o._soltar()
        return r

    @r.post("/interno/objetos/medir")
    async def interno_objetos_medir(request: Request, d: dict):
        """Compara detectores con las mismas fotos (solo desde esta PC); el resultado queda en vision/medir."""
        solo_esta_pc(request)
        uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
        carpeta = cfg.carpeta / "vision" / "medir"
        carpeta.mkdir(parents=True, exist_ok=True)
        fotos = [{"id": re.sub(r"[^a-z0-9-]", "", str(f.get("id"))), "url": str(f.get("url"))} for f in d.get("fotos", [])][:80]
        if fotos and not all(f["id"] and f["url"].startswith("https://") for f in fotos):
            raise HTTPException(400, "cada foto necesita id y un enlace https")
        if fotos:
            (carpeta / "fotos.json").write_text(json.dumps(fotos), "utf-8")
        with open(carpeta / "medir.log", "w", encoding="utf-8") as log_f:
            await asyncio.create_subprocess_exec(
                uv, "run", "--no-project", "--python", "3.12", "--with", "torch", "--with", "torchvision", "--with",
                "transformers", "--with", "timm", "--with", "scipy", "--with", "pillow", "--with", "httpx", "--index",
                "https://download.pytorch.org/whl/cu128", "python", str(CODIGO / "objetos_medir.py"),
                str(carpeta), stdout=log_f, stderr=log_f, cwd=str(carpeta), creationflags=0x08000000 if os.name == "nt" else 0)
        return {"ok": True, "fotos": len(fotos)}

    return r

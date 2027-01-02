"""La voz de Halo, el oido y el reloj."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path

import httpx
import numpy as np
from fastapi import APIRouter, Body, HTTPException

from .. import costo_cero
from ..habla import Habla
from ..limites import CODIGO
from ..tareas import lanzar

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ Google (solo desde la PC)
    @r.get("/config/voz")
    async def config_voz_ver():
        from ..habla import VOCES
        v = cfg["voz"]
        return {"disponible": estado.habla.disponible, "voz": estado.habla.voz_elegida, "suena": estado.habla.voz,
                "velocidad": float(v.get("velocidad", 1.05)), "voces": VOCES,
                "dispositivo": estado.habla.dispositivo, "tiempos": estado.habla.tiempos,
                "whisper": getattr(estado.whisper, "descripcion", None),
                "todo_cargado": bool(v.get("todo_cargado", False))}

    @r.get("/voz/gemini/voces")
    async def voz_gemini_voces(buscar: str = "", idioma: str = "es", limite: int = 200):
        """Catalogo de voces de Gemini (con acentos regionales) para elegir una; la clave no sale de la PC."""
        from ..habla import GEMINI_URL
        clave = estado.habla.clave_gemini() if estado.habla.clave_gemini else ""
        if not clave:
            raise HTTPException(400, "falta la clave de Gemini")
        if not costo_cero.permitido(costo_cero.voz(clave, estado.habla._perfil_gemini()["modelo"])):
            raise HTTPException(409, "Con «Solo costo cero» la voz de Gemini espera tu revisión")
        voces, pagina = [], ""
        async with httpx.AsyncClient(timeout=20) as cli:
            for _ in range(10):
                q = {"pageSize": "1000", **({"pageToken": pagina} if pagina else {}), **({"search": buscar} if buscar else {})}
                r = await cli.get(f"{GEMINI_URL}/voices", params=q, headers={"x-goog-api-key": clave})
                if r.status_code != 200:
                    raise HTTPException(r.status_code, r.text[:300])
                d = r.json()
                voces += d.get("voices") or []
                pagina = d.get("nextPageToken") or d.get("next_page_token") or ""
                if not pagina:
                    break
        idi = idioma.lower()
        def de_idioma(x: dict) -> bool:
            codigo = str(x.get("language_code") or x.get("languageCode") or "").lower()
            return not idi or codigo.startswith(idi)
        elegidas = [x for x in voces if de_idioma(x)]
        return {"total": len(voces), "voces": elegidas[:max(1, min(limite, 1000))]}

    @r.post("/voz/gemini/crear")
    async def voz_gemini_crear(datos: dict = Body(...)):
        """Crea una voz de Gemini (diseno por descripcion o remezcla de otra) y guarda su muestra en la PC."""
        from ..habla import GEMINI_URL
        clave = estado.habla.clave_gemini() if estado.habla.clave_gemini else ""
        if not clave:
            raise HTTPException(400, "falta la clave de Gemini")
        if not costo_cero.permitido(costo_cero.voz(clave, estado.habla._perfil_gemini()["modelo"])):
            raise HTTPException(409, "Con «Solo costo cero» la voz de Gemini espera tu revisión")
        async with httpx.AsyncClient(timeout=60) as cli:
            r = await cli.post(f"{GEMINI_URL}/voices", json=datos.get("cuerpo") or {}, headers={"x-goog-api-key": clave})
        if r.status_code != 200:
            costo_cero.ver_error(costo_cero.voz(clave, ""), r.text, r.status_code)
            raise HTTPException(r.status_code, r.text[:600])
        d = r.json()
        muestras = _guardar_audios(d, str(datos.get("nombre") or "voz"))
        return {"respuesta": _sin_audio(d), "muestras": muestras}

    def _sin_audio(d):
        if isinstance(d, dict):
            return {k: ("<audio>" if isinstance(v, str) and len(v) > 2000 else _sin_audio(v)) for k, v in d.items()}
        if isinstance(d, list):
            return [_sin_audio(x) for x in d]
        return d

    def _guardar_audios(d, nombre: str) -> list[str]:
        """Guarda como WAV cualquier audio en base64 de la respuesta (en HaloStack/voces-muestra)."""
        carpeta = cfg.carpeta / "voces-muestra"
        carpeta.mkdir(exist_ok=True)
        salida = []
        def recorrer(x):
            if isinstance(x, dict):
                for v in x.values():
                    recorrer(v)
            elif isinstance(x, list):
                for v in x:
                    recorrer(v)
            elif isinstance(x, str) and len(x) > 4000:
                try:
                    datos = base64.b64decode(x)
                except Exception:
                    return
                ruta = carpeta / f"{re.sub(r'[^A-Za-z0-9_-]+', '-', nombre)[:60]}-{len(salida) + 1}.wav"
                ruta.write_bytes(datos if datos[:4] == b"RIFF" else _wav(datos))
                salida.append(str(ruta))
        recorrer(d)
        return salida

    def _wav(pcm: bytes, tasa: int = 24000) -> bytes:
        import struct
        return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, tasa,
                tasa * 2, 2, 16) + b"data" + struct.pack("<I", len(pcm)) + pcm)

    @r.post("/voz/muestra")
    async def voz_muestra(datos: dict = Body(...)):
        """Sintetiza un texto con una voz (sin cambiar la tuya) y lo guarda como WAV en la PC para escucharlo."""
        from ..habla import VOCES
        texto = str(datos.get("texto") or "Hola, soy Halo. Tu cita en Walgreens Pharmacy es el lunes.")[:600]
        from ..habla import es_gemini
        prueba = {**cfg["voz"], **{k: datos[k] for k in ("gemini_estilo", "gemini_modelo") if k in datos}}
        if datos.get("voz") in VOCES or es_gemini(str(datos.get("voz") or "")):
            prueba["kokoro_voz"] = datos["voz"]
        h = Habla(prueba, cfg.carpeta)
        h.clave_gemini = estado.habla.clave_gemini
        h.local = estado.habla.local  # el mismo servicio de voz local (no se carga otro)
        h.usar_proceso = False
        t0 = time.perf_counter()
        primero, partes = None, []
        async for trozo in h.flujo(texto):
            primero = primero or (time.perf_counter() - t0) * 1000
            partes.append(trozo)
        pcm = b"".join(partes)
        nombre = str(datos.get("nombre") or prueba.get("kokoro_voz"))
        carpeta = cfg.carpeta / "voces-muestra"
        carpeta.mkdir(exist_ok=True)
        ruta = carpeta / f"{re.sub(r'[^A-Za-z0-9_-]+', '-', nombre)[:60]}.wav"
        ruta.write_bytes(_wav(pcm))
        return {"archivo": str(ruta), "suena": h.voz, "ms_primer_sonido": round(primero or 0),
                "ms_total": round((time.perf_counter() - t0) * 1000), "segundos": round(len(pcm) / 48000, 1)}

    @r.get("/reloj/estado")
    async def reloj_estado():
        apk = cfg.carpeta / "app" / "HaloReloj.apk"
        return {"apk": apk.exists(), "adb": (cfg.carpeta / "adb" / "platform-tools").exists()}

    @r.post("/reloj/instalar")
    async def reloj_instalar(datos: dict = Body(...)):
        """Instala la app de Halo en el reloj por Wi-Fi (depuracion inalambrica). El codigo lo escribes tu en la
        app; no se guarda."""
        from .. import reloj
        try:
            return await reloj.instalar(cfg.carpeta, str(datos.get("emparejar") or ""), str(datos.get("codigo") or ""),
                                        str(datos.get("conectar") or ""))
        except ValueError as e:
            return {"ok": False, "detalle": str(e)}

    @r.post("/voz/local/probar")
    async def voz_local_probar(datos: dict = Body(default={})):
        """Prueba de voz local (Qwen3-TTS) en un entorno aparte con baja prioridad: disena voces originales desde
        una descripcion y mide si el modelo ligero habla rapido en esta PC. No cambia la voz que usas."""
        import subprocess
        fase = str(datos.get("fase") or "todo")
        if fase not in ("disenar", "medir", "todo", "rapido", "supertonic", "pocket", "livianas"):
            raise HTTPException(400, "fase: disenar, medir, rapido, supertonic, pocket, livianas o todo")
        p = getattr(estado, "_voz_local", None)
        if p and not p.done():
            return {"ok": True, "ya": True}
        uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
        carpeta = cfg.carpeta / "voz-local"
        carpeta.mkdir(exist_ok=True)
        script = str(CODIGO / "voz_local.py")
        # torch con CUDA: el indice de PyTorch va primero (con "unsafe-best-match" uv elegia el torch sin GPU de PyPI)
        base = [uv, "run", "--no-project", "--python", "3.12", "--with", "qwen-tts", "--with", "soundfile",
                "--with", "torch", "--with", "torchaudio", "--index", "https://download.pytorch.org/whl/cu128",
                "python", script]
        if fase == "rapido":  # faster-qwen3-tts trae su propia version del modelo: no mezclar con qwen-tts
            base = [uv, "run", "--no-project", "--python", "3.12", "--with", "faster-qwen3-tts", "--with", "transformers==4.57.3", "--with", "soundfile", "--with", "psutil",
                    "--with", "torch", "--with", "torchaudio", "--index", "https://download.pytorch.org/whl/cu128",
                    "python", script]
        fases = ["disenar", "medir"] if fase == "todo" else [fase]
        ordenes = [base + [f, str(carpeta)] for f in fases]
        if fase in ("supertonic", "pocket", "livianas"):  # solo CPU: sin torch con GPU (ni indice de PyTorch)
            ligero = {"supertonic": ["--with", "supertonic"], "pocket": ["--with", "pocket-tts"]}
            ordenes = [[uv, "run", "--no-project", "--python", "3.12", *ligero[f], "--with", "soundfile", "--with", "psutil",
                        "python", script, f, str(carpeta)] for f in (["supertonic", "pocket"] if fase == "livianas" else [fase])]
        extra = {"creationflags": 0x00004000 | 0x08000000} if os.name == "nt" else {}  # baja prioridad, sin ventana

        def correr() -> int:
            """Una tras otra; las livianas siguen aunque la primera falle."""
            codigo = 0
            with open(carpeta / "uv.log", "ab") as registro:
                for orden in ordenes:
                    codigo = subprocess.run(orden, cwd=str(carpeta), stdout=registro, stderr=subprocess.STDOUT, **extra).returncode
                    if codigo and fase != "livianas":
                        break
            return codigo
        estado._voz_local = lanzar(asyncio.to_thread(correr), "prueba de voz local")
        log.info("[voz-local] prueba iniciada (%s)", fase)
        return {"ok": True}

    @r.get("/voz/local/estado")
    async def voz_local_estado():
        carpeta = cfg.carpeta / "voz-local"
        p = getattr(estado, "_voz_local", None)
        def cola(nombre: str, n: int = 4000) -> str:
            try:
                return (carpeta / nombre).read_text(encoding="utf-8", errors="ignore")[-n:]
            except OSError:
                return ""
        try:
            res = json.loads((carpeta / "resultados.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            res = {}
        fin = bool(p and p.done())
        return {"corriendo": bool(p and not fin), "codigo": p.result() if fin and not p.cancelled() and not p.exception() else None,
                "prueba": cola("prueba.log"), "uv": cola("uv.log", 2500), "resultados": res,
                "archivos": sorted(x.name for x in carpeta.glob("*.wav")) if carpeta.exists() else []}

    @r.post("/voz/transcribir")
    async def voz_transcribir(datos: dict = Body(...)):
        """Diagnostico: transcribe una muestra guardada en HaloStack/voces-muestra (para probar el reconocimiento)."""
        import wave
        if not estado.whisper:
            raise HTTPException(503, "sin reconocimiento de voz")
        nombre = Path(str(datos.get("archivo") or "")).name
        ruta = cfg.carpeta / "voces-muestra" / nombre
        if not nombre.endswith(".wav") or not ruta.is_file():
            raise HTTPException(404, "no existe esa muestra")
        with wave.open(str(ruta)) as w:
            tasa, a = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if tasa != 16000:  # Whisper espera 16 kHz
            idx = np.linspace(0, len(a) - 1, int(len(a) * 16000 / tasa))
            a = np.interp(idx, np.arange(len(a)), a.astype(np.float32)).astype(np.int16)
        t0 = time.perf_counter()
        if "claves" in datos or "prompt" in datos:  # diagnostico: con o sin las pistas de vocabulario
            w = estado.whisper
            audio = a.astype(np.float32) / 32768.0
            async with w._lock:
                await w.precargar()
                texto = await asyncio.to_thread(
                    w._transcribir, audio, w._prompt() if datos.get("prompt", True) else "",
                    "config", w._palabras_clave() if datos.get("claves", True) else "")
        else:
            texto = await estado.whisper.transcribir(a.tobytes(), guardar=False)
        return {"texto": texto, "ms": round((time.perf_counter() - t0) * 1000)}

    @r.put("/config/voz")
    async def config_voz(datos: dict = Body(...)):
        from ..habla import VOCES
        v = cfg["voz"]
        from ..habla import es_gemini, es_local
        antes = estado.habla.voz_elegida
        if datos.get("voz") in VOCES or es_gemini(str(datos.get("voz") or "")):
            v["kokoro_voz"] = datos["voz"]
        ahora = estado.habla.voz_elegida
        if es_local(ahora):
            await estado.habla.local.asegurar()   # arranca en segundo plano; mientras, habla el respaldo
        elif es_local(antes):
            await estado.habla.local.apagar()     # ya no se usa: libera RAM y GPU
        for k in ("gemini_estilo",):
            if isinstance(datos.get(k), str) and datos[k].strip():
                v[k] = datos[k].strip()[:400]
        if "velocidad" in datos:
            v["velocidad"] = max(0.8, min(1.4, float(datos["velocidad"])))
        if "voz_pc" in datos:
            v["voz_pc"] = bool(datos["voz_pc"])
        if "todo_cargado" in datos:  # False (por defecto): la tarjeta se acomoda al llamar y al colgar
            v["todo_cargado"] = bool(datos["todo_cargado"])
        cfg.guardar()
        return await config_voz_ver()

    return r

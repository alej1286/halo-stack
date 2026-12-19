"""Prueba de un modelo local mas inteligente (Qwen 3.6 35B-A3B, tipo MoE) con llama.cpp, AL LADO de Ollama.

Nada de lo que ya funciona se borra: Ollama y su modelo siguen instalados. La prueba:
  1. descarga llama.cpp (CUDA) y el modelo a ~/HaloStack/llamacpp (se comprueba tamano y sha256),
  2. busca el mejor reparto para esta PC: la parte que trabaja en cada palabra en la tarjeta de video y
     los "expertos" que no caben en la RAM (--n-cpu-moe), midiendo velocidad, VRAM y RAM reales,
  3. contesta las mismas preguntas con el modelo actual y con el nuevo, por el camino normal del asistente,
  4. deja todo como estaba (Ollama con su modelo en la GPU) hasta que el usuario decida.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

import httpx

from . import config

log = logging.getLogger("cerebro")

REPO = "unsloth/Qwen3.6-35B-A3B-GGUF"
ARCHIVO = "Qwen3.6-35B-A3B-UD-IQ3_S.gguf"  # 13.7 GB: cabe con la RAM libre de esta PC
ALIAS = "qwen3.6-35b-a3b"
PUERTO = 8090
CONTEXTO = 8192
NOMBRE = "local_moe"

ASSET_BIN = re.compile(r"^llama-b\d+-bin-win-cuda-12\.\d+-x64\.zip$")
ASSET_CUDART = re.compile(r"^cudart-llama-bin-win-cuda-12\.\d+-x64\.zip$")

estado: dict = {"fase": "nada", "detalle": "", "progreso": 0.0, "error": "", "mediciones": [],
                "elegido": None, "comparacion": []}
_proc: subprocess.Popen | None = None
_tarea: asyncio.Task | None = None


def base() -> Path:
    p = config.carpeta() / "llamacpp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _guardar_estado():
    with open(base() / "estado.json", "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=1)


def _fase(fase: str, detalle: str = "", progreso: float | None = None):
    estado["fase"], estado["detalle"] = fase, detalle
    if progreso is not None:
        estado["progreso"] = round(progreso, 3)
    log.info("[moe] %s %s", fase, detalle)
    _guardar_estado()


def server_exe() -> Path | None:
    for p in (base() / "bin").rglob("llama-server.exe"):
        return p
    return None


def modelo_path() -> Path:
    return base() / ARCHIVO


# ---------------------------------------------------------------- medidas de la PC
async def _cmd(*args, timeout=30) -> str:
    banderas = 0x08000000 if os.name == "nt" else 0
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, creationflags=banderas)
    out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    return out.decode("utf-8", "replace")


async def vram() -> dict:
    """VRAM usada / total de la NVIDIA (MiB) y quien la usa."""
    try:
        t = (await _cmd("nvidia-smi", "--query-gpu=memory.used,memory.total",
                        "--format=csv,noheader,nounits")).strip().splitlines()[0]
        usada, total = (int(x) for x in t.split(","))
        return {"usada": usada, "total": total, "libre": total - usada}
    except Exception as e:
        return {"error": str(e)[:200]}


def ram() -> dict:
    import psutil

    v = psutil.virtual_memory()
    return {"total_gb": round(v.total / 2**30, 1), "libre_gb": round(v.available / 2**30, 1)}


def disco() -> dict:
    u = shutil.disk_usage(base())
    return {"libre_gb": round(u.free / 2**30, 1)}


# ---------------------------------------------------------------- descarga
async def _bajar(c: httpx.AsyncClient, url: str, destino: Path, tam: int | None, etiqueta: str):
    parcial = destino.with_suffix(destino.suffix + ".part")
    hecho = parcial.stat().st_size if parcial.exists() else 0
    headers = {"Range": f"bytes={hecho}-"} if hecho else {}
    async with c.stream("GET", url, headers=headers, follow_redirects=True, timeout=httpx.Timeout(60)) as r:
        if r.status_code == 416:  # ya estaba completo
            pass
        else:
            r.raise_for_status()
            if hecho and r.status_code != 206:
                hecho = 0  # el servidor no acepta continuar: desde cero
            total = tam or (int(r.headers.get("content-length", 0)) + hecho)
            ultimo = 0.0
            with open(parcial, "ab" if hecho else "wb") as f:
                async for trozo in r.aiter_bytes(1 << 20):
                    f.write(trozo)
                    hecho += len(trozo)
                    if time.monotonic() - ultimo > 5:
                        ultimo = time.monotonic()
                        _fase("descargando", f"{etiqueta}: {hecho / 2**30:.1f} de {total / 2**30:.1f} GB",
                              hecho / total if total else 0)
    os.replace(parcial, destino)


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while b := f.read(8 << 20):
            h.update(b)
    return h.hexdigest()


async def instalar():
    """Baja llama.cpp y el modelo (si ya estan, no se bajan otra vez)."""
    async with httpx.AsyncClient(headers={"User-Agent": "halo-stack"}) as c:
        if not server_exe():
            _fase("descargando", "llama.cpp")
            r = await c.get("https://api.github.com/repos/ggml-org/llama.cpp/releases/latest", timeout=30)
            r.raise_for_status()
            assets = {a["name"]: a["browser_download_url"] for a in r.json()["assets"]}
            binario = next((n for n in assets if ASSET_BIN.match(n)), None)
            cudart = next((n for n in assets if ASSET_CUDART.match(n)), None)
            if not binario:
                raise RuntimeError(f"no encuentro llama.cpp CUDA 12 para Windows en {r.json().get('tag_name')}")
            carpeta = base() / "bin"
            carpeta.mkdir(exist_ok=True)
            for n in filter(None, (binario, cudart)):
                z = base() / n
                await _bajar(c, assets[n], z, None, n)
                with zipfile.ZipFile(z) as zf:
                    zf.extractall(carpeta)
                z.unlink()
            estado["llamacpp"] = r.json().get("tag_name")
        m = modelo_path()
        if not m.exists() or not (base() / (ARCHIVO + ".ok")).exists():
            r = await c.get(f"https://huggingface.co/api/models/{REPO}/tree/main", timeout=30)
            r.raise_for_status()
            info = next(x for x in r.json() if x.get("path") == ARCHIVO)
            tam, sha = info["size"], (info.get("lfs") or {}).get("oid")
            if disco()["libre_gb"] * 2**30 < tam - (m.stat().st_size if m.exists() else 0) + 8 * 2**30:
                raise RuntimeError(f"poco disco libre ({disco()['libre_gb']} GB)")
            if not m.exists():
                await _bajar(c, f"https://huggingface.co/{REPO}/resolve/main/{ARCHIVO}", m, tam, "modelo")
            _fase("comprobando", "tamano y huella del modelo")
            if m.stat().st_size != tam:
                m.unlink()
                raise RuntimeError("el modelo bajo incompleto; lo borre para bajarlo de nuevo")
            if sha and await asyncio.to_thread(_sha256, m) != sha:
                m.unlink()
                raise RuntimeError("la huella del modelo no coincide; lo borre para bajarlo de nuevo")
            (base() / (ARCHIVO + ".ok")).write_text(sha or "sin-sha")


# ---------------------------------------------------------------- arrancar / parar
async def _vaciar_ollama(url: str = "http://127.0.0.1:11434"):
    """Saca de la GPU los modelos de Ollama (siguen instalados; se vuelven a cargar al terminar)."""
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{url}/api/ps")
            for m in r.json().get("models", []):
                await c.post(f"{url}/api/generate", json={"model": m["name"], "keep_alive": 0})
        await asyncio.sleep(3)
    except Exception as e:
        log.warning("[moe] no pude vaciar Ollama: %s", e)


def parar():
    global _proc
    if _proc and _proc.poll() is None:
        _proc.terminate()
        try:
            _proc.wait(20)
        except subprocess.TimeoutExpired:
            _proc.kill()
    _proc = None


def corriendo() -> bool:
    return _proc is not None and _proc.poll() is None


async def arrancar(n_cpu_moe: int, hilos: int = 6) -> bool:
    """llama-server con este reparto. True si quedo listo."""
    global _proc
    parar()
    exe = server_exe()
    if not exe or not modelo_path().exists():
        raise RuntimeError("falta instalar llama.cpp o el modelo")
    args = [str(exe), "-m", str(modelo_path()), "--host", "127.0.0.1", "--port", str(PUERTO),
            "--alias", ALIAS, "-ngl", "99", "--n-cpu-moe", str(n_cpu_moe), "-c", str(CONTEXTO),
            "-t", str(hilos), "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "--jinja", "--parallel", "1",
            "--chat-template-kwargs", '{"enable_thinking":false}']
    banderas = 0x08000000 if os.name == "nt" else 0
    salida = open(base() / "server.log", "wb")
    _proc = subprocess.Popen(args, stdout=salida, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=banderas, cwd=str(exe.parent))
    async with httpx.AsyncClient(timeout=5) as c:
        for _ in range(240):
            await asyncio.sleep(1)
            if _proc.poll() is not None:
                return False
            try:
                if (await c.get(f"http://127.0.0.1:{PUERTO}/health")).status_code == 200:
                    return True
            except Exception:
                pass
    parar()
    return False


def capas() -> int:
    try:
        t = (base() / "server.log").read_text("utf-8", "ignore")
        m = re.search(r"n_layer\s*=\s*(\d+)", t)
        return int(m.group(1)) if m else 40
    except OSError:
        return 40


TEXTO_PRUEBA = ("Eres un asistente personal. Contesta en espanol, breve y preciso. " * 4 + "\n" +
                "Notas: la persona trabaja de lunes a viernes, usa chat y correo, prefiere respuestas cortas, "
                "verdaderas y con fuente. " * 30)


async def medir() -> dict:
    """Velocidad real: leer ~1500 tokens (como una pregunta con su memoria) y escribir 80."""
    async with httpx.AsyncClient(timeout=180) as c:
        r = await c.post(f"http://127.0.0.1:{PUERTO}/completion",
                         json={"prompt": TEXTO_PRUEBA + "\nPregunta: resume en tres frases quien es el usuario.\n"
                                                        "Respuesta:", "n_predict": 80, "cache_prompt": False,
                               "temperature": 0.1})
        r.raise_for_status()
        t = r.json().get("timings", {})
    return {"lee_tps": round(t.get("prompt_per_second", 0), 1),
            "escribe_tps": round(t.get("predicted_per_second", 0), 1),
            "tokens_leidos": t.get("prompt_n")}


async def ajustar() -> dict:
    """Prueba repartos de mas expertos en la RAM a menos, hasta que la tarjeta se llene; se queda con el mas
    rapido que deje VRAM y RAM de sobra (WhatsApp, Discord y la voz siguen necesitando la suya)."""
    estado["mediciones"] = []
    await _vaciar_ollama()
    ok = await arrancar(99)
    n = capas()
    candidatos = [n] + list(range(n - 4, 0, -4))
    mejor = None
    for i, k in enumerate(candidatos):
        _fase("ajustando", f"probando {k} capas de expertos en la RAM", i / len(candidatos))
        if not (ok if i == 0 and k >= n else await arrancar(k)):
            estado["mediciones"].append({"n_cpu_moe": k, "error": "no cargo (no cabe en la tarjeta)"})
            break
        await asyncio.sleep(2)
        try:
            m = {"n_cpu_moe": k, **await medir(), "vram": await vram(), "ram": ram()}
            m = {**m, **await medir()}  # segunda vez: la primera calienta
        except Exception as e:
            estado["mediciones"].append({"n_cpu_moe": k, "error": str(e)[:200]})
            break
        valido = m["vram"].get("libre", 0) >= 600 and m["ram"]["libre_gb"] >= 2.5
        m["valido"] = valido
        estado["mediciones"].append(m)
        _guardar_estado()
        if valido and (mejor is None or m["escribe_tps"] > mejor["escribe_tps"]):
            mejor = m
        if mejor and valido and m["escribe_tps"] < mejor["escribe_tps"] * 0.85:
            break  # la tarjeta empezo a usar memoria compartida: mas abajo solo empeora
        if m["vram"].get("libre", 0) < 1200 or not valido:
            break
    if not mejor:
        raise RuntimeError("ningun reparto cupo con margen")
    # hilos del procesador (6 nucleos rapidos + 4 eficientes)
    mejor_h = {**mejor, "hilos": 6}
    for h in (8, 10):
        _fase("ajustando", f"probando {h} hilos")
        if await arrancar(mejor["n_cpu_moe"], h):
            m = await medir()
            m = await medir()
            estado["mediciones"].append({"n_cpu_moe": mejor["n_cpu_moe"], "hilos": h, **m})
            if m["escribe_tps"] > mejor_h["escribe_tps"] * 1.05:
                mejor_h = {**mejor_h, **m, "hilos": h}
    estado["elegido"] = {"n_cpu_moe": mejor_h["n_cpu_moe"], "hilos": mejor_h["hilos"],
                         "escribe_tps": mejor_h["escribe_tps"], "lee_tps": mejor_h["lee_tps"]}
    _guardar_estado()
    return estado["elegido"]


# ---------------------------------------------------------------- comparacion por el camino real
# preguntas genericas; las tuyas de verdad van en ~/HaloStack/llamacpp/preguntas.json (no se publican)
PREGUNTAS = [
    "¿Cómo se llama mi esposa?",
    "¿Dónde vivo actualmente?",
    "¿Cuál es mi color favorito?",
    "Si salgo de casa a las 5:40 de la tarde y tardo 47 minutos, ¿a qué hora llego?",
    "Dame en dos frases un consejo para dormir mejor.",
]


def preguntas_de_prueba() -> list[str]:
    try:
        lista = json.loads((base() / "preguntas.json").read_text("utf-8"))
        return [str(x) for x in lista if str(x).strip()] or PREGUNTAS
    except (OSError, ValueError):
        return PREGUNTAS


def _proveedor_moe() -> dict:
    return {"tipo": "ollama", "motor": "llamacpp", "url": f"http://127.0.0.1:{PUERTO}/v1", "modelo": ALIAS,
            "contexto": CONTEXTO, "nombre": "Local nuevo (Qwen 3.6 35B-A3B)", "sin_pensar": True}


async def _contestar(asist, pregunta: str, proveedor: str) -> dict:
    t0 = time.perf_counter()
    fin: dict = {}
    try:
        async for ev in asist.responder(pregunta, None, "investigacion", proveedor=proveedor):
            if ev.get("t") == "fin":
                fin = ev
    except Exception as e:
        return {"pregunta": pregunta, "error": str(e)[:200]}
    return {"pregunta": pregunta, "respuesta": fin.get("texto", ""), "proveedor": fin.get("proveedor"),
            "ms": int((time.perf_counter() - t0) * 1000), "ms_primer": fin.get("ms_primer")}


async def comparar(asist, preguntas: list[str] | None = None) -> list[dict]:
    """Mismas preguntas, mismo camino (memoria, reglas, modo estricto), dos modelos locales.
    Origen 'investigacion': no se guarda en tu historial ni se aprende de estas pruebas."""
    cfg = asist.cfg
    preguntas = preguntas or preguntas_de_prueba()
    salida = []
    provs = cfg.datos["proveedores"]
    antes_pref = cfg.datos["modelo"].get("local_preferido", "local")
    try:
        # 1) el nuevo (Ollama fuera de la GPU para que no se peleen)
        el = estado.get("elegido") or {}
        await _vaciar_ollama()
        if not corriendo() and not await arrancar(el.get("n_cpu_moe", 99), el.get("hilos", 6)):
            raise RuntimeError("no arranco llama-server")
        provs[NOMBRE] = _proveedor_moe()
        cfg.datos["modelo"]["local_preferido"] = NOMBRE  # el trabajo de fondo tambien va al nuevo, no a Ollama
        for i, q in enumerate(preguntas):
            _fase("comparando", f"nuevo {i + 1}/{len(preguntas)}")
            salida.append({"modelo": "nuevo", **await _contestar(asist, q, NOMBRE)})
        # 2) el actual
        parar()
        provs.pop(NOMBRE, None)
        cfg.datos["modelo"]["local_preferido"] = antes_pref
        from . import proveedores
        await proveedores.precalentar(provs["local"])
        for i, q in enumerate(preguntas):
            _fase("comparando", f"actual {i + 1}/{len(preguntas)}")
            salida.append({"modelo": "actual", **await _contestar(asist, q, "local")})
    finally:
        provs.pop(NOMBRE, None)
        cfg.datos["modelo"]["local_preferido"] = antes_pref
    estado["comparacion"] = salida
    _guardar_estado()
    return salida


async def _restaurar(cfg):
    """Todo como estaba: llama.cpp apagado y el modelo de siempre otra vez en la GPU."""
    from . import proveedores

    parar()
    cfg.datos["proveedores"].pop(NOMBRE, None)
    if cfg.datos["modelo"].get("local_preferido") == NOMBRE:
        cfg.datos["modelo"]["local_preferido"] = "local"
    with __import__("contextlib").suppress(Exception):
        await proveedores.precalentar(cfg.datos["proveedores"]["local"])


async def prueba_completa(asist):
    try:
        estado["error"] = ""
        _fase("revisando", f"disco {disco()} ram {ram()} vram {await vram()}")
        await instalar()
        await ajustar()
        await comparar(asist)
        _fase("listo", "prueba terminada; todo volvio a como estaba", 1.0)
    except Exception as e:
        estado["error"] = f"{type(e).__name__}: {e}"[:400]
        _fase("error", estado["error"])
        log.exception("[moe] la prueba fallo")
    finally:
        await _restaurar(asist.cfg)


def empezar(asist) -> bool:
    global _tarea
    if _tarea and not _tarea.done():
        return False
    _tarea = asyncio.get_running_loop().create_task(prueba_completa(asist))
    return True


def limpiar_al_arrancar(cfg):
    """Si el cerebro se reinicio a mitad de una prueba, no queda nada a medias en la configuracion."""
    if NOMBRE in cfg.datos["proveedores"] and not cfg.datos["proveedores"][NOMBRE].get("definitivo"):
        cfg.datos["proveedores"].pop(NOMBRE, None)
        if cfg.datos["modelo"].get("local_preferido") == NOMBRE:
            cfg.datos["modelo"]["local_preferido"] = "local"
        cfg.guardar()
    try:
        estado.update(json.loads((base() / "estado.json").read_text("utf-8")))
        if estado.get("fase") not in ("listo", "error", "nada"):
            estado["fase"], estado["detalle"] = "interrumpida", "el cerebro se reinicio a mitad de la prueba"
    except (OSError, ValueError):
        pass

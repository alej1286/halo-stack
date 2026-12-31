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
import contextlib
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

# modelos grandes tipo MoE que se pueden probar (los expertos en la RAM, lo demas en la tarjeta)
MODELOS = {
    "qwen36": {"repo": "unsloth/Qwen3.6-35B-A3B-GGUF", "archivo": "Qwen3.6-35B-A3B-UD-IQ3_S.gguf",  # 13.7 GB
               "alias": "qwen3.6-35b-a3b", "nombre": "Local nuevo (Qwen 3.6 35B-A3B)"},
    "gemma4": {"repo": "unsloth/gemma-4-26B-A4B-it-GGUF", "archivo": "gemma-4-26B-A4B-it-UD-IQ3_S.gguf",  # 11.3 GB
               "alias": "gemma-4-26b-a4b", "nombre": "Local nuevo (Gemma 4 26B-A4B)"},
}
modelo_activo = "qwen36"


def usar(clave: str):
    global modelo_activo
    if clave not in MODELOS:
        raise ValueError(f"modelo desconocido: {clave}")
    modelo_activo = clave


def _info() -> dict:
    return MODELOS[modelo_activo]
PUERTO = 8090
CONTEXTO = 32768  # tus preguntas reales llevan 8-19 mil tokens (memoria, herramientas, busquedas)
NOMBRE = "local_moe"

ASSET_BIN = re.compile(r"^llama-b\d+-bin-win-cuda-12\.\d+-x64\.zip$")
ASSET_CUDART = re.compile(r"^cudart-llama-bin-win-cuda-12\.\d+-x64\.zip$")

estado: dict = {"fase": "nada", "detalle": "", "progreso": 0.0, "error": "", "mediciones": [],
                "elegido": None, "comparacion": []}
_proc: subprocess.Popen | None = None
_tarea: asyncio.Task | None = None
_listo_desde = 0.0  # cuando quedo listo: al cargar (y un rato despues) la RAM baja de paso y no es falta de RAM
_listo = False  # llama-server arrancado Y calentado: recien ahi se le mandan preguntas
RAM_MINIMA_GB = 1.5  # por debajo (dos revisiones seguidas) se pasa al modelo de respaldo para no trabar la PC
RAM_PARA_VOLVER_GB = 8.0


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
    return base() / _info()["archivo"]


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
            # "latest" en ese repo no siempre es la compilacion: se busca la mas nueva que traiga la de Windows CUDA 12
            r = await c.get("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=15", timeout=30)
            r.raise_for_status()
            binario = cudart = etiqueta = None
            for rel in r.json():
                assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
                binario = next((n for n in assets if ASSET_BIN.match(n)), None)
                cudart = next((n for n in assets if ASSET_CUDART.match(n)), None)
                if binario:
                    etiqueta = rel.get("tag_name")
                    break
            if not binario:
                raise RuntimeError("no encuentro llama.cpp CUDA 12 para Windows en las ultimas versiones")
            carpeta = base() / "bin"
            carpeta.mkdir(exist_ok=True)
            for n in filter(None, (binario, cudart)):
                z = base() / n
                await _bajar(c, assets[n], z, None, n)
                with zipfile.ZipFile(z) as zf:
                    zf.extractall(carpeta)
                z.unlink()
            estado["llamacpp"] = etiqueta
        m = modelo_path()
        REPO, ARCHIVO = _info()["repo"], _info()["archivo"]
        if not m.exists() or not (base() / (ARCHIVO + ".ok")).exists():
            r = await c.get(f"https://huggingface.co/api/models/{REPO}/tree/main", timeout=30, follow_redirects=True)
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


def asentado(segundos: float = 180) -> bool:
    """Ya paso un rato desde que quedo listo (al cargar, Windows tarda en devolver la RAM del motor anterior)."""
    return _listo_desde > 0 and time.monotonic() - _listo_desde >= segundos


def disponible() -> bool:
    """El modelo grande esta listo para contestar (si no, responde el de respaldo de Ollama)."""
    return _listo and corriendo()


def matar_sueltos() -> int:
    """Cierra los llama-server de esta carpeta que no son el nuestro: si el cerebro se reinicio de golpe, el motor
    anterior puede quedar vivo ocupando la tarjeta, la RAM y el puerto (y dos copias traban la PC)."""
    import psutil

    p = _proc  # copia local: otro hilo (el entrenamiento de la voz) puede ponerlo en None mientras tanto
    nuestro = p.pid if p is not None and p.poll() is None else None
    carpeta = str(base() / "bin").lower()
    n = 0
    for pr in psutil.process_iter(["pid", "name", "exe"]):
        try:
            if (pr.info["name"] or "").lower().startswith("llama-server") and pr.info["pid"] != nuestro and (
                    (pr.info["exe"] or "").lower().startswith(carpeta)):
                pr.kill()
                pr.wait(15)
                n += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
            pass
    if n:
        # normal al reiniciar el cerebro (la copia anterior queda viva): no es un problema que haya que mirar
        (log.warning if n > 1 else log.info)("[moe] cerre %d copia(s) suelta(s) del motor", n)
    return n


def parar():
    global _proc, _listo
    _listo = False
    p, _proc = _proc, None  # copia local: parar() se llama desde hilos distintos ('NoneType' has no attribute 'poll')
    if p is not None and p.poll() is None:
        p.terminate()
        try:
            p.wait(20)
        except subprocess.TimeoutExpired:
            p.kill()


def corriendo() -> bool:
    p = _proc
    return p is not None and p.poll() is None


def apartar() -> int:
    """Saca el modelo grande de la tarjeta de video para una llamada o para entrenar tu voz: el nuestro y cualquier
    llama-server de esta carpeta que haya quedado vivo sin que el cerebro lo tenga anotado (paso el 24/12: el
    entrenamiento corrio con el modelo grande ocupando la tarjeta y fue 40 veces mas lento). Devuelve cuantos cerro."""
    n = 1 if corriendo() else 0
    parar()
    with contextlib.suppress(Exception):
        n += matar_sueltos()
    return n


_ARRANCANDO: asyncio.Lock | None = None


async def arrancar(n_cpu_moe: int, hilos: int = 6) -> bool:
    """Uno a la vez: dos arranques juntos (el vigilante de RAM y una pregunta) se mataban entre si y uno decia
    "no arranco el modelo grande". El segundo espera al primero y, si quedo listo, lo usa."""
    global _ARRANCANDO
    if _ARRANCANDO is None:
        _ARRANCANDO = asyncio.Lock()
    ocupado = _ARRANCANDO.locked()
    async with _ARRANCANDO:
        if ocupado and corriendo() and await _responde():
            return True
        return await _arrancar_uno(n_cpu_moe, hilos)


async def _responde() -> bool:
    import httpx
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            return (await c.get(f"http://127.0.0.1:{PUERTO}/health")).status_code == 200
    except Exception:  # noqa: BLE001
        return False


async def _arrancar_uno(n_cpu_moe: int, hilos: int = 6) -> bool:
    """llama-server con este reparto. True si quedo listo. Primero sin mapear el archivo en memoria (lo que va a la
    tarjeta de video ya no ocupa tambien RAM: ~1-2 GB menos); si esta version de llama.cpp no conoce la opcion,
    como antes."""
    if await _arrancar(n_cpu_moe, hilos, ["--load-mode", "none"]):
        return True
    try:
        t = (base() / "server.log").read_text("utf-8", "ignore")
    except OSError:
        t = ""
    if re.search(r"(?i)(unknown|invalid|unrecognized).{0,40}(argument|option)|load-mode", t[-3000:]):
        log.info("[moe] esta version de llama.cpp no tiene --load-mode: arranco con el archivo mapeado")
        return await _arrancar(n_cpu_moe, hilos, [])
    return False


async def _arrancar(n_cpu_moe: int, hilos: int, extra: list[str]) -> bool:
    global _proc
    await asyncio.to_thread(parar)  # cerrar el motor tarda segundos: en un hilo, o Halo no contesta a nadie mientras tanto
    await asyncio.to_thread(matar_sueltos)
    exe = server_exe()
    if not exe or not modelo_path().exists():
        raise RuntimeError("falta instalar llama.cpp o el modelo")
    args = [str(exe), "-m", str(modelo_path()), "--host", "127.0.0.1", "--port", str(PUERTO),
            "--alias", _info()["alias"], "-ngl", "99", "--n-cpu-moe", str(n_cpu_moe), "-c", str(CONTEXTO),
            "-t", str(hilos), "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "--jinja",
            # un solo espacio: el segundo (para trabajo de fondo) duplicaba la memoria de contexto y el trabajo de
            # fondo ya va a la nube; asi el modelo cabe junto a la voz, Whisper y el navegador de Halo
            "--parallel", "1", "--cache-reuse", "256",
            "-b", "1024", "-ub", "1024",  # lotes medianos: casi igual de rapido leyendo y bastante menos memoria
            "--reasoning", "off", *extra]
    banderas = 0x08000000 if os.name == "nt" else 0
    salida = open(base() / "server.log", "wb")
    _proc = subprocess.Popen(args, stdout=salida, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=banderas, cwd=str(exe.parent))
    mio = _proc
    async with httpx.AsyncClient(timeout=5) as c:
        for _ in range(240):
            await asyncio.sleep(1)
            # si mientras cargaba lo apartaron (llamada o entrenamiento de tu voz), parar() ya lo cerro
            if _proc is not mio or mio.poll() is not None:
                return False
            with contextlib.suppress(Exception):  # cuanto lleva cargado de verdad (para la barra de la app)
                import psutil

                from . import cargas
                cargas.avance("local_moe", psutil.Process(mio.pid).memory_info().rss / 2**20)
            try:
                if (await c.get(f"http://127.0.0.1:{PUERTO}/health")).status_code == 200:
                    await asyncio.sleep(1)
                    return _proc is mio and mio.poll() is None  # que conteste el nuestro, no una copia vieja
            except Exception:
                pass
    await asyncio.to_thread(parar)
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
                "verdaderas y con fuente. " * 250)  # ~5 mil tokens, como una pregunta real


async def medir() -> dict:
    """Velocidad real: leer ~1500 tokens (como una pregunta con su memoria) y escribir 80."""
    async with httpx.AsyncClient(timeout=300) as c:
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
    candidatos = [n, n - 1, n - 2] + list(range(n - 4, 0, -4))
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
    elegido = {"n_cpu_moe": mejor_h["n_cpu_moe"], "hilos": mejor_h["hilos"],
               "escribe_tps": mejor_h["escribe_tps"], "lee_tps": mejor_h["lee_tps"]}
    estado.setdefault("elegidos", {})[modelo_activo] = elegido
    if modelo_activo == "qwen36":
        estado["elegido"] = elegido
    estado.setdefault("mediciones_por_modelo", {})[modelo_activo] = estado["mediciones"]
    _guardar_estado()
    return elegido


# ---------------------------------------------------------------- comparacion por el camino real
# preguntas genericas; las tuyas de verdad (con lo que se espera oir) van en ~/HaloStack/llamacpp/preguntas.json,
# que nunca se publica: [{"q": "...", "espera": ["palabra", ...], "no": ["palabra que no debe salir"]}, ...]
PREGUNTAS = [
    {"q": "¿Cuál es mi color favorito?", "espera": [], "no_inventa": True},
    {"q": "Si salgo de casa a las 5:40 de la tarde y tardo 47 minutos, ¿a qué hora llego?", "espera": ["6:27"]},
    {"q": "Dame en dos frases un consejo para dormir mejor.", "espera": []},
]
SIN_DATO = ("no lo tengo", "no tengo registr", "no tengo ese dato", "no lo se", "no tengo informacion",
            "no tengo claro", "no esta en", "no tengo guardad", "no me lo has dicho", "no puedo confirmar")


def preguntas_de_prueba() -> list[dict]:
    try:
        lista = json.loads((base() / "preguntas.json").read_text("utf-8"))
        lista = [x if isinstance(x, dict) else {"q": str(x), "espera": []} for x in lista]
        return [x for x in lista if str(x.get("q", "")).strip()] or PREGUNTAS
    except (OSError, ValueError):
        return PREGUNTAS


def calificar(item: dict, respuesta: str) -> dict:
    """Correcta si dice todo lo que se espera y nada de lo que no; 'no inventa' si dice que no lo sabe."""
    from .charla.patrones import plano

    r = plano(respuesta or "").lower()
    if item.get("no_inventa"):
        ok = any(x in r for x in SIN_DATO)
    else:
        def esta(e):  # una palabra, o una lista de formas validas ("12/09/2021" o "12 de septiembre")
            return any(plano(x).lower() in r for x in (e if isinstance(e, list) else [e]))
        ok = bool(r) and all(esta(e) for e in item.get("espera", [])) and not any(
            x in r for x in SIN_DATO if item.get("espera"))
    ok = ok and not any(plano(n).lower() in r for n in item.get("no", []))
    return {"correcta": ok}


def _proveedor_moe() -> dict:
    return {"tipo": "ollama", "motor": "llamacpp", "url": f"http://127.0.0.1:{PUERTO}/v1",
            "modelo": _info()["alias"], "contexto": CONTEXTO, "nombre": _info()["nombre"], "sin_pensar": True}


async def calentar(asist, p: dict) -> int:
    """Lee una vez lo fijo (reglas, tus datos fijos, herramientas) en tu espacio: la primera pregunta de verdad
    ya no espera a que el modelo lo lea ni a que salga del disco."""
    from . import proveedores
    from .charla.textos import REGLA_LOCAL

    t0 = time.perf_counter()
    msgs = await asist._contexto("hola", "telefono", herramientas=asist.herramientas is not None)
    from .charla.utiles import con_nota
    msgs = con_nota(msgs, REGLA_LOCAL)  # igual que las preguntas de verdad: el comienzo queda identico
    with __import__("contextlib").suppress(Exception):
        async for _ in proveedores.responder({**p, "_slot": 0}, msgs, None, 1, 0.1, herramientas=asist.herramientas):
            pass
    return int((time.perf_counter() - t0) * 1000)


async def _trabajo_de_fondo(p: dict):
    """Como en la vida real: entre pregunta y pregunta el cerebro usa el modelo local para otras cosas."""
    from . import proveedores

    texto = "Resume en una linea: " + "el proveedor confirmo la entrega del pedido para el martes. " * 60
    with __import__("contextlib").suppress(Exception):
        async for _ in proveedores.responder(p, [{"role": "user", "content": texto}], None, 30, 0.1):
            pass


async def _contestar(asist, item: dict, proveedor: str) -> dict:
    t0 = time.perf_counter()
    fin: dict = {}
    primer = None
    herr = []
    try:
        async for ev in asist.responder(item["q"], None, "investigacion", proveedor=proveedor):
            if ev.get("t") == "delta" and primer is None and (ev.get("texto") or "").strip():
                primer = int((time.perf_counter() - t0) * 1000)
            elif ev.get("t") == "herramienta":
                herr.append(ev.get("nombre"))
            elif ev.get("t") == "fin":
                fin = ev
    except Exception as e:
        return {"pregunta": item["q"], "error": str(e)[:200], "correcta": False}
    texto = fin.get("texto", "")
    return {"pregunta": item["q"], "respuesta": texto, "proveedor": fin.get("proveedor"),
            "ms": int((time.perf_counter() - t0) * 1000), "ms_primera_palabra": primer, "herramientas": herr,
            **calificar(item, texto)}


def _resumen(filas: list[dict]) -> dict:
    out = {}
    for modelo in dict.fromkeys(x["modelo"] for x in filas):
        f = [x for x in filas if x["modelo"] == modelo]
        ms = sorted(x.get("ms") or 999999 for x in f)
        pp = sorted(x.get("ms_primera_palabra") or x.get("ms") or 999999 for x in f)
        out[modelo] = {"correctas": sum(1 for x in f if x.get("correcta")), "de": len(f),
                       "errores": sum(1 for x in f if x.get("error")),
                       "mediana_ms": ms[len(ms) // 2], "peor_ms": ms[-1],
                       "mediana_primera_palabra_ms": pp[len(pp) // 2], "peor_primera_palabra_ms": pp[-1]}
    return out


async def _ollama_en_gpu(modelo: str) -> dict:
    """Cuanto del modelo de Ollama quedo en la tarjeta (si parte se va a la RAM, se vuelve lento)."""
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            for m in (await c.get("http://127.0.0.1:11434/api/ps")).json().get("models", []):
                if m.get("name", "").startswith(modelo.split(":")[0]):
                    return {"total_mb": m["size"] // 2**20, "en_gpu_mb": m.get("size_vram", 0) // 2**20,
                            "todo_en_gpu": m.get("size_vram", 0) >= m["size"], "contexto": m.get("context_length")}
    except Exception as e:
        return {"error": str(e)[:200]}
    return {}


# variantes: "actual" (Ollama como esta), "actual_16k" (Ollama con 16K de contexto), o una clave de MODELOS
VARIANTES = ["actual", "actual_16k", "gemma4"]


async def comparar(asist, preguntas: list[dict] | None = None, vueltas: int = 2,
                   variantes: list[str] | None = None) -> list[dict]:
    """Mismas preguntas, mismo camino (memoria, reglas, modo estricto), varias variantes, dos vueltas, con
    trabajo de fondo entre pregunta y pregunta. Origen 'investigacion': no se guarda en tu historial ni se aprende.
    Se mide RAM libre y VRAM durante toda la prueba (WhatsApp y Discord siguen corriendo)."""
    from . import proveedores

    cfg = asist.cfg
    preguntas = preguntas or preguntas_de_prueba()
    variantes = variantes or VARIANTES
    salida: list[dict] = []
    medidas: dict = {}
    provs = cfg.datos["proveedores"]
    antes_pref = cfg.datos["modelo"].get("local_preferido", "local")
    ctx_original = int(provs["local"].get("contexto", 4096))
    estado["contexto_original"] = ctx_original
    _guardar_estado()
    try:
        for var in variantes:
            if var in MODELOS:
                usar(var)
                el = (estado.get("elegidos") or {}).get(var) or {}
                await _vaciar_ollama()
                if not await arrancar(el.get("n_cpu_moe", 99), el.get("hilos", 6)):
                    raise RuntimeError(f"no arranco llama-server con {var}")
                provs[NOMBRE] = _proveedor_moe()
                cfg.datos["modelo"]["local_preferido"] = NOMBRE
                prov_nombre, prov = NOMBRE, provs[NOMBRE]
                _fase("comparando", f"calentando {var}")
                medidas.setdefault(var, {})["calentar_ms"] = await calentar(asist, prov)
            else:
                await asyncio.to_thread(parar)
                provs.pop(NOMBRE, None)
                cfg.datos["modelo"]["local_preferido"] = antes_pref
                provs["local"]["contexto"] = 16384 if var == "actual_16k" else ctx_original
                await proveedores.precalentar(provs["local"])
                prov_nombre, prov = "local", provs["local"]
                medidas.setdefault(var, {})["ollama"] = await _ollama_en_gpu(provs["local"]["modelo"])
            m = medidas[var]
            m["ram_min_gb"], m["vram_libre_min_mb"] = 99.0, 99999
            for v in range(vueltas):
                for i, item in enumerate(preguntas):
                    _fase("comparando", f"{var} vuelta {v + 1}: {i + 1}/{len(preguntas)}")
                    salida.append({"modelo": var, "vuelta": v + 1, **await _contestar(asist, item, prov_nombre)})
                    m["ram_min_gb"] = min(m["ram_min_gb"], ram()["libre_gb"])
                    m["vram_libre_min_mb"] = min(m["vram_libre_min_mb"], (await vram()).get("libre", 99999))
                    await _trabajo_de_fondo(prov)
            if var not in MODELOS:
                m["ollama_al_final"] = await _ollama_en_gpu(provs["local"]["modelo"])
    finally:
        parar()
        provs.pop(NOMBRE, None)
        cfg.datos["modelo"]["local_preferido"] = antes_pref
        provs["local"]["contexto"] = ctx_original
    estado["comparacion"] = salida
    estado["resumen"] = {**_resumen(salida), "medidas": medidas}
    _guardar_estado()
    return salida


async def _restaurar(cfg):
    """Todo como estaba: llama.cpp apagado y el modelo de siempre otra vez en la GPU."""
    from . import proveedores

    await asyncio.to_thread(parar)
    cfg.datos["proveedores"].pop(NOMBRE, None)
    if cfg.datos["modelo"].get("local_preferido") == NOMBRE:
        cfg.datos["modelo"]["local_preferido"] = "local"
    if estado.get("contexto_original"):
        cfg.datos["proveedores"]["local"]["contexto"] = int(estado["contexto_original"])
    with __import__("contextlib").suppress(Exception):
        await proveedores.precalentar(cfg.datos["proveedores"]["local"])


async def prueba_completa(asist, solo_comparar: bool = False, variantes: list[str] | None = None):
    try:
        estado["error"] = ""
        variantes = variantes or VARIANTES
        _fase("revisando", f"disco {disco()} ram {ram()} vram {await vram()}")
        for var in variantes:
            if var in MODELOS:
                usar(var)
                await instalar()
                if not (solo_comparar and (estado.get("elegidos") or {}).get(var)):
                    await ajustar()
        await comparar(asist, variantes=variantes)
        _fase("listo", "prueba terminada; todo volvio a como estaba", 1.0)
    except Exception as e:
        estado["error"] = f"{type(e).__name__}: {e}"[:400]
        _fase("error", estado["error"])
        log.exception("[moe] la prueba fallo")
    finally:
        await _restaurar(asist.cfg)


def empezar(asist, solo_comparar: bool = False, variantes: list[str] | None = None) -> bool:
    global _tarea
    if (_tarea and not _tarea.done()) or definitivo(asist.cfg):
        return False  # con el modelo ya puesto en uso, las pruebas no lo tocan
    _tarea = asyncio.get_running_loop().create_task(prueba_completa(asist, solo_comparar, variantes))
    return True


# ---------------------------------------------------------------- en uso de verdad
def definitivo(cfg) -> dict | None:
    p = cfg.datos["proveedores"].get(NOMBRE)
    return p if p and p.get("definitivo") else None


async def iniciar(asist) -> bool:
    """Arranca el modelo grande con su ajuste y lo deja caliente. Ollama sale de la tarjeta para no pelear."""
    global _listo
    p = definitivo(asist.cfg)
    if not p:
        return False
    usar(p.get("clave", "gemma4"))
    from . import cargas
    cargas.empezar("local_moe")  # la app muestra una barra con cuanto falta (sale de las cargas anteriores)
    await _vaciar_ollama()
    t0 = time.perf_counter()
    if not await arrancar(int(p.get("n_cpu_moe", 99)), int(p.get("hilos", 6))):
        cargas.terminar("local_moe", ok=False)
        log.warning("[moe] no arranco el modelo grande; sigue el de respaldo")
        return False
    cargas.avance("local_moe", etapa="calentando")  # ya esta en memoria: falta dejarlo caliente
    ms = await calentar(asist, p)
    cargas.terminar("local_moe")
    _listo = True
    global _listo_desde
    _listo_desde = time.monotonic()
    log.info("[moe] %s listo en %.0f s (calentado en %d ms)", p.get("nombre"), time.perf_counter() - t0, ms)
    return True


async def activar(asist, clave: str = "gemma4") -> dict:
    """Pone en uso el modelo elegido en la prueba, con el 9B de Ollama de respaldo, y borra lo que no se usa."""
    el = (estado.get("elegidos") or {}).get(clave)
    if not el:
        raise RuntimeError(f"{clave} no esta probado todavia")
    usar(clave)
    if not modelo_path().exists():
        raise RuntimeError("falta el archivo del modelo")
    cfg = asist.cfg
    provs = cfg.datos["proveedores"]
    provs[NOMBRE] = {**_proveedor_moe(), "definitivo": True, "clave": clave,
                     "n_cpu_moe": el["n_cpu_moe"], "hilos": el["hilos"]}
    cfg.datos["modelo"]["local_preferido"] = NOMBRE
    borrado = {"archivos": [], "ollama": []}
    if "rapido" in provs and provs["rapido"].get("activado") is not False:
        provs["rapido"]["activado"] = False  # el 4B ya no se usa: el grande contesta y el 9B queda de respaldo
        try:
            async with httpx.AsyncClient(timeout=60) as c:
                r = await c.request("DELETE", "http://127.0.0.1:11434/api/delete",
                                    json={"model": provs["rapido"]["modelo"]})
                if r.status_code < 300:
                    borrado["ollama"].append(provs["rapido"]["modelo"])
        except Exception as e:
            log.warning("[moe] no pude borrar %s de Ollama: %s", provs["rapido"]["modelo"], e)
    cfg.guardar()
    for otra, info in MODELOS.items():  # los modelos grandes que no ganaron: fuera del disco
        if otra == clave:
            continue
        for f in (base() / info["archivo"], base() / (info["archivo"] + ".ok"), base() / (info["archivo"] + ".part")):
            if f.exists():
                f.unlink()
                borrado["archivos"].append(f.name)
    estado["definitivo"] = {"clave": clave, **el, "borrado": borrado}
    _guardar_estado()
    await iniciar(asist)
    return estado["definitivo"]


async def _liberar(asist):
    """Antes de cargar el modelo grande: cierra la pestana del navegador de Halo si nadie la usa hace 2 minutos
    (cada pestana abierta ocupa cientos de MB)."""
    with contextlib.suppress(Exception):
        nav = getattr(getattr(asist, "herramientas", None), "navegador", None)
        pag = getattr(nav, "pagina", None)
        if pag is not None and not pag.is_closed() and time.time() - float(getattr(nav, "usada", 0)) > 120 \
                and not getattr(nav, "pendiente", None):
            await pag.close()
            log.info("[moe] cerre la pestana del navegador de Halo que no se usaba (libera RAM)")


def _espera_volver(apagones: int) -> int:
    """10 min la primera vez; si vuelve a quedarse sin RAM, 6 horas, y despues un dia: cada vez que se prende pasa
    varios minutos cargando 13 GB y en ese rato la voz y las llamadas se entrecortaban."""
    return (600, 6 * 3600)[apagones - 1] if 1 <= apagones <= 2 else 24 * 3600


async def vigilar(asist):
    """Cada 30 s: si el modelo grande se cayo, lo levanta; si la RAM se queda sin espacio, lo apaga y contesta el
    9B (Ollama) hasta que haya RAM de sobra otra vez. Asi la PC nunca se traba por el modelo."""
    await asyncio.sleep(20)
    bajas, altas, respaldo_desde = 0, 0, None
    apagones, encendido_desde = 0, time.monotonic()  # para no prender y apagar sin parar
    por_llamada = False  # apagado porque le hablabas a Halo: vuelve 10 min despues, no en horas
    while True:
        try:
            # mientras hablas con Halo (o hace menos de 10 min) no se prende: cargarlo se come la RAM y la PC
            # solo cuenta HABLAR (llamada o voz), no escribir en el chat: la voz y Whisper son los que necesitan RAM
            from .preparar_llamada import ESTADO as _PREP
            from .preparar_llamada import en_llamada
            hablando = en_llamada(asist)
            if _PREP.get("fase") == "volviendo":  # al colgar lo carga preparar_llamada: aqui no se toca
                await asyncio.sleep(10)
                continue
            if definitivo(asist.cfg):
                libre = ram()["libre_gb"]
                if respaldo_desde is None:
                    if corriendo() and hablando:
                        # en una llamada la tarjeta de video (8 GB) es para tu voz y Whisper: con el modelo grande
                        # tambien ahi no caben los tres y la voz salia entrecortada. Vuelve 10 min despues.
                        log.info("[moe] estas hablando con Halo: la tarjeta queda para tu voz y Whisper "
                                 "(RAM libre %.1f GB)", libre)
                        await asyncio.to_thread(parar)
                        await _vaciar_ollama()
                        respaldo_desde, altas, por_llamada = time.monotonic(), 0, True
                    elif not corriendo() and not hablando and libre >= RAM_PARA_VOLVER_GB:
                        await _liberar(asist)
                        await iniciar(asist)
                    elif corriendo() and libre < RAM_MINIMA_GB and not (disponible() and asentado()):
                        bajas = 0  # cargando o recien cargado: la RAM baja un momento (no es que falte)
                    elif corriendo() and libre < RAM_MINIMA_GB:
                        bajas += 1
                        if bajas >= 3:
                            # si se vuelve a quedar sin RAM al poco de volver, espera el doble antes de reintentar
                            apagones = apagones + 1 if time.monotonic() - encendido_desde < 6 * 3600 else 1
                            log.warning("[moe] RAM libre %.1f GB: apago el modelo grande y contesta el 9B "
                                        "(reintento en %d min)", libre, _espera_volver(apagones) // 60)
                            await asyncio.to_thread(parar)
                            respaldo_desde, altas = time.monotonic(), 0
                    else:
                        bajas = 0
                elif corriendo():  # alguien ya lo volvio a cargar (al colgar una llamada): deja de esperar
                    respaldo_desde, bajas, encendido_desde, por_llamada = None, 0, time.monotonic(), False
                else:
                    altas = altas + 1 if libre >= RAM_PARA_VOLVER_GB else 0
                    espera = 0 if por_llamada else _espera_volver(apagones)
                    if altas >= 18 and not hablando and time.monotonic() - respaldo_desde > espera:
                        log.info("[moe] RAM de sobra otra vez (%.1f GB): vuelve el modelo grande", libre)
                        await _liberar(asist)
                        if await iniciar(asist):
                            respaldo_desde, bajas, encendido_desde, por_llamada = None, 0, time.monotonic(), False
        except Exception as e:
            log.warning("[moe] vigilante: %s", e)
        await asyncio.sleep(10)


def limpiar_al_arrancar(cfg):
    """Si el cerebro se reinicio a mitad de una prueba, no queda nada a medias en la configuracion."""
    with __import__("contextlib").suppress(Exception):
        matar_sueltos()  # el motor del cerebro anterior no se queda ocupando RAM y tarjeta
    if NOMBRE in cfg.datos["proveedores"] and not cfg.datos["proveedores"][NOMBRE].get("definitivo"):
        cfg.datos["proveedores"].pop(NOMBRE, None)
        if cfg.datos["modelo"].get("local_preferido") == NOMBRE:
            cfg.datos["modelo"]["local_preferido"] = "local"
        cfg.guardar()
    try:
        estado.update(json.loads((base() / "estado.json").read_text("utf-8")))
        orig = estado.get("contexto_original")
        if orig and int(cfg.datos["proveedores"].get("local", {}).get("contexto", orig)) != int(orig):
            cfg.datos["proveedores"]["local"]["contexto"] = int(orig)  # una prueba cortada no deja el 16K puesto
            cfg.guardar()
        if estado.get("fase") not in ("listo", "error", "nada"):
            estado["fase"], estado["detalle"] = "interrumpida", "el cerebro se reinicio a mitad de la prueba"
    except (OSError, ValueError):
        pass

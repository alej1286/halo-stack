"""Uso de la PC para Ajustes > Uso de la PC: RAM, procesador (CPU) y tarjeta de video (GPU), con cuanto usa cada
parte de Halo, que procesos son, que modelos estan cargados y cuanto usa el resto.

- RAM y CPU: psutil (por proceso; el CPU se mide en una ventana de ~0,6 s).
- GPU: nvidia-smi (uso, temperatura, consumo) y, en Windows, el contador "GPU Process Memory" que si dice la memoria
  de video de cada proceso (nvidia-smi no la da por programa en Windows).
- Modelos: llama-server (su orden dice modelo, contexto y cuantas capas de expertos van en la CPU), Ollama (/api/ps
  dice cada modelo y cuanto tiene en la tarjeta) y la voz de este proceso (torch, si esta cargada)."""

from __future__ import annotations

import atexit
import contextlib
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

GB = 2**30
MB = 2**20
NAVEGADORES = ("chrome", "opera", "msedge", "thorium", "chromium")


def _que_es(nombre: str, cmd: str, carpeta: str) -> tuple[str, bool]:
    """(parte, es_de_halo) de un proceso."""
    n, c = nombre.lower(), cmd.lower()
    if n.startswith("dwm"):
        return "Windows (pantalla)", False
    if n.startswith("llama-server"):
        return "Modelo grande (Gemma)", True
    if n.startswith("ollama"):
        return "Modelo local (Ollama)", True
    if "python" in n and "cerebro" in c and "servir" in c:
        return "Cerebro de Halo", True
    de_halo = "halostack" in c or bool(carpeta and carpeta in c)
    if de_halo and any(x in n for x in NAVEGADORES):
        return "Navegador de Halo (WhatsApp, Discord)", True
    if de_halo and "python" in n:
        return "Voz y otros procesos de Halo", True
    return nombre.removesuffix(".exe"), False


def heredar(procesos: dict[int, tuple[str, bool]], padres: dict[int, int]) -> None:
    """Las pestañas del navegador de Halo (y los ayudantes de su Python) no dicen en su orden que son de Halo, pero
    su proceso padre si: heredan la parte del padre (hasta 5 niveles)."""
    for pid, (parte, halo) in list(procesos.items()):
        if halo:
            continue
        p = padres.get(pid)
        for _ in range(5):
            if p is None or p not in procesos:
                break
            if procesos[p][1] and procesos[p][0] != "Cerebro de Halo":
                procesos[pid] = procesos[p]
                break
            if procesos[p][0] == "Cerebro de Halo" and "python" in parte.lower():
                procesos[pid] = ("Voz y otros procesos de Halo", True)
                break
            p = padres.get(p)


def _correr(*args: str, espera: float = 8) -> str:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=espera,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
        return r.stdout if r.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def _vram_por_proceso() -> dict[int, float]:
    """MB de memoria de video dedicada de cada proceso (contador de Windows). Vacio fuera de Windows."""
    if sys.platform != "win32":
        return {}
    # la clase de WMI no cambia de nombre con el idioma de Windows (el contador "GPU Process Memory" si)
    t = _correr("powershell", "-NoProfile", "-Command",
                "Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory "
                "-ErrorAction SilentlyContinue | ForEach-Object { $_.Name + '=' + $_.DedicatedUsage }", espera=12)
    if not t.strip():
        t = _correr("powershell", "-NoProfile", "-Command",
                    "(Get-Counter '\\GPU Process Memory(*)\\Dedicated Usage' -ErrorAction SilentlyContinue)"
                    ".CounterSamples | ForEach-Object { $_.InstanceName + '=' + $_.CookedValue }", espera=12)
    out: dict[int, float] = {}
    for ln in t.splitlines():
        m = re.search(r"pid_(\d+)_.*=([\d.]+)", ln)
        if m:
            out[int(m.group(1))] = out.get(int(m.group(1)), 0) + float(m.group(2)) / MB
    return out


def _ollama() -> list[dict]:
    """Modelos que Ollama tiene cargados ahora, con cuanto ocupan en la tarjeta y en la RAM."""
    with contextlib.suppress(Exception):
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as r:
            d = json.loads(r.read())
        out = []
        for m in d.get("models", []):
            total, vram = m.get("size", 0), m.get("size_vram", 0)
            out.append({"nombre": m.get("name", "?"), "parte": "Modelo local (Ollama)",
                        "vram_gb": round(vram / GB, 2), "ram_gb": round(max(total - vram, 0) / GB, 2),
                        "detalle": f"{m.get('details', {}).get('parameter_size', '')} "
                                   f"{m.get('details', {}).get('quantization_level', '')}".strip()})
        return out
    return []


def _gemma(cmd: str) -> dict:
    """Lo que dice la orden de llama-server: modelo, contexto y capas de expertos en la CPU."""
    def arg(*n):
        m = re.search(rf"(?:{'|'.join(map(re.escape, n))})\s+(\S+)", cmd)
        return m.group(1) if m else ""
    modelo = Path(arg("-m", "--model").strip('"')).name or "?"
    partes = [f"contexto {arg('-c', '--ctx-size')}" if arg("-c", "--ctx-size") else "",
              f"{arg('--n-cpu-moe')} capas de expertos en la CPU" if arg("--n-cpu-moe") else "",
              f"puerto {arg('--port')}" if arg("--port") else ""]
    return {"nombre": arg("--alias") or modelo, "parte": "Modelo grande (Gemma)",
            "detalle": " · ".join(p for p in [modelo] + partes if p)}


def _voz_en_este_proceso() -> dict | None:
    """La voz (Whisper/lectura) carga torch dentro del cerebro: cuanto tiene reservado en la tarjeta."""
    torch = sys.modules.get("torch")
    with contextlib.suppress(Exception):
        if torch is not None and torch.cuda.is_available():
            r = torch.cuda.memory_reserved()
            if r > 50 * MB:
                return {"nombre": "Voz (Whisper y lectura)", "parte": "Cerebro de Halo",
                        "vram_gb": round(r / GB, 2), "detalle": "cargada dentro del cerebro"}
    return None


_POOL = None


def proceso():
    """Un proceso aparte que queda abierto: la primera medicion tarda (arranca Python), las siguientes no."""
    global _POOL
    if _POOL is None:
        import concurrent.futures
        import multiprocessing
        _POOL = concurrent.futures.ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
    return _POOL


def cerrar():
    """El proceso aparte termina con Halo: sin esto quedaba suelto (o se quejaba al salir)."""
    global _POOL
    p, _POOL = _POOL, None
    if p is not None:
        with contextlib.suppress(Exception):
            p.shutdown(wait=False, cancel_futures=True)


atexit.register(cerrar)


_VRAM: dict = {"t": 0.0, "d": {}, "hilo": None}


def _vram_rapida() -> dict[int, float]:
    """La memoria de video por programa tarda 3-4 s en Windows (PowerShell): se guarda 45 s y, si ya es vieja, se
    devuelve la anterior al instante y se renueva detras (cambia despacio: un modelo cargado o no)."""
    import threading

    def renovar():
        _VRAM["d"], _VRAM["t"] = _vram_por_proceso(), time.time()

    if _VRAM["t"] == 0:
        renovar()  # la primera vez no hay nada que mostrar: se espera
    elif time.time() - _VRAM["t"] > 45 and not (_VRAM["hilo"] and _VRAM["hilo"].is_alive()):
        _VRAM["hilo"] = threading.Thread(target=renovar, daemon=True)
        _VRAM["hilo"].start()
    return _VRAM["d"]


def medir(carpeta: Path | str | None = None) -> dict:
    import psutil
    from concurrent.futures import ThreadPoolExecutor

    t0 = time.time()
    # lo lento (PowerShell y nvidia-smi) corre a la vez que se recorren los programas, no despues
    _hilos = ThreadPoolExecutor(2)
    f_vram = _hilos.submit(_vram_rapida)
    f_smi = _hilos.submit(_correr, "nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,"
                          "temperature.gpu,power.draw", "--format=csv,noheader,nounits")
    carpeta_txt = str(carpeta or "").lower()
    procs: dict[int, dict] = {}
    for pr in psutil.process_iter(["pid", "ppid", "name", "memory_info", "cmdline"]):
        if pr.info["pid"] == 0 or (pr.info["name"] or "").lower() in ("system idle process", "idle"):
            continue  # el "proceso" del tiempo libre del procesador no es un programa (daba 112% de CPU)
        with contextlib.suppress(Exception):
            cmd = " ".join(pr.info["cmdline"] or [])
            procs[pr.info["pid"]] = {"p": pr, "nombre": pr.info["name"] or "?", "cmd": cmd,
                                     "ppid": pr.info["ppid"], "rss": pr.info["memory_info"].rss,
                                     "que": _que_es(pr.info["name"] or "?", cmd, carpeta_txt)}
            with contextlib.suppress(Exception):
                pr.cpu_percent(None)  # primera lectura: la buena sale despues de la pausa
    clas = {pid: x["que"] for pid, x in procs.items()}
    heredar(clas, {pid: x["ppid"] for pid, x in procs.items()})
    psutil.cpu_percent(interval=0.6)
    nucleos = psutil.cpu_count() or 1
    for pid, x in procs.items():
        x["que"] = clas[pid]
        x["cpu"] = 0.0
        with contextlib.suppress(Exception):
            x["cpu"] = x["p"].cpu_percent(None) / nucleos  # % de toda la PC (no de un nucleo)
    vram = f_vram.result()
    # el total sale de la misma medicion que cada programa (si no, Halo podia dar mas que el total)
    cpu_total = min(100.0, sum(x["cpu"] for x in procs.values()))

    # agrupar por parte
    grupos: dict[str, dict] = {}
    for pid, x in procs.items():
        parte, halo = x["que"]
        g = grupos.setdefault(parte, {"nombre": parte, "halo": halo, "rss": 0, "cpu": 0.0, "vram_mb": 0.0,
                                      "procesos": []})
        g["rss"] += x["rss"]
        g["cpu"] += x["cpu"]
        g["vram_mb"] += vram.get(pid, 0)
        g["procesos"].append({"nombre": x["nombre"].removesuffix(".exe"), "pid": pid,
                              "mb": round(x["rss"] / MB), "cpu": round(x["cpu"], 1),
                              "vram_mb": round(vram.get(pid, 0))})
    for g in grupos.values():
        g["procesos"].sort(key=lambda p: -p["mb"])
        g["n"] = len(g["procesos"])
        g["procesos"] = g["procesos"][:6]

    # modelos cargados ahora
    modelos = _ollama()
    for x in procs.values():
        if x["que"][0] == "Modelo grande (Gemma)" and x["nombre"].lower().startswith("llama-server"):
            modelos.insert(0, {**_gemma(x["cmd"]), "ram_gb": round(x["rss"] / GB, 2),
                               "vram_gb": round(sum(vram.get(p, 0) for p, y in procs.items()
                                                    if y["que"][0] == "Modelo grande (Gemma)") / 1024, 2) or None})
            break
    if (v := _voz_en_este_proceso()) is not None:
        modelos.append(v)

    v = psutil.virtual_memory()
    sw = psutil.swap_memory()
    usado = v.total - v.available

    def fila(g, gb):
        return {"nombre": g["nombre"], "gb": round(gb, 2), "halo": g["halo"], "cpu": round(g["cpu"], 1),
                "n": g["n"], "procesos": g["procesos"]}

    de_halo = sorted((g for g in grupos.values() if g["halo"]), key=lambda g: -g["rss"])
    otros = sorted((g for g in grupos.values() if not g["halo"]), key=lambda g: -g["rss"])
    partes = [fila(g, g["rss"] / GB) for g in de_halo if g["rss"] > 50 * MB]
    partes += [fila(g, g["rss"] / GB) for g in otros[:4] if g["rss"] > 200 * MB]
    resto = usado / GB - sum(p["gb"] for p in partes)
    if resto > 0:
        partes.append({"nombre": "Windows y otros programas", "gb": round(resto, 2), "halo": False,
                       "cpu": round(sum(g["cpu"] for g in otros[4:]), 1), "n": sum(g["n"] for g in otros[4:]),
                       "procesos": []})
    ram = {"total_gb": round(v.total / GB, 1), "usado_gb": round(usado / GB, 1), "libre_gb": round(v.available / GB, 1),
           "paginacion_gb": round(sw.used / GB, 1), "partes": partes}
    cpu = {"uso_pct": round(cpu_total, 1), "nucleos": nucleos,
           "halo_pct": round(sum(g["cpu"] for g in de_halo), 1),
           "partes": [{"nombre": g["nombre"], "pct": round(g["cpu"], 1), "halo": g["halo"]}
                      for g in sorted(grupos.values(), key=lambda g: -g["cpu"])[:6] if g["cpu"] >= 0.5]}
    smi = f_smi.result()
    _hilos.shutdown(wait=False)
    return {"ram": ram, "cpu": cpu, "gpu": _gpu(grupos, bool(vram), smi), "modelos": modelos,
            "medido": time.time(), "tardo_s": round(time.time() - t0, 1)}


def _gpu(grupos: dict[str, dict], hay_vram: bool, t: str | None = None) -> dict | None:
    if t is None:
        t = _correr("nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu,"
                    "power.draw", "--format=csv,noheader,nounits")
    if not t.strip():
        return None
    campos = [x.strip() for x in t.strip().splitlines()[0].split(",")]
    nombre, usado_mb, total_mb = campos[0], float(campos[1]), float(campos[2])

    def num(i):
        with contextlib.suppress(Exception):
            return float(campos[i])
        return None
    partes = []
    if hay_vram:
        for g in sorted(grupos.values(), key=lambda g: -g["vram_mb"]):
            if g["vram_mb"] >= 30:
                partes.append({"nombre": g["nombre"], "gb": round(g["vram_mb"] / 1024, 2), "halo": g["halo"],
                               "procesos": [p for p in g["procesos"] if p["vram_mb"] >= 10]})
    resto = usado_mb / 1024 - sum(p["gb"] for p in partes)
    if resto > 0.05:
        partes.append({"nombre": "Otros programas y Windows" if hay_vram else "En uso (sin dato por programa)",
                       "gb": round(resto, 2), "halo": False, "procesos": []})
    return {"nombre": nombre, "total_gb": round(total_mb / 1024, 1), "usado_gb": round(usado_mb / 1024, 1),
            "libre_gb": round((total_mb - usado_mb) / 1024, 1), "uso_pct": num(3), "temp_c": num(4),
            # algunas tarjetas de laptop informan un consumo imposible (588 W en una de 115 W): mejor no mostrarlo
            "watts": w if (w := num(5)) is not None and 0 < w < 250 else None,
            "partes": partes, "por_programa": hay_vram}

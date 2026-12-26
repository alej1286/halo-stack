"""Cuanta RAM y memoria de la tarjeta de video (GPU) hay, cuanto usa cada parte de Halo y cuanto el resto.

Para las barras de la app (Ajustes > Uso de la PC). La RAM sale de psutil; la GPU de nvidia-smi. En Windows la
tarjeta a veces no dice cuanto usa cada programa: entonces se ve el total en uso y que partes de Halo la tienen."""

from __future__ import annotations

import contextlib
import subprocess
import sys
from pathlib import Path

GB = 2**30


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
    if de_halo and any(x in n for x in ("chrome", "opera", "msedge", "thorium", "chromium")):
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


def _correr(*args: str) -> str:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=6,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
        return r.stdout if r.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def medir(carpeta: Path | str | None = None) -> dict:
    import psutil

    carpeta_txt = str(carpeta or "").lower()
    procesos: dict[int, tuple[str, bool]] = {}
    padres: dict[int, int] = {}
    rss: dict[int, int] = {}
    for pr in psutil.process_iter(["pid", "ppid", "name", "memory_info", "cmdline"]):
        with contextlib.suppress(Exception):
            cmd = " ".join(pr.info["cmdline"] or [])
            procesos[pr.info["pid"]] = _que_es(pr.info["name"] or "?", cmd, carpeta_txt)
            padres[pr.info["pid"]] = pr.info["ppid"]
            rss[pr.info["pid"]] = pr.info["memory_info"].rss
    heredar(procesos, padres)
    ram_partes: dict[str, list] = {}  # parte -> [bytes, de_halo]
    for pid, (parte, halo) in procesos.items():
        a = ram_partes.setdefault(parte, [0, halo])
        a[0] += rss.get(pid, 0)
    v = psutil.virtual_memory()
    usado = v.total - v.available
    de_halo = sorted(((k, b) for k, (b, h) in ram_partes.items() if h), key=lambda x: -x[1])
    otros = sorted(((k, b) for k, (b, h) in ram_partes.items() if not h), key=lambda x: -x[1])[:3]
    partes = [{"nombre": k, "gb": round(b / GB, 2), "halo": True} for k, b in de_halo if b > 50 * 2**20]
    partes += [{"nombre": k, "gb": round(b / GB, 2), "halo": False} for k, b in otros if b > 200 * 2**20]
    resto = usado - sum(p["gb"] for p in partes) * GB
    if resto > 0:
        partes.append({"nombre": "Windows y otros programas", "gb": round(resto / GB, 2), "halo": False})
    ram = {"total_gb": round(v.total / GB, 1), "usado_gb": round(usado / GB, 1),
           "libre_gb": round(v.available / GB, 1), "partes": partes}
    return {"ram": ram, "gpu": _gpu(procesos)}


def _gpu(procesos: dict[int, tuple[str, bool]]) -> dict | None:
    t = _correr("nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits")
    if not t.strip():
        return None
    nombre, usado, total = [x.strip() for x in t.strip().splitlines()[0].split(",")[:3]]
    usado_mb, total_mb = float(usado), float(total)
    por: dict[str, list] = {}
    sin_dato: set[str] = set()
    apps = _correr("nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits")
    for ln in apps.strip().splitlines():
        with contextlib.suppress(Exception):
            pid_s, mb_s = [x.strip() for x in ln.split(",")[:2]]
            parte, halo = procesos.get(int(pid_s), ("Otro programa", False))
            if not mb_s.replace(".", "").isdigit():
                sin_dato.add(parte)  # Windows no dice cuanto usa cada uno
                continue
            a = por.setdefault(parte, [0.0, halo])
            a[0] += float(mb_s)
    partes = [{"nombre": k, "gb": round(mb / 1024, 2), "halo": h} for k, (mb, h) in
              sorted(por.items(), key=lambda x: -x[1][0])]
    resto = usado_mb / 1024 - sum(p["gb"] for p in partes)
    if resto > 0.05:
        partes.append({"nombre": "Pantalla y otros programas" if not sin_dato else "En uso (Windows no dice por programa)",
                       "gb": round(resto, 2), "halo": False})
    return {"nombre": nombre, "total_gb": round(total_mb / 1024, 1), "usado_gb": round(usado_mb / 1024, 1),
            "libre_gb": round((total_mb - usado_mb) / 1024, 1), "partes": partes,
            "la_usan": sorted(sin_dato)}  # partes que la tienen ocupada aunque no se sepa cuanto

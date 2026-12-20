"""Instala la app de Halo en el reloj (Galaxy Watch / Wear OS) desde la PC, por Wi-Fi (depuracion inalambrica).

El reloj y la PC deben estar en la misma red Wi-Fi. En el reloj: Opciones de desarrollador > Depuracion por
Wi-Fi > Emparejar dispositivo nuevo (muestra IP:puerto de emparejar y un codigo) y, en la pantalla anterior, la
IP:puerto para conectar. La PC baja las herramientas oficiales de Android (adb, de Google) la primera vez.
"""
from __future__ import annotations

import asyncio
import io
import ipaddress
import logging
import os
import re
import zipfile
from pathlib import Path

import httpx

log = logging.getLogger("cerebro")
HERRAMIENTAS = ("https://dl.google.com/android/repository/platform-tools-latest-"
                + ("windows" if os.name == "nt" else "linux") + ".zip")
_DIR = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}):(\d{2,5})$")


def direccion(texto: str) -> str:
    """'IP:puerto' de la red de la casa (solo IP privadas)."""
    m = _DIR.match((texto or "").strip())
    if not m or not ipaddress.ip_address(m.group(1)).is_private or not 0 < int(m.group(2)) < 65536:
        raise ValueError(f"'{texto}' no es una IP:puerto de tu red (ej.: 192.168.1.50:37123)")
    return f"{m.group(1)}:{m.group(2)}"


async def adb(carpeta: Path) -> Path:
    exe = carpeta / "adb" / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
    if exe.exists():
        return exe
    log.info("[reloj] bajando las herramientas de Android (adb) de Google")
    async with httpx.AsyncClient(timeout=300, follow_redirects=True) as h:
        r = await h.get(HERRAMIENTAS)
        r.raise_for_status()
    await asyncio.to_thread(lambda: zipfile.ZipFile(io.BytesIO(r.content)).extractall(carpeta / "adb"))
    if os.name != "nt":
        exe.chmod(0o755)
    return exe


async def _correr(*args: str, espera: int = 60) -> tuple[int, str]:
    extra = {"creationflags": 0x08000000} if os.name == "nt" else {}
    p = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.STDOUT, **extra)
    try:
        salida, _ = await asyncio.wait_for(p.communicate(), espera)
    except asyncio.TimeoutError:
        p.kill()
        return 1, "no respondio a tiempo"
    return p.returncode or 0, salida.decode(errors="ignore").strip()


async def instalar(carpeta: Path, emparejar: str, codigo: str, conectar: str) -> dict:
    apk = carpeta / "app" / "HaloReloj.apk"
    if not apk.exists():
        return {"ok": False, "detalle": "La PC aun no tiene la app del reloj (llega con la proxima version)."}
    conectar = direccion(conectar)
    pasos = []
    exe = str(await adb(carpeta))
    if emparejar.strip():
        codigo = re.sub(r"\D", "", codigo or "")
        if len(codigo) != 6:
            return {"ok": False, "detalle": "El codigo de emparejamiento tiene 6 numeros."}
        c, s = await _correr(exe, "pair", direccion(emparejar), codigo)
        pasos.append(f"emparejar: {s[-200:]}")
        if c or "Successfully paired" not in s:
            return {"ok": False, "detalle": "No se pudo emparejar con el reloj: revisa el codigo (cambia cada vez) "
                                            "y que el reloj este en el mismo Wi-Fi.", "pasos": pasos}
    c, s = await _correr(exe, "connect", conectar)
    pasos.append(f"conectar: {s[-200:]}")
    if c or not ("connected" in s and "cannot" not in s and "failed" not in s):
        return {"ok": False, "detalle": "No se pudo conectar con el reloj (IP:puerto de 'Depuracion por Wi-Fi').",
                "pasos": pasos}
    c, s = await _correr(exe, "-s", conectar, "install", "-r", str(apk), espera=240)
    pasos.append(f"instalar: {s[-300:]}")
    ok = c == 0 and "Success" in s
    log.info("[reloj] instalar en el reloj: %s", "listo" if ok else s[-200:])
    return {"ok": ok, "detalle": "Listo: Halo quedo instalado en el reloj." if ok else
            "No se pudo instalar en el reloj.", "pasos": pasos}

"""Direcciones de esta PC en Tailscale y codigo QR para vincular el telefono."""
from __future__ import annotations

import io
import ipaddress
import os
import shutil
import subprocess

import psutil

TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def _nombre_magicdns() -> str | None:
    exe = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    if not os.path.exists(exe) and not shutil.which("tailscale"):
        return None
    try:
        import json

        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        nombre = json.loads(out).get("Self", {}).get("DNSName", "").rstrip(".")
        return nombre or None
    except Exception:
        return None


def direcciones(puerto: int) -> list[str]:
    """La primera es la recomendada (nombre MagicDNS, que no cambia)."""
    out = []
    nombre = _nombre_magicdns()
    if nombre:
        out.append(f"http://{nombre}:{puerto}")
    for addrs in psutil.net_if_addrs().values():
        for a in addrs:
            try:
                ip = ipaddress.ip_address(a.address.split("%")[0])
            except ValueError:
                continue
            if ip.version == 4 and ip in TAILSCALE:
                out.append(f"http://{ip}:{puerto}")
    return out


def qr_svg(datos: str) -> str:
    import segno

    buf = io.BytesIO()
    segno.make(datos, error="m").save(buf, kind="svg", scale=8, border=2)
    return buf.getvalue().decode()

"""Lo que comparten varias rutas."""
from __future__ import annotations

import asyncio
import hmac
import time
from pathlib import Path

from fastapi import HTTPException, Request

from .. import documentos


def token_de(cfg, t: str | None) -> bool:
    return bool(t) and hmac.compare_digest(t, cfg["servidor"]["token"])


# ------------------------------------------------------------------ herramientas para tu Claude Pro (MCP)
def solo_esta_pc(request: Request):
    if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(403, "solo desde esta PC")


# ------------------------------------------------------------------ boveda (datos confidenciales cifrados)
def boveda_de(estado):
    """La boveda, o un 503 claro si en esta PC no se puede cifrar."""
    if estado.boveda is None:
        raise HTTPException(503, "La bóveda no está disponible en esta PC")
    return estado.boveda


async def sesiones_de(estado) -> dict:
    """WhatsApp y Discord (los activados): caducado = piden escanear el QR otra vez (el acceso se vencio)."""
    out = {}
    for clave, nombre, srv in (("whatsapp", "WhatsApp", estado.whatsapp), ("discord", "Discord", estado.discord)):
        if srv is None or not srv.conf.get("activo"):
            continue
        try:
            e = await asyncio.wait_for(srv.estado(), 20)
        except Exception as ex:  # noqa: BLE001
            e = {"estado": "cargando", "detalle": str(ex)[:80]}
        est = e.get("estado", "")
        out[clave] = {"nombre": nombre, "estado": est,
                      # apagado (su navegador se esta abriendo) o cargando no cuentan: solo cuando pide el QR
                      "caducado": est in ("esperando_qr", "esperando_codigo")
                      or "inicio de sesion" in str(e.get("detalle", ""))}
    return out


def guardar_en(cfg, nombre: str, datos: bytes) -> Path:
    carpeta = cfg.carpeta / "adjuntos"
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"{time.strftime('%Y-%m-%d_%H%M%S')}_{documentos.nombre_seguro(Path(nombre).stem)}{Path(nombre).suffix.lower()[:8]}"
    ruta.write_bytes(datos)
    return ruta

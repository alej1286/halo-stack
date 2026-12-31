"""Documentos y archivos adjuntos."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from .. import documentos
from ..limites import MAX_SUBIDA

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    @r.get("/documentos/{nombre}")
    async def documento(nombre: str):
        """PDF y Word que creo el asistente (el chat muestra un boton para abrirlos)."""
        carpeta = estado.asistente.carpeta_documentos.resolve()
        ruta = (carpeta / nombre).resolve()
        if ruta.parent != carpeta or not ruta.is_file():
            raise HTTPException(404, "no existe")
        tipos = {".pdf": "application/pdf",
                 ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
        return FileResponse(ruta, media_type=tipos.get(ruta.suffix.lower(), "application/octet-stream"),
                            filename=ruta.name)

    @r.post("/adjuntos/subir")
    async def adjuntos_subir(request: Request, nombre: str = "archivo"):
        """La app sube cada archivo aqui (cuerpo crudo, por partes, sin base64) y luego pregunta con su id."""
        nombre = Path(nombre).name[:120] or "archivo"
        carpeta = cfg.carpeta / "adjuntos"
        carpeta.mkdir(parents=True, exist_ok=True)
        ruta = carpeta / (f"{time.strftime('%Y-%m-%d_%H%M%S')}_{documentos.nombre_seguro(Path(nombre).stem)}"
                          f"{Path(nombre).suffix.lower()[:8]}")
        tmp = ruta.with_name(ruta.name + ".subiendo")
        total = 0
        try:
            with open(tmp, "wb") as f:
                async for trozo in request.stream():
                    total += len(trozo)
                    if total > MAX_SUBIDA:
                        raise HTTPException(413, "El archivo pasa de 160 MB.")
                    f.write(trozo)
            if not total:
                raise HTTPException(400, "archivo vacio")
            tmp.replace(ruta)
        finally:
            tmp.unlink(missing_ok=True)
        log.info("[archivos] subido %s (%.1f MB)", ruta.name, total / 1048576)
        return {"id": ruta.name, "bytes": total}

    return r

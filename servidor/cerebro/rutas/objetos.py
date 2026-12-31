"""Lo que ve la camara: cosas, donde quedaron y videos para ensenarle."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ objetos que ve la camara
    @r.get("/objetos")
    async def objetos_ver():
        return {**estado.objetos.estado(), "cosas": await asyncio.to_thread(estado.objetos.lista), "videos": estado.videos.estado(),
                "revision": estado.revision.ultima()}

    @r.post("/objetos/video")
    async def objetos_video(request: Request, nombre: str = "", parte: str = ""):
        """Un video (o foto) grabado con el celular para ensenarle. Va directo al disco: puede pesar gigas."""
        import shutil as _sh
        try:
            ruta = estado.videos.ruta_para(nombre, parte)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        tmp, van = ruta.with_suffix(".sube"), 0
        try:
            if _sh.disk_usage(cfg.carpeta).free < int(request.headers.get("content-length") or 0) + 5 * 2**30:
                raise HTTPException(507, "No hay espacio en la PC para ese video")
            with tmp.open("wb") as f:
                async for trozo in request.stream():
                    van += len(trozo)
                    if van > 8 * 2**30:
                        raise HTTPException(413, "El video pasa de 8 GB: grábalo en partes")
                    await asyncio.to_thread(f.write, trozo)
            if van < 5000:
                raise HTTPException(400, "El archivo llegó vacío")
            tmp.replace(ruta)
        finally:
            tmp.unlink(missing_ok=True)
        return estado.videos.agregar(ruta, nombre)

    @r.post("/objetos/revisar")
    async def objetos_revisar(d: dict):
        """La limpieza y el chequeo de lo aprendido (guarda copia antes)."""
        return await asyncio.to_thread(estado.revision.revisar, bool(d.get("a_fondo")))

    @r.post("/objetos/{id_}")
    async def objetos_corregir(id_: int, d: dict):
        try:
            return await asyncio.to_thread(estado.objetos.corregir, id_, str(d.get("nombre") or ""))
        except ValueError as e:
            raise HTTPException(404, str(e)) from None

    @r.post("/objetos")
    async def objetos_poner(d: dict):
        return await estado.objetos.poner(d.get("activa"), d.get("recordar"))

    @r.get("/objetos/{id_}/foto")
    async def objetos_foto(id_: int):
        f = await asyncio.to_thread(estado.objetos.foto, id_)
        if f is None:
            raise HTTPException(404, "no existe")
        return FileResponse(f, media_type="image/jpeg")

    @r.delete("/objetos/{id_}")
    async def objetos_olvidar(id_: int):
        return {"olvidadas": await asyncio.to_thread(estado.objetos.olvidar, id_)}

    @r.delete("/objetos")
    async def objetos_olvidar_todo():
        return {"olvidadas": await asyncio.to_thread(estado.objetos.olvidar)}

    return r

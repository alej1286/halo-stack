"""Las apps Lua de los lentes: instalar, probar y compartir."""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response


def montar(estado) -> APIRouter:
    r = APIRouter()

    from ..apps_lentes import ErrorApp

    # ------------------------------------------------------------------ apps para los lentes
    async def _app(f, *a):
        try:
            r = f(*a)
            return await r if asyncio.iscoroutine(r) else r
        except ErrorApp as e:
            raise HTTPException(400, str(e)) from None

    @r.get("/lentes/apps")
    async def apps_lista():
        r = await asyncio.to_thread(estado.apps.lista)
        return {**r, "apps": estado.apps_de_halo() + r["apps"]}

    @r.post("/lentes/apps/importar")
    async def apps_importar(request: Request, nombre: str = "app.haloapp", ruta: str = ""):
        datos = bytearray()
        async for trozo in request.stream():
            datos += trozo
            if len(datos) > 60_000_000:
                raise HTTPException(413, "El archivo pasa de 60 MB.")
        return await _app(lambda: asyncio.to_thread(estado.apps.importar, Path(nombre).name[:120], bytes(datos),
                                                    "archivo", ruta[:300]))

    @r.post("/lentes/apps/github")
    async def apps_github(d: dict):
        return await _app(estado.apps.importar_github, str(d.get("url") or "")[:500], str(d.get("ruta") or "")[:300])

    @r.post("/lentes/apps/nueva")
    async def apps_nueva(d: dict):
        return await _app(lambda: asyncio.to_thread(estado.apps.crear, str(d.get("nombre") or "")))

    @r.post("/lentes/apps/recuperar")
    async def apps_recuperar(d: dict):
        return await _app(lambda: asyncio.to_thread(estado.apps.recuperar, str(d.get("id") or "")))

    @r.post("/lentes/apps/parar")
    async def apps_parar():
        await estado.apps.parar()
        return estado.apps.estado()

    @r.get("/lentes/apps/{id_}/codigo")
    async def apps_codigo(id_: str, archivo: str = "main.lua"):
        return {"archivo": archivo, "texto": await _app(lambda: asyncio.to_thread(estado.apps.codigo, id_, archivo))}

    @r.post("/lentes/apps/{id_}/codigo")
    async def apps_guardar(id_: str, d: dict):
        return await _app(lambda: asyncio.to_thread(estado.apps.guardar_codigo, id_, str(d.get("archivo") or "main.lua"),
                                                    str(d.get("texto") or "")))

    @r.get("/lentes/apps/{id_}/exportar")
    async def apps_exportar(id_: str):
        nombre, datos = await _app(lambda: asyncio.to_thread(estado.apps.exportar, id_))
        return Response(datos, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{nombre}"'})

    @r.post("/lentes/apps/{id_}/correr")
    async def apps_correr(id_: str):
        if id_.startswith("halo."):
            return await _app(estado.poner_app_de_halo, id_, True)
        return await _app(estado.apps.correr, id_)

    @r.post("/lentes/apps/{id_}")
    async def apps_cambiar(id_: str, d: dict):
        if id_.startswith("halo.") and "activa" in d:
            return await _app(estado.poner_app_de_halo, id_, bool(d["activa"]))
        if d.get("activa") is False and estado.apps.corriendo == id_:
            await estado.apps.parar()
        return await _app(lambda: asyncio.to_thread(estado.apps.cambiar, id_, d))

    @r.delete("/lentes/apps/{id_}")
    async def apps_quitar(id_: str):
        if estado.apps.corriendo == id_:
            await estado.apps.parar()
        return {"quitada": await _app(lambda: asyncio.to_thread(estado.apps.quitar, id_))}

    return r

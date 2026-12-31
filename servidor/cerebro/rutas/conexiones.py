"""Servicios de fuera que el usuario conecta: Tavily y Composio."""
from __future__ import annotations

import contextlib
import logging

from fastapi import APIRouter, Body, HTTPException

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()

    # ------------------------------------------------------------------ Composio (mas herramientas)
    def _composio_error(e: Exception):
        from ..composio import ErrorComposio
        if isinstance(e, ErrorComposio):
            raise HTTPException(400, str(e))
        log.info("[composio] %s", str(e)[:200])
        raise HTTPException(502, "No pude hablar con Composio ahora. Intenta en un rato.")

    # ------------------------------------------------------------------ busqueda web gratis (Tavily)
    @r.get("/web-gratis")
    async def web_gratis_estado():
        from .. import web_gratis
        clave = str(estado.cfg.datos.get("herramientas", {}).get("tavily_api_key") or "")
        return {"tavily": bool(clave), "final": clave[-4:] if len(clave) > 8 else "",
                "usados": web_gratis.tavily_usados(estado.cfg.carpeta), "tope": web_gratis.TAVILY_TOPE_MES}

    @r.put("/web-gratis/tavily")
    async def web_gratis_tavily(datos: dict = Body(...)):
        """La clave gratis de Tavily va directo a la PC y se queda solo alli. Se prueba antes de guardarla."""
        from .. import web_gratis
        clave = str(datos.get("api_key") or "").strip().strip('"').strip("'")
        if clave:
            if len(clave) < 10 or " " in clave:
                raise HTTPException(400, "Esa no parece una clave de Tavily (empieza con tvly-).")
            try:
                ok = await web_gratis.tavily_probar(estado.herramientas._http, clave)
            except Exception:  # noqa: BLE001
                raise HTTPException(502, "No pude hablar con Tavily ahora. Intenta en un rato.") from None
            if not ok:
                raise HTTPException(400, "Tavily no aceptó esa clave. Cópiala otra vez en app.tavily.com.")
            web_gratis.anotar_prueba(estado.cfg.carpeta)
        estado.cfg.datos.setdefault("herramientas", {})["tavily_api_key"] = clave
        estado.cfg.guardar()
        return await web_gratis_estado()

    @r.get("/composio")
    async def composio_estado(revisar: bool = False):
        d = estado.composio.publico()
        if revisar and estado.composio.configurado and estado.composio.apps:
            try:
                d["detalle"] = await estado.composio.estado_apps()
            except Exception as e:  # noqa: BLE001
                d["error"] = str(e)[:200]
        return d

    @r.put("/composio/clave")
    async def composio_clave(datos: dict = Body(...)):
        """La API key va directo a la PC y se queda solo alli (el telefono nunca la vuelve a ver)."""
        from ..composio import ErrorComposio
        clave = str(datos.get("api_key") or "")
        anterior = str(estado.composio.conf.get("api_key") or "")
        try:
            estado.composio.guardar_clave(clave)
            if clave:
                await estado.composio.probar()
        except Exception as e:  # noqa: BLE001
            if clave:  # no funciono: se deja la que habia
                with contextlib.suppress(ErrorComposio):
                    estado.composio.guardar_clave(anterior)
            _composio_error(e)
        return estado.composio.publico()

    @r.get("/composio/apps")
    async def composio_apps(buscar: str = "", cursor: str = ""):
        try:
            return await estado.composio.explorar(buscar, cursor)
        except Exception as e:  # noqa: BLE001
            _composio_error(e)

    @r.post("/composio/apps/{slug}")
    async def composio_agregar(slug: str):
        estado.composio.agregar(slug)
        return estado.composio.publico()

    @r.delete("/composio/apps/{slug}")
    async def composio_quitar(slug: str):
        estado.composio.quitar(slug)
        return estado.composio.publico()

    @r.post("/composio/apps/{slug}/conectar")
    async def composio_conectar(slug: str):
        try:
            return await estado.composio.conectar(slug)
        except Exception as e:  # noqa: BLE001
            _composio_error(e)

    return r

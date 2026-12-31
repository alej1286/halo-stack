"""Antes y despues de una llamada con Halo."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException

from .. import proveedores


def montar(estado) -> APIRouter:
    r = APIRouter()

    @r.post("/llamada/preparar")
    async def llamada_preparar():
        """Antes de la llamada: aparta el modelo grande de la tarjeta, prepara tu voz y el oido. La app muestra
        el avance (GET /llamada/preparacion) y la llamada empieza cuando todo esta listo."""
        from .. import preparar_llamada
        return preparar_llamada.preparar(estado)

    @r.post("/llamada/soltar")
    async def llamada_soltar():
        """Al colgar: suelta la voz y vuelve a cargar el modelo grande (la app muestra el avance)."""
        from .. import preparar_llamada
        return preparar_llamada.soltar(estado)

    @r.get("/llamada/preparacion")
    async def llamada_preparacion():
        from .. import preparar_llamada
        return preparar_llamada.estado()

    @r.post("/llamada/fin")
    async def llamada_fin(datos: dict = Body(...)):
        """El telefono colgo: se resume la llamada y se guardan los hechos que contaste."""
        try:
            desde = float(datos["desde"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "falta 'desde' (segundos epoch del inicio de la llamada)")
        hasta = float(datos["hasta"]) if datos.get("hasta") else None
        try:
            return await estado.asistente.cerrar_llamada(desde, hasta)
        except proveedores.ErrorProveedor as e:
            raise HTTPException(503, f"no pude resumir la llamada ahora: {e}")

    return r

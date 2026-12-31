"""El navegador de Halo y las notas de Google Keep."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Body, HTTPException

from ..tareas import lanzar


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ navegador de Halo
    @r.get("/navegador/estado")
    async def navegador_estado():
        n = estado.navegador
        return {"google": await n.google_conectado(), "ventana_abierta": n.sesion_en_curso,
                "ultimo_inicio": n.ultimo_inicio, "aceptar_avisos": n.aceptar_avisos,
                "siempre": sorted(n.siempre)}

    @r.put("/navegador/ajustes")
    async def navegador_ajustes(datos: dict = Body(...)):
        """Aceptar avisos legales por el usuario (lo autorizo) y los botones que dejo pulsar siempre."""
        nav = cfg.datos.setdefault("navegador", {})
        if "aceptar_avisos" in datos:
            nav["aceptar_avisos"] = bool(datos["aceptar_avisos"])
            estado.navegador.aceptar_avisos = estado.navegador_cel.aceptar_avisos = nav["aceptar_avisos"]
        if "quitar_siempre" in datos:
            nav["siempre"] = [x for x in nav.get("siempre", []) if x != str(datos["quitar_siempre"])]
            estado.navegador.siempre = estado.navegador_cel.siempre = set(nav["siempre"])
        cfg.guardar()
        await estado.avisar("config")
        return {"ok": True}

    @r.post("/navegador/iniciar-sesion")
    async def navegador_iniciar_sesion():
        """Abre en la PC una ventana del navegador de Halo en la pagina de Google: el usuario inicia sesion el mismo
        (Halo no ve la contrasena). Se cierra sola al terminar o a los 10 minutos."""
        n = estado.navegador
        if n.sesion_en_curso:
            return {"ok": True, "mensaje": "Ya hay una ventana abierta en tu PC."}
        lanzar(n.iniciar_sesion())
        return {"ok": True, "mensaje": "Se abrió una ventana en tu PC: entra ahí con tu cuenta de Google. "
                                      "Se cierra sola al terminar (o en 10 minutos)."}

    # ------------------------------------------------------------------ notas de Google Keep, ordenadas por tipo
    @r.get("/keep/notas")
    async def keep_notas():
        from .. import importar_keep
        return {"notas": await asyncio.to_thread(importar_keep.lista, estado.mem), "tipos": importar_keep.TIPOS,
                "estado": dict(importar_keep.ESTADO)}

    @r.post("/keep/revisar")
    async def keep_revisar(datos: dict = Body(default={})):
        if estado.boveda is None:
            raise HTTPException(400, "La bóveda no está disponible")
        if not await estado.navegador.google_conectado():
            raise HTTPException(400, "El navegador de Halo no tiene tu sesión de Google: iníciala en Ajustes > "
                                     "Navegador de Halo")
        return {"mensaje": estado._importar_keep(bool(datos.get("todo")))}

    return r

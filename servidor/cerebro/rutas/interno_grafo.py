"""Solo esta PC: arreglar el grafo."""
from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request

from .comun import solo_esta_pc


def montar(estado) -> APIRouter:
    r = APIRouter()

    @r.api_route("/interno/grafo/vocabulario", methods=["GET", "POST"])
    async def interno_grafo_vocabulario(request: Request, datos: dict = Body(default={})):
        """Fase 3: tipos de relacion al vocabulario cerrado y tipos de entidad nuevos. GET solo cuenta; POST con
        "aplicar": true lo hace (antes guarda una copia de la base). No borra relaciones ni entidades."""
        solo_esta_pc(request)
        aplicar = request.method == "POST" and bool(datos.get("aplicar"))
        copia = None
        if aplicar:
            with contextlib.suppress(Exception):
                respaldos = estado.mem.carpeta / "respaldos"
                respaldos.mkdir(exist_ok=True)
                copia = (await asyncio.to_thread(estado.mem.exportar, respaldos /
                         f"antes-de-vocabulario-{datetime.now():%Y%m%d-%H%M%S}.zip")).name
        rep = await asyncio.to_thread(estado.mem.grafo.migrar_vocabulario, aplicar)
        if aplicar:
            await asyncio.to_thread(estado.mem.grafo.recargar)
        return {**rep, "copia": copia}

    @r.api_route("/interno/grafo/direcciones", methods=["GET", "POST"])
    async def interno_grafo_direcciones(request: Request, datos: dict = Body(default={})):
        """GET: relaciones que la regla de direccion no dejaria pasar (solo ids, no cambia nada). POST con la lista
        que el usuario aprobo ("cambios") y "aplicar": true las arregla (antes guarda una copia de la base); sin
        "aplicar" solo dice que haria. Solo desde esta PC."""
        solo_esta_pc(request)
        from ..conocimiento import relaciones_sospechosas
        if request.method == "GET":
            def leer():
                with estado.mem._lock_lectura:
                    return relaciones_sospechosas(estado.mem.db_lectura)
            lista = await asyncio.to_thread(leer)
            return {"sospechosas": lista, "total": len(lista)}
        aplicar = bool(datos.get("aplicar"))
        copia = None
        if aplicar:
            respaldos = estado.mem.carpeta / "respaldos"
            respaldos.mkdir(exist_ok=True)
            copia = (await asyncio.to_thread(estado.mem.exportar, respaldos /
                     f"antes-de-direcciones-{datetime.now():%Y%m%d-%H%M%S}.zip")).name
        rep = await asyncio.to_thread(estado.mem.grafo.corregir_direcciones, list(datos.get("cambios") or []), aplicar)
        return {**rep, "copia": copia}

    @r.post("/interno/grafo/restaurar")
    async def interno_grafo_restaurar(request: Request, datos: dict = Body(default={})):
        """Vuelve el grafo al de un respaldo (no toca recuerdos) y anota pares que el usuario dijo que son distintos
        ("distintos": [[nombre, nombre]]). Antes guarda una copia. Solo desde esta PC."""
        solo_esta_pc(request)
        g = estado.mem.grafo
        rep = {}
        if datos.get("distintos"):
            rep["no_unir"] = await asyncio.to_thread(g.marcar_distintos, list(datos["distintos"]))
        nombre = Path(str(datos.get("respaldo") or "")).name
        if nombre:
            ruta = estado.mem.carpeta / "respaldos" / nombre
            if not nombre.endswith(".zip") or not ruta.exists():
                raise HTTPException(400, "Ese respaldo no esta en la carpeta respaldos")
            rep["copia"] = (await asyncio.to_thread(estado.mem.exportar, estado.mem.carpeta / "respaldos" /
                            f"antes-de-restaurar-grafo-{datetime.now():%Y%m%d-%H%M%S}.zip")).name
            rep |= await asyncio.to_thread(g.restaurar_grafo, ruta, float(datos.get("desde_ts") or 0))
        return rep

    @r.post("/interno/grafo/precisar")
    async def interno_grafo_precisar(request: Request, datos: dict = Body(default={})):
        """Precisa hasta N "relacionado_con" con la lista cerrada (cada una solo si el modelo copia las palabras del
        recuerdo que la dicen). Trabajo de fondo: nunca con la cuenta personal de Claude. Solo desde esta PC."""
        solo_esta_pc(request)
        from ..memoria import SIN_PERSONAL
        SIN_PERSONAL.set(True)
        n = await estado.asistente.precisar_relaciones(int(datos.get("maximo") or 30))
        tipos = await asyncio.to_thread(lambda: [f[0] for f in estado.mem.db.execute("SELECT tipo FROM relaciones")])
        return {"precisadas": n, "relacionado_con_pct": round(100 * tipos.count("relacionado_con") / max(1, len(tipos)), 1),
                "quedan_sin_revisar": len(await asyncio.to_thread(estado.mem.grafo.relaciones_genericas, 1000))}

    return r

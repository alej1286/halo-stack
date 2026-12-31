"""Quien es quien: el grafo de personas, lugares y cosas."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Body, HTTPException


def montar(estado) -> APIRouter:
    r = APIRouter()

    # ------------------------------------------------------------------ explorar el grafo (filtros, foco, caminos)
    def _g():
        return estado.mem.grafo

    @r.get("/grafo/explorar")
    async def grafo_explorar(maximo: int = 400):
        return await asyncio.to_thread(_g().explorar, max(10, min(maximo, 600)))

    @r.get("/grafo/entidad/{id_}")
    async def grafo_ficha(id_: int):
        d = await asyncio.to_thread(_g().ficha, id_)
        if d is None:
            raise HTTPException(404, "no existe")
        return d

    @r.get("/grafo/buscar")
    async def grafo_buscar(q: str = ""):
        return {"entidades": await asyncio.to_thread(_g().buscar_nombre, q)}

    @r.get("/grafo/significado")
    async def grafo_significado(q: str = ""):
        return {"entidades": await estado.mem.entidades_por_significado(q)}

    @r.get("/grafo/camino")
    async def grafo_camino(a: int, b: int):
        return {"pasos": await asyncio.to_thread(_g().camino, a, b)}

    @r.put("/grafo/entidad/{id_}")
    async def grafo_editar_entidad(id_: int, datos: dict = Body(...)):
        try:
            ok = await asyncio.to_thread(_g().editar_entidad, id_, datos.get("nombre"), datos.get("tipo"))
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        if not ok:
            raise HTTPException(400, "No se puede cambiar")
        return await asyncio.to_thread(_g().ficha, id_)

    @r.post("/grafo/unir")
    async def grafo_unir(datos: dict = Body(...)):
        try:
            queda, otras = int(datos["queda"]), [int(x) for x in datos.get("otras") or []]
        except (KeyError, TypeError, ValueError) as e:
            raise HTTPException(400, "Falta queda u otras") from e
        n = await asyncio.to_thread(_g().unir, queda, otras)
        return {"unidas": n, "ficha": await asyncio.to_thread(_g().ficha, queda)}

    @r.put("/grafo/relacion/{rid}")
    async def grafo_editar_relacion(rid: int, datos: dict = Body(...)):
        vig = datos.get("vigente")
        if vig is not None and type(vig) is not bool:
            raise HTTPException(400, "vigente debe ser verdadero o falso")
        if not await asyncio.to_thread(_g().editar_relacion, rid, datos.get("tipo"), vig, datos.get("hasta")):
            raise HTTPException(404, "no existe")
        return {"ok": True}

    @r.delete("/grafo/relacion/{rid}")
    async def grafo_borrar_relacion(rid: int):
        return {"ok": await asyncio.to_thread(_g().borrar_relacion, rid)}

    @r.get("/grafo/por-enlazar")
    async def grafo_por_enlazar():
        lista = await asyncio.to_thread(_g().por_enlazar, 30)
        for r in lista:
            r["sugerencias"] = await estado.mem.sugerencias_enlace(r["id"])
        return {"recuerdos": lista}

    @r.post("/grafo/por-enlazar/{rid}")
    async def grafo_resolver_enlace(rid: int, datos: dict = Body(...)):
        accion = datos.get("accion")
        if accion == "enlazar":
            ok = await asyncio.to_thread(_g().enlazar_a, rid, int(datos.get("entidad") or 0))
        elif accion == "nuevo":
            nombre = str(datos.get("nombre") or "").strip()
            if not nombre:
                raise HTTPException(400, "Falta el nombre")
            ok = bool(await asyncio.to_thread(_g().crear_y_enlazar, rid, nombre, str(datos.get("tipo") or "otro")))
        elif accion == "descartar":  # el usuario dice que es ruido: se borra el recuerdo (queda en la bitacora)
            ok = await asyncio.to_thread(estado.mem.borrar, rid, "descartado por el usuario (sin valor)")
        else:
            raise HTTPException(400, "accion: enlazar, nuevo o descartar")
        if not ok:
            raise HTTPException(404, "No se pudo")
        return {"ok": True}

    return r

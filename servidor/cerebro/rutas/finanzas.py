"""Los bancos por Plaid: solo lectura, nunca mueve dinero."""
from __future__ import annotations

import httpx
from fastapi import APIRouter, Body
from fastapi.responses import HTMLResponse

from ..finanzas import ErrorPlaid
from .paginas import PAGINA_PLAID


def montar(estado) -> APIRouter:
    r = APIRouter()

    # ------------------------------------------------------------------ tus bancos por Plaid (solo en esta PC)
    @r.get("/plaid", response_class=HTMLResponse)
    async def plaid_pagina():
        return HTMLResponse(PAGINA_PLAID)

    @r.get("/plaid/estado")
    async def plaid_estado():
        return estado.finanzas.estado()

    @r.post("/plaid/llaves")
    async def plaid_llaves(datos: dict = Body(...)):
        try:
            estado.finanzas.poner_llaves(datos.get("client_id", ""), datos.get("secret", ""),
                                         datos.get("entorno", "production"))
            await estado.finanzas.link_token()  # prueba que Plaid acepta las llaves
        except (ErrorPlaid, httpx.HTTPError) as e:
            return {"ok": False, "error": str(e)[:300]}
        return {"ok": True, **estado.finanzas.estado()}

    @r.post("/plaid/link_token")
    async def plaid_link_token(datos: dict = Body(default={})):
        try:
            return {"link_token": await estado.finanzas.link_token(datos.get("actualizar", ""))}
        except (ErrorPlaid, httpx.HTTPError) as e:
            return {"error": str(e)[:300]}

    @r.post("/plaid/conectar")
    async def plaid_conectar(datos: dict = Body(...)):
        try:
            return {"ok": True, **await estado.finanzas.conectar(datos["public_token"], datos.get("banco", ""))}
        except (ErrorPlaid, httpx.HTTPError, KeyError) as e:
            return {"ok": False, "error": str(e)[:300]}

    @r.post("/plaid/quitar")
    async def plaid_quitar(datos: dict = Body(...)):
        try:
            await estado.finanzas.quitar(str(datos.get("id", "")))
        except (ErrorPlaid, httpx.HTTPError) as e:
            return {"ok": False, "error": str(e)[:300]}
        return {"ok": True, **estado.finanzas.estado()}

    return r

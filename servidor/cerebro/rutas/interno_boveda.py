"""Solo esta PC: revisar la boveda sin mostrar valores."""
from __future__ import annotations

import asyncio
from datetime import datetime
from functools import partial

from fastapi import APIRouter, Body, HTTPException, Request

from .comun import boveda_de, solo_esta_pc


def montar(estado) -> APIRouter:
    r = APIRouter()
    _boveda = partial(boveda_de, estado)

    @r.post("/interno/receta-prueba")
    async def interno_receta(request: Request, datos: dict = Body(...)):
        """Probar desde la PC que una receta llena bien la pagina (sin consultar)."""
        solo_esta_pc(request)
        import json as _json

        from .. import consultas
        r = consultas.RECETAS[str(datos.get("id"))]
        valores = {"a_number": _boveda().valor(int(datos["a_number_id"])) if datos.get("a_number_id") else "",
                   "nacionalidad": str(datos.get("nacionalidad") or "")}
        js = "(async () => {" + r["llenar"].replace("VALORES", _json.dumps(valores)) + "})()"
        texto = await estado.navegador.probar_receta(r["url"], js)
        return {"texto": _boveda().tapar(texto)}

    @r.get("/interno/boveda/notas")
    async def interno_boveda_notas(request: Request):
        """Tus notas de la boveda sin ningun valor (marcadores y numeros tapados). Solo desde esta PC."""
        solo_esta_pc(request)
        return {"notas": await asyncio.to_thread(estado.boveda.notas_para_revisar)}

    @r.get("/interno/boveda/revision")
    async def interno_boveda_revision(request: Request):
        """Como esta cada dato de la boveda (titulo, forma, si cuadra), sin ningun valor. Solo desde esta PC."""
        solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        return {"datos": await asyncio.to_thread(estado.boveda.revision),
                "no_se_pueden_abrir": await asyncio.to_thread(estado.boveda.danados)}

    @r.get("/interno/boveda/revisar")
    async def interno_boveda_revisar(request: Request):
        """De cada dato de la boveda: forma, si es solo un marcador, si repite otro y cuantos textos lo usan. Nunca
        muestra un valor. Solo desde esta PC."""
        solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        datos = await asyncio.to_thread(estado.boveda.revisar_contenido)
        if request.query_params.get("contexto"):
            for x in datos:
                if x.get("forma") != "solo un marcador":
                    x["donde"] = await asyncio.to_thread(estado.boveda.donde_se_usa, x["id"])
        return {"datos": datos}

    @r.get("/interno/boveda/auditar")
    async def interno_boveda_auditar(request: Request):
        """Datos de la boveda cuyo valor no parece el dato real (nombre de un campo, relleno, sin cifras...), con
        donde se usan (con marcadores). Nunca muestra un valor. Solo desde esta PC."""
        solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        datos = await asyncio.to_thread(estado.boveda.auditar)
        for x in datos:
            x["donde"] = await asyncio.to_thread(estado.boveda.donde_se_usa, x["id"], 2)
        total = len([x for x in estado.boveda.lista() if x["categoria"] != "nota"])
        return {"revisados": total, "dudosos": datos}

    @r.get("/interno/boveda/contexto")
    async def interno_boveda_contexto(request: Request, id: int, antes: int = 1200, despues: int = 400):
        """Mas texto alrededor de un dato (con marcadores, nunca valores), para saber de quien es. Solo esta PC."""
        solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        return {"donde": await asyncio.to_thread(estado.boveda.donde_se_usa, id, 4, min(antes, 3000),
                                                 min(despues, 1500))}

    @r.post("/interno/boveda/quitar-mal-leidos")
    async def interno_boveda_quitar(request: Request, datos: dict = Body(default={})):
        """{"ids": [...]} de los que auditar() senala: salen de la boveda y su marcador dice "dato mal leido" en cada
        texto (ningun recuerdo se borra). Solo desde esta PC y con el si del usuario."""
        solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        respaldos = estado.mem.carpeta / "respaldos"
        respaldos.mkdir(exist_ok=True)
        copia = (await asyncio.to_thread(estado.mem.exportar, respaldos /
                 f"antes-de-boveda-{datetime.now():%Y%m%d-%H%M%S}.zip", False)).name  # antes de tocar nada
        r = await asyncio.to_thread(estado.boveda.quitar_mal_leidos, [int(i) for i in datos.get("ids") or []],
                                    devolver_texto=bool(datos.get("devolver_texto")))
        r["copia"] = copia
        if r["quitados"]:
            await estado.avisar("boveda")
        return r

    @r.post("/interno/boveda/no-secretos")
    async def interno_boveda_no_secretos(request: Request, datos: dict = Body(default={})):
        """Datos que con las reglas de ahora no son secretos (palabras comunes, numeros de tramites, lineas de OCR).
        Sin "ids" solo los lista; con "ids" los devuelve a sus textos y los saca de la boveda. Solo desde esta PC."""
        solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        if isinstance(datos.get("ids"), list):
            r = await asyncio.to_thread(estado.boveda.devolver, [int(i) for i in datos["ids"]])
            if r["devueltos"]:
                await estado.avisar("boveda")
            return r
        return {"falsos": await asyncio.to_thread(estado.boveda.falsos_positivos)}

    @r.post("/interno/boveda/arreglar-marcadores")
    async def interno_boveda_arreglar(request: Request, datos: dict = Body(default={})):
        """Quita de la boveda los datos que solo guardaban un marcador o repetian otro (sus marcadores pasan al dato
        real). {"aplicar": true} para hacerlo; sin eso solo dice cuantos son. Solo desde esta PC."""
        solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        r = await asyncio.to_thread(estado.boveda.arreglar_marcadores, datos.get("aplicar") is True)
        if r.get("hecho"):
            await estado.avisar("boveda")
        return r

    @r.post("/interno/boveda/descartar")
    async def interno_boveda_descartar(request: Request, datos: dict = Body(...)):
        """Saca de la boveda datos que estaban mal: {"cambios": {id: "‹B8›" o "[texto]"}}. El marcador se cambia en
        todos los textos por eso (nunca vuelve el valor en claro). Solo desde esta PC."""
        solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        cambios = {int(k): str(v) for k, v in (datos.get("cambios") or {}).items()}
        return await asyncio.to_thread(estado.boveda.descartar, cambios)

    @r.post("/interno/boveda/ordenar")
    async def interno_boveda_ordenar(request: Request):
        """Limpia lo que no era secreto, protege la biblioteca y pone nombres claros, ya (sin reiniciar)."""
        solo_esta_pc(request)
        b = estado.boveda
        return {"no_eran_secretos": await asyncio.to_thread(b.limpiar_invalidos),
                "protegidos": await b.proteger_existentes(),
                "documentos": await asyncio.to_thread(estado.asistente.proteger_biblioteca),
                "titulos": await asyncio.to_thread(b.titular)}

    return r

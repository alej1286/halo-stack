"""Datos confidenciales cifrados: se ven solo con la huella del celular."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time
from functools import partial

from fastapi import APIRouter, Body, HTTPException

from .comun import boveda_de

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    _boveda = partial(boveda_de, estado)

    @r.get("/boveda")
    async def boveda_lista():
        from .. import importar_keep
        b = estado.boveda
        return {"disponible": b is not None, "datos": b.lista() if b else [],
                "keep": dict(importar_keep.ESTADO), **(b.estado() if b else {})}

    pedidos: dict[str, dict] = {}  # la web pide ver un dato; el celular lo aprueba con tu huella

    def _pedidos_vigentes():
        ahora = time.time()
        for k in [k for k, p in pedidos.items() if p["vence"] < ahora]:
            pedidos.pop(k, None)
        return pedidos

    @r.post("/boveda/reto")
    async def boveda_reto():
        """Para mostrar un dato: el celular firma este reto con la llave que solo se abre con tu huella."""
        return {"reto": _boveda().reto()}

    @r.get("/boveda/{id_}/valor")
    async def boveda_valor_sin_huella(id_: int):
        raise HTTPException(403, "Para ver un dato secreto hace falta tu huella en el celular")

    @r.post("/boveda/{id_}/valor")
    async def boveda_valor(id_: int, datos: dict = Body(...)):
        """Solo con la prueba de tu huella (el celular firma el reto). Nunca va a un modelo."""
        b = _boveda()
        if not b.comprobar(str(datos.get("reto") or ""), str(datos.get("firma") or "")):
            raise HTTPException(403, "La huella no se pudo comprobar; vuelve a intentarlo")
        v = b.valor(id_)
        if v is None:
            raise HTTPException(404, "No existe")
        log.info("[boveda] se mostro el dato %d en el celular (con huella)", id_)
        return {"valor": v}

    @r.post("/boveda/{id_}/pedir")
    async def boveda_pedir(id_: int):
        """La web (sin huella) pide ver un dato: tu celular te avisa y lo apruebas con la huella."""
        b = _boveda()
        dato = next((x for x in b.lista() if x["id"] == id_), None)
        if dato is None:
            raise HTTPException(404, "No existe")
        pid = secrets.token_urlsafe(12)
        _pedidos_vigentes()[pid] = {"id": pid, "dato": id_, "titulo": dato["titulo"], "reto": b.reto(),
                                    "estado": "esperando", "vence": time.time() + 120}
        await estado.avisar("boveda")
        with contextlib.suppress(Exception):
            await estado.proactivo.avisar(f"La versión web pide ver «{dato['titulo']}». Abre Halo > Memoria > "
                                          "Bóveda y apruébalo con tu huella (vence en 2 minutos).", "🔐 Bóveda")
        return {"pedido": pid}

    @r.get("/boveda/pedidos")
    async def boveda_pedidos():
        return {"pedidos": [{k: p[k] for k in ("id", "titulo", "reto", "vence")}
                            for p in _pedidos_vigentes().values() if p["estado"] == "esperando"]}

    @r.post("/boveda/pedido/{pid}")
    async def boveda_pedido_responder(pid: str, datos: dict = Body(...)):
        p = _pedidos_vigentes().get(pid)
        if p is None or p["estado"] != "esperando":
            raise HTTPException(404, "El pedido ya venció")
        if not datos.get("aprobar"):
            p["estado"] = "negado"
            return {"ok": True}
        if not _boveda().comprobar(p["reto"], str(datos.get("firma") or ""), "aprobar"):
            raise HTTPException(403, "La huella no se pudo comprobar")
        p["estado"] = "aprobado"
        return {"ok": True}

    @r.get("/boveda/pedido/{pid}")
    async def boveda_pedido_ver(pid: str):
        p = _pedidos_vigentes().get(pid)
        if p is None:
            return {"estado": "vencido"}
        if p["estado"] != "aprobado":
            return {"estado": p["estado"]}
        pedidos.pop(pid, None)  # se entrega una sola vez
        log.info("[boveda] se mostro el dato %d en la web (aprobado con huella)", p["dato"])
        return {"estado": "aprobado", "valor": _boveda().valor(p["dato"])}

    @r.post("/boveda/contrasena")
    async def boveda_contrasena(datos: dict = Body(...)):
        """Tu contrasena de recuperacion: la escribes tu; no se guarda, solo envuelve la llave."""
        try:
            await asyncio.to_thread(_boveda().poner_contrasena, str(datos.get("nueva") or ""),
                                    str(datos.get("actual") or "") or None)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @r.post("/boveda/celular")
    async def boveda_celular(datos: dict = Body(...)):
        """Activar la huella: con tu contrasena el celular recibe la llave y la guarda atada a tu huella."""
        try:
            llave = await asyncio.to_thread(_boveda().llave_para_celular, str(datos.get("contrasena") or ""),
                                            str(datos.get("nombre") or "celular"))
        except PermissionError as e:
            raise HTTPException(403, str(e))
        import base64 as _b64
        return {"llave": _b64.b64encode(llave).decode()}

    @r.delete("/boveda/celular")
    async def boveda_celular_quitar():
        _boveda().olvidar_celular()
        return {"ok": True}

    @r.post("/boveda/desbloquear")
    async def boveda_desbloquear(datos: dict = Body(...)):
        """Base traida de otra PC: se abre con tu contrasena o con la llave que manda el celular (huella)."""
        import base64 as _b64
        llave = _b64.b64decode(datos["llave"]) if datos.get("llave") else None
        ok = await asyncio.to_thread(_boveda().desbloquear, llave, str(datos.get("contrasena") or "") or None)
        if not ok:
            raise HTTPException(403, "No abre: la contraseña o la llave no son de esta bóveda")
        return {"ok": True}

    @r.post("/boveda")
    async def boveda_agregar(datos: dict = Body(...)):
        valor, titulo = str(datos.get("valor") or "").strip(), str(datos.get("titulo") or "").strip()
        if not valor or not titulo:
            raise HTTPException(400, "Falta el dato o el título")
        if valor in titulo:
            raise HTTPException(400, "El título no puede llevar el dato")
        return {"id": _boveda().guardar(valor, titulo, str(datos.get("categoria") or "otro"), "usuario")}

    @r.put("/boveda/{id_}")
    async def boveda_renombrar(id_: int, datos: dict = Body(...)):
        if not _boveda().renombrar(id_, str(datos.get("titulo") or "").strip() or "Dato protegido"):
            raise HTTPException(404, "No existe")
        return {"ok": True}

    @r.delete("/boveda/{id_}")
    async def boveda_borrar(id_: int):
        if not _boveda().borrar(id_):
            raise HTTPException(404, "No existe")
        return {"ok": True}

    @r.post("/boveda/importar-keep")
    async def boveda_importar_keep():
        _boveda()
        if not await estado.navegador.google_conectado():
            raise HTTPException(409, "Primero inicia sesión de Google en el navegador de Halo (Ajustes).")
        return {"ok": True, "mensaje": estado._importar_keep()}

    return r

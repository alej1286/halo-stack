"""Copias de seguridad cifradas."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ copias de seguridad (todo, cifrado)
    @r.get("/copias")
    async def copias_ver():
        from .. import copias
        return {"ajustes": copias.ajustes(cfg), "estado": dict(copias.ESTADO), "lista": await copias.lista(estado),
                "sugeridas": copias.carpetas_sugeridas(), "google": estado.google.conectada,
                "boveda": estado.boveda.estado() if estado.boveda else None}

    @r.put("/copias/ajustes")
    async def copias_ajustes(datos: dict = Body(...)):
        c = cfg.datos.setdefault("copias", {})
        for k, tipo in (("automatica", bool), ("google_drive", bool), ("cada_horas", float), ("guardar", int),
                        ("carpeta", str)):
            if k in datos:
                c[k] = tipo(datos[k])
        c["guardar"] = max(1, min(int(c.get("guardar", 10)), 60))
        c["cada_horas"] = max(1.0, float(c.get("cada_horas", 24)))
        cfg.guardar()
        await estado.avisar("config")
        return {"ok": True}

    @r.post("/copias/probar")
    async def copias_probar():
        """Abre la copia mas nueva en una carpeta aparte y revisa que este completa (no cambia nada)."""
        from .. import copias
        return await copias.probar(estado)

    @r.post("/copias/hacer")
    async def copias_hacer():
        from .. import copias
        try:
            return await copias.hacer(estado)
        except copias.ErrorCopia as e:
            raise HTTPException(409, str(e))

    @r.post("/copias/restaurar")
    async def copias_restaurar(datos: dict = Body(...)):
        """Deja todo como en la copia. Se abre con tu contrasena o con la llave del celular (huella)."""
        import base64 as _b64

        from .. import copias
        with tempfile.TemporaryDirectory() as tmp:
            try:
                f = await copias.traer(estado, str(datos.get("nombre") or ""), str(datos.get("donde") or ""),
                                       Path(tmp) / "copia.halo")
                rep = await copias.restaurar(estado, f, str(datos.get("contrasena") or "") or None,
                                             _b64.b64decode(datos["llave"]) if datos.get("llave") else None)
            except copias.ErrorCopia as e:
                raise HTTPException(409, str(e))
        estado.asistente.despertar()
        await estado.avisar("memoria")
        return rep

    return r

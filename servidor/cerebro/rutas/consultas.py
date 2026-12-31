"""Consultas de casos (corte y USCIS) que el celular hace detras de la pantalla."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from functools import partial

from fastapi import APIRouter, Body, HTTPException

from .comun import boveda_de

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg
    _boveda = partial(boveda_de, estado)

    @r.get("/consultas")
    async def consultas_ver():
        from .. import consultas
        c = cfg.datos.get("consultas") or {}
        return {"recetas": consultas.lista(), "nacionalidad": c.get("nacionalidad", ""),
                "a_number_id": c.get("a_number_id"), "sin_huella": c.get("sin_huella", True)}

    @r.put("/consultas/ajustes")
    async def consultas_ajustes(datos: dict = Body(...)):
        c = cfg.datos.setdefault("consultas", {})
        if "nacionalidad" in datos:
            c["nacionalidad"] = str(datos["nacionalidad"]).strip().upper()[:40]
        if "sin_huella" in datos:
            c["sin_huella"] = bool(datos["sin_huella"])
        if "a_number_id" in datos:
            c["a_number_id"] = int(datos["a_number_id"]) if datos["a_number_id"] else None
        cfg.guardar()
        return {"ok": True}

    @r.post("/consultas/{rid}/datos")
    async def consultas_datos(rid: str, datos: dict = Body(...)):
        """Con tu huella (el celular firma el reto), lo que hace falta para llenar la pagina en tu celular."""
        from .. import consultas
        r = consultas.RECETAS.get(rid)
        if r is None:
            raise HTTPException(404, "No conozco esa consulta")
        b = _boveda()
        c = cfg.datos.get("consultas") or {}
        # el usuario autorizo por escrito usar sus datos en consultas: por defecto sin pedir la huella cada vez
        if not c.get("sin_huella", True) and not b.comprobar(str(datos.get("reto") or ""),
                                                             str(datos.get("firma") or ""), "consulta"):
            raise HTTPException(403, "La huella no se pudo comprobar")
        cand = consultas.candidatos_a_number(b) if "a_number" in r["datos"] else []
        elegido = next((x["valor"] for x in cand if x["id"] == c.get("a_number_id")), None)
        if elegido is None and len(cand) == 1:
            elegido = cand[0]["valor"]
        log.info("[consultas] datos de %s entregados al celular", rid)
        valores = {"a_number": elegido, "nacionalidad": c.get("nacionalidad", "")}
        if rid == "uscis":
            pasos = [{"valores": {"recibo": x["recibo"]}, "etiqueta": x["etiqueta"]}
                     for x in consultas.recibos(estado.mem, cfg)]
            if not pasos:
                raise HTTPException(409, "No encontré números de recibo de USCIS en tu memoria")
        else:
            pasos = [{"valores": valores, "etiqueta": r["nombre"]}]
        return {"url": r["url"], "llenar": r["llenar"], "consultar": r["consultar"], "pregunta": r["pregunta"],
                "listo_si": r.get("listo_si", ""), "valores": valores, "pasos": pasos,
                "candidatos": cand if (elegido is None and "a_number" in r["datos"]) else []}

    @r.post("/consultas/pregunta")
    async def consultas_pregunta_varias(datos: dict = Body(...)):
        """Resultados de varias consultas (corte y USCIS): una sola pregunta para Halo."""
        from .. import consultas
        res = [x for x in (datos.get("resultados") or []) if isinstance(x, dict) and x.get("id") in consultas.RECETAS]
        if not res:
            raise HTTPException(400, "Sin resultados")
        c = cfg.datos.setdefault("consultas", {})
        for x in res:
            c.setdefault("ultima", {})[x["id"]] = time.time()
        cfg.guardar()
        return {"pregunta": consultas.pregunta(res)}

    @r.post("/consultas/{rid}/pregunta")
    async def consultas_pregunta(rid: str, datos: dict = Body(...)):
        """El celular leyo el resultado: la pregunta para Halo con lo que importa de la pagina y como entenderlo."""
        from .. import consultas
        r = consultas.RECETAS.get(rid)
        if r is None:
            raise HTTPException(404, "No conozco esa consulta")
        c = cfg.datos.setdefault("consultas", {})
        c.setdefault("ultima", {})[rid] = time.time()
        cfg.guardar()
        return {"pregunta": r["pregunta"] + consultas.resumen_resultado(rid, str(datos.get("texto") or ""))}

    _tareas_sueltas: set = set()

    @r.get("/consultas/pendiente")
    async def consultas_pendiente():
        """El celular pregunta si toca la revision automatica (al abrir la app o cuando la PC lo pide)."""
        from .. import consultas
        if not consultas.toca(cfg, time.time()):
            return {"recetas": []}
        cfg.datos.setdefault("consultas", {})["pedida_auto"] = time.time()
        cfg.guardar()
        return {"recetas": consultas.ajustes_auto(cfg)["vigilar"]}

    @r.post("/consultas/automatica")
    async def consultas_automatica(datos: dict = Body(...)):
        """Resultados de la revision automatica: si algo cambio (o es la primera), Halo lo explica y te avisa."""
        from .. import consultas
        res = [x for x in (datos.get("resultados") or []) if isinstance(x, dict) and x.get("id") in consultas.RECETAS]
        problemas = [str(x) for x in (datos.get("problemas") or [])][:6]
        c = cfg.datos.setdefault("consultas", {})
        if res:
            c["ultima_auto"] = time.time()
        cambios, primera = consultas.comparar(cfg, res)
        cfg.guardar()
        log.info("[consultas] revision automatica: %d resultados, %d cambios, %d problemas", len(res), len(cambios),
                 len(problemas))

        async def explicar():
            try:
                await _explicar()
            except Exception as e:
                log.warning("[consultas] no pude explicar la revision: %s: %s", e.__class__.__name__, e)

        async def _explicar():
            texto = ""
            if cambios:
                pregunta = consultas.pregunta(cambios) + (
                    "\n\n(Revision automatica de hoy: es la primera, resume el estado de cada tramite.)" if primera
                    else "\n\n(Revision automatica de hoy: SOLO esto cambio desde la anterior; di que cambio.)")
                async for ev in estado.asistente.responder(pregunta, origen="automatico"):
                    if ev.get("t") == "fin":
                        texto = ev.get("texto", "")
            if problemas and not res:
                texto = "No pude hacer la revisión automática de tus casos: " + "; ".join(problemas)
            if texto:
                with contextlib.suppress(Exception):
                    await estado.proactivo.avisar(texto, "⚖️ Tus casos (revisión automática)")
        tarea = asyncio.get_running_loop().create_task(explicar())
        _tareas_sueltas.add(tarea)  # referencia fuerte: si no, la tarea se puede perder a medias
        tarea.add_done_callback(_tareas_sueltas.discard)
        return {"ok": True, "cambios": len(cambios), "primera": primera}

    return r

"""Fichas de contactos, lecciones de sus errores y examenes."""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Body, HTTPException

from ..tareas import lanzar

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ fichas (datos que faltan de tus contactos)
    @r.get("/fichas")
    async def fichas_ver():
        return {"fichas": estado.fichas.lista(), "auto": estado.fichas.auto,
                "aplicar_solo": estado.fichas.aplicar_solo}

    @r.put("/fichas/ajustes")
    async def fichas_ajustes(datos: dict = Body(...)):
        if "auto" in datos:
            estado.fichas.poner_auto(bool(datos["auto"]))
        if "aplicar_solo" in datos:
            estado.fichas.poner_aplicar_solo(bool(datos["aplicar_solo"]))
        await estado.avisar("fichas")
        return {"auto": estado.fichas.auto, "aplicar_solo": estado.fichas.aplicar_solo}

    @r.post("/fichas/completar")
    async def fichas_completar(datos: dict = Body(default={})):
        reps = await estado.fichas.completar(str(datos.get("nombre") or ""), maximo=3)
        await estado.avisar("fichas")
        return {"resultados": reps}

    @r.post("/fichas/{id_}")
    async def fichas_decidir(id_: int, datos: dict = Body(...)):
        decision = str(datos.get("decision") or "")
        if decision in ("contacto", "rechazar"):
            try:
                texto = await (estado.fichas.aplicar(id_) if decision == "contacto" else estado.fichas.quitar(id_))
            except Exception as e:
                raise HTTPException(400, str(e)[:300]) from e
            await estado.avisar("fichas")
            return {"ok": texto.startswith(("Listo", "Quitado")), "texto": texto}
        if not estado.fichas.decidir(id_, decision):
            raise HTTPException(404, "no existe")
        await estado.avisar("fichas")
        return {"ok": True}

    # ------------------------------------------------------------------ lecciones (aprende de sus errores)
    @r.get("/lecciones")
    async def lecciones_ver():
        return {"lecciones": estado.lecciones.lista(),
                "revisar": bool(cfg.datos.get("asistente", {}).get("revisar_respuestas", True))}

    @r.put("/lecciones/ajustes")
    async def lecciones_ajustes(datos: dict = Body(...)):
        if "revisar" in datos:  # repensar cada respuesta con datos antes de entregarla
            cfg.datos.setdefault("asistente", {})["revisar_respuestas"] = bool(datos["revisar"])
            cfg.guardar()
        return {"revisar": bool(cfg.datos.get("asistente", {}).get("revisar_respuestas", True))}

    @r.post("/lecciones")
    async def lecciones_agregar(datos: dict = Body(...)):
        rid = estado.lecciones.agregar(str(datos.get("regla") or ""), "la escribiste tu", "usuario")
        if rid is None:
            raise HTTPException(400, "Muy corta o ya existe una igual")
        return {"id": rid}

    @r.put("/lecciones/{id_}")
    async def lecciones_editar(id_: int, datos: dict = Body(...)):
        if not estado.lecciones.editar(id_, str(datos.get("regla") or "")):
            raise HTTPException(404, "No existe")
        return {"ok": True}

    @r.delete("/lecciones/{id_}")
    async def lecciones_borrar(id_: int):
        if not estado.lecciones.borrar(id_):
            raise HTTPException(404, "No existe")
        return {"ok": True}

    _EXAMEN = {"corriendo": False, "error": ""}

    @r.get("/examen")
    async def ver_examen():
        from .. import examen
        hist = examen.historial(cfg.carpeta)
        return {"preguntas": len(examen.cargar(cfg.carpeta)), "ultimo": hist[-1] if hist else None,
                "notas": [h.get("pct") for h in hist[-14:]], **_EXAMEN}

    @r.get("/examen/busqueda")
    async def ver_examen_busqueda():
        """El examen del buscador: cuantas preguntas hay, la ultima nota y las de los ultimos dias."""
        from .. import examen_busqueda as eb
        hist = eb.historial(cfg.carpeta)
        return {"preguntas": len(eb.cargar(cfg.carpeta)), "ultimo": hist[-1] if hist else None,
                "notas": [h.get("pct") for h in hist[-14:]], "corriendo": bool(_EXAMEN.get("busqueda"))}

    @r.post("/examen/busqueda/tomar")
    async def tomar_examen_busqueda():
        """Hace el examen del buscador ahora con las preguntas que ya hay (las nuevas se arman de madrugada)."""
        from .. import examen_busqueda as eb
        if _EXAMEN.get("busqueda"):
            return {"ok": True, "ya_corria": True}
        _EXAMEN["busqueda"] = True

        async def correr():
            try:
                # a mano solo limpia las preguntas de datos borrados: las nuevas se arman de madrugada (sin
                # gastar de dia el cupo gratis que necesitas para tus preguntas)
                await eb.generar(estado.mem, None, cfg.carpeta, cuantas=0)
                await eb.tomar(estado.mem, cfg.carpeta)
            finally:
                _EXAMEN["busqueda"] = False
        estado._tarea_examen_busqueda = asyncio.create_task(correr())
        return {"ok": True}

    @r.post("/examen/tomar")
    async def tomar_examen():
        """Hace el examen ahora (de fondo: tarda unos minutos) con las preguntas que hay; las nuevas, de madrugada."""
        from .. import examen
        if _EXAMEN["corriendo"]:
            return {"ok": True, "ya_corria": True}

        async def correr():
            _EXAMEN.update(corriendo=True, error="")
            try:
                # quita las preguntas mal hechas o de datos borrados; las que falten se arman de madrugada
                await examen.generar(estado.mem, None, cfg.carpeta, cuantas=0)
                r = await examen.tomar(estado.asistente, cfg.carpeta)
                if examen.empeoro(examen.historial(cfg.carpeta)):
                    titulo, texto = examen.aviso(r)
                    await estado.proactivo.avisar(texto, titulo)
            except Exception as e:  # noqa: BLE001
                _EXAMEN["error"] = str(e)[:200]
                log.warning("[examen] fallo: %s", e)
            finally:
                _EXAMEN["corriendo"] = False
        lanzar(correr())
        return {"ok": True}

    return r

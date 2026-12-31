"""Que se avisa y que no, y lo que el asistente revisa solo."""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import JSONResponse


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    @r.get("/avisos/criterio")
    async def avisos_criterio():
        """Lo que Halo aprendio de ti para decidir que te interrumpe (y lo que tu le pediste, si algo)."""
        t = estado.proactivo.triaje
        return {"reglas": t.reglas(), "remitentes": len(t.datos["remitentes"]),
                "aprendido": t.datos.get("actualizado", 0), "reacciones": t.datos.get("reacciones", {}),
                "en_resumen": len(t.datos["resumen"])}

    @r.post("/agente/probar")
    async def agente_probar(datos: dict = Body(default={})):
        """Como investigaria una pregunta (pasos, hechos y tiempo), sin contestarla ni guardarla (diagnostico)."""
        from .. import agente as agente_mod
        pregunta = str(datos.get("pregunta") or "").strip()
        if not pregunta:
            return JSONResponse({"error": "falta la pregunta"}, status_code=400)
        a = estado.asistente
        recuerdos, hechos = await a.mem.buscar_hibrido(pregunta, k=8)
        memoria = "\n".join([f"- {r['texto']}" for r in recuerdos] + [f"- {x}" for x in hechos[:6]])
        t0, pasos, informe = time.perf_counter(), [], ""
        async for ev in agente_mod.Agente(a).investigar(pregunta, str(datos.get("origen") or "telefono"), memoria):
            if ev["t"] == "informe":
                informe = ev["texto"]
            else:
                pasos.append(f"{ev['nombre']}: {ev.get('para', '')}")
        mejor = max((r.get("similitud", 0) for r in recuerdos), default=0)
        return {"vale": agente_mod.vale_investigar(pregunta, mejor), "pasos": pasos, "informe": informe,
                "segundos": round(time.perf_counter() - t0, 1)}

    @r.post("/avisos/probar")
    async def avisos_probar(datos: dict = Body(default={})):
        """Que decidiria con tus correos reales, sin avisar, sin marcar nada y sin bajar adjuntos (diagnostico)."""
        p, h = estado.proactivo, estado.herramientas
        fuente = str(datos.get("fuente") or "correo")
        if fuente == "discord":
            r = await p.revisar_discord(probar=True)
            return {"decisiones": r} if r is not None else JSONResponse(
                {"error": "no pude leer tus menciones de Discord"}, status_code=503)
        if fuente == "grupos":
            return {"decisiones": await p.revisar_grupos(probar=True, grupos=p.grupos_de_hoy())}
        if not h.google.conectada:
            return JSONResponse({"error": "Google no esta conectado"}, status_code=400)
        q = str(datos.get("consulta") or "in:inbox newer_than:2d")
        n = max(1, min(int(datos.get("cantidad") or 10), 30))
        r = await h.google.api("GET", f"{h.GMAIL}/messages", params={"q": q, "maxResults": n})
        sit, out = await p.situacion(), []
        for m in r.json().get("messages", []):
            try:
                out.append(await p._evaluar(m["id"], sit, probar=True) or {"id": m["id"], "error": "sin respuesta"})
            except Exception as e:
                out.append({"id": m["id"], "error": str(e)[:200]})
            await asyncio.sleep(0.3)
        return {"situacion": sit, "decisiones": out}

    @r.post("/avisos/opinion")
    async def avisos_opinion(datos: dict = Body(...)):
        try:
            hechos = estado.proactivo.triaje.opinar(str(datos.get("remitente") or ""), str(datos.get("opinion") or ""))
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
        return {"ok": bool(hechos), "aplicado": hechos}

    @r.post("/asistente/revisar")
    async def asistente_revisar():
        """Revisa el correo ya (sin esperar los 10 minutos) y devuelve los avisos nuevos."""
        if not estado.google.conectada:
            raise HTTPException(400, "Google no esta conectado")
        avisos = await estado.proactivo.revisar_correo()
        estado.proactivo._guardar()
        return {"avisos": avisos}

    @r.get("/asistente/habitos")
    async def asistente_habitos():
        from .. import habitos
        return habitos.leer(cfg.carpeta)

    @r.post("/asistente/habitos")
    async def asistente_habitos_ya():
        """Aprende tus habitos ahora (normalmente lo hace solo a las 3:30 am)."""
        from .. import habitos
        return await habitos.aprender(estado)

    @r.post("/asistente/resumen")
    async def asistente_resumen():
        await estado.proactivo.resumen_del_dia()
        return {"ok": True}

    return r

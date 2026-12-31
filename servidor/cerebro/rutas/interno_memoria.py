"""Solo esta PC: arreglar y medir la memoria."""
from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request

from .comun import solo_esta_pc


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    @r.post("/interno/memoria/dividir")
    async def interno_memoria_dividir(request: Request, datos: dict = Body(default={})):
        """Separa los recuerdos-bloque en datos sueltos (modelo local, comprobado sin modelo). aplicar=false solo
        propone. Antes de aplicar guarda una copia .zip de la memoria en respaldos/. Solo desde esta PC."""
        solo_esta_pc(request)
        from datetime import datetime as _dt

        from .. import dividir
        copia = None
        if datos.get("aplicar"):
            r = cfg.carpeta / "respaldos"
            r.mkdir(exist_ok=True)
            copia = str(await asyncio.to_thread(estado.mem.exportar,
                                                r / f"antes-de-dividir-{_dt.now():%Y%m%d-%H%M%S}.zip", fotos=False))
        rep = await dividir.dividir(estado.asistente, aplicar=bool(datos.get("aplicar")),
                                    maximo=int(datos.get("maximo") or 25), solo=datos.get("solo"))
        rep["copia"] = copia
        estado.asistente.despertar()
        return rep

    @r.post("/interno/memoria/consolidar")
    async def interno_memoria_consolidar(request: Request):
        """Une ya los recuerdos repetidos o partidos en pedazos (sin perder datos). Solo desde esta PC."""
        solo_esta_pc(request)
        from .. import consolidar
        rep = {"duplicados": await asyncio.to_thread(estado.mem.fusionar_duplicados)}
        rep.update(await consolidar.consolidar(estado.asistente, maximo=60))
        with contextlib.suppress(Exception):
            rep["grafo"] = await asyncio.to_thread(estado.mem.grafo.depurar)
        return rep

    @r.post("/interno/memoria/arreglar")
    async def interno_memoria_arreglar(request: Request, datos: dict = Body(...)):
        """Correcciones revisadas a mano: {"editar": [{id, texto}], "por_confirmar": [ids], "borrar": [ids],
        "motivo": "..."}. Al editar se conserva de donde vino el dato (no pasa a "lo dijiste tu"); cada cambio queda
        en el registro con su motivo. Borrar solo con el si del usuario. Solo desde esta PC."""
        solo_esta_pc(request)
        from .. import reglas
        m = estado.mem
        motivo = str(datos.get("motivo") or "corregido en la revision de la memoria")[:200]
        hecho = {"editados": [], "por_confirmar": [], "borrados": [], "no": []}
        for x in datos.get("editar") or []:
            with m._lock:
                f = m.db.execute("SELECT origen, confianza FROM recuerdos WHERE id=?", (int(x["id"]),)).fetchone()
            ok = f is not None and await m.editar(int(x["id"]), str(x["texto"]), origen=f["origen"], motivo=motivo,
                                                  confianza=f["confianza"])
            hecho["editados" if ok else "no"].append(int(x["id"]))
        for i in datos.get("por_confirmar") or []:
            with m._lock:
                ok = m.db.execute("UPDATE recuerdos SET confianza=?, revisado=NULL WHERE id=?",
                                  (reglas.POR_CONFIRMAR, int(i))).rowcount > 0
                if ok:
                    m._motivo(int(i), "actualizado", motivo)
            hecho["por_confirmar" if ok else "no"].append(int(i))
        for i in datos.get("borrar") or []:
            hecho["borrados" if m.borrar(int(i), motivo) else "no"].append(int(i))
        estado.asistente.despertar()
        return hecho

    @r.post("/interno/memoria/auditar")
    async def interno_memoria_auditar(request: Request, datos: dict = Body(default={})):
        """Revisa que cada recuerdo tenga de donde salir. aplicar=true guarda la fuente y la cita de cada uno y pasa
        a la cuarentena (se puede rescatar) lo que no tiene respaldo. Solo desde esta PC."""
        solo_esta_pc(request)
        from .. import auditar_memoria as am
        bov = getattr(estado, "boveda", None)
        extra = None
        if (datos or {}).get("correos", True) and estado.google.conectada:
            extra = await am.buscar_en_correos(estado.google, estado.mem, cfg.carpeta, bov)
        rep = await asyncio.to_thread(am.auditar, estado.mem, cfg.carpeta, bov, bool((datos or {}).get("aplicar")),
                                      extra)
        rep["correos_revisados"] = len(extra or {})
        if (datos or {}).get("rescatar", True):
            rep["cuarentena"] = await am.rescatar_cuarentena(estado.mem, cfg.carpeta, bov,
                                                             bool((datos or {}).get("aplicar")))
        am.guardar_reporte(cfg.carpeta, rep)
        return {k: v for k, v in rep.items() if k not in ("inventados", "sin_comprobar")} | {
            "inventados": len(rep["inventados"]), "sin_comprobar": len(rep["sin_comprobar"])}

    @r.post("/interno/vectores/probar")
    async def interno_probar_vectores(request: Request, datos: dict = Body(...)):
        """Compara modelos de vectores con tus recuerdos y preguntas de prueba ({modelos, preguntas}). Corre detras
        en otro proceso (puede tardar minutos: baja cada modelo la primera vez); el resultado sale en el GET."""
        solo_esta_pc(request)
        if getattr(estado, "_prueba_vec", None) and estado._prueba_vec.get("estado") == "corriendo":
            return estado._prueba_vec
        estado._prueba_vec = {"estado": "corriendo", "desde": time.time()}

        async def correr():
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor

            from .. import prueba_vectores
            try:
                with ProcessPoolExecutor(1, mp_context=mp.get_context("spawn")) as pool:
                    r = await asyncio.get_running_loop().run_in_executor(
                        pool, prueba_vectores.probar, str(cfg.carpeta), list(datos.get("modelos") or []),
                        list(datos.get("preguntas") or []))
                estado._prueba_vec = {"estado": "listo", **r}
            except Exception as e:  # noqa: BLE001
                estado._prueba_vec = {"estado": "error", "error": str(e)[:300]}
        estado._tarea_prueba_vec = asyncio.create_task(correr())
        return estado._prueba_vec

    @r.get("/interno/vectores/probar")
    async def interno_probar_vectores_ver(request: Request):
        solo_esta_pc(request)
        return getattr(estado, "_prueba_vec", None) or {"estado": "nada"}

    @r.post("/interno/vectores/pesos")
    async def interno_pesos_busqueda(request: Request, datos: dict = Body(...)):
        """Prueba cuanto debe pesar cada forma de buscar (significado, palabras, grafo) con preguntas de respuesta
        conocida: {preguntas: [{q, ids}], combinaciones: [{vectores, palabras, palabras_preciso, grafo}], k}."""
        solo_esta_pc(request)
        k = int(datos.get("k") or 6)
        out = []
        for w in (datos.get("combinaciones") or [{}])[:30]:
            ok, rr, puestos = 0, 0.0, []
            for p in (datos.get("preguntas") or [])[:60]:
                r, _ = await estado.mem.buscar_hibrido(p["q"], k, pesos={**estado.mem.PESOS, **w})
                pos = next((n + 1 for n, x in enumerate(r) if x["id"] in set(p["ids"])), None)
                ok += bool(pos)
                rr += 1 / pos if pos else 0
                puestos.append(pos)
            n = max(1, len(datos.get("preguntas") or []))
            out.append({"pesos": w, "acierto": round(ok / n, 2), "mrr": round(rr / n, 3), "puestos": puestos})
        return {"k": k, "resultados": sorted(out, key=lambda x: (-x["acierto"], -x["mrr"]))}

    @r.post("/interno/memoria/restaurar")
    async def interno_memoria_restaurar(request: Request, datos: dict = Body(default={})):
        """Vuelve a poner recuerdos borrados (ids) desde un respaldo de la carpeta respaldos, marcados como ya no
        vigentes. Antes guarda una copia de la base. Solo desde esta PC."""
        solo_esta_pc(request)
        nombre = Path(str(datos.get("respaldo") or "")).name
        ruta = estado.mem.carpeta / "respaldos" / nombre
        ids = [int(i) for i in datos.get("ids") or [] if str(i).isdigit()]
        if not nombre.endswith(".zip") or not ruta.exists() or not ids:
            raise HTTPException(400, "Falta un respaldo .zip de la carpeta respaldos y los ids")
        copia = (await asyncio.to_thread(estado.mem.exportar, estado.mem.carpeta / "respaldos" /
                 f"antes-de-restaurar-{datetime.now():%Y%m%d-%H%M%S}.zip")).name
        rep = await asyncio.to_thread(estado.mem.restaurar_desde_respaldo, ruta, ids,
                                      str(datos.get("motivo") or "restaurado: lo habia borrado una limpieza automatica"),
                                      bool(datos.get("como_estaban")))
        if datos.get("ocultar"):
            # lo que una union borro: su contenido sigue en el recuerdo unido; vuelve guardado pero fuera de las
            # busquedas (como cualquier repetido), no como "historia"
            rep["ocultos"] = sum(estado.mem.ocultar(i, "restaurado: su contenido esta en un recuerdo unido")
                                 for i in ids)
        return {**rep, "copia": copia}

    @r.get("/interno/cuarentena/rescatables")
    async def interno_cuarentena_rescatables(request: Request):
        """Lo de la cuarentena que con las reglas de hoy si se guardaria (solo lo que guardo su fuente). No cambia
        nada: es la lista para que el usuario decida. Solo desde esta PC."""
        solo_esta_pc(request)
        lista = await asyncio.to_thread(estado.mem.reevaluar_cuarentena)
        return {"rescatables": lista, "total": len(lista)}

    @r.post("/interno/cuarentena/rescatar")
    async def interno_cuarentena_rescatar(request: Request, datos: dict = Body(default={})):
        """Guarda las entradas elegidas (ids) con las reglas de hoy. Solo con su si. Solo desde esta PC."""
        solo_esta_pc(request)
        ids = [int(i) for i in datos.get("ids") or [] if str(i).isdigit()]
        n = await estado.mem.rescatar_cuarentena(ids)
        await estado.avisar("memoria")
        return {"guardados": n, "pedidos": len(ids)}

    @r.post("/interno/memoria/limpiar")
    async def interno_memoria_limpiar(request: Request, datos: dict = Body(default={})):
        """Revisa lo guardado con las reglas de guardar (repetidos con otras palabras, texto de programa, publicidad
        y noticias, fechas al reves, avisos como fuente, copias de notas en la boveda). Sin "aplicar" solo propone;
        con "aplicar": true lo hace (o solo los "ids" que se pasen). Solo desde esta PC."""
        solo_esta_pc(request)
        from .. import limpieza
        if isinstance(datos.get("acciones"), list):  # acciones revisadas una por una (borrar, corregir, confirmar)
            validas = [a for a in datos["acciones"] if isinstance(a, dict) and isinstance(a.get("id"), int)
                       and a.get("accion") in ("borrar", "por_confirmar", "corregir", "confirmar_fuente",
                                               "borrar_boveda")]
            hecho = await asyncio.to_thread(limpieza.aplicar, estado.mem, validas, estado.boveda)
            await estado.avisar("memoria")
            return {"hecho": hecho, "aplicadas": len(validas)}
        r = await asyncio.to_thread(limpieza.proponer, estado.mem)
        copias = await asyncio.to_thread(limpieza.copias_boveda, estado.mem, estado.boveda)
        r["acciones"] += copias
        r["copias_boveda"] = len(copias)
        if datos.get("aplicar") is True:
            ids = set(datos.get("ids") or [])
            elegidas = [a for a in r["acciones"] if not ids or a["id"] in ids]
            r["hecho"] = await asyncio.to_thread(limpieza.aplicar, estado.mem, elegidas, estado.boveda)
            await estado.avisar("memoria")
        return r

    @r.post("/interno/memoria/corregir")
    async def interno_memoria_corregir(request: Request, datos: dict = Body(...)):
        """Correcciones revisadas contra la evidencia (documentos, contactos, lo que dijo el usuario). Solo desde
        esta PC. Cada una se aplica solo si el recuerdo sigue diciendo lo que se reviso (si_empieza)."""
        solo_esta_pc(request)
        hecho = []
        for op in datos.get("cambios") or []:
            try:
                rid, empieza = int(op["id"]), str(op.get("si_empieza") or "")
            except (KeyError, TypeError, ValueError):
                continue
            with estado.mem._lock:
                f = estado.mem.db.execute("SELECT texto, origen, confianza FROM recuerdos WHERE id=?",
                                          (rid,)).fetchone()
            if not f or not f["texto"].startswith(empieza):
                hecho.append({"id": rid, "ok": False, "por": "ya no dice eso"})
                continue
            motivo = "revisado con evidencia: " + str(op.get("motivo") or "")[:200]
            if op.get("borrar"):
                ok = estado.mem.borrar(rid, motivo=motivo)
            elif op.get("texto"):
                ok = await estado.mem.editar(rid, str(op["texto"]), str(op.get("origen") or f["origen"] or "auto"),
                                             motivo, op.get("confianza") or f["confianza"])
            elif op.get("confianza") in ("confirmado", "por_confirmar"):
                with estado.mem._lock:
                    ok = estado.mem.db.execute("UPDATE recuerdos SET confianza=? WHERE id=?",
                                               (op["confianza"], rid)).rowcount > 0
                estado.mem._motivo(rid, "actualizado", motivo)
            else:
                ok = False
            hecho.append({"id": rid, "ok": bool(ok)})
        grafo = await asyncio.to_thread(estado.mem.grafo.depurar)
        estado.asistente.despertar()
        return {"cambios": hecho, "grafo": grafo}

    return r

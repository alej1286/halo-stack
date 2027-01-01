"""Solo esta PC: diagnosticos del resto del sistema."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
from datetime import datetime
from functools import partial
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request

from ..tareas import lanzar
from .comun import sesiones_de, solo_esta_pc

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg
    _sesiones = partial(sesiones_de, estado)

    @r.get("/interno/herramientas")
    async def interno_herramientas(request: Request):
        solo_esta_pc(request)
        return estado.herramientas.esquemas()

    @r.get("/interno/pc/disco")
    async def interno_pc_disco(request: Request):
        """Cuanto ocupa en disco lo que usa Halo (para encontrar lo que crece). Solo desde esta PC."""
        solo_esta_pc(request)

        def tam(p: Path) -> float:
            total = 0
            with contextlib.suppress(Exception):
                for raiz, _dirs, archivos in os.walk(p):
                    for a in archivos:
                        with contextlib.suppress(OSError):
                            total += os.path.getsize(os.path.join(raiz, a))
            return round(total / 2**30, 2)

        def medir():
            import shutil as _sh
            casa = Path.home()
            local = Path(os.environ.get("LOCALAPPDATA", casa / "AppData" / "Local"))
            sitios = {"HaloStack": cfg.carpeta, "uv (cache de paquetes)": local / "uv" / "cache",
                      "modelos de Hugging Face": casa / ".cache" / "huggingface",
                      "Ollama": casa / ".ollama", "voz_entreno": cfg.carpeta / "voz_entreno",
                      "llamacpp": cfg.carpeta / "llamacpp", "respaldos": cfg.carpeta / "respaldos"}
            out = {k: tam(Path(v)) for k, v in sitios.items()}
            with contextlib.suppress(Exception):
                pf = Path("C:/pagefile.sys")
                out["archivo de paginación"] = round(pf.stat().st_size / 2**30, 2)
            d = _sh.disk_usage(str(cfg.carpeta))
            return {"libre_gb": round(d.free / 2**30, 1), "total_gb": round(d.total / 2**30, 1), "carpetas_gb": out}
        return await asyncio.to_thread(medir)

    @r.post("/interno/uv/limpiar")
    async def interno_uv_limpiar(request: Request):
        """Limpia la cache de paquetes de uv (lo que ya no usa ningun entorno; lo que haga falta se vuelve a bajar
        solo). Solo desde esta PC y cuando el usuario lo pidio."""
        solo_esta_pc(request)
        import shutil as _sh
        uv = _sh.which("uv")
        if not uv:
            raise HTTPException(400, "no encuentro uv")
        p = await asyncio.create_subprocess_exec(
            uv, "cache", "prune", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        out, _ = await asyncio.wait_for(p.communicate(), 1800)
        return {"codigo": p.returncode, "salida": out.decode(errors="replace")[-1500:]}

    @r.post("/interno/rapidez/medir")
    async def interno_rapidez_medir(request: Request, datos: dict = Body(default={})):
        """Mide la rapidez real con preguntas de cada tipo (como desde el telefono, sin guardar nada). Es una prueba:
        con modelos de fondo, nunca con la cuenta personal de Claude (salvo "fondo": false, si el usuario lo pide).
        Solo desde esta PC."""
        solo_esta_pc(request)
        from .. import armonia
        return await armonia.medir_rapidez(estado, datos.get("preguntas"), fondo=datos.get("fondo") is not False)

    @r.post("/interno/vigia")
    async def interno_vigia(dia: bool = False, ver: bool = False):
        """Prueba del vigia sin avisar nada: cuantas lineas leyo por fuente y que hallaria ahora (?dia=1: la nota de
        lo de hoy)."""
        from .. import vigia
        lineas = await vigia.lineas_recientes(estado.proactivo)
        if ver:  # solo en esta PC: que leyo, linea por linea (para revisar que no falte nada)
            return {"lineas": lineas}
        if dia:
            return {"lineas": len(lineas), "nota": await vigia.lo_de_hoy(estado.proactivo, lineas)}
        fuentes: dict[str, int] = {}
        for x in lineas:
            k = x[1:].split("]", 1)[0].split(" ")[0]
            fuentes[k] = fuentes.get(k, 0) + 1
        return {"lineas": len(lineas), "fuentes": fuentes, "hallazgos": await vigia.pensar(estado.proactivo, lineas)}

    @r.post("/interno/seguimiento")
    async def interno_seguimiento(revisar: bool = False, desde_cero: bool = False):
        """Lo que Halo tiene en mente de tus correos. ?revisar=1: lee los correos nuevos ahora (la primera vez, 30 dias).
        ?desde_cero=1: vuelve a leer los 30 dias (lo que tenia en mente se rehace; tu memoria no se toca)."""
        from .. import seguimiento
        if desde_cero:
            await asyncio.to_thread(seguimiento.guardar, cfg.carpeta, {"asuntos": [], "vistos": []})
        rep = await seguimiento.revisar(estado.proactivo, inicio=True if desde_cero else None) if (
            revisar or desde_cero) else {}
        d = await asyncio.to_thread(seguimiento.leer, cfg.carpeta)
        return {**rep, "lineas": seguimiento.lineas(d)}

    @r.post("/interno/filtro")
    async def interno_filtro(datos: dict = Body(...)):
        """Prueba del filtro de avisos sin mandar nada: que haria con este aviso."""
        from .. import filtro_avisos as fa
        titulo, texto = str(datos.get("titulo") or ""), str(datos.get("texto") or "")
        if fa.de_sistema(titulo, texto):
            return {"avisa": False, "por_que": "es de Halo sobre si mismo"}
        dichos = fa.recientes(estado.mem)
        igual = fa.repetido(f"{titulo}: {texto}", dichos)
        if igual:
            return {"avisa": False, "por_que": "ya se dijo", "igual_a": igual[:200]}
        ok, por_que = await fa.vale_la_pena(estado, titulo, texto, dichos)
        return {"avisa": ok, "por_que": por_que}

    @r.post("/interno/sentido/tomar")
    async def interno_sentido_tomar(datos: dict = Body(default={})):
        """Examen de sentido comun (de fondo, sin tu cuenta de Claude): {"solo": ["id", ...]} para algunos casos."""
        from .. import sentido
        if sentido.ESTADO.get("corriendo"):
            return {"ya_corriendo": True, **sentido.ESTADO}
        lanzar(sentido.tomar(estado.asistente, cfg.carpeta, solo=datos.get("solo")))
        return {"empezado": True, "casos": len(sentido.cargar(cfg.carpeta))}

    @r.get("/interno/sentido")
    async def interno_sentido():
        from .. import sentido
        hist = sentido.historial(cfg.carpeta)
        return {"estado": sentido.ESTADO, "ultimo": hist[-1] if hist else None}

    @r.post("/interno/biblioteca/probar")
    async def interno_biblioteca_probar(datos: dict = Body(...)):
        """Compara, sin contestar nada, que paginas de sus documentos irian con cada pregunta: solo por palabras y
        con palabras + sentido. ?vectorizar=N hace N tandas de vectores antes (solo para probar)."""
        a = estado.asistente
        for _ in range(int(datos.get("vectorizar") or 0)):
            if not await a.vectorizar_biblioteca(8):
                break
        paginas = (getattr(a, "_biblioteca_cache", None) or (None, []))[1]
        def cabezas(t):
            return re.findall(r"(?m)^\[([^\]]{1,80})\]\s*…?(--- Pagina \d+)?", t)
        salida = []
        for q in datos.get("preguntas") or []:
            q = str(q)
            v = await a.vector_de_pregunta(q)
            kw = await asyncio.to_thread(a.buscar_en_biblioteca, q)
            fu = await asyncio.to_thread(a.buscar_en_biblioteca, q, vector=v) if v is not None else ""
            fila = {"pregunta": q, "palabras": cabezas(kw), "sentido": cabezas(fu), "car_palabras": len(kw),
                    "car_sentido": len(fu)}
            for patron in datos.get("buscar_texto") or []:
                fila.setdefault("contiene", {})[patron] = [bool(re.search(patron, kw)), bool(re.search(patron, fu))]
            salida.append(fila)
        return {"pedazos": len(paginas), "con_vector": len(a._vectores_biblioteca()),
                "ms_por_pedazo": getattr(a, "_bib_vec_ms", None), "resultados": salida}

    @r.post("/interno/grupos/utiles")
    async def interno_grupos_utiles(forzar: bool = False, prueba: bool = False, completo: bool = False,
                                    guardar: bool = False):
        """Prueba del filtro de tus grupos con lo ya leido hoy: tus temas (de la memoria) y los ideas utiles
        que salen de ellos. ?forzar=1: vuelve a sacar tus temas de la memoria. ?prueba=1: con los grupos de
        prueba_grupos.json. ?completo=1: el resumen entero; con ?guardar=1 reemplaza al de hoy. No se avisa nada."""
        from .. import grupos_utiles
        tms = await grupos_utiles.temas(estado, forzar=forzar)
        grupos = estado.proactivo.grupos_de_hoy()
        if prueba:
            grupos = json.loads((cfg.carpeta / "prueba_grupos.json").read_text(encoding="utf-8"))
        if completo:
            t0 = time.perf_counter()
            texto, ut, puntos, fallo = await estado.proactivo._armar_resumen(grupos)
            if guardar and texto and not fallo:
                d = estado.whatsapp.dia._hoy()
                d.update(resumen=texto, hora=d.get("hora") or datetime.now().strftime("%H:%M"))
                estado.whatsapp.dia._guardar(d)
                estado.proactivo.datos["grupos_resumen_ts"] = time.time()
            return {"texto": texto, "de_tus_temas": len(ut), "ideas": len(puntos), "fallo": fallo, "s": round(time.perf_counter() - t0, 1)}
        t0 = time.perf_counter()
        ut = await grupos_utiles.utiles(estado, grupos, tms)
        t1 = time.perf_counter()
        return {"temas": tms, "filtro_s": round(t1 - t0, 1), "mensajes": sum(len(g["mensajes"]) for g in grupos), "utiles": len(ut),
                "texto": grupos_utiles.formatear(await grupos_utiles.resumir(estado, ut, tms))}

    @r.get("/interno/presupuesto")
    async def interno_presupuesto():
        from .. import presupuesto
        fin = estado.finanzas
        if not fin.conectado:
            return {"conectado": False}
        with contextlib.suppress(Exception):
            await fin.actualizar(si_mas_viejo_que=3600)
        r = presupuesto.calcular(fin._cuentas(), fin._movs(),
                                 colchon=float(estado.proactivo.conf.get("colchon", 0) or 0))
        return {"texto": presupuesto.texto(r), "libre_semana": r["libre_semana"],
                "ingresos": [{k: i[k] for k in ("nombre", "cada", "monto", "proxima", "sueldo")} for i in r["ingresos"]],
                "pagos": r["pagos"], "raros": [x["texto"] for x in presupuesto.fuera_de_lo_normal(fin._movs())]}

    @r.get("/interno/automejora")
    async def interno_automejora():
        """Cuantas respuestas al instante, metricas, alias, ejemplos y pendientes de revisar hay."""
        from .. import automejora
        r = await asyncio.to_thread(automejora.estado, estado.mem)
        r["metricas_24h"] = {t: await asyncio.to_thread(automejora.resumen_24h, estado.mem, t)
                             for t in ("corta", "larga", "con_herramientas")}
        return r

    @r.post("/interno/automejora/reflexionar")
    async def interno_reflexionar():
        """La reflexion nocturna ahora (modelo local, espera RAM libre y que no haya llamada)."""
        from .. import automejora
        return await automejora.noche(estado.mem, estado.asistente, espera_max=120)

    @r.get("/interno/armonia")
    async def interno_armonia(ultimo: bool = False):
        """El chequeo general (todo lo acordado a la vez, con datos reales). ?ultimo=1: el resultado guardado."""
        from .. import armonia
        if ultimo:
            with contextlib.suppress(Exception):
                return json.loads((cfg.carpeta / "armonia.json").read_text(encoding="utf-8"))
            return {"cuando": 0, "checks": []}
        return await armonia.revisar(estado, _sesiones)

    @r.get("/interno/chequeo")
    async def interno_chequeo(request: Request):
        """El ultimo chequeo de uso (pantallas, camara, voz, WhatsApp y una pregunta)."""
        solo_esta_pc(request)
        from .. import chequeo
        return chequeo.leer(cfg.carpeta)

    @r.post("/interno/chequeo")
    async def interno_chequeo_ya(request: Request):
        """Lo corre ahora, sin avisar nada (unos minutos)."""
        solo_esta_pc(request)
        from .. import chequeo
        return await chequeo.revisar(estado, obligado=True)

    @r.post("/interno/pagos-fijos")
    async def interno_pagos_fijos(request: Request):
        """Revisa ya (sin esperar al mantenimiento de la noche) los pagos fijos de tus movimientos del banco y los
        guarda en tu memoria. Solo desde esta PC."""
        solo_esta_pc(request)
        from .. import finanzas as fz
        if not estado.finanzas.conectado:
            return {"pagos": [], "nota": "no hay bancos conectados"}
        await estado.finanzas.actualizar(si_mas_viejo_que=6 * 3600)
        return {"detectados": fz.pagos_que_se_repiten(estado.finanzas._movs()),
                "evitables": [fz.texto_cargo(c) for c in fz.cargos_evitables(estado.finanzas._movs())],
                "guardados": await fz.aprender_pagos_fijos(estado.mem, estado.finanzas)}

    @r.get("/interno/pc/memoria")
    async def interno_pc_memoria(request: Request):
        """Quien usa la RAM ahora (programas sumados por nombre) y cuanta queda. Solo desde esta PC."""
        solo_esta_pc(request)

        def medir():
            import psutil
            por: dict[str, list] = {}
            for pr in psutil.process_iter(["name", "memory_info"]):
                with contextlib.suppress(Exception):
                    n = (pr.info["name"] or "?").lower()
                    a = por.setdefault(n, [0, 0])
                    a[0] += 1
                    a[1] += pr.info["memory_info"].rss
            v = psutil.virtual_memory()
            sw = psutil.swap_memory()
            top = sorted(por.items(), key=lambda x: -x[1][1])[:20]
            # los procesos de Python por separado (cerebro, voz local, pruebas...): que hace cada uno
            pys = []
            for pr in psutil.process_iter(["name", "memory_info", "cmdline", "create_time"]):
                with contextlib.suppress(Exception):
                    if "python" in (pr.info["name"] or "").lower() and pr.info["memory_info"].rss > 150 * 2**20:
                        cmd = " ".join(Path(x).name if ("\\" in x or "/" in x) else x
                                       for x in (pr.info["cmdline"] or [])[1:6])
                        pys.append({"pid": pr.pid, "mb": round(pr.info["memory_info"].rss / 2**20),
                                    "orden": cmd[:120], "min": round((time.time() - pr.info["create_time"]) / 60)})
            return {"total_gb": round(v.total / 2**30, 1), "libre_gb": round(v.available / 2**30, 1),
                    "paginacion_usada_gb": round(sw.used / 2**30, 1),
                    "programas": [{"nombre": n, "procesos": c, "mb": round(b / 2**20)} for n, (c, b) in top],
                    "python": sorted(pys, key=lambda x: -x["mb"])}
        return await asyncio.to_thread(medir)

    @r.post("/interno/herramienta")
    async def interno_herramienta(request: Request, datos: dict = Body(...)):
        solo_esta_pc(request)
        nombre = str(datos.get("nombre", ""))
        log.info("[herramienta] claude_pro usa %s", nombre)
        return {"texto": await estado.herramientas.ejecutar(nombre, datos.get("args") or {})}

    return r

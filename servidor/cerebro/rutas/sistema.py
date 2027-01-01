"""Estado de la PC y de Halo: que hay cargado, sesiones, plazos, version y novedades."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from functools import partial
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException

from .. import mantenimiento
from ..limites import CODIGO, VERSION
from .comun import sesiones_de

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg
    _sesiones = partial(sesiones_de, estado)

    # ------------------------------------------------------------------ basico
    @r.get("/salud")
    async def salud():
        return {"ok": True, "version": VERSION}

    @r.get("/estado")
    async def estado_get():
        return {"version": VERSION, "activo_desde": estado.inicio, **cfg.publico(),
                "en_linea": len(estado.clientes), "celular_conectado": estado.telefono.conectado,
                "memoria": estado.mem.estadisticas(),
                "voz": getattr(estado.whisper, "descripcion", ""),
                "ultimo_mantenimiento": estado.mem.meta("ultimo_mantenimiento")}

    @r.get("/pc/info")
    async def pc_info():
        """Que maquina es (modelo, procesador, tarjeta de video y su memoria, RAM y ranuras, Thunderbolt/USB4):
        para recomendar mejoras con datos reales."""
        if os.name != "nt":
            return {"error": "solo en Windows"}
        ps = ("$cs=Get-CimInstance Win32_ComputerSystem;$cpu=Get-CimInstance Win32_Processor;"
              "$g=Get-CimInstance Win32_VideoController|%{$_.Name};$r=Get-CimInstance Win32_PhysicalMemory;"
              "$a=Get-CimInstance Win32_PhysicalMemoryArray;"
              "$n=(& nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>$null);"
              "$tb=(Get-PnpDevice -ErrorAction SilentlyContinue|?{$_.FriendlyName -match 'Thunderbolt|USB4'}|"
              "select -Expand FriendlyName -Unique);"
              "[pscustomobject]@{fabricante=$cs.Manufacturer;modelo=$cs.Model;familia=$cs.SystemFamily;"
              "sku=$cs.SystemSKUNumber;cpu=$cpu.Name;nucleos=$cpu.NumberOfCores;gpu=@($g);nvidia=$n;"
              "ram_gb=[math]::Round(($r|measure Capacity -Sum).Sum/1GB,1);"
              "modulos=@($r|%{\"$([math]::Round($_.Capacity/1GB))GB $($_.Speed)MHz $($_.PartNumber)\"});"
              "ranuras=($a|measure MemoryDevices -Sum).Sum;thunderbolt_usb4=@($tb)}|ConvertTo-Json -Compress")
        proc = await asyncio.create_subprocess_exec(
            "powershell", "-NoProfile", "-Command", ps, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, creationflags=0x08000000)
        out, err = await asyncio.wait_for(proc.communicate(), 60)
        try:
            return json.loads(out.decode("utf-8", "replace"))
        except ValueError:
            return {"error": (err or out).decode("utf-8", "replace")[:500]}

    @r.get("/sesiones")
    async def sesiones():
        return await _sesiones()

    # ------------------------------------------------------------------ vigilante (lo que falla, sin que lo digas)
    @r.get("/problemas")
    async def problemas_ver():
        return {"problemas": estado.vigilante.lista()}

    @r.get("/novedades")
    async def ver_novedades():
        """Lo nuevo sin ver, por seccion (para los numeritos de la app y la web; igual en los dos)."""
        from .. import novedades
        return await asyncio.to_thread(novedades.calcular, estado.mem, estado.boveda, cfg.carpeta)

    @r.post("/novedades/visto")
    async def novedades_visto(datos: dict = Body(...)):
        """{"clave": "cambios"|"boveda"|"notas"|"plazos"|"asistente"|"ajustes"|"avisos_memoria"|"avisos",
        "ids": [...]} : viste eso (todo, o solo esos ids). Los demas dispositivos se enteran al instante."""
        from .. import novedades
        clave = str(datos.get("clave") or "")
        if clave not in novedades.CLAVES + ("avisos",):
            raise HTTPException(400, "clave desconocida")
        ids = [str(x) for x in (datos.get("ids") or [])][:500]
        if clave == "plazos" and not ids:
            ids = await asyncio.to_thread(novedades.ids_plazos, estado.mem)
        await asyncio.to_thread(novedades.marcar, cfg.carpeta, clave, ids or None)
        await estado.avisar("novedades")
        return {"ok": True}

    @r.get("/sistema/version")
    async def sistema_version():
        """La version instalada y la anterior guardada (a la que se puede volver)."""
        def que_trae(carpeta_cerebro: Path) -> dict:
            """version.txt viaja con el codigo: cuando se hizo y que trae, en una frase (para saber a cual vuelves)."""
            try:
                hecha, _, que = (carpeta_cerebro / "version.txt").read_text(encoding="utf-8-sig").strip().partition("|")
                return {"hecha": hecha, "que_trae": que}
            except OSError:
                return {}

        ant = cfg.carpeta / "anterior" / "info.txt"
        anterior = None
        if ant.exists() and (cfg.carpeta / "anterior" / "cerebro-app" / "cerebro").exists():
            fecha, _, app_ver = ant.read_text(encoding="utf-8-sig").strip().partition("|")
            anterior = {"instalada": fecha, "app": app_ver,
                        **que_trae(cfg.carpeta / "anterior" / "cerebro-app" / "cerebro")}
        actual = None
        if (inst := cfg.carpeta / "instalada.txt").exists():
            fecha, _, app_ver = inst.read_text(encoding="utf-8-sig").strip().partition("|")
            actual = {"instalada": fecha, "app": app_ver, **que_trae(CODIGO)}
        return {"actual": actual,
                "anterior": anterior, "volviendo": (cfg.carpeta / "volver.pedido").exists()}

    @r.post("/sistema/volver")
    async def sistema_volver():
        """Vuelve a la version anterior del cerebro y de la web (la app del telefono no se puede bajar). Lo hace
        el vigilante con volver.ps1; el cerebro se reinicia en uno o dos minutos."""
        if not ((cfg.carpeta / "anterior" / "cerebro-app" / "cerebro").exists()):
            raise HTTPException(400, "No hay una version anterior guardada todavia.")
        (cfg.carpeta / "volver.pedido").write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
        log.warning("[sistema] pidieron volver a la version anterior")
        return {"ok": True}

    @r.post("/sistema/fallo-app")
    async def sistema_fallo_app(datos: dict):
        """Una parte de la app o de la web no se pudo dibujar: queda en el registro, que es donde se busca al corregir."""
        def corto(clave: str, n: int) -> str:
            # medio emoji (cortado en la app) no se puede escribir en el registro y se perdia la linea
            return " ".join(str(datos.get(clave) or "").split())[:n].encode("utf-8", "replace").decode("utf-8")
        log.warning("[app] fallo una pantalla (%s): %s · %s · %s", "web" if datos.get("web") is True else "celular",
                    corto("que", 300), corto("al", 120), corto("donde", 900))
        return {"ok": True}

    @r.get("/plazos")
    async def ver_plazos(dias: int = 60):
        """Plazos y citas de los proximos dias y pagos de hoy o manana, sacados de tu memoria comprobada."""
        from .. import plazos as pl
        rec = await asyncio.to_thread(pl.leer_recuerdos, estado.mem)
        return {"plazos": pl.plazos(rec, dias=max(1, min(int(dias), 365))), "pagos": pl.pagos_del_mes(rec)}

    @r.get("/pc/cargando")
    async def pc_cargando():
        """Lo que se esta cargando ahora (modelo local en la tarjeta de video, Whisper, la voz) con su progreso
        estimado y cuanto falta: la app muestra una barra. Lista vacia = nada cargando."""
        from .. import cargas
        return {"cargando": cargas.estado()}

    @r.get("/pc/recursos")
    async def pc_recursos(fresco: bool = False):
        """RAM y memoria de la tarjeta de video: total, en uso, cuanto usa cada parte de Halo y el resto (barras).
        Al abrir la tarjeta sale al instante la ultima medicion (si tiene menos de 1 minuto) y se renueva detras;
        el boton Refrescar (fresco=1) mide en ese momento."""
        from .. import recursos

        async def medir():
            # en otro proceso (que queda listo para la proxima vez): recorrer todos los procesos de Windows trababa
            # el cerebro un par de segundos
            loop = asyncio.get_running_loop()
            try:
                d = await loop.run_in_executor(recursos.proceso(), recursos.medir, str(cfg.carpeta))
            except Exception:  # noqa: BLE001  el proceso aparte se cayo: uno nuevo
                recursos.cerrar()
                d = await loop.run_in_executor(recursos.proceso(), recursos.medir, str(cfg.carpeta))
            estado._recursos = d
            return d

        ultimo = getattr(estado, "_recursos", None)
        edad = time.time() - ultimo["medido"] if ultimo else 1e9
        if fresco or edad > 60:
            d = await medir()
        else:
            d = ultimo
            if edad > 12 and not (getattr(estado, "_recursos_tarea", None) and not estado._recursos_tarea.done()):
                estado._recursos_tarea = asyncio.create_task(medir())
        d = {**d, "modelos": list(d["modelos"])}
        if (v := recursos._voz_en_este_proceso()) is not None:  # la voz vive en ESTE proceso (no en el de medir)
            d["modelos"].append(v)
        return d

    @r.post("/mantenimiento")
    async def mantenimiento_ya():
        return await mantenimiento.ejecutar(cfg, estado.mem, estado.asistente)

    @r.get("/diagnostico/embeddings")
    async def diagnostico_embeddings(completo: bool = False):
        emb = estado.emb
        out: dict = {}
        t0 = time.perf_counter()
        async with emb._lock:
            out["espera_lock_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            fe = emb._cargar_fe()
            t0 = time.perf_counter()
            for _ in range(3):
                list(fe.embed(["cuanto pago del prestamo de SoFi"]))
            out["vivo_directo_ms"] = round((time.perf_counter() - t0) * 1000 / 3, 1)
            t0 = time.perf_counter()
            for _ in range(3):
                await asyncio.to_thread(lambda: list(fe.embed(["cuanto pago del prestamo de SoFi"])))
            out["vivo_en_hilo_ms"] = round((time.perf_counter() - t0) * 1000 / 3, 1)
        t0 = time.perf_counter()
        for _ in range(3):
            await emb.vectores(["cuanto pago del prestamo de SoFi"])
        out["vectores_ms"] = round((time.perf_counter() - t0) * 1000 / 3, 1)
        t0 = time.perf_counter()
        await asyncio.to_thread(lambda: None)
        out["salto_a_hilo_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        if completo:
            async with emb._lock:
                out.update(await asyncio.to_thread(emb.medir))
        return out

    return r

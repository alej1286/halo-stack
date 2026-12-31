"""Orden de la memoria en los ratos libres: depurar, optimizar y respaldar."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import datetime

from .textos import PROMPT_DEPURAR
from .utiles import _leer_objeto

log = logging.getLogger("cerebro")


class Ordenar:
    async def _aplicar_cambios(self, d: dict, por_id: dict, fuente: str = "") -> int:
        """Aplica 'corrige' y 'borrar' del modelo, solo sobre recuerdos que se le mostraron y nunca sobre lo que el
        usuario dijo o fijo el mismo (eso solo lo cambia el). Una correccion solo puede traer lo que esta en la
        fuente o en los recuerdos que se le mostraron (si no, el modelo lo invento y no se aplica)."""
        n = 0
        respaldo = fuente + "\n" + "\n".join(str(v.get("texto", "")) for v in por_id.values())
        for c in (d.get("corrige") or [])[:20]:
            try:
                rid, nuevo = int(c.get("id")), " ".join(str(c.get("texto", "")).split())
            except (TypeError, ValueError, AttributeError):
                continue
            previo = por_id.get(rid)
            if previo and nuevo and nuevo != previo["texto"] and previo.get("origen") != "usuario" \
                    and not previo.get("fijo"):
                if await self.mem.editar(rid, nuevo, origen=previo.get("origen") or "archivo",
                                         motivo="actualizado con informacion nueva o unido con otro igual",
                                         confianza=previo.get("confianza"), fuente=respaldo):
                    log.info("[documentos] actualizado %s: %s -> %s", rid, previo["texto"][:50], nuevo[:50])
                    n += 1
        for rid in (d.get("borrar") or [])[:40]:
            with contextlib.suppress(TypeError, ValueError):
                previo = por_id.get(int(rid))
                if previo and previo.get("origen") in ("archivo", "auto", "fuente") and not previo.get("fijo"):
                    # nunca se borra solo: queda guardado como "ya no vigente" (historia), se puede volver atras
                    if self.mem.retirar(int(rid), motivo="repetido, sin valor o desmentido por algo mas nuevo"):
                        log.info("[documentos] retirado (ya no vigente) por repetido o sin valor %s: %s", rid,
                                 previo["texto"][:60])
        return n

    async def depurar_documentos(self, lote: int = 120) -> int:
        """Una pasada de limpieza sobre lo guardado de documentos: quita repetidos, plantilla e instrucciones
        genericas y une lo que habla de lo mismo. Devuelve cuantos quedan."""
        filas = [dict(r) for r in self.mem.db.execute(
            "SELECT id, texto, origen, fijo FROM recuerdos WHERE origen='archivo' ORDER BY id")]
        for i in range(0, len(filas), lote):
            await self._depurar_grupo(filas[i:i + lote])
        quedan = self.mem.db.execute("SELECT count(*) FROM recuerdos WHERE origen='archivo'").fetchone()[0]
        log.info("[documentos] depurados: de %d quedan %d", len(filas), quedan)
        return quedan

    async def _depurar_grupo(self, grupo: list[dict]):
        datos = "\n".join(f"[{f['id']}]{' [del usuario]' if f.get('origen') == 'usuario' or f.get('fijo') else ''} "
                          f"{f['texto']}" for f in grupo)
        r = await self._completar_nube(PROMPT_DEPURAR.format(datos=datos), 4000)
        await self._aplicar_cambios(_leer_objeto(r), {f["id"]: f for f in grupo})

    async def optimizar_memoria(self) -> dict:
        """La memoria se mantiene sola: lo nuevo desde la ultima vez se compara con lo que ya habia del mismo tema
        (une repetidos, actualiza lo viejo, quita lo que quedo falso o sin valor); una vez por semana, todo."""
        total = self.mem.db.execute("SELECT count(*) FROM recuerdos").fetchone()[0]
        ultimo = int(self.mem.meta("optimizado_id") or 0)
        semanal = time.time() - float(self.mem.meta("optimizado_todo") or 0) > 86400  # todo, una vez al dia
        cols = "SELECT id, texto, origen, fijo FROM recuerdos"
        if semanal:
            filas = [dict(r) for r in self.mem.db.execute(f"{cols} ORDER BY id")]
            grupos = [filas[i:i + 120] for i in range(0, len(filas), 120)]
        else:
            nuevos = [dict(r) for r in self.mem.db.execute(f"{cols} WHERE id > ? ORDER BY id", (ultimo,))]
            grupos = []
            for i in range(0, len(nuevos), 30):
                grupo = {f["id"]: f for f in nuevos[i:i + 30]}
                for f in nuevos[i:i + 30]:  # lo que ya habia del mismo tema
                    for r in await self.mem.buscar(f["texto"], k=4):
                        grupo.setdefault(r["id"], dict(r))
                grupos.append(list(grupo.values())[:150])
        for g in grupos:
            if len(g) > 1:
                with contextlib.suppress(Exception):
                    await self._depurar_grupo(g)
        with self.mem._lock:  # la bitacora guarda 6 meses
            self.mem.db.execute("DELETE FROM bitacora WHERE ts < ?", (time.time() - 180 * 86400,))
        maximo = self.mem.db.execute("SELECT max(id) FROM recuerdos").fetchone()[0] or 0
        self.mem.meta("optimizado_id", str(maximo))
        if semanal:
            self.mem.meta("optimizado_todo", str(time.time()))
        quedan = self.mem.db.execute("SELECT count(*) FROM recuerdos").fetchone()[0]
        log.info("[memoria] optimizada (%s): de %d quedan %d", "todo" if semanal else "lo nuevo", total, quedan)
        return {"antes": total, "despues": quedan}

    def respaldo_diario(self, guardar: int = 7):
        """Una copia completa de la memoria por dia (base con grafo y bitacora + documentos + fotos) en
        'respaldos'; se guardan las ultimas 7. Si algo sale mal, se puede importar la de ayer."""
        carpeta = self.cfg.carpeta / "respaldos"
        carpeta.mkdir(exist_ok=True)
        hoy = carpeta / f"auto-{datetime.now():%Y%m%d}.zip"
        if hoy.exists():
            return
        try:
            self.mem.exportar(hoy, fotos=True)
            log.info("[memoria] respaldo diario: %s (%.1f MB)", hoy.name, hoy.stat().st_size / 1048576)
        except Exception as e:
            log.warning("[memoria] respaldo diario fallo: %s", e)
            hoy.unlink(missing_ok=True)
            return
        for viejo in sorted(carpeta.glob("auto-*.zip"))[:-guardar]:
            viejo.unlink(missing_ok=True)

    def _hay_ram_para_fondo(self, minimo_gb: float = 3.0) -> bool:
        """Lo de fondo (ordenar el grafo, optimizar la memoria, auditar) carga modelos: con poca RAM libre o en una
        llamada espera, asi no tumba el modelo grande ni la salud de la PC."""
        try:
            from .. import local_moe
            from ..preparar_llamada import en_llamada
            if en_llamada(self):
                return False
            return local_moe.ram().get("libre_gb", 99) >= minimo_gb
        except Exception:  # noqa: BLE001 - sin medicion (otro sistema): no se frena nada
            return True

    async def programar_optimizacion(self, cada: float = 3600):
        """Cada hora el grafo (solo si hay algo nuevo); cada 4 horas la memoria completa de lo nuevo."""
        await asyncio.sleep(300)
        vuelta = 0
        while True:
            if time.monotonic() - self._ultima < 300:  # lo estas usando: se intenta en 5 minutos
                await asyncio.sleep(300)
                continue
            if not self._hay_ram_para_fondo():  # poca RAM o le hablas a Halo: lo de fondo espera, no compite
                await asyncio.sleep(300)
                continue
            try:
                if vuelta % 4 == 0:
                    await self.optimizar_memoria()
                await self.ordenar_grafo()
                await asyncio.to_thread(self.respaldo_diario)
                if time.time() - float(self.mem.meta("lagunas_cuando") or 0) > 86400:  # una vez al dia
                    self.mem.meta("lagunas_cuando", str(time.time()))
                    await self.investigar_lagunas()
                if not self.mem.meta("auditoria_cuando"):  # la primera vez: toda la memoria, con el mejor modelo
                    await self.auditar_memoria(todo=True, buen_modelo=True)
                elif time.time() - float(self.mem.meta("auditoria_cuando") or 0) > 86400:  # luego, lo nuevo cada dia
                    await self.auditar_memoria()
                if not self.mem.meta("grupos_limpios_v1"):  # una sola vez: arregla lo guardado mal de los grupos
                    await self.limpiar_experiencias_de_grupos()
                    self.mem.meta("grupos_limpios_v1", "1")
                if time.time() - float(self.mem.meta("revision_cuando") or 0) > 86400:  # una vez al dia
                    self.mem.meta("revision_cuando", str(time.time()))
                    await self.revisar_conversaciones()
            except Exception as e:
                log.warning("[memoria] optimizar: %s", e)
            vuelta += 1
            await asyncio.sleep(cada)

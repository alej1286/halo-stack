"""Revisar lo guardado y lo contestado: que nada inventado se quede."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from datetime import datetime

from .. import proveedores
from ..memoria import _clave
from ..verdad import sin_respaldo
from .patrones import NO_SE_SABE, plano
from .textos import PROMPT_AUDITAR, PROMPT_LIMPIAR_GRUPOS, PROMPT_REVISAR_CONVERSACIONES, PROMPT_REVISAR_RESPUESTA
from .utiles import _leer_objeto, _solo_forma

log = logging.getLogger("cerebro")


class Auditar:
    async def limpiar_experiencias_de_grupos(self) -> dict:
        """Arregla lo que ya se guardo mal: experiencias de otras personas en grupos de WhatsApp/Discord que
        quedaron como si fueran del usuario ("tu corte", "te informaron que tienes una cita")."""
        with self.mem._lock:
            filas = [dict(f) for f in self.mem.db.execute(
                "SELECT id, texto FROM recuerdos WHERE texto LIKE '%grupo%' OR texto LIKE '%WhatsApp%' "
                "OR texto LIKE '%Discord%' OR texto LIKE '%te informaron%' OR texto LIKE '%Te informaron%'")]
        if not filas:
            return {"revisados": 0, "cambios": []}
        hecho = []
        for k in range(0, len(filas), 40):
            lote = filas[k:k + 40]
            por_id = {f["id"]: f["texto"] for f in lote}
            datos = _leer_objeto(await self._completar_nube(PROMPT_LIMPIAR_GRUPOS.format(
                recuerdos="\n".join(f"[{i}] {t}" for i, t in por_id.items())), 2500, 120))
            if datos:
                hecho += await self._aplicar_ops(datos, por_id, "era experiencia de otra persona del grupo", limite=40)
        log.info("[memoria] limpieza de grupos: %d revisados, %d cambios", len(filas), len(hecho))
        return {"revisados": len(filas), "cambios": hecho}

    async def auditar_memoria(self, todo: bool = False, buen_modelo: bool = False) -> dict:
        """Revisa la memoria contra tus reglas y corrige lo que las rompe. todo=True: toda la memoria (la primera vez
        o cuando agregas una regla); si no, solo lo nuevo o cambiado desde la ultima auditoria. Deja un informe."""
        from .. import reglas as _reglas
        desde = 0.0 if todo else float(self.mem.meta("auditoria_cuando") or 0)
        inicio = time.time()
        with self.mem._lock:
            filas = [dict(f) for f in self.mem.db.execute(
                "SELECT id, texto, origen, confianza FROM recuerdos WHERE fijo=0 AND (usado >= ? OR creado >= ?) "
                "ORDER BY id", (desde, desde))]
        extra = "\n".join(f"{n}. {r}" for n, r in enumerate(self.cfg["memoria"].get("reglas_usuario") or [], 8))
        quien = "\n".join(f"- {f}" for f in self.mem.fijos()[:12])
        if quien:  # el auditor sabe quien es el usuario (no confunde su nombre con "otra persona")
            extra += "\nQuien es el usuario (datos fijos):\n" + quien
        informe = {"revisados": len(filas), "editados": [], "borrados": [], "por_confirmar": 0, "problemas": []}
        for k in range(0, len(filas), 35):
            lote = filas[k:k + 35]
            por_id = {f["id"]: f["texto"] for f in lote}
            prompt = PROMPT_AUDITAR.format(extra=extra, recuerdos="\n".join(
                f"[{f['id']}] ({_reglas.etiqueta(f['origen'], f['confianza'], f['texto'])}) {f['texto']}" for f in lote))
            salida = ""
            if buen_modelo:  # la auditoria completa con el mejor modelo disponible
                for nombre in self._orden_con_cuota("complejo", "telefono")[:3]:
                    _, p = self.proveedor(nombre)
                    try:
                        salida = "".join([t async for t in proveedores.responder(
                            p, [{"role": "user", "content": prompt}], None, 3000, 0.1) if isinstance(t, str)])
                        if _leer_objeto(salida):
                            break
                    except Exception as e:
                        log.info("[auditoria] %s no pudo: %s", nombre, str(e)[:120])
            else:
                salida = await self._completar_nube(prompt, 3000, 120)
            d = _leer_objeto(salida)
            if not d:
                informe["problemas"].append(f"no se pudo revisar el lote {k // 35 + 1} (ningun modelo respondio)")
                continue
            fila_de = {f["id"]: f for f in lote}
            # lo que el usuario dijo, confirmo o corrigio el mismo no lo cambia ni lo borra la auditoria (una vez le
            # agrego "otra persona conto que..." a un dato que el usuario habia confirmado como suyo)
            del_usuario = self._confirmados_por_usuario([f["id"] for f in lote])
            for c in (d.get("editar") or [])[:35]:
                with contextlib.suppress(TypeError, ValueError, AttributeError):
                    rid, nuevo = int(c.get("id")), str(c.get("texto", "")).strip()
                    if rid in del_usuario or (rid in por_id and not _solo_forma(por_id[rid], nuevo, quien)):
                        informe["problemas"].append(f"no se cambio {rid}: es tuyo o el cambio agregaba algo nuevo")
                        continue
                    # la auditoria corrige la forma, no inventa: lo nuevo tiene que estar en el recuerdo o en lo
                    # que se sabe del usuario; y no cambia de donde salio el dato ni si estaba confirmado
                    if rid in por_id and nuevo and nuevo != por_id[rid] and \
                            await self.mem.editar(rid, nuevo, origen=fila_de[rid]["origen"],
                                                  motivo=f"auditoria: regla {c.get('regla')}",
                                                  confianza=fila_de[rid]["confianza"],
                                                  fuente=f"{por_id[rid]}\n{quien}"):
                        informe["editados"].append(f"[regla {c.get('regla')}] {por_id[rid]} -> {nuevo}")
            origen_de = {f["id"]: f["origen"] for f in lote}
            for c in (d.get("borrar") or [])[:35]:
                with contextlib.suppress(TypeError, ValueError, AttributeError):
                    rid = int(c.get("id") if isinstance(c, dict) else c)
                    regla = c.get("regla") if isinstance(c, dict) else "?"
                    if rid not in por_id or rid in del_usuario:
                        continue
                    # lo de tus documentos, correos o lo que dijiste tu solo se borra si su contenido (fechas,
                    # numeros, nombres) sigue en otro recuerdo: un error del auditor no puede hacerte perder datos
                    if origen_de.get(rid) in ("archivo", "fuente", "usuario") and not self._tiene_respaldo(
                            por_id[rid], excepto=rid):
                        informe["problemas"].append(f"no se borro {rid} (regla {regla}): su contenido no esta en "
                                                    "ningun otro recuerdo")
                        continue
                    # la auditoria automatica no borra: retira (queda como historia, se puede volver atras)
                    if self.mem.retirar(rid, motivo=f"auditoria: regla {regla}"):
                        informe["borrados"].append(f"[regla {regla}] {por_id[rid]}")
            ids = [int(x) for x in (d.get("por_confirmar") or []) if str(x).isdigit() and int(x) in por_id
                   and int(x) not in del_usuario]
            if ids:
                with self.mem._lock:
                    # lo que tu ya confirmaste no lo vuelve a poner en duda la auditoria
                    self.mem.db.execute(f"UPDATE recuerdos SET confianza='por_confirmar' WHERE origen<>'usuario' "
                                        f"AND id IN ({','.join('?' * len(ids))})", ids)
                informe["por_confirmar"] += len(ids)
            informe["problemas"] += [str(x)[:300] for x in (d.get("problemas") or [])][:20]
        self.mem.meta("auditoria_cuando", str(inicio))
        with contextlib.suppress(Exception):
            informe["grafo"] = await asyncio.to_thread(self.mem.grafo.depurar)
        informe["salud"] = self.mem.salud()
        informe["cuando"] = datetime.now().strftime("%d/%m/%Y %H:%M")
        with contextlib.suppress(OSError):
            carpeta = self.mem.carpeta / "auditorias"
            carpeta.mkdir(exist_ok=True)
            (carpeta / f"auditoria-{datetime.now():%Y%m%d-%H%M}.json").write_text(
                json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
            (carpeta / "ultima.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
        log.info("[auditoria] %d revisados, %d corregidos, %d borrados, %d por confirmar", informe["revisados"],
                 len(informe["editados"]), len(informe["borrados"]), informe["por_confirmar"])
        return informe

    async def _revisar_respuesta(self, pregunta: str, respuesta: str, leido: str) -> str | None:
        """Segunda pasada que razona sobre la respuesta (contradicciones, lo que no corresponde a la pregunta, "no
        encontre" lo que si esta). Devuelve la respuesta corregida o None si estaba bien. La correccion no puede
        traer nada que no este en lo que se sabia o se leyo; y cada error deja una leccion general."""
        # lo que la memoria sabe de ESTA pregunta va primero: con solo el final del contexto el revisor no veia el
        # dato (el contrato de renta) y "corregia" una respuesta buena a "no se dispone de la fecha"
        de_memoria = ""
        with contextlib.suppress(Exception):
            de_memoria = "\n".join(f"- {r['texto']}" for r in await self.mem.buscar(pregunta, k=10))
        todo = getattr(self, "_ultimo_contexto", "") or ""
        contexto = (f"Lo que sabes de el sobre esto:\n{de_memoria}\n\n" if de_memoria else "") + todo[-12000:]
        try:
            crudo = await asyncio.wait_for(self._completar_nube(PROMPT_REVISAR_RESPUESTA.format(
                hoy=datetime.now().strftime("%d/%m/%Y"), pregunta=pregunta[:1500], contexto=contexto or "(nada)",
                leido=(leido or "(nada)")[-10000:], respuesta=respuesta[:6000]), 2500, 25), 25)
        except Exception as e:
            log.info("[revision] no pude revisar la respuesta: %s", str(e)[:120] or e.__class__.__name__)
            return None
        d = _leer_objeto(crudo) or {}
        if d.get("ok", True) is not False:
            return None
        nueva = str(d.get("respuesta") or "").strip()
        problemas = [str(x)[:200] for x in (d.get("problemas") or [])][:5]
        if len(nueva) < 20 or nueva == respuesta.strip():
            return None
        if sin_respaldo(nueva, f"{contexto} {pregunta} {leido} {respuesta}"):
            log.info("[revision] la correccion traia datos sin fuente: no se usa (%s)", "; ".join(problemas))
            return None
        # nunca cambiar una respuesta concreta por un "no se sabe / consulte": eso es lo contrario de ayudar. Si un
        # dato no tiene fuente, ya lo marca la nota "Ojo: no tengo confirmado..."
        if NO_SE_SABE.search(plano(nueva).lower()) and re.search(r"\d", respuesta) and \
                not NO_SE_SABE.search(plano(respuesta).lower()):
            log.info("[revision] la correccion cambiaba un dato concreto por un 'no se sabe': no se usa (%s)",
                     "; ".join(problemas))
            return None
        log.info("[revision] respuesta corregida antes de entregarla: %s", "; ".join(problemas))
        lec = getattr(self, "lecciones", None)
        if lec is not None and (regla := str(d.get("leccion") or "").strip()):
            with contextlib.suppress(Exception):
                lec.agregar(regla, "; ".join(problemas), "revision")
        return nueva

    def _confirmados_por_usuario(self, ids: list[int]) -> set[int]:
        """Recuerdos que dijo el usuario o que el confirmo o corrigio (segun la bitacora)."""
        if not ids:
            return set()
        marcas = ",".join("?" * len(ids))
        with self.mem._lock:
            a = {f[0] for f in self.mem.db.execute(
                f"SELECT id FROM recuerdos WHERE origen='usuario' AND id IN ({marcas})", ids)}
            b = {f[0] for f in self.mem.db.execute(
                f"SELECT DISTINCT recuerdo FROM bitacora WHERE recuerdo IN ({marcas}) AND "
                "(motivo LIKE '%por el usuario%' OR motivo LIKE '%con evidencia%')", ids)}
        return a | b

    def _tiene_respaldo(self, texto: str, excepto: int) -> bool:
        """Si lo importante de un recuerdo (numeros, fechas y palabras clave) esta en otro recuerdo."""
        numeros = set(re.findall(r"\d+", texto))
        claves = _clave(texto) - numeros
        with self.mem._lock:
            otros = [f[0] for f in self.mem.db.execute("SELECT texto FROM recuerdos WHERE id<>?", (excepto,))]
        for o in otros:
            nums_o, clave_o = set(re.findall(r"\d+", o)), _clave(o)
            if numeros <= nums_o and len(claves & clave_o) >= max(3, int(len(claves) * 0.6)):
                return True
        return False

    async def deshacer_borrados_dudosos(self, desde: float) -> list[str]:
        """Devuelve a tu memoria lo que una auditoria borro de tus documentos/correos sin que su contenido quedara
        en otro recuerdo."""
        with self.mem._lock:
            filas = [dict(f) for f in self.mem.db.execute(
                "SELECT antes, origen, motivo FROM bitacora WHERE accion='borrado' AND ts >= ? AND motivo LIKE "
                "'auditoria%'", (desde,))]
        vueltos = []
        for f in filas:
            if f["origen"] in ("archivo", "fuente", "usuario") and f["antes"] and not self._tiene_respaldo(
                    f["antes"], excepto=-1):
                if await self.mem.agregar(f["antes"], origen=f["origen"]) is not None:
                    vueltos.append(f["antes"])
        log.info("[auditoria] %d recuerdos devueltos (se habian borrado sin respaldo)", len(vueltos))
        return vueltos

    async def revisar_conversaciones(self, horas: int = 24) -> dict:
        """Una vez al dia: lee lo que hablaron y arregla lo que quedo mal (memoria sin una correccion, datos
        inventados, preguntas repetidas). Te avisa solo si corrigio algo importante."""
        filas = self.mem.conversaciones_desde(time.time() - horas * 3600)
        filas = [f for f in filas if f.get("origen") not in ("aviso", "investigacion")]
        if not filas:
            return {}
        texto = "\n\n".join(f"[{datetime.fromtimestamp(f['ts']).strftime('%d/%m %H:%M')}] Usuario: "
                             f"{f['pregunta'][:500]}\nAsistente: {f['respuesta'][:700]}" for f in filas[-40:])
        conocidos = await self.mem.buscar(" ".join(f["pregunta"] for f in filas[-20:])[:2000], k=25)
        por_id = {r["id"]: r["texto"] for r in conocidos}
        datos = _leer_objeto(await self._completar_nube(PROMPT_REVISAR_CONVERSACIONES.format(
            conversaciones=texto[:24000], memoria="\n".join(f"[{i}] {t}" for i, t in por_id.items())), 1500, 120))
        if not datos:
            return {}
        # lo que dijo el asistente no cuenta como dato: solo lo que dijo el usuario
        hecho = await self._aplicar_ops(datos, por_id, "revision diaria de conversaciones",
                                        fuente="\n".join(f["pregunta"] for f in filas[-40:]))
        for p in datos.get("problemas") or []:
            log.info("[revision] %s", str(p)[:300])
        aviso = str(datos.get("aviso") or "").strip()
        if hecho and aviso and getattr(self, "avisar", None):
            with contextlib.suppress(Exception):
                await self.avisar(aviso, "🔧 Revisé nuestras conversaciones")
        log.info("[revision] %d problemas, %d cambios en la memoria", len(datos.get("problemas") or []), len(hecho))
        return {"problemas": datos.get("problemas") or [], "cambios": hecho}

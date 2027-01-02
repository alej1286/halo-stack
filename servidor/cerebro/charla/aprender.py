"""Aprender de lo que el usuario dice, corrige y pregunta, sin frenar la respuesta."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from datetime import datetime

from .. import proveedores
from ..memoria import _clave
from .filtros import _repite
from .patrones import DIAS, PERSONAL, PREGUNTA_MI_NOMBRE, PREGUNTA_NOMBRE, RE_CONSUMO_CLAUDE, RE_MODO_CLAUDE, RE_OLVIDA, RE_RECUERDA, plano
from .textos import PROMPT_APRENDER, PROMPT_CORREGIR, PROMPT_FUENTES, PROMPT_LLAMADA
from .utiles import _leer_objeto, leer_lista, ref_concreta, sin_repetidos, texto_de_hecho

log = logging.getLogger("cerebro")


class Aprender:
    def _aprender_de_queja(self, pregunta: str, origen: str):
        """Si el usuario se queja o corrige ("no funciona", "eso no es..."), de fondo se saca una leccion para que
        no vuelva a pasar (Memoria > Lecciones)."""
        lec = getattr(self, "lecciones", None)
        from ..memoria import PRUEBA
        if lec is None or origen in ("automatico", "aviso", "examen") or PRUEBA.get() or not pregunta \
                or len(pregunta) > 2000:
            return
        from ..lecciones import QUEJA
        previa = next((c for c in self.mem.historial(6) if c.get("origen") not in ("aviso", "automatico")
                       and c.get("respuesta")), None)
        if previa is None:
            return
        queja = pregunta
        if not QUEJA.search(pregunta):
            # sin quejarse: si vuelve a preguntar casi lo mismo al rato, la respuesta anterior no le sirvio
            if not _repite(previa, pregunta):
                return
            queja = (f"(El usuario no se quejo, pero tuvo que volver a preguntar casi lo mismo a los pocos minutos: "
                     f"la respuesta anterior no le sirvio.) {pregunta}")

        async def fondo():
            try:
                await lec.aprender(lambda p: self._completar_nube(p, max_tokens=500, espera=90),
                                   previa["pregunta"], previa["respuesta"], queja)
            except Exception as e:
                log.info("[lecciones] no pude aprender de la queja: %s", e)
        t = asyncio.get_running_loop().create_task(fondo())
        self._tareas_fondo = getattr(self, "_tareas_fondo", set())
        self._tareas_fondo.add(t)
        t.add_done_callback(self._tareas_fondo.discard)

    def ocupado(self, origen: str | None = None):
        """Empiezas a hablar o preguntar: se pausa el aprendizaje de fondo (la GPU queda para ti)."""
        from ..memoria import PRUEBA
        if not PRUEBA.get():  # una pregunta de prueba de la PC no eres tu hablando
            self._ultima = time.monotonic()
            if origen:
                self._ultimo_origen = origen
        if self._aprendiendo and not self._aprendiendo.done():
            self._aprendiendo.cancel()

    def _vale_aprender(self, pregunta: str) -> bool:
        """Filtro barato antes de gastar GPU: hablaste de ti o de alguien/algo que ya conozco."""
        p = plano(pregunta).lower()
        if PERSONAL.search(p):
            return True
        ahora = time.monotonic()
        if ahora - getattr(self, "_nombres_ts", float("-inf")) > 60:
            try:
                self._nombres = [plano(n).lower() for n in self.mem.grafo.nombres_conocidos(80) if len(n) > 2]
            except Exception:
                self._nombres = []
            self._nombres_ts = ahora
        return any(re.search(rf"\b{re.escape(n)}\b", p) for n in self._nombres)

    async def _aprender_de_fuentes(self, pregunta: str, fuentes: list[tuple[str, str]]):
        """Lo que salio de sus correos, chats, agenda o avisos mientras contestaba: lo duradero queda en su memoria
        (sin repetir ni contradecir: compara con lo que ya sabe)."""
        import hashlib
        vistos = getattr(self, "_fuentes_vistas", None)
        if vistos is None:
            vistos = self._fuentes_vistas = set()
        nuevas = []
        for nombre, texto in fuentes:
            h = hashlib.sha1(texto.encode("utf-8", "replace")).hexdigest()
            if h not in vistos and len(texto.strip()) > 60:
                vistos.add(h)
                nuevas.append((nombre, texto))
        if not nuevas:
            return 0
        texto = "\n\n".join(f"## {n}\n{t}" for n, t in nuevas)[:24000]
        try:
            conocidos = await self.mem.buscar(f"{pregunta} {texto[:1500]}", k=20)
            r = await self._completar_nube(PROMPT_FUENTES.format(
                nombres=", ".join(sorted({n for n, _ in nuevas})), pregunta=pregunta[:300], texto=texto,
                conocidos="\n".join(f"[{c['id']}] {c['texto']}" for c in conocidos) or "(nada)"), 1500)
        except Exception as e:
            log.info("[memoria] no pude aprender de las fuentes: %s", e)
            return 0
        d = _leer_objeto(r)
        n = await self._aplicar_cambios(d, {c["id"]: c for c in conocidos}, fuente=f"{pregunta}\n{texto}")
        # un dato NUEVO tiene que estar escrito en lo que se leyo ahora: si solo esta en la memoria, no es nuevo (asi
        # se repetian datos con "(Memoria del usuario)" como fuente)
        respaldo = f"{pregunta}\n{texto}"
        for h in [x for x, _ in sin_repetidos([(texto_de_hecho(x), None) for x in (d.get("hechos") or [])][:12])]:
            if h and await self.mem.agregar(h, "fuente", "hecho", fuente=respaldo,
                                            ref=ref_concreta(h, nuevas)) is not None:
                n += 1
        if n:
            log.info("[memoria] %d datos nuevos o actualizados de %s", n, ", ".join(sorted({x for x, _ in nuevas})))
        return n

    async def _comando(self, pregunta: str) -> str | None:
        p = plano(pregunta)
        m = RE_MODO_CLAUDE.search(p.lower())
        if m:
            modo = {"maximo": "maximo", "maxima": "maximo", "ahorro": "ahorro", "equilibrado": "equilibrado",
                    "normal": "equilibrado"}[m.group(1) or m.group(2)]
            self.cuota.poner_modo(modo)
            e = self.cuota.estado()
            tope = f" (hasta {e['tope_5h']} respuestas cada 5 horas)" if e["tope_5h"] else " (sin tope de Halo)"
            return f"Listo, Claude en modo {modo}{tope}."
        if RE_CONSUMO_CLAUDE.search(p.lower()):
            return self.cuota.resumen_hablado()
        m = RE_RECUERDA.match(p)
        if m:
            texto = pregunta[m.start(1):].strip().rstrip(".")
            await self.mem.agregar(texto[:1].upper() + texto[1:], origen="usuario", fuente=pregunta,
                                   ref="lo dijiste en el chat")
            self.despertar()
            return f"Anotado: {texto}."
        m = RE_OLVIDA.match(p)
        if m:
            borrados = await self.mem.olvidar(pregunta[m.start(1):])
            return ("Olvidado: " + "; ".join(borrados)) if borrados else "No encontre nada parecido en tu memoria."
        return None

    async def esperar_calma(self):
        """Lo pesado de fondo (revisar Keep, completar fichas) espera a que no estes hablando con Halo: en llamada,
        2 minutos sin preguntas (Whisper, la voz y los modelos comparten la PC); si no, unos segundos."""
        while True:
            pausa = 120 if getattr(self, "_ultimo_origen", "") in ("llamada", "voz", "halo") else 20
            espera = pausa - (time.monotonic() - self._ultima)
            if espera <= 0:
                return
            await asyncio.sleep(min(espera, 15))

    def despertar(self):
        """Hay trabajo de fondo (aprender o enlazar recuerdos al grafo): se hace en calma."""
        if not self._vigilante or self._vigilante.done():
            self._vigilante = asyncio.create_task(self._aprender_en_calma())

    async def _aprender_en_calma(self):
        """En las pausas (8 s sin preguntar nada): aprende de lo conversado y enlaza los recuerdos
        nuevos al grafo (entidades y relaciones). Una pregunta lo interrumpe al instante."""
        fallos = 0
        while True:
            # en llamada se espera 2 min sin preguntas: Whisper y la voz local usan la misma GPU mientras hablas
            # (con 25 s la voz local salia lenta en la llamada del carro)
            pausa = 120 if getattr(self, "_ultimo_origen", "") == "llamada" else \
                float(self.cfg["memoria"].get("pausa_para_aprender", 8))
            espera = pausa - (time.monotonic() - self._ultima)
            if espera > 0:
                await asyncio.sleep(espera)
                continue
            es_aprender = bool(self._pendientes)
            if es_aprender:
                pregunta, respuesta = self._pendientes[0]
                trabajo = self._aprender(pregunta, respuesta)
            else:
                pend = await asyncio.to_thread(self.mem.grafo.pendientes, 1)
                if not pend or fallos >= 3:
                    return
                trabajo = self._enlazar_mejor(*pend[0])
            self._aprendiendo = asyncio.create_task(trabajo)
            try:
                ok = await self._aprendiendo
                if es_aprender and self._pendientes:
                    self._pendientes.pop(0)
                fallos = 0 if ok is not False else fallos + 1
            except asyncio.CancelledError:
                if self._vigilante and self._vigilante.cancelling():
                    raise

    async def cerrar_llamada(self, desde: float, hasta: float | None = None) -> dict:
        """Al colgar: lee toda la llamada y guarda un resumen + los hechos duraderos."""
        hasta = hasta or time.time()
        clave = f"llamada:{int(desde)}"
        if not hasattr(self, "_llamadas"):
            self._llamadas: dict[str, asyncio.Task] = {}
        tarea = self._llamadas.get(clave)
        if tarea is None or (tarea.done() and (tarea.cancelled() or tarea.exception())):
            # colgar dos veces no duplica nada; si fallo antes, se reintenta
            tarea = asyncio.create_task(self._procesar_llamada(desde, hasta))
            self._llamadas[clave] = tarea
            for viejo in list(self._llamadas)[:-20]:
                if self._llamadas[viejo].done():
                    del self._llamadas[viejo]
        return await asyncio.shield(tarea)  # si el telefono se va, igual termina

    async def _procesar_llamada(self, desde: float, hasta: float) -> dict:
        with self.mem._lock:
            turnos = [dict(f) for f in self.mem.db.execute(
                "SELECT ts, pregunta, respuesta FROM conversaciones WHERE origen='llamada' AND ts >= ? AND ts <= ? "
                "ORDER BY ts", (desde - 5, hasta + 60))]
        rep = {"turnos": len(turnos), "recuerdos_nuevos": 0, "resumen": None, "hechos": []}
        if not turnos:
            return rep
        minutos = max(1, round((turnos[-1]["ts"] - desde) / 60))
        fecha = datetime.fromtimestamp(desde)
        texto_usuario = " ".join(t["pregunta"] for t in turnos)[-2000:]
        conocidos = await self.mem.buscar(texto_usuario, k=10)
        lineas = [f"Usuario: {t['pregunta'][:400]}\nAsistente: {t['respuesta'][:300]}" for t in turnos]
        trozos, actual = [], ""
        for linea in lineas:  # partes de ~6000 caracteres para no pasarse del contexto del modelo
            if actual and len(actual) + len(linea) > 6000:
                trozos.append(actual)
                actual = ""
            actual += linea + "\n"
        trozos.append(actual)
        resumenes: list[str] = []
        hechos: list[str] = []
        for charla in trozos:
            salida = await self.completar(PROMPT_LLAMADA.format(
                fecha=f"{DIAS[fecha.weekday()]} {fecha:%d/%m/%Y %H:%M}", minutos=minutos,
                conocidos="\n".join(f"- {r['texto']}" for r in conocidos) or "(nada)", charla=charla),
                max_tokens=400, formato="json")
            datos = _leer_objeto(salida)
            if isinstance(datos.get("resumen"), str) and datos["resumen"].strip():
                resumenes.append(datos["resumen"].strip())
            hechos += [str(h).strip() for h in datos.get("hechos") or [] if isinstance(h, str) and h.strip()]
        # lo que dijo el asistente no es un dato: los datos salen de lo que dijo el usuario (o ya estaba en su memoria)
        del_usuario = " ".join(t["pregunta"] for t in turnos) + "\n" + "\n".join(r["texto"] for r in conocidos)
        for h in [x for x, _ in sin_repetidos([(h, None) for h in hechos[:12]])]:
            if await self.mem.agregar(h, origen="auto", fuente=del_usuario,
                                      ref=f"lo dijiste en la llamada del {fecha:%d/%m/%Y}"):
                rep["recuerdos_nuevos"] += 1
        if resumenes and (hechos or len(turnos) >= 3):
            resumen = " ".join(resumenes)[:600]
            charla_toda = "\n".join(lineas) + "\n" + del_usuario + f"\n{fecha:%d/%m/%Y %H:%M} {minutos}"
            rid = await self.mem.agregar(f"Llamada del {fecha:%d/%m/%Y %H:%M} ({minutos} min): {resumen}",
                                         origen="auto", tipo="nota", fuente=charla_toda,
                                         ref=f"llamada del {fecha:%d/%m/%Y}")
            if rid:
                rep["recuerdos_nuevos"] += 1
            rep["resumen"] = resumen
        rep["hechos"] = hechos[:12]
        self.despertar()  # enlazar lo nuevo al grafo
        return rep

    def dato_fijo(self, p: str) -> str | None:
        """Respuestas al instante para datos fijos, sacadas tal cual de tu memoria (no del modelo ni del grafo).
        Si hay dos versiones distintas, no contesta rapido: decide el modelo con todo el contexto."""
        p = p.replace("¿", "").strip()
        m = PREGUNTA_NOMBRE.match(p)
        if m:
            rol = next(g for g in m.groups()[3:] if g)
            patron = rf"\b(el|la) {rol} del usuario se llama ([^.,;(]+?)(?=\s+y\s|\s*[.,;(]|$)"
            como = {"hijo": "Tu hijo se llama", "hija": "Tu hija se llama", "esposa": "Tu esposa se llama",
                    "esposo": "Tu esposo se llama", "mama": "Tu mamá se llama", "madre": "Tu mamá se llama",
                    "papa": "Tu papá se llama", "padre": "Tu papá se llama"}[rol]
        elif PREGUNTA_MI_NOMBRE.match(p):
            patron, como = r"\bel usuario se llama ([^.,;(]+?)(?=\s+y\s|\s*[.,;(]|$)", "Te llamas"
        else:
            return None
        with self.mem._lock:
            filas = [dict(f) for f in self.mem.db.execute(
                "SELECT texto, origen, confianza FROM recuerdos WHERE texto LIKE '%se llama%' ORDER BY usado DESC")]
        nombres = []
        for f in filas:
            r = re.search(patron, f["texto"], re.I)
            if r and f["confianza"] == "confirmado":
                nombres.append((r.groups()[-1].strip(), f["origen"]))
        distintos = {n for n, _ in nombres}
        if len(distintos) != 1:
            return None
        nombre, origen = nombres[0]
        de = "me lo dijiste tú" if origen == "usuario" else "según tu memoria"
        return f"{como} {nombre} ({de})."

    async def _aplicar_ops(self, datos: dict, por_id: dict[int, str], motivo: str, limite: int = 6,
                           fuente: str = "") -> list[str]:
        """Cambios que pidio el usuario, escritos por un modelo: lo que el modelo escribe tiene que estar en lo que
        dijo el usuario o en los recuerdos que se le mostraron; si trae algo mas, no se aplica (seria un invento)."""
        hecho = []
        respaldo = fuente + "\n" + "\n".join(por_id.values())
        for c in (datos.get("editar") or [])[:limite]:
            try:
                rid, nuevo = int(c.get("id")), str(c.get("texto", "")).strip()
            except (TypeError, ValueError, AttributeError):
                continue
            if rid in por_id and nuevo and nuevo != por_id[rid]:
                if not await self.mem.editar(rid, nuevo, origen="usuario", motivo=motivo, fuente=respaldo):
                    continue
                hecho.append(f"{por_id[rid]} -> {nuevo}")
                log.info("[memoria] corregido %s: %s -> %s", rid, por_id[rid][:70], nuevo[:70])
        for rid in (datos.get("borrar") or [])[:max(3, limite)]:
            with contextlib.suppress(TypeError, ValueError):
                if int(rid) in por_id and self.mem.retirar(int(rid), motivo=motivo):
                    hecho.append(f"borrado: {por_id[int(rid)]}")
        for n in [x for x in (datos.get("nuevos") or []) if isinstance(x, str) and x.strip()][:4]:
            if await self.mem.agregar(n.strip(), origen="usuario", fuente=respaldo,
                                      ref="lo dijiste en el chat") is not None:
                hecho.append(f"nuevo: {n.strip()}")
        return hecho

    async def corregir_ya(self, pregunta: str, origen: str) -> str | None:
        """Aplica ya en su memoria lo que el usuario ensena o corrige. Devuelve la nota para la respuesta."""
        with contextlib.suppress(Exception):  # lo revisado antes puede quedar viejo con la correccion
            from .. import ya_revisado
            ya_revisado.olvidar(self.mem.carpeta)
        conocidos = await self.mem.buscar(pregunta, k=12)
        por_id = {r["id"]: r["texto"] for r in conocidos}
        prompt = PROMPT_CORREGIR.format(pregunta=pregunta, conocidos="\n".join(
            f"[{r['id']}] {r['texto']}" for r in conocidos) or "(nada)")
        salida = ""
        for nombre in self._orden_privado("complejo", origen)[:4]:  # el mejor disponible (tu Claude primero)
            _, p = self.proveedor(nombre)
            try:
                salida = "".join([t async for t in proveedores.responder(
                    p, [{"role": "user", "content": prompt}], None, 700, 0.1) if isinstance(t, str)])
                if _leer_objeto(salida):
                    break
            except Exception as e:
                log.info("[memoria] %s no pudo corregir: %s", nombre, str(e)[:120])
        datos = _leer_objeto(salida)
        if not datos:
            return None
        hecho = await self._aplicar_ops(datos, por_id, "lo corrigio el usuario", fuente=pregunta)
        resumen = str(datos.get("resumen") or "").strip()
        log.info("[memoria] ensenado: %s", "; ".join(hecho) or "sin cambios")
        return ("[NOTA INTERNA] Ya quedo aplicado en su memoria ANTES de contestar. Cambios: "
                + ("; ".join(hecho) if hecho else "ninguno, ya estaba asi")
                + f". Confirmaselo en una o dos frases naturales ({resumen}), sin repetir sus palabras de "
                "instruccion (no digas 'sin acentos' como parte del nombre) y sin decir 'segun lo que me contaste'.")

    async def _aprender(self, pregunta: str, respuesta: str):
        """Aprende de un intercambio: agrega lo nuevo y actualiza lo que cambio (no deja datos contradictorios)."""
        try:
            conocidos = await self.mem.buscar(pregunta, k=8)
            prompt = PROMPT_APRENDER.format(
                conocidos="\n".join(f"[{r['id']}] {r['texto']}" for r in conocidos) or "(nada)",
                pregunta=pregunta, respuesta=respuesta[:800])
            # primero un modelo de la nube (el local pasaba por alto correcciones finas, como acentos)
            salida = await self._completar_nube(prompt, 400, 40) or \
                await self.completar(prompt, max_tokens=300, formato="json")
            datos = _leer_objeto(salida)
            hechos = datos.get("hechos") if datos else leer_lista(salida)
            por_id = {r["id"]: r["texto"] for r in conocidos}
            for c in (datos.get("corrige") or [])[:3] if datos else []:
                try:
                    rid, nuevo = int(c.get("id")), str(c.get("texto", "")).strip()
                except (TypeError, ValueError, AttributeError):
                    continue
                # solo recuerdos que se le mostraron y sobre el mismo tema (comparten alguna palabra clave)
                if rid in por_id and nuevo and nuevo != por_id[rid] and _clave(nuevo) & _clave(por_id[rid]):
                    # lo nuevo de la correccion tiene que venir de lo que dijo el usuario
                    await self.mem.editar(rid, nuevo, origen="auto", fuente=f"{pregunta}\n{por_id[rid]}")
                    log.info("[memoria] actualizado %s: %s -> %s", rid, por_id[rid][:60], nuevo[:60])
            respaldo = pregunta + "\n" + "\n".join(por_id.values())
            lote = [(h, None) for h in hechos or [] if isinstance(h, str) and h.strip()][:5]
            for hecho, _ in sin_repetidos(lote):  # el lote sin repetidos antes de guardar (menos altas y bajas)
                await self.mem.agregar(hecho, origen="auto", fuente=respaldo, ref="de tu conversación")
            return True
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[memoria] no pude aprender: {e}")

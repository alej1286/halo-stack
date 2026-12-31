"""Completar el grafo: enlazar, averiguar quien es quien y resolver dudas."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time

from .. import proveedores
from ..conocimiento import normalizar as g_normal
from ..verdad import sin_respaldo
from .textos import PROMPT_ACTUAL, PROMPT_CONECTAR, PROMPT_DUDAS, PROMPT_ENLAZAR_LOTE, PROMPT_INVESTIGAR, PROMPT_LAGUNAS, PROMPT_ORDENAR_GRAFO, PROMPT_PRECISAR
from .utiles import _leer_objeto, bloques_de_pruebas, ref_concreta, texto_de_hecho

log = logging.getLogger("cerebro")


class Investigar:
    async def enlazar_pendientes(self, lote: int = 12, maximo: int = 200) -> int:
        """Pasa al grafo los recuerdos que faltan, de a varios por consulta (mejor modelo y mas rapido que de a uno),
        reusando los nombres que ya existen."""
        g = self.mem.grafo
        hechos = 0
        for _ in range(max(1, maximo // lote)):
            antes = hechos
            pend = await asyncio.to_thread(g.pendientes, lote)
            if not pend:
                break
            conocidas = ", ".join(e["nombre"] for e in g.lista(120))
            r = await self._completar_nube(PROMPT_ENLAZAR_LOTE.format(
                quien=g.quien_es_quien() or "(no se sabe todavia)",
                conocidas=conocidas or "(ninguna)",
                recuerdos="\n".join(f"[{i}] {t[:500]}" for i, t in pend)), 4000)
            datos = (_leer_objeto(r).get("recuerdos") or {})
            for i, _ in pend:
                d = datos.get(str(i)) or datos.get(i)
                if not isinstance(d, dict) or not d.get("entidades"):
                    continue  # sin datos para este: queda para la proxima (o para el modelo local)
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(g.guardar, i, d)
                    hechos += 1
            if hechos == antes:
                break  # el modelo no dio nada util: se sigue en la proxima pasada
        return hechos

    async def _pruebas_de(self, nombre: str) -> str:
        """Todo lo que sus fuentes dicen de un nombre: memoria, correos (solo se leen, no se marcan), contactos,
        Discord y documentos guardados. WhatsApp no: abrir un chat lo marca como leido."""
        h = self.herramientas
        partes: list[str] = []
        toks = [t for t in re.findall(r"\w{3,}", g_normal(nombre))]
        with self.mem._lock:
            filas = [f[0] for f in self.mem.db.execute(
                "SELECT texto FROM recuerdos WHERE " + " AND ".join("texto LIKE ?" for _ in toks) +
                " ORDER BY fijo DESC, usado DESC LIMIT 8", [f"%{t}%" for t in toks])] if toks else []
        if filas:
            partes.append("MEMORIA:\n" + "\n".join(f"- {t[:400]}" for t in filas))

        async def herramienta(n, args):
            with contextlib.suppress(Exception):
                r = await h._ejecutar(n, args)
                if r and not r.startswith(("La herramienta", "No pude", "Error", "No hay", "No encontre")):
                    return r
            return ""
        correos = await herramienta("gmail_buscar", {"consulta": f'"{nombre}"', "cantidad": 6})
        if correos:
            partes.append("CORREOS ENCONTRADOS:\n" + correos[:3000])
            for cid in re.findall(r"- id (\w+)", correos)[:2]:
                if cuerpo := await herramienta("gmail_leer", {"id": cid}):
                    partes.append(f"CORREO {cid}:\n" + cuerpo[:2500])
        if contacto := await herramienta("contactos_buscar", {"nombre": nombre}):
            partes.append("CONTACTOS:\n" + contacto[:800])
        if (d := getattr(h, "discord", None)) is not None and getattr(d, "configurado", False):
            if dis := await herramienta("discord_buscar", {"texto": nombre, "cantidad": 15}):
                partes.append("DISCORD:\n" + dis[:2500])
        with contextlib.suppress(Exception):
            doc = await asyncio.to_thread(self.buscar_en_biblioteca, nombre, 12_000)
            paginas = [x for x in re.split(r"(?=--- Pagina \d+)", doc or "")
                       if all(t in g_normal(x) for t in toks)]
            if paginas:
                partes.append("DOCUMENTOS:\n" + "\n".join(x[:1500] for x in paginas[:3]))
        return "\n\n".join(partes)

    async def investigar(self, nombre: str, candidatos: list[str] | None = None, contexto: str = "") -> dict:
        """Busca en las fuentes del usuario quien es alguien y guarda lo util (solo lo que dicen las pruebas: lo
        demas va a cuarentena). Devuelve {"es", "guardados", "con_pruebas"}."""
        pruebas = await self._pruebas_de(nombre)
        rep = {"es": "no_se", "guardados": 0, "con_pruebas": bool(pruebas)}
        if pruebas and contexto:
            pruebas = f"RECUERDO QUE HAY QUE ACLARAR:\n{contexto[:600]}\n\n{pruebas}"
        if not pruebas:
            return rep
        g = self.mem.grafo
        ident = await asyncio.to_thread(g.identidades)
        opciones = " | ".join(f'"{c}"' for c in (candidatos or [])) + (" | " if candidatos else "") + \
            '"otra" | "no_se"' if candidatos else '"otra" | "no_se"'
        r = _leer_objeto(await self._completar_nube(PROMPT_INVESTIGAR.format(
            quien=g.quien_es_quien(ident) or "-", nombre=nombre, pruebas=pruebas[:14000], opciones=opciones,
            candidatos=f" (puede ser: {', '.join(candidatos)})" if candidatos else ""), 1500))
        es = str(r.get("es") or "no_se").strip().lower()
        fuentes = [str(x) for x in r.get("fuentes") or [] if str(x).strip()]
        quien = str(r.get("quien") or "").strip()
        respaldo = f"{nombre}\n{pruebas}"
        if not fuentes or (quien and sin_respaldo(quien, respaldo)):
            es = "no_se"  # sin de donde sale, o con algo que no esta en las pruebas: no se da por sabido
        rep["es"] = es if (es in (candidatos or []) or es == "otra") else "no_se"
        # los datos NUEVOS tienen que salir de los correos, contactos o documentos, no de la memoria que se le mostro
        # (asi se guardaban otra vez, con "(Memoria del usuario)" como fuente, cosas que ya se sabian)
        respaldo = re.sub(r"MEMORIA:\n(?:- .*\n?)*", "", respaldo)
        for h in ([quien] if quien else []) + [texto_de_hecho(x) for x in r.get("hechos") or []][:6]:
            # cada dato dice de quien es: "Su telefono es ..." suelto termina pegado a otro (o al usuario)
            if len(h) >= 12 and not g.nombre_en(nombre, h):
                h = f"{nombre}: {h[0].lower() + h[1:] if h[:2].istitle() else h}"
            if len(h) >= 12 and await self.mem.agregar(h, "fuente", "hecho", fuente=respaldo,
                                                       ref=ref_concreta(h, bloques_de_pruebas(respaldo))) is not None:
                rep["guardados"] += 1
        log.info("[investigar] %s: es %s, %d datos guardados (%s)", nombre, rep["es"], rep["guardados"],
                 "; ".join(fuentes)[:200])
        return rep

    async def investigar_desconocidos(self, maximo: int = 4) -> dict:
        """Personas del grafo de las que casi no se sabe nada (llegaron por un correo, un chat o un documento):
        se averigua quienes son y que relacion tienen con el usuario. Cada una se revisa de nuevo cada 30 dias."""
        g = self.mem.grafo
        ident = await asyncio.to_thread(g.identidades)
        familia = {f["clave"] for f in ident["familia"].values()}
        yo = g.id_usuario()
        try:
            hechos = json.loads(self.mem.meta("investigados") or "{}")
        except ValueError:
            hechos = {}
        ahora = time.time()
        with self.mem._lock:
            filas = self.mem.db.execute(
                "SELECT e.id, e.nombre, e.clave, COUNT(m.recuerdo) n FROM entidades e LEFT JOIN menciones m "
                "ON m.entidad=e.id WHERE e.tipo='persona' GROUP BY e.id HAVING n <= 2 ORDER BY e.creado DESC").fetchall()
        rep = {"investigadas": 0, "datos": 0}
        for f in filas:
            if rep["investigadas"] >= maximo:
                break
            if f["id"] == yo or f["clave"] in familia or ahora - hechos.get(f["clave"], 0) < 30 * 86400:
                continue
            r = await self.investigar(f["nombre"])
            hechos[f["clave"]] = ahora
            rep["investigadas"] += 1
            rep["datos"] += r["guardados"]
        self.mem.meta("investigados", json.dumps(hechos))
        return rep

    async def precisar_relaciones(self, maximo: int = 30) -> int:
        """Las "relacionado_con" pasan a la relacion exacta que dice su recuerdo. Solo si el modelo copia las
        palabras del recuerdo que lo dicen y esas palabras estan de verdad ahi (se comprueba)."""
        g = self.mem.grafo
        # primero lo que la frase del recuerdo dice con todas sus letras (sin modelo, al instante)
        por_reglas = await asyncio.to_thread(g.precisar_por_reglas, 400)
        if por_reglas:
            log.info("[grafo] %d relaciones precisadas por la frase de su recuerdo", por_reglas)
        filas = await asyncio.to_thread(g.relaciones_genericas, maximo)
        if not filas:
            return por_reglas
        # el resto necesita un modelo de fondo: si hoy estan todos en pausa, no se espera (queda para la proxima)
        libres = [n for n in self._orden_con_cuota("complejo", "fondo") if not self._entrena(n)
                  and not proveedores.en_pausa(n)]
        if not libres:
            log.info("[grafo] precisar: ningun modelo de fondo libre ahora; queda para la proxima")
            return por_reglas
        lista = "\n".join(f"[{i}] A = {f['de']} | B = {f['a']} | recuerdo: {f['texto'][:500]}"
                          for i, f in enumerate(filas))
        d = _leer_objeto(await self._completar_nube(PROMPT_PRECISAR.format(
            quien=g.quien_es_quien() or "-", lista=lista), 2500))
        n = 0
        for i, f in enumerate(filas):
            r = d.get(str(i))
            if not isinstance(r, dict):
                continue
            tipo, cita = str(r.get("tipo") or "").strip(), g_normal(str(r.get("cita") or ""))
            if (len(cita) >= 6 and cita in g_normal(f["texto"]) and tipo
                    and g_normal(tipo).replace(" ", "_") not in ("relacionado_con", "relacionada_con", "igual")):
                if await asyncio.to_thread(g.precisar, f["id"], tipo):
                    n += 1
        if d:  # solo si el modelo contesto: sin respuesta, quedan para el proximo intento (antes se marcaban igual)
            await asyncio.to_thread(g.marcar_revisadas, [f["id"] for f in filas])
        if n:
            log.info("[grafo] %d relaciones precisadas con la cita de su recuerdo", n)
        return n + por_reglas

    async def resolver_dudas(self) -> dict:
        """Nombres que pueden ser de dos personas (el usuario y su hijo): se averigua con lo que se sabe de cada
        uno. Lo que sigue sin saberse no entra al grafo, y si no lo dijo el usuario queda en "Por confirmar" con la
        pregunta, para que lo aclare."""
        g = self.mem.grafo
        dudas = await asyncio.to_thread(g.dudas_pendientes, 20)
        if not dudas:
            return {"resueltas": 0, "preguntas": 0}
        ident = await asyncio.to_thread(g.identidades)
        def lo_que_se_sabe(clave: str) -> str:
            with self.mem._lock:
                filas = [f[0] for f in self.mem.db.execute(
                    "SELECT r.texto FROM entidades e JOIN menciones m ON m.entidad=e.id JOIN recuerdos r "
                    "ON r.id=m.recuerdo WHERE e.clave=? ORDER BY r.fijo DESC, r.usado DESC LIMIT 6", (clave,))]
            return " | ".join(t[:200] for t in filas) or "(nada mas)"
        saber = [f"- Usuario: {lo_que_se_sabe('usuario')}"] + [
            f"- {rol} ({f['nombre']}): {lo_que_se_sabe(f['clave'])}" for rol, f in ident["familia"].items()]
        texto = "\n".join(f"[{i}] nombre \"{d['nombre']}\" (puede ser: {', '.join(d['candidatos'])}): "
                          f"{d['texto'][:500]}" for i, d in enumerate(dudas))
        r = _leer_objeto(await self._completar_nube(PROMPT_DUDAS.format(
            quien=g.quien_es_quien(ident), saber="\n".join(saber), dudas=texto), 1500))
        rep = {"resueltas": 0, "preguntas": 0}
        for i, d in enumerate(dudas):
            decision = str(r.get(str(i)) or "no_se").strip().lower()
            if decision not in d["candidatos"]:
                decision = "no_se"
            await asyncio.to_thread(g.decidir_duda, d["recuerdo"], d["nombre"], decision)
            if decision != "no_se":
                rep["resueltas"] += 1
                log.info("[grafo] duda: \"%s\" del recuerdo %s es %s", d["nombre"], d["recuerdo"], decision)
                continue
            # antes de preguntar se investiga en sus fuentes (correos, contactos, Discord, documentos)
            inv = await self.investigar(d["nombre"], [c for c in d["candidatos"] if c != "otra"], d["texto"])
            if inv["es"] != "no_se" and inv["es"] in d["candidatos"]:
                await asyncio.to_thread(g.decidir_duda, d["recuerdo"], d["nombre"], inv["es"])
                rep["resueltas"] += 1
                log.info("[grafo] duda: \"%s\" del recuerdo %s es %s (investigado)", d["nombre"], d["recuerdo"],
                         inv["es"])
                continue
            if d["origen"] != "usuario":  # que lo aclare el usuario: aparece en Por confirmar con la pregunta
                quienes = " o ".join("tú" if c == "usuario" else "otra persona" if c == "otra" else
                                     f"tu {c} ({ident['familia'][c]['nombre']})"
                                     for c in d["candidatos"] if c in ("usuario", "otra") or c in ident["familia"])
                await asyncio.to_thread(self.mem.pedir_aclaracion, d["recuerdo"],
                                        f"¿«{d['nombre']}» eres {quienes}? Corrígelo para que lo diga")
                rep["preguntas"] += 1
        return rep

    async def ordenar_grafo(self) -> dict:
        """Que el grafo quede util y todo unido: une duplicados, quita entidades sin valor y conecta las sueltas
        (con la relacion que dicen sus recuerdos; si no, con quien aparecen o con el usuario)."""
        g = self.mem.grafo
        await asyncio.to_thread(self.mem.limpiar_etiquetas)
        rep = {"identidades": await asyncio.to_thread(g.reparar_identidades),
               "verificadas": await asyncio.to_thread(g.verificar_relaciones),
               "a_familia": await asyncio.to_thread(g.redirigir_a_familia)}
        rep |= {"enlazados": await self.enlazar_pendientes(), "unidas": 0, "borradas": 0, "conectadas": 0}
        rep["unidas"] += await asyncio.to_thread(g.unir_nombre_del_usuario)
        rep["dudas"] = await self.resolver_dudas()
        rep["investigadas"] = await self.investigar_desconocidos()
        if not self.mem.meta("grafo_rehecho_v1"):
            # una sola vez: lo que armo el modelo local se rehace con el mejor modelo (relaciones mas fiables)
            with self.mem._lock:
                self.mem.db.execute("UPDATE recuerdos SET enlazado=0")
            self.mem.meta("grafo_rehecho_v1", "1")
            rep["enlazados"] += await self.enlazar_pendientes(maximo=400)
        ents = await asyncio.to_thread(g.lista, 400)
        ultima = int(self.mem.meta("grafo_ordenado_hasta") or 0)
        mayor = max((e["id"] for e in ents), default=0)
        if len(ents) > 1 and mayor > ultima:  # hay entidades nuevas desde la ultima vez
            yo = g.id_usuario()
            r = await self._completar_nube(PROMPT_ORDENAR_GRAFO.format(quien=g.quien_es_quien() or "-",
                                                                     entidades="\n".join(
                f"[{e['id']}] {e['nombre']}{' (EL USUARIO)' if e['id'] == yo else ''} ({e['tipo']}, "
                f"{e['grado']} conexiones)" for e in ents)), 3000)
            d = _leer_objeto(r)
            validos = {e["id"] for e in ents}
            for grupo in d.get("unir") or []:
                with contextlib.suppress(Exception):
                    queda = int(grupo[0])
                    # solo lo que de verdad es lo mismo por su nombre y su tipo, y nunca lo que el usuario dijo
                    # que va separado (el 27/12 el modelo junto 40 nodos de una vez, entre ellos lugares que el
                    # usuario habia dicho que son distintos)
                    otras = [int(x) for x in grupo[1] if int(x) in validos
                             and await asyncio.to_thread(g.se_pueden_unir, queda, int(x))]
                    if queda in validos and otras:
                        rep["unidas"] += await asyncio.to_thread(g.unir, queda, otras)
            for e in d.get("borrar") or []:
                with contextlib.suppress(Exception):
                    # un nodo con nombre propio que un recuerdo nombra no se borra solo (se borraron 45 asi el
                    # 27/12); una palabra suelta en minusculas ("rapido") si puede irse
                    if int(e) in validos and (await asyncio.to_thread(g.palabra_suelta, int(e))
                                              or not await asyncio.to_thread(g.nombrada_en_recuerdos, int(e))) \
                            and await asyncio.to_thread(g.borrar_entidad, int(e)):
                        rep["borradas"] += 1
        sueltas = await asyncio.to_thread(g.aisladas, 60)
        if sueltas:
            conocidas = ", ".join(e["nombre"] for e in g.lista(80))
            texto = "\n".join(f"[{e['id']}] {e['nombre']} ({e['tipo']}): " + " | ".join(
                f"(recuerdo {x['id']}) {x['texto'][:250]}" for x in e["recuerdos"]) for e in sueltas)
            d = _leer_objeto(await self._completar_nube(PROMPT_CONECTAR.format(
                conocidas=conocidas, sueltas=texto), 3000))
            por_nombre = {g_normal(e["nombre"]): e["id"] for e in await asyncio.to_thread(g.lista, 2000)}
            por_nombre.setdefault("usuario", g.id_usuario())
            for rel in d.get("relaciones") or []:
                with contextlib.suppress(Exception):
                    a, b = por_nombre.get(g_normal(str(rel[0]))), por_nombre.get(g_normal(str(rel[2])))
                    # solo si su recuerdo nombra a los dos: una relacion sin evidencia no entra
                    if await asyncio.to_thread(g.conectar_verificada, a, str(rel[1]), b, int(rel[3])):
                        rep["conectadas"] += 1
            ids_sueltas = {e["id"] for e in sueltas}
            for e in d.get("borrar") or []:
                with contextlib.suppress(Exception):
                    # una suelta que un recuerdo sigue nombrando no se borra: se intenta conectar
                    if int(e) in ids_sueltas and await asyncio.to_thread(g.nombrada_en_recuerdos, int(e)):
                        continue
                    if await asyncio.to_thread(g.borrar_entidad, int(e)):
                        rep["borradas"] += 1
            for e in await asyncio.to_thread(g.aisladas, 500):  # lo que quede: por con quien aparece
                if await asyncio.to_thread(g.conectar_por_menciones, e["id"]):
                    rep["conectadas"] += 1
        rep["al_pasado"] = await self._resolver_actuales()
        rep["precisadas"] = await self.precisar_relaciones()
        rep["borradas"] += await asyncio.to_thread(g.limpiar_huerfanas)
        self.mem.meta("grafo_ordenado_hasta", str(mayor))
        await asyncio.to_thread(g.recargar)
        quedan = len(await asyncio.to_thread(g.aisladas, 5000))
        rep["sueltas"] = quedan
        log.info("[grafo] ordenado: %s", rep)
        return rep

    async def _resolver_actuales(self) -> int:
        """Dos direcciones 'actuales' (o dos empleos, dos abogadas): con lo que dijo el usuario y los recuerdos,
        queda una como actual y las demas pasan a historia (vivio_en, trabajo_en...)."""
        g = self.mem.grafo
        grupos = await asyncio.to_thread(g.conflictos)
        if not grupos:
            return 0
        del_usuario = [dict(r) for r in self.mem.db.execute(
            "SELECT texto FROM recuerdos WHERE origen='usuario' OR fijo=1 ORDER BY id DESC LIMIT 60")]
        texto = "\n".join(
            (f"Grupo {i}: quien es hoy el {gr['tipo']} de {gr['quien']}: " if gr.get("hacia") else
             f"Grupo {i}: {gr['quien']} -{gr['tipo']}-> ") + "; ".join(
                f"[{d['id']}] {d['nombre']}{(' (' + d['tipo'] + ')') if gr.get('hacia') else ''} "
                f"(dice: {(d.get('fuentes') or '')[:400]})" for d in gr["destinos"])
            for i, gr in enumerate(grupos[:25]))
        d = _leer_objeto(await self._completar_nube(PROMPT_ACTUAL.format(
            del_usuario="\n".join(f"- {r['texto']}" for r in del_usuario) or "(nada)", grupos=texto), 1500))
        n = 0
        corregidos: set = set()
        for k, cambios in (d.get("corregir") or {}).items():
            with contextlib.suppress(Exception):
                gr = grupos[int(k)]
                for xid, nuevo in cambios.items():
                    x = next(x for x in gr["destinos"] if x["id"] == int(xid))
                    if gr.get("hacia"):
                        n += await asyncio.to_thread(g.retipar, x["id"], x["tipo"], gr["destino"], str(nuevo))
                    else:
                        n += await asyncio.to_thread(g.retipar, gr["origen"], gr["tipo"], x["id"], str(nuevo))
                    corregidos.add((int(k), x["id"]))
        for k, actual in (d.get("actual") or {}).items():
            with contextlib.suppress(Exception):
                gr = grupos[int(k)]
                actual = int(actual)
                if actual not in {x["id"] for x in gr["destinos"]}:
                    continue
                for x in gr["destinos"]:
                    if x["id"] == actual or (int(k), x["id"]) in corregidos:
                        continue
                    if gr.get("hacia"):
                        n += await asyncio.to_thread(g.pasar_a_pasado_hacia, x["id"], x["tipo"], gr["destino"])
                    else:
                        n += await asyncio.to_thread(g.pasar_a_pasado, gr["origen"], gr["tipo"], x["id"])
        return n

    async def investigar_lagunas(self, n: int = 4) -> dict:
        """Lo que falta o no cuadra en su memoria lo busca el mismo en sus cuentas, como si el usuario le
        preguntara; lo que encuentra se aprende (por las herramientas que usa) y lo que no, se le pregunta a el."""
        filas = [dict(r) for r in self.mem.db.execute(
            "SELECT texto FROM recuerdos ORDER BY (origen='usuario' OR fijo=1) DESC, usado DESC LIMIT 220")]
        try:
            ya = json.loads(self.mem.meta("lagunas_buscadas") or "[]")
        except ValueError:
            ya = []
        d = _leer_objeto(await self._completar_nube(PROMPT_LAGUNAS.format(
            ya="; ".join(ya[-40:]) or "(ninguna)", n=n,
            memoria="\n".join(f"- {f['texto'][:300]}" for f in filas)), 1200))
        preguntas = [str(p).strip() for p in (d.get("preguntas") or []) if str(p).strip()][:n]
        encontradas, sin_respuesta = [], []
        for p in preguntas:
            consulta = (p + " (Buscalo tu en sus correos, Drive, calendario, WhatsApp, documentos y cuentas. Si no "
                        "lo encuentras en ningun lado, responde solo: NO ENCONTRADO.)")
            texto = ""
            with contextlib.suppress(Exception):
                async def correr():
                    nonlocal texto
                    async for ev in self.responder(consulta, None, "investigacion"):
                        if ev.get("t") == "fin":
                            texto = ev.get("texto") or ""
                await asyncio.wait_for(correr(), 240)
            if texto and "NO ENCONTRADO" not in texto.upper():
                # lo que vio en sus cuentas ya se aprendio al contestar (con su fuente real); su propia conclusion
                # es un resumen de Halo, no una fuente: no se guarda otra vez
                encontradas.append((p, texto))
            else:
                sin_respuesta.append(p)
        self.mem.meta("lagunas_buscadas", json.dumps((ya + preguntas)[-120:], ensure_ascii=False))
        avisar = getattr(self, "avisar", None)
        if avisar is not None and (encontradas or sin_respuesta):
            mensaje = await self._completar_nube(
                "Eres su asistente personal. Revisaste por tu cuenta lo que faltaba en su memoria. Escribele en "
                "espanol, de tu y breve: por cada punto, en UNA frase, el dato concreto que encontraste (fechas, "
                "estados, montos, quien) y si le toca hacer algo; sin 'reviso tu correo' ni relleno. Al final, en "
                "una frase, lo que no encontraste y pidele que te lo diga si lo sabe.\n\nEncontrado:\n" +
                "\n".join(f"- {p}\n  {t[:1200]}" for p, t in encontradas) +
                "\n\nNo encontrado:\n" + ("\n".join(f"- {p}" for p in sin_respuesta) or "(nada)"), 900)
            if not mensaje.strip():
                mensaje = "\n".join([f"- {p}" for p, _ in encontradas] + [f"- (no lo encontre) {p}"
                                                                          for p in sin_respuesta])
            with contextlib.suppress(Exception):
                await avisar(mensaje.strip(), titulo="🧩 Completé tu memoria", clave=f"lagunas:{time.time():.0f}")
        log.info("[memoria] lagunas: %d encontradas, %d sin respuesta", len(encontradas), len(sin_respuesta))
        return {"encontradas": len(encontradas), "sin_respuesta": sin_respuesta}

    async def _enlazar_mejor(self, recuerdo: int, texto: str):
        """Lo nuevo entra al grafo con el mejor modelo, en lote y reusando los nombres que ya existen; el modelo
        local solo si los de la nube no estan (saca entidades de menos calidad)."""
        hechos = 0
        with contextlib.suppress(Exception):
            hechos = await self.enlazar_pendientes(maximo=48)
        if not hechos:
            await self._enlazar(recuerdo, texto)

    async def _enlazar(self, recuerdo: int, texto: str):
        try:
            await self.mem.grafo.enlazar(recuerdo, texto, self.completar)
            return True
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[grafo] no pude enlazar el recuerdo {recuerdo}: {e}")
            return False

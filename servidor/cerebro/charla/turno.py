"""Contestar una pregunta, paso a paso."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, AsyncIterator

from .. import agente as agente_mod
from .. import boveda as boveda_mod
from .. import calculo, costo_cero, documentos, por_pregunta, selector
from .. import conocimiento as conocimiento_mod
from .. import papeles as papeles_mod
from ..celular_agente import PIDE_CELULAR
from ..herramientas import (
    NECESITA_EXPEDIENTE,
    NECESITA_FINANZAS,
    NECESITA_GOOGLE,
    NECESITA_INTERNET,
    NECESITA_TELEFONO,
    PIDE_SU_DIA,
    PREGUNTA_POR_ALGUIEN,
    SOBRE_SUS_DOCUMENTOS,
)
from ..memoria import SIN_DATOS
from ..tareas import lanzar
from ..verdad import sin_respaldo
from .filtros import SinCodigo, SinNegritas, SinRelleno, _con_respaldo_propio, aviso_si_tarda
from .patrones import (
    CHARLA,
    DISCORD_RESUMEN,
    ENSENA,
    ESCRIBE_CORREO,
    GRUPOS_WA,
    MANDA_WA,
    MI_PARIENTE,
    NUEVA_REGLA,
    ORIGENES_CACHE,
    OTRA_APP,
    PERSONAL,
    PIDE_ADJUNTOS,
    PIDE_CODIGO,
    PIDE_CONSEJO,
    PIDE_CORREOS,
    PIDE_LIBRE,
    PIDE_WA,
    PREGUNTA_DE_HECHOS,
    QUIEN_WA,
    SOBRE_EL_DOCUMENTO,
    SOBRE_LA_CHARLA,
    SOBRE_MI,
    SUS_GRUPOS,
    TUYO,
    hora_o_fecha,
    pide_resumen_grupos,
    pide_saldo,
    plano,
    saludo_corto,
)
from .textos import DE_FONDO, NO_LO_TENGO, SE_CORTO
from .utiles import _medido, _merece_revision

log = logging.getLogger("cerebro")


@dataclass
class Turno:
    """Una pregunta y todo lo que se va sabiendo de ella hasta contestarla."""
    pregunta: str
    foto: bytes | None
    origen: str
    proveedor: str | None
    adjunto: dict | None
    listo: bool = False  # ya se contesto: no siguen los demas pasos
    archivos: Any = None
    ensenado: Any = None
    formato: Any = None
    habla_de_ti: Any = None
    leido: Any = None
    mejor: Any = None
    mensajes: Any = None
    ms_contexto: Any = None
    nombre: Any = None
    p: Any = None
    p_plano: Any = None
    partes: Any = None
    primer: Any = None
    a_medias: bool = False  # actuo y se corto: lo que se entrega es el aviso de que lo revise
    primer_sin_cortes: bool = True  # False: la respuesta no es del modelo que empezo (no sirve para medirlo)
    respuesta: Any = None
    ruta_foto: Any = None
    sobre_ti: Any = None
    t0: Any = None
    tipo: Any = None
    umbral: Any = None
    usa_herr: Any = None
    wa: Any = None
    web: Any = None


class Responder:
    async def responder(self, pregunta: str, foto: bytes | None = None, origen: str = "telefono",
                        proveedor: str | None = None, adjunto: dict | None = None) -> AsyncIterator[dict]:
        """Genera eventos: {"t":"delta","texto"} ... {"t":"fin","texto","proveedor","ms"}
        Boveda: lo que dices que es secreto (contrasena, cuenta, tarjeta, numero de identidad) se guarda cifrado y
        ningun modelo lo ve (ni Claude ni el local): ven un marcador. El valor real solo aparece en lo que te
        llega a ti; el historial y la memoria guardan el marcador."""
        from ..memoria import PRUEBA
        if origen == "prueba":
            # medir como si fuera el telefono (mismas rutas y modelos), sin guardar ni aprender nada
            PRUEBA.set(True)
            origen = "telefono"
        self._aprender_de_queja(pregunta, origen)
        b = getattr(self, "boveda", None)
        if b is None:
            async for ev in self._responder(pregunta, foto, origen, proveedor, adjunto):
                yield ev
            return
        try:
            pregunta, _ = b.tapar_nuevos(unicodedata.normalize("NFC", pregunta or ""), "dicho en el chat", "chat")
            if adjunto and adjunto.get("texto"):
                adjunto = {**adjunto, "texto": b.tapar_nuevos(adjunto["texto"], adjunto.get("nombre") or "archivo",
                                                               "documento")[0]}
        except Exception as e:
            log.warning("[boveda] no pude proteger la pregunta: %s", e.__class__.__name__)
        destapar = boveda_mod.Destapador(b)
        async for ev in self._responder(pregunta, foto, origen, proveedor, adjunto):
            if ev.get("t") == "reinicia":
                destapar = boveda_mod.Destapador(b)  # lo que guardaba era de la respuesta cortada
            if ev.get("t") == "delta":
                ev = {**ev, "texto": destapar(ev.get("texto", ""))}
                if not ev["texto"]:
                    continue
            elif ev.get("t") == "fin":
                if cola := destapar.final():
                    yield {"t": "delta", "texto": cola}
                ev = {**ev, "texto": b.destapar(ev.get("texto", ""))}
            yield ev

    async def _whatsapp_contexto(self, pregunta: str, origen: str = "telefono") -> dict:
        """Lo que hay en tu WhatsApp para contestar: el chat de quien nombras, o los que no has leido."""
        from ..whatsapp import RESUMEN_HABLADO, formatear_chats, formatear_mensajes
        wa = self.whatsapp
        m = QUIEN_WA.search(pregunta)
        nombre = m.group(1).strip() if m else None
        r = MI_PARIENTE.search(plano(pregunta).lower())
        if not nombre and r:  # "mi esposa" -> su nombre, segun tu memoria
            nombre = self.mem.grafo.quien_es(r.group(1))
        if not nombre and GRUPOS_WA.search(plano(pregunta).lower()):
            # "¿que se hablo en mis grupos?": el resumen de la manana + solo lo nuevo (en llamada, al instante)
            w = getattr(self.herramientas, "whisper", None)
            transcribir = (lambda pcm: w.transcribir(pcm, idioma=None)) if w is not None else None
            general = pide_resumen_grupos(pregunta)
            if general and origen in ("telefono", "web"):
                # se muestra tal cual: ya esta resumido por ideas; otro modelo volvia a contar los mensajes uno por uno
                if listo := await wa.dia.para_leer(transcribir):
                    return {"nombre": "WhatsApp: tus grupos", "origen": "whatsapp", "directo": listo, "texto": listo}
            texto = await wa.dia.al_dia(transcribir, rapido=origen == "llamada", segundos=75, crudo=not general)
            return {"nombre": "WhatsApp: tus grupos", "origen": "whatsapp",
                    "texto": ("En espanol. " + RESUMEN_HABLADO + " Si ya hay un resumen de la manana, no lo repitas "
                              "entero: una frase y el enfasis en lo nuevo. Sin repasar respuestas anteriores.\n\n"
                              + (texto or "No hay mensajes sin leer en sus grupos de WhatsApp hoy."))}
        if nombre:
            datos = await wa.leer(nombre, 25)
            return {"nombre": f"WhatsApp: {datos.get('chat') or nombre}", "origen": "whatsapp",
                    "texto": formatear_mensajes(datos)}
        chats = await wa.chats(solo_sin_leer=True, cantidad=12)
        if not chats:
            return {"nombre": "WhatsApp", "origen": "whatsapp", "texto": "No hay mensajes sin leer en WhatsApp. "
                    "Chats recientes:\n" + formatear_chats(await wa.chats(cantidad=10))}
        # "resumen de lo que no he visto": lo de sus grupos (leido a fondo, con audios) + lo que le escribieron a el
        directos = [c for c in chats if not c.get("grupo")]
        partes = []
        if any(c.get("grupo") for c in chats):
            w = getattr(self.herramientas, "whisper", None)
            transcribir = (lambda pcm: w.transcribir(pcm, idioma=None)) if w is not None else None
            with contextlib.suppress(Exception):
                partes.append("Sus grupos:\n" + (await wa.dia.al_dia(transcribir, rapido=origen == "llamada",
                                                                    segundos=75)
                                                  or "nada nuevo"))
        if directos:
            partes.append("Mensajes que le escribieron a el directamente (aqui si importa quien, en una frase):\n"
                          + formatear_chats([{**c, "nombre": c["nombre"] if not re.match(r"^\+?[\d\s().-]{7,}$",
                                                                                     c["nombre"]) else "un numero que no tiene guardado"}
                                             for c in directos]))
        return {"nombre": "WhatsApp: lo que no ha visto", "origen": "whatsapp",
                "texto": "En espanol. " + RESUMEN_HABLADO + "\n\n" + "\n\n".join(partes)}

    async def _responder(self, pregunta: str, foto: bytes | None = None, origen: str = "telefono",
                         proveedor: str | None = None, adjunto: dict | None = None) -> AsyncIterator[dict]:
        por_pregunta.empezar()
        c = Turno(pregunta=pregunta, foto=foto, origen=origen, proveedor=proveedor, adjunto=adjunto)
        c.t0 = time.perf_counter()
        self._saber_general = False
        self._memoria_basta = False
        self._vec_pregunta = None  # el vector de la pregunta (lo calcula la cache; la busqueda lo reusa)
        self._nota_oro = ""
        self._agente_hizo = None  # lo que costo averiguar (planes, consultas, segundos), si el agente trabajo
        self._usadas = []  # herramientas que uso el modelo en esta respuesta
        self._etapas = {}  # ms de cada etapa de esta pregunta (embedding, busqueda, web, bancos, calendario)
        self._t_inicio = time.perf_counter()
        self._origen = c.origen
        if c.origen not in DE_FONDO:
            self.ocupado(c.origen)  # tu pregunta tiene prioridad sobre aprender
        c.pregunta = unicodedata.normalize("NFC", c.pregunta.strip())
        if c.adjunto and not c.pregunta:
            c.pregunta = ("Revisa estos archivos: qué es cada uno, lo importante, si algo no cuadra, cómo se "
                        "relaciona con mi vida y qué tengo que hacer." if c.adjunto.get("varios") else
                        "¿Qué es este documento? Resúmelo y dime si tengo que hacer algo.")
        if not c.pregunta and c.foto:
            c.pregunta = "¿Qué es esto?"
        c.formato = documentos.formato_pedido(c.pregunta)  # "hazme un pdf / word ..."
        c.wa = getattr(self, "whatsapp", None)
        c.p_plano = plano(c.pregunta).lower()
        for fase in (self._al_instante, self._traer_datos, self._pendiente_o_comando, self._mirar_memoria,
                     self._elegir_y_preparar, self._hablar, self._comprobar, self._entregar):
            async with contextlib.aclosing(fase(c)) as eventos:
                async for e in eventos:
                    yield e
            if c.listo:
                return

    async def _al_instante(self, c: Turno) -> AsyncIterator[dict]:
        """Lo que se contesta sin modelo: la hora, un saludo, el celular, reglas, datos fijos, cuentas y lo ya sabido."""
        if c.adjunto is None and not c.foto and (hora := hora_o_fecha(c.p_plano)):
            # "¿que hora es?" / "¿que dia es hoy?": lo sabe la PC, al instante (nunca se busca en internet)
            self.mem.guardar_intercambio(c.pregunta, hora, c.origen, "reloj", None, 0)
            yield {"t": "delta", "texto": hora}
            yield {"t": "fin", "texto": hora, "proveedor": "reloj", "ms": int((time.perf_counter() - c.t0) * 1000)}
            c.listo = True
            return
        if c.adjunto is None and not c.foto and (corto := saludo_corto(c.p_plano)):
            # acuerdo: si te saluda o pregunta si lo oyes, contesta corto y espera (el modelo agregaba "¿en que te
            # puedo ayudar?")
            yield {"t": "delta", "texto": corto}
            yield {"t": "fin", "texto": corto, "proveedor": "saludo", "ms": int((time.perf_counter() - c.t0) * 1000)}
            c.listo = True
            return
        agente = getattr(self, "agente_celular", None)
        if (c.adjunto is None and not c.foto and agente is not None and PIDE_CELULAR.search(c.p_plano)
                and len(c.pregunta) < 500 and not c.p_plano.startswith("resultado de la consulta")
                and self._con_telefono()):
            # "en mi celular abre Uber y..." : la PC maneja el telefono paso a paso (lo delicado te lo pregunta)
            yield {"t": "herramienta", "nombre": "celular"}
            yield {"t": "delta", "texto": "Lo hago en tu celular… ", "espera": True}
            c.respuesta = await agente.hacer(c.pregunta)
            self.mem.guardar_intercambio(c.pregunta, c.respuesta, c.origen, "celular", None, 0)
            yield {"t": "delta", "texto": c.respuesta}
            yield {"t": "fin", "texto": c.respuesta, "proveedor": "celular",
                   "ms": int((time.perf_counter() - c.t0) * 1000)}
            c.listo = True
            return
        c.ensenado = False
        if c.adjunto is None and not c.foto and c.origen != "investigacion":
            # nueva regla para tu memoria ("regla: ..."): se guarda y se revisa toda la memoria con ella
            m_regla = NUEVA_REGLA.match(c.p_plano)
            if m_regla:
                regla = c.pregunta[m_regla.end():].strip(" :,.-") or c.pregunta
                lista = self.cfg["memoria"].setdefault("reglas_usuario", [])
                if regla not in lista:
                    lista.append(regla)
                    self.cfg.guardar()
                t = asyncio.create_task(self.auditar_memoria(todo=True, buen_modelo=True))
                self._tareas.add(t)
                t.add_done_callback(self._tareas.discard)
                c.respuesta = (f"Listo, agregué la regla: \"{regla}\". Ya estoy revisando toda tu memoria con ella; "
                             "lo que la rompa se corrige y te dejo el informe en Memoria > Salud.")
                self.mem.guardar_intercambio(c.pregunta, c.respuesta, c.origen, "reglas", None, 0)
                yield {"t": "delta", "texto": c.respuesta}
                yield {"t": "fin", "texto": c.respuesta, "proveedor": "reglas",
                       "ms": int((time.perf_counter() - c.t0) * 1000)}
                c.listo = True
                return
            # "¿donde estan mis llaves?": lo ultimo que vio la camara de los lentes (si reconocer objetos esta encendido)
            if (obj := getattr(self, "objetos", None)) is not None:
                visto = None
                with contextlib.suppress(Exception):
                    visto = await asyncio.to_thread(obj.responder, c.pregunta)
                    # lo que se presento en el recorrido por la casa: el termostato no se mueve
                    casa = await asyncio.to_thread(obj.casa.responder, c.pregunta) if getattr(obj, "casa", None) is not None else None
                    if casa and not (visto and re.search(r"\ben (?:la|el|los|las|tu|tus) ", visto.replace("sobre", ""))):
                        visto = casa + (" " + visto if visto else "")
                if visto:
                    self.mem.guardar_intercambio(c.pregunta, visto, c.origen, "objetos vistos", None, 0)
                    yield {"t": "delta", "texto": visto}
                    yield {"t": "fin", "texto": visto, "proveedor": "objetos vistos",
                           "ms": int((time.perf_counter() - c.t0) * 1000)}
                    c.listo = True
                    return
            self._con_lentes = c.origen == "halo" and bool((getattr(getattr(self, "objetos", None), "emulador", None) or type("", (), {"celular": {}})).celular.get("conectado"))
            # con la camara encendida: "esto es la cocina", "esto es el termostato", "empieza el recorrido"
            if (oc := getattr(self, "orden_camara", None)) is not None:
                hecho_ = None
                try:
                    hecho_ = await oc(c.pregunta, c.origen)
                except Exception as e:  # noqa: BLE001
                    log.warning("[camara] %s", str(e)[:200])
                if hecho_:
                    self.mem.guardar_intercambio(c.pregunta, hecho_, c.origen, "camara", None, 0)
                    yield {"t": "delta", "texto": hecho_}
                    yield {"t": "fin", "texto": hecho_, "proveedor": "camara", "ms": int((time.perf_counter() - c.t0) * 1000)}
                    c.listo = True
                    return
            # "lee esto", "¿que dice este papel?" con los lentes encendidos: una foto grande ahora mismo
            if (pap := getattr(self, "papeles", None)) is not None and pap.emulador is not None and pap.emulador.celular["conectado"] \
                    and papeles_mod.LEE_ESTO.match(papeles_mod.plano(c.pregunta)):
                yield {"t": "herramienta", "nombre": "camara"}
                leido_ = await pap.leer_ahora()
                texto = (f"Listo, ya la leí: {pap.frase(leido_)}. {leido_['resumen']}".strip() if leido_ else (pap.aviso or "No pude leer ese papel") + ".")
                self.mem.guardar_intercambio(c.pregunta, texto, c.origen, "camara", None, 0)
                yield {"t": "delta", "texto": texto}
                yield {"t": "fin", "texto": texto, "proveedor": "camara", "ms": int((time.perf_counter() - c.t0) * 1000)}
                c.listo = True
                return
            # datos fijos (como se llama tu hijo, tu esposa, tu): al instante, de tu memoria, sin modelo
            rapido = self.dato_fijo(c.p_plano)
            if rapido:
                self.mem.guardar_intercambio(c.pregunta, rapido, c.origen, "memoria", None, 0)
                yield {"t": "delta", "texto": rapido}
                yield {"t": "fin", "texto": rapido, "proveedor": "memoria",
                       "ms": int((time.perf_counter() - c.t0) * 1000)}
                c.listo = True
                return
            # ordenes simples al instante, sin modelo: cuentas, dias que faltan, "llevame a ..."
            from .. import atajos
            directo, quien = atajos.cuenta(c.pregunta) or atajos.dias_faltan(c.pregunta), "calculo"
            if not directo and (bv := getattr(self, "boveda", None)) is not None:
                with contextlib.suppress(Exception):
                    if (directo := atajos.boveda_cuantos(c.pregunta, bv.lista())):
                        quien = "boveda"
            if not directo and (fic := getattr(self, "fichas", None)) is not None:
                with contextlib.suppress(Exception):
                    if (directo := atajos.ficha(c.pregunta, fic.lista())):
                        quien = "fichas"
            if not directo and atajos.pide_proximos(c.pregunta)[0]:
                with contextlib.suppress(Exception):
                    from .. import plazos as _pl
                    if (directo := atajos.proximos(c.pregunta, _pl.leer_recuerdos(self.mem))):
                        quien = "memoria"
            lugar = None if directo else atajos.destino(c.pregunta)
            if lugar and self.herramientas is not None and self._con_telefono():
                yield {"t": "herramienta", "nombre": "navegar"}
                directo, quien = await self.herramientas.ejecutar("navegar", {"destino": lugar}), "celular"
            if directo:
                self.mem.guardar_intercambio(c.pregunta, directo, c.origen, quien, None, 0)
                yield {"t": "delta", "texto": directo}
                yield {"t": "fin", "texto": directo, "proveedor": quien,
                       "ms": int((time.perf_counter() - c.t0) * 1000)}
                c.listo = True
                return
            # lo mismo que ya reviso en tus cuentas hace poco (banco, correo, Drive): al instante, diciendo de cuando es
            from .. import ya_revisado
            if c.origen in ("telefono", "voz", "llamada", "halo", "reloj") and \
                    (previa := ya_revisado.buscar(self.mem.carpeta, c.pregunta)):
                texto = (f"{previa['texto'].rstrip()}\n\n(Lo revisé {ya_revisado.hace(previa['ts'])}; si quieres lo miro "
                         f"de nuevo.)" if c.origen not in ("voz", "llamada", "halo") else
                         f"{previa['texto'].rstrip()} Lo revisé {ya_revisado.hace(previa['ts'])}.")
                self.mem.guardar_intercambio(c.pregunta, texto, c.origen, "ya revisado", None, 0)
                yield {"t": "delta", "texto": texto}
                yield {"t": "fin", "texto": texto, "proveedor": f"ya revisado ({previa.get('proveedor', '')})",
                       "ms": int((time.perf_counter() - c.t0) * 1000)}
                c.listo = True
                return
            # lo tuyo que ya contesto solo con tu memoria y cuyos recuerdos no cambiaron: al instante, sin modelo
            if c.origen in ORIGENES_CACHE and self.cfg["memoria"].get("cache_respuestas", True):
                with contextlib.suppress(Exception):
                    from .. import automejora
                    hit, self._vec_pregunta = await automejora.buscar_cache(self.mem, c.pregunta)
                    if hit:
                        texto = hit["texto"]
                        ms_hit = int((time.perf_counter() - c.t0) * 1000)
                        self.mem.guardar_intercambio(c.pregunta, texto, c.origen, "memoria (al instante)", None, ms_hit)
                        yield {"t": "delta", "texto": texto}
                        yield {"t": "fin", "texto": texto, "proveedor": "memoria (al instante)", "auto": "personal",
                               "ms": ms_hit, "etapas": {"cache": ms_hit}}
                        c.listo = True
                        return

    async def _traer_datos(self, c: Turno) -> AsyncIterator[dict]:
        """Lo que hay que leer antes de contestar: papeles, WhatsApp, Discord, correo o un documento."""
        self._papel = None  # "¿cuanto fue el total de la factura que te mostre?": lo que leyo la camara
        if (pap := getattr(self, "papeles", None)) is not None and not c.foto and not c.adjunto:
            with contextlib.suppress(Exception):
                hoja = await asyncio.to_thread(self.objetos.ultima_hoja) if getattr(self, "objetos", None) is not None else 0.0
                self._papel = (c.pregunta, *await asyncio.to_thread(pap.contexto, c.pregunta, hoja))
        papel_claro = bool(self._papel and self._papel[2])  # va con el papel, no con otro documento guardado
        if c.adjunto is None and not c.foto and not papel_claro and c.origen != "investigacion" and ENSENA.search(c.p_plano):
            # "correccion: mi hijo se llama X sin acentos": se cambia en su memoria YA (con el mejor modelo) y la
            # respuesta dice exactamente que cambio. Antes quedaba para "aprender luego" con el modelo local, que
            # no veia diferencia entre "Pérez" y "Perez" y no cambiaba nada.
            try:
                cambios = await asyncio.wait_for(self.corregir_ya(c.pregunta, c.origen), 30)
            except Exception as e:
                log.warning("[memoria] correccion: %s", str(e)[:200])
                cambios = None
            if cambios is not None:
                c.ensenado = True
                c.adjunto = {"nombre": "Tu memoria", "origen": "memoria", "texto": cambios}
        if (c.adjunto is None and not c.foto and c.wa is not None and c.wa.conf.get("activo")
                and (PIDE_WA.search(c.p_plano) or (SUS_GRUPOS.search(c.p_plano) and not OTRA_APP.search(c.p_plano)))
                and not MANDA_WA.search(c.p_plano)):
            # "¿que me escribio Ana por WhatsApp?": se lee en el navegador propio de la PC (fiable)
            yield {"t": "herramienta", "nombre": "whatsapp"}
            yield {"t": "delta", "texto": "Reviso tu WhatsApp… ", "espera": True}
            try:
                c.adjunto = await self._whatsapp_contexto(c.pregunta, c.origen)
            except Exception as e:
                log.warning("[whatsapp] %s", e)
                c.adjunto = {"nombre": "WhatsApp", "origen": "whatsapp",
                           "texto": "[NOTA INTERNA, no la repitas] No se pudo leer WhatsApp ahora. Dile en una "
                                    "frase normal que no le cargo el WhatsApp y que lo revisas en un ratito."}
        dc = getattr(self.herramientas, "discord", None) if self.herramientas is not None else None
        if c.adjunto and c.adjunto.get("directo") and not DISCORD_RESUMEN.search(c.p_plano):
            texto = c.adjunto["directo"]
            self._doc = {"adjunto": {**c.adjunto, "directo": None}, "formato": None, "pregunta": c.pregunta}
            ms_ = int((time.perf_counter() - c.t0) * 1000)
            self.mem.guardar_intercambio(c.pregunta, texto, c.origen, "tus grupos", None, ms_)
            yield {"t": "delta", "texto": texto}
            yield {"t": "fin", "texto": texto, "proveedor": "tus grupos", "ms": ms_}
            c.listo = True
            return
        if (not c.foto and dc is not None and dc.configurado and DISCORD_RESUMEN.search(c.p_plano)
                and (c.adjunto is None or c.adjunto.get("origen") == "whatsapp")):
            # "resumen de discord" / "¿que hay nuevo en discord?": todo lo nuevo de tus servidores, leido entero
            yield {"t": "herramienta", "nombre": "discord"}
            try:
                nuevo = await asyncio.wait_for(dc.lo_nuevo(), 90)
            except Exception as e:
                log.warning("[discord] lo nuevo: %s", str(e)[:200])
                nuevo = "[NOTA INTERNA, no la repitas] No se pudo leer Discord ahora; dilo en una frase."
            from ..whatsapp import RESUMEN_HABLADO
            texto_dc = ("Discord, lo nuevo en sus servidores desde el ultimo resumen (mensajes en ingles: cuentalo en "
                        "espanol; aqui si puedes decir quien lo dijo cuando es alguien del equipo):\n" + nuevo)
            if c.adjunto is None:
                c.adjunto = {"nombre": "Discord: lo nuevo", "origen": "discord",
                           "texto": "En espanol. " + RESUMEN_HABLADO + "\n\n" + texto_dc}
            else:
                c.adjunto = {**c.adjunto, "nombre": c.adjunto["nombre"] + " y Discord",
                           "texto": c.adjunto["texto"] + "\n\n" + texto_dc}
        if (c.adjunto is None and not c.foto and self.herramientas is not None and self.herramientas.google.conectada
                and PIDE_ADJUNTOS.search(plano(c.pregunta).lower())):
            # "abre los adjuntos del correo de Acme": lo hace el codigo (fiable) y el modelo solo explica
            yield {"t": "herramienta", "nombre": "gmail_adjuntos"}
            yield {"t": "delta", "texto": "Bajo los adjuntos… ", "espera": True}
            try:
                c.adjunto, foto_adj = await self._adjuntos_de_correo(c.pregunta)
                c.foto = c.foto or foto_adj
            except Exception as e:
                log.warning("[adjuntos] %s", e)
                c.adjunto = {"nombre": "correo", "texto": f"(No se pudieron bajar los adjuntos: {e})"}
        if (c.adjunto is None and not c.foto and self.herramientas is not None and self.herramientas.google.conectada
                and PIDE_CORREOS.search(c.p_plano) and not ESCRIBE_CORREO.search(c.p_plano)
                and not PIDE_ADJUNTOS.search(c.p_plano)):
            # "¿tengo correos nuevos importantes?": el codigo trae los correos sin leer y el modelo solo resume
            yield {"t": "herramienta", "nombre": "gmail_buscar"}
            yield {"t": "delta", "texto": "Reviso tu correo… ", "espera": True}
            try:
                lista = await self.herramientas.ejecutar("gmail_buscar", {
                    "consulta": "in:inbox is:unread newer_than:3d -category:promotions -category:social",
                    "cantidad": 10})
                c.adjunto = {"nombre": "Correos sin leer (ultimos 3 dias)", "origen": "correo", "texto": lista}
            except Exception as e:
                log.warning("[correo] %s", e)
                c.adjunto = {"nombre": "correo", "origen": "correo", "texto": f"(No pude revisar el correo: {e})"}
        # el documento que te acabo de leer sigue "en la mesa": "revisalo completo", "¿que dice de la audiencia?"
        # se contestan con el documento, no de memoria
        activo = getattr(self, "_doc_activo", None) if not SIN_DATOS.get() else None
        if c.adjunto is not None and c.adjunto.get("origen") not in ("whatsapp", "correo", "biblioteca"):
            self._doc_activo = {"adjunto": c.adjunto, "t": time.time()}
        elif (c.adjunto is None and not c.foto and not papel_claro and activo and time.time() - activo["t"] < 1800
              and (time.time() - activo["t"] < 300 or SOBRE_EL_DOCUMENTO.search(c.p_plano))):
            c.adjunto = dict(activo["adjunto"], seguimiento=True)
            activo["t"] = time.time()
        if c.adjunto is None and not c.foto and not papel_claro and SOBRE_SUS_DOCUMENTOS.search(c.p_plano):
            # "¿que dice el FOIA de mi audiencia?": las paginas que importan de TODOS sus documentos guardados
            vec = await self.vector_de_pregunta(c.pregunta)
            seleccion = await asyncio.to_thread(self.buscar_en_biblioteca, c.pregunta, vector=vec)
            if seleccion:
                c.adjunto = {"nombre": "tus documentos guardados", "origen": "biblioteca", "texto": seleccion}
        self._doc = {"adjunto": c.adjunto, "formato": c.formato, "pregunta": c.pregunta}
        if self.herramientas is not None:
            self.herramientas.registro = []  # lo que consulte para contestar (correos, chats, agenda)
            self.herramientas.vistos = []  # y todo lo que leyo (internet incluido), para revisar la respuesta
            self.herramientas.asistida = []
        c.ruta_foto = await asyncio.to_thread(self.mem.guardar_foto, c.foto) if c.foto else None

    async def _pendiente_o_comando(self, c: Turno) -> AsyncIterator[dict]:
        """Un si o un no a algo que espera permiso, o una orden sobre la memoria."""
        from ..memoria import PRUEBA
        # "si" / "no" a algo que quedo pendiente (enviar un mensaje, llamar...): lo resuelve el codigo, al instante
        # una pregunta de prueba de la PC no es tu respuesta: no puede contestar ni cancelar lo que espera tu "si"
        if self.herramientas is not None and self.herramientas.pendiente and not PRUEBA.get():
            self.herramientas.seguir = None
            hecho = await self.herramientas.confirmar(c.pregunta)
            seguir, self.herramientas.seguir = self.herramientas.seguir, None
            if hecho is not None and seguir and seguir[0]:
                # dijo que si a un boton o a un dato en una pagina, y se hizo: no se queda en "listo", se termina la consulta original
                yield {"t": "delta", "texto": "Listo, sigo con la consulta… ", "espera": True}
                original = seguir[0]
                c.pregunta = (f"{original}\n\n(Con mi permiso ya se hizo ese paso. {seguir[1][:1500]}\nSigue la consulta "
                            "con navegar_web SOBRE LA PAGINA ABIERTA (sin url, sin volver a abrir la direccion) hasta "
                            "tener la respuesta, y contestame lo que dice la pagina.)")
                self.herramientas.registro = []
                hecho = None
                continuar_consulta = True
            else:
                continuar_consulta = False
            if hecho is not None and not continuar_consulta:
                self.mem.guardar_intercambio(c.pregunta, hecho, c.origen, "celular", c.ruta_foto, 0)
                yield {"t": "delta", "texto": hecho}
                yield {"t": "fin", "texto": hecho, "proveedor": "celular",
                       "ms": int((time.perf_counter() - c.t0) * 1000)}
                c.listo = True
                return

        comando = await self._comando(c.pregunta)
        if comando is not None:
            self.mem.guardar_intercambio(c.pregunta, comando, c.origen, "memoria", c.ruta_foto, 0)
            yield {"t": "delta", "texto": comando}
            yield {"t": "fin", "texto": comando, "proveedor": "memoria", "ms": 0}
            c.listo = True
            return

    async def _mirar_memoria(self, c: Turno) -> AsyncIterator[dict]:
        """Que sabe ya la memoria y si hace falta averiguar mas."""
        c.tipo = None
        # primero la memoria (~15 ms): si ya sabe la respuesta con mucha seguridad, la pregunta es sobre ti
        # (no hace falta internet) y el resultado se reusa para el contexto
        t_mem = time.perf_counter()
        self._etapas["antes_de_memoria"] = int((t_mem - getattr(self, "_t_inicio", t_mem)) * 1000)
        self._previos = (c.pregunta, *await self.mem.buscar_hibrido(
            c.pregunta, k=int(self.cfg["memoria"].get("recuerdos_por_pregunta", 6)), vec=self._vec_pregunta))
        if self._vec_pregunta is None and (uv := getattr(self.mem, "ultimo_vec", None)) and uv[0] == c.pregunta.strip():
            self._vec_pregunta = uv[1]  # solo si es el de ESTA pregunta (el fondo tambien busca)
        self.ms_busqueda = int((time.perf_counter() - t_mem) * 1000)
        self._etapas["memoria"] = self.ms_busqueda
        self._etapas["embedding"] = int(getattr(self.mem, "ms_embedding", 0))
        c.mejor = max((r.get("similitud", 0) for r in self._previos[1]), default=0)
        # si el mejor recuerdo trae todas las palabras de la pregunta, la memoria ya lo sabe (cuenta como seguro)
        if getattr(self.mem, "completo_top", None) in {r["id"] for r in self._previos[1][:3]}:
            c.mejor = max(c.mejor, 0.85)
        # "sobre ti" solo si la pregunta habla de ti o de alguien/algo de tu vida; si no, hace falta casi certeza
        # ("¿cual es la capital de Australia?" se parecia a un recuerdo y se contestaba como dato tuyo, con nota)
        c.umbral = float(self.cfg["memoria"].get("similitud_sobre_ti", 0.6))
        c.habla_de_ti = bool(TUYO.search(plano(c.pregunta).lower()) or selector.primera_persona(c.pregunta))
        if not c.habla_de_ti:
            with contextlib.suppress(Exception):
                # nombre completo de alguien/algo de tu vida, o un nombre propio (con mayuscula) que sea parte de uno;
                # "capital" en minuscula no es "Capital Springfield"
                propios = " ".join(w for w in re.findall(r"\w+", c.pregunta)[1:] if w[:1].isupper())
                c.habla_de_ti = bool(self.mem.grafo.en_texto(c.pregunta, parciales=False)
                                   or (propios and self.mem.grafo.en_texto(propios)))
        c.sobre_ti = c.mejor >= (c.umbral if c.habla_de_ti else max(c.umbral, 0.85))
        if not c.sobre_ti and c.habla_de_ti and c.mejor >= agente_mod.MEMORIA_CLARA:
            with contextlib.suppress(Exception):
                from .. import automejora
                # esta clase de pregunta se busco en internet sin hacer falta (lo vio la reflexion nocturna)
                c.sobre_ti = automejora.evitar_web(self.mem, c.pregunta)
        # "¿y la cosa esa de cargar el telefono, donde quedo?": se contesta con lo que vio la camara, sin internet ni agente
        self._camara = None
        if (obj := getattr(self, "objetos", None)) is not None and not c.foto and not c.adjunto:
            with contextlib.suppress(Exception):
                self._camara = (c.pregunta, *await asyncio.to_thread(obj.contexto, c.pregunta))
        por_camara = bool(self._camara and self._camara[2] and not NECESITA_GOOGLE.search(c.pregunta)
                          and not NECESITA_FINANZAS.search(c.pregunta)) or bool(
                              self._papel and self._papel[2] and not PIDE_WA.search(c.p_plano)
                              and not re.search(r"\b(correo|email|mail|gmail|banco)\b", c.p_plano.lower()))
        if por_camara:
            c.habla_de_ti = c.sobre_ti = True
        # lo tuyo que ya esta escrito en un recuerdo (palabra por palabra) se contesta con la memoria: sin planear ni
        # buscar en internet ("¿donde queda la oficina de mi trabajo?" tardaba 30-80 s con similitud 0.30)
        self._memoria_basta = False
        if (c.habla_de_ti and not por_camara and not agente_mod.es_fresco(c.pregunta) and not NECESITA_GOOGLE.search(c.pregunta)
                and not NECESITA_FINANZAS.search(c.pregunta) and not c.foto and not c.adjunto and not c.formato):
            with contextlib.suppress(Exception):
                if conocimiento_mod.memoria_contesta(c.pregunta, [r["texto"] for r in self._previos[1][:8]]):
                    c.mejor = max(c.mejor, agente_mod.MEMORIA_CLARA + 0.1)
                    # ya esta en su memoria: se contesta con ella, sin buscar antes ni dejar que el modelo busque
                    # (el modelo buscaba la direccion por su cuenta: 18 s esperando a Brave/DuckDuckGo)
                    c.sobre_ti = self._memoria_basta = True
        if (c.adjunto is None and not c.foto and not c.formato and not por_camara and self.herramientas is not None
                and c.origen != "investigacion" and self.cfg["modelo"].get("agente", True)
                and agente_mod.vale_investigar(c.pregunta, c.mejor) and not calculo.resolver(c.pregunta)
                and not ((pide_saldo(c.p_plano) or PIDE_LIBRE.search(c.p_plano.lower())) and self._finanzas() is not None)):
            # pregunta de tu vida que pide averiguar: planea, busca a la vez, revisa y repite hasta saberlo
            memoria = "\n".join(f"- {r['texto']}" for r in self._previos[1][:8])
            if self._previos[2]:
                memoria += "\n" + "\n".join(f"- {x}" for x in self._previos[2][:6])
            self.herramientas.registro = []
            self.herramientas.pregunta = c.pregunta
            avisado = False
            t_agente = time.perf_counter()
            try:
                async for ev in agente_mod.Agente(self).investigar(c.pregunta, c.origen, memoria):
                    if ev["t"] == "informe":
                        self._agente_hizo = ev.get("hizo")
                        if ev["texto"]:
                            c.adjunto = {"nombre": "Lo que averigüé", "origen": "agente", "texto": ev["texto"]}
                        continue
                    if not avisado:
                        avisado = True
                        if c.origen == "llamada":
                            if espera := self._espera_llamada():
                                yield {"t": "delta", "texto": espera, "espera": True}
                        else:
                            yield {"t": "delta", "texto": "Lo averiguo… ", "espera": True}
                    yield ev
            except Exception as e:
                log.warning("[agente] %s: %s", e.__class__.__name__, str(e)[:200])
            if c.adjunto is not None:
                self._doc = {"adjunto": c.adjunto, "formato": c.formato, "pregunta": c.pregunta}
            self._etapas["agente"] = int((time.perf_counter() - t_agente) * 1000)

    async def _elegir_y_preparar(self, c: Turno) -> AsyncIterator[dict]:
        """El modelo para esta pregunta, la busqueda en internet y el contexto."""
        if costo_cero.elegido_no_sale(self.cfg, c.proveedor if c.proveedor not in (None, "") else self.cfg["modelo"]["principal"]):
            c.proveedor = "auto"  # el que fijaste no puede salir: el siguiente de la lista, no el primero que haya
        if c.proveedor in (None, "", "auto") and (c.proveedor == "auto" or self.cfg["modelo"]["principal"] == "auto"):
            # modo automatico: el modelo mas rapido y eficiente para esta pregunta
            google = self.herramientas is not None and self.herramientas.google.conectada
            c.tipo = selector.tipo_de_pregunta(c.pregunta, c.origen, bool(c.foto), google, self._con_telefono())
            if c.sobre_ti and c.tipo in ("corto", "normal", "actual", "charla"):
                c.tipo = "personal"
            # cultura general ("capital de Australia"): se verifica UNA vez en internet antes de responder (acuerdo:
            # precision y fuentes); el modelo no repite busquedas por su cuenta (tardaba 18 s) ni cita un sitio que
            # no leyo
            # (si un recuerdo se le parece bastante, puede ser de tu vida sin decir "mi": "¿como se llama el doctor
            # del niño?"; entonces no es cultura general y va con tu memoria)
            self._saber_general = (c.tipo == "corto" and not c.habla_de_ti and not c.sobre_ti and not c.foto and not c.adjunto
                                   and c.mejor < c.umbral)
            if self._saber_general:
                c.tipo = "general"  # al modelo rapido de la nube (Groq ~2 s) en vez del local (8-15 s); sin tus datos
            if c.adjunto and c.adjunto.get("origen") in ("whatsapp", "correo", "agente") and not c.formato:
                c.tipo = "resumen"  # datos que el codigo ya trajo: el modelo rapido basta
            elif (c.adjunto or c.formato) and c.tipo not in ("foto", "pesado"):
                c.tipo = "complejo"  # leer un documento o escribir uno: el modelo mas capaz
            c.proveedor, c.tipo = selector.elegir(c.pregunta, self._activos_sin_pausa(), c.origen, bool(c.foto), google,
                                              self.cfg["modelo"].get("local_preferido", "local"), c.tipo)
            orden = self._orden_con_cuota(c.tipo, c.origen, bool(c.sobre_ti))
            if orden:
                c.proveedor = orden[0]
        # el tipo tambien cuando eliges el modelo a mano (el local elegido a mano tampoco debe inventar)
        self._tipo_actual = c.tipo or selector.tipo_de_pregunta(c.pregunta, c.origen, bool(c.foto))
        self._etapas["hasta_ruta"] = int((time.perf_counter() - getattr(self, "_t_inicio", time.perf_counter())) * 1000)
        log.info("[ruta] %s -> %s (memoria %.2f%s)", self._tipo_actual, c.proveedor, c.mejor, ", tuya" if c.sobre_ti else "")
        c.nombre, c.p = self.proveedor(c.proveedor)
        if c.p.get("tipo") == "claude_code":
            # lo dificil y tus datos con Sonnet, lo demas con Haiku; en ahorro o cerca del tope, Haiku (gasta menos)
            modelo = self.cuota.modelo(c.tipo or "", selector.MODELO_CLAUDE.get(c.tipo or ""))
            if modelo:
                c.p = {**c.p, "modelo": modelo}
        # si este falla antes de responder (cuota gratis agotada...), los siguientes mejores en orden
        # (con «Solo costo cero», tambien si fijaste el modelo a mano: puede que al ir a usarlo no pueda salir)
        self._fijado = not c.tipo
        tipo = c.tipo or (self._tipo_actual if costo_cero.activo(self.cfg) else None)
        self._alternativas = ([k for k in self._orden_con_cuota(tipo, c.origen, bool(c.sobre_ti)) if k != c.nombre] if tipo else [])
        if self.herramientas is not None:
            self.herramientas.pregunta = c.pregunta  # por si un modelo olvida decir que buscar
        sabe_herr = c.p["tipo"] == "ollama" or bool(c.p.get("usa_herramientas"))
        c.usa_herr = self.herramientas is not None and sabe_herr
        if (self.herramientas is not None and not sabe_herr and not c.foto and not c.adjunto and not c.formato
                and ((self.herramientas.google.conectada and NECESITA_GOOGLE.search(c.pregunta))
                     or (self._con_telefono() and NECESITA_TELEFONO.search(c.pregunta)))):
            # correo, calendario o Drive: lo atiende un modelo local que sabe usar herramientas
            locales = [k for k, v in self.cfg.proveedores_activos().items() if v["tipo"] == "ollama"]
            if locales:
                c.nombre, c.p = self.proveedor(selector.local_preferido(
                    {k: self.cfg.proveedores_activos()[k] for k in locales},
                    self.cfg["modelo"].get("local_preferido", "local")))
                c.usa_herr = True
                self._saber_general = False  # correo o calendario: si usa sus herramientas
        # informacion actual (precios, clima, noticias, resultados...): se busca ANTES de responder,
        # asi cualquier modelo contesta con datos reales y no de memoria
        c.web = None
        cuenta = None if c.foto else (calculo.resolver(c.pregunta) or calculo.tiempo(c.pregunta))  # cuentas, horas y dias: los hace la PC
        if (self.herramientas is not None and not c.foto and not c.sobre_ti and not cuenta and not c.adjunto
                and not c.formato
                and self._verificar_en_internet(c.pregunta, c.origen)
                and not NECESITA_GOOGLE.search(c.pregunta)
                and not NECESITA_FINANZAS.search(c.pregunta)
                and not NECESITA_EXPEDIENTE.search(c.pregunta)
                and not PIDE_SU_DIA.search(c.pregunta) and not PREGUNTA_POR_ALGUIEN.search(c.pregunta)
                and not (self._con_telefono() and NECESITA_TELEFONO.search(c.pregunta))
                and self.cfg.datos.get("herramientas", {}).get("internet", True)):
            yield {"t": "herramienta", "nombre": "buscar_web"}
            if c.origen == "llamada" and (espera := self._espera_llamada()):
                yield {"t": "delta", "texto": espera, "espera": True}
            c.web = asyncio.ensure_future(_medido(self._etapas, "web", self.herramientas.ejecutar(
                "buscar_web", {"consulta": c.pregunta})))
        t_ctx = time.perf_counter()
        c.mensajes = await self._contexto(c.pregunta, c.origen, herramientas=c.usa_herr, web=c.web, cuenta=cuenta)
        self._etapas["contexto"] = int((time.perf_counter() - t_ctx) * 1000)
        if isinstance(c.web, asyncio.Future):
            c.web = getattr(self, "_web_leida", None)  # el texto leido (lo usa la verificacion de la respuesta)
        c.ms_contexto = int((time.perf_counter() - c.t0) * 1000)

    async def _hablar(self, c: Turno) -> AsyncIterator[dict]:
        """La respuesta del modelo, limpia y a medida que sale."""
        c.partes: list[str] = []
        c.primer = None
        # en una llamada, una sola frase corta mientras busca (no "reviso tu correo" en cada respuesta);
        # en el chat la app ya muestra que esta buscando. La frase no queda en la respuesta guardada.
        dicho = c.web is not None and c.origen == "llamada"
        pide_codigo = bool(c.formato) or bool(PIDE_CODIGO.search(c.pregunta))
        sin_codigo = SinCodigo()
        sin_relleno = SinRelleno() if not c.formato else None
        sin_negritas = SinNegritas() if not c.formato else None
        if c.origen == "llamada":
            log.info("[llamada] pregunta: %s con %s (contexto %d ms)", c.tipo or "-", c.nombre, c.ms_contexto)
        fuente = self._con_respaldo(c.nombre, c.p, c.mensajes, c.foto, c.usa_herr)
        if c.origen in ("llamada", "voz", "halo") and not dicho:
            # 4 s (llamada) o 6 s (voz, lentes) sin nada: una frase corta, asi sabes que te oyo y que sigue en eso
            fuente = aviso_si_tarda(fuente, 4.0 if c.origen == "llamada" else 6.0)
        cortada = False
        async for trozo in fuente:
            if isinstance(trozo, dict) and trozo.get("t") == "reinicia":
                # el modelo fallo a media respuesta y otro la hace de nuevo. La burbuja se corrige con el "fin"; lo
                # que ya se oyo no se puede desdecir, asi que se avisa
                visto = bool("".join(c.partes).strip()) and not c.formato
                c.partes.clear()
                sin_codigo = SinCodigo()
                sin_relleno = SinRelleno() if not c.formato else None
                sin_negritas = SinNegritas() if not c.formato else None
                cortada = True
                yield {"t": "reinicia"}
                if visto:
                    yield {"t": "delta", "texto": SE_CORTO, "espera": True}
                continue
            if isinstance(trozo, dict) and trozo.get("t") == "a_medias":
                c.a_medias = True  # lo que sigue es el aviso de respaldo.py: no se revisa, ni se guarda como respuesta
                # el corte pudo caer dentro de un bloque de codigo abierto: sin filtros nuevos, el aviso se perderia
                sin_codigo = SinCodigo()
                sin_relleno = SinRelleno() if not c.formato else None
                sin_negritas = SinNegritas() if not c.formato else None
                continue
            if isinstance(trozo, dict) and trozo.get("t") == "herramienta":
                self._usadas.append(str(trozo.get("nombre") or ""))
            if isinstance(trozo, dict) and trozo.get("t") == "tarda":
                if not dicho and not "".join(c.partes).strip():
                    dicho = True
                    if espera := self._espera_llamada():
                        yield {"t": "delta", "texto": espera, "espera": True}
                continue
            if isinstance(trozo, dict) and trozo.get("t") == "respaldo":
                c.nombre = trozo["nombre"]
                continue
            if isinstance(trozo, dict):  # el modelo esta usando una herramienta
                resto = sin_relleno.antes_de_herramienta() if sin_relleno else ""
                if resto:
                    c.partes.append(resto)
                    yield {"t": "delta", "texto": resto}
                yield {"t": "herramienta", "nombre": trozo["nombre"]}
                if c.origen == "llamada" and not dicho and not "".join(c.partes).strip():
                    dicho = True  # asi no hay silencio mientras busca
                    if espera := self._espera_llamada():
                        yield {"t": "delta", "texto": espera, "espera": True}
                continue
            if c.primer is None:
                c.primer = int((time.perf_counter() - c.t0) * 1000)
                if c.formato:  # el documento no se muestra entero en el chat: se entrega el archivo
                    yield {"t": "delta", "texto": f"Escribiendo tu {'PDF' if c.formato == 'pdf' else 'Word'}…", "espera": True}
            if not pide_codigo:
                trozo = sin_codigo.pasar(trozo)
                if not trozo:
                    continue
            if sin_relleno:
                trozo = sin_relleno.pasar(trozo)
                if not trozo:
                    continue
            if sin_negritas:
                trozo = sin_negritas.pasar(trozo)
                if not trozo:
                    continue
            c.partes.append(trozo)
            if not c.formato or c.a_medias:
                yield {"t": "delta", "texto": trozo}
        if not pide_codigo and sin_codigo.cola and not sin_codigo.dentro:
            cola = sin_relleno.pasar(sin_codigo.cola) if sin_relleno else sin_codigo.cola
            if cola:
                c.partes.append(cola)
                if not c.formato:
                    yield {"t": "delta", "texto": cola}
        if sin_relleno and (cola := sin_relleno.fin().replace("**", "")):
            c.partes.append(cola)
            yield {"t": "delta", "texto": cola}
        if cortada or c.a_medias:
            c.primer_sin_cortes = False
        if c.a_medias and c.formato:  # sin documento a medias: solo el aviso
            c.partes[:] = c.partes[-1:]
        c.respuesta = "".join(c.partes).strip() or (
            "Perdona, se me fue la idea. ¿Me lo repites?")

    async def _comprobar(self, c: Turno) -> AsyncIterator[dict]:
        """Nada inventado se da por seguro: se revisa y, si pidio un archivo, se crea."""
        # revision de fiabilidad: en lo que se contesta con datos (tu vida, tus cuentas, documentos, internet), un
        # nombre, fecha o cifra que no esta en ningun lado de lo que se le dio al modelo (ni en lo que leyo con sus
        # herramientas) se marca como no confirmado: nada inventado se da por seguro
        c.leido = " ".join(str(t) for _, t in (getattr(self.herramientas, "registro", None) or []))
        c.leido += " " + " ".join(getattr(self.herramientas, "vistos", None) or [])
        # cultura general (sin nada suyo): no se revisa contra su memoria, alli nunca esta "Canberra"
        con_datos = c.tipo != "general" and (c.tipo in ("personal", "resumen", "google", "actual") or bool(c.adjunto)
                                           or bool(c.leido))
        if c.a_medias or (PIDE_CONSEJO.search(c.pregunta) and not c.adjunto and not c.leido):
            con_datos = False  # un consejo general nombra cosas que no estan en su memoria: no es un dato inventado
        raros: list[str] = []
        if con_datos and getattr(self, "_ultimo_contexto", "") and c.respuesta.strip() != NO_LO_TENGO:
            raros = sin_respaldo(c.respuesta, f"{self._ultimo_contexto} {c.pregunta} {c.leido}")
            # un nombre dicho solo como algo que NO aparece ("no hay poliza con Seguros Ramiro ni Seguros Marta") no afirma nada
            frases = re.split(r"(?<=[.!?])\s+", c.respuesta)
            raros = [x for x in raros if not all(
                re.search(r"\b(no|ni|ningun|ninguna|nada|sin)\b", plano(f).lower())
                for f in frases if x in f) or not any(x in f for f in frases)]
            raros = [x for x in raros if not _con_respaldo_propio(x, c.respuesta)]
            if raros:
                log.warning("[fiabilidad] la respuesta nombro algo que no esta en su memoria: %s", ", ".join(raros))
                if c.origen not in ("llamada", "voz", "halo"):  # en voz no se lee una nota tecnica en alto
                    nota = f"\n\n(Ojo: no tengo confirmado {', '.join(dict.fromkeys(raros))}.)"
                    c.partes.append(nota)
                    c.respuesta += nota
                    yield {"t": "delta", "texto": nota}
        # solo donde se suele equivocar (listas, estados, fechas, montos de su vida): no en cada respuesta, para no
        # hacerlo esperar
        # tu Claude Pro no necesita un segundo repaso si todo lo que dijo esta en sus datos (ahorra ~7 s en las de
        # dinero); los modelos mas chicos, o si algo no cuadro, si se revisan
        with contextlib.suppress(Exception):
            confiable = False
            # noticias y cultura general: si todo lo que nombro esta en lo que leyo de internet, tampoco (no son
            # datos de tu vida; el repaso tardaba ~15 s en las noticias)
            confiable = (self.proveedor(c.nombre)[1].get("tipo") == "claude_code"
                         or (c.tipo in ("actual", "general") and bool(c.web or c.leido.strip()))) and not raros
        if con_datos and not c.formato and c.origen not in ("llamada", "voz", "halo", "investigacion", "automatico") \
                and len(c.respuesta) > 160 and self.cfg.datos.get("asistente", {}).get("revisar_respuestas", True) \
                and _merece_revision(c.respuesta) and not confiable and not SIN_DATOS.get():
            revisada = await self._revisar_respuesta(c.pregunta, c.respuesta, c.leido)
            if revisada:
                c.respuesta = revisada  # la app cambia la burbuja por la corregida al llegar "fin"
        c.archivos = []
        if c.formato and len(c.respuesta) > 40 and not c.a_medias:
            tipo_doc = "PDF" if c.formato == "pdf" else "Word"
            try:
                ruta = await asyncio.to_thread(documentos.crear, c.respuesta, c.formato, self.carpeta_documentos)
                await asyncio.to_thread(ruta.with_suffix(ruta.suffix + ".md").write_text, c.respuesta, "utf-8")
                c.archivos.append(ruta.name)
                c.respuesta = f"Listo, aquí está tu {tipo_doc}: {documentos.titulo_de(c.respuesta)}\n\n📄 {ruta.name}"
            except Exception as e:
                log.warning("[documentos] no pude crear el %s: %s", c.formato, e)
                c.respuesta += f"\n\nNo me salió el {tipo_doc} esta vez; si quieres lo intento de nuevo."

    async def _entregar(self, c: Turno) -> AsyncIterator[dict]:
        """El final de la respuesta, lo que se guarda y lo que se aprende."""
        ms = int((time.perf_counter() - c.t0) * 1000)
        guardada = f"📎 {c.adjunto['nombre']}\n{c.pregunta}" if c.adjunto and c.adjunto.get("origen") != "agente" else c.pregunta
        # lo que salio de sus correos, chats y agenda al contestar queda aprendido para la proxima
        fuentes = list(getattr(self.herramientas, "registro", None) or [])
        if c.adjunto and c.adjunto.get("origen") in ("whatsapp", "correo") and c.adjunto.get("texto"):
            fuentes.append((c.adjunto["nombre"], c.adjunto["texto"][:12000]))
        from ..memoria import PRUEBA
        if fuentes and c.origen != "examen" and not PRUEBA.get():
            lanzar(self._aprender_de_fuentes(c.pregunta, fuentes))
        if c.adjunto and (c.adjunto.get("grande") or c.adjunto.get("incompleto")) and not c.adjunto.get("seguimiento"):
            lanzar(self.archivar_pendientes(minimo_segundos=0))  # leerlo completo ya, no en 5 minutos

        conv_id = 0
        if c.origen != "investigacion":  # lo que busca solo no ensucia tu historial (te llega como aviso)
            conv_id = self.mem.guardar_intercambio(guardada, c.respuesta, c.origen, c.nombre, c.ruta_foto, ms)
        with contextlib.suppress(Exception):
            from .. import automejora
            fuentes_ids = [r["id"] for r in (getattr(self, "_previos", None) or ("", [], []))[1][:8]]
            if conv_id:
                automejora.anotar_interaccion(self.mem, conv_id, fuentes_ids, self._usadas,
                                              bool(c.web) or "buscar_web" in self._usadas, c.tipo == "personal",
                                              bool(getattr(self, "_memoria_basta", False)))
            # contestada solo con su memoria (sin internet, cuentas ni documentos): la proxima vez, al instante
            if (getattr(self, "_memoria_basta", False) and not c.leido.strip() and not c.web and not c.adjunto and not c.formato
                    and not c.foto and not self._usadas and not c.ensenado and c.origen in ORIGENES_CACHE
                    and c.respuesta.strip() != NO_LO_TENGO and self.cfg["memoria"].get("cache_respuestas", True)):
                automejora.guardar_cache(self.mem, c.pregunta, c.respuesta, fuentes_ids, self._vec_pregunta, c.nombre)
        if c.primer is not None and c.primer_sin_cortes and not c.leido.strip() and not c.adjunto and not c.formato:
            self._anotar_rapidez(c.nombre, c.primer - c.ms_contexto)  # solo el modelo (sin buscar ni leer)
        # lo que costo revisar en sus cuentas se recuerda 12 h (si vuelve a preguntar lo mismo, sale al instante)
        if (c.leido.strip() and not c.a_medias and not c.adjunto and not c.formato and not c.foto and c.respuesta.strip() != NO_LO_TENGO
                and c.origen in ("telefono", "voz", "llamada", "halo", "reloj") and not PRUEBA.get()
                and not ((self.herramientas.pendiente or {}) if self.herramientas is not None else {})):
            with contextlib.suppress(Exception):
                from .. import ya_revisado
                ya_revisado.guardar(self.mem.carpeta, c.pregunta, c.respuesta, c.nombre)
        espera = (self.herramientas.pendiente or {}) if self.herramientas is not None else {}
        yield {"t": "fin", "texto": c.respuesta, "proveedor": c.nombre, "auto": c.tipo, "ms": ms, "ms_primer": c.primer,
               "ms_contexto": c.ms_contexto, "ms_busqueda": getattr(self, "ms_busqueda", 0), "archivos": c.archivos,
               "etapas": dict(getattr(self, "_etapas", {}) or {}), "agente": getattr(self, "_agente_hizo", None),
               # algo espera su "si": la app muestra los botones Si / Si, siempre / No
               "confirmar": espera.get("resumen"), "siempre": bool(espera.get("siempre")),
               # la pagina le pidio "no soy un robot" a Halo: el celular puede hacer la consulta con el usuario
               "asistida": (getattr(self.herramientas, "asistida", None) or None) if self.herramientas is not None
               else None}

        if c.origen in DE_FONDO or PRUEBA.get():  # examen y pruebas: no se aprende ni es uso
            c.listo = True
            return
        self._ultima = time.monotonic()
        # se aprende mientras conversas (tambien en llamadas), en las pausas: nunca frena una respuesta.
        # Al colgar, ademas se guarda el resumen de toda la llamada.
        if (self.cfg["memoria"].get("aprender", True) and self._vale_aprender(c.pregunta)
                and not c.ensenado):
            self._pendientes.append((c.pregunta, c.respuesta))
            self._pendientes = self._pendientes[-30:]
            self.despertar()

    def _verificar_en_internet(self, pregunta: str, origen: str = "") -> bool:
        """Hechos del mundo se verifican en internet antes de responder (precision antes que rapidez).
        No se busca para saludos, charla, cosas tuyas (memoria) ni pedidos a tus cuentas. En una llamada solo se
        busca antes si pide algo actual (precio, clima, noticias...): el resto lo contesta el modelo, que igual
        puede buscar por su cuenta si lo necesita (asi no hay 2-3 s de espera en cada pregunta)."""
        if SOBRE_LA_CHARLA.search(plano(pregunta).lower()):
            return False
        p_vida = re.sub(r"[¿?¡!.,;:]", " ", plano(pregunta).lower())
        if (selector.SOBRE_SU_VIDA.search(p_vida) or selector.primera_persona(pregunta)) and \
                not selector.INTERNET_FUERTE.search(p_vida):
            # su familia, su nombre, donde vive: se contesta con su memoria. Nunca se manda a un buscador
            # (antes "¿donde vivimos actualmente?" en una llamada buscaba en internet con datos de su familia)
            return False
        if origen == "llamada":
            return bool(NECESITA_INTERNET.search(pregunta))
        p = re.sub(r"[¿?¡!.,;:]", " ", plano(pregunta).lower()).strip()
        p = re.sub(r"^(hola|oye|hey|buenas( tardes| noches)?|buenos dias|buen dia)\b\s*", "", p).strip()
        if not p or (len(p.split()) <= 6 and CHARLA.search(p)):
            return False  # saludo o charla ("hola, ¿como estas hoy?") no se busca
        if selector.SOBRE_SU_VIDA.search(p) and not selector.INTERNET_FUERTE.search(p):
            return False  # "¿donde vivimos actualmente?": es de su vida, se contesta con su memoria
        if NECESITA_INTERNET.search(pregunta):
            return True
        if not self.cfg["modelo"].get("buscar_siempre", True):
            return False
        if len(p.split()) < 3 or PERSONAL.search(p) or SOBRE_MI.search(p):
            return False
        return bool(PREGUNTA_DE_HECHOS.search(p) or "?" in pregunta)

"""Hablar con el modelo elegido y, si falla, con el siguiente."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from datetime import datetime

from .. import catalogo, composio, proveedores, selector
from ..config import entrena_con_datos
from ..herramientas import PIDE_LEER, SOBRE_SUS_DOCUMENTOS
from ..memoria import SIN_DATOS
from ..verdad import nombres_sin_respaldo
from .filtros import SoloMemoria
from .patrones import DIAS, FIN_DE_FRASE, LOCAL_ESTRICTO, PIDE_CONSEJO
from .textos import ACCION_A_MEDIAS, ESPERAS_LLAMADA, ESTILO, NO_LO_TENGO, NOTA_SOLO_MEMORIA, REGLA_CONSEJO, REGLA_LOCAL
from .utiles import con_nota

log = logging.getLogger("cerebro")

# herramientas que solo miran: despues de estas otro modelo puede empezar la respuesta de nuevo. Despues de las que
# cambian algo (crear, mandar, mover...) no: la haria dos veces. Toda herramienta de herramientas.py va en uno de los
# tres grupos; la que falte cuenta como que cambia algo
SOLO_MIRAN = frozenset((
    "buscar_web", "leer_pagina", "investigar", "consulta_oficial", "keep_buscar", "gmail_buscar", "gmail_leer",
    "gmail_adjuntos",  # de paso deja una copia en Halo Temporal, que se borra sola
    "calendario_ver", "drive_buscar", "drive_leer", "tareas_ver", "contactos_buscar", "discord_servidores",
    "discord_buscar", "discord_leer", "finanzas_saldos", "finanzas_movimientos", "finanzas_resumen",
    "whatsapp_chats", "whatsapp_leer", "whatsapp_grupos", "mensajes_leer", "composio_buscar"))
CAMBIAN = frozenset((
    "keep_revisar", "correo_redactar", "gmail_borrador", "gmail_enviar", "gmail_archivar", "gmail_marcar",
    "calendario_crear", "recordatorio_crear", "drive_crear_documento", "drive_agregar_texto", "drive_crear_hoja",
    "drive_agregar_filas", "drive_crear_carpeta", "drive_mover", "tareas_crear", "tareas_completar",
    "completar_ficha", "discord_publicar", "avisos_ajustar", "mensaje_enviar", "llamar", "navegar"))
# miran o cambian segun lo que se les pida: sin saberlo (Claude no manda los args) cuentan como que cambian
SEGUN_ARGS = {
    "navegar_web": lambda args: not args.get("acciones"),
    "composio_usar": lambda args: composio.solo_lee(str(args.get("herramienta") or "").strip()),
}


class Respaldo:
    async def _completar_nube(self, prompt: str, max_tokens: int = 2500, espera: float = 150,
                              claude_primero: bool = False) -> str:
        """Una respuesta entera (sin streaming) del mejor modelo libre, de fondo; el local si los demas fallan.
        claude_primero: lo que pide pensar de verdad (atar cabos de tu dia) va primero a tu Claude de trabajo (nunca
        el personal: el fondo no lo usa); los gratis quedan de respaldo."""
        mensajes = [{"role": "user", "content": prompt}]
        from .. import tope_fondo
        tope = int(self.cfg["modelo"].get("tope_fondo_dia", tope_fondo.TOPE))
        orden = self._orden_privado("complejo", "fondo")
        if claude_primero:
            activos = self.cfg.proveedores_activos()
            claude = [n for n in orden if activos.get(n, {}).get("tipo") == "claude_code"
                      and activos.get(n, {}).get("rol") != "personal"]
            orden = claude + [n for n in orden if n not in claude]
        for nombre in orden[:6]:
            # lo de fondo lleva tus datos (documentos, correos, notas): nunca a los que entrenan con lo que reciben
            _, p = self.proveedor(nombre)
            gratis = p.get("tipo") not in ("claude_code", "ollama")
            if gratis and not tope_fondo.puede(self.cfg.carpeta, nombre, tope):
                continue  # de dia su cupo gratis queda para tus preguntas; esto lo hace otro o el local
            if gratis:
                tope_fondo.contar(self.cfg.carpeta, nombre)
            if p.get("tipo") == "claude_code":  # lo de fondo escribe tu memoria y revisa tus datos: Sonnet
                p = {**p, "modelo": self.cuota.modelo("complejo", "sonnet", critico=True)}
            partes: list[str] = []
            try:
                async def leer():
                    async for t in proveedores.responder(p, mensajes, None, max_tokens, 0.1):
                        if isinstance(t, str):
                            partes.append(t)
                await asyncio.wait_for(leer(), espera)
            except Exception as e:
                log.info("[documentos] %s no pudo: %s", nombre, str(e)[:120])
                if catalogo.cambiar_por_agotado(self.cfg, nombre, e):
                    continue  # paso solo al siguiente modelo de ese servicio; la proxima tarea ya lo usa
                proveedores.pausar_si_toca(nombre, e)  # el trabajo de fondo no insiste con uno que esta fallando
                continue
            texto = re.sub(r"<think>.*?</think>", "", "".join(partes), flags=re.S).strip()
            if texto:
                return texto
        return ""

    def _origen_de_esta(self) -> str:
        """De donde vino ESTA pregunta; el ultimo origen puede ser el de otra que entro mientras tanto."""
        return getattr(self, "_origen", "") or getattr(self, "_ultimo_origen", "")

    def _tokens(self) -> int:
        """Leer o escribir un documento necesita respuestas largas; el resto, cortas y rapidas."""
        doc = getattr(self, "_doc", None) or {}
        base = int(self.cfg["modelo"]["max_tokens"])
        if PIDE_LEER.search(doc.get("pregunta") or ""):
            return max(base, 3000)  # leer un correo o mensajes completos
        if (doc.get("adjunto") or {}).get("varios"):
            return max(base, 6000)  # varios archivos: que es cada uno, lo util, lo que no cuadra, que hacer
        return max(base, 4000) if (doc.get("adjunto") or doc.get("formato")) else base

    def _sin_datos_personales(self, mensajes: list[dict]) -> list[dict]:
        """Para los planes gratis que usan lo que reciben para entrenar (Mistral, OpenAI): solo la pregunta, la fecha
        y lo que se busco en internet. Sin tu memoria, sin tus datos fijos y sin la conversacion anterior."""
        ultimo = str(mensajes[-1].get("content") or "") if mensajes else ""
        pregunta = ultimo.split("[/contexto]", 1)[-1].strip() if "[/contexto]" in ultimo else ultimo
        ahora = datetime.now()
        ctx = f"Ahora: {DIAS[ahora.weekday()]} {ahora:%d/%m/%Y %H:%M}."
        if web := getattr(self, "_web_actual", ""):
            ctx += ("\nAcabas de buscar en internet. Responde con estos datos (son de hoy) citando el sitio de cada "
                    "dato; si no alcanzan, di 'No puedo confirmar esto'.\n" + web[:3000])
        origen = self._origen_de_esta() or "telefono"
        sistema = ("Eres Halo, un asistente personal. Responde en español latinoamericano, claro, directo y breve. "
                   "Razona antes de contestar y empieza por la respuesta concreta, sin rodeos ni vaguedades; "
                   "no agregues datos relacionados que no pidio. "
                   "Nunca inventes: si no lo sabes con certeza, di 'No puedo confirmar esto'.\n"
                   + ESTILO.get(origen, ESTILO["telefono"]))
        return [{"role": "system", "content": sistema},
                {"role": "user", "content": f"[contexto]\n{ctx}\n[/contexto]\n\n{pregunta}"}]

    async def _con_respaldo(self, nombre: str, p: dict, mensajes, foto, usa_herr: bool):
        """Si un modelo falla — por ejemplo se acabo la cuota gratis del dia (429) — responde el siguiente mejor de la
        lista y, al final, el modelo local: la conversacion nunca se corta. Si ya habia empezado a contestar, antes
        produce {"t": "reinicia"}: lo dicho no vale y lo que sigue es la respuesta desde el principio.
        Si ya uso una herramienta que cambia algo no contesta nadie mas (la haria dos veces): produce {"t": "a_medias"}
        y un texto que lo dice."""
        m = self.cfg["modelo"]
        activos = self.cfg.proveedores_activos()
        locales = [k for k, v in activos.items() if v["tipo"] == "ollama"]
        siguientes = [x for x in (getattr(self, "_alternativas", None) or []) if x != nombre]
        if SIN_DATOS.get():
            # sin herramientas, que leen tus cuentas; y sin Claude, que las tiene aunque no se le den
            sirven = [x for x in [nombre, *siguientes] if x in activos and activos[x]["tipo"] != "claude_code"] or locales
            if sirven:
                nombre, siguientes = sirven[0], sirven[1:]
                p = activos[nombre]
        doc = getattr(self, "_doc", None) or {}
        if doc.get("adjunto") or doc.get("formato"):
            # un documento, tus chats o lo que investigo en tus cuentas: nunca a un plan que entrena con eso
            siguientes = [x for x in siguientes if not self._entrena(x)]
            if self._entrena(nombre) and siguientes:
                nombre, p = siguientes[0], activos.get(siguientes[0], p)
                siguientes = siguientes[1:]
        if not siguientes and locales and nombre not in locales:
            siguientes = [selector.local_preferido(activos, m.get("local_preferido", "local")) or locales[0]]
        # el orden de los gratis/de pago por uso segun lo que paso de verdad en 24 h (tus cuentas Claude y el local
        # no se mueven; los que estan en pausa ya no vienen)
        tipo_m = "corta"
        nombre_pedido = nombre
        with contextlib.suppress(Exception):
            from .. import automejora
            tipo_m = automejora.tipo_consulta(usa_herr, selector.tokens_aprox(
                mensajes, self.herramientas if usa_herr else None))
            def movible(k):
                return k in activos and activos[k].get("tipo") not in ("claude_code", "ollama")
            if movible(nombre) and not getattr(self, "_fijado", False):
                orden = automejora.ordenar(self.mem, [nombre, *siguientes], tipo_m, movible)
                if orden[0] != nombre:
                    log.info("[metricas] %s antes que %s (%s, ultimas 24 h)", orden[0], nombre, tipo_m)
                    nombre, p = orden[0], activos[orden[0]]
                siguientes = orden[1:]
            else:
                siguientes = automejora.ordenar(self.mem, siguientes, tipo_m, movible)
        actual, prov = nombre, p
        if nombre != nombre_pedido:
            yield {"t": "respaldo", "nombre": nombre}
        reintentado: set[str] = set()
        def _tuyo(x):  # el motor local guarda tu conversacion en su propio espacio (no se la pisa el fondo)
            return {**x, "_slot": 0} if x.get("motor") == "llamacpp" else x
        prov = _tuyo(prov)
        # primera palabra de un modelo en la nube: si no llega en pocos segundos se pasa al siguiente
        # (Gemini gratis a veces se queda pensando 20 s); en llamada aun menos, para que la voz no se calle
        en_llamada = self._origen_de_esta() == "llamada"
        espera = 4 if en_llamada else 6
        actuo = False  # ya uso una herramienta que cambia algo
        while True:
            dijo = False
            t_intento, primera = time.perf_counter(), None
            if siguientes and selector.es_cloudflare(actual, prov):
                largo = selector.tokens_aprox(mensajes, self.herramientas if usa_herr else None)
                if selector.salta_por_largo(actual, prov, largo):
                    # contexto largo: Cloudflare gratis casi nunca contesta y costaba 6-13 s; pasa directo al siguiente
                    log.info("[asistente] %s saltado: contexto largo (~%d tokens)", actual, largo)
                    actual = siguientes.pop(0)
                    prov = _tuyo(activos[actual])
                    yield {"t": "respaldo", "nombre": actual}  # asi la respuesta dice quien contesto de verdad
                    continue
            if prov.get("motor") == "llamacpp":
                from .. import local_moe as _lm
                if not _lm.disponible():
                    # el modelo grande se apago justo ahora (poca RAM o una llamada): contesta el 9B, nunca un error
                    otro = next((k for k, v in self.cfg.proveedores_activos().items()
                                 if v.get("tipo") == "ollama" and v.get("motor") != "llamacpp"), None)
                    if otro:
                        log.info("[asistente] %s no esta listo: contesta %s", actual, otro)
                        actual, prov = otro, self.cfg.proveedores_activos()[otro]
            try:
                con = usa_herr or prov["tipo"] == "ollama" or prov.get("usa_herramientas")
                herr = self.herramientas if con and not SIN_DATOS.get() else None
                if getattr(self, "_saber_general", False) or getattr(self, "_memoria_basta", False):
                    if prov.get("motor") == "llamacpp" and herr is not None and getattr(self, "_memoria_basta", False):
                        # al modelo grande de la PC se le dan LAS MISMAS herramientas: quitarlas cambia el comienzo de
                        # lo que lee y tiraba su cache (releia ~9 000 tokens, 8-11 s). No busca afuera: si lo intenta,
                        # se le contesta al instante que use su memoria
                        herr = SoloMemoria(herr)
                        mensajes = con_nota(mensajes, NOTA_SOLO_MEMORIA)
                    else:
                        herr = None
                lento = "pensando" in prov.get("nombre", "").lower() or actual.endswith("_pro")
                if prov["tipo"] in ("openai", "anthropic") and not prov.get("_espera") and (
                        en_llamada or not lento):  # el que piensa a fondo tarda adrede (fuera de llamada)
                    # segun lo que tarda de verdad ese modelo (antes: 6 s fijos para todos)
                    prov = {**prov, "_espera": min(espera, self.espera_de(actual, espera))}
                if selector.es_cloudflare(actual, prov) and siguientes:
                    # lo corto si va a Cloudflare gratis, pero si no empieza en 4 s contesta el siguiente
                    prov = {**prov, "_espera": min(prov.get("_espera") or selector.CLOUDFLARE_ESPERA_S,
                                                   selector.CLOUDFLARE_ESPERA_S)}
                if prov["tipo"] == "claude_code" and en_llamada and not prov.get("_espera") and siguientes:
                    # Claude Pro abre un programa en la PC: suele empezar en 2-4 s, pero a veces se queda callado.
                    # En una llamada no se le espera mas de 9 s: contesta el siguiente
                    prov = {**prov, "_espera": 9}
                # escribir un documento que pidio (carta, PDF) no es contestar con sus datos: ahi no se recorta
                if prov["tipo"] == "ollama" and getattr(self, "_tipo_actual", None) in LOCAL_ESTRICTO \
                        and not (getattr(self, "_doc", None) or {}).get("formato"):
                    # el modelo local con datos tuyos o de hechos: solo lo que esta escrito, y se revisa antes de
                    # decirlo (un 9B confundia nombres: "Hola" con un nombre equivocado)
                    try:
                        async for trozo in self._local_estricto(prov, mensajes, foto, herr):
                            actuo = actuo or _cambia_algo(trozo)
                            if not dijo and isinstance(trozo, str):
                                dijo, primera = True, time.perf_counter()
                            yield trozo
                    except (GeneratorExit, asyncio.CancelledError):
                        if dijo:  # quien lee corto antes del final (ya contesto): igual cuenta como acierto
                            self._metrica(actual, prov, tipo_m, True, t_intento, primera)
                        raise
                    self._metrica(actual, prov, tipo_m, True, t_intento, primera)
                    return
                privado = self._entrena(actual) or SIN_DATOS.get()
                # Claude tiene las herramientas de Halo aunque aqui no se le den: se le pide que avise cuando las usa
                avisos = self.herramientas if prov["tipo"] == "claude_code" else herr
                async for trozo in proveedores.responder(prov, self._sin_datos_personales(mensajes) if privado
                                                         else mensajes, None if privado else foto, self._tokens(),
                                                         float(m["temperatura"]), herramientas=avisos):
                    if not dijo and isinstance(trozo, str):
                        dijo, primera = True, time.perf_counter()
                    actuo = actuo or _cambia_algo(trozo)
                    try:
                        yield trozo
                    except (GeneratorExit, asyncio.CancelledError):
                        if dijo:  # quien lee corto antes del final (ya contesto): igual cuenta como acierto
                            self._metrica(actual, prov, tipo_m, True, t_intento, primera)
                        raise
                if not dijo and (actuo or prov["tipo"] != "ollama" and (siguientes or locales)):
                    # termino sin decir nada (Cloudflare gratis contesto 200 vacio): eso es un fallo, contesta el
                    # siguiente; antes salia "Perdona, se me fue la idea"
                    raise proveedores.ErrorProveedor(f"{prov.get('nombre', actual)}: respuesta vacia")
                if prov["tipo"] == "claude_code":
                    self.cuota.anotar()  # una respuesta mas de tu Claude Pro
                proveedores.volvio(actual)  # volvio a funcionar: la proxima pausa vuelve a ser corta
                self._metrica(actual, prov, tipo_m, True, t_intento, primera)
                return
            except proveedores.ErrorProveedor as e:
                self._metrica(actual, prov, tipo_m, False, t_intento, primera, e)
                if prov["tipo"] == "claude_code" and self.cuota.limite_del_plan(str(e), prov.get("cuenta") or "claude-pro"):
                    log.warning("[cuota] la cuenta %s de Claude Pro llego al limite del plan: sigo con la siguiente",
                                prov.get("cuenta") or "claude-pro")
                if actuo:
                    # otro modelo, u otro intento de este, empezaria de cero y repetiria la accion
                    log.warning("[asistente] %s fallo despues de actuar (%s): no se repite", actual, e)
                    if prov["tipo"] != "ollama":
                        proveedores.pausar_si_toca(actual, e)
                    yield {"t": "a_medias"}
                    yield ("\n\n" if dijo else "") + ACCION_A_MEDIAS
                    return
                if (not dijo and prov["tipo"] != "ollama" and f"cambio:{actual}" not in reintentado
                        and (nuevo := catalogo.cambiar_por_agotado(self.cfg, actual, e))):
                    # ese modelo se quedo sin cupo del dia (o lo retiraron): el mismo servicio sigue con el siguiente
                    # modelo comprobado, sin bajar a otro proveedor
                    reintentado.add(f"cambio:{actual}")
                    prov = _tuyo({**prov, "modelo": nuevo, "_espera": prov.get("_espera")})
                    continue
                seg = 0
                if prov["tipo"] != "ollama" and (seg := proveedores.pausar_si_toca(actual, e)):
                    log.info("[asistente] %s en pausa %d s", actual, seg)
                    # el mismo servicio (p. ej. Google) ocupado: sus otros modelos tambien, y se saltan ya
                    # solo si el SERVICIO no responde (sin conexion): el cupo y el "ocupado" de Google son por modelo,
                    # y pausar a los hermanos por un 429 de uno dejaba a los tres de Gemini parados
                    # (para ESTA pregunta se saltan igual: otro intento al mismo servicio costaria otros 6 s)
                    caido = isinstance(e, (proveedores.httpx.ConnectError, proveedores.httpx.ConnectTimeout)) or (
                        "sin conexion" in str(e).lower())
                    hermanos = [k for k, v in activos.items() if k != actual
                                and v.get("url") == prov.get("url") and v["tipo"] != "ollama"]
                    for k in hermanos if caido else []:
                        proveedores._PAUSA[k] = proveedores._PAUSA[actual]
                    siguientes = [x for x in siguientes if x not in hermanos]
                if not siguientes and locales and actual not in locales:
                    # el ultimo de la lista fallo (p. ej. Gemini sin contestar): responde el modelo de la PC, nunca
                    # un mensaje de error en lugar de la respuesta
                    siguientes = [selector.local_preferido(activos, m.get("local_preferido", "local")) or locales[0]]
                if (not dijo and seg and seg <= 8 and actual not in reintentado
                        and prov["tipo"] != "ollama"):
                    # limite por minuto con espera corta ("try again in 4s"): esperar es mejor que bajar
                    # a un modelo mas flojo
                    reintentado.add(actual)
                    log.info("[asistente] %s pide esperar %d s: espero y repito", actual, seg)
                    await asyncio.sleep(seg)
                    proveedores._PAUSA.pop(actual, None)
                    continue
                if not siguientes:
                    raise
                log.warning("[asistente] %s fallo%s (%s); pruebo %s", actual, " a media respuesta" if dijo else "", e,
                            siguientes[0])
                if dijo:
                    yield {"t": "reinicia"}
            actual = siguientes.pop(0)
            prov = _tuyo(activos[actual])
            yield {"t": "respaldo", "nombre": actual}

    def _metrica(self, nombre: str, prov: dict, tipo: str, ok: bool, t0: float, primera: float | None, error=None):
        """Un intento de un modelo a las metricas (para el orden de 24 h). Nada de esto frena la respuesta."""
        try:
            from .. import automejora
            texto = str(error or "").lower()
            timeout = bool(error) and (isinstance(error, TimeoutError) or "timeout" in texto or "tiempo" in texto
                                       or "no empezo" in texto or "tardo" in texto)
            automejora.anotar_modelo(self.mem, nombre, str(prov.get("modelo") or ""), tipo, ok, timeout,
                                     (primera - t0) if (ok and primera) else None)
        except Exception as e:  # noqa: BLE001
            log.info("[metricas] no anote %s: %s", nombre, str(e)[:120])

    async def _local_estricto(self, prov, mensajes, foto, herr):
        """El modelo local contesta solo con lo escrito en su contexto. Cada frase se revisa ANTES de decirla
        (asi la primera sale en cuanto esta lista, sin esperar la respuesta entera): si nombra a alguien, algo o
        una fecha que no aparece en ningun lado, esa frase no se dice y ahi se para."""
        msgs = [dict(x) for x in mensajes]
        with contextlib.suppress(Exception):
            # dos respuestas buenas parecidas como ejemplo de estilo (datos tapados), al final de la pregunta: el
            # comienzo fijo que el modelo ya tiene leido no cambia
            from .. import automejora
            if not getattr(self, "_nota_oro", ""):
                self._nota_oro = automejora.nota_ejemplos(automejora.ejemplos_parecidos(
                    self.mem, getattr(self, "_vec_pregunta", None), (getattr(self, "_previos", None) or [""])[0]))
            if self._nota_oro:
                msgs = con_nota(msgs, self._nota_oro)
        ultima = str((mensajes[-1] or {}).get("content") or "")
        pregunta = ultima.rsplit("[/contexto]", 1)[-1]
        consejo = bool(PIDE_CONSEJO.search(pregunta)) and not SOBRE_SUS_DOCUMENTOS.search(pregunta)
        regla = REGLA_CONSEJO if consejo else REGLA_LOCAL
        if prov.get("motor") == "llamacpp" and isinstance(msgs[-1].get("content"), str):
            # en el modelo grande la regla va al final de la pregunta: la plantilla junta los mensajes de sistema al
            # principio (antes de las herramientas) y con o sin la regla el comienzo cambiaba y releia todo (7 s)
            msgs = con_nota(msgs, regla)
        else:
            msgs.insert(len(msgs) - 1, {"role": "system", "content": regla})
        contexto = " ".join(str(x.get("content") or "") for x in mensajes)
        buf, dicho = "", []

        def revisar(frase: str) -> bool:
            if consejo:  # un consejo general nombra cosas que no estan en su memoria ("melatonina", "Calm"): es normal
                return True
            raros = nombres_sin_respaldo(frase, contexto)
            if raros:
                log.warning("[asistente] local nombro algo que no esta en su contexto (%s): no se dice",
                            ", ".join(raros[:5]))
            return not raros

        gen = proveedores.responder(prov, msgs, foto, min(self._tokens(), 300), 0.1, herramientas=herr)
        try:
            async for trozo in gen:
                if not isinstance(trozo, str):
                    yield trozo  # avisos de herramientas: pasan al momento
                    continue
                buf += trozo
                while (m := FIN_DE_FRASE.search(buf)):
                    frase, buf = buf[:m.end()], buf[m.end():]
                    if not frase.strip():
                        continue
                    if not revisar(frase):
                        yield (" " if dicho else "") + (NO_LO_TENGO if not dicho else
                                                         "Lo demás no lo tengo confirmado.")
                        return
                    dicho.append(frase)
                    yield frase
        finally:
            await gen.aclose()
        if buf.strip():
            if revisar(buf):
                dicho.append(buf)
                yield buf
            else:
                yield (" Lo demás no lo tengo confirmado." if dicho else NO_LO_TENGO)
                return
        if not "".join(dicho).strip():
            yield NO_LO_TENGO

    def _espera_llamada(self) -> str:
        """Frase corta mientras busca en una llamada: rota y como mucho una cada 45 s (si no, silencio breve)."""
        ahora = time.monotonic()
        if ahora - getattr(self, "_espera_ts", -1e9) < 45:
            return ""
        self._espera_ts = ahora
        self._espera_i = (getattr(self, "_espera_i", -1) + 1) % len(ESPERAS_LLAMADA)
        return ESPERAS_LLAMADA[self._espera_i]

    async def completar(self, prompt: str, max_tokens: int = 400, formato: str | None = None, *,
                        solo_local: bool = False) -> str:
        """Llamada simple (sin streaming hacia afuera) al modelo principal local.
        formato="json" obliga al modelo local a responder solo JSON (mas rapido y sin errores)."""
        activos = self.cfg.proveedores_activos()
        locales = {k: v for k, v in activos.items() if v["tipo"] == "ollama"}
        nombre_local = (self.cfg["modelo"]["principal"] if self.cfg["modelo"]["principal"] in locales
                        else selector.local_preferido(activos, self.cfg["modelo"].get("local_preferido", "local")))
        p = locales.get(nombre_local) if nombre_local else None
        if p is None:
            if solo_local:  # datos de sus cuentas: si el modelo local no esta, no se mandan a la nube
                raise RuntimeError("El modelo local no está disponible")
            # mensajes, resumenes y habitos en crudo: nunca a uno que entrena, aunque no quede otro
            orden = self._orden_privado("resumen", "fondo")
            if not orden:
                raise RuntimeError("No hay un modelo que pueda ver tus datos")
            _, p = self.proveedor(orden[0])
        elif formato:
            p = {**p, "_formato": formato}
        partes = [t async for t in proveedores.responder(p, [{"role": "user", "content": prompt}], None,
                                                           max_tokens, 0.1)]
        return "".join(partes)

    async def escribir_bien(self, prompt: str, max_tokens: int = 1800) -> str:
        """Lo que escribe Halo por el usuario (un correo): el mejor modelo, su Claude primero (con Sonnet, que escribe
        mejor), luego los que no entrenan con sus datos y el local. Lo pidio el usuario: no es trabajo de fondo."""
        activos = self._activos_sin_pausa()
        claude = [n for n, p in activos.items() if p.get("tipo") == "claude_code"]
        resto = [n for n in self._orden_privado("complejo", "telefono") if n not in claude]
        for nombre in (claude + resto)[:5]:
            try:
                _, p = self.proveedor(nombre)
                if p.get("tipo") == "claude_code":
                    p = {**p, "modelo": "sonnet"}
                partes = [t async for t in proveedores.responder(p, [{"role": "user", "content": prompt}], None,
                                                                 max_tokens, 0.3) if isinstance(t, str)]
                texto = "".join(partes).strip()
                if texto:
                    log.info("[redactor] escribio %s", nombre)
                    return texto
            except Exception as e:  # noqa: BLE001
                log.info("[redactor] %s no pudo: %s", nombre, str(e)[:160])
        return ""

    async def completar_rapido(self, prompt: str, max_tokens: int = 900, espera: float = 10,
                               sin_claude: bool = False) -> str:
        """Una respuesta corta del modelo que de verdad contesta mas rapido EN TU PC (medido: rapidez.json, al menos 3
        respuestas buenas), entre los que NO entrenan con lo que reciben (tu Claude incluido). Para planear la primera
        ronda del agente: lleva solo la pregunta y lo que ya sabe la memoria, nunca lo leido de sus correos o chats.
        Tope total `espera` s; si nadie contesto, "" (planea el local). Antes probaba modelos gratis que nunca habian
        contestado (sin cupo, sin respuesta) y perdia 30 s."""
        activos = self.cfg.proveedores_activos()
        d = self._rapidez()
        candidatos = [n for n, p in activos.items() if not entrena_con_datos(n, activos) and p.get("tipo") != "ollama"
                      and (d.get(n) or [0, 0])[1] >= 3 and not proveedores.en_pausa(n)
                      and not (sin_claude and p.get("tipo") == "claude_code")]
        candidatos.sort(key=lambda n: d[n][0])
        hasta = time.monotonic() + espera
        for nombre in candidatos[:2]:
            falta = hasta - time.monotonic()
            if falta < 3:
                break
            _, p = self.proveedor(nombre)
            partes: list[str] = []
            try:
                async def leer():
                    async for t in proveedores.responder(p, [{"role": "user", "content": prompt}], None,
                                                         max_tokens, 0.1):
                        if isinstance(t, str):
                            partes.append(t)
                await asyncio.wait_for(leer(), falta)
            except Exception as e:  # noqa: BLE001
                proveedores.pausar_si_toca(nombre, e)
                log.info("[agente] plan rapido con %s no pudo: %s", nombre, str(e)[:100] or e.__class__.__name__)
                continue
            texto = re.sub(r"<think>.*?</think>", "", "".join(partes), flags=re.S).strip()
            if texto:
                log.info("[agente] plan rapido con %s", nombre)
                return texto
        return ""


def _cambia_algo(trozo) -> bool:
    if not isinstance(trozo, dict) or trozo.get("t") != "herramienta":
        return False
    nombre, args = trozo.get("nombre"), trozo.get("args")
    if nombre in SEGUN_ARGS:
        return not (isinstance(args, dict) and SEGUN_ARGS[nombre](args))
    return nombre not in SOLO_MIRAN

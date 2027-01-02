"""Todas las piezas de Halo, creadas una vez y conectadas entre si."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import re
import time

from . import costo_cero, local_moe, proveedores, uso_modelos
from .asistente import Asistente
from .casa import solo_la_parte
from .celular_agente import AgenteCelular
from .config import Config
from .discord_web import DiscordWeb
from .embeddings import Embeddings
from .finanzas import Finanzas
from .google_cuenta import CuentaGoogle
from .habla import Habla
from .herramientas import Herramientas
from .memoria import Memoria
from .proactivo import Proactivo
from .tareas import lanzar
from .telefono import Telefono
from .tope_llamada import _TAREAS_LLAMADA
from .voz import Whisper
from .whatsapp import WhatsApp

log = logging.getLogger("cerebro")


class Estado:
    def __init__(self, cfg: Config, emb: Embeddings | None = None, whisper=None, habla=None):
        self.cfg = cfg
        uso_modelos.configurar(cfg.carpeta)
        costo_cero.configurar(cfg)
        self.emb = emb or Embeddings(cfg["memoria"]["embeddings"])
        self.mem = Memoria(cfg.carpeta, self.emb, int(cfg["memoria"].get("lado_foto", 1024)))
        self.google = CuentaGoogle(cfg.carpeta)
        self.telefono = Telefono()
        from .emulador import Emulador
        self.emulador = Emulador()  # lentes virtuales: el celular hace de Halo y la PC lo muestra en /emulador
        from .apps_lentes import AppsLentes
        from .objetos import Objetos
        self.apps = AppsLentes(cfg.carpeta, self.emulador)  # apps Lua para los lentes: instalar, probar, compartir
        self.objetos = Objetos(cfg.carpeta, self.emulador)  # que ve la camara y donde quedaron tus cosas
        from .ensenar_objetos import Ensenar
        self.ensenar = Ensenar(cfg.carpeta, self.emulador)  # fotos de tus cosas para entrenar el reconocedor
        from .aprender import Aprender
        self.aprender = self.objetos.aprender = Aprender(cfg.carpeta, self.emulador)  # modo entrenamiento
        self.aprender.preguntar_claude = self._claude_mira
        self.aprender.puede_claude = lambda: bool(self._cuentas_de_trabajo())
        from .casa import Casa
        self.casa = self.objetos.casa = Casa(cfg.carpeta, self.emulador)  # las partes de su casa
        self.casa.aprendidas = self.aprender.por_zona
        self.aprender.zona = lambda: (self.casa.recorrido or {}).get("zona") or 0
        from .revision import Revision
        from .videos import Videos
        self.revision = Revision(cfg.carpeta, self.aprender, self.objetos, self.casa)  # que lo aprendido no se contamine
        self.videos = Videos(cfg.carpeta, self.objetos, self.aprender, self.casa)  # ensenarle con videos del celular
        self.videos.oir = lambda audio: self.whisper.con_tiempos(audio)
        from .papeles import Papeles
        self.papeles = self.objetos.papeles = Papeles(cfg.carpeta, self.emulador)  # facturas, cartas: lo que muestra a la camara
        self.papeles.preguntar_claude = lambda t, j: self._claude_mira(t, j, 3500)
        self.papeles.con_claude = lambda: self.aprender.claude
        self.papeles.mandar = self._al_celular
        self.papeles.al_leer = lambda p: self.objetos.era_papel(p["tipo"], p["ts"] - 90)
        self.emulador.al_foto = self.papeles.llego_foto
        from .subtitulos import Subtitulos  # lo que se habla en ingles, escrito en la pantalla de los lentes
        self.subtitulos = Subtitulos(cfg.carpeta, lambda *a: self.whisper.oir_ingles(*a), self.emulador.difundir,
                                     lambda t: self._al_celular({"t": "emu_aviso", "texto": t}), lambda: self.whisper.precargar())
        self.emulador.al_cuadro, self.emulador.al_mic = self._cuadro_de_lentes, self._sonido_de_lentes
        self._cam_app = 0.0
        self._ens = None
        from .preparar_llamada import LLAMADA
        async def _vram_libre():
            return (await local_moe.vram()).get("libre") or 0
        self.objetos.vram_libre = _vram_libre
        self.objetos.ultima_pregunta = lambda: float(getattr(self.asistente, "_ultima", 0) or 0)
        self.videos.puede = lambda: not LLAMADA["activa"] and self.asistente._hay_ram_para_fondo()
        self.objetos.hablando = lambda: LLAMADA["activa"]  # en una llamada con Halo, la voz primero
        self.whatsapp = WhatsApp(cfg)
        self.discord = DiscordWeb(cfg, self.whatsapp)  # tu Discord, en otra pestana del mismo navegador oculto
        self.herramientas = Herramientas(cfg, self.google, self.telefono, self.discord)
        self.asistente = Asistente(cfg, self.mem, self.herramientas)
        self.herramientas.mem = self.mem  # para escribir correos con el contexto de lo que venian hablando
        self.herramientas.escribir = self.asistente.escribir_bien
        self.proactivo = Proactivo(self)
        self.asistente.objetos = self.objetos
        self.asistente.papeles = self.papeles
        self.asistente.orden_camara = self._orden_camara
        self.asistente.avisar = self.proactivo.avisar  # "termine de leer tu documento grande" llega como aviso
        self.herramientas.triaje = self.proactivo.triaje  # "no me avises de esto" tambien se dice en el chat
        self.whatsapp.dia.al_leer = self.proactivo.grupos_leidos  # lo nuevo de tus grupos: ¿algo te toca a ti?
        self.telefono.al_quitar = self.proactivo.triaje.reaccion_chat  # abres o descartas: aprende que sigues
        self.asistente.whatsapp = self.whatsapp
        self.herramientas.whatsapp = self.whatsapp  # el modelo tambien puede leer chats por su cuenta
        from .herramientas import _privada
        from .navegador import Navegador
        self.navegador = Navegador(self.whatsapp, _privada)  # paginas y Google Keep con las sesiones del usuario
        self.herramientas.navegador = self.navegador
        self.navegador.siempre = set((cfg.datos.get("navegador") or {}).get("siempre", []))
        self.navegador.aceptar_avisos = bool((cfg.datos.get("navegador") or {}).get("aceptar_avisos", True))
        from .navegador_celular import NavegadorCelular
        self.navegador_cel = NavegadorCelular(self.telefono)  # si la PC queda bloqueada, se sigue en el celular
        self.navegador_cel.siempre = set(self.navegador.siempre)
        self.navegador_cel.aceptar_avisos = self.navegador.aceptar_avisos
        self.herramientas.navegador_cel = self.navegador_cel
        self.boveda = None
        try:  # datos confidenciales cifrados (notas de Keep, claves, cuentas): los modelos solo ven marcadores
            from .boveda import Boveda
            self.boveda = Boveda(self.mem, cfg.carpeta)
            self.mem.boveda = self.asistente.boveda = self.herramientas.boveda = self.boveda
        except Exception as e:
            log.warning("[boveda] no disponible: %s: %s", e.__class__.__name__, str(e)[:120])
        self.herramientas.importar_keep = self._importar_keep
        from .lecciones import Lecciones
        self.lecciones = self.asistente.lecciones = Lecciones(self.mem)  # aprende de sus errores
        from .vigilante import Vigilante  # se da cuenta solo de lo que falla, arregla lo seguro y avisa lo demas
        self.vigilante = Vigilante(self.mem, cfg.carpeta / "logs", self, self.proactivo.avisar)
        from .fichas import Fichas  # completa solo, con fuente comprobable, los datos que faltan de tus contactos
        self.fichas = self.asistente.fichas = self.herramientas.fichas = Fichas(
            self.mem, self.herramientas, cfg, lambda p: self.asistente._completar_nube(p, 2000, 150))
        self.fichas.asistente = self.asistente
        self.whatsapp.dia.ideas = self.proactivo.ideas_de_grupos  # lo nuevo, ya resumido por ideas
        self.whatsapp.dia.verificar = self.proactivo.verificar_grupos  # datos de tus grupos: comprobados en internet
        self.finanzas = Finanzas(cfg)  # tus bancos por Plaid (solo lectura; llaves y accesos solo en esta PC)
        self.herramientas.finanzas = self.finanzas
        from .composio import Composio
        self.composio = Composio(cfg)  # mas apps con tu cuenta de Composio (solo las que agregues)
        self.herramientas.composio = self.composio
        self.herramientas.estado = self  # la investigacion usa los modelos rapidos de Halo
        self.asistente.agente_celular = AgenteCelular(self)
        self.whisper = whisper or Whisper(cfg["voz"], nombres=lambda: self.mem.grafo.nombres_conocidos(),
                                          vocabulario=lambda: self.mem.grafo.vocabulario_voz(),
                                          carpeta=cfg.carpeta)
        # "El cuarto" dicho bajito se tomaba por ruido, y todo lo del cuarto quedaba como de la sala
        self.whisper.esperada = lambda t: bool(self.casa.recorrido) and solo_la_parte(t)
        self.herramientas.whisper = self.whisper  # para escuchar notas de voz de WhatsApp
        self.habla = habla or Habla(cfg["voz"], cfg.carpeta)
        # la voz de Gemini usa la misma clave gratis de Gemini (se lee cada vez: si la cambias, vale al instante)
        self.habla.clave_gemini = lambda: str((cfg["proveedores"].get("gemini") or {}).get("api_key") or "")
        self.telefono.al_nota_voz = self._nota_de_voz
        self.inicio = time.time()
        self.clientes: set = set()  # telefono, web... (funcion para mandarle mensajes a cada uno)

    async def _orden_camara(self, pregunta: str, origen: str = "") -> str | None:
        """Lo que se dice mientras la camara mira: "empieza el recorrido", "esto es la cocina", "esto es el termostato"."""
        from . import casa as c
        from . import subtitulos as sub
        q = c.plano(pregunta)
        if len(q.split()) <= 10 and (sub.APAGAR.search(q) or sub.PRENDER.search(q)):
            prender = not sub.APAGAR.search(q)
            await self.subtitulos.poner(prender)
            return ("Listo: cuando alguien hable en inglés, lo verás escrito en los lentes." if prender else "Apagué los subtítulos.")
        conectada = self.emulador.celular["conectado"] and self.emulador.ultimo_cuadro
        if self.casa.recorrido and c.TERMINA.search(q):
            return await self._fin_recorrido()
        if len(q.split()) <= 14 and c.EMPIEZA.search(q):
            if not conectada:
                return "Para presentarme tu casa enciende primero los lentes virtuales en el celular."
            await self._recorrido()
            return ("Me encanta, empecemos. En cada parte dime dónde estamos, por ejemplo: esta es la entrada, y muéstramela despacio. "
                    "Si quieres que recuerde algo, apúntale y dime qué es.")
        if not conectada:
            return None
        dicho = c.lo_que_presenta(pregunta, bool(self.casa.recorrido))
        libre = origen == "halo" or bool(self.casa.recorrido)  # habla con los lentes puestos: sin formulas
        if libre and not dicho:
            dicho = c.lo_que_dice_con_lentes(pregunta)
        partes, cosas = [n for t, n in dicho if t == "parte"], [n for t, n in dicho if t == "cosa"]
        pasos = [n for t, n in dicho if t == "paso"]
        if not dicho:
            if self.casa.recorrido and not c.ES_PREGUNTA.match(c.RELLENO.sub("", q)) and "?" not in pregunta and not re.search(r"\bhalo\b", q):
                return "Te sigo."  # habla mientras recorre la casa: no es una pregunta, no se busca ni se inventa nada
            return None
        if libre and not self.casa.recorrido and partes:
            await self._recorrido()
        texto = ""
        if partes:  # si nombra varias de paso, esta en la ultima
            n = await asyncio.to_thread(self.casa.entrar, partes[-1])
            await self._recorrido(False)
            texto = f"Bien, {n}. Muéstramela despacio, de varios lados." if self.casa.recorrido["van"] < 12 else f"Bien, {n}."
        en = [await asyncio.to_thread(self.casa.anotar_dicha, x) for x in cosas]
        if len(cosas) == 1:  # lo que apunta: tambien aprende como se ve
            n = await self.objetos.ensenar_aqui(cosas[0], base64.b64decode(self.emulador.ultimo_cuadro))
            texto += f" Anotado: {n}" + (f", en {en[0]}." if en[0] else ". Muéstramelo desde otro lado y repítelo si quieres que lo aprenda mejor.")
            if libre and not en[0]:
                texto = f"Anotado: {n}. ¿En qué parte de la casa estamos?"
        elif cosas:
            lista = ", ".join(c.plano_con_acentos(x) for x in cosas)
            texto += f" Anotado, en {en[0]}: {lista}." if en[0] else f" Anotado: {lista}. ¿En qué parte de la casa estamos?"
        for x in pasos:
            n = await asyncio.to_thread(self.casa.hay_paso, x)
            texto += f" Anotado: por aquí se va {'al ' + n[3:] if n.startswith('el ') else 'a ' + n}. Cuando entres, dímelo."
        await self.casa.decir()
        return texto.strip() or None

    def apps_de_halo(self) -> list[dict]:
        """Las que vienen con Halo, en la misma lista que las instaladas."""
        from .apps_lentes import ficha_de_halo
        mic, cam = ("microfono", "Oír por el micrófono (el audio se queda en tu PC y no se guarda)"), ("camara", "Usar la cámara")
        return [
            ficha_de_halo("subtitulos", "Subtítulos en inglés", "Si alguien habla en inglés, lo que dice sale escrito en la pantalla mientras habla. "
                          "También por voz: \"activa los subtítulos\". La primera vez tarda unos 15 segundos en estar lista.", [mic], self.subtitulos.activa),
            ficha_de_halo("casa", "Presentar mi casa", "Recorre la casa y dile dónde están: \"esta es la cocina\", \"aquí está el termostato\". Al final di "
                          "\"eso es todo\". Enciende primero los lentes virtuales, en modo Siempre escuchando.", [cam, mic], bool(self.casa.recorrido))]

    async def poner_app_de_halo(self, id_: str, activa: bool) -> dict:
        from .apps_lentes import ErrorApp
        if id_ == "halo.subtitulos":
            await self.subtitulos.poner(activa)
        elif id_ == "halo.casa":
            if activa and not (self.emulador.celular["conectado"] and self.emulador.ultimo_cuadro):
                raise ErrorApp("Enciende primero los lentes virtuales en el celular (Ajustes > Lentes Halo)")
            if activa and not self.casa.recorrido:
                await self._recorrido()
            elif not activa and self.casa.recorrido:
                await self._fin_recorrido()
        else:
            raise ErrorApp("esa app no está instalada")
        return next(a for a in self.apps_de_halo() if a["id"] == id_)

    async def _recorrido(self, nuevo: bool = True):
        """Presentar la casa necesita todo encendido: reconocer, recordar y aprender. Al terminar, aprender queda como estaba."""
        if nuevo:
            await asyncio.to_thread(self.casa.empezar)
        if not self.objetos.activa or not self.objetos.recordar:
            await self.objetos.poner(activa=True, recordar=True)
        if not self.aprender.activa:
            self.casa.apagar_despues = True
            self.aprender.poner(activa=True)
            await self.aprender._decir()
        await self.casa.decir()

    async def _fin_recorrido(self) -> str:
        e = await asyncio.to_thread(self.casa.terminar)
        if self.casa.apagar_despues:
            self.casa.apagar_despues = False
            self.aprender.poner(activa=False)
            await self.aprender._decir()
        await self.casa.decir()
        flojas = [z["nombre"] for z in e["zonas"] if (z["acierto"] is not None and z["acierto"] < .8) or z["vistas"] < 12]
        return f"Listo, ya conozco {len(e['zonas'])} partes de tu casa: {', '.join(z['nombre'] for z in e['zonas'][:12])}." + (
            f" Me falta ver mejor {', '.join(flojas[:4])}." if flojas else "")

    async def _al_celular(self, orden: dict):
        """Una orden a los lentes virtuales (tomar una foto grande, mostrar un aviso)."""
        if not self.emulador.celular["conectado"]:
            raise RuntimeError("los lentes virtuales estan apagados")
        for mandar in list(self.clientes):
            with contextlib.suppress(Exception):
                await mandar(orden)

    def _cuentas_de_trabajo(self) -> list[str]:
        """Las cuentas de Claude de trabajo que se pueden usar ahora (en su horario y con cupo)."""
        return [n for n, p in self.asistente._activos_sin_pausa().items() if p.get("tipo") == "claude_code" and p.get("rol") == "trabajo"]

    async def _claude_mira(self, texto: str, jpeg: bytes, maximo: int = 1500) -> str:
        """Una hoja de recortes a la cuenta de Claude de TRABAJO. La personal nunca se usa para esto."""
        cuentas_t = self._cuentas_de_trabajo()
        if not cuentas_t:
            raise RuntimeError("no hay una cuenta de Claude de trabajo disponible (la personal no se usa para esto)")
        _, p = self.asistente.proveedor(cuentas_t[0])
        p = {**p, "modelo": self.asistente.cuota.modelo("complejo", "sonnet", critico=True)}
        partes = [t async for t in proveedores.responder(p, [{"role": "user", "content": texto}], jpeg, maximo, 0.1)
                  if isinstance(t, str)]
        return "".join(partes)

    async def entrenar_ojos(self):
        """El entrenamiento del reconocedor: en la PC, sin ningun modelo de la nube. Al terminar borra las imagenes usadas."""
        t = asyncio.create_task(asyncio.to_thread(self.aprender.entrenar, self.ensenar))
        await asyncio.sleep(0)
        await self.aprender._decir()
        try:
            await t
        except Exception as e:  # noqa: BLE001
            self.aprender.aviso = f"No pude entrenar (no se borró nada): {str(e)[:120]}"
            log.warning("[aprender] %s", self.aprender.aviso)
        if not self.objetos.activa:
            self.aprender.huellas.soltar() if hasattr(self.aprender.huellas, "soltar") else None
        await self.aprender._decir()
        await self.emulador.difundir({"t": "ens_estado", **await asyncio.to_thread(self.ensenar.estado)})

    def _cuadro_de_lentes(self, jpeg_b64: str):
        """Cada imagen de la camara: a reconocer objetos (si esta encendido) y a la app que corre (1 por segundo)."""
        if self.objetos.activa:
            with contextlib.suppress(Exception):
                self.objetos.llego(base64.b64decode(jpeg_b64))
        if self.ensenar.tanda is not None:
            async def ensenar(j=base64.b64decode(jpeg_b64)):
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.ensenar.llego, j)
                    await self.emulador.difundir({"t": "ens_estado", **self.ensenar.estado()})
            if self._ens is None or self._ens.done():
                self._ens = asyncio.get_running_loop().create_task(ensenar())
        if self.apps.corriendo and time.monotonic() - self._cam_app > 1:
            self._cam_app = time.monotonic()
            self._a_la_app({"t": "cam", "jpeg": jpeg_b64})

    def _sonido_de_lentes(self, pcm_b64: str):
        if self.subtitulos.activa:
            self.subtitulos.llego(base64.b64decode(pcm_b64))
        if self.apps.corriendo:
            self._a_la_app({"t": "mic", "pcm": pcm_b64})

    def _a_la_app(self, d: dict):
        t = asyncio.get_running_loop().create_task(self.apps.evento(d))
        _TAREAS_LLAMADA.add(t)
        t.add_done_callback(_TAREAS_LLAMADA.discard)

    def _importar_keep(self, todo: bool = False) -> str:
        """Lo pide el usuario en el chat ("revisa mis notas de Keep"): corre en segundo plano. todo=True vuelve a
        revisar todas las notas con las reglas de ahora."""
        from . import importar_keep
        if importar_keep.ESTADO.get("estado") in ("leyendo", "clasificando"):
            return "Ya estoy revisando tus notas de Keep; te aviso al terminar."

        async def correr():
            try:
                r = await (importar_keep.reprocesar(self) if todo else importar_keep.importar(self))
                tipos = ", ".join(f"{n} de {importar_keep.TIPOS.get(t, t).lower()}" for t, n in
                                  sorted((r.get("por_tipo") or {}).items(), key=lambda x: -x[1]))
                texto = (f"Revisé tus notas de Keep y las ordené por tipo ({tipos or 'nada nuevo'}): "
                         f"{r.get('secretos', 0)} datos confidenciales quedaron en la bóveda y {r.get('datos', 0)} "
                         "datos útiles en tu memoria. Las ves en Memoria > Notas.") if r.get("estado") == "listo" else \
                    f"No terminé de revisar tus notas de Keep: {r.get('error', 'algo falló')}"
            except Exception as e:
                texto = f"No pude revisar tus notas de Keep: {str(e)[:150]}"
            with contextlib.suppress(Exception):
                await self.proactivo.avisar(texto, "🗒️ Notas de Keep")
        lanzar(correr())
        return ("Empecé a revisar tus notas de Keep en segundo plano. Lo confidencial queda cifrado y ningún modelo "
                "ve esos valores; las notas de accesos (claves, codigos, frases de recuperacion) no las lee ningun modelo. "
                "Te aviso al terminar.")

    async def _nota_de_voz(self, m: dict, datos_b64: str, ruta: str):
        """Nota de voz de un chat personal de WhatsApp: se escribe (Whisper, en la PC) y te llega como notificacion
        con el texto y el boton "Escuchar" (en el telefono y en el reloj). Nada se guarda en disco ni en tu memoria."""
        from .whatsapp import audio_a_pcm
        try:
            pcm = await asyncio.to_thread(audio_a_pcm, base64.b64decode(datos_b64))
            seg = len(pcm) / 32000
            # la voz es de otra persona: nunca se guarda para pruebas ni para entrenar tu voz
            texto = (await self.whisper.transcribir(pcm, guardar=False)).strip() if self.whisper else ""
        except Exception as e:
            log.warning("[whatsapp] no pude escribir la nota de voz de %s: %s", m.get("de"), e)
            pcm, seg, texto = b"", 0, ""
        quien = m.get("de") or m.get("chat") or "alguien"
        cuerpo = f"«{texto}»" if texto else "(no se entendio la nota de voz)"
        m["texto"] = f"🎤 nota de voz ({seg:.0f} s): {texto or 'sin texto'}"  # asi Halo te la puede contar luego
        log.info("[whatsapp] nota de voz de %s: %.0f s escrita", quien, seg)
        extra = {}
        # la de Halo (texto + Escuchar) reemplaza a la de WhatsApp de esa nota: asi no llegan dos
        if m.get("wa_clave") and ruta and self.proactivo.conf.get("reemplazar_notas_whatsapp", True):
            extra["reemplaza"] = m["wa_clave"]
        await self.avisar("aviso", titulo=f"🎤 {quien} ({seg:.0f} s)", texto=cuerpo, audio=ruta or None, **extra)

    async def avisar(self, que: str, excepto=None, **extra):
        """Sincroniza: lo que pasa en un dispositivo se refleja al instante en los demas."""
        for mandar in list(self.clientes):
            if mandar is excepto:
                continue
            with contextlib.suppress(Exception):
                await mandar({"t": "sync", "que": que, **extra})

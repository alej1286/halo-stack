"""Servidor del cerebro: WebSocket para hablar en streaming + API para la memoria
y la configuracion. Solo acepta esta PC y tus dispositivos de Tailscale, y siempre
pide el token de vinculacion."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import secrets
import shutil
import tempfile
import ipaddress
import json
import os
import logging
import re
from datetime import datetime
from urllib.parse import urlencode
import time
from pathlib import Path

import httpx
import numpy as np

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from . import asistente as asistente_mod
from . import catalogo, cuentas, documentos, mantenimiento, proveedores, uso_modelos, version_app
from .subtitulos import es_ingles
from .asistente import Asistente
from .guardian import Guardian
from . import local_moe
from .google_cuenta import CuentaGoogle, ErrorGoogle
from .habla import Frases, Habla
from .herramientas import Herramientas
from .celular_agente import AgenteCelular
from .proactivo import Proactivo
from .telefono import Telefono
from .discord_web import DiscordWeb
from .finanzas import ErrorPlaid, Finanzas
from .whatsapp import ErrorWhatsApp, WhatsApp
from .config import GRATIS, Config
from .embeddings import Embeddings
from .memoria import Memoria
from .voz import Whisper
from .tareas import lanzar

log = logging.getLogger("cerebro")
# frase que quedo a medias ("quiero ir a..."): se espera un poco por si sigues hablando
INCOMPLETA = re.compile(r"(\b(y|o|pero|que|de|del|el|la|los|las|un|una|en|con|para|por|porque|como|cuando|si|mi|tu|su|a|al|ni|pues|entonces|o sea|este|eh|em)|,|\.\.\.|…)\s*$", re.I)

VERSION = "1.0.0"
# en una llamada, si a los 22 s no hay respuesta, Halo lo dice y la manda por mensaje al terminar
TOPE_LLAMADA = 22.0
REDES_TAILSCALE = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]
MAX_AUDIO = 16000 * 2 * 120  # 2 minutos de PCM
MAX_ARCHIVOS = 10  # archivos que se leen de una vez
MAX_SUBIDA = 160 * 1024 * 1024  # un archivo subido por HTTP (un FOIA de cientos de paginas escaneadas)


def pagina_ajena(cabeceras) -> bool:
    """Una pagina de internet abierta en esta PC tambien puede llamar a 127.0.0.1 (y hacerse pasar por ella con su DNS). El
    navegador siempre dice de donde viene: se rechaza si no es de aqui. Las paginas locales no piden token, asi que sin esto
    una web cualquiera podia desconectar Google o Plaid, o mirar la camara por el simulador."""
    host = (cabeceras.get("host") or "").rsplit("@", 1)[-1].lower()
    nombre = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if nombre not in ("localhost", "testserver", "") and not nombre.endswith((".ts.net", ".local")):
        try:
            ipaddress.ip_address(nombre)
        except ValueError:
            if "." in nombre:  # un dominio de internet que apunta a esta PC (un nombre sin puntos es de la red propia)
                return True
    origen = (cabeceras.get("origin") or "").lower()
    if origen:
        return origen.split("://", 1)[-1] != host
    return cabeceras.get("sec-fetch-site") == "cross-site" and cabeceras.get("sec-fetch-mode") != "navigate"


def ip_permitida(ip: str, acceso: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip in ("testclient",)
    if a.is_loopback or any(a in r for r in REDES_TAILSCALE):
        return True
    return "lan" in acceso and a.is_private



_TAREAS_LLAMADA: set = set()


async def con_tope_de_llamada(eventos, pregunta: str, avisar, tope: float | None = None):
    """En una llamada nadie espera callado un minuto: si a los `tope` s todavia no hay respuesta (sin contar
    el "dame un segundo"), Halo lo dice, la llamada sigue, y la respuesta te llega como mensaje al terminar."""
    tope = TOPE_LLAMADA if tope is None else tope
    cola_ev: asyncio.Queue = asyncio.Queue()

    async def bombear():
        try:
            async for e in eventos:
                await cola_ev.put(e)
        except Exception as e:  # noqa: BLE001
            await cola_ev.put({"t": "error", "mensaje": str(e) or e.__class__.__name__})
        await cola_ev.put(None)

    bomba = asyncio.create_task(bombear())
    limite = time.monotonic() + tope
    respondio = False
    try:
        while True:
            falta = limite - time.monotonic()
            if respondio or falta > 0:
                try:
                    e = await (cola_ev.get() if respondio else asyncio.wait_for(cola_ev.get(), falta))
                except asyncio.TimeoutError:
                    continue
                if e is None:
                    return
                # "dame un segundo" (frase de espera) no cuenta como respuesta
                if e.get("t") == "delta" and e.get("texto", "").strip() not in asistente_mod.ESPERAS_TXT:
                    respondio = True
                yield e
                continue
            aviso = "Eso me va a tomar un poco más. Te lo mando por mensaje apenas lo tenga."
            yield {"t": "delta", "texto": aviso}
            yield {"t": "fin", "texto": aviso, "proveedor": "espera", "ms": int(tope * 1000)}

            async def terminar():
                texto = ""
                while (e := await cola_ev.get()) is not None:
                    if e.get("t") == "fin":
                        texto = e.get("texto") or texto
                    elif e.get("t") == "delta":
                        texto += e.get("texto", "")
                texto = texto.strip()
                if texto:
                    with contextlib.suppress(Exception):
                        await avisar(f"{pregunta[:120]}\n\n{texto}", "📞 Lo que me preguntaste en la llamada",
                                     urgente=True)
            t = asyncio.create_task(terminar())
            _TAREAS_LLAMADA.add(t)
            t.add_done_callback(_TAREAS_LLAMADA.discard)
            _TAREAS_LLAMADA.add(bomba)  # sigue trabajando por su cuenta (con referencia, que no se pierda)
            bomba.add_done_callback(_TAREAS_LLAMADA.discard)
            bomba = None
            return
    finally:
        if bomba is not None and not bomba.done():
            bomba.cancel()


class Estado:
    def __init__(self, cfg: Config, emb: Embeddings | None = None, whisper=None, habla=None):
        self.cfg = cfg
        uso_modelos.configurar(cfg.carpeta)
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
        self.herramientas.whisper = self.whisper  # para escuchar notas de voz de WhatsApp
        self.habla = habla or Habla(cfg["voz"], cfg.carpeta)
        # la voz de Gemini usa la misma clave gratis de Gemini (se lee cada vez: si la cambias, vale al instante)
        self.habla.clave_gemini = lambda: str((cfg["proveedores"].get("gemini") or {}).get("api_key") or "")
        self.telefono.al_nota_voz = self._nota_de_voz
        self.inicio = time.time()
        self.clientes: set = set()  # telefono, web... (funcion para mandarle mensajes a cada uno)

    async def _orden_camara(self, pregunta: str, origen: str = "") -> str | None:
        """Lo que se dice mientras la camara mira: "empieza el recorrido", "esto es la cocina", "esto es el termostato"."""
        from . import casa as c, subtitulos as sub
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
        asyncio.get_running_loop().create_task(correr())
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


PAGINA_IMPORTAR = """<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Importar memoria</title>
<body style="font-family:system-ui;max-width:520px;margin:24px auto;padding:0 16px;background:#111;color:#eee">
<h2>Importar memoria a Halo Stack</h2>
<p>Elige la copia <b>.halo</b> que exportaste (o un <b>.zip</b> / <b>.db</b> viejo).</p>
<input id="f" type="file" accept=".halo,.zip,.db,application/zip,application/octet-stream" style="margin:12px 0">
<p>Si la copia es de otra PC, escribe la contraseña de tu bóveda (una copia .halo siempre restaura todo):<br>
<input type="text" name="username" autocomplete="username" value="Halo Stack - Bóveda" hidden>
<input id="k" type="password" autocomplete="current-password" style="font-size:16px;margin-top:6px;width:100%"></p>
<p><label><input type="radio" name="m" value="combinar" checked> <b>Combinar</b>: sumar a lo que ya hay
(sin duplicar)</label><br><br>
<label><input type="radio" name="m" value="reemplazar"> <b>Reemplazar</b>: dejar solo lo importado
(antes se guarda una copia de lo actual en la PC)</label></p>
<button id="b" style="font-size:18px;padding:10px 20px">Importar</button>
<pre id="r" style="white-space:pre-wrap;margin-top:16px"></pre>
<script>
b.onclick = async () => {
  if (!f.files.length) { r.textContent = 'Primero elige un archivo.'; return; }
  const modo = document.querySelector('input[name=m]:checked').value;
  if (modo === 'reemplazar' && !confirm('Se reemplaza toda la memoria actual. ¿Seguir?')) return;
  b.disabled = true; r.textContent = 'Subiendo ' + (f.files[0].size / 1e6).toFixed(1) + ' MB...';
  try {
    const h = k.value ? {'X-Clave-Boveda-B64': btoa(String.fromCharCode(...new TextEncoder().encode(k.value)))} : {};
    const res = await fetch(location.pathname + '?modo=' + modo, {method: 'POST', body: f.files[0], headers: h});
    const d = await res.json();
    r.textContent = res.ok ? 'Listo. Ya puedes volver a la app.\n\n' + JSON.stringify(d, null, 1)
                           : 'No se pudo: ' + (d.detail || JSON.stringify(d));
  } catch (e) { r.textContent = 'Error: ' + e; }
};
</script></body></html>"""


async def _vigilar_trabas():
    """Si algo traba el cerebro (trabajo pesado sin hilo aparte), la app deja de recibir el latido y se reconecta.
    Se anota cuando pasa, para encontrarlo."""
    import time as _t
    inicio = _t.monotonic()
    while True:
        antes = _t.monotonic()
        await asyncio.sleep(1)
        retraso = _t.monotonic() - antes - 1
        if retraso > 2:
            # en los primeros 2 minutos se cargan la voz, Whisper y los modelos: es esperable (se anota sin alarma)
            arrancando = _t.monotonic() - inicio < 120
            (log.info if arrancando else log.warning)(
                "[cerebro] se trabo %.1f s%s (nada respondia mientras tanto)", retraso,
                " al arrancar" if arrancando else "")


def _limpiar_huerfanos() -> int:
    """Procesos auxiliares de Python (lectura de documentos en otro proceso) cuyo cerebro ya no existe: con cada
    reinicio quedaban vivos ocupando 1-2 GB cada uno. Solo los de este mismo Python y con el padre muerto."""
    import sys
    import psutil
    # en Windows un entorno virtual lanza el Python base: los procesos aparte corren con ese, no con el del entorno
    mios = {os.path.normcase(os.path.dirname(x)) for x in
            (sys.executable, getattr(sys, "_base_executable", ""), sys.base_prefix + os.sep + "python.exe") if x}
    n = 0
    for pr in psutil.process_iter(["name", "cmdline", "exe"]):
        with contextlib.suppress(Exception):
            cmd = " ".join(pr.info["cmdline"] or [])
            if "python" in (pr.info["name"] or "").lower() and re.search(
                    r"(entrenar_whisper|comparar_qwen|comparar_whisper|comparar_voz)\.py|cerebro\.(comparar_\w+)", cmd):
                pr.kill()  # entrenamiento o prueba de voz de un cerebro anterior: nadie va a usar su resultado
                n += 1
                continue
            m = re.search(r"spawn_main\(parent_pid=(\d+)", cmd)
            if not m or "python" not in (pr.info["name"] or "").lower():
                continue
            if os.path.normcase(os.path.dirname(pr.info["exe"] or "")) not in mios:
                continue  # de otro programa: no se toca
            if not psutil.pid_exists(int(m.group(1))):
                pr.kill()
                n += 1
    return n


def crear_app(estado: Estado, tareas_fondo: bool = True) -> FastAPI:
    cfg = estado.cfg

    async def _whatsapp_arrancar():
        await asyncio.sleep(30)
        # si el navegador anterior todavia no termino de cerrarse (tras actualizar), su perfil sigue
        # ocupado: se reintenta unas veces antes de rendirse
        for intento in range(4):
            try:
                await estado.whatsapp.iniciar()
                if estado.discord.configurado:
                    await estado.discord.iniciar()
                return
            except Exception as e:
                estado.whatsapp.ultimo_error = str(e)
                log.warning("[whatsapp] no arranco (intento %d): %s", intento + 1, e)
                await asyncio.sleep(30 * (intento + 1))

    @contextlib.asynccontextmanager
    async def ciclo(app: FastAPI):
        tareas = []
        from . import automejora, cargas
        cargas.configurar(cfg.carpeta)
        try:  # tablas de la automejora; la primera vez, antes, una copia .zip de la memoria en respaldos/
            if (copia := await asyncio.to_thread(automejora.preparar, estado.mem)):
                log.info("[automejora] tablas nuevas; copia previa: %s", copia)
        except Exception as e:  # noqa: BLE001
            log.warning("[automejora] no prepare las tablas: %s", e)
        if tareas_fondo:
            # tu Claude Pro recibe las herramientas de Halo por MCP (llama de vuelta a este servidor)
            proveedores.MCP_HALO = {"url": f"http://127.0.0.1:{int(cfg['servidor'].get('puerto', 8765))}",
                                    "token": cfg["servidor"]["token"], "carpeta": str(cfg.carpeta)}
            with contextlib.suppress(Exception):
                local_moe.limpiar_al_arrancar(cfg)  # una prueba cortada a mitad no deja nada raro
            with contextlib.suppress(Exception):
                if n := await asyncio.to_thread(_limpiar_huerfanos):
                    log.info("[cerebro] cerre %d proceso(s) huerfano(s) de un arranque anterior", n)
            async def calentar():
                try:
                    voz = asyncio.create_task(estado.habla.precargar())  # proceso aparte: arranca en paralelo
                    await estado.emb.precargar()
                    await estado.mem.preparar()
                    _, p = estado.asistente.proveedor(None)
                    await proveedores.precalentar(p)
                    for q in cfg.proveedores_activos().values():
                        if q["tipo"] == "claude_code":  # Claude Pro ya arrancado y esperando
                            await proveedores.precalentar(q)
                    # el oido (Whisper) se carga al arrancar solo con "dejar todo cargado"; si no, la primera vez que
                    # hablas (acuerdo del 24/12: por defecto se carga al hablar). Ademas cargarlo al arrancar trababa
                    # el cerebro varios segundos
                    from . import preparar_llamada as _pl_arranque
                    if _pl_arranque.todo_cargado(cfg):
                        await estado.whisper.precargar()
                    await voz
                    estado.asistente.despertar()  # enlazar al grafo lo que este pendiente
                    print("[cerebro] listo")
                except Exception as e:
                    print(f"[cerebro] aviso al calentar: {e!r}")

            async def _correcciones():
                """Correcciones que el usuario pidio (archivo correcciones.json en la carpeta de Halo, solo en la PC):
                [{"recuerdo": id, "texto": "..."}]. Se aplican como dichas por el y el archivo queda como aplicado.
                Despues se revisa quien es quien en el grafo."""
                ruta = cfg.carpeta / "correcciones.json"
                if ruta.exists():
                    try:
                        for c in json.loads(ruta.read_text(encoding="utf-8")):
                            ok = await estado.mem.editar(int(c["recuerdo"]), str(c["texto"]), origen="usuario",
                                                         motivo="corregido por el usuario")
                            log.info("[memoria] correccion del recuerdo %s: %s", c["recuerdo"], "hecha" if ok else "no")
                        ruta.rename(ruta.with_name(f"correcciones-aplicadas-{int(time.time())}.json"))
                    except Exception as e:
                        log.warning("[memoria] no pude aplicar correcciones.json: %s", e)
                try:
                    n = await asyncio.to_thread(estado.mem.limpiar_etiquetas)
                    rep = await asyncio.to_thread(estado.mem.grafo.reparar_identidades)
                    log.info("[grafo] quien es quien revisado: %s (etiquetas quitadas: %d)", rep, n)
                    estado.asistente.despertar()  # lo que quedo por enlazar, se enlaza con quien es quien
                except Exception as e:
                    log.warning("[grafo] no pude revisar quien es quien: %s", e)

            async def _vigilar_sesiones():
                """Cada 5 min: si el acceso de WhatsApp o Discord caduco (piden QR otra vez), las apps lo sepan al
                instante (numerito en Ajustes) y suene UNA notificacion; al volver a vincular, se quita sola."""
                await asyncio.sleep(120)
                antes: dict = {}
                while True:
                    try:
                        ahora = await _sesiones()
                        if ahora != antes:
                            await estado.avisar("sesiones")  # la app vuelve a leer /sesiones
                        # la notificacion la manda proactivo.revisar_sesiones (confirmada en dos revisiones): aqui
                        # solo se avisa a las apps para el numerito, sin repetir la notificacion
                        antes = ahora
                    except Exception as e:  # noqa: BLE001
                        log.info("[sesiones] no pude revisar: %s", e)
                    await asyncio.sleep(300)

            async def _revisar_modelos():
                """Cada 6 h: que modelos de la nube funcionan; los que no, en pausa hasta la proxima (ver
                salud_modelos). Los que fallaron antes del reinicio siguen en pausa."""
                from . import salud_modelos
                with contextlib.suppress(Exception):
                    salud_modelos.aplicar_al_arrancar(cfg.carpeta)
                await asyncio.sleep(300)
                completa = 0.0
                d: dict = {}
                while True:
                    with contextlib.suppress(Exception):
                        if time.time() - completa >= salud_modelos.CADA or not d:
                            d = await salud_modelos.revisar(cfg, estado.proactivo.avisar)
                            completa = time.time()
                        elif salud_modelos.pasajeros(d):
                            # los que estaban ocupados o no contestaron: se vuelven a probar a la media hora y, si
                            # funcionan, vuelven ya (sin esperar 6 h)
                            d = await salud_modelos.revisar(cfg, estado.proactivo.avisar,
                                                            solo=salud_modelos.pasajeros(d))
                    await asyncio.sleep(salud_modelos.proxima(d) if d else 1800)

            async def _calentar_vision():
                """La primera vez que se usa la tarjeta para reconocer objetos, Windows carga ~1.5 GB de librerias y todo lo demas se queda
                parado (11 s medidos): justo cuando encendias los lentes y abrias la pagina. Se hace al arrancar."""
                await asyncio.sleep(20)
                for f in estado.videos.pendientes():
                    estado.videos.agregar(f)  # se reinicio a medias
                modelo = cfg.carpeta / "vision" / "dinov2-small.onnx"
                if not estado.objetos.activa or not modelo.is_file():
                    return

                def hacer():
                    from .aprender import Huellas
                    h = Huellas(modelo.parent)
                    h.gpu = True
                    h._cargar()
                    h.soltar()
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(hacer)

            async def _entrenar_ojos():
                """Una vez al dia, de madrugada o cuando la PC este libre: sin llamadas, con RAM y sin que le estes hablando."""
                while True:
                    await asyncio.sleep(1200)
                    try:
                        if estado.revision.toca() and not estado.emulador.celular.get("conectado") and estado.asistente._hay_ram_para_fondo():
                            await asyncio.to_thread(estado.revision.revisar)
                    except Exception as e:  # noqa: BLE001
                        log.warning("[revision] %s", str(e)[:200])
                    with contextlib.suppress(Exception):
                        if estado.asistente._hay_ram_para_fondo():
                            await estado.aprender.ponerse_al_dia()
                    with contextlib.suppress(Exception):
                        a = estado.asistente
                        if a._hay_ram_para_fondo() and time.monotonic() - a._ultima > 300 \
                                and await asyncio.to_thread(estado.aprender.toca_entrenar):
                            await estado.entrenar_ojos()

            async def _armonia_nocturna():
                """Cada dia a las 5:30 (despues del mantenimiento y los examenes): el chequeo general de todo lo
                acordado. Solo avisa si algo no cumple."""
                from . import armonia, fichas as _fx
                while True:
                    await asyncio.sleep(_fx.hasta_la_madrugada(hora=5) + 1800)
                    with contextlib.suppress(Exception):
                        r = await armonia.revisar(estado, _sesiones)
                        # y la rapidez real de cada tipo de pregunta (sin guardar nada), contra la noche anterior
                        anterior = None
                        with contextlib.suppress(Exception):
                            anterior = json.loads((cfg.carpeta / "rapidez_medida.json").read_text(encoding="utf-8"))
                        with contextlib.suppress(Exception):
                            nueva = await armonia.medir_rapidez(estado, fondo=True)
                            r["checks"] += armonia.comparar_rapidez(nueva, anterior)
                            r["ok"] = not [c for c in r["checks"] if not c["ok"] and c["grave"]]
                            r["total"] = len(r["checks"])
                            (cfg.carpeta / "armonia.json").write_text(json.dumps(r, ensure_ascii=False, indent=1),
                                                                      encoding="utf-8")
                        if not r["ok"]:
                            titulo, texto = armonia.aviso(r)
                            await estado.proactivo.avisar(texto, titulo)

            async def _precalentar_recursos():
                """Deja listo el proceso que mide la PC (y su memoria de video): la primera vez que abres "Uso de la PC"
                tardaba 15 s; despues del arranque (sin estorbarlo) se mide una vez detras."""
                await asyncio.sleep(240)
                with contextlib.suppress(Exception):
                    from . import recursos
                    estado._recursos = await asyncio.get_running_loop().run_in_executor(
                        recursos.proceso(), recursos.medir, str(cfg.carpeta))

            async def _revisar_cuentas():
                await asyncio.sleep(30)  # despues del arranque, sin estorbar
                while True:
                    try:
                        if await cuentas.identificar_todos(cfg):
                            await estado.avisar("config", **cfg.publico())
                    except Exception as e:
                        log.warning("[cuentas] no pude revisar las cuentas: %s", e)
                    await asyncio.sleep(12 * 3600)

            async def _revisar_catalogo():
                await asyncio.sleep(90)  # despues del arranque, sin estorbar
                while True:
                    try:
                        r = await catalogo.actualizar(cfg)
                        if r:
                            log.info("[catalogo] modelos revisados: %s", {k: v.get("modelo") or v.get("error")
                                                                         for k, v in r.items()})
                            await estado.avisar("config", **cfg.publico())
                    except Exception as e:
                        log.warning("[catalogo] no pude revisar los modelos: %s", e)
                    # si alguno estaba ocupado (Google en horas pico) se vuelve a mirar en una hora
                    await asyncio.sleep(3600 if catalogo.hay_ocupados else catalogo.CADA)

            from . import copias

            async def _revision_casos():
                from . import consultas as _cons
                await asyncio.sleep(600)
                while True:
                    try:
                        if _cons.toca(cfg, time.time()):
                            await estado.avisar("consulta_auto")  # el celular conectado la hace detras de la pantalla
                    except Exception as e:
                        log.info("[consultas] no pude pedir la revision: %s", e)
                    await asyncio.sleep(1800)

            async def _keep_semanal():
                """Tus notas de Keep: una vez por semana se revisan las nuevas o cambiadas (si hay sesion)."""
                await asyncio.sleep(1800)
                while True:
                    with contextlib.suppress(Exception):
                        if time.time() - float(estado.mem.meta("keep_ultimo") or 0) > 7 * 86400 and \
                                estado.boveda is not None and await estado.navegador.google_conectado():
                            estado.mem.meta("keep_ultimo", str(time.time()))
                            estado._importar_keep()
                    await asyncio.sleep(6 * 3600)

            async def _proteger_viejos():
                await asyncio.sleep(60)
                if estado.boveda is not None:
                    with contextlib.suppress(Exception):
                        from . import importar_keep
                        await asyncio.to_thread(importar_keep.corregir_titulos, estado)
                        if r := await asyncio.to_thread(importar_keep.numeros_reconocidos, estado):
                            log.info("[keep] reconocido y guardado en la boveda: %s", ", ".join(r))
                with contextlib.suppress(Exception):
                    n = await estado.mem.restaurar_lo_del_usuario()
                    if n:
                        log.info("[memoria] %d datos tuyos vueltos a como los dejaste", n)
                if estado.boveda is not None:
                    try:
                        await estado.boveda.proteger_existentes()
                        a_num = (cfg.datos.get("consultas") or {}).get("a_number_id")
                        await estado.boveda.unir_repetidos({int(a_num)} if a_num else set())
                        await asyncio.to_thread(estado.boveda.limpiar_invalidos)
                        if n := await asyncio.to_thread(estado.asistente.proteger_biblioteca):
                            log.info("[boveda] %d documentos de tu biblioteca protegidos", n)
                        if n := await asyncio.to_thread(estado.boveda.titular):
                            log.info("[boveda] %d titulos claros", n)
                    except Exception as e:
                        log.warning("[boveda] no pude proteger lo viejo: %s", e.__class__.__name__)
                try:
                    log.info("[grafo] orden: %s", await asyncio.to_thread(estado.mem.grafo.depurar))
                except Exception as e:
                    log.warning("[grafo] no pude ordenar: %s", e)

            from . import preparar_llamada as _pl
            tareas = [asyncio.create_task(calentar()),
                      asyncio.create_task(mantenimiento.programar(cfg, estado.mem, estado.asistente)),
                      asyncio.create_task(estado.proactivo.programar()),
                      asyncio.create_task(estado.fichas.programar(estado.proactivo.avisar)),
                      asyncio.create_task(estado.vigilante.programar()),
                      asyncio.create_task(_keep_semanal()),
                      asyncio.create_task(version_app.programar(cfg, estado.avisar)),
                      asyncio.create_task(Guardian(cfg).programar()),  # si Ollama se cae, lo levanta
                      asyncio.create_task(estado.asistente.programar_archivero()),
                      asyncio.create_task(estado.asistente.programar_optimizacion()),
                      asyncio.create_task(estado.asistente.programar_vectores_biblioteca()),
                      asyncio.create_task(_vigilar_trabas()),
                      asyncio.create_task(_ev().programar(estado)),
                      # la voz local se suelta a los 10 min sin hablar, salvo en llamada o con "dejar todo cargado"
                      asyncio.create_task(estado.habla.local.vigilar(
                          lambda: _pl.LLAMADA["activa"] or _pl.todo_cargado(cfg))),
                      asyncio.create_task(local_moe.vigilar(estado.asistente)),  # modelo local grande: arranca y se cuida solo
                      asyncio.create_task(_revisar_cuentas()),
                      asyncio.create_task(_vigilar_sesiones()),
                      asyncio.create_task(_precalentar_recursos()),
                      asyncio.create_task(_revisar_modelos()),
                      asyncio.create_task(_armonia_nocturna()),
                      asyncio.create_task(_calentar_vision()),
                      asyncio.create_task(_entrenar_ojos()),
                      asyncio.create_task(_revisar_catalogo()),  # el mejor modelo gratis de cada servicio
                      asyncio.create_task(_correcciones()),
                      asyncio.create_task(_proteger_viejos()),
                      asyncio.create_task(copias.programar(estado)),
                      asyncio.create_task(_revision_casos())]  # corte y USCIS: una vez al dia, sola  # copia cifrada automatica (Drive y/o carpeta)  # secretos guardados antes de la boveda: cifrados  # de que cuenta es cada clave (solo lee)
            if estado.whatsapp.conf["activo"] or estado.discord.configurado:
                # tu WhatsApp y/o tu Discord vinculados: el navegador propio arranca solo
                tareas.append(asyncio.create_task(_whatsapp_arrancar()))
            if estado.whatsapp.conf["activo"]:
                def _transcribir():
                    w = getattr(estado.asistente.herramientas, "whisper", None)
                    return (lambda pcm: w.transcribir(pcm, idioma=None)) if w is not None else None
                tareas.append(asyncio.create_task(estado.whatsapp.dia.programar(_transcribir)))
        yield
        local_moe.parar()
        for t in tareas:
            t.cancel()
        with contextlib.suppress(Exception):
            await estado.discord.apagar()
        with contextlib.suppress(Exception):
            await estado.whatsapp.apagar()
        await estado.asistente.terminar()
        await proveedores.caliente.soltar()
        estado.habla.cerrar()
        estado.mem.cerrar()

    app = FastAPI(title="Halo Stack", version=VERSION, docs_url=None, redoc_url=None, lifespan=ciclo)

    def token_ok(t: str | None) -> bool:
        return bool(t) and hmac.compare_digest(t, cfg["servidor"]["token"])

    @app.middleware("http")
    async def _guardia(request: Request, call_next):
        t_inicio = time.perf_counter()
        ip = request.client.host if request.client else ""
        if not ip_permitida(ip, cfg["servidor"].get("acceso", "tailscale")):
            return JSONResponse({"error": "red no permitida"}, status_code=403)
        if pagina_ajena(request.headers):
            return JSONResponse({"error": "pedido de otra pagina"}, status_code=403)
        # /app: descarga de la app Android (solo desde tus dispositivos de Tailscale)
        abiertas = request.url.path in ("/salud", "/app", "/app/version", "/app/HaloStack.apk") or (
            request.url.path in ("/vincular", "/vincular/datos", "/google", "/google/cliente", "/google/conectar", "/google/callback",
                                 "/google/desconectar", "/whatsapp", "/whatsapp/qr.png", "/whatsapp/estado",
                                 "/whatsapp/iniciar", "/whatsapp/codigo", "/whatsapp/pantalla.jpg",
                                 "/whatsapp/diagnostico", "/discord", "/discord/iniciar", "/discord/estado",
                                 "/discord/qr.png", "/discord/pantalla.jpg", "/discord/diagnostico",
                                 "/discord/probar", "/plaid", "/plaid/llaves", "/plaid/estado",
                                 "/plaid/link_token", "/plaid/conectar", "/plaid/quitar", "/emulador")
                             and ip in ("127.0.0.1", "::1", "testclient")) or (
            # enlaces de un solo uso (10 min) para bajar/subir la memoria desde el navegador del telefono
            request.url.path.startswith("/memoria/x/")) or (
            # la version web de la app (archivos publicos; los datos siguen pidiendo token)
            request.url.path == "/web" or request.url.path.startswith("/web/"))
        if not abiertas:
            auth = request.headers.get("authorization", "")
            if not token_ok(auth.removeprefix("Bearer ").strip() or request.query_params.get("token")):
                return JSONResponse({"error": "token invalido"}, status_code=401)
        respuesta = await call_next(request)
        respuesta.headers["x-ms"] = f"{(time.perf_counter() - t_inicio) * 1000:.1f}"  # tiempo en el servidor
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and respuesta.status_code < 400:
            ruta = request.url.path
            que = ("memoria" if ruta.startswith(("/memorias", "/memoria", "/grafo")) else
                   "config" if ruta.startswith(("/config", "/google")) else
                   "chat" if ruta.startswith(("/llamada", "/historial")) else None)
            if que:  # con la config va la parte publica (sin claves) para refrescar los modelos al instante
                lanzar(estado.avisar(que, **(cfg.publico() if que == "config" else {})))
        return respuesta

    # ------------------------------------------------------------------ basico
    @app.get("/salud")
    async def salud():
        return {"ok": True, "version": VERSION}

    @app.get("/estado")
    async def estado_get():
        return {"version": VERSION, "activo_desde": estado.inicio, **cfg.publico(),
                "en_linea": len(estado.clientes), "celular_conectado": estado.telefono.conectado,
                "memoria": estado.mem.estadisticas(),
                "voz": getattr(estado.whisper, "descripcion", ""),
                "ultimo_mantenimiento": estado.mem.meta("ultimo_mantenimiento")}

    # ------------------------------------------------------------------ config
    @app.put("/config/proveedor/{nombre}")
    async def config_proveedor(nombre: str, datos: dict = Body(...)):
        provs = cfg["proveedores"]
        if nombre not in provs:
            raise HTTPException(404, "proveedor desconocido")
        if nombre in GRATIS:
            # perfil gratis: solo se usa si confirmaste la condicion de tu cuenta; cambiar la clave o la URL la
            # desconfirma (puede ser otra cuenta)
            if "confirmo_gratis" in datos and type(datos["confirmo_gratis"]) is not bool:
                raise HTTPException(400, "Confirmación inválida")
            if any(k in datos and datos[k] != provs[nombre].get(k) for k in ("api_key", "url")):
                provs[nombre]["confirmo_gratis"] = False
            if "confirmo_gratis" in datos:
                provs[nombre]["confirmo_gratis"] = datos["confirmo_gratis"]
            if "tope_tokens_dia" in datos and nombre == "openai_gratis":
                v = datos["tope_tokens_dia"]
                if type(v) is not int or not 10000 <= v <= 10000000:
                    raise HTTPException(400, "El tope debe ser un entero entre 10000 y 10000000")
                provs[nombre]["tope_tokens_dia"] = v
        if "generativelanguage.googleapis.com" in str(provs[nombre].get("url", "")) and nombre not in GRATIS:
            # Gemini: con facturacion activa en el proyecto de la clave, Google no entrena con lo que recibe y
            # puede recibir tus datos; sin confirmar, solo preguntas sin datos tuyos. Otra clave: hay que reconfirmar
            if "facturacion_confirmada" in datos and type(datos["facturacion_confirmada"]) is not bool:
                raise HTTPException(400, "Confirmación inválida")
            if "api_key" in datos and datos["api_key"] != provs[nombre].get("api_key"):
                provs[nombre]["facturacion_confirmada"] = False
            if "facturacion_confirmada" in datos:
                provs[nombre]["facturacion_confirmada"] = datos["facturacion_confirmada"]
        if nombre == "cloudflare_gratis" and "cuenta_id" in datos:
            cuenta = str(datos.pop("cuenta_id") or "").strip().lower()
            if not re.fullmatch(r"[0-9a-f]{32}", cuenta):
                raise HTTPException(400, "El ID de la cuenta de Cloudflare son 32 letras y números (está en el panel)")
            if cuenta != provs[nombre].get("cuenta_id") and "confirmo_gratis" not in datos:
                provs[nombre]["confirmo_gratis"] = False  # otra cuenta: hay que volver a confirmar el plan Free
            provs[nombre]["cuenta_id"] = cuenta
            provs[nombre]["url"] = f"https://api.cloudflare.com/client/v4/accounts/{cuenta}/ai/v1"
            datos["url"] = provs[nombre]["url"]  # para que se busquen sus modelos
        if nombre in catalogo.PERFILES and datos.get("modelo") and not catalogo.es_gratis(
                catalogo.PERFILES[nombre][0], catalogo._sin_prefijo(str(datos["modelo"]))):
            raise HTTPException(400, "Ese modelo no es gratis en este servicio: elige uno de $0")
        if "modelo_auto" in datos and type(datos["modelo_auto"]) is not bool:
            raise HTTPException(400, "modelo_auto debe ser verdadero o falso")
        recomendado = provs[nombre].get("modelo_recomendado") or ""
        if datos.get("modelo_auto") is True:
            datos.pop("modelo", None)  # automatico: manda el que eligio Halo
            provs[nombre]["modelo_auto"] = True
            if recomendado:
                provs[nombre]["modelo"] = recomendado
        elif "modelo" in datos and nombre in catalogo.PERFILES and str(datos["modelo"] or "") != (
                provs[nombre].get("modelo") or ""):
            provs[nombre]["modelo_auto"] = False  # lo elegiste tu: se respeta hasta que vuelvas a automatico
        elif datos.get("modelo_auto") is False:
            provs[nombre]["modelo_auto"] = False
        for k in ("api_key", "modelo", "activado", "url"):
            if k in datos:
                provs[nombre][k] = datos[k]
        # pediste usar Gemini: al poner su API key pasa a ser el modelo principal (si antes era uno local)
        m = cfg["modelo"]
        if (nombre == "gemini" and datos.get("api_key") and m.get("preferir_gemini", True)
                and "gemini" in cfg.proveedores_activos()
                and cfg["proveedores"].get(m.get("principal"), {}).get("tipo") == "ollama"):
            m["principal"] = "gemini"
        cfg.guardar()
        if ("api_key" in datos or "url" in datos or datos.get("modelo_auto") is True) and nombre in catalogo.PERFILES:
            # clave nueva o vuelve a automatico: se buscan sus modelos y se elige el mejor gratis (de fondo)
            hermanos = {n for n, q in provs.items() if n == nombre or q.get("clave_de") == nombre}
            asyncio.get_running_loop().create_task(catalogo.actualizar(cfg, solo=hermanos))
        if "api_key" in datos or "url" in datos:
            # clave nueva: se averigua de que cuenta es (OpenAI y Mistral lo dicen; Google y Groq no)
            try:
                await asyncio.wait_for(cuentas.identificar_todos(cfg), 12)
            except Exception as e:
                log.warning("[cuentas] no pude revisar la cuenta de %s: %s", nombre, e)
        if provs[nombre]["tipo"] == "claude_code" and nombre in cfg.proveedores_activos():
            asyncio.get_running_loop().create_task(proveedores.precalentar(provs[nombre]))
        return cfg.publico()

    # ------------------------------------------------------------------ Composio (mas herramientas)
    def _composio_error(e: Exception):
        from .composio import ErrorComposio
        if isinstance(e, ErrorComposio):
            raise HTTPException(400, str(e))
        log.info("[composio] %s", str(e)[:200])
        raise HTTPException(502, "No pude hablar con Composio ahora. Intenta en un rato.")

    # ------------------------------------------------------------------ busqueda web gratis (Tavily)
    @app.get("/web-gratis")
    async def web_gratis_estado():
        from . import web_gratis
        clave = str(estado.cfg.datos.get("herramientas", {}).get("tavily_api_key") or "")
        return {"tavily": bool(clave), "final": clave[-4:] if len(clave) > 8 else "",
                "usados": web_gratis.tavily_usados(estado.cfg.carpeta), "tope": web_gratis.TAVILY_TOPE_MES}

    @app.put("/web-gratis/tavily")
    async def web_gratis_tavily(datos: dict = Body(...)):
        """La clave gratis de Tavily va directo a la PC y se queda solo alli. Se prueba antes de guardarla."""
        from . import web_gratis
        clave = str(datos.get("api_key") or "").strip().strip('"').strip("'")
        if clave:
            if len(clave) < 10 or " " in clave:
                raise HTTPException(400, "Esa no parece una clave de Tavily (empieza con tvly-).")
            try:
                ok = await web_gratis.tavily_probar(estado.herramientas._http, clave)
            except Exception:  # noqa: BLE001
                raise HTTPException(502, "No pude hablar con Tavily ahora. Intenta en un rato.") from None
            if not ok:
                raise HTTPException(400, "Tavily no aceptó esa clave. Cópiala otra vez en app.tavily.com.")
            web_gratis.anotar_prueba(estado.cfg.carpeta)
        estado.cfg.datos.setdefault("herramientas", {})["tavily_api_key"] = clave
        estado.cfg.guardar()
        return await web_gratis_estado()

    @app.get("/composio")
    async def composio_estado(revisar: bool = False):
        d = estado.composio.publico()
        if revisar and estado.composio.configurado and estado.composio.apps:
            try:
                d["detalle"] = await estado.composio.estado_apps()
            except Exception as e:  # noqa: BLE001
                d["error"] = str(e)[:200]
        return d

    @app.put("/composio/clave")
    async def composio_clave(datos: dict = Body(...)):
        """La API key va directo a la PC y se queda solo alli (el telefono nunca la vuelve a ver)."""
        from .composio import ErrorComposio
        clave = str(datos.get("api_key") or "")
        anterior = str(estado.composio.conf.get("api_key") or "")
        try:
            estado.composio.guardar_clave(clave)
            if clave:
                await estado.composio.probar()
        except Exception as e:  # noqa: BLE001
            if clave:  # no funciono: se deja la que habia
                with contextlib.suppress(ErrorComposio):
                    estado.composio.guardar_clave(anterior)
            _composio_error(e)
        return estado.composio.publico()

    @app.get("/composio/apps")
    async def composio_apps(buscar: str = "", cursor: str = ""):
        try:
            return await estado.composio.explorar(buscar, cursor)
        except Exception as e:  # noqa: BLE001
            _composio_error(e)

    @app.post("/composio/apps/{slug}")
    async def composio_agregar(slug: str):
        estado.composio.agregar(slug)
        return estado.composio.publico()

    @app.delete("/composio/apps/{slug}")
    async def composio_quitar(slug: str):
        estado.composio.quitar(slug)
        return estado.composio.publico()

    @app.post("/composio/apps/{slug}/conectar")
    async def composio_conectar(slug: str):
        try:
            return await estado.composio.conectar(slug)
        except Exception as e:  # noqa: BLE001
            _composio_error(e)

    @app.get("/claude/cuota")
    async def claude_cuota():
        return estado.asistente.cuota.estado()

    @app.put("/claude/cuota")
    async def claude_cuota_modo(datos: dict = Body(...)):
        try:
            estado.asistente.cuota.poner_modo(str(datos.get("modo", "")))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return estado.asistente.cuota.estado()

    @app.put("/config/principal")
    async def config_principal(datos: dict = Body(...)):
        if datos.get("nombre") != "auto" and datos.get("nombre") not in cfg.proveedores_activos():
            raise HTTPException(400, "ese proveedor no esta listo")
        cfg["modelo"]["principal"] = datos["nombre"]
        cfg.guardar()
        return cfg.publico()

    @app.post("/config/cuentas/identificar")
    async def identificar_cuentas():
        """Vuelve a averiguar de que cuenta es cada clave y cada sesion de Claude Pro."""
        await asyncio.wait_for(cuentas.identificar_todos(cfg), 60)
        return cfg.publico()

    def modelo_con_uso(nombre):
        p = estado.cfg["proveedores"].get(nombre)
        if not p or p.get("tipo") != "openai" or not p.get("modelo") or not uso_modelos.nube(p.get("url")):
            raise HTTPException(404, "Modelo de nube desconocido")
        return p

    @app.get("/uso-modelos")
    async def ver_uso_modelos():
        """Intentos de chat de Halo por modelo de nube hoy (dia UTC) y el limite local opcional. No es la factura."""
        filas = []
        activos = estado.cfg.proveedores_activos()
        for nombre, p in estado.cfg["proveedores"].items():
            if p.get("tipo") != "openai" or not uso_modelos.nube(p.get("url")):
                continue
            filas.append({"id": nombre, "nombre": p.get("nombre", nombre), "modelo": p.get("modelo") or "",
                          "listo": nombre in activos, "gratis": nombre in GRATIS,
                          "correo_cuenta": cuentas.nombre_cuenta(p),
                          "cuenta_detalle": (p.get("cuenta_detectada") or {}).get("detalle") or "",
                          "tope_tokens_dia": p.get("tope_tokens_dia"),
                          **uso_modelos.estado(p["url"], p.get("modelo") or "")})
        # el interruptor de Ajustes enciende o apaga el agente (investiga en tus cuentas antes de responder)
        ref = cfg["modelo"].get("precio_referencia") or {}
        est = uso_modelos.estimado(float(ref.get("entrada", 1.5)), float(ref.get("salida", 7.5)))
        claude = 0
        with contextlib.suppress(Exception):  # cuantas preguntas resolvio tu Claude Pro en 30 dias (precio fijo)
            usos = json.loads((cfg.carpeta / "cuota_claude.json").read_text(encoding="utf-8")).get("usos", [])
            claude = sum(1 for u in usos if time.time() - float(u) < 30 * 86400)
        return {"modelos": filas, "dia": "UTC", "planificar_consultas": bool(cfg["modelo"].get("agente", True)),
                "estimado": {**est, "referencia": ref.get("nombre", ""), "fuente": ref.get("fuente", ""),
                             "claude_pro_usos_30d": claude}}

    @app.put("/funciones/planificar-consultas")
    async def configurar_planificacion(datos: dict = Body(...)):
        valor = datos.get("activo")
        if type(valor) is not bool:
            raise HTTPException(400, "Se requiere un valor booleano")
        cfg["modelo"]["agente"] = valor
        cfg.guardar()
        return {"activo": valor}

    @app.put("/uso-modelos/{nombre}")
    async def cambiar_uso_modelos(nombre: str, datos: dict = Body(...)):
        p = modelo_con_uso(nombre)
        try:
            uso_modelos.limite(p["url"], p["modelo"], datos.get("limite_local"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except OSError as e:
            raise HTTPException(500, "No se pudo guardar el límite local") from e
        return uso_modelos.estado(p["url"], p["modelo"])

    # ------------------------------------------------------------------ navegador de Halo
    @app.get("/navegador/estado")
    async def navegador_estado():
        n = estado.navegador
        return {"google": await n.google_conectado(), "ventana_abierta": n.sesion_en_curso,
                "ultimo_inicio": n.ultimo_inicio, "aceptar_avisos": n.aceptar_avisos,
                "siempre": sorted(n.siempre)}

    @app.put("/navegador/ajustes")
    async def navegador_ajustes(datos: dict = Body(...)):
        """Aceptar avisos legales por el usuario (lo autorizo) y los botones que dejo pulsar siempre."""
        nav = cfg.datos.setdefault("navegador", {})
        if "aceptar_avisos" in datos:
            nav["aceptar_avisos"] = bool(datos["aceptar_avisos"])
            estado.navegador.aceptar_avisos = estado.navegador_cel.aceptar_avisos = nav["aceptar_avisos"]
        if "quitar_siempre" in datos:
            nav["siempre"] = [x for x in nav.get("siempre", []) if x != str(datos["quitar_siempre"])]
            estado.navegador.siempre = estado.navegador_cel.siempre = set(nav["siempre"])
        cfg.guardar()
        await estado.avisar("config")
        return {"ok": True}

    @app.post("/navegador/iniciar-sesion")
    async def navegador_iniciar_sesion():
        """Abre en la PC una ventana del navegador de Halo en la pagina de Google: el usuario inicia sesion el mismo
        (Halo no ve la contrasena). Se cierra sola al terminar o a los 10 minutos."""
        n = estado.navegador
        if n.sesion_en_curso:
            return {"ok": True, "mensaje": "Ya hay una ventana abierta en tu PC."}
        asyncio.get_running_loop().create_task(n.iniciar_sesion())
        return {"ok": True, "mensaje": "Se abrió una ventana en tu PC: entra ahí con tu cuenta de Google. "
                                      "Se cierra sola al terminar (o en 10 minutos)."}

    # ------------------------------------------------------------------ boveda (datos confidenciales cifrados)
    def _boveda():
        if estado.boveda is None:
            raise HTTPException(503, "La bóveda no está disponible en esta PC")
        return estado.boveda

    @app.get("/boveda")
    async def boveda_lista():
        from . import importar_keep
        b = estado.boveda
        return {"disponible": b is not None, "datos": b.lista() if b else [],
                "keep": dict(importar_keep.ESTADO), **(b.estado() if b else {})}

    pedidos: dict[str, dict] = {}  # la web pide ver un dato; el celular lo aprueba con tu huella

    def _pedidos_vigentes():
        ahora = time.time()
        for k in [k for k, p in pedidos.items() if p["vence"] < ahora]:
            pedidos.pop(k, None)
        return pedidos

    @app.post("/boveda/reto")
    async def boveda_reto():
        """Para mostrar un dato: el celular firma este reto con la llave que solo se abre con tu huella."""
        return {"reto": _boveda().reto()}

    @app.get("/boveda/{id_}/valor")
    async def boveda_valor_sin_huella(id_: int):
        raise HTTPException(403, "Para ver un dato secreto hace falta tu huella en el celular")

    @app.post("/boveda/{id_}/valor")
    async def boveda_valor(id_: int, datos: dict = Body(...)):
        """Solo con la prueba de tu huella (el celular firma el reto). Nunca va a un modelo."""
        b = _boveda()
        if not b.comprobar(str(datos.get("reto") or ""), str(datos.get("firma") or "")):
            raise HTTPException(403, "La huella no se pudo comprobar; vuelve a intentarlo")
        v = b.valor(id_)
        if v is None:
            raise HTTPException(404, "No existe")
        log.info("[boveda] se mostro el dato %d en el celular (con huella)", id_)
        return {"valor": v}

    @app.post("/boveda/{id_}/pedir")
    async def boveda_pedir(id_: int):
        """La web (sin huella) pide ver un dato: tu celular te avisa y lo apruebas con la huella."""
        b = _boveda()
        dato = next((x for x in b.lista() if x["id"] == id_), None)
        if dato is None:
            raise HTTPException(404, "No existe")
        pid = secrets.token_urlsafe(12)
        _pedidos_vigentes()[pid] = {"id": pid, "dato": id_, "titulo": dato["titulo"], "reto": b.reto(),
                                    "estado": "esperando", "vence": time.time() + 120}
        await estado.avisar("boveda")
        with contextlib.suppress(Exception):
            await estado.proactivo.avisar(f"La versión web pide ver «{dato['titulo']}». Abre Halo > Memoria > "
                                          "Bóveda y apruébalo con tu huella (vence en 2 minutos).", "🔐 Bóveda")
        return {"pedido": pid}

    @app.get("/boveda/pedidos")
    async def boveda_pedidos():
        return {"pedidos": [{k: p[k] for k in ("id", "titulo", "reto", "vence")}
                            for p in _pedidos_vigentes().values() if p["estado"] == "esperando"]}

    @app.post("/boveda/pedido/{pid}")
    async def boveda_pedido_responder(pid: str, datos: dict = Body(...)):
        p = _pedidos_vigentes().get(pid)
        if p is None or p["estado"] != "esperando":
            raise HTTPException(404, "El pedido ya venció")
        if not datos.get("aprobar"):
            p["estado"] = "negado"
            return {"ok": True}
        if not _boveda().comprobar(p["reto"], str(datos.get("firma") or ""), "aprobar"):
            raise HTTPException(403, "La huella no se pudo comprobar")
        p["estado"] = "aprobado"
        return {"ok": True}

    @app.get("/boveda/pedido/{pid}")
    async def boveda_pedido_ver(pid: str):
        p = _pedidos_vigentes().get(pid)
        if p is None:
            return {"estado": "vencido"}
        if p["estado"] != "aprobado":
            return {"estado": p["estado"]}
        pedidos.pop(pid, None)  # se entrega una sola vez
        log.info("[boveda] se mostro el dato %d en la web (aprobado con huella)", p["dato"])
        return {"estado": "aprobado", "valor": _boveda().valor(p["dato"])}

    @app.post("/boveda/contrasena")
    async def boveda_contrasena(datos: dict = Body(...)):
        """Tu contrasena de recuperacion: la escribes tu; no se guarda, solo envuelve la llave."""
        try:
            await asyncio.to_thread(_boveda().poner_contrasena, str(datos.get("nueva") or ""),
                                    str(datos.get("actual") or "") or None)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/boveda/celular")
    async def boveda_celular(datos: dict = Body(...)):
        """Activar la huella: con tu contrasena el celular recibe la llave y la guarda atada a tu huella."""
        try:
            llave = await asyncio.to_thread(_boveda().llave_para_celular, str(datos.get("contrasena") or ""),
                                            str(datos.get("nombre") or "celular"))
        except PermissionError as e:
            raise HTTPException(403, str(e))
        import base64 as _b64
        return {"llave": _b64.b64encode(llave).decode()}

    @app.delete("/boveda/celular")
    async def boveda_celular_quitar():
        _boveda().olvidar_celular()
        return {"ok": True}

    @app.post("/boveda/desbloquear")
    async def boveda_desbloquear(datos: dict = Body(...)):
        """Base traida de otra PC: se abre con tu contrasena o con la llave que manda el celular (huella)."""
        import base64 as _b64
        llave = _b64.b64decode(datos["llave"]) if datos.get("llave") else None
        ok = await asyncio.to_thread(_boveda().desbloquear, llave, str(datos.get("contrasena") or "") or None)
        if not ok:
            raise HTTPException(403, "No abre: la contraseña o la llave no son de esta bóveda")
        return {"ok": True}

    # ------------------------------------------------------------------ copias de seguridad (todo, cifrado)
    @app.get("/copias")
    async def copias_ver():
        from . import copias
        return {"ajustes": copias.ajustes(cfg), "estado": dict(copias.ESTADO), "lista": await copias.lista(estado),
                "sugeridas": copias.carpetas_sugeridas(), "google": estado.google.conectada,
                "boveda": estado.boveda.estado() if estado.boveda else None}

    @app.put("/copias/ajustes")
    async def copias_ajustes(datos: dict = Body(...)):
        c = cfg.datos.setdefault("copias", {})
        for k, tipo in (("automatica", bool), ("google_drive", bool), ("cada_horas", float), ("guardar", int),
                        ("carpeta", str)):
            if k in datos:
                c[k] = tipo(datos[k])
        c["guardar"] = max(1, min(int(c.get("guardar", 10)), 60))
        c["cada_horas"] = max(1.0, float(c.get("cada_horas", 24)))
        cfg.guardar()
        await estado.avisar("config")
        return {"ok": True}

    @app.post("/copias/probar")
    async def copias_probar():
        """Abre la copia mas nueva en una carpeta aparte y revisa que este completa (no cambia nada)."""
        from . import copias
        return await copias.probar(estado)

    @app.post("/copias/hacer")
    async def copias_hacer():
        from . import copias
        try:
            return await copias.hacer(estado)
        except copias.ErrorCopia as e:
            raise HTTPException(409, str(e))

    @app.post("/copias/restaurar")
    async def copias_restaurar(datos: dict = Body(...)):
        """Deja todo como en la copia. Se abre con tu contrasena o con la llave del celular (huella)."""
        import base64 as _b64
        from . import copias
        with tempfile.TemporaryDirectory() as tmp:
            try:
                f = await copias.traer(estado, str(datos.get("nombre") or ""), str(datos.get("donde") or ""),
                                       Path(tmp) / "copia.halo")
                rep = await copias.restaurar(estado, f, str(datos.get("contrasena") or "") or None,
                                             _b64.b64decode(datos["llave"]) if datos.get("llave") else None)
            except copias.ErrorCopia as e:
                raise HTTPException(409, str(e))
        estado.asistente.despertar()
        await estado.avisar("memoria")
        return rep

    @app.post("/boveda")
    async def boveda_agregar(datos: dict = Body(...)):
        valor, titulo = str(datos.get("valor") or "").strip(), str(datos.get("titulo") or "").strip()
        if not valor or not titulo:
            raise HTTPException(400, "Falta el dato o el título")
        if valor in titulo:
            raise HTTPException(400, "El título no puede llevar el dato")
        return {"id": _boveda().guardar(valor, titulo, str(datos.get("categoria") or "otro"), "usuario")}

    @app.put("/boveda/{id_}")
    async def boveda_renombrar(id_: int, datos: dict = Body(...)):
        if not _boveda().renombrar(id_, str(datos.get("titulo") or "").strip() or "Dato protegido"):
            raise HTTPException(404, "No existe")
        return {"ok": True}

    @app.delete("/boveda/{id_}")
    async def boveda_borrar(id_: int):
        if not _boveda().borrar(id_):
            raise HTTPException(404, "No existe")
        return {"ok": True}

    @app.post("/boveda/importar-keep")
    async def boveda_importar_keep():
        _boveda()
        if not await estado.navegador.google_conectado():
            raise HTTPException(409, "Primero inicia sesión de Google en el navegador de Halo (Ajustes).")
        return {"ok": True, "mensaje": estado._importar_keep()}

    @app.get("/modelos/orden")
    async def modelos_orden():
        """Orden en que se usan los modelos: si uno se agota o no contesta, pasa solo al siguiente."""
        a = estado.asistente
        activos = cfg.proveedores_activos()
        def nombres(tipo):
            return [{"id": n, "nombre": activos[n].get("nombre", n), "modelo": activos[n].get("modelo") or "",
                     "en_pausa": proveedores.en_pausa(n)} for n in a._orden_con_cuota(tipo, "telefono") if n in activos]
        # con _activos_sin_pausa los pausados no salen: se agregan para mostrar el orden completo
        general = nombres("normal")
        vistos = {x["id"] for x in general}
        from .selector import alternativas
        for n in alternativas("normal", activos, "telefono", cfg["modelo"].get("local_preferido", "local")):
            if n not in vistos:
                general.append({"id": n, "nombre": activos[n].get("nombre", n), "modelo": activos[n].get("modelo") or "",
                                "en_pausa": proveedores.en_pausa(n)})
        from . import ranking
        _, detalle = await ranking.ordenar("inteligencia", activos, a.cuota)
        for x in general:
            x |= detalle.get(x["id"], {})
        return {"general": general, "tus_datos": nombres("personal"),
                "manual": bool(cfg["modelo"].get("orden_usuario")),
                "criterio": cfg["modelo"].get("orden_criterio") or ("manual" if cfg["modelo"].get("orden_usuario") else "auto"),
                "nota": "Si uno se agota o no contesta, Halo pasa solo al siguiente."}

    @app.put("/modelos/orden")
    async def modelos_cambiar_orden(datos: dict = Body(...)):
        """El orden de uso: a mano (lista de ids), por credito gratis que queda hoy, por inteligencia, o el
        automatico de Halo."""
        from . import ranking
        criterio = str(datos.get("criterio") or "")
        activos = cfg.proveedores_activos()
        m = cfg["modelo"]
        if criterio == "auto":
            m.pop("orden_usuario", None)
            m.pop("orden_criterio", None)
        elif criterio in ("credito", "inteligencia"):
            orden, _ = await ranking.ordenar(criterio, activos, estado.asistente.cuota)
            m["orden_usuario"], m["orden_criterio"] = orden, criterio
        elif isinstance(datos.get("orden"), list):
            orden = [str(x) for x in datos["orden"] if str(x) in cfg["proveedores"]]
            if not orden:
                raise HTTPException(400, "El orden esta vacio")
            m["orden_usuario"], m["orden_criterio"] = list(dict.fromkeys(orden)), "manual"
        else:
            raise HTTPException(400, "Manda criterio (auto, credito, inteligencia) u orden (lista de modelos)")
        cfg.guardar()
        return await modelos_orden()

    @app.post("/modelos/actualizar")
    async def modelos_actualizar():
        """Busca ya los modelos nuevos de cada servicio y vuelve a elegir el mejor gratis (prueba real)."""
        r = await asyncio.wait_for(catalogo.actualizar(cfg, forzar=True), 170)
        return {"resumen": r, **cfg.publico()}

    @app.get("/modelos/{nombre}")
    async def modelos(nombre: str):
        p = cfg["proveedores"].get(nombre)
        if not p:
            raise HTTPException(404, "proveedor desconocido")
        info = catalogo.vista(cfg, nombre) if nombre in catalogo.PERFILES else {}
        try:
            lista = await proveedores.modelos({**p, "api_key": p.get("api_key") or cfg["proveedores"].get(
                p.get("clave_de") or "", {}).get("api_key", "")})
        except Exception as e:
            if not info.get("detectados"):
                raise HTTPException(502, f"no pude listar modelos: {e}")
            lista = info["detectados"]
        if nombre in catalogo.PERFILES:  # en los perfiles gratis solo se ofrecen los modelos de $0
            lista = [m for m in lista if catalogo.es_gratis(catalogo.PERFILES[nombre][0], catalogo._sin_prefijo(m))]
        return {"modelos": lista, **info}

    # ------------------------------------------------------------------ varias cuentas Claude Pro
    def _cuentas_claude() -> list[dict]:
        provs = cfg.datos["proveedores"]
        estado_cuota = estado.asistente.cuota
        out, vistas = [], {}
        for i, (k, p) in enumerate((k, p) for k, p in provs.items() if p.get("tipo") == "claude_code"):
            cuenta = p.get("cuenta") or "claude-pro"
            sesion = proveedores.claude_pro_con_sesion(cuenta)
            ident = proveedores.identidad_claude(cuenta) if sesion else ""
            misma = vistas.get(ident) if ident else None  # entro con la misma cuenta que otra: no suma cupo
            if ident and misma is None:
                vistas[ident] = i + 1
            # conectada con token no se sabe que cuenta es: dos cuentas distintas no comparten la hora exacta
            # en que se renueva su limite (5 horas y semana)
            pl0 = (estado_cuota.plan(cuenta) or {}) if sesion else {}
            r5, r7 = (pl0.get("cinco_horas") or {}).get("renueva"), (pl0.get("semana") or {}).get("renueva")
            if r5 and r7:
                firma = f"renueva|{r5}|{r7}"
                if misma is None and firma in vistas and vistas[firma] != i + 1:
                    misma = vistas[firma]
                vistas.setdefault(firma, i + 1)
            out.append({"proveedor": k, "cuenta": cuenta, "numero": i + 1, "nombre": p.get("nombre", k),
                        "con_sesion": sesion, "misma_que": misma, "correo": cuentas.nombre_cuenta(p),
                        "cuenta_detalle": (p.get("cuenta_detectada") or {}).get("detalle") or "",
                        "rol": p.get("rol") or "", "horario": p.get("horario") or asistente_mod.HORARIO_TRABAJO,
                        "reserva": p.get("reserva") or asistente_mod.RESERVA_PERSONAL,
                        "plan": estado_cuota.plan(cuenta), "disponible": estado_cuota.cuenta_disponible(cuenta),
                        "conectar": f"conectar-{cuenta}.bat"})
        # se muestra con el mismo nombre que ves; "misma_que" pasa de numero a nombre
        nombres = {c["numero"]: c["nombre"] for c in out}
        en_uso = set(estado.asistente._activos_sin_pausa())
        for c in out:
            if c["misma_que"]:
                c["misma_que"] = nombres.get(c["misma_que"], c["misma_que"])
            c["en_uso_ahora"] = c["proveedor"] in en_uso
        # tu cuenta personal siempre arriba
        return sorted(out, key=lambda c: (c["rol"] != "personal", c["numero"]))

    def _bat_claude(cuenta: str) -> Path:
        """Conectar otra cuenta Claude Pro SIN cerrar la tuya: se crea un token de un ano (claude setup-token)
        abriendo el enlace en el navegador donde ya esta esa otra cuenta (otra PC, el telefono o incognito).
        El token se guarda solo en esta PC, en la carpeta de esa cuenta."""
        ruta = cfg.carpeta / f"conectar-{cuenta}.bat"
        guardar = ("powershell -NoProfile -Command \"$s=Read-Host 'Pega aqui el token (no se ve al pegar) y Enter' "
                   "-AsSecureString; $t=[Runtime.InteropServices.Marshal]::PtrToStringAuto("
                   "[Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)).Trim(); "
                   "if($t -match '^sk-ant-oat'){Set-Content -NoNewline -Encoding ascii -Path "
                   "(Join-Path $env:CLAUDE_CONFIG_DIR 'oauth_token.txt') -Value $t; "
                   "'Listo: token guardado solo en esta PC. Ya puedes cerrar esta ventana.'} "
                   "else {'Eso no parece el token (empieza con sk-ant-oat). Vuelve a abrir este archivo.'}\"\r\n")
        ruta.write_text(
            "@echo off\r\nrem Conecta OTRA cuenta Claude Pro a Halo Stack sin cerrar la tuya.\r\n"
            + "".join(f"set {v}=\r\n" for v in proveedores._VARS_AJENAS if v != "CLAUDE_CONFIG_DIR")
            + f"set CLAUDE_CONFIG_DIR=%USERPROFILE%\\HaloStack\\{cuenta}\r\n"
            "if not exist \"%CLAUDE_CONFIG_DIR%\" mkdir \"%CLAUDE_CONFIG_DIR%\"\r\ncd /d \"%CLAUDE_CONFIG_DIR%\"\r\n"
            "echo.\r\necho  ==== Halo Stack: conectar otra cuenta Claude Pro (sin cerrar la tuya) ====\r\n"
            "echo  1. Abajo aparece un enlace largo. Si se abre el navegador de esta PC con tu cuenta de siempre,\r\n"
            "echo     cierralo: NO apruebes ahi.\r\n"
            "echo  2. Copia el enlace y abrelo donde ya tienes abierta la OTRA cuenta (tu otra PC, el telefono,\r\n"
            "echo     o una ventana de incognito). Aprueba ahi.\r\n"
            "echo  3. Te da un codigo: pegalo en esta ventana. Luego aparece el token (sk-ant-oat...): copialo.\r\n"
            "echo  4. Despues pegalo abajo cuando lo pida. No se guarda en ningun otro lado.\r\necho.\r\n"
            "call claude setup-token\r\necho.\r\n" + guardar + "pause\r\n",
            encoding="utf-8")
        return ruta

    @app.post("/claude/cuentas/{proveedor}/token")
    async def claude_cuentas_token(proveedor: str, datos: dict = Body(...)):
        """El token de un ano de otra cuenta (claude setup-token, hecho en cualquier equipo). Queda solo en
        esta PC; nunca se escribe en los registros ni se devuelve."""
        p = cfg.datos["proveedores"].get(proveedor)
        if not p or p.get("tipo") != "claude_code":
            raise HTTPException(404, "no existe")
        cuenta = p.get("cuenta") or "claude-pro"
        if cuenta == "claude-pro":
            raise HTTPException(400, "la cuenta principal usa su propia sesion")
        token = str(datos.get("token") or "").strip()
        if not re.fullmatch(r"sk-ant-oat\d+-[A-Za-z0-9_\-]{20,}", token):
            raise HTTPException(400, "Eso no parece el token: empieza con sk-ant-oat y es largo.")
        proveedores.guardar_token_claude(cuenta, token)
        await proveedores.caliente_de(cuenta).soltar()  # el que estaba arrancado usaba la sesion vieja
        log.info("[claude] token guardado para %s", cuenta)
        return {"ok": True, "cuentas": _cuentas_claude()}

    @app.patch("/claude/cuentas/{proveedor}")
    async def claude_cuentas_ajustar(proveedor: str, datos: dict = Body(...)):
        """Personal o trabajo, el horario de trabajo y la reserva de tu cuenta personal."""
        p = cfg.datos["proveedores"].get(proveedor)
        if not p or p.get("tipo") != "claude_code":
            raise HTTPException(404, "no existe")
        if "rol" in datos:
            rol = str(datos["rol"] or "")
            if rol not in ("", "personal", "trabajo"):
                raise HTTPException(400, "rol: personal o trabajo")
            if rol == "personal":  # una sola personal
                for k, otro in cfg.datos["proveedores"].items():
                    if k != proveedor and otro.get("rol") == "personal":
                        otro["rol"] = ""
            p["rol"] = rol
            if rol:
                p["nombre"] = "Claude Pro (personal)" if rol == "personal" else "Claude Pro (trabajo)"
        if "horario" in datos:
            h = datos["horario"] or {}
            ok = (isinstance(h.get("dias"), list) and all(isinstance(d, int) and 0 <= d <= 6 for d in h["dias"])
                  and all(re.fullmatch(r"\d\d:\d\d", str(h.get(x, ""))) for x in ("desde", "hasta")))
            if not ok:
                raise HTTPException(400, "horario: dias 0-6, desde y hasta HH:MM")
            p["horario"] = {"dias": sorted(set(h["dias"])), "desde": h["desde"], "hasta": h["hasta"]}
        if "reserva" in datos:
            p["reserva"] = max(0, min(100, int(datos["reserva"])))
        cfg.guardar()
        return {"ok": True, "cuentas": _cuentas_claude()}

    # ------------------------------------------------------------------ fiabilidad de la memoria
    def _ultima_auditoria() -> dict:
        try:
            return json.loads((cfg.carpeta / "auditorias" / "ultima.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @app.get("/memoria/salud")
    async def memoria_salud():
        """Cuanto esta confirmado, por confirmar, corregido y en cuarentena; la ultima auditoria y tus reglas."""
        return {"salud": estado.mem.salud(), "auditoria": _ultima_auditoria(),
                "auditando": bool(getattr(estado, "_auditando", None) and not estado._auditando.done()),
                "reglas": cfg["memoria"].get("reglas_usuario") or [], "cuarentena": estado.mem.cuarentena(50)}

    @app.post("/memoria/auditar")
    async def memoria_auditar(todo: bool = True):
        if getattr(estado, "_auditando", None) and not estado._auditando.done():
            return {"ok": True, "ya": True}
        estado._auditando = asyncio.create_task(estado.asistente.auditar_memoria(todo=todo, buen_modelo=True))
        return {"ok": True}

    @app.post("/memoria/deshacer-borrados")
    async def memoria_deshacer(desde: float = 0):
        return {"devueltos": await estado.asistente.deshacer_borrados_dudosos(desde)}

    @app.post("/memoria/reglas")
    async def memoria_regla_nueva(datos: dict = Body(...)):
        regla = " ".join(str(datos.get("regla") or "").split())
        if len(regla) < 5:
            raise HTTPException(400, "escribe la regla")
        lista = cfg["memoria"].setdefault("reglas_usuario", [])
        if regla not in lista:
            lista.append(regla)
            cfg.guardar()
        if not (getattr(estado, "_auditando", None) and not estado._auditando.done()):
            estado._auditando = asyncio.create_task(estado.asistente.auditar_memoria(todo=True, buen_modelo=True))
        return {"ok": True, "reglas": lista}

    @app.delete("/memoria/reglas/{n}")
    async def memoria_regla_quitar(n: int):
        lista = cfg["memoria"].setdefault("reglas_usuario", [])
        if 0 <= n < len(lista):
            lista.pop(n)
            cfg.guardar()
        return {"ok": True, "reglas": lista}

    @app.get("/avisos/criterio")
    async def avisos_criterio():
        """Lo que Halo aprendio de ti para decidir que te interrumpe (y lo que tu le pediste, si algo)."""
        t = estado.proactivo.triaje
        return {"reglas": t.reglas(), "remitentes": len(t.datos["remitentes"]),
                "aprendido": t.datos.get("actualizado", 0), "reacciones": t.datos.get("reacciones", {}),
                "en_resumen": len(t.datos["resumen"])}

    @app.post("/agente/probar")
    async def agente_probar(datos: dict = Body(default={})):
        """Como investigaria una pregunta (pasos, hechos y tiempo), sin contestarla ni guardarla (diagnostico)."""
        from . import agente as agente_mod
        pregunta = str(datos.get("pregunta") or "").strip()
        if not pregunta:
            return JSONResponse({"error": "falta la pregunta"}, status_code=400)
        a = estado.asistente
        recuerdos, hechos = await a.mem.buscar_hibrido(pregunta, k=8)
        memoria = "\n".join([f"- {r['texto']}" for r in recuerdos] + [f"- {x}" for x in hechos[:6]])
        t0, pasos, informe = time.perf_counter(), [], ""
        async for ev in agente_mod.Agente(a).investigar(pregunta, str(datos.get("origen") or "telefono"), memoria):
            if ev["t"] == "informe":
                informe = ev["texto"]
            else:
                pasos.append(f"{ev['nombre']}: {ev.get('para', '')}")
        mejor = max((r.get("similitud", 0) for r in recuerdos), default=0)
        return {"vale": agente_mod.vale_investigar(pregunta, mejor), "pasos": pasos, "informe": informe,
                "segundos": round(time.perf_counter() - t0, 1)}

    @app.post("/avisos/probar")
    async def avisos_probar(datos: dict = Body(default={})):
        """Que decidiria con tus correos reales, sin avisar, sin marcar nada y sin bajar adjuntos (diagnostico)."""
        p, h = estado.proactivo, estado.herramientas
        fuente = str(datos.get("fuente") or "correo")
        if fuente == "discord":
            r = await p.revisar_discord(probar=True)
            return {"decisiones": r} if r is not None else JSONResponse(
                {"error": "no pude leer tus menciones de Discord"}, status_code=503)
        if fuente == "grupos":
            return {"decisiones": await p.revisar_grupos(probar=True, grupos=p.grupos_de_hoy())}
        if not h.google.conectada:
            return JSONResponse({"error": "Google no esta conectado"}, status_code=400)
        q = str(datos.get("consulta") or "in:inbox newer_than:2d")
        n = max(1, min(int(datos.get("cantidad") or 10), 30))
        r = await h.google.api("GET", f"{h.GMAIL}/messages", params={"q": q, "maxResults": n})
        sit, out = await p.situacion(), []
        for m in r.json().get("messages", []):
            try:
                out.append(await p._evaluar(m["id"], sit, probar=True) or {"id": m["id"], "error": "sin respuesta"})
            except Exception as e:
                out.append({"id": m["id"], "error": str(e)[:200]})
            await asyncio.sleep(0.3)
        return {"situacion": sit, "decisiones": out}

    @app.post("/avisos/opinion")
    async def avisos_opinion(datos: dict = Body(...)):
        try:
            hechos = estado.proactivo.triaje.opinar(str(datos.get("remitente") or ""), str(datos.get("opinion") or ""))
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
        return {"ok": bool(hechos), "aplicado": hechos}

    @app.post("/memorias/{id_}/confirmar")
    async def memoria_confirmar(id_: int):
        return {"ok": estado.mem.confirmar(id_)}

    @app.get("/memoria/por-confirmar")
    async def memoria_por_confirmar(todos: bool = False, limite: int = 200):
        """Lo que el sistema no pudo confirmar, para que tu decidas: confirmar, corregir, dejar o borrar."""
        return {"recuerdos": estado.mem.por_confirmar(todos, min(max(limite, 1), 500)),
                "salud": estado.mem.salud()}

    @app.post("/memorias/{id_}/mantener")
    async def memoria_mantener(id_: int):
        if not estado.mem.mantener(id_):
            raise HTTPException(404, "no existe o ya no esta por confirmar")
        return {"ok": True}

    @app.post("/memorias/{id_}/retirar")
    async def memoria_retirar(id_: int, datos: dict = Body(default={})):
        """Marca un recuerdo como ya no vigente sin borrarlo (queda como historia y se puede volver atras)."""
        if not estado.mem.retirar(id_, str(datos.get("motivo") or "lo marco el usuario como ya no vigente")):
            raise HTTPException(404, "no existe o ya estaba retirado")
        return {"ok": True}

    @app.delete("/memoria/cuarentena/{id_}")
    async def memoria_descartar(id_: int):
        if not estado.mem.descartar_cuarentena(id_):
            raise HTTPException(404, "no existe")
        return {"ok": True}

    @app.post("/memoria/cuarentena/{id_}/rescatar")
    async def memoria_rescatar(id_: int):
        """Lo que una regla no dejo guardar y tu dices que si vale: entra como dicho por ti."""
        with estado.mem._lock:
            f = estado.mem.db.execute("SELECT texto FROM cuarentena WHERE id=?", (id_,)).fetchone()
            if f:
                estado.mem.db.execute("DELETE FROM cuarentena WHERE id=?", (id_,))
        if not f:
            raise HTTPException(404, "no existe")
        with estado.mem._lock:  # se guarda sin pasar otra vez por la regla que lo detuvo: lo decides tu
            estado.mem.db.execute(
                "INSERT INTO recuerdos (creado, usado, texto, tipo, origen, confianza) VALUES (?,?,?,?,?,?)",
                (time.time(), time.time(), f[0], "hecho", "usuario", "confirmado"))
        return {"ok": True}

    @app.post("/memoria/limpiar-grupos")
    async def memoria_limpiar_grupos():
        """Arregla ya lo que se guardo mal de los grupos (experiencias de otros como si fueran tuyas)."""
        return await estado.asistente.limpiar_experiencias_de_grupos()

    @app.get("/pc/info")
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

    @app.post("/local/moe/probar")
    async def moe_probar(solo_comparar: bool = False, variantes: str = ""):
        """Prueba el modelo local nuevo AL LADO del actual: instala, ajusta a esta PC, compara y deja todo
        como estaba. Se sigue con GET /local/moe."""
        return {"empezo": local_moe.empezar(estado.asistente, solo_comparar,
                                                  [v for v in variantes.split(",") if v.strip()] or None), **local_moe.estado}

    @app.post("/local/moe/activar")
    async def moe_activar(modelo: str = "gemma4"):
        """Pone en uso el modelo grande ya probado (con el 9B de respaldo) y borra lo que no se usa."""
        return await local_moe.activar(estado.asistente, modelo)

    @app.get("/local/moe")
    async def moe_estado():
        return {**local_moe.estado, "corriendo": local_moe.corriendo(), "disponible": local_moe.disponible(),
                "vram": await local_moe.vram(),
                "ram": local_moe.ram(), "disco": local_moe.disco()}

    @app.get("/claude/cuentas/comprobar")
    async def claude_cuentas_comprobar():
        """Pregunta a Anthropic que cuenta es cada una (correo tapado) y su uso real."""
        out = []
        for cu in _cuentas_claude():
            out.append({"proveedor": cu["proveedor"], "numero": cu["numero"],
                        **(await proveedores.perfil_claude(cu["cuenta"]) if cu["con_sesion"] else {"error": "sin sesion"})})
        return {"cuentas": out}

    @app.get("/claude/cuentas")
    async def claude_cuentas():
        return {"cuentas": _cuentas_claude()}

    @app.post("/claude/cuentas")
    async def claude_cuentas_agregar():
        provs = cfg.datos["proveedores"]
        n = 2
        while f"claude_pro_{n}" in provs:
            n += 1
        cuenta = f"claude-pro-{n}"
        base = provs.get("claude_pro") or {"tipo": "claude_code", "modelo": "haiku", "usa_herramientas": True}
        provs[f"claude_pro_{n}"] = {**base, "cuenta": cuenta, "nombre": f"Claude Pro (cuenta {n})"}
        proveedores.carpeta_claude_pro(cuenta)
        _bat_claude(cuenta)
        cfg.guardar()
        log.info("[claude] cuenta %d agregada: falta iniciar sesion (%s)", n, f"conectar-{cuenta}.bat")
        return {"ok": True, "cuentas": _cuentas_claude()}

    @app.post("/claude/cuentas/{proveedor}/conectar")
    async def claude_cuentas_conectar(proveedor: str):
        """Abre en la PC la ventana para iniciar sesion con esa cuenta (el navegador se abre ahi)."""
        p = cfg.datos["proveedores"].get(proveedor)
        if not p or p.get("tipo") != "claude_code":
            raise HTTPException(404, "no existe")
        cuenta = p.get("cuenta") or "claude-pro"
        ruta = _bat_claude(cuenta) if cuenta != "claude-pro" else cfg.carpeta / "conectar-claude-pro.bat"
        if not ruta.exists():
            raise HTTPException(404, "falta el archivo para conectar")
        try:
            os.startfile(str(ruta))  # type: ignore[attr-defined]  (solo Windows)
        except Exception as e:
            return {"ok": False, "error": f"Abrelo a mano en la PC: {ruta} ({e})"}
        return {"ok": True}

    @app.delete("/claude/cuentas/{proveedor}")
    async def claude_cuentas_quitar(proveedor: str):
        if proveedor == "claude_pro":
            raise HTTPException(400, "la cuenta principal no se quita")
        p = cfg.datos["proveedores"].get(proveedor)
        if not p or p.get("tipo") != "claude_code":
            raise HTTPException(404, "no existe")
        del cfg.datos["proveedores"][proveedor]
        cfg.guardar()
        return {"ok": True, "cuentas": _cuentas_claude()}

    @app.get("/salud/modelos")
    async def modelos_salud():
        """La ultima revision: que modelos de la nube funcionan y cuales estan en pausa (y por que)."""
        from . import salud_modelos, tope_fondo
        return {**salud_modelos.leer(cfg.carpeta), "tope_fondo": {
            **tope_fondo.estado(cfg.carpeta), "tope": int(cfg["modelo"].get("tope_fondo_dia", tope_fondo.TOPE))}}

    @app.post("/salud/modelos/revisar")
    async def modelos_salud_revisar():
        from . import salud_modelos
        return await salud_modelos.revisar(cfg, estado.proactivo.avisar)

    @app.post("/probar/{nombre}")
    async def probar(nombre: str):
        """Prueba un modelo con una pregunta corta y mide el tiempo."""
        p = cfg.proveedores_activos().get(nombre)
        if not p:
            raise HTTPException(400, "ese modelo no esta listo (falta API key, modelo o instalacion)")
        t0 = time.perf_counter()
        primero, partes = None, []
        try:
            async for t in proveedores.responder(
                    p, [{"role": "system", "content": "Responde en espanol en una sola frase corta."},
                        {"role": "user", "content": "¿Cual es la capital de Australia?"}], None, 60, 0.2):
                if primero is None:
                    primero = time.perf_counter() - t0
                partes.append(t)
        except Exception as e:
            return {"ok": False, "error": str(e)[:300], "segundos": round(time.perf_counter() - t0, 2)}
        return {"ok": True, "respuesta": "".join(partes).strip(), "primera_palabra_s": round(primero or 0, 2),
                "segundos": round(time.perf_counter() - t0, 2)}

    # ------------------------------------------------------------------ memoria
    @app.get("/memorias")
    async def memorias(q: str = "", limite: int = 100, desde: int = 0, tipo: str | None = None):
        if q:
            return {"memorias": await estado.mem.buscar(q, k=min(limite, 50))}
        return {"memorias": estado.mem.listar(limite, desde, tipo)}

    @app.post("/memorias")
    async def memorias_crear(datos: dict = Body(...)):
        id_ = await estado.mem.agregar(str(datos.get("texto", "")), origen="usuario",
                                       fijo=bool(datos.get("fijo")), ref="lo escribiste en Memoria")
        estado.asistente.despertar()
        return {"id": id_}

    @app.put("/memorias/{id_}")
    async def memorias_editar(id_: int, datos: dict = Body(...)):
        ok = True
        if "texto" in datos:
            ok = await estado.mem.editar(id_, str(datos["texto"]))
            estado.asistente.despertar()
        if "fijo" in datos:
            ok = estado.mem.fijar(id_, bool(datos["fijo"])) and ok
        if not ok:
            raise HTTPException(404, "no existe")
        return {"ok": True}

    @app.delete("/memorias/{id_}")
    async def memorias_borrar(id_: int):
        if not estado.mem.borrar(id_):
            raise HTTPException(404, "no existe")
        return {"ok": True}

    @app.get("/historial")
    async def historial(limite: int = 50, antes: float | None = None):
        return {"conversaciones": estado.mem.historial(min(limite, 200), antes)}

    @app.get("/fotos/{nombre}")
    async def foto(nombre: str):
        ruta = (estado.mem.fotos / nombre).resolve()
        if ruta.parent != estado.mem.fotos.resolve() or not ruta.is_file():
            raise HTTPException(404, "no existe")
        return FileResponse(ruta, media_type="image/webp")

    # ------------------------------------------------------------------ WhatsApp (navegador propio en la PC)
    @app.get("/whatsapp", response_class=HTMLResponse)
    async def whatsapp_pagina():
        return HTMLResponse("""<!doctype html><html><head><meta charset="utf-8"><title>Halo Stack - WhatsApp</title>
<style>body{font-family:system-ui;background:#111;color:#eee;text-align:center;padding:24px}
img{background:#fff;padding:12px;border-radius:12px;max-width:320px}button,input{font-size:18px;padding:10px;margin:6px}
.ok{color:#5f5}</style></head><body><h2>WhatsApp para Halo Stack</h2>
<p id="e">Abriendo el navegador propio del asistente...</p><div id="q"></div>
<p>En tu telefono: <b>WhatsApp &gt; Dispositivos vinculados &gt; Vincular un dispositivo</b> y escanea el codigo.</p>
<p>O sin escanear: tu numero (con codigo de pais) <input id="n" placeholder="13055551234">
<button onclick="cod()">Darme un codigo</button></p><p id="c"></p>
<script>
async function cod(){document.getElementById('c').textContent='Pidiendo codigo...';
 const r=await fetch('/whatsapp/codigo',{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify({numero:document.getElementById('n').value})}).then(r=>r.json());
 document.getElementById('c').textContent=r.codigo?('Escribe este codigo en WhatsApp > Dispositivos vinculados > Vincular con numero: '+r.codigo):(r.error||'error');}
async function ver(){try{const r=await fetch('/whatsapp/estado').then(r=>r.json());const e=document.getElementById('e');
 if(r.estado==='vinculado'){e.innerHTML='<b class=ok>Listo: tu WhatsApp quedo vinculado al asistente.</b>';document.getElementById('q').innerHTML='';return;}
 if(r.estado==='esperando_qr'){e.textContent='Escanea este codigo:';document.getElementById('q').innerHTML='<img src="/whatsapp/qr.png?'+Date.now()+'">';}
 else{e.textContent='Estado: '+r.estado+(r.error?(' - '+r.error):'');}}catch(x){}
 setTimeout(ver,4000);}
fetch('/whatsapp/iniciar',{method:'POST'}).then(()=>ver());
</script></body></html>""")

    # ------------------------------------------------------------------ tus bancos por Plaid (solo en esta PC)
    @app.get("/plaid", response_class=HTMLResponse)
    async def plaid_pagina():
        return HTMLResponse(PAGINA_PLAID)

    @app.get("/plaid/estado")
    async def plaid_estado():
        return estado.finanzas.estado()

    @app.post("/plaid/llaves")
    async def plaid_llaves(datos: dict = Body(...)):
        try:
            estado.finanzas.poner_llaves(datos.get("client_id", ""), datos.get("secret", ""),
                                         datos.get("entorno", "production"))
            await estado.finanzas.link_token()  # prueba que Plaid acepta las llaves
        except (ErrorPlaid, httpx.HTTPError) as e:
            return {"ok": False, "error": str(e)[:300]}
        return {"ok": True, **estado.finanzas.estado()}

    @app.post("/plaid/link_token")
    async def plaid_link_token(datos: dict = Body(default={})):
        try:
            return {"link_token": await estado.finanzas.link_token(datos.get("actualizar", ""))}
        except (ErrorPlaid, httpx.HTTPError) as e:
            return {"error": str(e)[:300]}

    @app.post("/plaid/conectar")
    async def plaid_conectar(datos: dict = Body(...)):
        try:
            return {"ok": True, **await estado.finanzas.conectar(datos["public_token"], datos.get("banco", ""))}
        except (ErrorPlaid, httpx.HTTPError, KeyError) as e:
            return {"ok": False, "error": str(e)[:300]}

    @app.post("/plaid/quitar")
    async def plaid_quitar(datos: dict = Body(...)):
        try:
            await estado.finanzas.quitar(str(datos.get("id", "")))
        except (ErrorPlaid, httpx.HTTPError) as e:
            return {"ok": False, "error": str(e)[:300]}
        return {"ok": True, **estado.finanzas.estado()}

    # ------------------------------------------------------------------ Discord (tu cuenta, en el navegador oculto)
    @app.get("/discord", response_class=HTMLResponse)
    async def discord_pagina():
        return HTMLResponse("""<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Halo Stack - Discord</title>
<style>body{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:640px;margin:40px auto;padding:0 16px}
img{background:#fff;padding:12px;border-radius:8px}.ok{color:#5f5}</style></head><body><h2>Discord para Halo Stack</h2>
<p>Tu Discord se abre en el navegador oculto del asistente (el mismo de WhatsApp), solo para leer.</p>
<p>En tu telefono: <b>Discord &gt; tu perfil &gt; Ajustes &gt; Escanear codigo QR</b> y escanea este codigo.</p>
<div id="e">Abriendo Discord...</div><div id="q"></div>
<script>
async function ver(){try{const r=await fetch('/discord/estado').then(r=>r.json());const e=document.getElementById('e');
 if(r.estado==='vinculado'){e.innerHTML='<b class=ok>Listo: tu Discord quedo vinculado al asistente.</b>';document.getElementById('q').innerHTML='';return;}
 if(r.estado==='esperando_qr'){e.textContent='Escanea este codigo (se renueva solo):';document.getElementById('q').innerHTML='<img src="/discord/qr.png?'+Date.now()+'">';}
 else{e.textContent='Cargando... '+(r.detalle||r.error||'');}}catch(x){}
 setTimeout(ver,4000);}
fetch('/discord/iniciar',{method:'POST'}).then(()=>ver());
</script></body></html>""")

    @app.post("/discord/iniciar")
    async def discord_iniciar():
        try:
            await estado.discord.iniciar()
        except Exception as e:
            estado.discord.ultimo_error = str(e)
            return {"ok": False, "error": str(e)[:300]}
        d = cfg.datos.setdefault("discord", {})
        d.pop("token", None)  # el bot de antes ya no se usa
        d["activo"] = True  # desde ahora arranca solo con la PC
        cfg.guardar()
        return {"ok": True}

    async def _sesiones() -> dict:
        """WhatsApp y Discord (los activados): caducado = piden escanear el QR otra vez (el acceso se vencio)."""
        out = {}
        for clave, nombre, srv in (("whatsapp", "WhatsApp", estado.whatsapp), ("discord", "Discord", estado.discord)):
            if srv is None or not srv.conf.get("activo"):
                continue
            try:
                e = await asyncio.wait_for(srv.estado(), 20)
            except Exception as ex:  # noqa: BLE001
                e = {"estado": "cargando", "detalle": str(ex)[:80]}
            est = e.get("estado", "")
            out[clave] = {"nombre": nombre, "estado": est,
                          # apagado (su navegador se esta abriendo) o cargando no cuentan: solo cuando pide el QR
                          "caducado": est in ("esperando_qr", "esperando_codigo")
                          or "inicio de sesion" in str(e.get("detalle", ""))}
        return out

    @app.get("/sesiones")
    async def sesiones():
        return await _sesiones()

    @app.get("/discord/estado")
    async def discord_estado():
        return await estado.discord.estado()

    @app.get("/discord/qr.png")
    async def discord_qr():
        img = await estado.discord.qr()
        if not img:
            raise HTTPException(404, "no hay codigo QR (ya vinculado o cargando)")
        return Response(img, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/discord/pantalla.jpg")
    async def discord_pantalla():
        return Response(await estado.discord.pantalla(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/discord/diagnostico")
    async def discord_diagnostico():
        return await estado.discord.diagnostico()

    @app.get("/discord/probar")
    async def discord_probar(autor: str = "", texto: str = "", servidor: str = "", canal: str = ""):
        """Solo para probar desde esta PC lo mismo que usa el asistente."""
        try:
            if canal:
                return {"texto": await estado.discord.leer(canal, servidor)}
            if autor or texto:
                return {"texto": await estado.discord.buscar(texto, autor, servidor)}
            return {"texto": await estado.discord.resumen()}
        except Exception as e:
            return {"error": f"{e.__class__.__name__}: {e}"}

    # ------------------------------------------------------------------ herramientas para tu Claude Pro (MCP)
    def _solo_esta_pc(request: Request):
        if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "testclient"):
            raise HTTPException(403, "solo desde esta PC")

    @app.get("/interno/herramientas")
    async def interno_herramientas(request: Request):
        _solo_esta_pc(request)
        return estado.herramientas.esquemas()

    # ------------------------------------------------------------------ consulta asistida (en el celular)
    # ------------------------------------------------------------------ notas de Google Keep, ordenadas por tipo
    @app.get("/keep/notas")
    async def keep_notas():
        from . import importar_keep
        return {"notas": await asyncio.to_thread(importar_keep.lista, estado.mem), "tipos": importar_keep.TIPOS,
                "estado": dict(importar_keep.ESTADO)}

    @app.post("/keep/revisar")
    async def keep_revisar(datos: dict = Body(default={})):
        if estado.boveda is None:
            raise HTTPException(400, "La bóveda no está disponible")
        if not await estado.navegador.google_conectado():
            raise HTTPException(400, "El navegador de Halo no tiene tu sesión de Google: iníciala en Ajustes > "
                                     "Navegador de Halo")
        return {"mensaje": estado._importar_keep(bool(datos.get("todo")))}

    # ------------------------------------------------------------------ vigilante (lo que falla, sin que lo digas)
    @app.get("/problemas")
    async def problemas_ver():
        return {"problemas": estado.vigilante.lista()}

    # ------------------------------------------------------------------ fichas (datos que faltan de tus contactos)
    @app.get("/fichas")
    async def fichas_ver():
        return {"fichas": estado.fichas.lista(), "auto": estado.fichas.auto,
                "aplicar_solo": estado.fichas.aplicar_solo}

    @app.put("/fichas/ajustes")
    async def fichas_ajustes(datos: dict = Body(...)):
        if "auto" in datos:
            estado.fichas.poner_auto(bool(datos["auto"]))
        if "aplicar_solo" in datos:
            estado.fichas.poner_aplicar_solo(bool(datos["aplicar_solo"]))
        await estado.avisar("fichas")
        return {"auto": estado.fichas.auto, "aplicar_solo": estado.fichas.aplicar_solo}

    @app.post("/fichas/completar")
    async def fichas_completar(datos: dict = Body(default={})):
        reps = await estado.fichas.completar(str(datos.get("nombre") or ""), maximo=3)
        await estado.avisar("fichas")
        return {"resultados": reps}

    @app.post("/fichas/{id_}")
    async def fichas_decidir(id_: int, datos: dict = Body(...)):
        decision = str(datos.get("decision") or "")
        if decision in ("contacto", "rechazar"):
            try:
                texto = await (estado.fichas.aplicar(id_) if decision == "contacto" else estado.fichas.quitar(id_))
            except Exception as e:
                raise HTTPException(400, str(e)[:300]) from e
            await estado.avisar("fichas")
            return {"ok": texto.startswith(("Listo", "Quitado")), "texto": texto}
        if not estado.fichas.decidir(id_, decision):
            raise HTTPException(404, "no existe")
        await estado.avisar("fichas")
        return {"ok": True}

    # ------------------------------------------------------------------ lecciones (aprende de sus errores)
    @app.get("/lecciones")
    async def lecciones_ver():
        return {"lecciones": estado.lecciones.lista(),
                "revisar": bool(cfg.datos.get("asistente", {}).get("revisar_respuestas", True))}

    @app.put("/lecciones/ajustes")
    async def lecciones_ajustes(datos: dict = Body(...)):
        if "revisar" in datos:  # repensar cada respuesta con datos antes de entregarla
            cfg.datos.setdefault("asistente", {})["revisar_respuestas"] = bool(datos["revisar"])
            cfg.guardar()
        return {"revisar": bool(cfg.datos.get("asistente", {}).get("revisar_respuestas", True))}

    @app.post("/lecciones")
    async def lecciones_agregar(datos: dict = Body(...)):
        rid = estado.lecciones.agregar(str(datos.get("regla") or ""), "la escribiste tu", "usuario")
        if rid is None:
            raise HTTPException(400, "Muy corta o ya existe una igual")
        return {"id": rid}

    @app.put("/lecciones/{id_}")
    async def lecciones_editar(id_: int, datos: dict = Body(...)):
        if not estado.lecciones.editar(id_, str(datos.get("regla") or "")):
            raise HTTPException(404, "No existe")
        return {"ok": True}

    @app.delete("/lecciones/{id_}")
    async def lecciones_borrar(id_: int):
        if not estado.lecciones.borrar(id_):
            raise HTTPException(404, "No existe")
        return {"ok": True}

    @app.get("/consultas")
    async def consultas_ver():
        from . import consultas
        c = cfg.datos.get("consultas") or {}
        return {"recetas": consultas.lista(), "nacionalidad": c.get("nacionalidad", ""),
                "a_number_id": c.get("a_number_id"), "sin_huella": c.get("sin_huella", True)}

    @app.put("/consultas/ajustes")
    async def consultas_ajustes(datos: dict = Body(...)):
        c = cfg.datos.setdefault("consultas", {})
        if "nacionalidad" in datos:
            c["nacionalidad"] = str(datos["nacionalidad"]).strip().upper()[:40]
        if "sin_huella" in datos:
            c["sin_huella"] = bool(datos["sin_huella"])
        if "a_number_id" in datos:
            c["a_number_id"] = int(datos["a_number_id"]) if datos["a_number_id"] else None
        cfg.guardar()
        return {"ok": True}

    @app.post("/consultas/{rid}/datos")
    async def consultas_datos(rid: str, datos: dict = Body(...)):
        """Con tu huella (el celular firma el reto), lo que hace falta para llenar la pagina en tu celular."""
        from . import consultas
        r = consultas.RECETAS.get(rid)
        if r is None:
            raise HTTPException(404, "No conozco esa consulta")
        b = _boveda()
        c = cfg.datos.get("consultas") or {}
        # el usuario autorizo por escrito usar sus datos en consultas: por defecto sin pedir la huella cada vez
        if not c.get("sin_huella", True) and not b.comprobar(str(datos.get("reto") or ""),
                                                             str(datos.get("firma") or ""), "consulta"):
            raise HTTPException(403, "La huella no se pudo comprobar")
        cand = consultas.candidatos_a_number(b) if "a_number" in r["datos"] else []
        elegido = next((x["valor"] for x in cand if x["id"] == c.get("a_number_id")), None)
        if elegido is None and len(cand) == 1:
            elegido = cand[0]["valor"]
        log.info("[consultas] datos de %s entregados al celular", rid)
        valores = {"a_number": elegido, "nacionalidad": c.get("nacionalidad", "")}
        if rid == "uscis":
            pasos = [{"valores": {"recibo": x["recibo"]}, "etiqueta": x["etiqueta"]}
                     for x in consultas.recibos(estado.mem, cfg)]
            if not pasos:
                raise HTTPException(409, "No encontré números de recibo de USCIS en tu memoria")
        else:
            pasos = [{"valores": valores, "etiqueta": r["nombre"]}]
        return {"url": r["url"], "llenar": r["llenar"], "consultar": r["consultar"], "pregunta": r["pregunta"],
                "listo_si": r.get("listo_si", ""), "valores": valores, "pasos": pasos,
                "candidatos": cand if (elegido is None and "a_number" in r["datos"]) else []}

    @app.post("/consultas/pregunta")
    async def consultas_pregunta_varias(datos: dict = Body(...)):
        """Resultados de varias consultas (corte y USCIS): una sola pregunta para Halo."""
        from . import consultas
        res = [x for x in (datos.get("resultados") or []) if isinstance(x, dict) and x.get("id") in consultas.RECETAS]
        if not res:
            raise HTTPException(400, "Sin resultados")
        c = cfg.datos.setdefault("consultas", {})
        for x in res:
            c.setdefault("ultima", {})[x["id"]] = time.time()
        cfg.guardar()
        return {"pregunta": consultas.pregunta(res)}

    @app.post("/consultas/{rid}/pregunta")
    async def consultas_pregunta(rid: str, datos: dict = Body(...)):
        """El celular leyo el resultado: la pregunta para Halo con lo que importa de la pagina y como entenderlo."""
        from . import consultas
        r = consultas.RECETAS.get(rid)
        if r is None:
            raise HTTPException(404, "No conozco esa consulta")
        c = cfg.datos.setdefault("consultas", {})
        c.setdefault("ultima", {})[rid] = time.time()
        cfg.guardar()
        return {"pregunta": r["pregunta"] + consultas.resumen_resultado(rid, str(datos.get("texto") or ""))}

    _tareas_sueltas: set = set()

    @app.get("/consultas/pendiente")
    async def consultas_pendiente():
        """El celular pregunta si toca la revision automatica (al abrir la app o cuando la PC lo pide)."""
        from . import consultas
        if not consultas.toca(cfg, time.time()):
            return {"recetas": []}
        cfg.datos.setdefault("consultas", {})["pedida_auto"] = time.time()
        cfg.guardar()
        return {"recetas": consultas.ajustes_auto(cfg)["vigilar"]}

    @app.post("/consultas/automatica")
    async def consultas_automatica(datos: dict = Body(...)):
        """Resultados de la revision automatica: si algo cambio (o es la primera), Halo lo explica y te avisa."""
        from . import consultas
        res = [x for x in (datos.get("resultados") or []) if isinstance(x, dict) and x.get("id") in consultas.RECETAS]
        problemas = [str(x) for x in (datos.get("problemas") or [])][:6]
        c = cfg.datos.setdefault("consultas", {})
        if res:
            c["ultima_auto"] = time.time()
        cambios, primera = consultas.comparar(cfg, res)
        cfg.guardar()
        log.info("[consultas] revision automatica: %d resultados, %d cambios, %d problemas", len(res), len(cambios),
                 len(problemas))

        async def explicar():
            try:
                await _explicar()
            except Exception as e:
                log.warning("[consultas] no pude explicar la revision: %s: %s", e.__class__.__name__, e)

        async def _explicar():
            texto = ""
            if cambios:
                pregunta = consultas.pregunta(cambios) + (
                    "\n\n(Revision automatica de hoy: es la primera, resume el estado de cada tramite.)" if primera
                    else "\n\n(Revision automatica de hoy: SOLO esto cambio desde la anterior; di que cambio.)")
                async for ev in estado.asistente.responder(pregunta, origen="automatico"):
                    if ev.get("t") == "fin":
                        texto = ev.get("texto", "")
            if problemas and not res:
                texto = "No pude hacer la revisión automática de tus casos: " + "; ".join(problemas)
            if texto:
                with contextlib.suppress(Exception):
                    await estado.proactivo.avisar(texto, "⚖️ Tus casos (revisión automática)")
        tarea = asyncio.get_running_loop().create_task(explicar())
        _tareas_sueltas.add(tarea)  # referencia fuerte: si no, la tarea se puede perder a medias
        tarea.add_done_callback(_tareas_sueltas.discard)
        return {"ok": True, "cambios": len(cambios), "primera": primera}

    @app.post("/interno/receta-prueba")
    async def interno_receta(request: Request, datos: dict = Body(...)):
        """Probar desde la PC que una receta llena bien la pagina (sin consultar)."""
        _solo_esta_pc(request)
        import json as _json
        from . import consultas
        r = consultas.RECETAS[str(datos.get("id"))]
        valores = {"a_number": _boveda().valor(int(datos["a_number_id"])) if datos.get("a_number_id") else "",
                   "nacionalidad": str(datos.get("nacionalidad") or "")}
        js = "(async () => {" + r["llenar"].replace("VALORES", _json.dumps(valores)) + "})()"
        texto = await estado.navegador.probar_receta(r["url"], js)
        return {"texto": _boveda().tapar(texto)}

    @app.post("/interno/memoria/dividir")
    async def interno_memoria_dividir(request: Request, datos: dict = Body(default={})):
        """Separa los recuerdos-bloque en datos sueltos (modelo local, comprobado sin modelo). aplicar=false solo
        propone. Antes de aplicar guarda una copia .zip de la memoria en respaldos/. Solo desde esta PC."""
        _solo_esta_pc(request)
        from datetime import datetime as _dt

        from . import dividir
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

    @app.post("/interno/memoria/consolidar")
    async def interno_memoria_consolidar(request: Request):
        """Une ya los recuerdos repetidos o partidos en pedazos (sin perder datos). Solo desde esta PC."""
        _solo_esta_pc(request)
        from . import consolidar
        rep = {"duplicados": await asyncio.to_thread(estado.mem.fusionar_duplicados)}
        rep.update(await consolidar.consolidar(estado.asistente, maximo=60))
        with contextlib.suppress(Exception):
            rep["grafo"] = await asyncio.to_thread(estado.mem.grafo.depurar)
        return rep

    @app.post("/interno/voz/comparar")
    async def interno_voz_comparar(request: Request, datos: dict = Body(default={})):
        """Prueba otro reconocedor con tus ultimas frases guardadas, aparte (no cambia lo instalado).
        motor: "cohere" (Cohere Transcribe 2 Nano) o "qwen" (Qwen3-ASR-1.7B, con tus palabras como contexto)."""
        _solo_esta_pc(request)
        import shutil
        uv = shutil.which("uv")
        if not uv:
            raise HTTPException(400, "no encuentro uv")
        app_dir = Path(__file__).resolve().parent.parent
        d = cfg.carpeta / "voz_muestras"
        d.mkdir(parents=True, exist_ok=True)
        motor = str((datos or {}).get("motor") or "cohere")
        if motor == "qwen":
            with contextlib.suppress(Exception):  # tus nombres y tramites: se quedan en la PC
                (d / "contexto.txt").write_text("Palabras: " + estado.whisper._palabras_clave() + ".", "utf-8")
            # torch con CUDA (el de PyPI en Windows es solo procesador), igual que la voz local: entorno aparte
            # y el indice de PyTorch sin "unsafe-best-match" (con eso uv elegia el torch sin GPU)
            orden = ["--no-project", "--python", "3.12", "--with", "qwen-asr", "--with", "soundfile",
                     "--with", "torch", "--index", "https://download.pytorch.org/whl/cu128",
                     "python", str(Path(__file__).resolve().parent / "comparar_qwen.py"), str(cfg.carpeta)]
        elif motor == "whisper":  # versiones de Whisper con la misma pista que usa Halo
            with contextlib.suppress(Exception):
                (d / "prompt.txt").write_text(estado.whisper._prompt(), "utf-8")
            orden = ["--with", "transformers", "--with", "peft", "--with", "torch", "python", "-m",
                     "cerebro.comparar_whisper", str(cfg.carpeta), str((datos or {}).get("modelos") or "")]
        else:
            orden = ["--with", "transformers @ git+https://github.com/huggingface/transformers",
                     "--with", "librosa", "--with", "soundfile", "--with", "sentencepiece", "--with", "accelerate",
                     "--with", "protobuf", "python", "-m", "cerebro.comparar_voz", str(cfg.carpeta)]
        log_f = open(d / f"comparacion{'' if motor == 'cohere' else '_' + motor}.log", "w", encoding="utf-8")
        await asyncio.create_subprocess_exec(
            uv, "run", *orden, cwd=str(app_dir), stdout=log_f, stderr=log_f,
            creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        return {"ok": True, "motor": motor, "muestras": len(list(d.glob("*.wav")))}

    @app.get("/interno/voz/comparacion")
    async def interno_voz_comparacion(request: Request):
        """Resultado de la prueba (lo que entendio cada motor), con los numeros tapados."""
        _solo_esta_pc(request)
        import json as _json
        motor = request.query_params.get("motor") or ""
        f = cfg.carpeta / "voz_muestras" / (f"comparacion_{motor}.json" if motor in ("qwen", "whisper") else "comparacion.json")
        if not f.exists():
            return {"estado": "sin resultado"}
        d = _json.loads(f.read_text("utf-8"))
        for x in d.get("frases", []):
            for k in ("whisper", "cohere_nano", "qwen", "qwen_contexto"):
                if isinstance(x.get(k), str):
                    x[k] = re.sub(r"\d", "#", x.get(k) or "")
        return d

    @app.post("/interno/memoria/arreglar")
    async def interno_memoria_arreglar(request: Request, datos: dict = Body(...)):
        """Correcciones revisadas a mano: {"editar": [{id, texto}], "por_confirmar": [ids], "borrar": [ids],
        "motivo": "..."}. Al editar se conserva de donde vino el dato (no pasa a "lo dijiste tu"); cada cambio queda
        en el registro con su motivo. Borrar solo con el si del usuario. Solo desde esta PC."""
        _solo_esta_pc(request)
        from . import reglas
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

    @app.post("/interno/memoria/auditar")
    async def interno_memoria_auditar(request: Request, datos: dict = Body(default={})):
        """Revisa que cada recuerdo tenga de donde salir. aplicar=true guarda la fuente y la cita de cada uno y pasa
        a la cuarentena (se puede rescatar) lo que no tiene respaldo. Solo desde esta PC."""
        _solo_esta_pc(request)
        from . import auditar_memoria as am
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

    @app.get("/interno/pc/disco")
    async def interno_pc_disco(request: Request):
        """Cuanto ocupa en disco lo que usa Halo (para encontrar lo que crece). Solo desde esta PC."""
        _solo_esta_pc(request)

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

    @app.post("/interno/uv/limpiar")
    async def interno_uv_limpiar(request: Request):
        """Limpia la cache de paquetes de uv (lo que ya no usa ningun entorno; lo que haga falta se vuelve a bajar
        solo). Solo desde esta PC y cuando el usuario lo pidio."""
        _solo_esta_pc(request)
        import shutil as _sh
        uv = _sh.which("uv")
        if not uv:
            raise HTTPException(400, "no encuentro uv")
        p = await asyncio.create_subprocess_exec(
            uv, "cache", "prune", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        out, _ = await asyncio.wait_for(p.communicate(), 1800)
        return {"codigo": p.returncode, "salida": out.decode(errors="replace")[-1500:]}

    @app.get("/novedades")
    async def ver_novedades():
        """Lo nuevo sin ver, por seccion (para los numeritos de la app y la web; igual en los dos)."""
        from . import novedades
        return await asyncio.to_thread(novedades.calcular, estado.mem, estado.boveda, cfg.carpeta)

    @app.post("/novedades/visto")
    async def novedades_visto(datos: dict = Body(...)):
        """{"clave": "cambios"|"boveda"|"notas"|"plazos"|"asistente"|"ajustes"|"avisos_memoria"|"avisos",
        "ids": [...]} : viste eso (todo, o solo esos ids). Los demas dispositivos se enteran al instante."""
        from . import novedades
        clave = str(datos.get("clave") or "")
        if clave not in novedades.CLAVES + ("avisos",):
            raise HTTPException(400, "clave desconocida")
        ids = [str(x) for x in (datos.get("ids") or [])][:500]
        if clave == "plazos" and not ids:
            ids = await asyncio.to_thread(novedades.ids_plazos, estado.mem)
        await asyncio.to_thread(novedades.marcar, cfg.carpeta, clave, ids or None)
        await estado.avisar("novedades")
        return {"ok": True}

    @app.get("/memoria/contradicciones")
    async def ver_contradicciones():
        from . import contradicciones
        return {"abiertas": await asyncio.to_thread(contradicciones.abiertas, estado.mem)}

    @app.post("/memoria/contradicciones/buscar")
    async def buscar_contradicciones():
        from . import contradicciones
        return await contradicciones.buscar(estado.mem, lambda p: estado.asistente._completar_nube(
            p, max_tokens=200, espera=60))

    @app.post("/memoria/contradicciones/{id_}")
    async def decidir_contradiccion(id_: int, datos: dict = Body(...)):
        """{"eleccion": "a" | "b" | "ambos"}: te quedas con uno (el otro se borra con su motivo) o los dos."""
        from . import contradicciones
        e = str(datos.get("eleccion") or "")
        if e not in ("a", "b", "ambos"):
            raise HTTPException(400, "eleccion: a, b o ambos")
        r = await asyncio.to_thread(contradicciones.decidir, estado.mem, id_, e)
        await estado.avisar("memoria")
        return r

    @app.post("/interno/vectores/probar")
    async def interno_probar_vectores(request: Request, datos: dict = Body(...)):
        """Compara modelos de vectores con tus recuerdos y preguntas de prueba ({modelos, preguntas}). Corre detras
        en otro proceso (puede tardar minutos: baja cada modelo la primera vez); el resultado sale en el GET."""
        _solo_esta_pc(request)
        if getattr(estado, "_prueba_vec", None) and estado._prueba_vec.get("estado") == "corriendo":
            return estado._prueba_vec
        estado._prueba_vec = {"estado": "corriendo", "desde": time.time()}

        async def correr():
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor

            from . import prueba_vectores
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

    @app.get("/interno/vectores/probar")
    async def interno_probar_vectores_ver(request: Request):
        _solo_esta_pc(request)
        return getattr(estado, "_prueba_vec", None) or {"estado": "nada"}

    @app.post("/interno/vectores/pesos")
    async def interno_pesos_busqueda(request: Request, datos: dict = Body(...)):
        """Prueba cuanto debe pesar cada forma de buscar (significado, palabras, grafo) con preguntas de respuesta
        conocida: {preguntas: [{q, ids}], combinaciones: [{vectores, palabras, palabras_preciso, grafo}], k}."""
        _solo_esta_pc(request)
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

    @app.post("/interno/rapidez/medir")
    async def interno_rapidez_medir(request: Request, datos: dict = Body(default={})):
        """Mide la rapidez real con preguntas de cada tipo (como desde el telefono, sin guardar nada). Es una prueba:
        con modelos de fondo, nunca con la cuenta personal de Claude (salvo "fondo": false, si el usuario lo pide).
        Solo desde esta PC."""
        _solo_esta_pc(request)
        from . import armonia
        return await armonia.medir_rapidez(estado, datos.get("preguntas"), fondo=datos.get("fondo") is not False)

    @app.api_route("/interno/grafo/vocabulario", methods=["GET", "POST"])
    async def interno_grafo_vocabulario(request: Request, datos: dict = Body(default={})):
        """Fase 3: tipos de relacion al vocabulario cerrado y tipos de entidad nuevos. GET solo cuenta; POST con
        "aplicar": true lo hace (antes guarda una copia de la base). No borra relaciones ni entidades."""
        _solo_esta_pc(request)
        aplicar = request.method == "POST" and bool(datos.get("aplicar"))
        copia = None
        if aplicar:
            with contextlib.suppress(Exception):
                respaldos = estado.mem.carpeta / "respaldos"
                respaldos.mkdir(exist_ok=True)
                copia = (await asyncio.to_thread(estado.mem.exportar, respaldos /
                         f"antes-de-vocabulario-{datetime.now():%Y%m%d-%H%M%S}.zip")).name
        rep = await asyncio.to_thread(estado.mem.grafo.migrar_vocabulario, aplicar)
        if aplicar:
            await asyncio.to_thread(estado.mem.grafo.recargar)
        return {**rep, "copia": copia}

    @app.api_route("/interno/grafo/direcciones", methods=["GET", "POST"])
    async def interno_grafo_direcciones(request: Request, datos: dict = Body(default={})):
        """GET: relaciones que la regla de direccion no dejaria pasar (solo ids, no cambia nada). POST con la lista
        que el usuario aprobo ("cambios") y "aplicar": true las arregla (antes guarda una copia de la base); sin
        "aplicar" solo dice que haria. Solo desde esta PC."""
        _solo_esta_pc(request)
        from .conocimiento import relaciones_sospechosas
        if request.method == "GET":
            def leer():
                with estado.mem._lock_lectura:
                    return relaciones_sospechosas(estado.mem.db_lectura)
            lista = await asyncio.to_thread(leer)
            return {"sospechosas": lista, "total": len(lista)}
        aplicar = bool(datos.get("aplicar"))
        copia = None
        if aplicar:
            respaldos = estado.mem.carpeta / "respaldos"
            respaldos.mkdir(exist_ok=True)
            copia = (await asyncio.to_thread(estado.mem.exportar, respaldos /
                     f"antes-de-direcciones-{datetime.now():%Y%m%d-%H%M%S}.zip")).name
        rep = await asyncio.to_thread(estado.mem.grafo.corregir_direcciones, list(datos.get("cambios") or []), aplicar)
        return {**rep, "copia": copia}

    @app.post("/interno/memoria/restaurar")
    async def interno_memoria_restaurar(request: Request, datos: dict = Body(default={})):
        """Vuelve a poner recuerdos borrados (ids) desde un respaldo de la carpeta respaldos, marcados como ya no
        vigentes. Antes guarda una copia de la base. Solo desde esta PC."""
        _solo_esta_pc(request)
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

    @app.post("/interno/grafo/restaurar")
    async def interno_grafo_restaurar(request: Request, datos: dict = Body(default={})):
        """Vuelve el grafo al de un respaldo (no toca recuerdos) y anota pares que el usuario dijo que son distintos
        ("distintos": [[nombre, nombre]]). Antes guarda una copia. Solo desde esta PC."""
        _solo_esta_pc(request)
        g = estado.mem.grafo
        rep = {}
        if datos.get("distintos"):
            rep["no_unir"] = await asyncio.to_thread(g.marcar_distintos, list(datos["distintos"]))
        nombre = Path(str(datos.get("respaldo") or "")).name
        if nombre:
            ruta = estado.mem.carpeta / "respaldos" / nombre
            if not nombre.endswith(".zip") or not ruta.exists():
                raise HTTPException(400, "Ese respaldo no esta en la carpeta respaldos")
            rep["copia"] = (await asyncio.to_thread(estado.mem.exportar, estado.mem.carpeta / "respaldos" /
                            f"antes-de-restaurar-grafo-{datetime.now():%Y%m%d-%H%M%S}.zip")).name
            rep |= await asyncio.to_thread(g.restaurar_grafo, ruta, float(datos.get("desde_ts") or 0))
        return rep

    @app.post("/interno/grafo/precisar")
    async def interno_grafo_precisar(request: Request, datos: dict = Body(default={})):
        """Precisa hasta N "relacionado_con" con la lista cerrada (cada una solo si el modelo copia las palabras del
        recuerdo que la dicen). Trabajo de fondo: nunca con la cuenta personal de Claude. Solo desde esta PC."""
        _solo_esta_pc(request)
        from .memoria import SIN_PERSONAL
        SIN_PERSONAL.set(True)
        n = await estado.asistente.precisar_relaciones(int(datos.get("maximo") or 30))
        tipos = await asyncio.to_thread(lambda: [f[0] for f in estado.mem.db.execute("SELECT tipo FROM relaciones")])
        return {"precisadas": n, "relacionado_con_pct": round(100 * tipos.count("relacionado_con") / max(1, len(tipos)), 1),
                "quedan_sin_revisar": len(await asyncio.to_thread(estado.mem.grafo.relaciones_genericas, 1000))}

    @app.get("/interno/cuarentena/rescatables")
    async def interno_cuarentena_rescatables(request: Request):
        """Lo de la cuarentena que con las reglas de hoy si se guardaria (solo lo que guardo su fuente). No cambia
        nada: es la lista para que el usuario decida. Solo desde esta PC."""
        _solo_esta_pc(request)
        lista = await asyncio.to_thread(estado.mem.reevaluar_cuarentena)
        return {"rescatables": lista, "total": len(lista)}

    @app.post("/interno/cuarentena/rescatar")
    async def interno_cuarentena_rescatar(request: Request, datos: dict = Body(default={})):
        """Guarda las entradas elegidas (ids) con las reglas de hoy. Solo con su si. Solo desde esta PC."""
        _solo_esta_pc(request)
        ids = [int(i) for i in datos.get("ids") or [] if str(i).isdigit()]
        n = await estado.mem.rescatar_cuarentena(ids)
        await estado.avisar("memoria")
        return {"guardados": n, "pedidos": len(ids)}

    @app.post("/interno/memoria/limpiar")
    async def interno_memoria_limpiar(request: Request, datos: dict = Body(default={})):
        """Revisa lo guardado con las reglas de guardar (repetidos con otras palabras, texto de programa, publicidad
        y noticias, fechas al reves, avisos como fuente, copias de notas en la boveda). Sin "aplicar" solo propone;
        con "aplicar": true lo hace (o solo los "ids" que se pasen). Solo desde esta PC."""
        _solo_esta_pc(request)
        from . import limpieza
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

    @app.post("/interno/vigia")
    async def interno_vigia(dia: bool = False, ver: bool = False):
        """Prueba del vigia sin avisar nada: cuantas lineas leyo por fuente y que hallaria ahora (?dia=1: la nota de
        lo de hoy)."""
        from . import vigia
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

    @app.post("/interno/seguimiento")
    async def interno_seguimiento(revisar: bool = False, desde_cero: bool = False):
        """Lo que Halo tiene en mente de tus correos. ?revisar=1: lee los correos nuevos ahora (la primera vez, 30 dias).
        ?desde_cero=1: vuelve a leer los 30 dias (lo que tenia en mente se rehace; tu memoria no se toca)."""
        from . import seguimiento
        if desde_cero:
            await asyncio.to_thread(seguimiento.guardar, cfg.carpeta, {"asuntos": [], "vistos": []})
        rep = await seguimiento.revisar(estado.proactivo, inicio=True if desde_cero else None) if (
            revisar or desde_cero) else {}
        d = await asyncio.to_thread(seguimiento.leer, cfg.carpeta)
        return {**rep, "lineas": seguimiento.lineas(d)}

    @app.post("/interno/filtro")
    async def interno_filtro(datos: dict = Body(...)):
        """Prueba del filtro de avisos sin mandar nada: que haria con este aviso."""
        from . import filtro_avisos as fa
        titulo, texto = str(datos.get("titulo") or ""), str(datos.get("texto") or "")
        if fa.de_sistema(titulo, texto):
            return {"avisa": False, "por_que": "es de Halo sobre si mismo"}
        dichos = fa.recientes(estado.mem)
        igual = fa.repetido(f"{titulo}: {texto}", dichos)
        if igual:
            return {"avisa": False, "por_que": "ya se dijo", "igual_a": igual[:200]}
        ok, por_que = await fa.vale_la_pena(estado, titulo, texto, dichos)
        return {"avisa": ok, "por_que": por_que}

    @app.post("/interno/sentido/tomar")
    async def interno_sentido_tomar(datos: dict = Body(default={})):
        """Examen de sentido comun (de fondo, sin tu cuenta de Claude): {"solo": ["id", ...]} para algunos casos."""
        from . import sentido
        if sentido.ESTADO.get("corriendo"):
            return {"ya_corriendo": True, **sentido.ESTADO}
        lanzar(sentido.tomar(estado.asistente, cfg.carpeta, solo=datos.get("solo")))
        return {"empezado": True, "casos": len(sentido.cargar(cfg.carpeta))}

    @app.get("/interno/sentido")
    async def interno_sentido():
        from . import sentido
        hist = sentido.historial(cfg.carpeta)
        return {"estado": sentido.ESTADO, "ultimo": hist[-1] if hist else None}

    @app.post("/interno/biblioteca/probar")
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

    @app.post("/interno/grupos/utiles")
    async def interno_grupos_utiles(forzar: bool = False, prueba: bool = False, completo: bool = False,
                                    guardar: bool = False):
        """Prueba del filtro de tus grupos con lo ya leido hoy: tus temas (de la memoria) y los ideas utiles
        que salen de ellos. ?forzar=1: vuelve a sacar tus temas de la memoria. ?prueba=1: con los grupos de
        prueba_grupos.json. ?completo=1: el resumen entero; con ?guardar=1 reemplaza al de hoy. No se avisa nada."""
        from . import grupos_utiles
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

    @app.get("/interno/presupuesto")
    async def interno_presupuesto():
        from . import presupuesto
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

    @app.get("/interno/automejora")
    async def interno_automejora():
        """Cuantas respuestas al instante, metricas, alias, ejemplos y pendientes de revisar hay."""
        from . import automejora
        r = await asyncio.to_thread(automejora.estado, estado.mem)
        r["metricas_24h"] = {t: await asyncio.to_thread(automejora.resumen_24h, estado.mem, t)
                             for t in ("corta", "larga", "con_herramientas")}
        return r

    @app.post("/interno/automejora/reflexionar")
    async def interno_reflexionar():
        """La reflexion nocturna ahora (modelo local, espera RAM libre y que no haya llamada)."""
        from . import automejora
        return await automejora.noche(estado.mem, estado.asistente, espera_max=120)

    @app.get("/interno/armonia")
    async def interno_armonia(ultimo: bool = False):
        """El chequeo general (todo lo acordado a la vez, con datos reales). ?ultimo=1: el resultado guardado."""
        from . import armonia
        if ultimo:
            with contextlib.suppress(Exception):
                return json.loads((cfg.carpeta / "armonia.json").read_text(encoding="utf-8"))
            return {"cuando": 0, "checks": []}
        return await armonia.revisar(estado, _sesiones)

    @app.post("/interno/pagos-fijos")
    async def interno_pagos_fijos(request: Request):
        """Revisa ya (sin esperar al mantenimiento de la noche) los pagos fijos de tus movimientos del banco y los
        guarda en tu memoria. Solo desde esta PC."""
        _solo_esta_pc(request)
        from . import finanzas as fz
        if not estado.finanzas.conectado:
            return {"pagos": [], "nota": "no hay bancos conectados"}
        await estado.finanzas.actualizar(si_mas_viejo_que=6 * 3600)
        return {"detectados": fz.pagos_que_se_repiten(estado.finanzas._movs()),
                "evitables": [fz.texto_cargo(c) for c in fz.cargos_evitables(estado.finanzas._movs())],
                "guardados": await fz.aprender_pagos_fijos(estado.mem, estado.finanzas)}

    @app.get("/sistema/version")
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
            actual = {"instalada": fecha, "app": app_ver, **que_trae(Path(__file__).resolve().parent)}
        return {"actual": actual,
                "anterior": anterior, "volviendo": (cfg.carpeta / "volver.pedido").exists()}

    @app.post("/sistema/volver")
    async def sistema_volver():
        """Vuelve a la version anterior del cerebro y de la web (la app del telefono no se puede bajar). Lo hace
        el vigilante con volver.ps1; el cerebro se reinicia en uno o dos minutos."""
        if not ((cfg.carpeta / "anterior" / "cerebro-app" / "cerebro").exists()):
            raise HTTPException(400, "No hay una version anterior guardada todavia.")
        (cfg.carpeta / "volver.pedido").write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
        log.warning("[sistema] pidieron volver a la version anterior")
        return {"ok": True}

    @app.get("/plazos")
    async def ver_plazos(dias: int = 60):
        """Plazos y citas de los proximos dias y pagos de hoy o manana, sacados de tu memoria comprobada."""
        from . import plazos as pl
        rec = await asyncio.to_thread(pl.leer_recuerdos, estado.mem)
        return {"plazos": pl.plazos(rec, dias=max(1, min(int(dias), 365))), "pagos": pl.pagos_del_mes(rec)}

    _EXAMEN = {"corriendo": False, "error": ""}

    @app.get("/examen")
    async def ver_examen():
        from . import examen
        hist = examen.historial(cfg.carpeta)
        return {"preguntas": len(examen.cargar(cfg.carpeta)), "ultimo": hist[-1] if hist else None,
                "notas": [h.get("pct") for h in hist[-14:]], **_EXAMEN}

    @app.get("/examen/busqueda")
    async def ver_examen_busqueda():
        """El examen del buscador: cuantas preguntas hay, la ultima nota y las de los ultimos dias."""
        from . import examen_busqueda as eb
        hist = eb.historial(cfg.carpeta)
        return {"preguntas": len(eb.cargar(cfg.carpeta)), "ultimo": hist[-1] if hist else None,
                "notas": [h.get("pct") for h in hist[-14:]], "corriendo": bool(_EXAMEN.get("busqueda"))}

    @app.post("/examen/busqueda/tomar")
    async def tomar_examen_busqueda():
        """Hace el examen del buscador ahora con las preguntas que ya hay (las nuevas se arman de madrugada)."""
        from . import examen_busqueda as eb
        if _EXAMEN.get("busqueda"):
            return {"ok": True, "ya_corria": True}
        _EXAMEN["busqueda"] = True

        async def correr():
            try:
                # a mano solo limpia las preguntas de datos borrados: las nuevas se arman de madrugada (sin
                # gastar de dia el cupo gratis que necesitas para tus preguntas)
                await eb.generar(estado.mem, None, cfg.carpeta, cuantas=0)
                await eb.tomar(estado.mem, cfg.carpeta)
            finally:
                _EXAMEN["busqueda"] = False
        estado._tarea_examen_busqueda = asyncio.create_task(correr())
        return {"ok": True}

    @app.post("/examen/tomar")
    async def tomar_examen():
        """Hace el examen ahora (de fondo: tarda unos minutos) con las preguntas que hay; las nuevas, de madrugada."""
        from . import examen
        if _EXAMEN["corriendo"]:
            return {"ok": True, "ya_corria": True}

        async def correr():
            _EXAMEN.update(corriendo=True, error="")
            try:
                # quita las preguntas mal hechas o de datos borrados; las que falten se arman de madrugada
                await examen.generar(estado.mem, None, cfg.carpeta, cuantas=0)
                r = await examen.tomar(estado.asistente, cfg.carpeta)
                if examen.empeoro(examen.historial(cfg.carpeta)):
                    titulo, texto = examen.aviso(r)
                    await estado.proactivo.avisar(texto, titulo)
            except Exception as e:  # noqa: BLE001
                _EXAMEN["error"] = str(e)[:200]
                log.warning("[examen] fallo: %s", e)
            finally:
                _EXAMEN["corriendo"] = False
        lanzar(correr())
        return {"ok": True}

    @app.get("/pc/cargando")
    async def pc_cargando():
        """Lo que se esta cargando ahora (modelo local en la tarjeta de video, Whisper, la voz) con su progreso
        estimado y cuanto falta: la app muestra una barra. Lista vacia = nada cargando."""
        from . import cargas
        return {"cargando": cargas.estado()}

    @app.get("/pc/recursos")
    async def pc_recursos(fresco: bool = False):
        """RAM y memoria de la tarjeta de video: total, en uso, cuanto usa cada parte de Halo y el resto (barras).
        Al abrir la tarjeta sale al instante la ultima medicion (si tiene menos de 1 minuto) y se renueva detras;
        el boton Refrescar (fresco=1) mide en ese momento."""
        from . import recursos

        async def medir():
            # en otro proceso (que queda listo para la proxima vez): recorrer todos los procesos de Windows trababa
            # el cerebro un par de segundos
            loop = asyncio.get_running_loop()
            try:
                d = await loop.run_in_executor(recursos.proceso(), recursos.medir, str(cfg.carpeta))
            except Exception:  # noqa: BLE001  el proceso aparte se cayo: uno nuevo
                recursos._POOL = None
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

    @app.get("/interno/pc/memoria")
    async def interno_pc_memoria(request: Request):
        """Quien usa la RAM ahora (programas sumados por nombre) y cuanta queda. Solo desde esta PC."""
        _solo_esta_pc(request)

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

    @app.get("/interno/boveda/notas")
    async def interno_boveda_notas(request: Request):
        """Tus notas de la boveda sin ningun valor (marcadores y numeros tapados). Solo desde esta PC."""
        _solo_esta_pc(request)
        return {"notas": await asyncio.to_thread(estado.boveda.notas_para_revisar)}

    @app.get("/interno/boveda/revision")
    async def interno_boveda_revision(request: Request):
        """Como esta cada dato de la boveda (titulo, forma, si cuadra), sin ningun valor. Solo desde esta PC."""
        _solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        return {"datos": await asyncio.to_thread(estado.boveda.revision),
                "no_se_pueden_abrir": await asyncio.to_thread(estado.boveda.danados)}

    @app.get("/interno/boveda/revisar")
    async def interno_boveda_revisar(request: Request):
        """De cada dato de la boveda: forma, si es solo un marcador, si repite otro y cuantos textos lo usan. Nunca
        muestra un valor. Solo desde esta PC."""
        _solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        datos = await asyncio.to_thread(estado.boveda.revisar_contenido)
        if request.query_params.get("contexto"):
            for x in datos:
                if x.get("forma") != "solo un marcador":
                    x["donde"] = await asyncio.to_thread(estado.boveda.donde_se_usa, x["id"])
        return {"datos": datos}

    @app.get("/interno/boveda/auditar")
    async def interno_boveda_auditar(request: Request):
        """Datos de la boveda cuyo valor no parece el dato real (nombre de un campo, relleno, sin cifras...), con
        donde se usan (con marcadores). Nunca muestra un valor. Solo desde esta PC."""
        _solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        datos = await asyncio.to_thread(estado.boveda.auditar)
        for x in datos:
            x["donde"] = await asyncio.to_thread(estado.boveda.donde_se_usa, x["id"], 2)
        total = len([x for x in estado.boveda.lista() if x["categoria"] != "nota"])
        return {"revisados": total, "dudosos": datos}

    @app.get("/interno/boveda/contexto")
    async def interno_boveda_contexto(request: Request, id: int, antes: int = 1200, despues: int = 400):
        """Mas texto alrededor de un dato (con marcadores, nunca valores), para saber de quien es. Solo esta PC."""
        _solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        return {"donde": await asyncio.to_thread(estado.boveda.donde_se_usa, id, 4, min(antes, 3000),
                                                 min(despues, 1500))}

    @app.post("/interno/boveda/quitar-mal-leidos")
    async def interno_boveda_quitar(request: Request, datos: dict = Body(default={})):
        """{"ids": [...]} de los que auditar() senala: salen de la boveda y su marcador dice "dato mal leido" en cada
        texto (ningun recuerdo se borra). Solo desde esta PC y con el si del usuario."""
        _solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        respaldos = estado.mem.carpeta / "respaldos"
        respaldos.mkdir(exist_ok=True)
        copia = (await asyncio.to_thread(estado.mem.exportar, respaldos /
                 f"antes-de-boveda-{datetime.now():%Y%m%d-%H%M%S}.zip", False)).name  # antes de tocar nada
        r = await asyncio.to_thread(estado.boveda.quitar_mal_leidos, [int(i) for i in datos.get("ids") or []],
                                    devolver_texto=bool(datos.get("devolver_texto")))
        r["copia"] = copia
        if r["quitados"]:
            await estado.avisar("boveda")
        return r

    @app.post("/interno/boveda/no-secretos")
    async def interno_boveda_no_secretos(request: Request, datos: dict = Body(default={})):
        """Datos que con las reglas de ahora no son secretos (palabras comunes, numeros de tramites, lineas de OCR).
        Sin "ids" solo los lista; con "ids" los devuelve a sus textos y los saca de la boveda. Solo desde esta PC."""
        _solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        if isinstance(datos.get("ids"), list):
            r = await asyncio.to_thread(estado.boveda.devolver, [int(i) for i in datos["ids"]])
            if r["devueltos"]:
                await estado.avisar("boveda")
            return r
        return {"falsos": await asyncio.to_thread(estado.boveda.falsos_positivos)}

    @app.post("/interno/boveda/arreglar-marcadores")
    async def interno_boveda_arreglar(request: Request, datos: dict = Body(default={})):
        """Quita de la boveda los datos que solo guardaban un marcador o repetian otro (sus marcadores pasan al dato
        real). {"aplicar": true} para hacerlo; sin eso solo dice cuantos son. Solo desde esta PC."""
        _solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        r = await asyncio.to_thread(estado.boveda.arreglar_marcadores, datos.get("aplicar") is True)
        if r.get("hecho"):
            await estado.avisar("boveda")
        return r

    @app.post("/interno/boveda/descartar")
    async def interno_boveda_descartar(request: Request, datos: dict = Body(...)):
        """Saca de la boveda datos que estaban mal: {"cambios": {id: "‹B8›" o "[texto]"}}. El marcador se cambia en
        todos los textos por eso (nunca vuelve el valor en claro). Solo desde esta PC."""
        _solo_esta_pc(request)
        if estado.boveda is None:
            raise HTTPException(400, "sin boveda")
        cambios = {int(k): str(v) for k, v in (datos.get("cambios") or {}).items()}
        return await asyncio.to_thread(estado.boveda.descartar, cambios)

    @app.post("/interno/boveda/ordenar")
    async def interno_boveda_ordenar(request: Request):
        """Limpia lo que no era secreto, protege la biblioteca y pone nombres claros, ya (sin reiniciar)."""
        _solo_esta_pc(request)
        b = estado.boveda
        return {"no_eran_secretos": await asyncio.to_thread(b.limpiar_invalidos),
                "protegidos": await b.proteger_existentes(),
                "documentos": await asyncio.to_thread(estado.asistente.proteger_biblioteca),
                "titulos": await asyncio.to_thread(b.titular)}

    @app.post("/interno/memoria/corregir")
    async def interno_memoria_corregir(request: Request, datos: dict = Body(...)):
        """Correcciones revisadas contra la evidencia (documentos, contactos, lo que dijo el usuario). Solo desde
        esta PC. Cada una se aplica solo si el recuerdo sigue diciendo lo que se reviso (si_empieza)."""
        _solo_esta_pc(request)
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

    @app.post("/interno/herramienta")
    async def interno_herramienta(request: Request, datos: dict = Body(...)):
        _solo_esta_pc(request)
        nombre = str(datos.get("nombre", ""))
        log.info("[herramienta] claude_pro usa %s", nombre)
        return {"texto": await estado.herramientas.ejecutar(nombre, datos.get("args") or {})}

    @app.post("/whatsapp/iniciar")
    async def whatsapp_iniciar():
        try:
            await estado.whatsapp.iniciar()
        except Exception as e:
            estado.whatsapp.ultimo_error = str(e)
            return {"ok": False, "error": str(e)[:300]}
        cfg.datos.setdefault("whatsapp", {})["activo"] = True  # desde ahora arranca solo con la PC
        cfg.guardar()
        return {"ok": True}

    @app.get("/whatsapp/estado")
    async def whatsapp_estado():
        return await estado.whatsapp.estado()

    @app.get("/whatsapp/qr.png")
    async def whatsapp_qr():
        img = await estado.whatsapp.qr()
        if not img:
            raise HTTPException(404, "no hay codigo QR (ya vinculado o cargando)")
        return Response(img, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/whatsapp/codigo")
    async def whatsapp_codigo(datos: dict = Body(...)):
        try:
            return {"codigo": await estado.whatsapp.codigo_con_numero(str(datos.get("numero", "")))}
        except Exception as e:
            return {"error": str(e)[:200]}

    @app.get("/whatsapp/pantalla.jpg")
    async def whatsapp_pantalla():
        return Response(await estado.whatsapp.pantalla(), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})

    @app.get("/whatsapp/diagnostico")
    async def whatsapp_diagnostico():
        return await estado.whatsapp.diagnostico()

    @app.get("/whatsapp/chats")
    async def whatsapp_chats(sin_leer: bool = False):
        try:
            return {"chats": await estado.whatsapp.chats(sin_leer)}
        except ErrorWhatsApp as e:
            raise HTTPException(409, str(e))

    @app.get("/whatsapp/chat")
    async def whatsapp_chat(nombre: str, n: int = 20):
        try:
            return await estado.whatsapp.leer(nombre, min(n, 60))
        except ErrorWhatsApp as e:
            raise HTTPException(409, str(e))

    @app.post("/asistente/revisar")
    async def asistente_revisar():
        """Revisa el correo ya (sin esperar los 10 minutos) y devuelve los avisos nuevos."""
        if not estado.google.conectada:
            raise HTTPException(400, "Google no esta conectado")
        avisos = await estado.proactivo.revisar_correo()
        estado.proactivo._guardar()
        return {"avisos": avisos}

    @app.get("/asistente/habitos")
    async def asistente_habitos():
        from . import habitos
        return habitos.leer(cfg.carpeta)

    @app.post("/asistente/habitos")
    async def asistente_habitos_ya():
        """Aprende tus habitos ahora (normalmente lo hace solo a las 3:30 am)."""
        from . import habitos
        return await habitos.aprender(estado)

    @app.post("/asistente/resumen")
    async def asistente_resumen():
        await estado.proactivo.resumen_del_dia()
        return {"ok": True}

    @app.get("/documentos/{nombre}")
    async def documento(nombre: str):
        """PDF y Word que creo el asistente (el chat muestra un boton para abrirlos)."""
        carpeta = estado.asistente.carpeta_documentos.resolve()
        ruta = (carpeta / nombre).resolve()
        if ruta.parent != carpeta or not ruta.is_file():
            raise HTTPException(404, "no existe")
        tipos = {".pdf": "application/pdf",
                 ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
        return FileResponse(ruta, media_type=tipos.get(ruta.suffix.lower(), "application/octet-stream"),
                            filename=ruta.name)

    def guardar_adjunto(nombre: str, datos: bytes) -> Path:
        carpeta = cfg.carpeta / "adjuntos"
        carpeta.mkdir(parents=True, exist_ok=True)
        ruta = carpeta / f"{time.strftime('%Y-%m-%d_%H%M%S')}_{documentos.nombre_seguro(Path(nombre).stem)}{Path(nombre).suffix.lower()[:8]}"
        ruta.write_bytes(datos)
        return ruta

    @app.post("/adjuntos/subir")
    async def adjuntos_subir(request: Request, nombre: str = "archivo"):
        """La app sube cada archivo aqui (cuerpo crudo, por partes, sin base64) y luego pregunta con su id."""
        nombre = Path(nombre).name[:120] or "archivo"
        carpeta = cfg.carpeta / "adjuntos"
        carpeta.mkdir(parents=True, exist_ok=True)
        ruta = carpeta / (f"{time.strftime('%Y-%m-%d_%H%M%S')}_{documentos.nombre_seguro(Path(nombre).stem)}"
                          f"{Path(nombre).suffix.lower()[:8]}")
        tmp = ruta.with_name(ruta.name + ".subiendo")
        total = 0
        try:
            with open(tmp, "wb") as f:
                async for trozo in request.stream():
                    total += len(trozo)
                    if total > MAX_SUBIDA:
                        raise HTTPException(413, "El archivo pasa de 160 MB.")
                    f.write(trozo)
            if not total:
                raise HTTPException(400, "archivo vacio")
            tmp.replace(ruta)
        finally:
            tmp.unlink(missing_ok=True)
        log.info("[archivos] subido %s (%.1f MB)", ruta.name, total / 1048576)
        return {"id": ruta.name, "bytes": total}

    @app.get("/memoria/estadisticas")
    async def memoria_estadisticas():
        e = estado.mem.estadisticas()
        e["ultimo_mantenimiento"] = estado.mem.meta("ultimo_mantenimiento")
        e["entidades_sueltas"] = len(await asyncio.to_thread(estado.mem.grafo.aisladas, 5000))
        return e

    @app.get("/memoria/bitacora")
    async def memoria_bitacora(desde: float = 0, limite: int = 300):
        """Lo que cambio en tu memoria desde 'desde' (creados, actualizados, borrados) con el detalle."""
        return await asyncio.to_thread(estado.mem.bitacora, desde, min(int(limite), 2000))

    @app.get("/memoria/grafo")
    async def memoria_grafo(maximo: int = 300):
        return await asyncio.to_thread(estado.mem.mapa_semantico, max(10, min(maximo, 500)))

    @app.get("/memoria/vectores")
    async def memoria_vectores(maximo: int = 400, q: str = ""):
        return await estado.mem.vectores(max(10, min(maximo, 800)), q)

    @app.get("/memoria/conocimiento")
    async def memoria_conocimiento(maximo: int = 150):
        return await asyncio.to_thread(estado.mem.grafo.mapa, max(10, min(maximo, 400)))

    @app.get("/memoria/entidad/{id_}")
    async def memoria_entidad(id_: int):
        d = estado.mem.grafo.detalle(id_)
        if d is None:
            raise HTTPException(404, "no existe")
        return d

    # ------------------------------------------------------------------ explorar el grafo (filtros, foco, caminos)
    def _g():
        return estado.mem.grafo

    @app.get("/grafo/explorar")
    async def grafo_explorar(maximo: int = 400):
        return await asyncio.to_thread(_g().explorar, max(10, min(maximo, 600)))

    @app.get("/grafo/entidad/{id_}")
    async def grafo_ficha(id_: int):
        d = await asyncio.to_thread(_g().ficha, id_)
        if d is None:
            raise HTTPException(404, "no existe")
        return d

    @app.get("/grafo/buscar")
    async def grafo_buscar(q: str = ""):
        return {"entidades": await asyncio.to_thread(_g().buscar_nombre, q)}

    @app.get("/grafo/significado")
    async def grafo_significado(q: str = ""):
        return {"entidades": await estado.mem.entidades_por_significado(q)}

    @app.get("/grafo/camino")
    async def grafo_camino(a: int, b: int):
        return {"pasos": await asyncio.to_thread(_g().camino, a, b)}

    @app.put("/grafo/entidad/{id_}")
    async def grafo_editar_entidad(id_: int, datos: dict = Body(...)):
        try:
            ok = await asyncio.to_thread(_g().editar_entidad, id_, datos.get("nombre"), datos.get("tipo"))
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        if not ok:
            raise HTTPException(400, "No se puede cambiar")
        return await asyncio.to_thread(_g().ficha, id_)

    @app.post("/grafo/unir")
    async def grafo_unir(datos: dict = Body(...)):
        try:
            queda, otras = int(datos["queda"]), [int(x) for x in datos.get("otras") or []]
        except (KeyError, TypeError, ValueError) as e:
            raise HTTPException(400, "Falta queda u otras") from e
        n = await asyncio.to_thread(_g().unir, queda, otras)
        return {"unidas": n, "ficha": await asyncio.to_thread(_g().ficha, queda)}

    @app.put("/grafo/relacion/{rid}")
    async def grafo_editar_relacion(rid: int, datos: dict = Body(...)):
        vig = datos.get("vigente")
        if vig is not None and type(vig) is not bool:
            raise HTTPException(400, "vigente debe ser verdadero o falso")
        if not await asyncio.to_thread(_g().editar_relacion, rid, datos.get("tipo"), vig, datos.get("hasta")):
            raise HTTPException(404, "no existe")
        return {"ok": True}

    @app.delete("/grafo/relacion/{rid}")
    async def grafo_borrar_relacion(rid: int):
        return {"ok": await asyncio.to_thread(_g().borrar_relacion, rid)}

    @app.get("/grafo/por-enlazar")
    async def grafo_por_enlazar():
        lista = await asyncio.to_thread(_g().por_enlazar, 30)
        for r in lista:
            r["sugerencias"] = await estado.mem.sugerencias_enlace(r["id"])
        return {"recuerdos": lista}

    @app.post("/grafo/por-enlazar/{rid}")
    async def grafo_resolver_enlace(rid: int, datos: dict = Body(...)):
        accion = datos.get("accion")
        if accion == "enlazar":
            ok = await asyncio.to_thread(_g().enlazar_a, rid, int(datos.get("entidad") or 0))
        elif accion == "nuevo":
            nombre = str(datos.get("nombre") or "").strip()
            if not nombre:
                raise HTTPException(400, "Falta el nombre")
            ok = bool(await asyncio.to_thread(_g().crear_y_enlazar, rid, nombre, str(datos.get("tipo") or "otro")))
        elif accion == "descartar":  # el usuario dice que es ruido: se borra el recuerdo (queda en la bitacora)
            ok = await asyncio.to_thread(estado.mem.borrar, rid, "descartado por el usuario (sin valor)")
        else:
            raise HTTPException(400, "accion: enlazar, nuevo o descartar")
        if not ok:
            raise HTTPException(404, "No se pudo")
        return {"ok": True}

    @app.post("/memoria/enlazar")
    async def memoria_enlazar():
        """Despierta el trabajo de fondo que enlaza recuerdos al grafo."""
        estado.asistente.despertar()
        return estado.mem.grafo.estadisticas()

    @app.get("/memoria/archivo")
    async def memoria_archivo(dia: str | None = None):
        if dia:
            return {"dia": dia, "conversaciones": estado.mem.archivo_dia(dia)}
        return {"dias": estado.mem.dias_archivados()}

    @app.get("/memoria/exportar")
    async def memoria_exportar(fotos: bool = True):
        """Exportar = copia de TODO el sistema cifrada (.halo): se abre con tu contrasena o tu huella."""
        from . import copias
        try:
            r = await copias.hacer(estado, "exportar")
        except copias.ErrorCopia as e:
            raise HTTPException(409, str(e))
        ruta = Path(cfg.carpeta) / "respaldos" / "copias" / r["nombre"]
        return FileResponse(ruta, media_type="application/octet-stream", filename=r["nombre"])

    @app.post("/memoria/importar")
    async def memoria_importar(request: Request, modo: str = "combinar"):
        carpeta = cfg.carpeta / "exportados"
        carpeta.mkdir(exist_ok=True)
        ruta = carpeta / f"importando-{int(time.time())}.bin"
        try:
            with open(ruta, "wb") as f:
                async for trozo in request.stream():
                    f.write(trozo)
            if ruta.stat().st_size == 0:
                raise HTTPException(400, "archivo vacio")
            from . import copias
            with open(ruta, "rb") as f:
                cifrada = f.read(len(copias.MAGIA)) == copias.MAGIA
            if cifrada:  # copia completa cifrada: se restaura todo (la contrasena llega en una cabecera, no en la URL)
                try:
                    import base64 as _b64
                    cod = request.headers.get("x-clave-boveda-b64") or ""  # en base64: una cabecera no lleva ñ
                    clave = _b64.b64decode(cod).decode("utf-8") if cod else None
                    rep = await copias.restaurar(estado, ruta, clave)
                except copias.ErrorCopia as e:
                    raise HTTPException(409, str(e))
                estado.asistente.despertar()
                return rep
            try:
                rep = await estado.mem.importar(ruta, modo)
                estado.asistente.despertar()
                return rep
            except ValueError as e:
                raise HTTPException(400, str(e))
        finally:
            ruta.unlink(missing_ok=True)

    # --- enlaces de un solo uso: el navegador del telefono baja o sube el archivo
    enlaces: dict[str, tuple[str, float]] = {}

    def _enlace_valido(codigo: str, accion: str) -> bool:
        ahora = time.time()
        for k in [k for k, (_, vence) in enlaces.items() if vence < ahora]:
            enlaces.pop(k, None)
        dato = enlaces.get(codigo)
        return bool(dato) and dato[0] == accion

    @app.post("/memoria/enlace")
    async def memoria_enlace(accion: str = "exportar"):
        if accion not in ("exportar", "importar"):
            raise HTTPException(400, "accion desconocida")
        codigo = secrets.token_urlsafe(24)
        enlaces[codigo] = (accion, time.time() + 600)
        return {"ruta": f"/memoria/x/{codigo}", "vence_en_s": 600}

    @app.get("/memoria/x/{codigo}")
    async def memoria_enlace_abrir(codigo: str):
        if _enlace_valido(codigo, "exportar"):
            enlaces.pop(codigo, None)
            return await memoria_exportar(True)
        if _enlace_valido(codigo, "importar"):
            return HTMLResponse(PAGINA_IMPORTAR.replace("{{codigo}}", codigo))
        return HTMLResponse("<meta name=viewport content='width=device-width'><p style='font-family:system-ui'>"
                            "Este enlace ya se uso o vencio. Pide otro desde la app.</p>", status_code=404)

    @app.post("/memoria/x/{codigo}")
    async def memoria_enlace_subir(codigo: str, request: Request, modo: str = "combinar"):
        if not _enlace_valido(codigo, "importar"):
            raise HTTPException(404, "enlace vencido")
        enlaces.pop(codigo, None)
        return await memoria_importar(request, modo)

    @app.post("/llamada/preparar")
    async def llamada_preparar():
        """Antes de la llamada: aparta el modelo grande de la tarjeta, prepara tu voz y el oido. La app muestra
        el avance (GET /llamada/preparacion) y la llamada empieza cuando todo esta listo."""
        from . import preparar_llamada
        return preparar_llamada.preparar(estado)

    @app.post("/llamada/soltar")
    async def llamada_soltar():
        """Al colgar: suelta la voz y vuelve a cargar el modelo grande (la app muestra el avance)."""
        from . import preparar_llamada
        return preparar_llamada.soltar(estado)

    @app.get("/llamada/preparacion")
    async def llamada_preparacion():
        from . import preparar_llamada
        return preparar_llamada.estado()

    @app.post("/llamada/fin")
    async def llamada_fin(datos: dict = Body(...)):
        """El telefono colgo: se resume la llamada y se guardan los hechos que contaste."""
        try:
            desde = float(datos["desde"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "falta 'desde' (segundos epoch del inicio de la llamada)")
        hasta = float(datos["hasta"]) if datos.get("hasta") else None
        try:
            return await estado.asistente.cerrar_llamada(desde, hasta)
        except proveedores.ErrorProveedor as e:
            raise HTTPException(503, f"no pude resumir la llamada ahora: {e}")

    # ------------------------------------------------------------------ Google (solo desde la PC)
    @app.get("/config/voz")
    async def config_voz_ver():
        from .habla import VOCES
        v = cfg["voz"]
        return {"disponible": estado.habla.disponible, "voz": estado.habla.voz_elegida, "suena": estado.habla.voz,
                "velocidad": float(v.get("velocidad", 1.05)), "voces": VOCES,
                "dispositivo": estado.habla.dispositivo, "tiempos": estado.habla.tiempos,
                "whisper": getattr(estado.whisper, "descripcion", None),
                "todo_cargado": bool(v.get("todo_cargado", False))}

    @app.get("/voz/gemini/voces")
    async def voz_gemini_voces(buscar: str = "", idioma: str = "es", limite: int = 200):
        """Catalogo de voces de Gemini (con acentos regionales) para elegir una; la clave no sale de la PC."""
        import httpx
        from .habla import GEMINI_URL
        clave = estado.habla.clave_gemini() if estado.habla.clave_gemini else ""
        if not clave:
            raise HTTPException(400, "falta la clave de Gemini")
        voces, pagina = [], ""
        async with httpx.AsyncClient(timeout=20) as cli:
            for _ in range(10):
                q = {"pageSize": "1000", **({"pageToken": pagina} if pagina else {}), **({"search": buscar} if buscar else {})}
                r = await cli.get(f"{GEMINI_URL}/voices", params=q, headers={"x-goog-api-key": clave})
                if r.status_code != 200:
                    raise HTTPException(r.status_code, r.text[:300])
                d = r.json()
                voces += d.get("voices") or []
                pagina = d.get("nextPageToken") or d.get("next_page_token") or ""
                if not pagina:
                    break
        idi = idioma.lower()
        def de_idioma(x: dict) -> bool:
            codigo = str(x.get("language_code") or x.get("languageCode") or "").lower()
            return not idi or codigo.startswith(idi)
        elegidas = [x for x in voces if de_idioma(x)]
        return {"total": len(voces), "voces": elegidas[:max(1, min(limite, 1000))]}

    @app.post("/voz/gemini/crear")
    async def voz_gemini_crear(datos: dict = Body(...)):
        """Crea una voz de Gemini (diseno por descripcion o remezcla de otra) y guarda su muestra en la PC."""
        import httpx
        from .habla import GEMINI_URL
        clave = estado.habla.clave_gemini() if estado.habla.clave_gemini else ""
        if not clave:
            raise HTTPException(400, "falta la clave de Gemini")
        async with httpx.AsyncClient(timeout=60) as cli:
            r = await cli.post(f"{GEMINI_URL}/voices", json=datos.get("cuerpo") or {}, headers={"x-goog-api-key": clave})
        if r.status_code != 200:
            raise HTTPException(r.status_code, r.text[:600])
        d = r.json()
        muestras = _guardar_audios(d, str(datos.get("nombre") or "voz"))
        return {"respuesta": _sin_audio(d), "muestras": muestras}

    def _sin_audio(d):
        if isinstance(d, dict):
            return {k: ("<audio>" if isinstance(v, str) and len(v) > 2000 else _sin_audio(v)) for k, v in d.items()}
        if isinstance(d, list):
            return [_sin_audio(x) for x in d]
        return d

    def _guardar_audios(d, nombre: str) -> list[str]:
        """Guarda como WAV cualquier audio en base64 de la respuesta (en HaloStack/voces-muestra)."""
        carpeta = cfg.carpeta / "voces-muestra"
        carpeta.mkdir(exist_ok=True)
        salida = []
        def recorrer(x):
            if isinstance(x, dict):
                for v in x.values():
                    recorrer(v)
            elif isinstance(x, list):
                for v in x:
                    recorrer(v)
            elif isinstance(x, str) and len(x) > 4000:
                try:
                    datos = base64.b64decode(x)
                except Exception:
                    return
                ruta = carpeta / f"{re.sub(r'[^A-Za-z0-9_-]+', '-', nombre)[:60]}-{len(salida) + 1}.wav"
                ruta.write_bytes(datos if datos[:4] == b"RIFF" else _wav(datos))
                salida.append(str(ruta))
        recorrer(d)
        return salida

    def _wav(pcm: bytes, tasa: int = 24000) -> bytes:
        import struct
        return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, tasa,
                tasa * 2, 2, 16) + b"data" + struct.pack("<I", len(pcm)) + pcm)

    @app.post("/voz/muestra")
    async def voz_muestra(datos: dict = Body(...)):
        """Sintetiza un texto con una voz (sin cambiar la tuya) y lo guarda como WAV en la PC para escucharlo."""
        from .habla import VOCES, Habla
        texto = str(datos.get("texto") or "Hola, soy Halo. Tu cita en Walgreens Pharmacy es el lunes.")[:600]
        from .habla import es_gemini
        prueba = {**cfg["voz"], **{k: datos[k] for k in ("gemini_estilo", "gemini_modelo") if k in datos}}
        if datos.get("voz") in VOCES or es_gemini(str(datos.get("voz") or "")):
            prueba["kokoro_voz"] = datos["voz"]
        h = Habla(prueba, cfg.carpeta)
        h.clave_gemini = estado.habla.clave_gemini
        h.local = estado.habla.local  # el mismo servicio de voz local (no se carga otro)
        h.usar_proceso = False
        t0 = time.perf_counter()
        primero, partes = None, []
        async for trozo in h.flujo(texto):
            primero = primero or (time.perf_counter() - t0) * 1000
            partes.append(trozo)
        pcm = b"".join(partes)
        nombre = str(datos.get("nombre") or prueba.get("kokoro_voz"))
        carpeta = cfg.carpeta / "voces-muestra"
        carpeta.mkdir(exist_ok=True)
        ruta = carpeta / f"{re.sub(r'[^A-Za-z0-9_-]+', '-', nombre)[:60]}.wav"
        ruta.write_bytes(_wav(pcm))
        return {"archivo": str(ruta), "suena": h.voz, "ms_primer_sonido": round(primero or 0),
                "ms_total": round((time.perf_counter() - t0) * 1000), "segundos": round(len(pcm) / 48000, 1)}

    @app.get("/reloj/estado")
    async def reloj_estado():
        apk = cfg.carpeta / "app" / "HaloReloj.apk"
        return {"apk": apk.exists(), "adb": (cfg.carpeta / "adb" / "platform-tools").exists()}

    @app.post("/reloj/instalar")
    async def reloj_instalar(datos: dict = Body(...)):
        """Instala la app de Halo en el reloj por Wi-Fi (depuracion inalambrica). El codigo lo escribes tu en la
        app; no se guarda."""
        from . import reloj
        try:
            return await reloj.instalar(cfg.carpeta, str(datos.get("emparejar") or ""), str(datos.get("codigo") or ""),
                                        str(datos.get("conectar") or ""))
        except ValueError as e:
            return {"ok": False, "detalle": str(e)}

    @app.post("/voz/local/probar")
    async def voz_local_probar(datos: dict = Body(default={})):
        """Prueba de voz local (Qwen3-TTS) en un entorno aparte con baja prioridad: disena voces originales desde
        una descripcion y mide si el modelo ligero habla rapido en esta PC. No cambia la voz que usas."""
        import shutil
        import subprocess
        fase = str(datos.get("fase") or "todo")
        if fase not in ("disenar", "medir", "todo", "rapido", "supertonic", "pocket", "livianas"):
            raise HTTPException(400, "fase: disenar, medir, rapido, supertonic, pocket, livianas o todo")
        p = getattr(estado, "_voz_local", None)
        if p and p.poll() is None:
            return {"ok": True, "ya": True}
        uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
        carpeta = cfg.carpeta / "voz-local"
        carpeta.mkdir(exist_ok=True)
        script = str(Path(__file__).with_name("voz_local.py"))
        # torch con CUDA: el indice de PyTorch va primero (con "unsafe-best-match" uv elegia el torch sin GPU de PyPI)
        base = [uv, "run", "--no-project", "--python", "3.12", "--with", "qwen-tts", "--with", "soundfile",
                "--with", "torch", "--with", "torchaudio", "--index", "https://download.pytorch.org/whl/cu128",
                "python", script]
        if fase == "rapido":  # faster-qwen3-tts trae su propia version del modelo: no mezclar con qwen-tts
            base = [uv, "run", "--no-project", "--python", "3.12", "--with", "faster-qwen3-tts", "--with", "transformers==4.57.3", "--with", "soundfile", "--with", "psutil",
                    "--with", "torch", "--with", "torchaudio", "--index", "https://download.pytorch.org/whl/cu128",
                    "python", script]
        fases = ["disenar", "medir"] if fase == "todo" else [fase]
        orden = " && ".join(subprocess.list2cmdline(base + [f, str(carpeta)]) for f in fases)
        if fase in ("supertonic", "pocket", "livianas"):  # solo CPU: sin torch con GPU (ni indice de PyTorch)
            ligero = {"supertonic": ["--with", "supertonic"], "pocket": ["--with", "pocket-tts"]}
            def cmd(f):
                return subprocess.list2cmdline([uv, "run", "--no-project", "--python", "3.12", *ligero[f], "--with",
                                                "soundfile", "--with", "psutil", "python", script, f, str(carpeta)])
            # una tras otra aunque la primera falle (& en vez de &&)
            orden = " & ".join(cmd(f) for f in (["supertonic", "pocket"] if fase == "livianas" else [fase]))
        registro = open(carpeta / "uv.log", "ab")
        extra = {"creationflags": 0x00004000 | 0x08000000} if os.name == "nt" else {}  # baja prioridad, sin ventana
        estado._voz_local = subprocess.Popen(orden, shell=True, cwd=str(carpeta), stdout=registro,
                                             stderr=subprocess.STDOUT, **extra)
        log.info("[voz-local] prueba iniciada (%s)", fase)
        return {"ok": True}

    @app.get("/voz/local/estado")
    async def voz_local_estado():
        carpeta = cfg.carpeta / "voz-local"
        p = getattr(estado, "_voz_local", None)
        def cola(nombre: str, n: int = 4000) -> str:
            try:
                return (carpeta / nombre).read_text(encoding="utf-8", errors="ignore")[-n:]
            except OSError:
                return ""
        try:
            res = json.loads((carpeta / "resultados.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            res = {}
        return {"corriendo": bool(p and p.poll() is None), "codigo": p.poll() if p else None,
                "prueba": cola("prueba.log"), "uv": cola("uv.log", 2500), "resultados": res,
                "archivos": sorted(x.name for x in carpeta.glob("*.wav")) if carpeta.exists() else []}

    # ------------------------------------------------------------ entrenar tu voz (Whisper con tus grabaciones)
    def _ev():
        from . import entrenar_voz
        return entrenar_voz

    def _guion_nuevo():
        from .boveda import detectar
        ev = _ev()
        voc = []
        with contextlib.suppress(Exception):
            voc = estado.mem.grafo.vocabulario_voz(60)
        terminos = list(getattr(estado.whisper, "TERMINOS", []) or [])
        return ev.armar_guion(estado.mem, detectar=detectar, terminos=terminos, vocabulario=voc)

    @app.get("/voz/entreno")
    async def voz_entreno():
        return _ev().estado(cfg.carpeta, cfg["voz"])

    @app.post("/voz/entreno/empezar")
    async def voz_entreno_empezar(datos: dict = Body(default={})):
        """Activa el entrenamiento (desde ahora se guardan tus frases de llamadas) y arma el guion si falta."""
        ev = _ev()
        ev.activar(cfg.carpeta, True)
        if not ev.guion(cfg.carpeta) or (datos or {}).get("rehacer_guion"):
            ev.poner_guion(cfg.carpeta, await asyncio.to_thread(_guion_nuevo))
        return ev.estado(cfg.carpeta, cfg["voz"])

    @app.post("/voz/entreno/pausar")
    async def voz_entreno_pausar():
        """Deja de guardar frases de tus llamadas (lo ya grabado se queda)."""
        _ev().activar(cfg.carpeta, False)
        return _ev().estado(cfg.carpeta, cfg["voz"])

    @app.post("/voz/entreno/grabar")
    async def voz_entreno_grabar(datos: dict = Body(...)):
        """Guarda tu lectura de una frase del guion (PCM 16 bits, 16 kHz, en base64) y dice lo que entiende hoy
        Whisper, para que veas la diferencia."""
        ev = _ev()
        try:
            pcm = base64.b64decode(str(datos.get("audio") or ""))
        except Exception:
            raise HTTPException(400, "audio inválido") from None
        try:
            id_ = ev.grabar(cfg.carpeta, str(datos.get("id") or ""), pcm)
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from None
        oido = ""
        if estado.whisper:
            with contextlib.suppress(Exception):
                oido = await estado.whisper.transcribir(pcm, guardar=False)
            with contextlib.suppress(Exception):
                ev.actualizar_revision(cfg.carpeta, id_, oido)  # si era una de las que salian mal
        return {"ok": True, "id": id_, "oido": oido, "estado": ev.estado(cfg.carpeta, cfg["voz"])}

    @app.get("/voz/entreno/malas")
    async def voz_entreno_malas():
        """Solo tus grabaciones que el Whisper en uso todavia entiende mal, para arreglarlas."""
        ev = _ev()
        return {"frases": ev.malas(cfg.carpeta), "revisado": ev._revision(cfg.carpeta).get("cuando", 0)}

    @app.post("/voz/entreno/revisar")
    async def voz_entreno_revisar():
        """Vuelve a pasar todas tus grabaciones por el Whisper en uso (1 a 2 minutos)."""
        return await _ev().revisar(estado)

    @app.post("/voz/entreno/refuerzo")
    async def voz_entreno_refuerzo():
        """Frases nuevas para practicar las palabras que Whisper sigue entendiendo mal (van primero en el guion)."""
        return await _ev().refuerzo(estado)

    @app.post("/voz/entreno/bien")
    async def voz_entreno_bien(datos: dict = Body(...)):
        """Esa frase esta bien (Whisper la escribe distinto pero dice lo mismo)."""
        _ev().marcar_bien(cfg.carpeta, str(datos.get("id") or ""))
        return {"frases": _ev().malas(cfg.carpeta)}

    @app.post("/voz/entreno/texto")
    async def voz_entreno_texto(datos: dict = Body(...)):
        """Leiste otra cosa: el texto de esa grabacion pasa a ser lo que de verdad dijiste."""
        try:
            f = _ev().cambiar_texto(cfg.carpeta, str(datos.get("id") or ""), str(datos.get("texto") or ""))
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from None
        return {"frase": f, "frases": _ev().malas(cfg.carpeta)}

    @app.post("/voz/entreno/saltar")
    async def voz_entreno_saltar(datos: dict = Body(...)):
        _ev().saltar(cfg.carpeta, str(datos.get("id") or ""))
        return _ev().estado(cfg.carpeta, cfg["voz"])

    @app.post("/voz/entreno/repetir")
    async def voz_entreno_repetir(datos: dict = Body(...)):
        """Borra tu grabacion de esa frase para leerla otra vez."""
        _ev().repetir(cfg.carpeta, str(datos.get("id") or ""))
        return _ev().estado(cfg.carpeta, cfg["voz"])

    @app.get("/voz/entreno/llamadas")
    async def voz_entreno_llamadas(solo_dudosas: bool = False):
        """Frases de tus llamadas; con solo_dudosas, solo las que Whisper no estuvo seguro de entender."""
        return {"frases": _ev().lista_llamadas(cfg.carpeta, 100 if solo_dudosas else 60, solo_dudosas)}

    @app.post("/voz/entreno/corregir")
    async def voz_entreno_corregir(datos: dict = Body(...)):
        try:
            return _ev().corregir(cfg.carpeta, str(datos.get("archivo") or ""), str(datos.get("texto") or ""),
                                  bool(datos.get("descartar")), bool(datos.get("bien")))
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from None

    @app.get("/voz/entreno/audio")
    async def voz_entreno_audio(tipo: str = "guion", nombre: str = ""):
        """Tu grabacion (para escucharla en la app y la web)."""
        p = _ev().audio(cfg.carpeta, tipo, nombre)
        if not p:
            raise HTTPException(404, "no existe")
        return {"wav": base64.b64encode(p.read_bytes()).decode()}

    @app.post("/voz/entreno/entrenar")
    async def voz_entreno_entrenar(datos: dict = Body(default={})):
        """Pide entrenar esta noche (2 a 5 am). Con ahora=true empieza ya (aparta el modelo grande un rato)."""
        ev = _ev()
        if (datos or {}).get("ahora"):
            if ev.ESTADO["entrenando"]:
                return {"ok": False, "detalle": "ya está entrenando"}
            entreno, prueba = ev.datos(cfg.carpeta)
            if len(entreno) + len(prueba) < ev.MINIMO:
                return {"ok": False, "detalle": f"faltan grabaciones ({len(entreno) + len(prueba)} de {ev.MINIMO})"}
            lanzar(ev.entrenar(estado))
            return {"ok": True, "detalle": "empezó"}
        ev.pedir(cfg.carpeta, not (datos or {}).get("cancelar"))
        return ev.estado(cfg.carpeta, cfg["voz"])

    @app.post("/voz/entreno/volver")
    async def voz_entreno_volver():
        """Vuelve al Whisper original (sin tu entrenamiento)."""
        return await _ev().volver_original(estado)

    @app.post("/interno/voz/entreno/ensayo")
    async def interno_voz_entreno_ensayo(request: Request, datos: dict = Body(default={})):
        """Prueba el proceso completo con pocas frases (no cambia nada). Solo desde esta PC."""
        _solo_esta_pc(request)
        ev = _ev()
        if ev.ESTADO["entrenando"]:
            return {"ok": False, "detalle": "ya está entrenando"}
        ensayo = {k: datos[k] for k in ("base", "epocas", "permitir_cpu", "carpeta") if k in datos} or {"epocas": 1}
        lanzar(ev.entrenar(estado, forzar=True, ensayo=ensayo))
        return {"ok": True, "ensayo": ensayo}

    @app.post("/voz/transcribir")
    async def voz_transcribir(datos: dict = Body(...)):
        """Diagnostico: transcribe una muestra guardada en HaloStack/voces-muestra (para probar el reconocimiento)."""
        import wave
        import numpy as np
        if not estado.whisper:
            raise HTTPException(503, "sin reconocimiento de voz")
        nombre = Path(str(datos.get("archivo") or "")).name
        ruta = cfg.carpeta / "voces-muestra" / nombre
        if not nombre.endswith(".wav") or not ruta.is_file():
            raise HTTPException(404, "no existe esa muestra")
        with wave.open(str(ruta)) as w:
            tasa, a = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if tasa != 16000:  # Whisper espera 16 kHz
            idx = np.linspace(0, len(a) - 1, int(len(a) * 16000 / tasa))
            a = np.interp(idx, np.arange(len(a)), a.astype(np.float32)).astype(np.int16)
        t0 = time.perf_counter()
        if "claves" in datos or "prompt" in datos:  # diagnostico: con o sin las pistas de vocabulario
            w = estado.whisper
            audio = a.astype(np.float32) / 32768.0
            async with w._lock:
                await w.precargar()
                texto = await asyncio.to_thread(
                    w._transcribir, audio, w._prompt() if datos.get("prompt", True) else "",
                    "config", w._palabras_clave() if datos.get("claves", True) else "")
        else:
            texto = await estado.whisper.transcribir(a.tobytes(), guardar=False)
        return {"texto": texto, "ms": round((time.perf_counter() - t0) * 1000)}

    @app.put("/config/voz")
    async def config_voz(datos: dict = Body(...)):
        from .habla import VOCES
        v = cfg["voz"]
        from .habla import es_gemini, es_local
        antes = estado.habla.voz_elegida
        if datos.get("voz") in VOCES or es_gemini(str(datos.get("voz") or "")):
            v["kokoro_voz"] = datos["voz"]
        ahora = estado.habla.voz_elegida
        if es_local(ahora):
            await estado.habla.local.asegurar()   # arranca en segundo plano; mientras, habla el respaldo
        elif es_local(antes):
            await estado.habla.local.apagar()     # ya no se usa: libera RAM y GPU
        for k in ("gemini_estilo",):
            if isinstance(datos.get(k), str) and datos[k].strip():
                v[k] = datos[k].strip()[:400]
        if "velocidad" in datos:
            v["velocidad"] = max(0.8, min(1.4, float(datos["velocidad"])))
        if "voz_pc" in datos:
            v["voz_pc"] = bool(datos["voz_pc"])
        if "todo_cargado" in datos:  # False (por defecto): la tarjeta se acomoda al llamar y al colgar
            v["todo_cargado"] = bool(datos["todo_cargado"])
        cfg.guardar()
        return await config_voz_ver()

    @app.get("/google", response_class=HTMLResponse)
    async def google_pagina(ok: str = "", error: str = ""):
        e = estado.google.estado()
        if e["conectada"]:
            cuerpo = (f"<p class=ok>Conectada: <b>{e['correo'] or 'tu cuenta'}</b>. Halo ya puede revisar tu correo, "
                      "crear borradores, ver y agendar en tu calendario y leer tu Drive.</p>"
                      "<form method=post action=/google/desconectar><button>Desconectar</button></form>")
        elif e["cliente"]:
            cuerpo = ("<p>Paso 2: entra con tu Gmail personal y acepta los permisos.</p>"
                      "<p><a class=boton href=/google/conectar>Conectar mi cuenta de Google</a></p>"
                      "<p>O desde el telefono: app Halo &gt; Ajustes &gt; Cuentas de Google &gt; "
                      "Conectar con la cuenta de este telefono.</p>"
                      "<p class=nota>Google puede mostrar \"Google no verifico esta app\": es tu propia app. "
                      "Toca <i>Configuracion avanzada</i> y luego <i>Ir a Halo Stack</i>.</p>")
        else:
            cuerpo = ("<p>Paso 1: pega aqui el contenido del archivo JSON del cliente OAuth "
                      "(tipo <i>App de escritorio</i>) de tu proyecto de Google Cloud.</p>"
                      "<textarea id=j rows=8 style='width:100%'></textarea><br>"
                      "<button onclick=\"fetch('/google/cliente',{method:'POST',headers:{'Content-Type':"
                      "'application/json'},body:document.getElementById('j').value}).then(r=>r.ok?location.reload():"
                      "r.json().then(d=>alert(d.detail)))\">Guardar</button>")
        aviso = f"<p class=ok>{ok}</p>" if ok else (f"<p class=err>{error}</p>" if error else "")
        return HTMLResponse(f"""<!doctype html><meta charset=utf-8><title>Google - Halo Stack</title>
<style>body{{font-family:system-ui;max-width:640px;margin:40px auto;padding:0 16px;background:#111;color:#eee}}
.ok{{color:#7ee787}}.err{{color:#ff7b72}}.nota{{color:#aaa;font-size:14px}}
.boton,button{{display:inline-block;background:#2f81f7;color:#fff;padding:10px 18px;border-radius:8px;
border:0;text-decoration:none;font-size:16px;cursor:pointer}}</style>
<h2>Halo Stack + Google</h2>{aviso}{cuerpo}""")

    @app.post("/google/cliente")
    async def google_cliente(datos: dict = Body(...)):
        try:
            estado.google.guardar_cliente(datos)
        except ErrorGoogle as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.get("/google/conectar")
    async def google_conectar():
        from fastapi.responses import RedirectResponse
        try:
            return RedirectResponse(estado.google.url_autorizacion())
        except ErrorGoogle as e:
            return RedirectResponse("/google?" + urlencode({"error": str(e)}))

    @app.get("/google/callback")
    async def google_callback(code: str = "", state: str = "", error: str = ""):
        from fastapi.responses import RedirectResponse
        if error or not code:
            return RedirectResponse("/google?" + urlencode({"error": f"Google: {error or 'sin codigo'}"}))
        try:
            await estado.google.completar(code, state)
        except ErrorGoogle as e:
            return RedirectResponse("/google?" + urlencode({"error": str(e)}))
        return RedirectResponse("/google?" + urlencode({"ok": "Listo, cuenta conectada."}))

    @app.post("/google/desconectar")
    async def google_desconectar():
        from fastapi.responses import RedirectResponse
        estado.google.desconectar()
        return RedirectResponse("/google", status_code=303)

    @app.post("/google/codigo")
    async def google_codigo(datos: dict = Body(...)):
        # El telefono (ya vinculado, con token) manda el codigo de la cuenta de Google que tiene iniciada
        try:
            await estado.google.completar_desde_telefono(str(datos.get("codigo", "")), datos.get("correo"))
        except ErrorGoogle as e:
            raise HTTPException(400, str(e))
        return estado.google.estado()

    @app.post("/google/desconectar_app")
    async def google_desconectar_app():
        estado.google.desconectar()
        return estado.google.estado()

    @app.get("/google/estado")
    async def google_estado():
        return {**estado.google.estado(),
                "herramientas": [e["function"]["name"] for e in estado.herramientas.esquemas()]}

    @app.post("/mantenimiento")
    async def mantenimiento_ya():
        return await mantenimiento.ejecutar(cfg, estado.mem, estado.asistente)

    # ------------------------------------------------------------------ app Android
    def _apk():
        ruta = cfg.carpeta / "app" / "HaloStack.apk"
        return ruta if ruta.is_file() else None

    def _version_apk() -> int:
        try:
            return int((cfg.carpeta / "app" / "version.txt").read_text().strip())
        except Exception:
            return 0

    @app.get("/app/version")
    async def app_version():
        return {"version": _version_apk(), "disponible": _apk() is not None}

    @app.post("/app/revisar")
    async def app_revisar():
        """Busca ya en GitHub si hay una app nueva (lo hace solo cada 3 horas)."""
        try:
            nueva = await version_app.revisar(cfg, estado.avisar)
        except Exception as e:
            return {"version": _version_apk(), "nueva": None, "error": str(e)[:200]}
        return {"version": _version_apk(), "nueva": nueva}

    @app.get("/app/HaloStack.apk")
    async def app_apk():
        ruta = _apk()
        if not ruta:
            raise HTTPException(404, "todavia no hay APK en la PC")
        return FileResponse(ruta, media_type="application/vnd.android.package-archive",
                            filename=f"HaloStack-{_version_apk()}.apk")

    @app.get("/app", response_class=HTMLResponse)
    async def app_pagina():
        v = _version_apk()
        boton = ('<a href="/app/HaloStack.apk" style="display:inline-block;padding:18px 28px;background:#2E7D6B;'
                 'color:#fff;border-radius:14px;font-size:20px;text-decoration:none">Descargar Halo Stack '
                 f'(version {v})</a>') if _apk() else "<p>Todavia no hay APK en la PC.</p>"
        return f"""<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Halo Stack</title>
<body style="font-family:system-ui;text-align:center;padding:40px 16px;background:#111;color:#eee">
<h2>Halo Stack para Android</h2>{boton}
<p style="color:#aaa;margin-top:24px">Al abrir el archivo, Android pedira permiso para instalar apps de esta fuente.</p>
</body></html>"""

    # ------------------------------------------------------------------ vincular
    @app.get("/emulador", response_class=HTMLResponse)
    async def pagina_emulador(request: Request):
        """Lentes virtuales: lo que ve y oye el celular, la pantalla de Halo simulada y lo que Halo hace.
        Desde esta PC se abre sin mas; desde otro equipo (la web a distancia) pasa por el token como todo lo demas."""
        return HTMLResponse((Path(__file__).parent / "emulador.html").read_text(encoding="utf-8"))

    from .apps_lentes import ErrorApp

    async def _pagina_pide(d: dict, enviar):
        """Lo que se maneja desde la pagina del emulador: las apps de los lentes y los objetos reconocidos."""
        t = d.get("t")
        if t == "apps_lista":
            r = await asyncio.to_thread(estado.apps.lista)
            await enviar({"t": "apps_lista", "apps": [{k: a[k] for k in ("id", "nombre", "activa", "error", "espera_programa")}
                                                      for a in r["apps"]]})
        elif t == "app_correr":
            await estado.apps.correr(str(d.get("id") or ""))
        elif t == "app_parar":
            await estado.apps.parar()
        elif t == "app_evento":
            if d.get("tipo") in ("toque", "doble", "largo", "golpe"):
                await estado.apps.evento({"t": "tocar", "tipo": d["tipo"]})
        elif t == "obj_poner":
            await estado.objetos.poner(d.get("activa"), d.get("recordar"))
        elif t == "obj_lista":
            await enviar({"t": "obj_lista", "cosas": await asyncio.to_thread(estado.objetos.lista)})
        elif t == "obj_foto":
            f = await asyncio.to_thread(estado.objetos.foto, int(d.get("id") or 0))
            await enviar({"t": "obj_foto", "id": d.get("id"),
                          "jpeg": base64.b64encode(f.read_bytes()).decode() if f else ""})
        elif str(t).startswith("pap_"):
            p = estado.papeles
            if t == "pap_poner":
                await asyncio.to_thread(p.poner, bool(d.get("activa")))
            elif t == "pap_leer":
                foto = str(d.get("jpeg") or "")  # tomada o subida desde la pagina; sin ella, lo que ve la camara
                if len(foto) > 12_000_000:
                    raise ErrorApp("La foto es muy grande")
                await p.leer_ahora(foto=base64.b64decode(foto) if foto else None)
            elif t == "pap_borrar":
                await asyncio.to_thread(p.borrar, int(d.get("id") or 0))
            await enviar({"t": "pap_lista", "papeles": await asyncio.to_thread(p.lista)})
            await p._decir()
        elif t == "sub_poner":
            await estado.subtitulos.poner(bool(d.get("activa")))
        elif str(t).startswith("casa_"):
            c = estado.casa
            try:
                if t == "casa_empezar":
                    if d.get("nombre"):
                        await asyncio.to_thread(c.entrar, str(d["nombre"]))
                    await estado._recorrido(not d.get("nombre"))
                elif t == "casa_terminar":
                    await estado._fin_recorrido()
                elif t == "casa_borrar":
                    await asyncio.to_thread(c.borrar, int(d.get("id") or 0))
            except ValueError as e:
                raise ErrorApp(str(e)) from None
            await c.decir()
        elif t == "obj_ensenar":  # tocaste una cosa en la imagen y dijiste que es
            j = str(d.get("jpeg") or estado.emulador.ultimo_cuadro or "")
            caja = [min(1., max(0., float(x))) for x in d.get("caja") or []]
            punto = [min(1., max(0., float(x))) for x in d.get("punto") or []] or None
            if not j or len(j) > 2_000_000 or len(caja) not in (0, 4) or (punto and len(punto) != 2):
                raise ErrorApp("No hay imagen de la cámara")
            try:
                n = await estado.objetos.ensenar_aqui(str(d.get("nombre") or ""), base64.b64decode(j), punto=punto, caja=caja or None)
            except ValueError as e:
                raise ErrorApp(str(e)) from None
            await enviar({"t": "obj_aprendido", "nombre": n})
        elif str(t).startswith("apr_"):
            a = estado.aprender
            try:
                if t == "apr_poner":
                    await asyncio.to_thread(a.poner, d.get("activa"), d.get("claude"))
                    if d.get("activa") and not estado.objetos.activa:
                        await estado.objetos.poner(activa=True)
                elif t == "apr_ensenar":
                    await asyncio.to_thread(a.ensenar, int(d["id"]), str(d.get("nombre") or ""))
                elif t == "apr_organizar":
                    await enviar({"t": "apr_dicho", "texto": (await a.organizar(pedido=True))["texto"]})
                elif t == "apr_unir":
                    await asyncio.to_thread(a.unir_varias, [int(x) for x in d["ids"]][:60], str(d.get("nombre") or ""))
                elif t == "apr_sacar":
                    await asyncio.to_thread(a.sacar_fotos, int(d["id"]), [int(x) for x in d["vistas"]][:40])
                elif t == "apr_descartar":
                    await asyncio.to_thread(a.descartar, int(d["id"]))
                elif t == "apr_borrar":
                    await asyncio.to_thread(a.borrar, int(d["id"]))
                elif t == "apr_rebuscar":
                    await enviar({"t": "apr_dicho", "texto": (await a.rebuscar(int(d["id"])))["texto"]})
                elif t == "apr_completo":
                    await asyncio.to_thread(a.marcar_completo, int(d["id"]))
                elif t == "apr_preguntar":
                    await a.identificar(todas=True)
                elif t == "apr_entrenar":
                    await estado.entrenar_ojos()
            except ValueError as e:
                raise ErrorApp(str(e)) from None
            cual = d.get("lista") if d.get("lista") in ("pendientes", "identificada") else "pendientes"
            if t != "apr_poner":
                def armar():
                    r = a.lista(cual, min(300, max(24, int(d.get("tope") or 24))))
                    for g in r:
                        g["vistas"] = [int(x.split(".")[0]) for x in g["archivos"]]
                        g["fotos"] = [base64.b64encode(a.recorte(x)).decode() for x in g.pop("archivos")]
                    return r
                await enviar({"t": "apr_lista", "lista": cual, "cosas": await asyncio.to_thread(armar), "nombres": await asyncio.to_thread(a.nombres)})
            await a._decir()
        elif str(t).startswith("ens_"):
            e = estado.ensenar
            if t == "ens_empezar":
                e.empezar(str(d.get("nombre") or ""))
            elif t == "ens_parar":
                e.parar()
            elif t == "ens_foto":  # la imagen que se ve ahora
                if not estado.emulador.ultimo_cuadro:
                    raise ErrorApp("No hay imagen de la cámara")
                await asyncio.to_thread(e.agregar, base64.b64decode(estado.emulador.ultimo_cuadro), str(d.get("nombre") or ""))
            elif t == "ens_subir":
                await asyncio.to_thread(e.agregar, base64.b64decode(str(d.get("jpeg") or "")), str(d.get("nombre") or ""), "subida")
            elif t == "ens_revisar" and d.get("id"):
                await asyncio.to_thread(e.revisar, str(d["id"]), str(d.get("estado")))
            elif t == "ens_borrar":
                await asyncio.to_thread(e.borrar, str(d.get("id") or ""))
            if t in ("ens_siguiente", "ens_revisar", "ens_borrar"):
                s = await asyncio.to_thread(e.siguiente)
                await enviar({"t": "ens_revisar", "id": s["id"] if s else "", "cajas": s["cajas"] if s else [],
                              "jpeg": base64.b64encode(s["archivo"].read_bytes()).decode() if s else ""})
            await estado.emulador.difundir({"t": "ens_estado", **await asyncio.to_thread(e.estado)})
        elif t == "obj_olvidar":
            await asyncio.to_thread(estado.objetos.olvidar, int(d["id"]))
            await enviar({"t": "obj_lista", "cosas": await asyncio.to_thread(estado.objetos.lista)})

    # ------------------------------------------------------------------ apps para los lentes
    async def _app(f, *a):
        try:
            r = f(*a)
            return await r if asyncio.iscoroutine(r) else r
        except ErrorApp as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/lentes/apps")
    async def apps_lista():
        r = await asyncio.to_thread(estado.apps.lista)
        return {**r, "apps": estado.apps_de_halo() + r["apps"]}

    @app.post("/lentes/apps/importar")
    async def apps_importar(request: Request, nombre: str = "app.haloapp", ruta: str = ""):
        datos = bytearray()
        async for trozo in request.stream():
            datos += trozo
            if len(datos) > 60_000_000:
                raise HTTPException(413, "El archivo pasa de 60 MB.")
        return await _app(lambda: asyncio.to_thread(estado.apps.importar, Path(nombre).name[:120], bytes(datos),
                                                    "archivo", ruta[:300]))

    @app.post("/lentes/apps/github")
    async def apps_github(d: dict):
        return await _app(estado.apps.importar_github, str(d.get("url") or "")[:500], str(d.get("ruta") or "")[:300])

    @app.post("/lentes/apps/nueva")
    async def apps_nueva(d: dict):
        return await _app(lambda: asyncio.to_thread(estado.apps.crear, str(d.get("nombre") or "")))

    @app.post("/lentes/apps/recuperar")
    async def apps_recuperar(d: dict):
        return await _app(lambda: asyncio.to_thread(estado.apps.recuperar, str(d.get("id") or "")))

    @app.post("/lentes/apps/parar")
    async def apps_parar():
        await estado.apps.parar()
        return estado.apps.estado()

    @app.get("/lentes/apps/{id_}/codigo")
    async def apps_codigo(id_: str, archivo: str = "main.lua"):
        return {"archivo": archivo, "texto": await _app(lambda: asyncio.to_thread(estado.apps.codigo, id_, archivo))}

    @app.post("/lentes/apps/{id_}/codigo")
    async def apps_guardar(id_: str, d: dict):
        return await _app(lambda: asyncio.to_thread(estado.apps.guardar_codigo, id_, str(d.get("archivo") or "main.lua"),
                                                    str(d.get("texto") or "")))

    @app.get("/lentes/apps/{id_}/exportar")
    async def apps_exportar(id_: str):
        nombre, datos = await _app(lambda: asyncio.to_thread(estado.apps.exportar, id_))
        return Response(datos, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{nombre}"'})

    @app.post("/lentes/apps/{id_}/correr")
    async def apps_correr(id_: str):
        if id_.startswith("halo."):
            return await _app(estado.poner_app_de_halo, id_, True)
        return await _app(estado.apps.correr, id_)

    @app.post("/lentes/apps/{id_}")
    async def apps_cambiar(id_: str, d: dict):
        if id_.startswith("halo.") and "activa" in d:
            return await _app(estado.poner_app_de_halo, id_, bool(d["activa"]))
        if d.get("activa") is False and estado.apps.corriendo == id_:
            await estado.apps.parar()
        return await _app(lambda: asyncio.to_thread(estado.apps.cambiar, id_, d))

    @app.delete("/lentes/apps/{id_}")
    async def apps_quitar(id_: str):
        if estado.apps.corriendo == id_:
            await estado.apps.parar()
        return {"quitada": await _app(lambda: asyncio.to_thread(estado.apps.quitar, id_))}

    # ------------------------------------------------------------------ objetos que ve la camara
    @app.get("/objetos")
    async def objetos_ver():
        return {**estado.objetos.estado(), "cosas": await asyncio.to_thread(estado.objetos.lista), "videos": estado.videos.estado(),
                "revision": estado.revision.ultima()}

    @app.post("/objetos/video")
    async def objetos_video(request: Request, nombre: str = "", parte: str = ""):
        """Un video (o foto) grabado con el celular para ensenarle. Va directo al disco: puede pesar gigas."""
        import shutil as _sh
        try:
            ruta = estado.videos.ruta_para(nombre, parte)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        tmp, van = ruta.with_suffix(".sube"), 0
        try:
            if _sh.disk_usage(cfg.carpeta).free < int(request.headers.get("content-length") or 0) + 5 * 2**30:
                raise HTTPException(507, "No hay espacio en la PC para ese video")
            with tmp.open("wb") as f:
                async for trozo in request.stream():
                    van += len(trozo)
                    if van > 8 * 2**30:
                        raise HTTPException(413, "El video pasa de 8 GB: grábalo en partes")
                    await asyncio.to_thread(f.write, trozo)
            if van < 5000:
                raise HTTPException(400, "El archivo llegó vacío")
            tmp.replace(ruta)
        finally:
            tmp.unlink(missing_ok=True)
        return estado.videos.agregar(ruta, nombre)

    @app.post("/objetos/revisar")
    async def objetos_revisar(d: dict):
        """La limpieza y el chequeo de lo aprendido (guarda copia antes)."""
        return await asyncio.to_thread(estado.revision.revisar, bool(d.get("a_fondo")))

    @app.post("/objetos/{id_}")
    async def objetos_corregir(id_: int, d: dict):
        try:
            return await asyncio.to_thread(estado.objetos.corregir, id_, str(d.get("nombre") or ""))
        except ValueError as e:
            raise HTTPException(404, str(e)) from None

    @app.post("/objetos")
    async def objetos_poner(d: dict):
        return await estado.objetos.poner(d.get("activa"), d.get("recordar"))

    @app.get("/objetos/{id_}/foto")
    async def objetos_foto(id_: int):
        f = await asyncio.to_thread(estado.objetos.foto, id_)
        if f is None:
            raise HTTPException(404, "no existe")
        return FileResponse(f, media_type="image/jpeg")

    @app.delete("/objetos/{id_}")
    async def objetos_olvidar(id_: int):
        return {"olvidadas": await asyncio.to_thread(estado.objetos.olvidar, id_)}

    @app.delete("/objetos")
    async def objetos_olvidar_todo():
        return {"olvidadas": await asyncio.to_thread(estado.objetos.olvidar)}

    @app.post("/interno/ensenar/marcar")
    async def interno_ensenar_marcar(request: Request, d: dict):
        """Guarda las cajas propuestas para las fotos del usuario; quedan "por revisar" hasta que el diga que si."""
        _solo_esta_pc(request)
        try:
            n = await asyncio.to_thread(estado.ensenar.marcar, d.get("marcas") or {}, str(d.get("quien") or ""))
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(400, str(e)) from None
        await estado.emulador.difundir({"t": "ens_estado", **await asyncio.to_thread(estado.ensenar.estado)})
        return {"marcadas": n, **await asyncio.to_thread(estado.ensenar.estado)}

    @app.post("/interno/objetos/examen")
    async def interno_objetos_examen(request: Request):
        """El reconocedor en uso, con las fotos de vision/medir: que ve en cada una y cuanto tarda."""
        _solo_esta_pc(request)
        from .objetos import nombre_es
        o = estado.objetos
        await o.preparar()
        filas, juntos, ms, ms_juntos = {}, {}, [], []
        for f in sorted((cfg.carpeta / "vision" / "medir").glob("*.jpg"))[:100]:
            if f.name.startswith("hoja"):
                continue
            t0 = time.perf_counter()
            if o.buscador is not None:
                filas[f.stem] = [[v["n"], v["p"]] for v in await asyncio.to_thread(o.buscador.mirar, f.read_bytes(), .15)]
            ms.append(round((time.perf_counter() - t0) * 1000))
            o._busco, t0 = 0.0, time.perf_counter()
            juntos[f.stem] = [[nombre_es(v["n"]), v["p"]] for v in await asyncio.to_thread(o.reconocer, f.read_bytes())]
            ms_juntos.append(round((time.perf_counter() - t0) * 1000))
        o._halladas = []
        gpu, grande = bool(o.buscador and o.buscador.en_gpu), bool(getattr(o.detector, "en_gpu", False))
        if not o.activa:
            o._soltar()
        return {"filas": filas, "ms": ms, "gpu": gpu, "juntos": juntos, "ms_juntos": ms_juntos, "grande": grande}

    @app.post("/interno/objetos/pregunta")
    async def interno_objetos_pregunta(request: Request, d: dict):
        """Preguntas sueltas con cosas vistas de mentira, en una carpeta temporal y sin guardar nada."""
        _solo_esta_pc(request)
        import tempfile

        from .objetos import Objetos
        o, salida = Objetos(Path(tempfile.mkdtemp())), []
        for v in d.get("vistos") or []:
            v = {"p": .9, **v}
            o._anotar([v, *(v.get("junto") or [])], b"", True)
        antes, estado.asistente.objetos = estado.asistente.objetos, o
        try:
            for q in (d.get("preguntas") or [])[:8]:
                t0, fin, primero = time.perf_counter(), {}, None
                async for ev in estado.asistente.responder(str(q), origen="prueba"):
                    if ev["t"] == "delta" and primero is None:
                        primero = round(time.perf_counter() - t0, 1)
                    fin = ev if ev["t"] == "fin" else fin
                salida.append([q, fin.get("texto"), fin.get("proveedor"), primero, round(time.perf_counter() - t0, 1)])
        finally:
            estado.asistente.objetos = antes
            o.cerrar()
        return salida

    @app.post("/interno/subtitulos/medir")
    async def interno_subtitulos_medir(request: Request, d: dict):
        """Mide los subtitulos con frases inventadas dichas por una voz de Microsoft (inglesa o la que se pida), a la velocidad real
        de una conversacion. No toca lo que esta en la pantalla ni guarda nada."""
        _solo_esta_pc(request)
        import tempfile

        import edge_tts
        import miniaudio

        from .subtitulos import Subtitulos
        salida = []
        for voz, frase in (d.get("frases") or [])[:12]:
            mp3 = bytearray()
            async for c in edge_tts.Communicate(str(frase)[:400], str(voz)).stream():
                if c.get("type") == "audio":
                    mp3.extend(c["data"])
            a = await asyncio.to_thread(miniaudio.decode, bytes(mp3), output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=16000)
            pcm = (np.frombuffer(a.samples.tobytes(), np.int16) * float(d.get("volumen") or 1)).astype(np.int16)
            pcm = np.concatenate([pcm, np.zeros(24000, np.int16)])
            pcm = (pcm + np.random.default_rng(1).normal(0, float(d.get("ruido") or 20), len(pcm))).clip(-32768, 32767).astype(np.int16).tobytes()
            visto, t0 = [], time.perf_counter()

            async def anotar(x, visto=visto, t0=t0):
                if x["t"] == "sub_texto" and x["texto"]:
                    visto.append([round(time.perf_counter() - t0, 2), x["final"], x["texto"], x["ms"]])
            s = Subtitulos(Path(tempfile.mkdtemp()), estado.whisper.oir_ingles, anotar)
            s.activa = True
            await estado.whisper.precargar()
            for i in range(0, len(pcm), 3200):
                await asyncio.sleep(max(0, i / 32000 - (time.perf_counter() - t0)))
                s.llego(pcm[i:i + 3200])
            await asyncio.sleep(1.5)
            s.activa = False
            salida.append({"dijo": frase, "segundos": round(len(pcm) / 32000 - 1.5, 1), "primero_s": visto[0][0] if visto else None,
                           "quedo": visto[-1][2] if visto else "", "pasos": visto if d.get("pasos") else len(visto),
                           "ms": round(sum(v[3] for v in visto) / len(visto)) if visto else None})
        return {"frases": salida, "modelo": estado.whisper.descripcion}

    @app.post("/interno/papeles/leer")
    async def interno_papeles_leer(request: Request, d: dict):
        """Lee una foto de vision/medir como si la mostraran a la camara, en una carpeta temporal. claude: con la cuenta de trabajo."""
        _solo_esta_pc(request)
        import tempfile

        from .papeles import Papeles
        p = Papeles(Path(tempfile.mkdtemp()))
        if d.get("claude"):
            p.preguntar_claude = estado.papeles.preguntar_claude
        foto = await asyncio.to_thread((cfg.carpeta / "vision" / "medir" / Path(str(d.get("foto"))).name).read_bytes)
        t0 = time.perf_counter()
        r = await asyncio.to_thread(p.lector.leer, foto)
        t1 = time.perf_counter()
        papel = await p.leer_ahora(foto=foto)
        t2 = time.perf_counter()
        antes, estado.asistente.papeles = estado.asistente.papeles, p
        salida = []
        try:
            for q in (d.get("preguntas") or [])[:6]:
                t3, fin = time.perf_counter(), {}
                async for ev in estado.asistente.responder(str(q), origen="prueba"):
                    fin = ev if ev["t"] == "fin" else fin
                salida.append([q, fin.get("texto"), fin.get("proveedor"), round(time.perf_counter() - t3, 1)])
        finally:
            estado.asistente.papeles = antes
            p.cerrar()
        return {"ocr": r["texto"][:3000], "letras": r["letras"], "confianza": round(r["confianza"], 2), "ocr_s": round(t1 - t0, 1),
                "leer_s": round(t2 - t1, 1), "aviso": p.aviso, "papel": papel, "respuestas": salida}

    @app.post("/interno/aprender/huellas")
    async def interno_aprender_huellas(request: Request, d: dict):
        """Cuanto se parecen los recortes de las fotos publicas entre si, con cada modelo de huellas: la misma cosa (movida,
        girada, con otra luz y mas borrosa) contra cosas de otras fotos."""
        _solo_esta_pc(request)
        from .aprender import Aprender, Huellas
        from .objetos import nombre_es
        o = estado.objetos
        await o.preparar()

        def medir():
            import io

            import numpy as np
            from PIL import Image, ImageEnhance
            una, dos, quien = [], [], []
            for f in sorted((cfg.carpeta / "vision" / "medir").glob("*.jpg"))[:60]:
                if f.name.startswith("hoja"):
                    continue
                j, o._busco = f.read_bytes(), 0.0
                im = Image.open(io.BytesIO(j)).convert("RGB")
                for c in Aprender.candidatas(o.reconocer(j, .12)):
                    x, y, w, h = c["caja"]
                    girada = im.rotate(12, center=((x + w / 2) * im.width, (y + h / 2) * im.height), resample=Image.BICUBIC, fillcolor=(120, 115, 110))
                    otra = [min(.98, max(0, x + w * .07)), min(.98, max(0, y - h * .07)), w, h]
                    r = ImageEnhance.Brightness(Aprender._recortar(None, girada, otra)).enhance(.7)
                    r = r.resize((max(8, r.width // 2), max(8, r.height // 2)), Image.BILINEAR)
                    una.append(Aprender._recortar(None, im, c["caja"]))
                    dos.append(r)
                    quien.append([f.stem, nombre_es(c["n"]), c["p"]])
            salida = {"cosas": quien}
            for modelo in d.get("modelos") or ["dinov2-small"]:
                hu = Huellas(cfg.carpeta / "vision", modelo)
                hu.calcular(una[:1])
                t0 = time.perf_counter()
                hu.calcular(una[:6])
                ms = round((time.perf_counter() - t0) * 1000)
                a0, b0 = (np.concatenate([hu.calcular(x[i:i + 16]) for i in range(0, len(x), 16)]) for x in (una, dos))
                m = a0.shape[1] // 2
                for que, corte, k2 in (("cls", slice(0, m), 2), ("resto", slice(m, None), 2), ("todo", slice(None), 1)):
                    a, b = a0[:, corte] * k2 ** .5, b0[:, corte] * k2 ** .5
                    igual, s = (a * b).sum(1), a @ a.T
                    distinta = np.array([[q[0] != p[0] for p in quien] for q in quien])
                    pares = sorted(((float(s[i, k]), int(i), int(k)) for i, k in zip(*np.where(np.triu(distinta)))), reverse=True)
                    salida[f"{modelo} {que}"] = {"ms_6": ms, "igual": [round(float(np.percentile(igual, q)), 3) for q in (5, 10, 25, 50, 75)],
                                                 "distintas": [[round(v, 3), i, k] for v, i, k in pares[:40]],
                                                 "reconoce": {str(u): round(float((igual >= u).mean()), 2) for u in (.5, .55, .6, .65, .7, .75, .8, .85, .9)}}
                hu.soltar()
            (cfg.carpeta / "vision" / "medir" / "huellas.json").write_text(json.dumps(salida), "utf-8")
            return salida
        r = await asyncio.to_thread(medir)
        o._halladas = []
        if not o.activa:
            o._soltar()
        return r

    @app.post("/interno/aprender/examen")
    async def interno_aprender_examen(request: Request, d: dict):
        """El modo entrenamiento con las fotos publicas de vision/medir, en una carpeta aparte y, solo si se pide, UNA hoja a
        la cuenta de Claude de trabajo."""
        _solo_esta_pc(request)
        from .aprender import Aprender
        from .objetos import afirmable, nombre_es
        o, raiz = estado.objetos, cfg.carpeta / "vision" / "medir" / ("examen-" + time.strftime("%H%M%S"))
        await o.preparar()
        a = Aprender(raiz, huellas=estado.aprender.huellas)
        a.preguntar_claude = estado._claude_mira if d.get("claude") else None

        def recoger():
            ms = []
            for f in sorted((cfg.carpeta / "vision" / "medir").glob("*.jpg"))[:60]:
                if f.name.startswith("hoja"):
                    continue
                j, o._busco = f.read_bytes(), 0.0
                vistos = o.reconocer(j, .12)
                t0 = time.perf_counter()
                a.mirar(j, vistos, nombre_es, afirmable)
                ms.append(round((time.perf_counter() - t0) * 1000))
            return {"ms": ms, "carpeta": raiz.name}
        r = await asyncio.to_thread(recoger)
        if d.get("claude"):
            t0 = time.perf_counter()
            r["hechas"] = await a.identificar()
            r["claude_s"] = round(time.perf_counter() - t0, 1)
        if d.get("entrenar"):
            def probar():
                for g in a.lista("pendientes", 200):
                    if g["idea"]:
                        a.ensenar(g["id"], g["idea"])
                imagenes = lambda: sum(f.stat().st_size for f in a.raiz.rglob("*.jpg"))  # noqa: E731
                antes, t0 = imagenes(), time.perf_counter()
                return {**a.entrenar(), "s": round(time.perf_counter() - t0, 2), "kb_antes": antes // 1024, "kb_despues": imagenes() // 1024,
                        "kb_base": (a.raiz / "aprender.db").stat().st_size // 1024}
            r["entreno"] = await asyncio.to_thread(probar)
        r["estado"], r["pendientes"], r["identificadas"] = a.estado(), a.lista("pendientes", 60), a.lista("identificada", 60)
        a.cerrar()
        o._halladas = []
        if not o.activa:
            o._soltar()
        return r

    @app.post("/interno/objetos/medir")
    async def interno_objetos_medir(request: Request, d: dict):
        """Compara detectores con las mismas fotos (solo desde esta PC); el resultado queda en vision/medir."""
        _solo_esta_pc(request)
        uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
        carpeta = cfg.carpeta / "vision" / "medir"
        carpeta.mkdir(parents=True, exist_ok=True)
        fotos = [{"id": re.sub(r"[^a-z0-9-]", "", str(f.get("id"))), "url": str(f.get("url"))} for f in d.get("fotos", [])][:80]
        if fotos and not all(f["id"] and f["url"].startswith("https://") for f in fotos):
            raise HTTPException(400, "cada foto necesita id y un enlace https")
        if fotos:
            (carpeta / "fotos.json").write_text(json.dumps(fotos), "utf-8")
        with open(carpeta / "medir.log", "w", encoding="utf-8") as log_f:
            await asyncio.create_subprocess_exec(
                uv, "run", "--no-project", "--python", "3.12", "--with", "torch", "--with", "torchvision", "--with",
                "transformers", "--with", "timm", "--with", "scipy", "--with", "pillow", "--with", "httpx", "--index",
                "https://download.pytorch.org/whl/cu128", "python", str(Path(__file__).with_name("objetos_medir.py")),
                str(carpeta), stdout=log_f, stderr=log_f, cwd=str(carpeta), creationflags=0x08000000 if os.name == "nt" else 0)
        return {"ok": True, "fotos": len(fotos)}

    LENTAS = {"apr_organizar", "apr_preguntar", "apr_rebuscar", "apr_entrenar"}

    @app.websocket("/emulador/ws")
    async def ws_emulador(sock: WebSocket):
        ip = sock.client.host if sock.client else ""
        if pagina_ajena(sock.headers) or ip not in ("127.0.0.1", "::1", "testclient") and not (
                ip_permitida(ip, cfg["servidor"].get("acceso", "tailscale")) and token_ok(sock.query_params.get("token"))):
            await sock.close(code=4403)  # desde otro equipo: solo tus dispositivos y con el token
            return
        await sock.accept()
        envio = asyncio.Lock()

        async def enviar(d: dict):
            async with envio:
                await sock.send_text(json.dumps(d, ensure_ascii=False))

        emu = estado.emulador
        enviar.cerrar = sock.close
        emu.agregar_pagina(enviar)
        try:
            await enviar(emu.resumen())
            if emu.ultimo_cuadro:
                await enviar({"t": "emu_cuadro", "jpeg": emu.ultimo_cuadro})
            if emu.hud:
                await enviar({"t": "emu_hud", "texto": emu.hud})
            await enviar({"t": "obj_estado", **estado.objetos.estado()})
            await enviar({"t": "app_estado", **estado.apps.estado()})
            await enviar({"t": "ens_estado", **await asyncio.to_thread(estado.ensenar.estado)})
            await enviar({"t": "sub_estado", **estado.subtitulos.estado()})
            await enviar({"t": "casa_estado", **await asyncio.to_thread(estado.casa.estado)})
            await enviar({"t": "pap_estado", **await asyncio.to_thread(estado.papeles.estado)})
            await enviar({"t": "apr_estado", **await asyncio.to_thread(estado.aprender.estado)})
            if estado.apps.ultimo_png:
                await enviar({"t": "app_cuadro", "png": estado.apps.ultimo_png})
            while True:
                d = json.loads(await sock.receive_text() or "{}")
                if d.get("t") == "pag_pinto":
                    await emu.pinto(enviar)
                    continue
                if d.get("t") == "pag_salud":  # como va la pagina en ese aparato: sirve para saber donde se traba
                    n = [min(99999, max(0, int(d.get(k) or 0))) for k in ("pintadas", "bloqueo", "edad")]
                    log.info("[lentes] pagina %s: %d imagenes pintadas en 10 s, bloqueo mayor %d ms, la ultima hace %d ms",
                             "en celular" if d.get("movil") else "en PC", *n)
                    continue
                if d.get("t") == "pag_ver":  # la pagina paso al fondo o volvio
                    (emu.ocultas.discard if d.get("ver") else emu.ocultas.add)(enviar)
                    continue
                if d.get("t") in ("emu_boton", "emu_modo", "emu_oir", "emu_detener"):  # boton, modo, silenciar, apagar
                    orden = {"t": d["t"], "tipo": int(d.get("tipo") or 1), "modo": str(d.get("modo") or "")[:20],
                             "activo": bool(d.get("activo", True))}
                    if d["t"] == "emu_detener":
                        emu.pide_detener = True
                    for cliente in list(estado.clientes):
                        with contextlib.suppress(Exception):
                            await cliente(orden)
                    continue
                if d.get("t") in LENTAS:  # tardan minutos: la pagina sigue atendida mientras (antes se paraba el video)
                    async def aparte(d=d):
                        try:
                            await _pagina_pide(d, enviar)
                        except Exception as e:  # noqa: BLE001
                            with contextlib.suppress(Exception):
                                await enviar({"t": "aviso", "texto": str(e)[:200]})
                    tarea = asyncio.create_task(aparte())
                    _TAREAS_LLAMADA.add(tarea)
                    tarea.add_done_callback(_TAREAS_LLAMADA.discard)
                    continue
                try:
                    await _pagina_pide(d, enviar)
                except ErrorApp as e:
                    await enviar({"t": "aviso", "texto": str(e)})
                except (WebSocketDisconnect, RuntimeError):
                    raise
                except Exception as e:  # noqa: BLE001 - un pedido malo no cierra la pagina
                    await enviar({"t": "aviso", "texto": f"No se pudo: {str(e)[:150]}"})
        except (WebSocketDisconnect, RuntimeError, ValueError):
            pass
        finally:
            emu.quitar_pagina(enviar)

    @app.get("/vincular", response_class=HTMLResponse)
    async def vincular():
        from .red import direcciones, qr_svg

        dirs = direcciones(cfg["servidor"]["puerto"])
        datos = "halostack://vincular?" + urlencode({"u": dirs[0] if dirs else "", "t": cfg["servidor"]["token"]})
        lista = "".join(f"<li><code>{d}</code></li>" for d in dirs) or "<li>Tailscale no esta conectado</li>"
        return f"""<!doctype html><html lang="es"><meta charset="utf-8"><title>Vincular Halo Stack</title>
<body style="font-family:system-ui;max-width:560px;margin:40px auto;text-align:center">
<h2>Vincular tu telefono</h2><p>Con la app <b>Halo Stack</b> ya instalada, apunta la <b>camara normal</b>
del telefono a este codigo y toca el enlace que aparece: la app se abre ya vinculada.<br>
<span style="color:#888">(Tambien sirve: app Halo Stack &rarr; Ajustes &rarr; Escanear codigo.)</span></p>{qr_svg(datos)}<p>Direcciones de esta PC:</p><ul style="list-style:none;padding:0">{lista}</ul>
<p style="color:#888">Token: <code>{cfg["servidor"]["token"]}</code></p></body></html>"""

    # ------------------------------------------------------------------ conversacion
    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        ip = sock.client.host if sock.client else ""
        if pagina_ajena(sock.headers) or not ip_permitida(ip, cfg["servidor"].get("acceso", "tailscale")) or not token_ok(
                sock.query_params.get("token")):
            log.warning("[ws] rechazado %s (%s)", ip, "token" if ip_permitida(
                ip, cfg["servidor"].get("acceso", "tailscale")) else "red no permitida")
            await sock.close(code=4401)
            return
        await sock.accept()
        motivo = (sock.query_params.get("motivo") or "")[:80]
        log.info("[ws] conectado %s (%d en linea)%s", ip, len(estado.clientes) + 1,
                 f" - volvio tras: {motivo}" if motivo else "")
        envio = asyncio.Lock()
        trabajos: dict[str, asyncio.Task] = {}
        audio: dict = {}

        async def enviar(d: dict):
            async with envio:
                await sock.send_text(json.dumps(d, ensure_ascii=False))

        estado.clientes.add(enviar)

        async def latido(id_: str):
            """La app da la conexion por muerta si en 12 s no llega nada de una pregunta (y la reenvia). Una
            investigacion larga (Claude buscando en Discord) puede tardar mas sin decir nada: se avisa al
            instante que llego y luego cada 10 s que se sigue trabajando. La app ignora estos avisos en pantalla."""
            with contextlib.suppress(Exception):
                await enviar({"t": "recibido", "id": id_})
                while True:
                    await asyncio.sleep(10)
                    tarea = trabajos.get(id_)
                    if tarea is None or tarea.done():
                        return
                    await enviar({"t": "pensando", "id": id_})

        def _con_espejo(enviar_, virtual: bool):
            """Lo que se le contesta a los lentes virtuales tambien va a la pagina del emulador en la PC."""
            if not virtual:
                return enviar_

            async def ambos(d: dict):
                await enviar_(d)
                await estado.emulador.espejo(d)
            return ambos

        async def atender(id_: str, pregunta: str, foto: bytes | None, origen: str, prov: str | None,
                          voz: bool = False, archivos: list[tuple[str, bytes]] | None = None,
                          subidos: list[tuple[str, bytes]] | None = None, virtual: bool = False):
            env = _con_espejo(enviar, virtual)
            # con voz=True la PC tambien habla: cada frase se sintetiza (Kokoro) apenas se completa
            # y se manda como audio; al final llega "audio_fin".
            t_atender = time.perf_counter()
            cola: asyncio.Queue | None = asyncio.Queue() if voz else None
            locutor = None
            if cola is not None:
                async def hablar():
                    n = 0
                    fin = False
                    while not fin and (frase := await cola.get()) is not None:
                        # lo que llego mientras sonaba lo anterior se dice de corrido (una sola sintesis):
                        # la voz fluye con su entonacion natural en vez de ir pedazo por pedazo
                        while not cola.empty() and len(frase) < 400:
                            otra = cola.get_nowait()
                            if otra is None:
                                fin = True
                                break
                            frase = f"{frase} {otra}"
                        try:
                            # cada trozo se manda apenas llega (Gemini en streaming): empieza a sonar antes
                            primero = True
                            async for pcm in estado.habla.flujo(frase):
                                await env({"t": "audio", "id": id_, "n": n, "tasa": 24000,
                                              "texto": frase if primero else "",
                                              "pcm": base64.b64encode(pcm).decode()})
                                n += 1
                                primero = False
                        except Exception as e:
                            log.warning("[habla] %s", e)
                            continue
                    await env({"t": "audio_fin", "id": id_, "n": n})
                locutor = asyncio.create_task(hablar())
            frases = Frases()
            if foto and origen == "halo" and estado.objetos.activa:
                estado.objetos.llego(foto, forzar=True)  # las fotos de los lentes tambien cuentan
            try:
                adjunto = None
                if archivos or subidos:  # PDF, Word, Excel, texto, fotos (uno o varios): se guardan y se leen
                    for nombre_a, datos_a in archivos or []:
                        await asyncio.to_thread(guardar_adjunto, nombre_a, datos_a)
                    todos = (archivos or []) + (subidos or [])  # los subidos por HTTP ya estan guardados
                    peso = sum(len(d) for _, d in todos)
                    if len(todos) > 1 or peso > 5 * 1048576:
                        cuantos = f"tus {len(todos)} archivos" if len(todos) > 1 else "el archivo"
                        await env({"t": "delta", "id": id_, "texto": f"Leo {cuantos}… "})
                    adjunto, foto_a = await estado.asistente.preparar_archivos(todos, origen)
                    foto = foto or foto_a
                eventos = estado.asistente.responder(pregunta, foto, origen, prov, adjunto)
                if origen == "llamada":
                    eventos = con_tope_de_llamada(eventos, pregunta, estado.proactivo.avisar)
                async for ev in eventos:
                    if ev.get("t") == "fin":
                        quien = cuentas.nombre_cuenta(cfg["proveedores"].get(ev.get("proveedor") or "", {}))
                        log.info("[respuesta] %s%s %s %s ms (primera palabra %s ms)", ev.get("proveedor"),
                                 f" [{quien}]" if quien else "", ev.get("auto") or "", ev.get("ms"),
                                 ev.get("ms_primer"))
                    await env({**ev, "id": id_})
                    if ev.get("t") == "fin":  # el chat de los otros dispositivos se actualiza
                        lanzar(estado.avisar("chat", excepto=enviar, origen=origen))
                    if cola is not None:
                        if ev.get("t") == "delta":
                            for f in frases.agregar(ev["texto"]):
                                cola.put_nowait(f)
                        elif ev.get("t") == "fin":
                            for f in frases.resto():
                                cola.put_nowait(f)
                if cola is not None:
                    cola.put_nowait(None)
                    await locutor
            except asyncio.CancelledError:
                log.info("[respuesta] cancelada (%s) a los %.1f s", origen, time.perf_counter() - t_atender)
                if locutor:
                    locutor.cancel()
                await env({"t": "cancelado", "id": id_})
            except Exception as e:
                log.warning("[respuesta] fallo (%s): %s", origen, str(e)[:300])
                if locutor:
                    locutor.cancel()
                await env({"t": "error", "id": id_, "mensaje": str(e) or e.__class__.__name__})
            finally:
                trabajos.pop(id_, None)

        async def atender_audio(id_: str, pcm: bytes, foto, origen, prov, voz: bool = False, virtual: bool = False):
            env = _con_espejo(enviar, virtual)
            try:
                t0 = time.perf_counter()
                texto = await estado.whisper.transcribir(pcm)
                incompleta = bool(texto) and origen == "llamada" and bool(INCOMPLETA.search(texto))
                await env({"t": "transcripcion", "id": id_, "texto": texto, "incompleta": incompleta,
                              "ms": int((time.perf_counter() - t0) * 1000)})
                if virtual and not foto and estado.subtitulos.activa and es_ingles(texto) and not re.search(r"\bhalo\b", texto, re.I):
                    texto = ""  # es otra persona hablando en ingles: se subtitula, no se le contesta
                if not texto and not foto:
                    await env({"t": "fin", "id": id_, "texto": "", "proveedor": "", "ms": 0})
                    if voz:
                        await env({"t": "audio_fin", "id": id_, "n": 0})
                    return
                if incompleta:
                    await asyncio.sleep(0.8)  # si sigues hablando, el telefono cancela y junta las dos partes
                await atender(id_, texto or "¿Qué estoy viendo?", foto, origen, prov, voz, virtual=virtual)
            except asyncio.CancelledError:
                await env({"t": "cancelado", "id": id_})
            except Exception as e:
                await env({"t": "error", "id": id_, "mensaje": f"voz: {e}"})
            finally:
                trabajos.pop(id_, None)

        await enviar({"t": "hola", "version": VERSION, "voz_pc": estado.habla.disponible, **cfg.publico()})
        try:
            while True:
                msg = await sock.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    if audio and len(audio["pcm"]) < MAX_AUDIO:
                        audio["pcm"] += msg["bytes"]
                    continue
                d = json.loads(msg.get("text") or "{}")
                t, id_ = d.get("t"), str(d.get("id", ""))
                if str(t or "").startswith("emu_") and await estado.emulador.del_celular(d):
                    if estado.emulador.pide_detener:  # se pulso Detener sin conexion: se le dice ahora
                        await enviar({"t": "emu_detener"})
                    continue  # camara, microfono y pantalla de los lentes virtuales: a la pagina de la PC
                foto = base64.b64decode(d["foto"]) if d.get("foto") else None
                if t == "pregunta":
                    log.info("[pregunta] %s %s: %s", ip, d.get("origen", "telefono"),
                             str(d.get("texto", ""))[:80].replace("\n", " "))
                    archivos = []
                    if d.get("archivo"):  # un solo archivo (apps viejas)
                        archivos.append((Path(str(d.get("archivo_nombre") or "archivo")).name[:120],
                                         base64.b64decode(d["archivo"])))
                    subidos = []
                    carpeta_adj = (cfg.carpeta / "adjuntos").resolve()
                    for ida in (d.get("subidos") or [])[:MAX_ARCHIVOS]:  # ya subidos por /adjuntos/subir
                        ruta_a = (carpeta_adj / Path(str(ida)).name).resolve()
                        if ruta_a.parent == carpeta_adj and ruta_a.is_file():
                            original = re.sub(r"^\d{4}-\d{2}-\d{2}_\d{6}_", "", ruta_a.name)
                            subidos.append((original, await asyncio.to_thread(ruta_a.read_bytes)))
                    for a in (d.get("archivos") or [])[:MAX_ARCHIVOS]:  # varios a la vez (apps viejas)
                        if isinstance(a, dict) and a.get("datos"):
                            archivos.append((Path(str(a.get("nombre") or "archivo")).name[:120],
                                             base64.b64decode(a["datos"])))
                    trabajos[id_] = asyncio.create_task(
                        atender(id_, d.get("texto", ""), foto, d.get("origen", "telefono"), d.get("proveedor"),
                                bool(d.get("voz")) and estado.habla.disponible, archivos, subidos))
                    lanzar(latido(id_))
                elif t == "audio_inicio":
                    estado.asistente.ocupado(d.get("origen", "halo"))  # empezaste a hablar: pausa el fondo
                    audio = {"id": id_, "pcm": bytearray(), "foto": foto, "origen": d.get("origen", "halo"),
                             "proveedor": d.get("proveedor"), "voz": bool(d.get("voz")) and estado.habla.disponible,
                             "virtual": bool(d.get("virtual"))}
                    if audio["virtual"]:
                        lanzar(estado.emulador.difundir(
                            {"t": "emu_pregunta", "id": id_, "foto": d.get("foto") or ""}))
                elif t == "audio_fin" and audio:
                    a, audio = audio, {}
                    trabajos[a["id"]] = asyncio.create_task(
                        atender_audio(a["id"], bytes(a["pcm"]), a["foto"], a["origen"], a["proveedor"], a["voz"],
                                      a.get("virtual", False)))
                    lanzar(latido(a["id"]))
                elif t == "decir":
                    async def decir(id_=id_, texto=str(d.get("texto", ""))[:500]):
                        try:
                            n = 0
                            if estado.habla.disponible:
                                f = Frases()
                                for frase in f.agregar(texto) + f.resto():
                                    async for pcm in estado.habla.flujo(frase):
                                        await enviar({"t": "audio", "id": id_, "n": n, "tasa": 24000,
                                                      "texto": frase, "pcm": base64.b64encode(pcm).decode()})
                                        n += 1
                            await enviar({"t": "audio_fin", "id": id_, "n": n})
                        except asyncio.CancelledError:
                            await enviar({"t": "cancelado", "id": id_})
                        except Exception as e:
                            await enviar({"t": "error", "id": id_, "mensaje": f"voz: {e}"})
                        finally:
                            trabajos.pop(id_, None)
                    trabajos[id_] = asyncio.create_task(decir())
                elif t == "diag":  # la app cuenta como va la llamada (microfono, fase): sirve para encontrar fallas
                    log.info("[llamada] %s", json.dumps({k: v for k, v in d.items() if k != "t"}, ensure_ascii=False)[:400])
                elif t == "telefono":  # la app Android dice lo que puede hacer (SMS, WhatsApp, llamadas...)
                    estado.telefono.registrar(enviar, d.get("capacidades"))
                elif t == "accion_resultado":
                    estado.telefono.resultado(d)
                elif t == "notificacion":
                    estado.telefono.notificacion(d)
                elif t == "cancelar" and id_ in trabajos:
                    trabajos[id_].cancel()
                elif t == "ping":
                    await enviar({"t": "pong", "id": id_})
        except WebSocketDisconnect:
            pass
        finally:
            estado.clientes.discard(enviar)
            log.info("[ws] desconectado %s", ip)
            estado.telefono.quitar(enviar)
            for tarea in trabajos.values():
                tarea.cancel()
            with contextlib.suppress(Exception):
                await asyncio.gather(*trabajos.values(), return_exceptions=True)

    @app.get("/diagnostico/embeddings")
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

    @app.get("/vincular/datos")
    async def vincular_datos():
        # solo en la misma PC (el guardia ya lo limita a 127.0.0.1): la web se conecta sola ahi
        return {"token": cfg["servidor"]["token"]}

    # ------------------------------------------------------------------ version web de la app
    carpeta_web = cfg.carpeta / "web"

    @app.get("/web")
    async def web_raiz():
        return RedirectResponse("/web/")

    @app.get("/web/{ruta:path}")
    async def web_archivo(ruta: str):
        base = carpeta_web.resolve()
        destino = (base / (ruta or "index.html")).resolve()
        if not destino.is_relative_to(base) or not destino.is_file():
            destino = base / "index.html"  # rutas internas de la app
        if not destino.is_file():
            return HTMLResponse("<p>La version web todavia no esta instalada. Corre el actualizador.</p>", 404)
        # Flutter no pone huella en los nombres (main.dart.js es igual en cada version): si el navegador lo guarda
        # una semana, sigue con la app vieja. no-cache = siempre pregunta si cambio (si no, no lo vuelve a bajar).
        cache = "no-cache"
        tipos = {".wasm": "application/wasm", ".js": "text/javascript", ".mjs": "text/javascript",
                 ".json": "application/json", ".html": "text/html; charset=utf-8", ".png": "image/png",
                 ".otf": "font/otf", ".ttf": "font/ttf"}  # Windows a veces no sabe el tipo de .wasm
        return FileResponse(destino, media_type=tipos.get(destino.suffix.lower()), headers={"Cache-Control": cache})

    return app


# Pagina para conectar tus bancos (solo se abre en esta PC). Plaid Link es la ventana oficial de Plaid: ahi escribes
# la contrasena de tu banco; Halo nunca la ve. Las llaves de Plaid se guardan solo en esta PC (plaid.json).
PAGINA_PLAID = """<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Halo - tus bancos</title>
<style>body{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:680px;margin:40px auto;padding:0 16px}
input,select{width:100%;padding:8px;margin:4px 0 10px;background:#222;color:#eee;border:1px solid #444;border-radius:6px}
button{padding:10px 16px;border:0;border-radius:8px;background:#2e7d6b;color:#fff;font-size:15px;cursor:pointer}
button.gris{background:#444}.ok{color:#5f5}.mal{color:#f77}.caja{background:#1b1b1b;padding:14px;border-radius:10px;margin:14px 0}
small{color:#999}</style>
<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script></head><body>
<h2>Tus bancos para Halo (solo lectura)</h2>
<p><small>Halo solo lee saldos y movimientos. No mueve dinero ni paga nada. Las llaves y los accesos se guardan
solo en esta PC.</small></p>
<div class="caja" id="llaves"><b>1. Llaves de Plaid</b><br><small>En dashboard.plaid.com: Developers &gt; Keys.</small>
<label>Client ID</label><input id="cid" autocomplete="off" spellcheck="false">
<label>Secret (el de Production)</label><input id="sec" type="password" autocomplete="new-password">
<label>Entorno</label><select id="ent"><option value="production">Production (tus bancos de verdad)</option>
<option value="sandbox">Sandbox (bancos de prueba)</option></select>
<button onclick="guardar()">Guardar llaves</button> <span id="m1"></span></div>
<div class="caja"><b>2. Bancos conectados</b><div id="bancos"><small>Cargando...</small></div><br>
<button onclick="conectar()">Conectar un banco</button> <span id="m2"></span></div>
<script>
const $=id=>document.getElementById(id);
async function api(r,d){const x=await fetch(r,d?{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify(d)}:{});return x.json()}
function pintar(e){
 if(e.configurado){$('llaves').querySelector('b').textContent='1. Llaves de Plaid: listas ('+e.entorno+')';}
 const b=e.bancos||[];
 $('bancos').innerHTML=b.length?b.map(x=>'<p><b>'+x.banco+'</b> - '+x.cuentas.join(', ')+'<br><small>'+x.movimientos+
  ' movimientos, actualizado '+(x.actualizado||'-')+'</small> <button class="gris" onclick="quitar(\\''+x.id+'\\',\\''+
  x.banco.replace(/'/g,'')+'\\')">Quitar</button></p>').join(''):'<small>Ninguno todavia.</small>';}
async function cargar(){pintar(await api('/plaid/estado'))}
async function guardar(){$('m1').textContent='Probando...';
 const r=await api('/plaid/llaves',{client_id:$('cid').value,secret:$('sec').value,entorno:$('ent').value});
 $('sec').value='';
 if(r.ok){$('m1').innerHTML='<span class=ok>Listo, Plaid acepto las llaves.</span>';pintar(r)}
 else $('m1').innerHTML='<span class=mal>'+r.error+'</span>'}
async function conectar(){$('m2').textContent='Abriendo Plaid...';
 const t=await api('/plaid/link_token',{});
 if(!t.link_token){$('m2').innerHTML='<span class=mal>'+(t.error||'No se pudo abrir Plaid')+'</span>';return}
 Plaid.create({token:t.link_token,
  onSuccess:async(pt,meta)=>{$('m2').textContent='Conectando '+((meta.institution||{}).name||'')+'...';
   const r=await api('/plaid/conectar',{public_token:pt,banco:(meta.institution||{}).name||''});
   $('m2').innerHTML=r.ok?'<span class=ok>Conectado. Ya puedes preguntarle a Halo por tus cuentas.</span>'
    :'<span class=mal>'+r.error+'</span>';if(r.ok)pintar(r)},
  onExit:(err)=>{$('m2').textContent=err?'Plaid se cerro: '+(err.display_message||err.error_message||''):''}}).open()}
async function quitar(id,nombre){if(!confirm('¿Desconectar '+nombre+' de Halo? Se borran sus datos de esta PC.'))return;
 pintar(await api('/plaid/quitar',{id}))}
cargar();
</script></body></html>"""

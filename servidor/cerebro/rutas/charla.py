"""El WebSocket por donde se habla con Halo (telefono, web, reloj y lentes)."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import re
import time
from functools import partial
from pathlib import Path

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .. import cuentas
from ..acceso import ip_permitida, pagina_ajena
from ..habla import Frases, limpiar
from ..limites import INCOMPLETA, MAX_ARCHIVOS, MAX_AUDIO, VERSION
from ..subtitulos import es_ingles
from ..tareas import lanzar
from ..tope_llamada import con_tope_de_llamada
from ..vueltas import Vuelta, Vueltas
from .comun import guardar_en, token_de

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg
    guardar_adjunto = partial(guardar_en, cfg)
    token_ok = partial(token_de, cfg)
    vueltas = estado.vueltas = Vueltas()

    # ------------------------------------------------------------------ conversacion
    @r.websocket("/ws")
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
        mias: list[Vuelta] = []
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

        async def una_vez(id_: str, firma, hacer):
            """Si la app repite una pregunta tras un corte, sigue con la que ya estaba en vez de hacerla dos veces."""
            if (v := vueltas.conocida(id_, firma, enviar)) is not None:
                log.info("[ws] %s vuelve tras un corte: sigo con lo que ya tenia", id_)
            else:
                v = vueltas.nueva(id_, firma)
                v.empezar(hacer(v))
            seguir_aqui(id_, v)

        def seguir_aqui(id_: str, v: Vuelta, desde: int = 0):
            for x in [x for x in mias if x.tarea.done()]:  # las terminadas no se guardan: llevan toda su voz
                mias.remove(x)
            mias.append(v)
            trabajos[id_] = v.tarea
            lanzar(latido(id_))
            v.entregar(enviar, desde)

        def _con_espejo(enviar_, virtual: bool):
            """Lo que se le contesta a los lentes virtuales tambien va a la pagina del emulador en la PC."""
            if not virtual:
                return enviar_

            async def ambos(d: dict):
                await enviar_(d)
                await estado.emulador.espejo(d)
            return ambos

        async def atender(enviar, id_: str, pregunta: str, foto: bytes | None, origen: str, prov: str | None,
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
                        lanzar(estado.avisar("chat", excepto=enviar.enviar, origen=origen))
                    if cola is not None:
                        if ev.get("t") == "reinicia":  # la respuesta se cortó: lo que no se ha dicho ya no se dice
                            frases = Frases()  # y la nueva empieza a sonar pronto, como una primera
                            while not cola.empty():
                                cola.get_nowait()
                        elif ev.get("t") == "delta" and ev.get("espera"):
                            # un aviso suelto ("Se me cortó…", "dame un segundo") se dice ya: retenido por corto,
                            # sonaba pegado a la respuesta
                            for f in [*frases.resto(), limpiar(ev["texto"])]:
                                if f:
                                    cola.put_nowait(f)
                        elif ev.get("t") == "delta":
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

        async def atender_audio(enviar, id_: str, pcm: bytes, foto, origen, prov, voz: bool = False, virtual: bool = False):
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
                await atender(enviar, id_, texto or "¿Qué estoy viendo?", foto, origen, prov, voz, virtual=virtual)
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
                    await una_vez(id_, ("pregunta", d.get("texto", ""), len(d.get("foto") or "")), partial(
                        atender, id_=id_, pregunta=d.get("texto", ""), foto=foto, origen=d.get("origen", "telefono"),
                        prov=d.get("proveedor"), voz=bool(d.get("voz")) and estado.habla.disponible,
                        archivos=archivos, subidos=subidos))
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
                    pcm = bytes(a["pcm"])
                    await una_vez(a["id"], ("voz", hashlib.sha1(pcm, usedforsecurity=False).hexdigest()), partial(
                        atender_audio, id_=a["id"], pcm=pcm, foto=a["foto"], origen=a["origen"], prov=a["proveedor"],
                        voz=a["voz"], virtual=a.get("virtual", False)))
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
                elif t == "retomar":  # volvio tras un corte: ya tenia los primeros "desde" eventos
                    if (v := vueltas.buscar(id_)) is not None:
                        log.info("[ws] %s sigue tras un corte (desde %s de %d)", id_, d.get("desde"), len(v.dicho))
                        seguir_aqui(id_, v, int(d.get("desde") or 0))
                    else:
                        await enviar({"t": "error", "id": id_, "perdida": True,
                                      "mensaje": "Se perdió la conexión con la PC. Vuelve a preguntar."})
                elif t == "cancelar":
                    if id_ in trabajos:
                        trabajos[id_].cancel()
                    vueltas.cancelar(id_)
                elif t == "ping":
                    await enviar({"t": "pong", "id": id_})
        except WebSocketDisconnect:
            pass
        finally:
            estado.clientes.discard(enviar)
            log.info("[ws] desconectado %s", ip)
            estado.telefono.quitar(enviar)
            de_vuelta = {v.tarea for v in mias}
            for v in mias:  # las preguntas siguen un rato, por si solo fue un cambio de red
                lanzar(vueltas.soltar(v, enviar))
            otras = [t for t in trabajos.values() if t not in de_vuelta]
            for tarea in otras:
                tarea.cancel()
            with contextlib.suppress(Exception):
                await asyncio.gather(*otras, return_exceptions=True)

    return r

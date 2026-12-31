"""La pagina que muestra los lentes virtuales y lo que se pide desde ella."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
from functools import partial

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from ..acceso import ip_permitida, pagina_ajena
from ..limites import CODIGO
from ..tope_llamada import _TAREAS_LLAMADA
from .comun import token_de

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg
    token_ok = partial(token_de, cfg)

    # ------------------------------------------------------------------ vincular
    @r.get("/emulador", response_class=HTMLResponse)
    async def pagina_emulador(request: Request):
        """Lentes virtuales: lo que ve y oye el celular, la pantalla de Halo simulada y lo que Halo hace.
        Desde esta PC se abre sin mas; desde otro equipo (la web a distancia) pasa por el token como todo lo demas."""
        return HTMLResponse((CODIGO / "emulador.html").read_text(encoding="utf-8"))

    from ..apps_lentes import ErrorApp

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

    LENTAS = {"apr_organizar", "apr_preguntar", "apr_rebuscar", "apr_entrenar"}

    @r.websocket("/emulador/ws")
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

    return r

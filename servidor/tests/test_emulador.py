import base64
import json
import struct

from anyio.from_thread import start_blocking_portal
from test_cerebro import entorno, recibir_hasta_fin  # noqa: F401


def _hasta(ws, tipo, n=40):
    for _ in range(n):
        d = json.loads(ws.receive_text())
        if d.get("t") == tipo:
            return d
    raise AssertionError(f"no llego {tipo}")


def test_pagina_solo_en_esta_pc(entorno):
    _, _, c, _ = entorno
    r = c.get("/emulador")  # el cliente de pruebas cuenta como esta PC
    assert r.status_code == 200 and "Lentes virtuales" in r.text


def test_celular_y_pagina_se_ven(entorno):
    cfg, est, c, whisper = entorno
    tok = cfg["servidor"]["token"]
    # un solo bucle para las dos conexiones, como en el servidor de verdad (el cliente de pruebas usa uno por conexion)
    with start_blocking_portal() as c.portal, c.websocket_connect("/emulador/ws") as pag, c.websocket_connect(f"/ws?token={tok}") as cel:
        assert _hasta(pag, "emu_estado")["conectado"] is False
        cel.receive_text()  # hola
        cel.send_text(json.dumps({"t": "emu_estado", "modo": "siempre", "estado": "Te escucho..."}))
        d = _hasta(pag, "emu_estado")
        assert d["conectado"] and d["modo"] == "siempre" and d["estado"] == "Te escucho..."
        jpeg = base64.b64encode(b"\xff\xd8 foto \xff\xd9").decode()
        cel.send_text(json.dumps({"t": "emu_cuadro", "jpeg": jpeg}))
        assert _hasta(pag, "emu_cuadro")["jpeg"] == jpeg
        pcm = base64.b64encode(struct.pack("<4h", 0, 100, -100, 0)).decode()
        cel.send_text(json.dumps({"t": "emu_mic", "pcm": pcm}))
        assert _hasta(pag, "emu_mic")["pcm"] == pcm
        cel.send_text(json.dumps({"t": "emu_hud", "texto": "Pensando..."}))
        assert _hasta(pag, "emu_hud")["texto"] == "Pensando..."
        # la pagina toca el boton: le llega al celular
        pag.send_text(json.dumps({"t": "emu_boton", "tipo": 3}))
        assert _hasta(cel, "emu_boton")["tipo"] == 3
        pag.send_text(json.dumps({"t": "emu_modo", "modo": "boton"}))
        assert _hasta(cel, "emu_modo")["modo"] == "boton"
        pag.send_text(json.dumps({"t": "emu_oir", "activo": False}))  # silenciar el microfono en la PC
        assert _hasta(cel, "emu_oir")["activo"] is False
        pag.send_text(json.dumps({"t": "emu_detener"}))  # el boton Detener de la pagina apaga los lentes virtuales
        assert _hasta(cel, "emu_detener")
        cel.send_text(json.dumps({"t": "emu_estado", "oir": False}))
        assert _hasta(pag, "emu_estado")["oir"] is False
    c.portal = None
    assert not est.emulador.paginas  # al cerrar la pagina se saca


def test_respuesta_de_lentes_virtuales_va_a_la_pagina(entorno):
    # (en las pruebas cada websocket corre en su propio hilo: la pagina se prueba con un receptor directo)
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]
    vistos = []

    async def pagina(d):
        vistos.append(d)

    est.emulador.agregar_pagina(pagina)
    with c.websocket_connect(f"/ws?token={tok}") as cel:
        cel.receive_text()
        cel.send_text(json.dumps({"t": "audio_inicio", "id": "v1", "origen": "halo", "virtual": True}))
        cel.send_bytes(b"\x00\x00" * 1600)
        cel.send_text(json.dumps({"t": "audio_fin", "id": "v1"}))
        recibir_hasta_fin(cel)
    tipos = [d.get("t") for d in vistos if d.get("id") == "v1"]
    assert tipos[0] == "emu_pregunta" and "transcripcion" in tipos and "fin" in tipos
    assert "Max" in next(d["texto"] for d in vistos if d.get("t") == "transcripcion")
    est.emulador.quitar_pagina(pagina)


def test_lentes_reales_no_van_a_la_pagina(entorno):
    cfg, est, c, whisper = entorno
    tok = cfg["servidor"]["token"]
    vistos = []

    async def espia(d):
        vistos.append(d)

    est.emulador.agregar_pagina(espia)
    with c.websocket_connect(f"/ws?token={tok}") as cel:
        cel.receive_text()
        cel.send_text(json.dumps({"t": "audio_inicio", "id": "r1", "origen": "halo"}))
        cel.send_bytes(b"\x00\x00" * 1600)
        cel.send_text(json.dumps({"t": "audio_fin", "id": "r1"}))
        recibir_hasta_fin(cel)
    assert not [d for d in vistos if d.get("id") == "r1"]
    est.emulador.quitar_pagina(espia)


def test_emulador_a_distancia_pide_token(entorno):
    """Desde otro equipo (la web a distancia por Tailscale) el emulador se abre solo con el token."""
    from starlette.testclient import TestClient
    cfg, _, c, _ = entorno
    tok = cfg["servidor"]["token"]
    lejos = TestClient(c.app, client=("fd7a:115c:a1e0::9", 50000))
    assert lejos.get("/emulador").status_code == 401
    r = lejos.get(f"/emulador?token={tok}")
    assert r.status_code == 200 and "Lentes virtuales" in r.text
    import pytest
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with lejos.websocket_connect("/emulador/ws") as ws:
            ws.receive_text()
    with lejos.websocket_connect(f"/emulador/ws?token={tok}") as ws:
        assert json.loads(ws.receive_text())["t"]


def test_al_salir_no_queda_imagen_congelada(entorno):
    import asyncio
    from cerebro.emulador import Emulador

    async def caso():
        emu, vistos = Emulador(), []

        async def pagina(d):
            vistos.append(d)

        emu.agregar_pagina(pagina)
        await emu.del_celular({"t": "emu_cuadro", "jpeg": "abc"})
        await emu.del_celular({"t": "emu_hud", "texto": "Hola"})
        assert emu.ultimo_cuadro and emu.hud
        await emu.del_celular({"t": "emu_salir"})
        assert emu.ultimo_cuadro is None and not emu.hud
        assert vistos[-1]["conectado"] is False and vistos[-1]["hay_cuadro"] is False
        emu.quitar_pagina(pagina)
    asyncio.run(caso())


def test_detener_se_repite_hasta_que_el_celular_lo_confirma(entorno):
    """Si se pulsa Detener justo cuando el celular no tiene conexion, la orden le llega al volver."""
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]
    est.emulador.pide_detener = True
    with c.websocket_connect(f"/ws?token={tok}") as cel:
        cel.receive_text()
        cel.send_text(json.dumps({"t": "emu_estado", "estado": "Listo"}))
        assert _hasta(cel, "emu_detener")
        cel.send_text(json.dumps({"t": "emu_salir"}))
        cel.send_text(json.dumps({"t": "ping", "id": "x"}))
        assert _hasta(cel, "pong")
        assert not est.emulador.pide_detener
        # y encenderlos otra vez no arrastra una orden vieja
        est.emulador.pide_detener = True
        cel.send_text(json.dumps({"t": "emu_estado", "inicio": True}))
        cel.send_text(json.dumps({"t": "ping", "id": "y"}))
        assert json.loads(cel.receive_text())["t"] == "pong"


def test_una_pagina_lenta_no_frena_al_celular():
    """Con la pagina abierta en el mismo celular se quedaba todo parado: cada mensaje esperaba hasta 5 s por ella."""
    import asyncio
    import time as _t

    from cerebro.emulador import Emulador

    async def caso():
        e, lento, rapido, suelta = Emulador(), [], [], asyncio.Event()

        async def lenta(d):
            lento.append(d)
            await suelta.wait()

        async def buena(d):
            rapido.append(d)
        e.agregar_pagina(lenta)
        e.agregar_pagina(buena)
        t0 = _t.monotonic()
        for i in range(30):
            await e.difundir({"t": "emu_cuadro", "jpeg": str(i)})
        await e.difundir({"t": "respuesta", "texto": "hola"})
        assert _t.monotonic() - t0 < .5
        suelta.set()
        await asyncio.sleep(.05)
        assert [d.get("jpeg") for d in lento] == ["0", "29", None] and lenta in e.paginas  # solo la ultima imagen; no se pierde texto
        assert rapido[-1]["t"] == "respuesta"
        e.ocultas.add(buena)  # en segundo plano: ni un cuadro
        antes = len(rapido)
        await e.difundir({"t": "emu_cuadro", "jpeg": "x"})
        await e.difundir({"t": "respuesta", "texto": "si"})
        await asyncio.sleep(.02)
        assert len(rapido) == antes + 1
    asyncio.run(caso())


def test_una_pagina_que_falla_se_cierra_para_que_se_reconecte():
    import asyncio

    from cerebro.emulador import Emulador

    async def caso():
        e, cerrada = Emulador(), []

        async def rota(d):
            raise RuntimeError("cerrada")

        async def cerrar():
            cerrada.append(1)
        rota.cerrar = cerrar
        e.agregar_pagina(rota)
        await e.difundir({"t": "respuesta"})
        await asyncio.sleep(.02)
        assert cerrada and rota not in e.paginas and not e._colas
    asyncio.run(caso())


def test_no_hacen_fila_las_imagenes_con_la_red_floja():
    import asyncio

    from cerebro.emulador import Emulador

    async def caso():
        e, llego = Emulador(), []

        async def pagina(d):
            llego.append(d["jpeg"])
        e.agregar_pagina(pagina)
        await e.pinto(pagina)  # avisa cada vez que pinta
        for i in range(10):
            await e.difundir({"t": "emu_cuadro", "jpeg": i})
            await asyncio.sleep(0)
        assert llego == [0]  # todavia no la pinto
        await e.pinto(pagina)
        await asyncio.sleep(.01)
        assert llego == [0, 9]  # la siguiente es la mas nueva, no la segunda
        e._cargando[pagina] = 1e-9  # si nunca avisa, a los 4 s sigue igual
        await e.difundir({"t": "emu_cuadro", "jpeg": 11})
        await asyncio.sleep(.01)
        assert llego[-1] == 11
    asyncio.run(caso())


def test_el_registro_dice_como_esta_la_app_del_celular(caplog):
    import asyncio
    import logging

    from cerebro.emulador import Emulador
    e = Emulador()
    with caplog.at_level(logging.INFO, "cerebro"):
        for app, error in (("resumed", ""), ("resumed", ""), ("paused", "Camara: otra app la esta usando")):
            asyncio.run(e.del_celular({"t": "emu_estado", "app": app, "error": error}))
    lineas = [r.getMessage() for r in caplog.records if "app del celular" in r.getMessage()]
    assert len(lineas) == 2 and "paused, Camara: otra app" in lineas[1]


def test_las_cajas_duran_hasta_la_proxima_mirada_lenta():
    """En el procesador una mirada larga cae entre varias cortas: las cajas se borraban mientras tanto."""
    import asyncio
    import re
    from pathlib import Path

    import cerebro
    html = (Path(cerebro.__file__).parent / "emulador.html").read_text(encoding="utf-8")
    datos = re.search(r"^let cajas = .*$", html, re.MULTILINE).group(0)
    pintar = re.search(r"^function pintarObjetos\(d\) \{.*?^\}", html, re.MULTILINE | re.DOTALL).group(0)
    prueba = """() => {
      let t = 1e6; const Date = { now: () => t }, $ = () => ({});
      const repartirColores = () => {}, pintarCajas = () => {}, pintarChips = () => {};
      %s
      %s
      const dura = (pasan, ms) => { t += pasan; pintarObjetos({ objetos: [], ms }); return cajasHasta - t; };
      return [dura(0, 50), dura(1000, 5000), dura(1000, 200), dura(9000, 4000), dura(12000, 200), dura(20000, 200), dura(1000, undefined)];
    }""" % (datos, pintar)

    async def correr():
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            chrome = await pw.chromium.launch(channel="chrome", headless=True)
            try:
                return await (await chrome.new_page()).evaluate(prueba)
            finally:
                await chrome.close()
    # tarjeta; una larga; la corta que le sigue dura igual; otra larga algo menor toma el relevo; pasado un rato vuelve a lo normal; sin dato no se queda para siempre
    assert asyncio.run(correr()) == [5000, 13000, 13000, 13000, 11000, 5000, 5000]

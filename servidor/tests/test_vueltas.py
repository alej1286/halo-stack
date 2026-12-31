"""Un cambio de red a mitad de una pregunta: no se pierde lo contestado ni se hace dos veces lo pedido."""
import asyncio
import json
import time

import test_cerebro

from cerebro.vueltas import Vueltas

entorno = test_cerebro.entorno


def _eventos(ws):
    out = []
    while not out or out[-1]["t"] not in ("fin", "error"):
        e = json.loads(ws.receive_text())
        if e["t"] not in ("hola", "sync", "recibido", "pensando"):
            out.append(e)
    return out


def _asistente(est, monkeypatch, espera=0.0):
    hechas = []

    async def responder(pregunta, *_, **__):
        hechas.append(pregunta)
        yield {"t": "delta", "texto": "Listo, "}
        await asyncio.sleep(espera)
        yield {"t": "fin", "texto": "Listo, te lo recuerdo."}
    monkeypatch.setattr(est.asistente, "responder", responder)
    return hechas


def _pregunta(ws, id_="77-1", texto="recuérdame comprar pan"):
    ws.send_text(json.dumps({"t": "pregunta", "id": id_, "texto": texto}))


def test_repetida_ya_contestada_no_se_hace_otra_vez(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    hechas, url = _asistente(est, monkeypatch), f"/ws?token={cfg['servidor']['token']}"
    with c.websocket_connect(url) as ws:
        _pregunta(ws)
        antes = _eventos(ws)
    with c.websocket_connect(url) as ws:
        _pregunta(ws)
        assert _eventos(ws) == antes
        _pregunta(ws, texto="otra cosa")  # mismo id, otro contenido: es una pregunta nueva
        _eventos(ws)
    assert hechas == ["recuérdame comprar pan", "otra cosa"]


def test_si_se_corta_a_la_mitad_sigue_por_la_conexion_nueva(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    hechas, url = _asistente(est, monkeypatch, .6), f"/ws?token={cfg['servidor']['token']}"
    with c:  # un solo bucle para las dos conexiones, como en la PC
        with c.websocket_connect(url) as ws:
            _pregunta(ws)
            while json.loads(ws.receive_text())["t"] != "delta":
                pass
        with c.websocket_connect(url) as ws:
            _pregunta(ws)
            assert [e["t"] for e in _eventos(ws)] == ["delta", "fin"]
    assert len(hechas) == 1


def test_lo_que_dijiste_tampoco_se_hace_dos_veces(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    hechas, url = _asistente(est, monkeypatch), f"/ws?token={cfg['servidor']['token']}"
    for _ in range(2):
        with c.websocket_connect(url) as ws:
            ws.send_text(json.dumps({"t": "audio_inicio", "id": "88-1", "origen": "halo"}))
            ws.send_bytes(b"\x00\x01" * 1600)
            ws.send_text(json.dumps({"t": "audio_fin", "id": "88-1"}))
            assert _eventos(ws)[0]["t"] == "transcripcion"
    assert len(hechas) == 1


def test_retomar_manda_solo_lo_que_falto(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    hechas, url = _asistente(est, monkeypatch, .6), f"/ws?token={cfg['servidor']['token']}"
    with c:
        with c.websocket_connect(url) as ws:
            _pregunta(ws)
            while json.loads(ws.receive_text())["t"] != "delta":
                pass
        with c.websocket_connect(url) as ws:
            ws.send_text(json.dumps({"t": "retomar", "id": "77-1", "desde": 1}))
            assert [e["t"] for e in _eventos(ws)] == ["fin"]
            ws.send_text(json.dumps({"t": "retomar", "id": "no-existe"}))
            assert _eventos(ws)[0]["perdida"] is True
    assert len(hechas) == 1


def test_parar_sin_conexion_llega_despues(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    _asistente(est, monkeypatch, 30)
    url = f"/ws?token={cfg['servidor']['token']}"
    with c:
        with c.websocket_connect(url) as ws:
            _pregunta(ws)
            while json.loads(ws.receive_text())["t"] != "delta":
                pass
        tarea = est.vueltas.buscar("77-1").tarea
        with c.websocket_connect(url) as ws:
            ws.send_text(json.dumps({"t": "cancelar", "id": "77-1"}))
            for _ in range(40):
                if tarea.done():
                    break
                time.sleep(.05)
            assert tarea.done() and est.vueltas.buscar("77-1") is None


async def _hacer(v, eventos, espera=0.0):
    for e in eventos:
        await v(e)
        await asyncio.sleep(espera)


def test_una_conexion_muerta_que_no_devuelve_no_traba_a_la_nueva():
    async def todo():
        vs, llego = Vueltas(), []

        async def trabada(_):
            await asyncio.sleep(60)

        async def nueva(d):
            llego.append(d)
        v = vs.nueva("1", "f")
        v.empezar(_hacer(v, [{"n": i} for i in range(5)], .02))
        v.entregar(trabada)
        await asyncio.sleep(.05)
        v.entregar(nueva)
        await asyncio.wait_for(v._entrega, 1)
        assert [d["n"] for d in llego] == list(range(5))
    asyncio.run(todo())


def test_al_parar_no_se_manda_la_voz_que_faltaba():
    async def todo():
        vs, llego = Vueltas(), []

        async def lenta(d):
            await asyncio.sleep(.02)
            llego.append(d["t"])
        v = vs.nueva("1", "f")

        async def contestar():
            try:
                for _ in range(100):
                    await v({"t": "audio"})
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                await v({"t": "cancelado"})
        v.empezar(contestar())
        v.entregar(lenta)
        await asyncio.sleep(.1)
        assert 0 < len(llego) < 10
        vs.cancelar("1")
        await asyncio.wait_for(v._entrega, 1)
        assert llego[-1] == "cancelado" and len(llego) < 12
    asyncio.run(todo())


def test_si_nadie_vuelve_se_cancela_y_se_olvida():
    async def todo():
        vs = Vueltas()

        async def enviar(_):
            pass

        async def otra(_):
            pass
        x = vs.nueva("1", "f")
        x.empezar(asyncio.sleep(60))
        x.entregar(enviar)
        await vs.soltar(x, otra, .05)  # ya la tiene otra conexion: no se toca
        assert not x.tarea.done()
        await vs.soltar(x, enviar, .05)
        await asyncio.sleep(0)
        assert x.tarea.cancelled() and vs.buscar("1") is None  # si vuelve, se hace de nuevo; no recibe un "cancelado"
    asyncio.run(todo())


def test_una_conexion_larga_no_guarda_lo_ya_contestado(entorno, monkeypatch):
    import gc

    from cerebro.vueltas import MAXIMO, Vuelta
    cfg, est, c, _ = entorno
    _asistente(est, monkeypatch)
    with c, c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        for i in range(MAXIMO * 3):
            _pregunta(ws, f"9-{i}")
            _eventos(ws)
        gc.collect()
        assert sum(isinstance(o, Vuelta) and o.dicho[0]["id"].startswith("9-") for o in gc.get_objects()) <= MAXIMO + 3

import asyncio
import io
import time

import pytest
from test_cerebro import entorno, recibir_hasta_fin  # noqa: F401

from cerebro import objetos as ob


def _jpeg():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (640, 480), (90, 90, 90)).save(b, "JPEG")
    return b.getvalue()


def _v(n, caja, p=.8):
    return {"n": n, "p": p, "caja": caja}


COCINA = [_v("key", [.5, .5, .05, .05]), _v("dining table", [.2, .4, .7, .5]), _v("refrigerator", [0, 0, .2, .8]),
          _v("cup", [.6, .48, .06, .08]), _v("person", [.8, .1, .2, .8])]


class Falso:
    sesion, aviso = object(), ""

    def __init__(self, vistos):
        self.vistos = vistos

    def mirar(self, _):
        return self.vistos

    def soltar(self):
        pass


@pytest.fixture(autouse=True)
def _ram(monkeypatch):
    monkeypatch.setattr(ob, "_ram_libre_gb", lambda: 8)


def test_ubicar_no_inventa():
    assert ob.ubicar(COCINA[0], COCINA) == ("sobre la mesa", "en la cocina", ["una taza"])
    assert ob.ubicar(COCINA[0], [COCINA[0]]) == ("", "", [])


def test_donde_estan_mis_llaves(tmp_path):
    o = ob.Objetos(tmp_path, detector=Falso(COCINA))
    o.activa = True

    async def ver(veces):
        for _ in range(veces):
            o._ultima = 0
            await o.llego(_jpeg())
    assert o.responder("¿Dónde están mis llaves?") is None  # nunca vistas: contesta la memoria
    asyncio.run(ver(1))
    assert not o.lista()  # una sola imagen puede ser un parpadeo
    asyncio.run(ver(2))
    assert {c["nombre"] for c in o.lista()} == {"llaves", "taza"}  # a las personas y los muebles no los guarda
    r = o.responder("¿Dónde están mis llaves?")
    assert r == "Vi unas llaves hace un momento, sobre la mesa, en la cocina, al lado de una taza."
    for p in ("oye Halo, dónde dejé las llaves del carro", "no encuentro mis llaves", "¿has visto mis llaves?",
              "me puedes decir dónde están mis llaves"):
        assert o.responder(p), p
    # el mismo sitio es la misma vez; otro sitio es otra
    o.detector.vistos = [_v("key", [.5, .5, .05, .05]), _v("couch", [.1, .3, .8, .6])]
    asyncio.run(ver(2))
    r = o.responder("donde estan mis llaves")
    assert "en el sofá" in r and "Antes, hace un momento: sobre la mesa" in r
    llaves = next(c for c in o.lista() if c["nombre"] == "llaves")
    assert o.foto(llaves["id"]).stat().st_size > 500
    assert o.olvidar(llaves["id"]) == 2 and o.responder("donde estan mis llaves") is None
    assert len(list(o.fotos.iterdir())) == 1


def test_preguntas_que_no_son_para_la_camara(tmp_path):
    o = ob.Objetos(tmp_path, detector=Falso(COCINA))
    o._anotar([_v("folder", [.1, .1, .1, .1]), _v("book", [.1, .1, .1, .1])], _jpeg(), True)
    for p in ("¿Dónde está la carpeta de inmigración?", "dónde está mi esposa", "dónde trabaja Ana", "busca un libro de cocina",
              "¿dónde queda el banco?", "¿dónde está mi hijo?"):
        assert o.responder(p) is None, p
    assert o.responder("¿dónde está mi carpeta?")


def test_apagado_no_mira_ni_guarda(tmp_path):
    o = ob.Objetos(tmp_path, detector=Falso(COCINA))

    async def prueba():
        assert o.llego(_jpeg()) is None
        await o.poner(activa=True, recordar=False)
        o._ultima = 0
        await o.llego(_jpeg())
        o._ultima = 0
        await o.llego(_jpeg())
        o.hablando = lambda: True
    asyncio.run(prueba())
    assert not o.lista() and ob.Objetos(tmp_path).activa  # el ajuste se queda guardado


def test_cuando():
    ahora = time.mktime((2026, 12, 30, 15, 42, 0, 0, 0, -1))
    assert ob.cuando(ahora - 10, ahora) == "hace un momento"
    assert ob.cuando(ahora - 3600, ahora) == "hoy a las 2:42 p. m."
    assert ob.cuando(ahora - 86400, ahora) == "ayer a las 3:42 p. m."


def test_detector_lee_la_salida_del_modelo(tmp_path):
    import numpy as np
    d = ob.Detector(tmp_path)
    d.nombres = {0: "none", 1: "person", 2: "key"}

    class S:
        def get_inputs(self):
            return [type("I", (), {"name": "pixel_values"})]

        def get_outputs(self):
            return [type("O", (), {"name": n}) for n in ("logits", "pred_boxes")]

        def run(self, _, e):
            assert e["pixel_values"].shape == (1, 3, 640, 640) and e["pixel_values"].max() <= 1
            notas = np.full((1, 4, 3), -9, np.float32)
            notas[0, 0, 2], notas[0, 1, 2], notas[0, 2, 0] = 2, 1.5, 5  # llaves, las mismas llaves, "nada"
            cajas = np.array([[[.5, .5, .2, .2], [.51, .5, .2, .2], [.1, .1, .1, .1], [0, 0, 0, 0]]], np.float32)
            return [notas, cajas]
    d.sesion = S()
    r = d.mirar(_jpeg())
    assert len(r) == 1 and r[0]["n"] == "key" and r[0]["caja"] == [.4, .4, .2, .2]


def test_en_el_chat_y_la_api(entorno):
    cfg, est, c, _ = entorno
    h = {"Authorization": "Bearer " + cfg["servidor"]["token"]}
    est.objetos._anotar(COCINA, _jpeg(), True)
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text('{"t":"pregunta","id":"q","texto":"¿Dónde están mis llaves?"}')
        fin = recibir_hasta_fin(ws)
    assert "sobre la mesa" in str(fin)
    r = c.get("/objetos", headers=h).json()
    assert not r["activa"] and len(r["cosas"]) == 2 and c.get("/objetos").status_code == 401
    assert c.get(f"/objetos/{r['cosas'][0]['id']}/foto", headers=h).headers["content-type"] == "image/jpeg"
    assert c.request("DELETE", "/objetos", headers=h).json()["olvidadas"] == 2

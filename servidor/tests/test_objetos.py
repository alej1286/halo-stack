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
    assert r == "Me pareció ver unas llaves hace un momento, sobre la mesa, en la cocina, al lado de una taza."
    for p in ("oye Halo, dónde dejé las llaves del carro", "no encuentro mis llaves", "¿has visto mis llaves?",
              "me puedes decir dónde están mis llaves"):
        assert o.responder(p), p
    # el mismo sitio es la misma vez; otro sitio es otra
    o.detector.vistos = [_v("key", [.5, .5, .05, .05]), _v("couch", [.1, .3, .8, .6])]
    o._bd.execute("update vistos set ultima=ultima-60")  # en el mismo momento no habria saltado al sofa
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


class BuscaFalso:
    sesion, en_gpu, BUSCA = object(), True, ob.Buscador.BUSCA

    def __init__(self, vistos):
        self.vistos, self.veces = vistos, 0

    def mirar(self, _):
        self.veces += 1
        return self.vistos

    def soltar(self):
        pass


def test_dos_modelos_juntos(tmp_path):
    """El buscador manda en las llaves; el otro pone los muebles. Un hallazgo repetido no cuenta como dos vistas."""
    b = BuscaFalso([_v("key", [.5, .5, .05, .05], .5)])
    o = ob.Objetos(tmp_path, detector=Falso([_v("key", [.1, .1, .1, .1], .9), *COCINA[1:]]), buscador=b)
    r = o.reconocer(_jpeg())
    assert [x["caja"] for x in r if x["n"] == "key"] == [[.5, .5, .05, .05]] and any(x["n"] == "dining table" for x in r)
    o._anotar(r, _jpeg())
    o._anotar(o.reconocer(_jpeg()), _jpeg())  # enseguida: el buscador no volvio a mirar
    assert b.veces == 1 and "llaves" not in {c["nombre"] for c in o.lista()}
    o._busco = 0
    o._anotar(o.reconocer(_jpeg()), _jpeg())
    assert "llaves" in {c["nombre"] for c in o.lista()}


def test_no_arrastra_el_cuarto_de_otra_mesa(tmp_path):
    o = ob.Objetos(tmp_path, detector=Falso(COCINA))
    o._anotar(COCINA, _jpeg(), True)
    o._bd.execute("update vistos set ultima=ultima-300")
    o._anotar([_v("key", [.5, .5, .05, .05]), _v("dining table", [.2, .4, .7, .5])], _jpeg(), True)
    r = o.responder("donde estan mis llaves")
    assert r.startswith("Me pareció ver unas llaves hace un momento, sobre la mesa.") and "cocina" in r.split("Antes")[1]


def test_buscador_lee_la_salida(tmp_path):
    import numpy as np
    b = ob.Buscador(tmp_path)

    class S:
        def get_inputs(self):
            return [type("I", (), {"name": n, "type": "tensor(float)"}) for n in ("input_ids", "pixel_values", "attention_mask")]

        def get_outputs(self):
            return [type("O", (), {"name": n}) for n in ("logits", "pred_boxes")]

        def run(self, _, e):
            assert e["pixel_values"].shape == (1, 3, 960, 960)
            notas = np.full((1, 3, len(b.palabras)), -9, np.float32)
            notas[0, 0, 0], notas[0, 1, 1] = 1, .5  # el llavero entero y una llave dentro
            # la imagen es de 640x480: el modelo la ve rellena hasta 640x640, asi que y=0.375 es la mitad de la foto
            return [notas, np.array([[[.5, .375, .2, .2], [.5, .375, .05, .05], [0, 0, 0, 0]]], np.float32)]
    b.sesion = S()
    r = b.mirar(_jpeg())
    assert len(r) == 1 and r[0]["n"] == "key" and r[0]["caja"] == [.4, .3667, .2, .2667]


def _llena(o, *cosas):
    for n in cosas:
        o._anotar([_v(n, [.4, .5, .1, .1], .9), _v("desk", [.1, .4, .8, .5], .9)], b"", True)


def test_pregunta_suelta_encuentra_la_cosa(tmp_path):
    o = ob.Objetos(tmp_path, detector=Falso([]))
    assert o.contexto("donde deje el cargador") == ("", False)
    _llena(o, "bottle", "phone charger", "towel", "notepaper")
    texto, clara = o.contexto("oye y la cosa esa de cargar el teléfono, ¿dónde quedó?")
    assert clara and texto.split("\n")[2].startswith("- un cargador (sin confirmar: di que te parecio verlo): hace un momento, sobre la mesa") and "una toalla" in texto
    assert o.contexto("¿qué había en la mesa?")[1] and o.contexto("no veo la toalla, ¿dónde anda?")[1]
    assert not o.contexto("¿dónde guardé los papeles de la casa?")[1]  # sus papeles: tambien su memoria y sus cuentas
    assert o.contexto("¿cuál es la capital de Francia?") == ("", False)


def test_imagen_quieta_no_se_vuelve_a_mirar(tmp_path):
    import io

    from PIL import Image

    def j(c):
        b = io.BytesIO()
        Image.new("RGB", (320, 240), c).save(b, "JPEG")
        return b.getvalue()
    o = ob.Objetos(tmp_path, detector=Falso([]))
    assert o._cambio(j((90, 90, 90)), 100.0)
    o._ultima = 100.0
    assert not o._cambio(j((91, 90, 90)), 101.0) and o._cambio(j((160, 90, 90)), 101.0)
    assert o._cambio(j((160, 90, 90)), 100.0 + ob.QUIETA_MAX)


def test_mientras_contesta_no_usa_la_tarjeta(tmp_path):
    import time
    o = ob.Objetos(tmp_path, detector=Falso([]))
    o.activa, o.ultima_pregunta = True, time.monotonic
    assert o.llego(b"x") is None


def test_dos_modelos_un_solo_nombre(tmp_path):
    class B(Falso):
        BUSCA, en_gpu = {"key": ("keys",)}, True
    c = [.4, .4, .2, .2]
    o = ob.Objetos(tmp_path, detector=Falso([_v("bottle", c, .8)]), buscador=B([_v("pill bottle", c, .5)]))
    assert [v["n"] for v in o.reconocer(b"")] == ["bottle"]
    o = ob.Objetos(tmp_path, detector=Falso([_v("bottle", c, .4)]), buscador=B([_v("pill bottle", c, .8)]))
    assert [v["n"] for v in o.reconocer(b"")] == ["pill bottle"]


def test_lo_dudoso_no_se_afirma(tmp_path):
    class B(Falso):
        BUSCA, en_gpu = {"key": ("keys",)}, True
    o = ob.Objetos(tmp_path, detector=Falso([_v("gun", [.1, .1, .2, .2], .82)]),
                   buscador=B([_v("lighter", [.5, .5, .2, .2], .52), _v("key", [.7, .1, .1, .1], .4)]))
    assert [v["n"] for v in o.reconocer(b"")] == ["key"]
    assert not ob.afirmable("gun") and not ob.afirmable("lighter") and ob.afirmable("cup")


def test_mis_llaves_incluye_la_llave_de_auto(tmp_path):
    o = ob.Objetos(tmp_path, detector=Falso([]))
    _llena(o, "mia:llave de auto")
    assert "llave de auto" in o.responder("¿dónde están mis llaves?")


def test_pasa_a_la_tarjeta_cuando_hay_sitio(tmp_path):
    import time

    class B(Falso):
        BUSCA, en_gpu = {}, False
    o = ob.Objetos(tmp_path, detector=Falso([]), buscador=B([]))
    libre = [500]

    async def vram():
        return libre[0]
    o.vram_libre = vram
    assert not asyncio.run(o._cabe_ahora())
    libre[0], o._reviso = 4000, time.monotonic()
    assert not asyncio.run(o._cabe_ahora())  # reviso hace nada
    o._reviso -= 200
    assert asyncio.run(o._cabe_ahora())


def test_al_lado_es_al_lado(tmp_path):
    llave, tijera = _v("key", [.1, .5, .05, .04]), _v("scissors", [.7, .5, .08, .08])
    assert ob.ubicar(llave, [llave, tijera])[2] == []  # en la otra punta de la mesa
    assert ob.ubicar(llave, [llave, _v("scissors", [.16, .5, .08, .08])])[2] == ["unas tijeras"]
    assert ob.ubicar(llave, [llave, _v("scissors", [.16, .5, .08, .08], .45)])[2] == []  # dudosa
    o = ob.Objetos(tmp_path, detector=Falso([]))
    cerca = _v("scissors", [.16, .5, .08, .08], .9)
    o._anotar([llave, tijera], _jpeg())
    o._anotar([llave, {**cerca, "nueva": False}], _jpeg())  # una caja vieja, de antes de mover la camara
    assert "tijeras" not in o.responder("¿dónde están mis llaves?")


def test_dos_nombres_en_la_misma_caja_queda_uno():
    a, b, c = _v("desk", [.1, .1, .5, .5], .6), _v("cabinet/shelf", [.11, .1, .5, .5], .8), _v("cup", [.2, .2, .1, .1], .7)
    assert [v["n"] for v in ob._un_nombre_por_cosa([a, b, c])] == ["cabinet/shelf", "cup"]

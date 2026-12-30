import asyncio
import base64
import io
import json
import time

import pytest
from PIL import Image, ImageDraw, ImageFont
from test_cerebro import entorno  # noqa: F401
from test_objetos import _v

from cerebro import papeles as pa

RENGLONES = ["TALLER EL SOL", "INVOICE 48213", "Date 12/30/2026", "Oil change and filter   89.95", "Tire rotation   24.50",
             "Shop supplies   6.10", "Subtotal   120.55", "Tax   8.44", "TOTAL DUE   $128.99", "Thank you for your business"]


def _hoja(giro=0, chica=False):
    im = Image.new("RGB", (1500, 1900), (90, 80, 70))
    d = ImageDraw.Draw(im)
    d.rectangle([150, 150, 1350, 1750], fill=(250, 250, 248))
    for i, r in enumerate(RENGLONES):
        d.text((220, 230 + i * 130), r, fill=(20, 20, 20), font=ImageFont.load_default(54))
    im = im.rotate(giro, expand=True)
    if chica:
        im = im.resize((im.width // 12, im.height // 12))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    return b.getvalue()


CLAUDE = {"documento": True, "legible": True, "tipo": "factura", "emisor": "Taller El Sol", "fecha": "12/30/2026", "total": "$128.99",
          "resumen": "Cambio de aceite y rotación de gomas.", "datos": [{"que": "Cambio de aceite", "valor": "$89.95"}], "texto": "\n".join(RENGLONES)}


class LectorFijo:
    def __init__(self, texto, letras=300, conf=.95):
        self.r = {"texto": texto, "letras": letras, "confianza": conf, "imagen": b"x"}

    def leer(self, _):
        return dict(self.r)


def _p(tmp_path, texto="\n".join(RENGLONES), claude=None, **k):
    p = pa.Papeles(tmp_path, lector=LectorFijo(texto, **k))
    if claude is not None:
        async def pregunta(t, j):
            return json.dumps(claude)
        p.preguntar_claude = pregunta
    return p


@pytest.mark.parametrize("giro", [0, 90, 180, 270])
def test_ocr_lee_la_hoja_de_cualquier_lado(giro):
    r = pa.Lector().leer(_hoja(giro))
    if not r["letras"]:
        pytest.skip("sin OCR en este equipo")
    assert "128.99" in r["texto"] and r["texto"].index("48213") < r["texto"].index("128.99") and pa.total_de(r["texto"]) == "$128.99"


def test_lee_guarda_y_contesta_por_la_factura(tmp_path):
    p = _p(tmp_path, claude=CLAUDE)
    r = asyncio.run(p.leer_ahora(foto=b"x"))
    assert p.frase(r) == "factura de Taller El Sol del 12/30/2026, total $128.99"
    t, clara = p.contexto("¿cuál es el monto total de la factura que te mostré?")
    assert clara and "TOTAL: $128.99\n" in t and "POR CONFIRMAR" not in t.split("Tipo:")[1]
    assert p.contexto("¿cuánto fue el total de esa factura?")[1]
    assert not p.contexto("¿ya llegó la factura de la luz?")[1] and p.contexto("¿qué hora es?") == ("", False)
    (f,) = (tmp_path / "adjuntos").glob("*.txt")  # al archivero, sin la foto
    assert "$128.99" in f.read_text(encoding="utf-8") and not list(tmp_path.rglob("*.jpg"))
    asyncio.run(p.leer_ahora(foto=b"x"))  # la misma hoja otra vez: no se repite
    assert len(p.lista()) == 1 and len(list((tmp_path / "adjuntos").glob("*.txt"))) == 1
    p.borrar(r["id"])
    assert p.lista() == [] and not list((tmp_path / "adjuntos").glob("*.txt"))


def test_un_monto_que_el_ocr_no_vio_queda_por_confirmar(tmp_path):
    p = _p(tmp_path, claude={**CLAUDE, "total": "$728.99"})
    r = asyncio.run(p.leer_ahora(foto=b"x"))
    assert "(por confirmar)" in p.frase(r) and "TOTAL: $728.99 [POR CONFIRMAR" in p.contexto("total de la factura que te mostré")[0]


def test_sin_claude_queda_el_ocr(tmp_path):
    async def cae(t, j):
        raise RuntimeError("sin cuota")
    p = _p(tmp_path)
    p.preguntar_claude = cae
    r = asyncio.run(p.leer_ahora(foto=b"x"))
    assert r["tipo"] == "factura" and r["total"] == "$128.99" and "por confirmar" in p.frase(r)


def test_ilegible_lo_dice_y_no_inventa(tmp_path):
    p = _p(tmp_path, "TALL 1", letras=20, conf=.4, claude=CLAUDE)
    assert asyncio.run(p.leer_ahora(b"x")) is None and "acércalo" in p.aviso and p.lista() == []
    t, clara = p.contexto("¿cuál es el total de la factura que te mostré?", time.time() - 600)
    assert clara and "no se alcanzo a leer" in t and "No inventes" in t


def test_un_libro_no_se_guarda(tmp_path):
    p = _p(tmp_path, claude={"documento": False})
    assert asyncio.run(p.leer_ahora(foto=b"x")) is None and p.lista() == []


def test_lee_solo_una_vez_por_papel_y_pide_la_foto_grande(tmp_path):
    p = _p(tmp_path, claude=CLAUDE)
    pedidos, cerca, lejos = [], [_v("book", [.2, .2, .4, .5], .5)], [_v("book", [.2, .2, .1, .1], .9)]

    async def mandar(d):
        pedidos.append(d)
        if d["t"] == "emu_foto":
            p.llego_foto({"id": d["id"], "jpeg": base64.b64encode(b"j" * 6000).decode()})
    p.mandar = mandar

    async def ver():
        assert p.llego(lejos, b"x") is None and p.llego(lejos, b"x") is None  # un libro al fondo, no
        assert p.llego(cerca, b"x") is None
        await p.llego(cerca, b"x")
        assert p.llego(cerca, b"x") is None  # ya la leyo
    asyncio.run(ver())
    assert [d["t"] for d in pedidos] == ["emu_foto", "emu_aviso"] and len(p.lista()) == 1 and p._foto_grande


def test_lee_esto_y_ordenes():
    for q in ("lee esto", "Halo, léeme este papel", "guarda esta factura", "¿qué dice este papel?"):
        assert pa.LEE_ESTO.match(pa.plano(q)), q
    for q in ("lee mis correos", "qué dice el contrato de la casa", "guarda la cita del lunes"):
        assert not pa.LEE_ESTO.match(pa.plano(q)), q


def test_en_la_conversacion_contesta_con_el_papel(entorno, monkeypatch):
    _, est, c, _ = entorno
    est.papeles.lector = LectorFijo("\n".join(RENGLONES))

    async def claude(t, j):
        return json.dumps(CLAUDE)
    est.papeles.preguntar_claude = claude
    asyncio.run(est.papeles.leer_ahora(foto=b"x"))
    a = est.asistente
    a._papel = ("q", *est.papeles.contexto("total de la factura que te mostré"))
    m = asyncio.run(a._contexto("q", "telefono"))
    assert "128.99" in m[-1]["content"]


def test_borroso_no_se_da_por_seguro(tmp_path):
    p = _p(tmp_path, claude=CLAUDE, conf=.8)
    assert "por confirmar" in p.frase(asyncio.run(p.leer_ahora(foto=b"x")))
    p = _p(tmp_path / "b", claude=CLAUDE, conf=.8)  # del video (640x480): los dos leian mal el mismo monto
    p.lector.r["lado"] = 640
    assert asyncio.run(p.leer_ahora(foto=b"x")) is None and "Actualiza" in p.aviso


def test_la_factura_mostrada_gana_a_los_documentos_guardados(entorno, monkeypatch):
    _, est, c, _ = entorno
    est.papeles.lector = LectorFijo("\n".join(RENGLONES))

    async def claude(t, j):
        return json.dumps(CLAUDE)
    est.papeles.preguntar_claude = claude
    asyncio.run(est.papeles.leer_ahora(foto=b"x"))
    a = est.asistente
    monkeypatch.setattr(a, "buscar_en_biblioteca", lambda *x, **k: "otro documento")
    vistos = []
    orig = a._contexto

    async def ctx(*x, **k):
        r = await orig(*x, **k)
        vistos.append(r[-1]["content"])
        return r
    monkeypatch.setattr(a, "_contexto", ctx)

    async def correr():
        async for _ in a.responder("yo hice un servicio al carro y te mostré un documento, ¿qué decía?", origen="prueba"):
            pass
    try:
        asyncio.run(correr())
    except Exception:  # noqa: BLE001 - sin modelo en las pruebas
        pass
    assert vistos and "128.99" in str(vistos) and a._doc["adjunto"] is None


def test_foto_del_papel_desde_la_pagina(entorno):
    _, est, c, _ = entorno
    vistas = []

    class L(LectorFijo):
        def leer(self, j):
            vistas.append(j)
            return super().leer(j)
    est.papeles.lector = L("\n".join(RENGLONES))

    async def claude(t, j):
        return json.dumps(CLAUDE)
    est.papeles.preguntar_claude = claude
    with c.websocket_connect("/emulador/ws") as ws:
        while json.loads(ws.receive_text())["t"] != "apr_estado":
            pass
        ws.send_text(json.dumps({"t": "pap_leer", "jpeg": base64.b64encode(b"foto grande").decode()}))
        for _ in range(20):
            d = json.loads(ws.receive_text())
            if d["t"] == "pap_lista":
                break
    assert vistas == [b"foto grande"] and "$128.99" in d["papeles"][0]["titulo"]

import asyncio
import io
import json

import numpy as np
import pytest
from test_cerebro import entorno  # noqa: F401
from test_objetos import Falso, _ram, _v  # noqa: F401

from cerebro import objetos as ob
from cerebro.aprender import Aprender

LUGARES = {"a": [.05, .5, .2, .2], "b": [.4, .5, .2, .2], "c": [.7, .5, .2, .2]}


def _foto():
    """Tres cosas de colores distintos, con textura (nitidas)."""
    from PIL import Image
    a = np.random.default_rng(1).integers(0, 60, (480, 640, 3)).astype(np.uint8)
    for k, (x, y, w, h) in zip((0, 1, 2), LUGARES.values()):
        a[int(y * 480):int((y + h) * 480), int(x * 640):int((x + w) * 640), k] += 190
    b = io.BytesIO()
    Image.fromarray(a).save(b, "JPEG", quality=95)
    return b.getvalue()


class PorColor:
    """Huella de mentira: el color medio (lo mismo da lo mismo)."""

    def calcular(self, recortes):
        v = np.array([np.asarray(r.convert("RGB").resize((8, 8)), np.float32).mean((0, 1)) - 60 for r in recortes], np.float32)
        return v / np.linalg.norm(v, axis=1, keepdims=True)


VISTOS = [_v("plate", LUGARES["a"], .9), _v("napkin", LUGARES["b"], .2), _v("toy", LUGARES["c"], .15), _v("person", [0, 0, .1, .1], .9)]


@pytest.fixture
def apr(tmp_path):
    a = Aprender(tmp_path, huellas=PorColor())
    a.poner(activa=True)
    return a


def test_recoge_agrupa_y_no_repite(apr):
    r = apr.mirar(_foto(), VISTOS, ob.nombre_es)
    assert (r["solas"], r["nuevas"], r["conocidas"]) == (1, 2, 0)
    assert [g["nombre"] for g in apr.lista("identificada")] == ["plato"]
    r = apr.mirar(_foto(), VISTOS, ob.nombre_es)
    assert (r["nuevas"], r["conocidas"]) == (0, 1) and len(apr.lista("pendientes")) == 2


def test_personas_y_cuarto_entero_no_se_recortan():
    p = _v("person", [.2, .1, .4, .8], .9)
    cara, mano = _v("glasses", [.35, .15, .1, .06], .5), _v("bottle", [.4, .7, .1, .15], .5)
    assert Aprender.candidatas([p, cara, mano, _v("bed", [0, 0, 1, .9], .9)]) == [mano]


def test_claude_identifica_y_lo_que_no_sabe_lo_ensena_el_usuario(apr):
    preguntas = []

    async def claude(texto, jpeg):
        preguntas.append((texto, len(jpeg)))
        return 'Claro: {"1": {"nombre": "cargador de celular", "seguro": true}, "2": {"nombre": "pieza de metal", "seguro": false}}'
    apr.preguntar_claude = claude
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    assert asyncio.run(apr.identificar())["hechas"] == 0 and not preguntas  # espera a tener una hoja completa
    assert asyncio.run(apr.identificar(todas=True))["hechas"] == 3  # las dos nuevas y el plato que dio por seguro el reconocedor
    assert "SOLO un JSON" in preguntas[0][0] and apr.hojas_hoy() == 1
    assert {g["nombre"] for g in apr.lista("identificada")} == {"plato", "cargador de celular"}
    (tuya,) = apr.lista("pendientes")
    assert tuya["tuya"] and tuya["idea"] == "pieza de metal"
    apr.ensenar(tuya["id"], "Abrelatas <b>de mi mamá")
    assert apr.lista("identificada")[0]["quien"] in ("tu", "claude", "reconocedor") and "Abrelatas bde mi mamá" in apr.nombres()
    # desde ya se reconoce, sin entrenar
    r = apr.mirar(_foto(), VISTOS, ob.nombre_es)
    assert r["conocidas"] == 3 and r["nuevas"] == 0
    apr.borrar(tuya["id"])
    assert len(apr.nombres()) == 2


def test_respuesta_rara_o_tope_no_pierde_nada(apr, monkeypatch):
    async def malo(texto, jpeg):
        return "no puedo"
    apr.preguntar_claude = malo
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    asyncio.run(apr.identificar(todas=True))
    assert "no pudo" in apr.aviso and len(apr.lista("pendientes")) == 2
    monkeypatch.setattr("cerebro.aprender.HOJAS_AL_DIA", 1)
    asyncio.run(apr.identificar(todas=True))
    assert "sigo mañana" in apr.aviso


def test_lo_aprendido_sirve_para_encontrarlo(tmp_path, apr):
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    por_x = sorted(apr.lista("pendientes"), key=lambda g: g["id"])
    apr.ensenar(por_x[0]["id"], "cargador de celular")
    apr.descartar(por_x[1]["id"])
    apr.poner(activa=False)
    o = ob.Objetos(tmp_path, detector=Falso(VISTOS))
    o.detector.mirar = lambda _, piso=.35: [v for v in VISTOS if v["p"] >= piso]
    o.aprender = apr
    o.activa = True

    async def ver():
        for _ in range(2):
            o._ultima = 0
            await o.llego(_foto())
    asyncio.run(ver())
    assert "«cargador de celular» hace un momento" in o.responder("¿dónde está el cargador?")
    assert "cargador de celular" in o.responder("dónde dejé el cargador del celular")
    assert o.responder("¿dónde está el cargador de la laptop?") is None
    assert ob.cosa_de_nombre("mis llaves") == "key" and ob.cosa_de_nombre("llaves del carro") == "mia:llaves del carro"
    assert ob.frase("mia:Mis lentes de sol") == "tus lentes de sol"


def test_nunca_la_cuenta_personal(entorno, monkeypatch):
    _, est, _, _ = entorno
    usadas = []

    async def responde(p, mensajes, foto, *a, **k):
        usadas.append(p["cuenta"])
        yield '{"1": {"nombre": "x", "seguro": true}}'
    monkeypatch.setattr("cerebro.servidor.proveedores.responder", responde)
    cuentas = {"p": {"tipo": "claude_code", "rol": "personal", "cuenta": "claude-pro"}}
    monkeypatch.setattr(est.asistente, "_activos_sin_pausa", lambda: cuentas)
    monkeypatch.setattr(est.asistente, "proveedor", lambda n: (n, cuentas[n]))
    with pytest.raises(RuntimeError, match="trabajo"):
        asyncio.run(est._claude_mira("x", b"x"))
    cuentas["t"] = {"tipo": "claude_code", "rol": "trabajo", "cuenta": "claude-pro-2"}
    asyncio.run(est._claude_mira("x", b"x"))
    assert usadas == ["claude-pro-2"]


def test_apartado_en_la_pagina(entorno):
    _, est, c, _ = entorno
    est.aprender.huellas = PorColor()
    est.aprender.mirar(_foto(), VISTOS, ob.nombre_es)

    def hasta(ws, tipo):
        for _ in range(40):
            d = json.loads(ws.receive_text())
            if d["t"] == tipo:
                return d
        raise AssertionError(tipo)
    with c.websocket_connect("/emulador/ws") as ws:
        ws.send_text(json.dumps({"t": "apr_lista", "lista": "pendientes"}))
        d = hasta(ws, "apr_lista")
        assert len(d["cosas"]) == 2 and d["cosas"][0]["fotos"][0]
        ws.send_text(json.dumps({"t": "apr_ensenar", "id": d["cosas"][0]["id"], "nombre": "inhalador", "lista": "pendientes"}))
        d = hasta(ws, "apr_lista")
        assert len(d["cosas"]) == 1 and "inhalador" in d["nombres"]
        ws.send_text(json.dumps({"t": "apr_ensenar", "id": d["cosas"][0]["id"], "nombre": " "}))
        assert "escribe" in hasta(ws, "aviso")["texto"]


def test_el_nombre_de_claude_no_arrastra_lo_que_no_se_parece(apr):
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    with apr._candado:
        bd = apr._base()
        g = [x["id"] for x in bd.execute("select id from grupos where estado='nueva' order by id")]
        bd.execute("update vistas set grupo=? where grupo=?", (g[0], g[1]))
        bd.execute("delete from grupos where id=?", (g[1],))
        v = bd.execute("select id from vistas where grupo=? order by id", (g[0],)).fetchall()
        apr._apartar_distintas(bd, g[0], v[0]["id"])
        assert [x["id"] for x in bd.execute("select id from vistas where grupo=?", (g[0],))] == [v[0]["id"]]
    assert len(apr.lista("pendientes")) == 2


def _siembra(a, por_cosa=12, nombres=("llaves", "cargador", "inhalador", "gorra"), ruido=.9):
    """Huellas de mentira: cada cosa es una direccion; el ruido cambia sobre todo en unas pocas direcciones comunes."""
    rng = np.random.default_rng(3)
    centro, comun = rng.normal(size=(len(nombres), 64)), rng.normal(size=(4, 64))
    with a._candado:
        bd = a._base()
        for i, n in enumerate(nombres):
            g = bd.execute("insert into grupos (estado, nombre, idea, quien, veces, primera, ultima) values ('identificada',?,'','tu',1,1,1)", (n,)).lastrowid
            for _ in range(por_cosa):
                h = centro[i] + ruido * rng.normal(size=4) @ comun + .2 * rng.normal(size=64)
                h = (h / np.linalg.norm(h)).astype(np.float32)
                v = bd.execute("insert into vistas (grupo, archivo, caja, huella, ts) values (?,'','[0,0,1,1]',?,1)", (g, h.tobytes())).lastrowid
                (a.raiz / "recortes" / f"{v}.jpg").write_bytes(b"x")
                bd.execute("update vistas set archivo=? where id=?", (f"{v}.jpg", v))
        bd.commit()


def test_entrena_mejora_y_borra_las_imagenes(apr):
    from cerebro.aprender import IGUAL, _examen
    _siembra(apr)
    with apr._candado:
        g = apr._base().execute("insert into grupos (estado, nombre, idea, quien, veces, primera, ultima) values ('tuya','','','',1,9e9,9e9)").lastrowid
        apr._bd.execute("insert into vistas (grupo, archivo, caja, huella, ts) values (?,'pend.jpg','[0,0,1,1]',?,1)", (g, b""))
    (apr.raiz / "recortes" / "pend.jpg").write_bytes(b"x")
    r = apr.entrenar()
    assert r["ejemplos"] == 48 and r["cosas"] == 4 and r["borradas"] == 48
    assert r["ajuste"] and r["acierto"] > .9 and r["falsos"] < .05
    assert [f.name for f in (apr.raiz / "recortes").iterdir()] == ["pend.jpg"]  # lo que falta ensenar se queda
    m, umbral = apr._ajuste_actual()
    assert m is not None and umbral != IGUAL
    # sin imagenes sigue reconociendo, y se puede volver a entrenar
    ids, h, _ = apr._conocidas()
    assert apr._parecidas([{"caja": [0, 0, 1, 1]}], h[:1])[0]["mia"] == "llaves"
    assert apr.entrenar()["acierto"] == r["acierto"] and apr.estado()["entreno"]["borradas"] == 0
    assert callable(_examen)


def test_si_el_entrenamiento_falla_no_borra_nada(apr, monkeypatch):
    _siembra(apr)
    monkeypatch.setattr("cerebro.aprender._examen", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        apr.entrenar()
    assert len(list((apr.raiz / "recortes").iterdir())) == 48 and not apr._entrenando


def test_lo_conocido_no_guarda_imagen_y_lo_lleno_se_renueva(apr, monkeypatch):
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    for g in apr.lista("pendientes"):
        apr.ensenar(g["id"], f"cosa {g['id']}")
    apr.entrenar()
    assert not list((apr.raiz / "recortes").iterdir()) and not (apr.raiz / "imagenes").exists()
    antes = apr._base().execute("select count(*) from vistas").fetchone()[0]

    class Girada(PorColor):  # la misma cosa, vista distinta
        def calcular(self, recortes):
            v = super().calcular(recortes) @ np.array([[.85, .53, 0], [0, .85, .53], [.53, 0, .85]], np.float32)
            return v / np.linalg.norm(v, axis=1, keepdims=True)
    apr.huellas = Girada()
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    assert apr._base().execute("select count(*) from vistas where solo=1").fetchone()[0] > 0
    assert apr._base().execute("select count(*) from vistas").fetchone()[0] > antes
    assert not list((apr.raiz / "recortes").iterdir())


def test_fotos_aprobadas_se_usan_y_se_borran(tmp_path, apr):
    from cerebro.ensenar_objetos import Ensenar
    e = Ensenar(tmp_path)
    a, b, c = (e.agregar(_foto(), "mi gorra") for _ in range(3))
    e.marcar({i: [{"cosa": "mi gorra", "c": LUGARES["a"]}] for i in (a, b)})
    e.revisar(a, "buena")
    e.revisar(b, "mala")
    apr.entrenar(e)
    assert "mi gorra" in apr.nombres() and [f.stem for f in e.fotos.iterdir()] == [c]
    assert e.estado()["cosas"][0]["buenas"] == 1
    assert apr._base().execute("select count(*) from vistas").fetchone()[0] == 1


def test_cuando_toca_entrenar(apr):
    import time
    assert not apr.toca_entrenar()
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    hoy4 = time.mktime((*time.localtime(time.time() + 86400)[:3], 4, 0, 0, 0, 0, -1))
    assert not apr.toca_entrenar() or time.localtime().tm_hour < 6
    assert apr.toca_entrenar(hoy4 + 86400) and apr.toca_entrenar(time.time() + 40 * 3600)
    apr.entrenar()
    assert not apr.toca_entrenar(time.time() + 40 * 3600)  # nada nuevo

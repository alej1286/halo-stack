import asyncio
import base64
import json

import numpy as np
import pytest
from test_aprender import LUGARES, VISTOS, PorColor, _foto
from test_cerebro import entorno  # noqa: F401
from test_objetos import Falso, _ram, _v  # noqa: F401

from cerebro import casa as cs
from cerebro import objetos as ob
from cerebro.aprender import Aprender


def _llena(c, partes=("cocina", "sala", "baño"), n=15, ruido=.5):
    rng = np.random.default_rng(4)
    centros = {p: rng.normal(size=64) for p in partes}

    def vista(p):
        h = centros[p] + ruido * rng.normal(size=64)
        return (h / np.linalg.norm(h)).astype(np.float32)
    c.empezar()
    for p in partes:
        c.entrar(p)
        for i in range(n):
            c.recorrido["ts"] = 0
            c.mirar(vista(p))
    c._base().execute("update huellas set ts=id*10")
    c._memo = None
    c.terminar()
    return vista


def test_recorrido_y_despues_sabe_donde_esta(tmp_path):
    c = cs.Casa(tmp_path)
    vista = _llena(c)
    assert [z["nombre"] for z in c.zonas()] == ["la cocina", "la sala", "el baño"] and all(z["acierto"] > .9 for z in c.zonas())
    c.mirar(vista("sala"))
    assert c.actual() == ""  # una sola imagen no basta
    for _ in range(4):
        c.mirar(vista("sala"))
    assert c.actual() == "en la sala"
    c._ultimas.clear()
    rng = np.random.default_rng(9)
    for _ in range(6):
        h = rng.normal(size=64)
        c.mirar((h / np.linalg.norm(h)).astype(np.float32))
    assert c.actual() == ""  # algo que nunca vio: no adivina
    c.borrar(c.zonas()[0]["id"])
    assert len(c.zonas()) == 2


def test_nombres_y_ordenes():
    assert [cs.limpio(x) for x in ("Cocina", "mi cuarto", "el cuarto del bebé", "Baño", "balcón", "la entrada")] == [
        "la cocina", "tu cuarto", "el cuarto del bebé", "el baño", "el balcón", "la entrada"]
    for q in ("empieza el recorrido de la casa", "vamos a hacer un tour por la casa", "Halo, quiero darte un tour"):
        assert cs.EMPIEZA.search(cs.plano(q)), q
    assert cs.TERMINA.search("termina el recorrido") and cs.es_parte("el cuarto del bebé") and not cs.es_parte("el termostato")
    assert cs.ESTO_ES.match("esto es la cocina") and cs.ESTO_ES.match("eso no es un espejo esto es el cerrojo").group(1) == "el cerrojo"
    assert not cs.ESTO_ES.match("que es esto")


def test_lo_que_ve_queda_en_su_parte_y_contesta(tmp_path):
    c = cs.Casa(tmp_path)
    vista = _llena(c)
    o = ob.Objetos(tmp_path, detector=Falso([]))
    o.casa = c
    # ya conoce la casa y no esta claro donde esta: no adivina por los muebles
    cosas = [_v("key", [.5, .5, .05, .05]), _v("refrigerator", [0, 0, .2, .8]), _v("oven", [.3, .1, .2, .3])]
    o._anotar(cosas, b"", True)
    assert "cocina" not in o.responder("¿dónde están mis llaves?")
    for _ in range(5):
        c.mirar(vista("baño"))
    o._anotar(cosas, b"", True)
    assert "en el baño" in o.responder("¿dónde están mis llaves?")
    for _ in range(3):
        c.anotar_cosas({"espejo", "mia"})
    t, clara = o.contexto("¿qué hay en el baño?")
    assert clara and "el baño (al lado: la sala): " in t and "espejo" in t


def test_sin_recorrido_no_inventa_el_cuarto(tmp_path):
    o = ob.Objetos(tmp_path, detector=Falso([]))
    cosas = [_v("key", [.5, .5, .05, .05]), _v("refrigerator", [0, 0, .2, .8]), _v("oven", [.3, .1, .2, .3])]
    o._anotar(cosas, b"", True)
    assert "en la cocina" in o.responder("¿dónde están mis llaves?")  # lo anotado antes, por los muebles
    o.casa = cs.Casa(tmp_path)
    assert "cocina" not in o.responder("¿dónde están mis llaves?")
    o._anotar(cosas, b"", True)
    assert "cocina" not in o.responder("¿dónde están mis llaves?")
    o.casa.entrar("cocina")
    assert "en la cocina" in o.responder("¿dónde están mis llaves?")


def test_senalar_corrige_al_reconocedor(tmp_path):
    a = Aprender(tmp_path, huellas=PorColor())
    a.poner(activa=True)
    a.mirar(_foto(), [_v("mirror", LUGARES["a"], .95), VISTOS[1]], ob.nombre_es)
    assert [g["nombre"] for g in a.lista("identificada")] == ["espejo"] and len(a.lista("pendientes")) == 1
    o = ob.Objetos(tmp_path, detector=Falso([_v("mirror", LUGARES["a"], .95)]))
    o.detector.mirar = lambda _, piso=.35: [_v("mirror", LUGARES["a"], .95)]
    o.aprender = a
    assert asyncio.run(o.ensenar_aqui("el cerrojo", _foto(), punto=(.1, .6))) == "cerrojo"
    m = a.nombrar(_foto(), [_v("mirror", LUGARES["a"], .95)])
    assert m[0]["mia"] == "cerrojo" and m[0]["quien"] == "tu"
    with pytest.raises(ValueError):
        a.ensenar_caja(_foto(), LUGARES["a"], "  ")
    # y lo pendiente que es igual queda identificado
    a.ensenar_caja(_foto(), LUGARES["b"], "termostato")
    assert a.lista("pendientes") == []


def test_lo_seguro_del_reconocedor_tambien_lo_revisa_claude(tmp_path):
    a = Aprender(tmp_path, huellas=PorColor())
    a.poner(activa=True)
    a.mirar(_foto(), [_v("clock", LUGARES["a"], .9), _v("clock", LUGARES["b"], .9)], ob.nombre_es)
    assert len(a.lista("identificada")) == 2  # mismo nombre, pero no se parecen: van aparte

    async def claude(t, j):
        return json.dumps({"1": {"nombre": "termostato", "seguro": True}, "2": {"nombre": "x", "seguro": False}})
    a.preguntar_claude = claude
    asyncio.run(a.identificar(todas=True))
    assert sorted(g["nombre"] for g in a.lista("identificada")) == ["reloj de pared", "termostato"] and a.lista("pendientes") == []
    assert asyncio.run(a.identificar(todas=True))["hechas"] == 0  # no se pregunta dos veces


def test_presentar_la_casa_hablando(entorno):
    _, est, _, _ = entorno
    est.aprender.huellas = PorColor()
    est.objetos.detector = Falso([])
    est.objetos.detector.mirar = lambda _, piso=.35: []
    est.objetos.buscador = None
    f = lambda t: asyncio.run(est._orden_camara(t))  # noqa: E731
    assert f("esto es la cocina") is None  # sin camara es conversacion
    est.emulador.celular["conectado"], est.emulador.ultimo_cuadro = True, base64.b64encode(_foto()).decode()
    assert "empecemos" in f("Halo, quiero presentarte mi casa") and est.aprender.activa and est.objetos.recordar
    assert f("Esta es la entrada.").startswith("Bien, la entrada.")
    assert f("Ahora pasamos a la sala").startswith("Bien, la sala.")
    assert "Anotado: termostato, en la sala." in f("aquí está el termostato")
    r = f("Aquí queda la cocina, y aquí tengo el refrigerador, y ahí está la cafetera")
    assert r.startswith("Bien, la cocina.") and "refrigerador, cafetera" in r
    assert f("ahora estoy en el cuarto de Leo").startswith("Bien, el cuarto de Leo.")
    z = {x["nombre"]: x for x in est.casa.zonas()}
    assert z["la sala"]["junto"] == ["la entrada", "la cocina"] and z["la cocina"]["dichas"] == ["refrigerador", "cafetera"]
    c = est.casa
    assert c.responder("¿Dónde está el termostato?") == "Termostato: en la sala."
    assert c.responder("¿en qué parte de la casa está la cafetera?") == "Cafetera: en la cocina."
    assert c.responder("¿dónde queda la sala?") == "La sala está al lado de la entrada y de la cocina."
    assert c.responder("¿dónde está el pasaporte?") is None and c.responder("¿dónde está Miami?") is None
    t, clara = c.contexto("¿qué hay en la cocina?")
    assert clara and "cafetera" in t and "termostato" not in t
    assert "ya conozco 4 partes" in f("eso es todo") and c.recorrido is None and not est.aprender.activa
    for q in ("estoy en la oficina", "esto es muy raro", "¿qué es esto?", "aquí está la factura", "voy a la cocina"):
        assert f(q) is None, q
    assert "Anotado: cerrojo" in f("esto es el cerrojo") and {"termostato", "cerrojo"} <= set(est.aprender.nombres())


def test_lo_visto_en_el_recorrido_toma_su_nombre_despues(tmp_path):
    a, c = Aprender(tmp_path, huellas=PorColor()), cs.Casa(tmp_path)
    c.aprendidas, a.zona = a.por_zona, lambda: (c.recorrido or {}).get("zona") or 0
    a.poner(activa=True)
    c.entrar("la cocina")
    for _ in range(2):
        a.mirar(_foto(), [VISTOS[1]], ob.nombre_es)
    assert c.zonas()[0]["cosas"] == []  # nadie sabe que es todavia
    a.ensenar(a.lista("pendientes")[0]["id"], "tostadora vieja")
    assert c.zonas()[0]["cosas"] == ["tostadora vieja"] and c.responder("¿dónde está la tostadora?") == "En el recorrido por tu casa vi tostadora vieja en la cocina."


def test_lo_que_nadie_reviso_no_entrena_y_sin_foto_se_aparta(tmp_path):
    a = Aprender(tmp_path, huellas=PorColor())
    a.poner(activa=True)
    a.mirar(_foto(), [_v("mirror", LUGARES["a"], .95)], ob.nombre_es)

    async def claude(t, j):
        return "{}"
    a.preguntar_claude = claude
    assert a.entrenar()["borradas"] == 0 and a.lista("identificada")[0]["archivos"]  # espera a que Claude lo mire
    a._base().execute("update vistas set archivo=''")
    a._bd.commit()
    a.cerrar()
    b = Aprender(tmp_path, huellas=PorColor())
    assert b.lista("identificada") == [] and b._base().execute("select count(*) from vistas").fetchone()[0] == 1
    # y si Claude esta apagado, vale lo del reconocedor y se limpia
    b.mirar(_foto(), [_v("clock", LUGARES["b"], .95)], ob.nombre_es)
    assert b.entrenar()["borradas"] == 1 and b.lista("identificada")[0]["archivos"]  # la suelta; la suya espera otros angulos


def test_por_el_camino_de_verdad(entorno):
    """Lo mismo, entrando por donde entra lo que se le habla: ninguna otra regla se lo queda."""
    _, est, _, _ = entorno
    est.aprender.huellas = PorColor()
    est.objetos.detector = Falso([])
    est.objetos.detector.mirar = lambda _, piso=.35: []
    est.objetos.buscador = None
    est.emulador.celular["conectado"], est.emulador.ultimo_cuadro = True, base64.b64encode(_foto()).decode()

    async def di(t):
        return "".join([x["texto"] async for x in est.asistente.responder(t, origen="lentes") if x["t"] == "fin"])

    async def todo():
        return [await di(t) for t in ("Te presento mi casa.", "Esta es la entrada.", "Aquí está el termostato.", "Ahora vamos a la cocina.", "Aquí tengo la cafetera.",
                                      "Eso es todo.", "¿Dónde está el termostato?", "¿En qué parte de la casa está la cafetera?", "¿Dónde queda la cocina?")]
    r = asyncio.run(todo())
    assert "empecemos" in r[0] and r[1].startswith("Bien, la entrada") and "termostato, en la entrada" in r[2] and r[3].startswith("Bien, la cocina")
    assert "cafetera, en la cocina" in r[4] and "ya conozco 2 partes" in r[5]
    assert r[6:] == ["Termostato: en la entrada.", "Cafetera: en la cocina.", "La cocina está al lado de la entrada."]


def test_su_recorrido_de_verdad_sin_formulas(entorno):
    """Las frases que dijo recorriendo la casa y que Halo no entendio (o contesto inventando)."""
    _, est, _, _ = entorno
    est.aprender.huellas = PorColor()
    est.objetos.detector = Falso([])
    est.objetos.detector.mirar = lambda _, piso=.35: []
    est.objetos.buscador = None
    f = lambda t: asyncio.run(est._orden_camara(t, "halo"))  # noqa: E731
    assert f("en la sala") is None  # sin los lentes encendidos es conversacion
    est.emulador.celular["conectado"], est.emulador.ultimo_cuadro = True, base64.b64encode(_foto()).decode()
    assert f("Esto es un Echo Dot de Alexa.") == "Anotado: Echo Dot de Alexa. ¿En qué parte de la casa estamos?"
    assert f("en la sala").startswith("Bien, la sala.") and est.casa.recorrido
    assert f("¿Todo esto está en la cocina?").startswith("Bien, la cocina.")  # Whisper le puso signos de pregunta
    assert "por aquí se va al cuarto" in f("Y por acá se accede al cuarto.")
    assert est.casa.recorrido["nombre"] == "la cocina"  # aun no ha entrado
    assert f("Vamos a hacer una cosa.") == "Te sigo."
    assert f("ahora en el cuarto").startswith("Bien, el cuarto.")
    assert "cama, en el cuarto" in f("Acá está la cama.")
    z = {x["nombre"]: x for x in est.casa.zonas()}
    assert z["la sala"]["dichas"] == ["echo dot de alexa"] and z["el cuarto"]["dichas"] == ["cama"]
    assert set(z["la cocina"]["junto"]) == {"la sala", "el cuarto"}
    assert f("¿dónde está mi pasaporte?") is None  # una pregunta de verdad sigue su camino
    assert "ya conozco 3 partes" in f("eso es todo")
    for q in ("recuérdame comprar leche en la cocina mañana", "aquí está la factura", "mándale un mensaje a Ana", "¿qué hay en la cocina?", "Toma esa con silla."):
        assert f(q) is None, q


def test_no_aprende_otra_parte_si_se_fue_sin_decirlo(tmp_path):
    c = cs.Casa(tmp_path)
    vista = _llena(c)
    c.entrar("la sala")
    c.recorrido.update(ts=0, dicho=c.recorrido["dicho"] - cs.MIRA - 1)
    antes = c.recorrido["van"]
    c.mirar(vista("cocina"))
    assert c.recorrido["van"] == antes and "Dime en qué parte" in c.recorrido["aviso"] and c.id_actual() == 0
    c.recorrido["dicho"] -= 300
    c.mirar(vista("cocina"))
    assert c.recorrido is None


def test_senalar_dos_veces_lo_mismo_es_un_perfil(tmp_path):
    a = Aprender(tmp_path, huellas=PorColor())
    a.poner(activa=True)
    a.mirar(_foto(), [VISTOS[1]], ob.nombre_es)  # pendiente
    a.ensenar_caja(_foto(), LUGARES["b"], "Echo Dot")
    a.ensenar_caja(_foto(), LUGARES["b"], "Echo Dot")
    assert [g["nombre"] for g in a.lista("identificada")] == ["Echo Dot"] and a.lista("pendientes") == []


# ---------------------------------------------------------------- lo que dijo bajito y lo que quedo en otra parte
class _Oido:
    """Whisper inventado: siempre "oye" lo mismo, con muy poco sonido."""
    def __init__(self, texto):
        self.texto = texto

    def transcribe(self, audio, **_):
        from types import SimpleNamespace as N
        return [N(avg_logprob=-.2, no_speech_prob=.1, text=self.texto)], None


@pytest.mark.parametrize("dijo, en_recorrido, sale", [
    ("El cuarto.", True, "El cuarto."), ("Baño.", True, "Baño."), ("El cuarto.", False, ""), ("Gracias.", True, ""), ("Cuarto lugar.", True, ""), ("Estudio mucho.", True, ""), ("¿Qué?", True, "")])
def test_el_nombre_de_una_parte_no_es_ruido_en_el_recorrido(entorno, monkeypatch, dijo, en_recorrido, sale):  # noqa: F811
    from cerebro import voz
    est = entorno[1]
    w = voz.Whisper({"idioma": "es"})
    w.esperada = est.whisper.esperada  # la que puso el servidor
    monkeypatch.setattr(w, "_cargar", lambda: _Oido(dijo))
    monkeypatch.setattr(w, "_espanol_o_ingles", lambda *_: "es")
    monkeypatch.setattr(voz, "energia", lambda a: (900.0, .1))  # se oyo apenas un golpe de voz
    if en_recorrido:
        est.casa.empezar()
    assert w._transcribir(np.zeros(32000, np.float32), "") == sale


def test_mover_lo_de_una_parte_a_la_suya(tmp_path):
    c = cs.Casa(tmp_path)
    vista = _llena(c, n=12)
    bano = [z["id"] for z in c.zonas() if z["nombre"] == "el baño"][0]
    sala = [z["id"] for z in c.zonas() if z["nombre"] == "la sala"][0]
    bd = c._base()
    for i in range(8):  # dijo "el baño" y no se le oyo: quedaron como de la sala
        bd.execute("insert into huellas (zona, huella, ts) values (?,?,?)", (sala, vista("baño").tobytes(), 5000 + i * 10))
    for nombre, veces, ts in (("bañera", 1, 5010), ("lavamanos", 7, 9000), ("sofá", 9, 5010), ("mesa", 4, 300)):
        bd.execute("insert into cosas values (?,?,?,?)", (sala, nombre, veces, ts))
    bd.execute("insert into dichas values (?,?,5030)", (sala, "toallero"))
    bd.execute("insert into dichas values (?,?,40)", (sala, "televisor"))
    bd.commit()
    c._memo = c._notas = None
    antes = {z["nombre"]: z["acierto"] for z in c.zonas()}
    assert c.mover(5000, 5100, "la sala", "el baño", ["lavamanos", "Nevera"]) == {
        "vistas": 8, "de": sala, "a": bano, "dudosas": ["sofá"], "faltan": ["nevera"]}
    despues = {z["nombre"]: z for z in c.zonas()}
    assert despues["la sala"]["vistas"] == 12 and despues["el baño"]["vistas"] == 20
    assert despues["la sala"]["acierto"] > antes["la sala"]
    assert {(f["zona"], f["nombre"]) for f in bd.execute("select * from cosas")} == {
        (bano, "bañera"), (bano, "lavamanos"), (sala, "sofá"), (sala, "mesa")}
    assert c.responder("¿Dónde está el toallero?") == "Toallero: en el baño." and "sala" in c.responder("¿Dónde está el televisor?")
    assert c.mover(5000, 5100, "la sala", "el baño")["vistas"] == 0  # otra vez: nada que mover
    assert c.mover(0, 9999, "la sala", "Sala") == {} and "sala" in c.responder("¿Dónde está el televisor?")  # la misma: no borra
    assert c.mover(5000, 5100, "el garaje", "el baño") == {} == c.mover(5000, 5100, "la sala", "el termostato")
    assert len(c.zonas()) == 3  # no crea partes por una orden mala


def test_correcciones_de_la_casa_al_arrancar(entorno):  # noqa: F811
    from cerebro import arranque
    cfg, est, _, _ = entorno
    c = est.casa
    _llena(c)
    sala = [z["id"] for z in c.zonas() if z["nombre"] == "la sala"][0]
    c._base().execute("update huellas set ts=7000 where id in (select id from huellas where zona=? limit 5)", (sala,))
    c._base().commit()
    est.aprender._base().execute("insert into grupos (estado, nombre, quien, veces, primera, ultima, visto_claude, zona) values ('nueva','','',1,7000,7000,0,?)", (sala,))
    est.aprender._base().execute("insert into grupos (estado, nombre, quien, veces, primera, ultima, visto_claude, zona) values ('nueva','','',5,10,7001,0,?)", (sala,))
    est.aprender._base().execute("insert into grupos (estado, nombre, quien, veces, primera, ultima, visto_claude, zona) values ('nueva','','',5,10,20,0,?)", (sala,))
    est.aprender._base().commit()
    est.objetos._base().execute("insert into vistos (cosa, sitio, cuarto, cerca, p, primera, ultima, foto) values ('pillow','sobre la cama','en la sala','[]',.9,7000,7000,'')")
    est.objetos._base().commit()
    ruta = cfg.carpeta / "casa-correcciones.json"
    buena = {"desde": 6990, "hasta": 7010, "de": "la sala", "a": "el cuarto"}
    for mala in ({**buena, "de": "la salita"}, {**buena, "a": "el termostato"}, {**buena, "desde": "ayer"}, {**buena, "a": "Sala"}, {"de": "la sala"}):
        ruta.write_text(json.dumps([buena, mala]), encoding="utf-8")  # una mala: no se aplica ninguna y el archivo se queda
        asyncio.run(arranque._correcciones(est))
        assert ruta.exists() and "el cuarto" not in [z["nombre"] for z in c.zonas()]
    assert not (cfg.carpeta / "respaldos").exists() or not list((cfg.carpeta / "respaldos").glob("*asa*"))
    ruta.write_text("\ufeff" + json.dumps([buena]), encoding="utf-8")  # como lo guarda el Bloc de notas
    copias = []
    real = est.revision.copia
    est.revision.copia = lambda: copias.append(c._base().execute("select count(*) from huellas where zona=?", (sala,)).fetchone()[0]) or real()
    asyncio.run(arranque._correcciones(est))
    assert not ruta.exists() and list(cfg.carpeta.glob("casa-correcciones-aplicadas-*.json"))
    assert copias == [15]  # la copia se hizo una vez, con lo de antes
    cuarto = [z for z in c.zonas() if z["nombre"] == "el cuarto"][0]
    assert cuarto["vistas"] == 5
    assert [f[0] for f in est.aprender._base().execute("select zona from grupos order by ultima")] == [sala, cuarto["id"], cuarto["id"]]
    assert est.objetos._base().execute("select cuarto from vistos where ultima=7000").fetchone()[0] == "en el cuarto"

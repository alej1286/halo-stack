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
    assert clara and "el baño: " in t and "espejo" in t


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


def test_hablando_con_la_camara(entorno):
    _, est, c, _ = entorno
    est.aprender.huellas = PorColor()
    est.objetos.detector = Falso([])
    est.objetos.detector.mirar = lambda _, piso=.35: []
    est.objetos.buscador = None
    f = est._orden_camara
    assert asyncio.run(f("esto es la cocina")) is None  # sin camara es conversacion
    est.emulador.celular["conectado"], est.emulador.ultimo_cuadro = True, base64.b64encode(_foto()).decode()
    assert "Empezamos" in asyncio.run(f("Halo, empieza el recorrido de la casa"))
    assert asyncio.run(f("Esto es la cocina.")).startswith("Bien, la cocina.") and est.casa.recorrido["nombre"] == "la cocina"
    assert asyncio.run(f("ahora estoy en el cuarto de Leo")).startswith("Bien, el cuarto de Leo.")
    assert asyncio.run(f("Esto es el termostato")) == "Anotado: eso es termostato. Muéstramelo desde otro lado y repítelo si quieres que lo aprenda mejor."
    assert "terminé" in asyncio.run(f("termina el recorrido")) and est.casa.recorrido is None
    for q in ("estoy en la oficina", "esto es muy raro", "¿qué es esto?", "eso es lo que te dije ayer"):
        assert asyncio.run(f(q)) is None, q
    assert "termostato" in est.aprender.nombres()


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
    assert b.entrenar()["borradas"] == 2  # la suya y la que quedo suelta

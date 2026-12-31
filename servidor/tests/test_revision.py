"""Que lo aprendido no se contamine: lo que se confirma, lo que se quita y lo que entra por un video."""
import asyncio
import json
import time
import zipfile

import numpy as np
import pytest
from test_aprender import VISTOS, Falso, PorColor, _foto, _vista, entorno  # noqa: F401

from cerebro import objetos as ob
from cerebro import videos as vd
from cerebro.aprender import Aprender
from cerebro.casa import Casa
from cerebro.objetos import Objetos
from cerebro.revision import Revision


@pytest.fixture
def todo(tmp_path):
    a = Aprender(tmp_path, huellas=PorColor())
    o = Objetos(tmp_path, detector=Falso([]))
    c = Casa(tmp_path)
    o.aprender, o.casa = a, c
    a._base()
    return a, o, c, Revision(tmp_path, a, o, c)


def _visto(o, cosa, p=.7, grupo=0, quien="", hace=0, foto=""):
    t = time.time() - hace
    i = o._base().execute("insert into vistos (cosa, sitio, cuarto, cerca, p, primera, ultima, foto, grupo, quien) values (?,'sobre la mesa','','[]',?,?,?,?,?,?)",
                          (cosa, p, t, t, foto, grupo, quien)).lastrowid
    o._bd.commit()
    return i


def _lado(a, v, n):
    a._base().execute("update vistas set lado=? where id=?", (n, v))
    a._bd.commit()


def test_corregir_y_confirmar_desde_la_lista(todo):
    a, o, _, _ = todo
    g, _ = _vista(a, "chancletas", "reconocedor", [1, 0, 0])
    a._bd.execute("update grupos set visto_claude=0")
    i = _visto(o, "slippers", grupo=g)
    otra = _visto(o, "slippers", grupo=g, hace=500)
    libre = _visto(o, "cup")
    assert all(x["por_confirmar"] for x in o.lista())
    assert "Me pareció ver" in o.responder("¿dónde están mis chancletas?")
    r = o.corregir(i, "pantuflas de Ana")
    assert r == {"nombre": "pantuflas de Ana", "aprendido": True}
    assert (a.lista("identificada")[0]["nombre"], a.lista("identificada")[0]["quien"]) == ("pantuflas de Ana", "tu")
    assert {x["cosa"] for x in o._base().execute("select cosa from vistos where id in (?,?)", (i, otra))} == {"mia:pantuflas de Ana"}
    assert o.corregir(libre)["nombre"] == "taza"  # estaba bien: solo se confirma
    assert not any(x["por_confirmar"] for x in o.lista()) and o.responder("¿dónde está mi taza?").startswith("Vi una taza")
    with pytest.raises(ValueError):
        o.corregir(999, "x")


def test_si_claude_corrige_el_perfil_cambia_donde_quedo(todo):
    a, o, _, _ = todo
    g, _ = _vista(a, "taza", "reconocedor", [1, 0, 0])
    n, _ = _vista(a, "", "", [0, 1, 0], "nueva")
    unida, _ = _vista(a, "", "", [0, 0, 1], "nueva")
    a._bd.execute("update grupos set visto_claude=0")
    i, j, k = _visto(o, "cup", grupo=g), _visto(o, "bottle", grupo=n), _visto(o, "fork", grupo=unida)
    a._bd.execute("update grupos set nombre='vela aromatica', quien='claude', visto_claude=1 where id=?", (g,))
    a._bd.execute("update grupos set estado='descartada' where id=?", (n,))
    a._unir(a._bd, g, unida)
    a._bd.commit()
    o.tomar_nombres()
    f = {x["id"]: (x["cosa"], x["quien"]) for x in o._base().execute("select * from vistos")}
    assert f == {i: ("mia:vela aromatica", "claude"), k: ("mia:vela aromatica", "claude")} and j not in f


def test_la_limpieza_a_fondo_deja_lo_bueno_y_guarda_copia(todo, tmp_path):
    a, o, c, rev = todo
    buena, v1 = _vista(a, "taza", "claude", [1, 0, 0])
    borrosa, v2 = _vista(a, "algo", "claude", [0, 1, 0])
    mia, v3 = _vista(a, "llaves", "tu", [0, 0, 1])
    pend, v4 = _vista(a, "", "", [.6, .8, 0], "nueva")
    mala, v5 = _vista(a, "", "", [.6, 0, .8], "nueva")
    for v, n in ((v1, 400), (v2, 90), (v3, 90), (v4, 300), (v5, 80)):
        _lado(a, v, n)
    a._bd.execute("insert into grupos (estado, nombre, quien, veces, primera, ultima) values ('apartada','espejo','reconocedor',1,0,0)")
    a._bd.commit()
    (a.raiz / "recortes" / "huerfana.jpg").write_bytes(b"x")
    c.crear("cocina")
    _visto(o, "cup", p=.9, hace=60)
    ult = _visto(o, "cup", p=.8)
    _visto(o, "key", p=.4)
    _visto(o, "book", p=.9, hace=3 * 86400)
    conf = _visto(o, "mia:llaves", quien="perfil", hace=9 * 86400)
    o._bd.execute("update vistos set cuarto='en el baño'")
    r = rev.revisar(a_fondo=True)
    assert {x["id"] for x in a._bd.execute("select id from grupos")} == {buena, mia, pend}
    assert (r["sin_foto_clara"], r["sueltos"], r["sitios_quitados"], r["sitios"]) == (3, 1, 3, 2)
    f = o._base().execute("select id, cuarto from vistos").fetchall()
    assert {x["id"] for x in f} == {ult, conf} and not any(x["cuarto"] for x in f)  # el baño nunca se presento
    assert a.organizar_pendiente and rev.ultima()["copia"] == r["copia"] and not rev.toca()
    with zipfile.ZipFile(tmp_path / "respaldos" / r["copia"]) as z:
        assert {"aprender.db", "objetos.db", "casa.db", f"recortes/{v5}.jpg"} <= set(z.namelist())


def test_el_chequeo_diario_da_una_semana_y_saca_la_vista_ajena(todo):
    a, o, _, rev = todo
    taza, _ = _vista(a, "taza", "claude", [1, 0, 0])
    llaves, _ = _vista(a, "llaves", "tu", [0, 1, 0])
    _, bien = _vista(a, "", "", [.95, .1, 0], "nueva")
    _, ajena = _vista(a, "", "", [.3, .9, 0], "nueva")  # Halo la metio solo en la taza y son las llaves
    for v in (bien, ajena):
        a._bd.execute("update vistas set grupo=?, solo=1 where id=?", (taza, v))
    nueva, v = _vista(a, "", "", [0, 0, 1], "nueva")
    vieja, w = _vista(a, "", "", [0, .1, 1], "nueva")
    _lado(a, v, 90)
    _lado(a, w, 90)
    a._bd.execute("update grupos set ultima=? where id=?", (time.time(), nueva))
    a._bd.execute("update grupos set ultima=? where id=?", (time.time() - 8 * 86400, vieja))
    a._bd.commit()
    r = rev.revisar()
    vs = {x["id"] for x in a._bd.execute("select id from vistas")}
    assert r["vistas_ajenas"] == 1 and bien in vs and ajena not in vs
    gs = {x["id"] for x in a._bd.execute("select id from grupos")}
    assert nueva in gs and vieja not in gs and {taza, llaves} <= gs


def test_una_cosa_no_salta_de_la_mesa_al_sofa(todo, monkeypatch):
    _, o, _, _ = todo
    ahora = [time.time()]
    monkeypatch.setattr(ob.time, "time", lambda: ahora[0])
    sitio = ["dining table"]
    donde = {"dining table": [.1, .5, .8, .45], "couch": [.1, .5, .8, .45]}

    def ver(s):
        o._anotar([{"n": "cup", "p": .9, "caja": [.4, .4, .12, .14]}, {"n": s, "p": .9, "caja": donde[s]}], _foto(1))
        ahora[0] += 1
    for _ in range(3):
        ver(sitio[0])
    for s in ("couch", "dining table") * 4:
        ver(s)
    assert o._base().execute("select count(*) from vistos where cosa='cup'").fetchone()[0] == 1  # antes, una fila por segundo
    for _ in range(7):
        ver("couch")
    f = [x["sitio"] for x in o._base().execute("select sitio from vistos where cosa='cup' order by id")]
    assert len(f) == 2 and "sof" in f[1]  # de verdad se movio


def _video(ruta, segundos=6, con_voz=True):
    import av
    from PIL import Image
    import io
    with av.open(str(ruta), "w") as c:
        s = c.add_stream("mpeg4", rate=10)
        s.codec_context.width, s.codec_context.height, s.codec_context.pix_fmt, s.codec_context.bit_rate = 640, 480, "yuv420p", 4_000_000
        a = c.add_stream("aac", rate=16000) if con_voz else None
        base = np.asarray(Image.open(io.BytesIO(_foto(1))))
        for i in range(segundos * 10):
            x = base if i < segundos * 5 else 255 - base[:, ::-1]
            for p in s.encode(av.VideoFrame.from_ndarray(np.ascontiguousarray(x), format="rgb24")):
                c.mux(p)
        for p in s.encode():
            c.mux(p)
        if a:
            t = (np.sin(np.arange(16000 * segundos) * .1) * 8000).astype(np.int16)[None]
            f = av.AudioFrame.from_ndarray(t, format="s16", layout="mono")
            f.sample_rate = 16000
            for p in a.encode(f):
                c.mux(p)
            for p in a.encode():
                c.mux(p)


def test_los_cuadros_del_video_no_se_repiten(tmp_path):
    _video(tmp_path / "a.mp4")
    c = list(vd.cuadros(tmp_path / "a.mp4"))
    assert len(c) == 2 and c[0][0] < 1 and 2.5 < c[1][0] < 4.5 and c[0][1].size == (640, 480)
    s = vd.sonido(tmp_path / "a.mp4")
    assert 5 * 16000 < len(s) < 7 * 16000
    _video(tmp_path / "b.mp4", con_voz=False)
    assert vd.sonido(tmp_path / "b.mp4") is None


def test_un_video_ensena_las_partes_y_las_cosas(entorno):  # noqa: F811
    cfg, est, cl, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    cl.__enter__()  # un solo bucle: el video se procesa despues de contestar
    o, a = est.objetos, est.aprender
    a.huellas = PorColor()
    o.buscador = None
    o.detector = Falso([])
    o.detector.mirar = lambda _, piso=.35: [{**v, "caja": [.05, .05, .9, .4] if v["n"] == "cup" else v["caja"]} for v in VISTOS]
    est.videos.puede = lambda: True

    async def oir(audio):
        return [(0.0, 1.0, "Bueno, estamos en la cocina."), (1.0, 2.0, "¿Qué hay de comer?"), (3.0, 4.0, "Ahora en la sala. Esto es un florero.")]
    est.videos.oir = oir
    d = est.videos.raiz.parent.parent / "casa.mp4"
    _video(d)
    r = cl.post("/objetos/video?nombre=casa.mp4", content=d.read_bytes(), headers=h)
    assert r.status_code == 200, r.text
    for _ in range(200):
        v = cl.get("/objetos", headers=h).json()["videos"][0]
        if v["listo"] or v["error"]:
            break
        time.sleep(.05)
    assert v["listo"], v
    z = {x["nombre"]: x for x in est.casa.zonas()}
    assert set(z) == {"la cocina", "la sala"} and z["la sala"]["junto"] == ["la cocina"] and z["la sala"]["dichas"] == ["florero"]
    assert "florero" in v["estado"] and a.organizar_pendiente and not est.videos.pendientes()
    assert [g["nombre"] for g in a.lista("identificada") if g["quien"] == "tu"] == ["florero"]
    assert not (est.objetos.carpeta / "objetos.db").exists() or not est.objetos.lista()  # un video es de antes: no dice donde esta algo
    assert cl.post("/objetos/video?nombre=x.exe", content=b"1" * 9000, headers=h).status_code == 400


def test_foto_con_la_parte_escrita_y_video_roto(entorno):  # noqa: F811
    cfg, est, cl, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    cl.__enter__()  # un solo bucle: el video se procesa despues de contestar
    est.aprender.huellas = PorColor()
    est.objetos.buscador = None
    est.objetos.detector = Falso([])
    est.objetos.detector.mirar = lambda _, piso=.35: [dict(v) for v in VISTOS]
    est.videos.puede = lambda: True

    def subir(nombre, datos, parte=""):
        cl.post(f"/objetos/video?nombre={nombre}&parte={parte}", content=datos, headers=h)
        for _ in range(100):
            v = cl.get("/objetos", headers=h).json()["videos"][0]
            if v["listo"] or v["error"]:
                return v
            time.sleep(.05)
    assert subir("a.jpg", _foto(2), "Cocina")["listo"] and [z["vistas"] for z in est.casa.zonas()] == [1]
    v = subir("b.mp4", b"esto no es un video" * 1000)
    assert v["error"] and not est.videos.pendientes()
    r = cl.post("/objetos/revisar", json={"a_fondo": True}, headers=h).json()
    assert r["a_fondo"] and cl.get("/objetos", headers=h).json()["revision"]["copia"] == r["copia"]
    assert cl.post("/objetos/12345", json={"nombre": "x"}, headers=h).status_code == 404
    assert json.loads(est.revision.archivo.read_text(encoding="utf-8"))["a_fondo"]


def test_lo_que_solo_dijo_el_reconocedor_no_entrena(todo):
    a = todo[0]
    _vista(a, "taza", "reconocedor", [1, 0, 0])
    a._bd.execute("update grupos set visto_claude=0")
    a.claude = False
    assert a.entrenar()["ejemplos"] == 0
    assert asyncio.run(asyncio.sleep(0)) is None


def test_lo_que_claude_no_supo_no_queda_confirmado(todo):
    a, _, _, rev = todo
    g, _ = _vista(a, "mueble", "reconocedor", [1, 0, 0])
    a._bd.execute("update grupos set visto_claude=0")
    a._bd.commit()

    async def claude(texto, jpeg):
        return json.dumps({"grupos": [{"nombre": "", "seguro": False, "fotos": [1]}]})
    a.preguntar_claude, a.puede_claude = claude, lambda: True
    asyncio.run(a.organizar(pedido=True))
    f = a._bd.execute("select estado, nombre, idea, quien from grupos where id=?", (g,)).fetchone()
    assert tuple(f) == ("tuya", "", "mueble", "")
    a._bd.execute("update grupos set estado='identificada', nombre='mueble', quien='reconocedor', visto_claude=1")  # como quedaron las de hoy
    a._bd.commit()
    assert rev.revisar()["dudosas"] == 1 and not a.lista("identificada")

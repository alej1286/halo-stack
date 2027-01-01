import asyncio
import io
import json
import time

import numpy as np
import pytest
from test_cerebro import entorno  # noqa: F401
from test_objetos import Falso, _ram, _v  # noqa: F401

from cerebro import objetos as ob
from cerebro.aprender import Aprender

LUGARES = {"a": [.05, .5, .2, .2], "b": [.4, .5, .2, .2], "c": [.7, .5, .2, .2]}


def _foto(escala=2):
    """Tres cosas de colores distintos, con textura (nitidas)."""
    from PIL import Image
    a = np.random.default_rng(1).integers(0, 60, (480 * escala, 640 * escala, 3)).astype(np.uint8)
    for k, (x, y, w, h) in zip((0, 1, 2), LUGARES.values()):
        a[int(y * 480 * escala):int((y + h) * 480 * escala), int(x * 640 * escala):int((x + w) * 640 * escala), k] += 190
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
    monkeypatch.setattr("cerebro.proveedores.responder", responde)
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
    for g in apr.lista("identificada"):
        apr.marcar_completo(g["id"])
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


def test_claude_sin_cuenta_no_gasta_las_hojas_y_luego_se_pone_al_dia(apr):
    llamadas = []

    async def claude(texto, jpeg):
        llamadas.append(1)
        if len(llamadas) == 1:
            raise RuntimeError("ocupada")
        return '{"1": {"nombre": "cargador", "seguro": true}, "2": {"nombre": "x", "seguro": false}, "3": {"nombre": "plato hondo", "seguro": true}}'
    apr.preguntar_claude, apr.puede_claude = claude, lambda: False
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    assert asyncio.run(apr.identificar(todas=True))["hechas"] == 0 and not llamadas and "horario" in apr.aviso
    assert asyncio.run(apr.ponerse_al_dia()) == 0 and apr.hojas_hoy() == 0
    apr.puede_claude = lambda: True
    asyncio.run(apr.identificar(todas=True))
    assert len(llamadas) == 1 and apr.hojas_hoy() == 0  # fallo: no cuenta
    asyncio.run(apr.ponerse_al_dia())
    assert len(llamadas) == 1  # y no insiste enseguida
    apr._claude_no_antes = 0
    assert asyncio.run(apr.ponerse_al_dia()) == 3 and apr.hojas_hoy() == 1
    e = apr.estado()
    assert e["tuyas"] == 1 and "1 cosa que nadie supo" in e["consejo"] and "cargador" in e["pocas"]
    apr.ensenar(apr.lista("pendientes")[0]["id"], "llavero")
    assert "faltan ángulos" in apr.estado()["consejo"]
    for g in apr.lista("identificada"):
        apr.marcar_completo(g["id"])
    assert "Ya puedes entrenar: hay 3 perfiles completos" in apr.estado()["consejo"]
    apr.entrenar()
    assert "al día" in apr.estado()["consejo"]


def _vista(a, nombre, quien, h, estado="identificada", solo=0, grupo=None):
    """Una vista con foto. Devuelve (grupo, vista)."""
    from PIL import Image
    bd = a._base()
    g = grupo or bd.execute("insert into grupos (estado, nombre, idea, quien, veces, primera, ultima, visto_claude) values (?,?,'',?,2,1,?,1)",
                            (estado, nombre, quien, time.time())).lastrowid
    h = np.asarray(h, np.float32)
    v = bd.execute("insert into vistas (grupo, archivo, caja, huella, ts, solo) values (?,'','[0,0,1,1]',?,1,?)", (g, (h / np.linalg.norm(h)).tobytes(), solo)).lastrowid
    Image.new("RGB", (60, 60), (10 * v % 255, 90, 90)).save(a.raiz / "recortes" / f"{v}.jpg")
    bd.execute("update vistas set archivo=? where id=?", (f"{v}.jpg", v))
    bd.commit()
    a._memo = None
    return g, v


def test_claude_une_los_angulos_en_un_perfil_y_solo_completo_entrena_y_borra(apr):
    apr._base()
    (apr.raiz / "recortes").mkdir(parents=True, exist_ok=True)
    g, _ = _vista(apr, "control", "claude", [1, 0, 0])
    _vista(apr, "", "", [.8, .6, 0], "nueva")               # 1: el mismo, de lado
    _vista(apr, "control", "claude", [0, 1, 0])               # 2: se llama igual y es el mismo, por detras
    otro, _ = _vista(apr, "libro", "claude", [.7, 0, .7])   # otro objeto
    mio, _ = _vista(apr, "mi agenda", "tu", [.9, 0, .4])    # lo dijo el usuario: no se toca
    _vista(apr, "control", "claude", [.75, .1, .65], solo=1, grupo=g)  # la agrego Halo solo, y no era
    hojas = []

    async def claude(texto, jpeg):
        hojas.append(texto)
        orden = [c["grupo"] for c in apr._candidatas_a(apr._bd, g)]
        assert mio not in orden and "R1, R2" in texto
        r = {str(i + 1): "otro" if x in (g, otro) else "mismo" for i, x in enumerate(orden)}
        return json.dumps({"objeto": {"nombre": "control remoto", "seguro": True}, **r})
    apr.preguntar_claude = claude
    assert not apr._completo(apr._bd, g) and apr.entrenar()["borradas"] == 0  # a medias: guarda sus fotos
    r = asyncio.run(apr.rebuscar(g))
    c = next(x for x in apr.lista("identificada") if x["id"] == g)
    assert r["unidas"] == 2 and c["nombre"] == "control remoto" and c["angulos"] == 3 and not c["completo"] and "3 de 4" in r["texto"]
    assert apr._base().execute("select count(*) from grupos where id in (?,?)", (otro, mio)).fetchone()[0] == 2
    # lo que dijo que era otra cosa no se vuelve a preguntar
    r = asyncio.run(apr.rebuscar(g))
    assert r["miradas"] == 0 and "otros lados" in r["texto"] and len(hojas) == 1 and apr.hojas_hoy() == 1
    # aparece el cuarto angulo: se completa solo cuando toca ponerse al dia
    _vista(apr, "", "", [.6, .6, .5], "tuya")
    asyncio.run(apr.ponerse_al_dia())
    c = next(x for x in apr.lista("identificada") if x["id"] == g)
    assert c["completo"] and c["angulos"] == 4 and not c["entrenado"]
    antes = len(list((apr.raiz / "recortes").iterdir()))
    assert apr.entrenar()["borradas"] == 4 and len(list((apr.raiz / "recortes").iterdir())) == antes - 4
    c = next(x for x in apr.lista("identificada") if x["id"] == g)
    assert c["entrenado"] and not c["archivos"] and apr._base().execute("select count(*) from vistas where grupo=?", (g,)).fetchone()[0] == 4  # quedan los numeros


def test_el_mismo_nombre_dicho_por_el_usuario_es_un_solo_perfil(apr):
    apr._base()
    (apr.raiz / "recortes").mkdir(parents=True, exist_ok=True)
    a, _ = _vista(apr, "", "", [1, 0, 0], "tuya")
    b, _ = _vista(apr, "", "", [0, 1, 0], "tuya")
    apr.ensenar(a, "mi termo")
    apr.ensenar(b, "Mi termo")
    c = apr.lista("identificada")
    assert len(c) == 1 and c[0]["angulos"] == 2 and c[0]["veces"] == 4


def _hay(a, g):
    return a._base().execute("select * from grupos where id=?", (g,)).fetchone()


def test_organizar_todo_junta_angulos_y_nombra_en_la_misma_hoja(apr):
    apr._base()
    (apr.raiz / "recortes").mkdir(parents=True, exist_ok=True)
    taza, _ = _vista(apr, "", "", [1, 0, 0], "nueva")
    lado, _ = _vista(apr, "", "", [.8, .6, 0], "tuya")          # la misma, de lado: Claude antes no la supo
    otra, _ = _vista(apr, "taza", "claude", [.9, 0, .4])         # otra taza distinta
    mia, _ = _vista(apr, "llaves de casa", "tu", [0, 1, 0])      # la nombro el usuario
    suya, _ = _vista(apr, "", "", [0, .9, .1], "nueva")          # las mismas llaves
    pared, _ = _vista(apr, "", "", [0, 0, 1], "nueva")
    raro, _ = _vista(apr, "", "", [.1, .1, .9], "nueva")
    es = {taza: ("taza roja", True), lado: ("taza roja", True), otra: ("taza verde", True), mia: ("manojo de llaves", True),
          suya: ("manojo de llaves", True), pared: ("nada", True), raro: ("pieza de metal", False)}
    hojas = []

    async def claude(texto, jpeg):
        filas = [g["id"] for g in apr._hoja_por_organizar()]
        hojas.append(filas)
        assert f"{len(filas)} recortes" in texto and "MISMA PIEZA" in texto
        juntas = {}
        for i, g in enumerate(filas, 1):
            juntas.setdefault(es[g], []).append(i)
        return json.dumps({"grupos": [{"nombre": n, "seguro": s, "fotos": f} for (n, s), f in juntas.items()]})
    apr.preguntar_claude = claude
    r = asyncio.run(apr.organizar(pedido=True))
    assert r["unidas"] == 2 and len(hojas) == 1 and not apr.organizar_pendiente and "Listo" in r["texto"]
    assert _hay(apr, mia)["nombre"] == "llaves de casa" and _hay(apr, suya) is None  # tu nombre manda, y gana un angulo
    roja = _hay(apr, taza) or _hay(apr, lado)
    assert roja["nombre"] == "taza roja" and roja["estado"] == "identificada" and apr._angulos(apr._bd, roja["id"]) == 2
    assert _hay(apr, otra)["nombre"] == "taza verde" and _hay(apr, pared)["estado"] == "descartada"
    assert (_hay(apr, raro)["estado"], _hay(apr, raro)["idea"]) == ("tuya", "pieza de metal")
    assert (apr.raiz / "antes_de_organizar.db").is_file()
    assert asyncio.run(apr.organizar(pedido=True))["miradas"] == 0 and len(hojas) == 1  # no repite lo ya mirado


def test_organizar_fuera_de_horario_queda_programado(tmp_path, apr):
    apr._base()
    (apr.raiz / "recortes").mkdir(parents=True, exist_ok=True)
    for i in range(20):
        _vista(apr, "", "", np.eye(20)[i], "nueva")
    abierta, preguntas = [False], []

    async def claude(texto, jpeg):
        n = int(texto.split(" recortes")[0].split()[-1])
        preguntas.append(n)
        return json.dumps({"grupos": [{"nombre": f"cosa {len(preguntas)} {k}", "seguro": True, "fotos": [k]} for k in range(1, n + 1)]})
    apr.preguntar_claude, apr.puede_claude = claude, lambda: abierta[0]
    assert "Programado: 20" in asyncio.run(apr.organizar(pedido=True))["texto"] and not preguntas
    b = Aprender(tmp_path, huellas=PorColor())  # se reinicio el cerebro: no se olvida
    b.preguntar_claude, b.puede_claude = claude, lambda: abierta[0]
    assert b.organizar_pendiente
    abierta[0] = True
    asyncio.run(b.ponerse_al_dia())
    assert preguntas[:2] == [16, 4] and not b.organizar_pendiente and len(b.lista("identificada", 99)) == 20


def test_respuesta_rara_al_organizar_no_une_ni_pierde_nada(apr):
    apr._base()
    (apr.raiz / "recortes").mkdir(parents=True, exist_ok=True)
    a, _ = _vista(apr, "taza de Ana", "tu", [1, 0, 0])
    b, _ = _vista(apr, "taza de Luis", "tu", [.9, .1, 0])
    c, _ = _vista(apr, "", "", [.5, .5, 0], "nueva")

    async def claude(texto, jpeg):
        return json.dumps({"grupos": ["x", {"nombre": "taza", "seguro": True, "fotos": [1, 2, 3, 99, "2", True]}, {"nombre": "otra", "seguro": True, "fotos": [1]}]})
    apr.preguntar_claude = claude
    assert asyncio.run(apr.organizar(pedido=True))["unidas"] == 0  # el usuario dijo que son dos: no se juntan
    assert {_hay(apr, a)["nombre"], _hay(apr, b)["nombre"]} == {"taza de Ana", "taza de Luis"} and _hay(apr, c)

    async def roto(texto, jpeg):
        return "no puedo"
    _vista(apr, "", "", [0, 0, 1], "nueva")
    apr.preguntar_claude = roto
    assert "no pudo" in asyncio.run(apr.organizar(pedido=True))["texto"] and apr.por_organizar() == 1 and apr.organizar_pendiente


def test_unir_a_mano_y_sacar_una_foto(apr):
    apr._base()
    (apr.raiz / "recortes").mkdir(parents=True, exist_ok=True)
    a, _ = _vista(apr, "", "", [1, 0, 0], "nueva")
    b, _ = _vista(apr, "taza", "claude", [0, 1, 0])
    c, v = _vista(apr, "", "", [0, 0, 1], "tuya")
    apr.unir_varias([a, b, c, 999], "Mi taza")
    (g,) = apr.lista("identificada")
    assert g["nombre"] == "Mi taza" and g["quien"] == "tu" and g["angulos"] == 3 and not apr.lista("pendientes")
    apr.sacar_fotos(g["id"], [v])
    assert apr.lista("identificada")[0]["angulos"] == 2 and len(apr.lista("pendientes")) == 1
    with pytest.raises(ValueError):
        apr.unir_varias([a], "")


def _lados(a):
    return [v["lado"] for v in a._base().execute("select lado from vistas where archivo!='' order by id")]


def test_lo_que_se_ve_chico_espera_la_foto_grande(apr):
    """Del video de 640x480 salian recortes de 90 a 130 pixeles: no se entendian ni a simple vista."""
    r = apr.mirar(_foto(1), VISTOS, ob.nombre_es)
    assert (r["nuevas"], r["solas"]) == (0, 1) and r["borrosas"] == 3 and _lados(apr) == [149]  # lo desconocido espera
    assert apr.borrosas() == 1 and apr.por_organizar() == 0  # y esa foto no se le manda a Claude
    r = apr.mirar(_foto(4), VISTOS, ob.nombre_es)
    assert r["nuevas"] == 2 and r["mejoradas"] == 1 and r["borrosas"] == 0 and min(_lados(apr)) >= 500
    assert apr.borrosas() == 0 and apr.por_organizar() == 3
    from PIL import Image
    for v in apr._base().execute("select archivo from vistas"):
        assert max(Image.open(apr.raiz / "recortes" / v["archivo"]).size) == 640  # con algo de lo que lo rodea
    apr.mirar(_foto(1), VISTOS, ob.nombre_es)
    assert min(_lados(apr)) >= 500  # una borrosa nunca reemplaza a una nitida


def test_las_fotos_de_antes_se_miden_al_abrir(tmp_path):
    a = Aprender(tmp_path, huellas=PorColor())
    a._base()
    _vista(a, "", "", [1, 0, 0], "nueva")
    a._base().execute("alter table vistas drop column lado")
    a.cerrar()
    b = Aprender(tmp_path, huellas=PorColor())
    b._base()
    assert _lados(b) == [60] and b.borrosas() == 1 and b.por_organizar() == 0


def test_pide_la_foto_grande_al_celular_y_no_insiste_si_no_puede(entorno):
    _, est, _, _ = entorno
    o, a = est.objetos, est.aprender
    a.huellas = PorColor()
    a.poner(activa=True)
    o.activa, o.buscador = True, None
    o.detector = Falso([])
    o.detector.mirar = lambda _, piso=.35: [dict(v) for v in VISTOS]
    pedidas, dar = [], [True]

    async def foto(chica):
        pedidas.append(1)
        return (_foto(4), True) if dar[0] else (None, False)
    o.papeles._foto = foto

    async def ver():
        await o._mirar(_foto(1))
        if getattr(o, "_foto_buena", None):
            await o._foto_buena
    asyncio.run(ver())
    assert pedidas == [1] and len(a.lista("pendientes")) == 2 and min(_lados(a)) >= 500
    asyncio.run(ver())
    assert pedidas == [1]  # no antes de 5 segundos
    dar[0], a.quiere_foto = False, True
    asyncio.run(o._con_foto_grande(a))
    assert o._otra_foto - time.monotonic() > 50


def _movida(oscura=False):
    """La misma imagen con la camara en movimiento, o casi sin luz."""
    from PIL import Image, ImageFilter
    im = Image.open(io.BytesIO(_foto()))
    im = im.point(lambda v: v // 8) if oscura else im.filter(ImageFilter.BoxBlur(40))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=95)
    return b.getvalue()


@pytest.mark.parametrize("oscura", [False, True])
def test_lo_movido_o_a_oscuras_ni_se_guarda_ni_recibe_nombre(apr, oscura):
    r = apr.mirar(_movida(oscura), VISTOS, ob.nombre_es)
    # si es por falta de luz no se pide una foto grande tras otra: saldria igual
    assert (r["nuevas"], r["solas"], r["borrosas"]) == (0, 0, 0 if oscura else 3) and not apr.lista("pendientes")
    apr.mirar(_foto(), VISTOS, ob.nombre_es)
    for g in apr.lista("pendientes"):
        apr.ensenar(g["id"], f"cosa {g['id']}")
    antes = apr._base().execute("select count(*) from vistas").fetchone()[0]
    assert len(apr.nombrar(_foto(), VISTOS)) == 3 and not apr.nombrar(_movida(oscura), VISTOS)
    assert not apr.mirar(_movida(oscura), VISTOS, ob.nombre_es)["mias"]
    assert apr._base().execute("select count(*) from vistas").fetchone()[0] == antes


def test_las_fotos_viejas_que_no_se_entienden_dejan_de_preguntarse_hasta_verla_mejor(tmp_path):
    a = Aprender(tmp_path, huellas=PorColor())
    a.poner(activa=True)
    a.mirar(_foto(), VISTOS, ob.nombre_es)
    ids = [g["id"] for g in a.lista("pendientes")]
    for g in ids:  # asi quedaron guardadas antes de este cambio
        f = a._base().execute("select archivo from vistas where grupo=?", (g,)).fetchone()[0]
        (a.raiz / "recortes" / f).write_bytes(_movida())
    a._bd.execute("update grupos set estado='tuya', organizada=1")
    a._bd.execute("pragma user_version=0")
    a._bd.commit()
    a.cerrar()
    b = Aprender(tmp_path, huellas=PorColor())
    assert len(ids) == 2 and not [g for g in b.lista("pendientes") if g["id"] in ids]
    assert b._base().execute("select count(*) from grupos").fetchone()[0] == 3 and b.borrosas() == 2  # no se borro nada
    b.poner(activa=True)
    b.mirar(_foto(), VISTOS, ob.nombre_es)
    assert {g["id"] for g in b.lista("pendientes")} >= set(ids) and b.borrosas() == 0
    assert b.por_organizar() >= 2  # y Claude las vuelve a mirar


def test_el_color_fuerte_no_es_oscuridad():
    from PIL import Image, ImageDraw

    from cerebro.aprender import se_distingue
    for color in ((0, 0, 200), (180, 0, 0), (230, 230, 230)):
        im = Image.new("RGB", (300, 200), color)
        ImageDraw.Draw(im).rectangle([90, 50, 200, 150], fill=(10, 10, 10))
        assert se_distingue(im)
    assert not se_distingue(Image.new("RGB", (300, 200), (30, 30, 30)))


class Puestas:
    """Huellas puestas a mano, para decidir cuanto se parece cada cosa."""
    que = (1., 0., 0.)

    def calcular(self, recortes):
        return np.array([self.que] * len(recortes), np.float32)


UNA = [_v("toy", LUGARES["c"], .15)]


def _grupo(a, estado="tuya", fotos=(1,), huella=(1., 0., 0.), hace=0., quien=""):
    """Un grupo como los de antes: una vista por cada lado (None: sin foto)."""
    bd, t = a._base(), time.time() - hace
    g = bd.execute("insert into grupos (estado, nombre, idea, quien, veces, primera, ultima, visto_claude, organizada) values (?,?,'',?,1,?,?,1,1)",
                   (estado, "taza" if quien else "", quien, t, t)).lastrowid
    for lado in fotos:
        v = bd.execute("insert into vistas (grupo, archivo, caja, huella, ts, lado) values (?,'','[0,0,1,1]',?,?,?)",
                       (g, np.array(huella, np.float32).tobytes(), t, lado or 0)).lastrowid
        if lado:
            (a.raiz / "recortes" / f"{v}.jpg").write_bytes(_movida())
            bd.execute("update vistas set archivo=? where id=?", (f"{v}.jpg", v))
    bd.commit()
    return g


@pytest.mark.parametrize("fotos", [(1, 1, 1, 1), (None,) * 4, (None,), (1,), (90, 149, 149, 149)])
def test_un_grupo_lleno_de_fotos_malas_revive_con_una_buena(tmp_path, fotos):
    """Se parecia lo justo para entrar en el grupo y no para mejorar su foto: se tiraba, y nunca volvia a salir."""
    a = Aprender(tmp_path, huellas=Puestas())
    a.poner(activa=True)
    g = _grupo(a, fotos=fotos)
    assert not a.lista("pendientes") and a.por_organizar() == 0
    a.huellas.que = (.78, .6258, 0.)
    a.mirar(_foto(), UNA, ob.nombre_es)
    assert [x["id"] for x in a.lista("pendientes")] == [g] and a.por_organizar() == 1


def test_lo_que_espera_verse_mejor_no_llena_el_tope(tmp_path, monkeypatch):
    """Con 306 pendientes que nadie podia contestar, Halo llevaba un dia sin recoger nada nuevo."""
    monkeypatch.setattr("cerebro.aprender.TOPE_GRUPOS", 2)
    a = Aprender(tmp_path, huellas=Puestas())
    a.poner(activa=True)
    for _ in range(3):
        _grupo(a)
    a.huellas.que = (0., 1., 0.)
    assert a.mirar(_foto(), UNA, ob.nombre_es)["nuevas"] == 1 and not a.aviso


def test_lo_que_ensena_el_usuario_con_una_foto_movida_vale_pero_no_se_le_manda_a_claude(tmp_path):
    a = Aprender(tmp_path, huellas=Puestas())
    g = a.ensenar_caja(_movida(), LUGARES["c"], "mi taza")
    assert [x["nombre"] for x in a.lista("identificada")] == ["mi taza"]
    assert a._base().execute("select lado from vistas where grupo=? and archivo!=''", (g,)).fetchone()[0] == 1 and a.por_organizar() == 0


def test_la_foto_buena_no_se_cambia_por_una_que_no_se_entiende(tmp_path, monkeypatch):
    """Se juzgaba un recorte y se guardaba otro con mas fondo: la buena se perdia en cada imagen."""
    a = Aprender(tmp_path, huellas=Puestas())
    a.poner(activa=True)
    g = _grupo(a, fotos=(200,))
    monkeypatch.setattr("cerebro.aprender.se_distingue", lambda im: im.width < 300)  # el recorte justo si; con mas fondo no
    a.mirar(_foto(), UNA, ob.nombre_es)
    assert a._base().execute("select max(lado) from vistas where grupo=?", (g,)).fetchone()[0] > 200


def test_la_revision_diaria_no_borra_lo_que_solo_tiene_fotos_movidas(tmp_path):
    from types import SimpleNamespace

    from cerebro.revision import Revision
    a = Aprender(tmp_path, huellas=Puestas())
    a.poner(activa=True)
    movida, chica = _grupo(a, hace=9 * 86400), _grupo(a, fotos=(90,), hace=9 * 86400)
    de_claude = _grupo(a, "identificada", quien="claude")
    r = Revision(tmp_path, a, SimpleNamespace(), SimpleNamespace())
    r._perfiles(False)
    quedan = {x["id"] for x in a._base().execute("select id from grupos")}
    assert movida in quedan and chica not in quedan
    r._perfiles(True)  # la que pide el usuario si quita lo que nadie confirmo, nunca lo que Claude confirmo
    assert {x["id"] for x in a._base().execute("select id from grupos")} == {de_claude}


def test_verla_chica_muchas_veces_no_llena_el_grupo(tmp_path):
    a = Aprender(tmp_path, huellas=Puestas())
    a.poner(activa=True)
    g = _grupo(a, fotos=(90,))
    for _ in range(5):
        a.mirar(_foto(escala=1), UNA, ob.nombre_es)
    assert a._base().execute("select count(*) from vistas where grupo=?", (g,)).fetchone()[0] == 1


def test_una_vista_parecida_no_cambia_la_que_confirmo_el_usuario(tmp_path):
    a = Aprender(tmp_path, huellas=Puestas())
    a.poner(activa=True)
    g = a.ensenar_caja(_movida(), LUGARES["c"], "mi taza")
    a.huellas.que = (.76, .6499, 0.)
    a.mirar(_foto(), UNA, ob.nombre_es)
    f = a._base().execute("select huella, solo from vistas where grupo=?", (g,)).fetchall()
    assert all(x["solo"] for x in f if np.frombuffer(x["huella"], np.float32)[0] < .9) and len(f) == 6


def test_una_foto_apenas_mas_grande_ya_sirve_si_la_de_antes_no_se_entendia(tmp_path):
    from PIL import Image
    a = Aprender(tmp_path, huellas=Puestas())
    a.poner(activa=True)
    g = _grupo(a, fotos=(149,) * 4)
    im = Image.open(io.BytesIO(_foto()))
    assert a._mejorar(a._base(), g, np.array([.78, .6258, 0.], np.float32), im, LUGARES["c"], 200)
    assert [x["id"] for x in a.lista("pendientes")] == [g]

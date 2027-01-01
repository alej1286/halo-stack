"""El chequeo de uso: que lo roto llegue al usuario, que lo sano no moleste y que no estorbe."""
import asyncio
import json
import time
from datetime import datetime
from types import SimpleNamespace

import pytest
from test_cerebro import entorno  # noqa: F401

from cerebro import armonia, chequeo


@pytest.fixture
def est(tmp_path, monkeypatch):
    from cerebro.preparar_llamada import LLAMADA
    monkeypatch.setitem(LLAMADA, "activa", False)  # otra prueba pudo dejar una llamada a medias
    return SimpleNamespace(
        cfg=SimpleNamespace(carpeta=tmp_path),
        asistente=SimpleNamespace(_hay_ram_para_fondo=lambda: True, _ultima=time.monotonic() - 1000),
        emulador=SimpleNamespace(celular={"conectado": False}))


def _prueba(*resultados):
    """Una prueba que da esos resultados, uno por vez: un texto, o una excepcion que se lanza."""
    cola = list(resultados)

    async def f(_):
        r = cola.pop(0) if len(cola) > 1 else cola[0]
        if isinstance(r, Exception):
            raise r
        return r
    return f


def _revisar(est, **pruebas):
    return asyncio.run(chequeo.revisar(est, [(n, f, 5) for n, f in pruebas.items()], pausa=0))


def test_lo_roto_se_dice_y_lo_sano_no(est):
    r = _revisar(est, Voz=_prueba("bien"), Camara=_prueba(AssertionError("no reconoció una taza")))
    assert r["ok"] is False and chequeo.leer(est.cfg.carpeta)["partes"] == r["partes"]
    titulo, texto = chequeo.aviso(r)
    assert "no funciona" in titulo and "Camara: no reconoció una taza" in texto and "Funciona: Voz" in texto
    assert chequeo.aviso(_revisar(est, Voz=_prueba("bien"))) is None


def test_un_tropiezo_se_repite_antes_de_avisar(est):
    assert _revisar(est, Voz=_prueba(AssertionError("x"), "bien"))["ok"]


def test_un_error_raro_no_lleva_lo_que_decia_la_pagina(est):
    r = _revisar(est, WhatsApp=_prueba(RuntimeError("chat de Ana Ejemplo")))
    assert "Ana" not in json.dumps(r, ensure_ascii=False) and "RuntimeError" in r["partes"][0]["detalle"]


def test_lo_que_no_termina_es_un_fallo(est):
    async def lenta(_):
        await asyncio.sleep(9)
    r = asyncio.run(chequeo.revisar(est, [("Voz", lenta, .05)], pausa=0))
    assert r["partes"][0]["ok"] is False and "no terminó" in r["partes"][0]["detalle"]


def test_sin_comprobar_nunca_cuenta_como_bueno_y_se_avisa_si_sigue(est):
    ciega = _prueba(chequeo.SinComprobar("no pude abrir un navegador"))
    for vez in (1, 2, 3):
        r = _revisar(est, Pantallas=ciega)
        assert r["partes"][0]["ok"] is None and r["partes"][0]["seguidas"] == vez
        assert (chequeo.aviso(r) is not None) is (vez >= chequeo.SEGUIDAS)
    for _ in range(4):  # lo que apagaste tu no se avisa nunca
        r = _revisar(est, Camara=_prueba(chequeo.SinComprobar("reconocer objetos está apagado")))
    assert chequeo.aviso(r) is None


def test_cada_prueba_va_sin_la_cuenta_personal_y_no_lo_deja_puesto(est):
    from cerebro.memoria import SIN_PERSONAL
    visto = []

    async def responder(*_):
        visto.append(SIN_PERSONAL.get())
        yield {"t": "fin", "texto": "Es Canberra."}
    est.asistente.responder = responder
    est.cfg.proveedores_activos = lambda: {"local": {"tipo": "ollama"}}

    async def todo():
        r = await chequeo.revisar(est, [("Preguntas", chequeo.pregunta, 5)], pausa=0)
        return r["ok"], SIN_PERSONAL.get()
    assert asyncio.run(todo()) == (True, False) and visto == [True]


def test_si_llamas_se_deja_para_despues(est, monkeypatch):
    from cerebro.preparar_llamada import LLAMADA
    assert chequeo.libre(est)
    est.asistente._ultima = time.monotonic()
    assert not chequeo.libre(est)
    monkeypatch.setitem(LLAMADA, "activa", True)
    with pytest.raises(chequeo.Ocupado):
        _revisar(est, Voz=_prueba("bien"))
    assert chequeo.leer(est.cfg.carpeta) == {}  # a medias no vale como hecho


def test_si_le_hablas_a_mitad_se_deja(est):
    async def le_hablas(_):
        est.asistente._ultima = time.monotonic()
        return "bien"
    with pytest.raises(chequeo.Ocupado):
        _revisar(est, Voz=le_hablas, Preguntas=_prueba("bien"))


def test_cuando_toca(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / ".last_build_id").write_text("131")
    v = chequeo.version(tmp_path)
    hoy = datetime(2027, 1, 2, 9, 0)
    hecho = {"version": v, "cuando": hoy.timestamp()}
    assert chequeo.toca({}, v, hoy) and not chequeo.toca(hecho, v, hoy)
    assert not chequeo.toca(hecho, v, datetime(2027, 1, 3, 5, 0)) and chequeo.toca(hecho, v, datetime(2027, 1, 3, 6, 5))
    (tmp_path / "web" / ".last_build_id").write_text("132")
    assert chequeo.toca(hecho, chequeo.version(tmp_path), hoy)


def _sonido(segundos=2, fuerza=8000):
    import numpy as np
    from cerebro.habla import TASA
    return (np.sin(np.arange(int(TASA * segundos)) / 9) * fuerza).astype(np.int16).tobytes()


@pytest.mark.parametrize("pcm, oido, falla", [
    (_sonido(), "Hola, esta es una prueba de la voz de Jalo", None),
    (_sonido(fuerza=0), "", "muda"), (_sonido(), "gracias por ver el video", "no entendió")])
def test_voz(est, pcm, oido, falla):
    usos = []

    class Oido:
        cargado, descripcion = False, "x en GPU"
        async def transcribir(self, audio, idioma="config", guardar=True):
            usos.append((len(audio), idioma, guardar))
            return oido
        def soltar(self):
            usos.append("soltar")

    async def sintetizar(_, sin_gemini=False):
        assert sin_gemini
        return pcm
    est.habla, est.whisper = SimpleNamespace(disponible=True, sintetizar=sintetizar), Oido()
    if falla:
        with pytest.raises(AssertionError, match=falla):
            asyncio.run(chequeo.voz(est))
    else:
        assert "GPU" in asyncio.run(chequeo.voz(est))
    if falla != "muda":  # a la velocidad del oido, sin guardarse para entrenar, y soltado despues
        assert usos == [(2 * 2 * 16000, None, False), "soltar"]


def test_camara_suelta_lo_que_cargo_y_dice_si_no_ve(est):
    sueltas = []

    def objetos(vistos):
        async def con_sesion(hacer):
            return hacer()
        return SimpleNamespace(activa=True, _falta=lambda: True, _soltar=lambda: sueltas.append(1), con_sesion=con_sesion, buscador=None,
                               detector=SimpleNamespace(en_gpu=True, mirar=lambda foto: vistos))
    est.objetos = objetos([{"n": "cup", "p": .96}])
    assert "en la tarjeta" in asyncio.run(chequeo.camara(est))
    est.objetos = objetos([{"n": "cup", "p": .2}])
    with pytest.raises(AssertionError):
        asyncio.run(chequeo.camara(est))
    assert len(sueltas) == 2


def test_whatsapp_vacio_es_un_fallo(est):
    async def estado():
        return {"estado": "vinculado"}

    async def chats(cantidad):
        return []
    est.whatsapp = SimpleNamespace(conf={"activo": True}, estado=estado, chats=chats)
    with pytest.raises(AssertionError, match="vacía"):
        asyncio.run(chequeo.whatsapp(est))


# ------------------------------------------------------------------ que el aviso llegue
def test_el_aviso_no_lo_calla_el_filtro(entorno, monkeypatch):
    """El 30/12 y el 01/01 el chequeo de la noche fallo y el filtro lo callo por ser "datos tecnicos". Y el parecido de palabras
    tomaba por ya dicha la misma averia en otra pantalla."""
    from cerebro import filtro_avisos
    _, e, _, _ = entorno

    async def no(*_):
        return False, "datos técnicos sin acción"
    monkeypatch.setattr(filtro_avisos, "vale_la_pena", no)
    llegaron = []

    async def entregar(texto, titulo, **_):
        llegaron.append(texto)
        e.mem.guardar_intercambio(titulo, texto, "aviso", "aviso", None, 0)
    monkeypatch.setattr(e.proactivo, "_entregar", entregar)
    monkeypatch.setattr(e.proactivo, "en_horas_tranquilas", lambda: False)
    monkeypatch.setattr(chequeo, "libre", lambda _: True)
    monkeypatch.setattr(chequeo, "toca", lambda *_: True)
    dormir_de_verdad, real = asyncio.sleep, chequeo.revisar

    def dia(*rotas):
        """Un dia con esas pantallas rotas: cuantos avisos llegaron."""
        async def abrir(_):
            if rotas:
                raise chequeo.Fallo(dict.fromkeys(rotas, "se quedó sin mostrar lo suyo"))
            return "todas"

        async def dormir(s):
            if s == chequeo.CADA:
                raise asyncio.CancelledError
            await dormir_de_verdad(0)
        monkeypatch.setattr(chequeo, "revisar", lambda est: real(est, [("Pantallas", abrir, 5)], pausa=0))
        monkeypatch.setattr(chequeo.asyncio, "sleep", dormir)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(chequeo.programar(e))
        n = len(llegaron)
        llegaron.clear()
        return n
    assert dia("Fichas") == 1
    assert dia("Fichas") == 0                # lo mismo: ya lo sabes
    assert dia("Fichas", "Grafo") == 1       # otra, aunque falle igual
    assert dia("Grafo") == 0                 # una se arreglo: nada nuevo
    assert dia("Grafo", "Fichas") == 1       # y si vuelve a romperse, se dice
    assert dia() == 0 and dia("Grafo") == 1
    monkeypatch.setattr(chequeo, "REPETIR", 0)
    assert dia("Grafo") == 1                 # sigue rota despues de unos dias


def test_la_pregunta_de_prueba_no_contesta_lo_que_espera_tu_si(entorno):
    """Pediste mandar un mensaje y Halo espera tu "si": la pregunta de prueba lo cancelaba."""
    _, e, _, _ = entorno

    async def hacer():
        return "Listo, enviado"
    e.herramientas.preguntar_al_usuario("¿Mando el mensaje", hacer)

    async def preguntar(origen):
        async for _ in e.asistente.responder("¿Cuál es la capital de Australia?", None, origen):
            pass
    asyncio.run(preguntar("prueba"))
    assert e.herramientas.pendiente is not None
    asyncio.run(preguntar("telefono"))  # otra cosa dicha por ti si lo cancela, como siempre
    assert e.herramientas.pendiente is None


def test_si_halo_contesta_mal_se_intenta_dos_veces_y_se_dice(entorno):
    """La propia pregunta de prueba contaba como "le estas hablando": nunca se repetia ni se avisaba."""
    _, e, _, _ = entorno
    r = asyncio.run(chequeo.revisar(e, [("Preguntas", chequeo.pregunta, 30)], pausa=0))
    assert r["partes"][0]["ok"] is False and chequeo.aviso(r) is not None
    assert e.asistente._ultima == 0.0


def test_la_pregunta_de_prueba_no_lleva_nada_tuyo(entorno, monkeypatch):
    """Nadie pregunto nada: lo que venias hablando con el modelo local no puede salir a la nube por una prueba."""
    from cerebro import proveedores
    _, e, _, _ = entorno
    e.asistente.cfg["memoria"]["minutos_de_contexto"] = 45
    e.mem.guardar_intercambio("me duele la rodilla izquierda", "Descansa", "telefono", "local", None, 1)
    e.asistente._doc_activo = {"adjunto": {"nombre": "carta.pdf", "texto": "la rodilla del usuario"}, "t": time.time()}
    e.asistente._alternativas = ["claude_pro"]
    llego = []

    async def responder(p, mensajes, *a, **k):
        llego.append(json.dumps(mensajes, ensure_ascii=False))
        assert k.get("herramientas") is None or "rodilla" in llego[-1], "la prueba no lleva herramientas"
        # larga y con fechas: la clase de respuesta que se repasa con otro modelo y tus recuerdos
        yield "Es Canberra, desde el 9 de mayo de 1927.\n" + "\n".join(f"- dato {i} del 0{i}/05/1927" for i in range(1, 9))
    monkeypatch.setattr(proveedores, "responder", responder)

    async def todo(prueba):
        await asyncio.create_task(prueba)
    asyncio.run(todo(chequeo.pregunta(e)))
    assert len(llego) == 1 and "rodilla" not in llego[0]  # una sola llamada, y limpia
    llego.clear()

    async def tuya():
        async for _ in e.asistente.responder("¿Cuál es la capital de Australia?", None, "telefono"):
            pass
    asyncio.run(todo(tuya()))
    assert any("rodilla" in x for x in llego)  # la misma pregunta hecha por ti si lleva la conversacion


def test_sin_datos_quita_las_herramientas_de_cualquier_modelo_y_no_usa_claude(entorno, monkeypatch):
    """Un modelo de la nube con herramientas propias (Gemini) podia pedir tu correo aunque la pregunta fuera de prueba."""
    from cerebro import proveedores
    from cerebro.memoria import SIN_DATOS
    _, e, _, _ = entorno
    a = e.asistente
    nube = {"tipo": "openai", "nombre": "Nube", "modelo": "m", "usa_herramientas": True}
    claude = {"tipo": "claude_code", "nombre": "Claude", "modelo": "m"}
    monkeypatch.setattr(a.cfg, "proveedores_activos", lambda: {"claude_pro": claude, "nube": nube})
    vio = []

    async def responder(p, mensajes, *_, herramientas=None):
        vio.append((p["nombre"], herramientas is not None, "[privado]" in str(mensajes)))
        yield "hola"
    monkeypatch.setattr(proveedores, "responder", responder)

    async def correr(sin_datos):
        SIN_DATOS.set(sin_datos)
        a._alternativas, a._saber_general, a._memoria_basta = ["nube"], False, False
        async for _ in a._con_respaldo("claude_pro" if sin_datos else "nube", claude if sin_datos else nube,
                                       [{"role": "user", "content": "[contexto]\n[privado]\n[/contexto]\n\n¿Y?"}], None, True):
            pass

    async def todo():
        await asyncio.create_task(correr(True))
        await asyncio.create_task(correr(False))
    asyncio.run(todo())
    assert vio == [("Nube", False, False), ("Nube", True, True)]


def test_los_avisos_de_halo_sobre_si_mismo_no_son_de_tu_vida():
    from cerebro.proactivo import SOBRE_HALO, _plano
    grave = {"nombre": "bd: integridad", "ok": False, "detalle": "x", "grave": True}
    for titulo in ("🛠️ Algo de Halo no funciona", "🛠️ Algo de Halo sin comprobar", armonia.aviso({"checks": [grave]})[0]):
        assert SOBRE_HALO.search(_plano(titulo)), titulo


def test_la_revision_de_la_noche_avisa_lo_que_importa():
    def r(*malos):
        return {"checks": [{"nombre": n, "ok": False, "detalle": "x", "grave": True} for n in malos]}
    examen, tarjeta, bd = "calidad: examen de respuestas", "PC: tarjeta de video con margen", "bd: integridad"
    assert armonia.aviso(r(examen, tarjeta), r(tarjeta)) is None  # una mala noche, y lo de la tarjeta nunca
    assert "Contesta peor" in armonia.aviso(r(examen), r(examen))[1]
    assert "memoria" in armonia.aviso(r(bd), None)[1]
    aparte = r(examen)
    aparte["checks"][0]["aparte"] = True  # el examen ya aviso el mismo, con las que fallo: no se dice dos veces
    assert armonia.aviso(aparte, r(examen)) is None
    assert armonia.aviso({"checks": [{"nombre": bd, "ok": True, "detalle": "", "grave": True}]}, None) is None

"""Un modelo que falla a media respuesta: llega una respuesta completa, sin pegar dos ni repetir en la burbuja."""
import asyncio
import json

import pytest
import test_cerebro
from test_cerebro import recibir_hasta_fin

from cerebro import proveedores

entorno = test_cerebro.entorno

CORTADA = "La capital de Francia es una ciudad muy grande. Tiene un río que "
ENTERA = "La capital de Francia es París."


@pytest.fixture(autouse=True)
def sin_pausas():
    yield
    proveedores._PAUSA.clear()
    proveedores._FALLOS.clear()


def asistente(monkeypatch, responder, tipo="openai", herramientas=None):
    from cerebro.asistente import Asistente

    monkeypatch.setattr(proveedores, "responder", responder)
    activos = {"nube": {"nombre": "nube", "tipo": tipo, "url": "a"},
               "otra": {"nombre": "otra", "tipo": "openai", "url": "b"}}
    a = Asistente.__new__(Asistente)
    a.cfg = type("C", (), {"__getitem__": lambda s, k: {"modelo": {"temperatura": 0.3}}[k],
                           "proveedores_activos": lambda s: activos})()
    a._alternativas = ["otra"]
    a.herramientas = herramientas
    a.cuota = type("Q", (), {"anotar": lambda s: None, "limite_del_plan": lambda s, *x: False})()
    a.espera_de = lambda *x: 6
    a._tokens = lambda: 100

    async def todo():
        return [t async for t in a._con_respaldo("nube", activos["nube"], [], None, False)]
    return lambda: asyncio.run(todo())


def modelos(herramienta=""):
    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        if p["nombre"] == "nube":
            if herramienta:
                yield {"t": "herramienta", "nombre": herramienta}
            yield CORTADA
            raise proveedores.ErrorProveedor("nube: sin conexion (ReadError)")
        yield ENTERA
    return responder


def test_si_se_corta_contesta_otro_desde_el_principio(monkeypatch):
    out = asistente(monkeypatch, modelos())()
    assert out == [CORTADA, {"t": "reinicia"}, {"t": "respaldo", "nombre": "otra"}, ENTERA]


def test_despues_de_buscar_tambien(monkeypatch):
    assert asistente(monkeypatch, modelos("buscar_web"))()[-1] == ENTERA


def test_despues_de_una_accion_no_se_repite(monkeypatch):
    """Otro modelo empezaria de cero y crearia el recordatorio dos veces."""
    out = asistente(monkeypatch, modelos("recordatorio_crear"))()
    assert ENTERA not in out and "pudo quedar hecho" in out[-1]


def test_en_el_chat_y_en_la_voz(entorno, monkeypatch):
    cfg, cliente = entorno[0], entorno[2]
    dichas = []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        if not dichas_de:
            dichas_de.append(p["nombre"])
            yield CORTADA
            raise proveedores.ErrorProveedor("sin conexion")
        yield ENTERA
    dichas_de: list = []

    async def flujo(texto):
        dichas.append(texto)
        yield b"\0\0"
    monkeypatch.setattr(proveedores, "responder", responder)
    from cerebro.habla import Habla
    monkeypatch.setattr(Habla, "disponible", property(lambda s: True))
    monkeypatch.setattr(Habla, "flujo", lambda s, t: flujo(t))

    cfg["proveedores"]["groq"].update(activado=True, api_key="x")
    with cliente.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "dime algo de Francia", "voz": True,
                               "proveedor": "groq"}))
        vistos = []
        while not vistos or vistos[-1]["t"] not in ("audio_fin", "error"):
            vistos.append(json.loads(ws.receive_text()))
    assert vistos[-1]["t"] == "audio_fin", vistos[-1]
    fin = next(e for e in vistos if e["t"] == "fin")
    assert fin["texto"].startswith(ENTERA) and "río" not in fin["texto"]  # con esto la app cambia la burbuja: sin el texto cortado ni el aviso
    assert any("Se me cortó" in e["texto"] for e in vistos if e["t"] == "delta")
    dicho = " ".join(dichas)
    assert "Se me cortó" in dicho and ENTERA in dicho and "Tiene un río" not in dicho


def test_un_error_a_media_respuesta_no_pasa_por_bueno(monkeypatch):
    """OpenRouter y otros lo mandan como un trozo mas, y la respuesta quedaba cortada como si nada."""
    import httpx

    def contesta(request):
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"La capital "}}]}\n\n'
                                        'data: {"error":{"message":"provider disconnected"},"choices":[]}\n\n')

    async def pasos():
        monkeypatch.setattr(proveedores, "_http", httpx.AsyncClient(transport=httpx.MockTransport(contesta)))
        p = {"nombre": "x", "tipo": "openai", "url": "https://x.example/v1", "modelo": "m"}
        salida = []
        with pytest.raises(proveedores.ErrorProveedor, match="provider disconnected"):
            async for t in proveedores.responder(p, [{"role": "user", "content": "hola"}], None, 50, 0.1):
                salida.append(t)
        assert salida == ["La capital "]
    asyncio.run(pasos())


def herramienta_y_fallo(usos):
    """El modelo "nube" usa una herramienta que crea algo y falla sin haber escrito nada."""
    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        usos.append(p["nombre"])
        yield {"t": "herramienta", "nombre": "recordatorio_crear"}
        if p["nombre"] == "nube":
            raise proveedores.ErrorProveedor("nube 429: rate limit; try again in 1s")
        yield ENTERA
    return responder


@pytest.mark.parametrize("cambio", [None, "otro-modelo"])
def test_accion_y_fallo_sin_texto_no_se_repite(monkeypatch, cambio):
    """Ni otro modelo, ni otro del mismo servicio, ni el mismo tras esperar."""
    from cerebro import catalogo

    usos = []
    monkeypatch.setattr(catalogo, "cambiar_por_agotado", lambda *a: cambio)
    out = asistente(monkeypatch, herramienta_y_fallo(usos))()
    assert usos == ["nube"] and out[-2] == {"t": "a_medias"}
    assert "pudo quedar hecho" in out[-1] and "429" not in out[-1]


def test_accion_y_ni_una_palabra_tampoco_se_repite(monkeypatch):
    usos = []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        usos.append(p["nombre"])
        yield {"t": "herramienta", "nombre": "recordatorio_crear"}
    assert "pudo quedar hecho" in asistente(monkeypatch, responder)()[-1] and usos == ["nube"]


def test_claude_avisa_sus_herramientas_aunque_no_se_le_den(monkeypatch):
    recibidas = []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        recibidas.append(herramientas)
        yield ENTERA
    correr = asistente(monkeypatch, responder, tipo="claude_code", herramientas="las de Halo")
    correr()
    assert recibidas == ["las de Halo"]


def test_el_aviso_no_se_guarda_como_respuesta_revisada(entorno, monkeypatch):
    from cerebro import ya_revisado

    cfg, est, cliente = entorno[0], entorno[1], entorno[2]
    cfg["proveedores"]["groq"].update(activado=True, api_key="x")
    guardadas = []
    monkeypatch.setattr(ya_revisado, "guardar", lambda *a: guardadas.append(a))

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        est.herramientas.registro.append(("recordatorio_crear", "creado"))
        yield {"t": "herramienta", "nombre": "recordatorio_crear"}
        raise proveedores.ErrorProveedor("sin conexion")
    monkeypatch.setattr(proveedores, "responder", responder)
    with cliente.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "dime algo de Francia", "proveedor": "groq"}))
        fin = recibir_hasta_fin(ws)[-1]
    assert fin["t"] == "fin" and fin["texto"].startswith("Se me cortó antes de terminar") and not guardadas


def registradas():
    from cerebro import composio, herramientas

    listas = [v for v in vars(herramientas).values() if isinstance(v, list)] + [composio.ESQUEMAS]
    return {e["function"]["name"] for lista in listas for e in lista if isinstance(e, dict) and "function" in e}


def test_toda_herramienta_esta_clasificada():
    from cerebro.charla import respaldo

    grupos = [respaldo.SOLO_MIRAN, respaldo.CAMBIAN, frozenset(respaldo.SEGUN_ARGS)]
    todas = registradas()
    assert len(todas) > 40
    sin_grupo = todas - frozenset().union(*grupos)
    assert not sin_grupo, f"di en charla/respaldo.py si solo miran o cambian algo: {sorted(sin_grupo)}"
    assert sum(map(len, grupos)) == len(frozenset().union(*grupos)), "hay una herramienta en dos grupos"
    assert not frozenset().union(*grupos) - todas, "sobran nombres que ya no existen"


@pytest.mark.parametrize("nombre,args,repite", [
    ("whatsapp_grupos", {}, True),
    ("gmail_adjuntos", {"id_mensaje": "1"}, True),
    ("composio_buscar", {"que": "notion"}, True),
    ("navegar_web", {"url": "https://x.example"}, True),
    ("navegar_web", {"url": "https://x.example", "acciones": []}, True),
    ("navegar_web", {"acciones": [{"clic": 1}]}, False),
    ("navegar_web", None, False),  # Claude no manda los args
    ("composio_usar", {"herramienta": "notion_search_pages"}, True),
    ("composio_usar", {"herramienta": "NOTION_CREATE_PAGE"}, False),
    ("composio_usar", None, False),
    ("recordatorio_crear", {}, False),
    ("herramienta_nueva_sin_clasificar", {}, False),
])
def test_solo_lo_que_cambia_algo_deja_sin_respuesta(monkeypatch, nombre, args, repite):
    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        if p["nombre"] == "nube":
            yield {"t": "herramienta", "nombre": nombre} | ({} if args is None else {"args": args})
            raise proveedores.ErrorProveedor("nube: sin conexion (ReadError)")
        yield ENTERA
    out = asistente(monkeypatch, responder)()
    assert (out[-1] == ENTERA) is repite and ("pudo quedar hecho" in str(out)) is not repite, out


def test_el_aviso_no_se_pierde_dentro_de_un_bloque_de_codigo(entorno, monkeypatch):
    cfg, cliente = entorno[0], entorno[2]
    cfg["proveedores"]["groq"].update(activado=True, api_key="x")

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        yield {"t": "herramienta", "nombre": "recordatorio_crear"}
        yield "Mira esto:\n```python\nx = 1\n"
        raise proveedores.ErrorProveedor("sin conexion")
    monkeypatch.setattr(proveedores, "responder", responder)
    with cliente.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "dime algo de Francia", "proveedor": "groq"}))
        fin = recibir_hasta_fin(ws)[-1]
    assert fin["t"] == "fin" and "pudo quedar hecho" in fin["texto"], fin


def test_el_aviso_del_corte_suena_antes_de_la_respuesta_nueva(entorno, monkeypatch):
    from cerebro.habla import Habla

    cfg, cliente = entorno[0], entorno[2]
    cfg["proveedores"]["groq"].update(activado=True, api_key="x")
    orden, llamadas = [], []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        llamadas.append(p["nombre"])
        if len(llamadas) == 1:
            yield CORTADA
            raise proveedores.ErrorProveedor("sin conexion")
        await asyncio.sleep(0.4)  # lo que tarda en empezar el siguiente
        orden.append("el siguiente empieza")
        yield ENTERA

    async def flujo(s, texto):
        orden.append(texto)
        yield b"\0\0"
    monkeypatch.setattr(proveedores, "responder", responder)
    monkeypatch.setattr(Habla, "disponible", property(lambda s: True))
    monkeypatch.setattr(Habla, "flujo", flujo)
    with cliente.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "dime algo de Francia", "voz": True,
                                 "proveedor": "groq"}))
        while json.loads(ws.receive_text())["t"] not in ("audio_fin", "error"):
            pass
    antes = orden[:orden.index("el siguiente empieza")]
    assert any("Se me cortó" in t for t in antes), orden


def test_en_llamada_el_corte_vuelve_a_poner_el_plazo():
    """Con algo ya dicho no habia limite: tras el corte, el siguiente modelo podia dejar la llamada callada."""
    from cerebro.tope_llamada import con_tope_de_llamada

    mensajes = []

    async def eventos():
        yield {"t": "delta", "texto": "Mira, "}
        yield {"t": "reinicia"}
        await asyncio.sleep(0.6)
        yield {"t": "delta", "texto": ENTERA}
        yield {"t": "fin", "texto": ENTERA}

    async def avisar(texto, titulo, **k):
        mensajes.append(texto)

    async def pasos():
        out = [e async for e in con_tope_de_llamada(eventos(), "capital", avisar, tope=0.2)]
        assert out[-1]["proveedor"] == "espera", out
        await asyncio.sleep(0.8)
        assert mensajes == [f"capital\n\n{ENTERA}"]
    asyncio.run(pasos())


def leer_por_http(monkeypatch, tipo, cuerpo):
    import httpx

    async def pasos():
        monkeypatch.setattr(proveedores, "_http", httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, text=cuerpo))))
        p = {"nombre": "x", "tipo": tipo, "url": "https://x.example/v1", "modelo": "m", "api_key": "k"}
        salida = []
        async for t in proveedores.responder(p, [{"role": "user", "content": "hola"}], None, 50, 0.1):
            salida.append(t)
        return salida
    return asyncio.run(pasos())


A_MEDIAS = {
    "openai": 'data: {"choices":[{"delta":{"content":"La capital "}}]}\n\n',
    "ollama": '{"message":{"content":"La capital "},"done":false}\n',
    "anthropic": 'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"La capital "}}\n\n',
}
FINAL = {
    "openai": 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n',  # sin [DONE] tambien vale
    "ollama": '{"message":{"content":""},"done":true}\n',
    "anthropic": 'data: {"type":"message_stop"}\n\n',
}


@pytest.mark.parametrize("tipo", sorted(A_MEDIAS))
def test_un_stream_sin_final_es_un_fallo(monkeypatch, tipo):
    with pytest.raises(proveedores.ErrorProveedor, match="a media respuesta"):
        leer_por_http(monkeypatch, tipo, A_MEDIAS[tipo])
    assert "".join(leer_por_http(monkeypatch, tipo, A_MEDIAS[tipo] + FINAL[tipo])).strip() == "La capital"


TEXTO_CLAUDE = {"type": "stream_event", "event": {"type": "content_block_delta",
                                                  "delta": {"type": "text_delta", "text": "La capital "}}}


@pytest.mark.parametrize("cierre", [[], [{"type": "result", "is_error": True, "subtype": "error_during_execution"}]],
                         ids=["proceso muerto", "result con error"])
def test_claude_cortado_con_texto_es_un_fallo(cierre):
    import sys

    guion = "".join(f"print({json.dumps(json.dumps(x))}, flush=True)\n" for x in [TEXTO_CLAUDE, *cierre])

    async def pasos():
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", guion, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        salida = []
        with pytest.raises(proveedores.ErrorProveedor):
            async for t in proveedores._leer_claude(proc):
                salida.append(t)
        await proc.wait()
        assert salida == ["La capital "]
    asyncio.run(pasos())

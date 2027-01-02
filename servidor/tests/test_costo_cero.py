"""«Solo costo cero»: encendido, nada sale hacia un servicio que no se sepa gratis, venga de donde venga el pedido."""
import asyncio
import copy
import json
import shutil
import time
from pathlib import Path

import httpx
import pytest
from test_cerebro import entorno  # noqa: F401

from cerebro import catalogo, costo_cero, cuota, habla, proveedores, salud_modelos, selector, uso_modelos
from cerebro.config import Config

OPENAI = {"tipo": "openai", "url": "https://api.openai.com/v1", "api_key": "k", "modelo": "mini", "nombre": "OpenAI"}
GROQ = {"tipo": "openai", "url": "https://api.groq.com/openai/v1", "api_key": "k", "modelo": "grande", "nombre": "Groq"}
GRATIS = {"tipo": "openai", "url": "https://openrouter.ai/api/v1", "api_key": "k", "modelo": "a/b:free", "nombre": "OR"}
CLAUDE = {"tipo": "claude_code", "cuenta": "claude-pro", "modelo": "haiku", "nombre": "Claude"}
PREGUNTA = [{"role": "user", "content": "hola"}]


def sse(*trozos, fin=True):
    lineas = [f"data: {json.dumps(t)}" for t in trozos] + (["data: [DONE]"] if fin else [])
    return httpx.Response(200, text="\n\n".join(lineas) + "\n\n")


def dice(texto="ok", **mas):
    return sse({"choices": [{"delta": {"content": texto}, "finish_reason": "stop"}]}, *([mas] if mas else []))


@pytest.fixture
def red(monkeypatch):
    """Internet de mentira: apunta cada pedido que sale y contesta lo que diga `red.contesta`."""
    class Red:
        pedidos: list = []
        contesta = staticmethod(lambda pedido: dice())
    r = Red()
    r.pedidos = []

    def api(pedido):
        r.pedidos.append(pedido)
        return r.contesta(pedido)
    real = httpx.AsyncClient
    monkeypatch.setattr(proveedores, "_http", real(transport=httpx.MockTransport(api)))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(api), **kw))
    return r


@pytest.fixture
def cfg(tmp_path):
    c = Config(tmp_path / "config.toml")
    c["modelo"]["solo_costo_cero"] = True
    c["proveedores"]["openai"].update(api_key="k", modelo="mini")
    c["proveedores"]["groq"]["api_key"] = "k"
    c["proveedores"]["gemini"]["api_key"] = "g"
    c["proveedores"]["openrouter_gratis"].update(api_key="k", modelo="a/b:free")
    uso_modelos.configurar(tmp_path)
    costo_cero.configurar(c, cuota.Cuota(c))
    yield c
    c["modelo"]["solo_costo_cero"] = False


def pedir(p, foto=None, **mas):
    async def todo():
        return "".join([t async for t in proveedores.responder(p, PREGUNTA, foto, 50, 0.1, **mas) if isinstance(t, str)])
    return asyncio.run(todo())


def estados(cfg):
    return {m["id"]: m["estado"] for m in costo_cero.estado(cfg)["modelos"]}


def test_apagado_de_fabrica_no_cambia_nada(tmp_path, red):
    c = Config(tmp_path / "config.toml")
    c["proveedores"]["openai"].update(api_key="k", modelo="mini")
    costo_cero.configurar(c, cuota.Cuota(c))
    assert not costo_cero.activo() and "openai" in c.proveedores_activos()
    assert pedir(OPENAI) == "ok" and len(red.pedidos) == 1


@pytest.mark.parametrize("p, estado", [
    ({"tipo": "ollama", "url": "http://127.0.0.1:11434", "modelo": "qwen3.5:9b"}, "permitido"),
    ({"tipo": "ollama", "motor": "llamacpp", "url": "http://127.0.0.1:8090/v1", "modelo": "gemma"}, "permitido"),
    ({"tipo": "ollama", "url": "http://127.0.0.1:11434", "modelo": "gpt-oss:120b-cloud"}, "sin_confirmar"),
    (GRATIS, "permitido"),
    ({**GRATIS, "modelo": "a/b"}, "bloqueado"),
    ({"tipo": "ollama", "url": "http://127.0.0.1:11434", "modelo": "kimi-cloud:latest "}, "sin_confirmar"),
    ({"tipo": "ollama", "url": "http://127.0.0.1:11434", "modelo": "nube-cloudy:7b"}, "permitido"),
    ({"tipo": "ollama", "url": "http://192.168.1.9:11434", "modelo": "m"}, "sin_confirmar"),
    ({**GRATIS, "url": "https://openrouter.ai.otro.example/v1"}, "sin_confirmar"),
    ({**GRATIS, "url": "http://openrouter.ai/api/v1"}, "sin_confirmar"),
    ({**GRATIS, "url": "https://openrouter.ai:443/api/v1", "modelo": "a/b"}, "bloqueado"),
    ({**OPENAI, "url": "https://api.openai.com./v1"}, "bloqueado"),
    ({**OPENAI, "url": "https://eu.api.openai.com/v1"}, "bloqueado"),
    ({**GRATIS, "url": "https://api.z.ai/api/paas/v4", "modelo": "glm-4.7-flash"}, "permitido"),
    ({**GRATIS, "url": "https://api.z.ai/api/paas/v4", "modelo": "glm-4.7-flashx"}, "bloqueado"),
    (GROQ, "sin_confirmar"), (CLAUDE, "permitido"), (OPENAI, "bloqueado"),
    ({**OPENAI, "url": "https://api.mistral.ai/v1"}, "bloqueado"),
    ({"tipo": "anthropic", "api_key": "k", "modelo": "x"}, "bloqueado"),
])
def test_los_tres_estados(cfg, p, estado):
    assert costo_cero.revisar(p)["estado"] == estado


def test_openai_con_saldo_sigue_sin_recibir_nada(cfg, red):
    # contestaria bien (le volvio el saldo), pero nadie le pregunta: ni el chat, ni una foto, ni la prueba de salud
    for foto in (None, b"jpg"):
        with pytest.raises(proveedores.ErrorProveedor, match="costo cero"):
            pedir(OPENAI, foto)
    assert asyncio.run(catalogo.probar(OPENAI, "mini"))["ok"] is False
    asyncio.run(salud_modelos.revisar(cfg))
    with pytest.raises(ValueError):
        costo_cero.confirmar(cfg, "openai", True)
    assert {x.url.host for x in red.pedidos} <= {"openrouter.ai"}


def test_una_foto_nunca_acaba_en_uno_de_pago(cfg):
    lista = selector.alternativas("foto", cfg.proveedores_activos())
    assert lista and not {"openai", "anthropic", "gemini", "groq"} & set(lista)


def test_tu_revision_vale_para_la_cuenta_y_caduca(cfg, red, monkeypatch):
    assert costo_cero.confirmar(cfg, "gemini", True)
    e = estados(cfg)
    assert {e[n] for n in ("gemini", "gemini_rapido", "gemini_pro", costo_cero.VOZ)} == {"permitido"}
    assert e["groq"] == "sin_confirmar"  # otra cuenta
    g = cfg["proveedores"]["gemini"]
    antes = g["modelo"]
    g["modelo"] = "otro"
    assert "gemini" not in cfg.proveedores_activos()
    g["modelo"] = antes
    assert "gemini" in cfg.proveedores_activos()
    g["api_key"] = "nueva"
    assert not {"gemini", "gemini_rapido"} & set(cfg.proveedores_activos())
    g["api_key"] = "g"
    ahora = time.time()
    monkeypatch.setattr(costo_cero.time, "time", lambda: ahora + 30 * 86400 + 1)
    cfg["modelo"]["solo_costo_cero"] = False
    estados(cfg)
    assert not costo_cero.avisos()  # mirar con el modo apagado no gasta el aviso
    cfg["modelo"]["solo_costo_cero"] = True
    assert "gemini" not in cfg.proveedores_activos()
    assert sum("30 días" in t for t in costo_cero.avisos()) >= 1 and not costo_cero.avisos()
    # apagar y encender no alarga ninguna revision
    costo_cero.encender(cfg, False)
    costo_cero.encender(cfg, True)
    assert "gemini" not in cfg.proveedores_activos()


def test_al_encender_cuenta_lo_ya_revisado_en_cloudflare(cfg):
    cfg["modelo"]["solo_costo_cero"] = False
    cf = cfg["proveedores"]["cloudflare_gratis"]
    cf.update(api_key="k", url="https://api.cloudflare.com/client/v4/accounts/x/ai/v1", modelo="m", confirmo_gratis=True)
    assert estados(cfg)["cloudflare_gratis"] == "sin_confirmar"
    costo_cero.encender(cfg, True)
    assert "cloudflare_gratis" in cfg.proveedores_activos() and "groq" not in cfg.proveedores_activos()
    assert any("Groq" in t for t in costo_cero.avisos())  # dice cuales quedan fuera
    cf["modelo"] = "otro"  # solo cuenta la primera vez: otro modelo, aunque apagues y enciendas, se revisa
    costo_cero.encender(cfg, False)
    costo_cero.encender(cfg, True)
    assert "cloudflare_gratis" not in cfg.proveedores_activos()


@pytest.mark.parametrize("codigo, cuerpo, cobro", [
    (402, "Payment Required", True), (429, "insufficient_quota: check your plan and billing details", True),
    (429, "You have no credits remaining", True), (429, "Your prepayment credits are depleted", True),
    (400, "Insufficient account balance", True), (403, "This request requires more credits", True),
    # cupo gratis agotado: no es un cobro, mañana vuelve
    (429, "RESOURCE_EXHAUSTED: you exceeded your current quota, please check your plan and billing details", False),
    (429, "Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day", False),
    (500, "error 402 tokens", False),
])
def test_un_cobro_bloquea_hasta_que_lo_revises(cfg, red, codigo, cuerpo, cobro):
    red.contesta = lambda p: httpx.Response(codigo, text=cuerpo)
    with pytest.raises(proveedores.ErrorProveedor):
        pedir(GRATIS)
    assert (costo_cero.revisar(GRATIS)["estado"] == "bloqueado") is cobro
    assert bool(costo_cero.avisos()) is cobro
    if cobro:
        red.contesta = lambda p: dice()
        costo_cero._ruta = None  # tambien despues de reiniciar
        costo_cero.confirmar(cfg, "openrouter_gratis", False)  # decir "no lo uso" no lo desbloquea
        with pytest.raises(proveedores.ErrorProveedor, match="costo cero"):
            pedir(GRATIS)
        assert len(red.pedidos) == 1
        costo_cero.confirmar(cfg, "openrouter_gratis", True)
        assert pedir(GRATIS) == "ok"


def test_cada_ronda_pasa_por_la_puerta(cfg, red):
    class Herr:
        def esquemas(self):
            return [{"type": "function", "function": {"name": "x", "parameters": {}}}]

        async def ejecutar(self, nombre, args):
            costo_cero._bloquear(GRATIS, "contestó que hay que pagar")  # otro pedido lo supo mientras tanto
            return "listo"
    red.contesta = lambda p: sse({"choices": [{"delta": {"tool_calls": [
        {"index": 0, "id": "1", "function": {"name": "x", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]})
    with pytest.raises(proveedores.ErrorProveedor, match="costo cero"):
        pedir({**GRATIS, "usa_herramientas": True}, herramientas=Herr())
    assert len(red.pedidos) == 1


def test_cinco_a_la_vez_no_pasan_el_tope(tmp_path):
    uso_modelos.configurar(tmp_path)
    url, m = "https://x.example/v1", "m"
    reservas: list = []
    for _ in range(5):
        try:
            reservas.append(uso_modelos.intentar(url, m, tope_tokens=10000, estimados=4000))
        except uso_modelos.LimiteLocal:
            continue
    assert len(reservas) == 2
    uso_modelos.sumar_tokens(url, m, 1500, 100, reservas[0])  # este gasto menos de lo apartado
    assert uso_modelos.comprometidos(url, m) == 5500
    uso_modelos.configurar(tmp_path)  # el otro nunca dijo cuanto: se queda contado, tambien tras reiniciar
    assert uso_modelos.comprometidos(url, m) == 5500 and uso_modelos.estado(url, m)["tokens_hoy"] == 1500


@pytest.mark.parametrize("respuesta, queda", [
    (lambda p: sse({"choices": [{"delta": {"content": "a med"}}]}, fin=False), True),   # se corto: pudo gastar
    (lambda p: httpx.Response(503, text="caido"), True),
    (lambda p: httpx.Response(429, text="muchos"), False),                            # no lo atendio
    (lambda p: dice(usage={"total_tokens": 20, "completion_tokens": 5}), False),
])
def test_una_respuesta_cortada_si_cuenta(cfg, red, respuesta, queda):
    red.contesta = respuesta
    p = {**GRATIS, "tope_tokens_dia": 100000}
    try:
        pedir(p)
    except proveedores.ErrorProveedor:
        pass
    assert (uso_modelos.comprometidos(p["url"], p["modelo"]) > 50) is queda


def test_sin_internet_no_gasta_el_tope_y_la_foto_si_pesa(cfg, red):
    def caida(p):
        raise httpx.ConnectError("sin red")
    p = {**GRATIS, "tope_tokens_dia": 100000}
    red.contesta = caida
    with pytest.raises(proveedores.ErrorProveedor):
        pedir(p)
    assert uso_modelos.comprometidos(p["url"], p["modelo"]) == 0
    red.contesta = lambda p: dice()
    pedir(p, b"jpg")
    assert uso_modelos.comprometidos(p["url"], p["modelo"]) > proveedores.TOKENS_POR_FOTO


def test_el_orden_por_credito_cuenta_lo_apartado(cfg):
    from cerebro import ranking
    p = {**OPENAI, "tope_tokens_dia": 30000}
    uso_modelos.intentar(p["url"], p["modelo"], 30000, 24000)
    assert asyncio.run(ranking.credito("openai_gratis", p))[0] == 2


@pytest.fixture
def plan(cfg, red, monkeypatch):
    """Claude con sesion y revisado; `plan(...)` es lo que contesta la lectura de su plan."""
    monkeypatch.setattr(proveedores, "_acceso_claude", lambda c: "llave")
    monkeypatch.setattr(proveedores, "identidad_claude", lambda c="x": "yo")
    monkeypatch.setattr(proveedores, "_token_claude", lambda c: "")

    def poner(cinco=10.0, semana=20.0, extra=False, codigo=200):
        red.contesta = lambda p: httpx.Response(codigo, json={
            "five_hour": {"utilization": cinco, "resets_at": "2099-01-01T00:00:00Z"},
            "seven_day": {"utilization": semana, "resets_at": None}, "extra_usage": {"is_enabled": extra}})
    poner()
    return poner


def exigir_claude():
    return asyncio.run(costo_cero.exigir_con_plan(CLAUDE))


def test_claude_lee_su_plan_sin_gastar_y_sigue(plan, red):
    plan(cinco=1.0)  # 1 %, no el 100 %
    exigir_claude()
    exigir_claude()
    assert [x.method for x in red.pedidos] == ["GET"]  # la lectura vale un rato


@pytest.mark.parametrize("lectura, motivo", [
    ({"cinco": 81}, "reserva"), ({"cinco": 105.0}, "reserva"), ({"semana": 86}, "reserva"),
    ({"extra": True}, "no vuelve hasta que lo revises")])
def test_claude_no_sale(plan, red, lectura, motivo):
    plan(**lectura)
    for _ in range(3):
        with pytest.raises(costo_cero.NoPermitido, match=motivo):
            exigir_claude()
    assert len(red.pedidos) == 1 and red.pedidos[0].method == "GET"


def test_claude_avisa_de_creditos_extra_en_una_respuesta(plan):
    costo_cero.ver_plan({"status": "allowed", "overageStatus": "rejected"})
    assert costo_cero.revisar(CLAUDE)["estado"] == "permitido"
    info = {"unifiedWindows": {"five_hour": {"utilization": .81, "resetsAt": 9e9}}}
    costo_cero._cuota.anotar_plan(info)
    costo_cero.ver_plan(info)
    assert "reserva" in costo_cero.avisos()[0]  # en automatico ya no se le pregunta: se dice al llegar
    costo_cero.ver_plan({"status": "allowed", "isUsingOverage": True})
    assert costo_cero.revisar(CLAUDE)["estado"] == "bloqueado"


def test_creditos_extra_vistos_con_el_modo_apagado(cfg, plan):
    cfg["modelo"]["solo_costo_cero"] = False
    costo_cero.ver_plan({"isUsingOverage": True})
    assert not costo_cero.avisos()  # apagado no se dice nada
    costo_cero.encender(cfg, True)
    with pytest.raises(costo_cero.NoPermitido):
        exigir_claude()


def test_una_semana_vieja_no_pasa_por_reciente(cfg, plan):
    ahora = [1_800_000_000.0]
    c = cuota.Cuota(cfg, reloj=lambda: ahora[0])
    def ventana(u):
        return {"utilization": u, "resetsAt": ahora[0] + 9 * 86400}
    c.anotar_plan({"unifiedWindows": {"five_hour": ventana(.1), "seven_day": ventana(.1)}})
    assert c.lectura_reciente("claude-pro")
    ahora[0] += 5 * 86400
    c.anotar_plan({"unifiedWindows": {"five_hour": ventana(.1)}})
    assert not c.lectura_reciente("claude-pro")


def test_tu_claude_sigue_de_principal_aunque_no_se_pueda_leer_el_plan(cfg, plan, red):
    """La cuenta con token no deja leerlo y una sesion vencida solo se renueva usandola: no por eso queda fuera."""
    plan(codigo=403)
    for _ in range(5):
        exigir_claude()
    assert len(red.pedidos) == 1  # y no se pregunta en cada respuesta
    assert estados(cfg)["claude_pro"] == "permitido" and not costo_cero.avisos()


def test_el_bloqueo_de_claude_no_se_pierde_solo(cfg, plan, monkeypatch):
    costo_cero.ver_plan({"isUsingOverage": True})
    assert "créditos extra" in costo_cero.revisar(CLAUDE)["motivo"]
    monkeypatch.setattr(proveedores, "identidad_claude", lambda c="x": "")  # su archivo a medias un momento
    assert costo_cero.revisar(CLAUDE)["estado"] == "bloqueado"
    (Path(cfg.carpeta) / costo_cero.ARCHIVO).write_text("{", encoding="utf-8")
    costo_cero._ruta = None
    with pytest.raises(costo_cero.NoPermitido):
        exigir_claude()
    costo_cero.confirmar(cfg, "claude_pro", True)
    exigir_claude()
    assert costo_cero.revisar({**CLAUDE, "modelo": "sonnet"})["estado"] == "permitido"


def test_ver_la_cuenta_de_claude_no_manda_ningun_pedido(cfg, plan, red):
    asyncio.run(proveedores.perfil_claude("claude-pro"))
    assert {x.method for x in red.pedidos} == {"GET"}


def test_con_facturacion_no_es_gratis(cfg):
    costo_cero.confirmar(cfg, "gemini", True)
    cfg["proveedores"]["gemini"]["facturacion_confirmada"] = True
    e = estados(cfg)
    assert {e[n] for n in ("gemini", "gemini_rapido", costo_cero.VOZ)} == {"bloqueado"}
    with pytest.raises(ValueError):
        costo_cero.confirmar(cfg, "gemini_rapido", True)
    cfg["proveedores"]["gemini"]["facturacion_confirmada"] = False
    cfg["proveedores"]["gemini_rapido"]["facturacion_confirmada"] = True  # en el perfil que hereda la clave
    assert estados(cfg)["gemini"] == "bloqueado"
    cfg["proveedores"]["gemini_rapido"]["facturacion_confirmada"] = False  # como al restaurar una copia de antes
    assert estados(cfg)["gemini"] == "sin_confirmar"


def test_no_usar_uno_que_cuesta_cero(cfg):
    costo_cero.confirmar(cfg, "openrouter_gratis", False)
    assert "openrouter_gratis" not in cfg.proveedores_activos()
    assert not costo_cero.puede_cambiar_solo(GRATIS, cfg)  # ni se le buscan modelos
    costo_cero.confirmar(cfg, "openrouter_gratis", True)
    assert "openrouter_gratis" in cfg.proveedores_activos()


def test_ollama_dice_si_el_modelo_corre_en_su_nube(cfg, red):
    p = {"tipo": "ollama", "url": "http://127.0.0.1:11434", "modelo": "mi-alias", "nombre": "Alias"}
    red.contesta = lambda x: httpx.Response(200, json={"remote_host": "https://ollama.com"})
    for _ in range(2):
        with pytest.raises(proveedores.ErrorProveedor, match="costo cero"):
            pedir(p)
    assert [x.url.path for x in red.pedidos] == ["/api/show"]
    assert costo_cero.revisar({**p, "tipo": "openai", "url": "http://127.0.0.1:11434/v1", "modelo": "x:cloud"})["estado"] \
        == "sin_confirmar"
    with pytest.raises(proveedores.ErrorProveedor, match="costo cero"):
        pedir({**p, "tipo": "openai", "url": "http://127.0.0.1:11434/v1"})


def test_si_ollama_no_contesta_vale_lo_que_ya_dijo(cfg, red, monkeypatch):
    p = {"tipo": "ollama", "url": "http://127.0.0.1:11434", "modelo": "mi-alias", "nombre": "Alias"}
    habla_ok = json.dumps({"message": {"content": "ok"}, "done": True})
    datos = [httpx.Response(500)]

    def contesta(x):
        return datos[0] if x.url.path == "/api/show" else httpx.Response(200, text=habla_ok)
    red.contesta = contesta
    with pytest.raises(proveedores.ErrorProveedor, match="costo cero"):
        pedir(p)
    datos[0] = httpx.Response(200, json={})
    assert pedir(p) == "ok"
    datos[0] = httpx.Response(500)
    costo_cero._remotos.clear()
    costo_cero._ruta = None  # tras reiniciar
    assert pedir(p) == "ok"
    habla_ok = json.dumps({"remote_host": "https://ollama.com", "message": {"content": "ok"}, "done": True})
    with pytest.raises(proveedores.ErrorProveedor, match="nube de Ollama"):
        pedir(p)
    assert costo_cero.revisar(p)["estado"] == "sin_confirmar"


def test_un_cobro_a_media_respuesta(cfg, red):
    red.contesta = lambda p: sse({"error": {"code": 402, "message": "otra frase"}})
    with pytest.raises(proveedores.ErrorProveedor):
        pedir(GRATIS)
    assert costo_cero.revisar(GRATIS)["estado"] == "bloqueado"


def test_la_voz_pasa_por_la_misma_puerta(cfg, red, tmp_path):
    h = habla.Habla({"kokoro_voz": "gemini:es-419-podcaster-15"}, tmp_path)
    h.clave_gemini = lambda: "g"

    async def hablar():
        return [t async for t in h._gemini_flujo("hola")]
    assert not h.gemini
    with pytest.raises(costo_cero.NoPermitido):
        asyncio.run(hablar())
    assert not red.pedidos
    costo_cero.confirmar(cfg, "gemini", True)
    assert h.gemini
    red.contesta = lambda p: httpx.Response(402, text="paga")
    with pytest.raises(RuntimeError):
        asyncio.run(hablar())
    assert not h.gemini and "gemini" not in cfg.proveedores_activos()  # es la misma cuenta
    assert uso_modelos.estado(habla.GEMINI_URL, habla.GEMINI_TTS)["solicitudes"] == 1


def test_no_cambia_de_modelo_ni_prueba_otros_solo(cfg, red):
    costo_cero.confirmar(cfg, "gemini", True)
    cfg["proveedores"]["gemini"]["modelos_alternos"] = ["otro"]
    antes = cfg["proveedores"]["gemini"]["modelo"]
    assert catalogo.cambiar_por_agotado(cfg, "gemini", "Gemini 429: quota per day") is None
    asyncio.run(catalogo.actualizar(cfg, solo={"gemini", "groq"}))
    assert cfg["proveedores"]["gemini"]["modelo"] == antes and not red.pedidos
    assert costo_cero.puede_cambiar_solo({**GRATIS, "modelo": ""}, cfg)  # el catalogo todavia no le eligio uno


def test_salud_no_dice_que_volvieron_los_que_ya_no_se_usan(cfg, red):
    (Path(cfg.carpeta) / salud_modelos.ARCHIVO).write_text(json.dumps({"modelos": {}, "avisado": ["openai"]}))
    red.contesta = lambda p: dice("391")
    dichos = []

    async def avisar(*a):
        dichos.append(a)
    asyncio.run(salud_modelos.revisar(cfg, avisar))
    assert not dichos


def test_archivo_dañado_no_abre_ni_rompe(cfg):
    costo_cero.confirmar(cfg, "groq", True)
    ruta = Path(cfg.carpeta) / costo_cero.ARCHIVO
    assert '"k"' not in ruta.read_text(encoding="utf-8") and "groq" in cfg.proveedores_activos()
    suyo = next(iter(json.loads(ruta.read_text(encoding="utf-8"))["confirmado"]))
    for entrada in ('"x"', '{"cuando": "x"}', "[1]", '{"cuando": Infinity}', '{"cuando": 9e10}'):
        ruta.write_text('{"confirmado": {"%s": %s}}' % (suyo, entrada), encoding="utf-8")
        costo_cero._ruta = None
        activos = cfg.proveedores_activos()
        assert "groq" not in activos and {"local", "openrouter_gratis"} <= set(activos), entrada
    for malo in ("{", "[]", '{"confirmado": []}', "[" * 200000):
        costo_cero.avisos()
        costo_cero._dichos.clear()
        ruta.write_text(malo, encoding="utf-8")
        costo_cero._ruta = None
        # se pudo perder un cobro: ni lo que cuesta $0 sale hasta que lo revises
        assert {p["tipo"] for p in cfg.proveedores_activos().values()} == {"ollama"}
        assert len(costo_cero.avisos()) == 1
    for borrar in (False, True):  # tras reiniciar sigue en duda, tambien si no se pudo escribir el archivo nuevo
        if borrar:
            ruta.unlink()
        costo_cero._ruta = None
        assert "openrouter_gratis" not in cfg.proveedores_activos()
    costo_cero.confirmar(cfg, "openrouter_gratis", True)
    assert "openrouter_gratis" in cfg.proveedores_activos()


def test_el_modelo_fijado_que_no_sale_deja_paso_al_siguiente(entorno, monkeypatch):  # noqa: F811
    c, est, _, _ = entorno
    c["proveedores"]["openai"].update(api_key="k", modelo="m")
    c["proveedores"]["openrouter_gratis"].update(api_key="k", modelo="a/b:free")
    c["modelo"]["principal"] = "openai"
    costo_cero.encender(c, True)
    costo_cero.avisos()
    usados = []

    async def falso(p, *a, **k):
        usados.append(p["modelo"])
        if p["modelo"] != "a/b:free":
            raise proveedores.ErrorProveedor("no esta")
        yield "Hola, todo bien."
    monkeypatch.setattr(proveedores, "_openai", falso)
    monkeypatch.setattr(proveedores, "_ollama", falso)

    async def preguntar():
        return [e async for e in est.asistente.responder("explícame qué es la fotosíntesis")]
    try:
        asyncio.run(preguntar())
        assert usados[-1] == "a/b:free" and "m" not in usados
        assert any("Elegiste" in t for t in costo_cero.avisos())
    finally:
        c["modelo"]["solo_costo_cero"] = False


def test_claude_fijado_en_la_reserva_deja_paso_al_siguiente(entorno, monkeypatch):  # noqa: F811
    c, est, _, _ = entorno
    monkeypatch.setattr(proveedores, "_acceso_claude", lambda _: "")
    c["modelo"].update(solo_costo_cero=True, principal="claude_pro")
    monkeypatch.setattr(c, "proveedores_activos", lambda: {"claude_pro": CLAUDE, "local": {
        "tipo": "ollama", "url": "http://127.0.0.1:1", "modelo": "m"}, "openrouter_gratis": GRATIS})
    monkeypatch.setattr(costo_cero, "exigir", lambda p: None)
    est.asistente.cuota.anotar_plan({"unifiedWindows": {"five_hour": {"utilization": .9, "resetsAt": 9e9}}})

    async def falso(p, *a, **k):
        yield "Hola, todo bien."
    monkeypatch.setattr(proveedores, "_openai", falso)

    async def preguntar():
        return [e async for e in est.asistente.responder("explícame qué es la fotosíntesis")]
    try:
        assert "todo bien" in json.dumps(asyncio.run(preguntar()), ensure_ascii=False, default=str)
        assert est.asistente.proveedor("no-existe")[0] in ("local", "openrouter_gratis")
    finally:
        c["modelo"]["solo_costo_cero"] = False


def test_tus_cuentas_de_claude_conservan_su_lugar(entorno, monkeypatch):  # noqa: F811
    c, est, _, _ = entorno
    dos = {"claude_pro": {**CLAUDE, "rol": "personal"}, "claude_pro_2": {**CLAUDE, "cuenta": "claude-pro-2", "rol": "personal"}}
    c["proveedores"].update(copy.deepcopy(dos))
    c["proveedores"]["openrouter_gratis"].update(api_key="k", modelo="a/b:free")
    monkeypatch.setattr(proveedores, "claude_pro_con_sesion", lambda *_: True)
    monkeypatch.setattr(shutil, "which", lambda *_: "claude")
    ordenes = []
    try:
        for c["modelo"]["solo_costo_cero"] in (False, True):
            ordenes.append([est.asistente._orden_con_cuota(t, "telefono") for t in ("complejo", "google", "resumen", "pesado")])
        assert ordenes[0] == ordenes[1] and all(o[0] in dos for o in ordenes[1])
    finally:
        c["modelo"]["solo_costo_cero"] = False


@pytest.mark.parametrize("encendido", [False, True])
def test_el_que_elegiste_va_primero_aunque_otro_rinda_mas(entorno, monkeypatch, encendido):  # noqa: F811
    from cerebro import automejora
    c, est, _, _ = entorno
    c["proveedores"]["groq"].update(api_key="k", modelo="grande")
    c["proveedores"]["openrouter_gratis"].update(api_key="k", modelo="a/b:free")
    costo_cero.confirmar(c, "groq", True)
    c["modelo"].update(solo_costo_cero=encendido, principal="groq")
    for tipo in ("corta", "larga", "con_herramientas"):
        for _ in range(4):
            automejora.anotar_modelo(est.mem, "groq", "grande", tipo, False)
            automejora.anotar_modelo(est.mem, "openrouter_gratis", "a/b:free", tipo, True, latencia_s=.3)
    usados = []

    async def falso(p, *a, **k):
        usados.append(p["modelo"])
        yield "Hola, todo bien."
    monkeypatch.setattr(proveedores, "_openai", falso)

    async def preguntar():
        return [e async for e in est.asistente.responder("explícame qué es la fotosíntesis")]
    try:
        asyncio.run(preguntar())
        assert usados[0] == "grande"
    finally:
        c["modelo"]["solo_costo_cero"] = False


def test_un_archivo_ocupado_no_borra_tus_revisiones(cfg, monkeypatch):
    costo_cero.confirmar(cfg, "groq", True)
    bien = Path.read_text

    def ocupado(self, *a, **k):
        if self.name == costo_cero.ARCHIVO:
            raise PermissionError("en uso")
        return bien(self, *a, **k)
    costo_cero._ruta = None
    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", ocupado)
        assert not {"groq", "openrouter_gratis"} & set(cfg.proveedores_activos())
        with pytest.raises(OSError):
            costo_cero.confirmar(cfg, "gemini", True)
    assert {"groq", "openrouter_gratis"} <= set(cfg.proveedores_activos())


def test_conectado_de_verdad(entorno, monkeypatch):  # noqa: F811
    """Lo que solo vale si el sistema lo usa: el plan de Claude, el orden, los avisos, Brave, las voces y las copias."""
    from cerebro import arranque, copias
    c, est, cliente, _ = entorno
    c["proveedores"]["gemini"]["api_key"] = "g"
    c["modelo"]["solo_costo_cero"] = True
    h = {"Authorization": "Bearer " + c["servidor"]["token"]}
    try:
        assert costo_cero._cuota is est.asistente.cuota
        proveedores.AL_LIMITE_DEL_PLAN({"isUsingOverage": True}, "claude-pro")
        assert costo_cero.revisar(CLAUDE)["estado"] == "bloqueado" and "costo_cero.json" not in copias.INCLUIR_ARCHIVOS
        for via in (cliente.get("/voz/gemini/voces", headers=h), cliente.post("/voz/gemini/crear", json={}, headers=h)):
            assert via.status_code == 409
        assert "create_task(_avisos_costo_cero(estado))" in Path(arranque.__file__).read_text(encoding="utf-8")
        # los avisos llegan, tambien dos iguales el mismo dia, y uno que falla se repite
        llegaron, fallos = [], [1]

        async def avisar(texto, titulo, clave=None, **_):
            if fallos:
                fallos.pop()
                raise RuntimeError("sin red")
            llegaron.append(clave)
        vueltas = []

        async def dormir(s):
            vueltas.append(s)
            if len(vueltas) > 3:
                raise asyncio.CancelledError
        costo_cero.avisos()
        costo_cero._avisos += ["igual", "igual"]
        monkeypatch.setattr(est.proactivo, "avisar", avisar)
        monkeypatch.setattr(arranque.asyncio, "sleep", dormir)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(arranque._avisos_costo_cero(est))
        assert len(llegaron) == 2 == len(set(llegaron))
    finally:
        c["modelo"]["solo_costo_cero"] = False


def test_brave_no_se_usa(cfg, red):
    from cerebro.herramientas import Herramientas
    cfg["herramientas"].update(brave_api_key="b", tavily_api_key="t")
    red.contesta = lambda p: httpx.Response(200, json={"web": {"results": [{"title": "t", "description": "d", "url": "u"}]},
                                                    "results": [{"title": "t", "content": "d", "url": "u"}]})
    h = Herramientas.__new__(Herramientas)
    h.cfg, h._http = cfg, proveedores._http

    def preguntar(que):
        red.pedidos.clear()
        asyncio.run(h._buscar_web(que))
        return {x.url.host for x in red.pedidos}
    assert preguntar("una cosa") == {"api.tavily.com"}
    cfg["modelo"]["solo_costo_cero"] = False
    assert "api.search.brave.com" in preguntar("otra cosa")


def test_con_todo_bloqueado_contesta_el_de_la_pc(entorno, monkeypatch):  # noqa: F811
    c, est, cliente, _ = entorno
    for n in ("openai", "groq"):
        c["proveedores"][n].update(api_key="k", modelo="m")
    h = {"Authorization": "Bearer " + c["servidor"]["token"]}
    salieron = []

    async def falso(p, *a, **k):
        salieron.append(p["tipo"])
        yield "Hola, todo bien."
    monkeypatch.setattr(proveedores, "_openai", falso)
    monkeypatch.setattr(proveedores, "_ollama", falso)
    try:
        r = cliente.put("/costo-cero", json={"activo": True}, headers=h)
        assert r.status_code == 200 and r.json()["activo"] is True
        assert cliente.put("/costo-cero", json={}, headers=h).status_code == 400
        assert cliente.put("/costo-cero", json={"activo": "si"}, headers=h).status_code == 400
        assert cliente.put("/costo-cero/openai", json={"confirmo": True}, headers=h).status_code == 400
        assert cliente.put("/costo-cero/nadie", json={"confirmo": True}, headers=h).status_code == 404
        assert cliente.put("/costo-cero", json={"activo": False}).status_code in (401, 403)
        assert {p["tipo"] for p in c.proveedores_activos().values()} == {"ollama"}

        async def preguntar():
            return [e async for e in est.asistente.responder("explícame qué es la fotosíntesis")]
        asyncio.run(preguntar())
        assert salieron and set(salieron) == {"ollama"}
        assert cliente.put("/costo-cero/groq", json={"confirmo": True}, headers=h).status_code == 200
        assert "groq" in c.proveedores_activos()
    finally:
        cliente.put("/costo-cero", json={"activo": False}, headers=h)


def test_nadie_mas_le_habla_a_un_modelo_de_la_nube():
    """Un archivo nuevo que mande pedidos a estos servicios por su cuenta se saltaria la puerta."""
    carpeta = Path(costo_cero.__file__).parent
    servicios = ("api.openai.com", "api.groq.com", "api.mistral.ai", "api.anthropic.com", "openrouter.ai/api",
                 "generativelanguage.googleapis.com", "api.z.ai", "api.cloudflare.com")
    con = {str(f.relative_to(carpeta)).replace("\\", "/") for f in carpeta.rglob("*.py")
           if any(s in f.read_text(encoding="utf-8") for s in servicios)}
    # selector compara la direccion; config y rutas/modelos la guardan; catalogo, cuentas y ranking solo leen listas y cupos
    assert con == {"proveedores.py", "habla.py", "costo_cero.py", "config.py", "rutas/modelos.py", "catalogo.py",
                   "cuentas.py", "ranking.py", "selector.py"}

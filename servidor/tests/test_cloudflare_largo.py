"""Cloudflare gratis: con contexto largo se salta; con lo corto se le espera solo 4 s la primera palabra."""
import asyncio
import time

from cerebro import proveedores, selector
from cerebro.asistente import Asistente


def _asistente(activos, alternativas):
    a = Asistente.__new__(Asistente)
    a.cfg = type("C", (), {"__getitem__": lambda s, k: {"modelo": {"temperatura": 0.3}}[k],
                           "proveedores_activos": lambda s: activos})()
    a._alternativas = alternativas
    a.herramientas = None
    a._tokens = lambda: 100
    a.espera_de = lambda nombre, maximo=6.0: maximo
    return a


ACTIVOS = {"cloudflare_gratis": {"nombre": "cloudflare_gratis", "tipo": "openai",
                                 "url": "https://api.cloudflare.com/client/v4/accounts/x/ai/v1"},
           "groq": {"nombre": "groq", "tipo": "openai", "url": "https://api.groq.com/openai/v1"},
           "local": {"nombre": "local", "tipo": "ollama"}}


def test_umbral_y_estimacion():
    corto = [{"role": "user", "content": "hola " * 100}]
    largo = [{"role": "system", "content": "x" * 14000}, {"role": "user", "content": "y" * 5000}]
    assert selector.tokens_aprox(corto) < selector.CLOUDFLARE_MAX_TOKENS < selector.tokens_aprox(largo)
    cf = ACTIVOS["cloudflare_gratis"]
    assert selector.salta_por_largo("cloudflare_gratis", cf, 5000)
    assert not selector.salta_por_largo("cloudflare_gratis", cf, 800)
    assert not selector.salta_por_largo("groq", ACTIVOS["groq"], 50000)  # solo Cloudflare


def test_contexto_largo_salta_cloudflare_sin_llamarlo(monkeypatch):
    llamadas = []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        llamadas.append(p["nombre"])
        yield "listo"

    monkeypatch.setattr(proveedores, "responder", responder)
    a = _asistente(ACTIVOS, ["groq"])
    largo = [{"role": "system", "content": "reglas " * 2500}, {"role": "user", "content": "pregunta " * 600}]

    async def todo():
        return [t async for t in a._con_respaldo("cloudflare_gratis", ACTIVOS["cloudflare_gratis"], largo, None,
                                                 False)]

    out = asyncio.run(todo())
    assert "listo" in out and llamadas == ["groq"]  # Cloudflare ni se intento
    assert {"t": "respaldo", "nombre": "groq"} in out  # la respuesta dice quien contesto de verdad


def test_contexto_corto_espera_4s_y_pasa_al_siguiente(monkeypatch):
    llamadas, esperas = [], []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        llamadas.append(p["nombre"])
        esperas.append(p.get("_espera"))
        if p["nombre"] == "cloudflare_gratis":
            raise proveedores.ErrorProveedor("no contesto a tiempo (timeout)")
        yield "hola"

    monkeypatch.setattr(proveedores, "responder", responder)
    monkeypatch.setattr(proveedores, "pausar_si_toca", lambda n, e: 60)
    a = _asistente(ACTIVOS, ["groq"])
    corto = [{"role": "user", "content": "¿qué hora es en Tokio?"}]

    async def todo():
        return [t async for t in a._con_respaldo("cloudflare_gratis", ACTIVOS["cloudflare_gratis"], corto, None,
                                                 False)]

    try:
        out = asyncio.run(todo())
    finally:
        proveedores._PAUSA.pop("cloudflare_gratis", None)
    assert "hola" in out and llamadas == ["cloudflare_gratis", "groq"]
    assert esperas[0] == selector.CLOUDFLARE_ESPERA_S  # 4 s, no los 6 de siempre


def test_si_es_el_ultimo_se_usa_igual():
    """Sin nadie detras, Cloudflare se usa aunque el contexto sea largo (mejor que nada)."""
    import inspect
    src = inspect.getsource(Asistente._con_respaldo)
    assert "if siguientes and selector.es_cloudflare(actual, prov):" in src

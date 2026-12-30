import asyncio
import json

import httpx

from cerebro import web_gratis as wg


def _http(manejar):
    return httpx.AsyncClient(transport=httpx.MockTransport(manejar))


def test_jina_lee_y_respeta_el_cupo_por_minuto(monkeypatch):
    wg._jina_usos.clear()
    texto = "Contenido oficial " * 40

    async def correr():
        async with _http(lambda r: httpx.Response(200, text=texto)) as h:
            assert await wg.jina_leer(h, "https://www.uscis.gov/i-765") == texto.strip()
            for _ in range(wg.JINA_POR_MINUTO):
                await wg.jina_leer(h, "https://x.gov/a")
            assert await wg.jina_leer(h, "https://x.gov/b") == ""  # cupo del minuto: no se pasa
    asyncio.run(correr())
    wg._jina_usos.clear()


def test_jina_no_toma_una_verificacion_de_robot():
    wg._jina_usos.clear()

    async def correr():
        async with _http(lambda r: httpx.Response(200, text="Please complete the captcha " * 20)) as h:
            assert await wg.jina_leer(h, "https://x.gov/a") == ""
    asyncio.run(correr())


def test_tavily_cuenta_y_se_detiene_en_el_tope(tmp_path):
    def manejar(req):
        assert req.headers["authorization"] == "Bearer tvly-123"
        return httpx.Response(200, json={"results": [{"title": "T", "content": "C", "url": "https://u"}]})

    async def correr():
        async with _http(manejar) as h:
            assert await wg.tavily_buscar(h, "tvly-123", "algo", tmp_path) == [("T", "C", "https://u")]
            assert wg.tavily_usados(tmp_path) == 1
            (tmp_path / "tavily_uso.json").write_text(json.dumps({"mes": __import__("datetime").datetime.now()
                                                                  .strftime("%Y-%m"), "usados": wg.TAVILY_TOPE_MES}))
            assert await wg.tavily_buscar(h, "tvly-123", "algo", tmp_path) == []  # tope: ya no se usa
    asyncio.run(correr())


def test_tavily_cupo_agotado(tmp_path):
    async def correr():
        async with _http(lambda r: httpx.Response(432, json={})) as h:
            assert await wg.tavily_buscar(h, "tvly-123", "algo", tmp_path) == []
            assert wg.tavily_usados(tmp_path) == wg.TAVILY_TOPE_MES
    asyncio.run(correr())


def test_jina_no_toma_just_a_moment():
    wg._jina_usos.clear()
    pag = "Title: Just a moment...\nURL Source: https://egov.uscis.gov/x\nWarning: Target URL returned error 403: " \
          "Forbidden\n" + "texto " * 200

    async def correr():
        async with _http(lambda r: httpx.Response(200, text=pag)) as h:
            assert await wg.jina_leer(h, "https://egov.uscis.gov/x") == ""
    asyncio.run(correr())

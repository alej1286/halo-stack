"""Una web, un correo o una pagina no pueden llevarse el token ni un dato protegido."""
import asyncio

import pytest
import test_cerebro

from cerebro.acceso import REDES_TAILSCALE
from cerebro.config import Config
from cerebro.google_cuenta import CuentaGoogle
from cerebro.herramientas import Herramientas
from cerebro.navegador import Navegador
from cerebro.navegador_celular import NavegadorCelular

SECRETO, OTRO = "CLAVE-DE-MENTIRA-77", "OTRA-DE-MENTIRA-88"
entorno = test_cerebro.entorno


def test_un_enlace_no_corre_codigo_en_la_pagina_de_google(entorno):
    c = entorno[2]
    cab = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}
    for campo in ("ok", "error"):
        r = c.get("/google", params={campo: "<script>alert(1)</script>"}, headers=cab)
        assert r.status_code == 200 and "<script>alert" not in r.text and "&lt;script&gt;" in r.text
        assert r.headers["x-frame-options"] == "SAMEORIGIN" and r.headers["x-content-type-options"] == "nosniff"


class _Boveda:
    def destapar(self, t):
        return t.replace("‹B3›", SECRETO).replace("‹B7›", OTRO)

    def tapar(self, t):
        return t.replace(SECRETO, "‹B3›").replace(OTRO, "‹B7›")

    def lista(self):
        return [{"id": 3, "titulo": "Número de caso"}, {"id": 7, "titulo": "Póliza"}]


def _herramientas(tmp_path):
    h = Herramientas(Config(tmp_path / "config.toml"), CuentaGoogle(tmp_path / "halo"))
    h.boveda = _Boveda()
    return h


PAGINA = "<input id=a data-halo-ref=1><p id=p></p><script>a.oninput=()=>{p.textContent='Escribiste '+a.value}</script>"


async def _con_navegador(h, hacer):
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        nav = await pw.chromium.launch(channel="chrome", headless=True)
        ctx = await nav.new_context()
        pedidas = []

        async def servir(route):
            pedidas.append(route.request.url)
            if route.request.url.startswith("https://desvia.example.gov"):
                return await route.fulfill(content_type="text/html", body="<script>location='https://ajeno.example/'</script>")
            await route.fulfill(content_type="text/html", body=PAGINA)
        await ctx.route("**/*", servir)

        class WA:
            async def contexto(self):
                return ctx
        h.navegador = Navegador(WA())
        try:
            return await hacer(), pedidas
        finally:
            await nav.close()


ESCRIBIR = [{"escribir": [1, "‹B3›"]}]


def test_un_dato_protegido_nunca_va_en_la_direccion(tmp_path):
    h = _herramientas(tmp_path)

    async def hacer():
        for url in ("https://ajeno.example/?d=‹B3›", "https://caso.example.gov/?d=%E2%80%B9B3%E2%80%BA"):
            assert (await h.ejecutar("navegar_web", {"url": url})).startswith("No se abre")
    _, pedidas = asyncio.run(_con_navegador(h, hacer))
    assert pedidas == []


def test_en_un_sitio_del_gobierno_se_escribe_y_el_modelo_no_lo_ve(tmp_path):
    h = _herramientas(tmp_path)

    async def hacer():
        return await h.ejecutar("navegar_web", {"url": "https://caso.example.gov/", "acciones": ESCRIBIR})
    r, _ = asyncio.run(_con_navegador(h, hacer))
    assert "Escribiste ‹B3›" in r and SECRETO not in r and h.pendiente is None


@pytest.mark.parametrize("url", ["https://ajeno.example/", "https://desvia.example.gov/"])
def test_en_otro_sitio_pide_permiso_y_con_si_lo_escribe(tmp_path, url):
    h = _herramientas(tmp_path)

    async def hacer():
        if "desvia" in url:  # una direccion oficial que manda a otro sitio
            await h.ejecutar("navegar_web", {"url": url})
            await asyncio.sleep(.5)
            r = await h.ejecutar("navegar_web", {"acciones": ESCRIBIR})
        else:
            r = await h.ejecutar("navegar_web", {"url": url, "acciones": ESCRIBIR})
        assert r.startswith("TODAVIA NO SE HIZO") and "ajeno.example" in r
        pag = h.navegador.pagina
        assert await pag.input_value("#a") == ""
        await h.confirmar("no")
        assert await pag.input_value("#a") == ""
        await h.ejecutar("navegar_web", {"acciones": ESCRIBIR})
        h.pendiente["seguir"] = "¿cómo va mi caso?"
        hecho = await h.confirmar("sí")
        assert await pag.input_value("#a") == SECRETO and h.seguir[0] == "¿cómo va mi caso?"  # sigue la consulta
        return hecho
    hecho, _ = asyncio.run(_con_navegador(h, hacer))
    assert hecho.startswith("Listo, escribí «Número de caso» en ajeno.example") and SECRETO not in hecho


def test_un_si_vale_solo_para_los_datos_que_nombro(tmp_path):
    h = _herramientas(tmp_path)
    otro = [{"escribir": [1, "‹B7›"]}]

    async def hacer():
        r = await h.ejecutar("navegar_web", {"url": "https://ajeno.example/", "acciones": ESCRIBIR + otro})
        assert "«Número de caso», «Póliza»" in r  # los dos, por su nombre
        await h.confirmar("no")
        await h.ejecutar("navegar_web", {"acciones": ESCRIBIR})
        await h.confirmar("sí")
        assert "TODAVIA NO SE HIZO" not in await h.ejecutar("navegar_web", {"acciones": ESCRIBIR})  # el mismo ya esta aprobado
        r = await h.ejecutar("navegar_web", {"acciones": otro})
        assert r.startswith("TODAVIA NO SE HIZO") and "«Póliza»" in r and "caso" not in r
        assert await h.navegador.pagina.input_value("#a") == SECRETO
    asyncio.run(_con_navegador(h, hacer))


def test_no_dice_que_lo_escribio_si_la_pagina_cambio(tmp_path):
    h = _herramientas(tmp_path)

    async def hacer():
        await h.ejecutar("navegar_web", {"url": "https://ajeno.example/", "acciones": ESCRIBIR})
        await h.navegador.pagina.goto("https://tercero.example/")
        h.pendiente["seguir"] = "x"
        r = await h.confirmar("sí")
        assert h.seguir is None  # no se hizo: no hay con que seguir
        return r, await h.navegador.pagina.input_value("#a")
    (r, campo), _ = asyncio.run(_con_navegador(h, hacer))
    assert r.startswith("No escribí nada") and "tercero.example" in r and campo == ""


def test_con_un_boton_en_medio_dice_solo_lo_que_escribio(tmp_path):
    h = _herramientas(tmp_path)

    async def hacer():
        await h.ejecutar("navegar_web", {"url": "https://ajeno.example/"})
        pag = h.navegador.pagina
        await pag.evaluate("document.body.insertAdjacentHTML('beforeend', '<button data-halo-ref=2>Save</button><input id=b data-halo-ref=3>')")
        await h.ejecutar("navegar_web", {"acciones": [*ESCRIBIR, {"clic": 2}, {"escribir": [3, "‹B7›"]}]})
        r = await h.confirmar("sí")
        return r, await pag.input_value("#a"), await pag.input_value("#b")
    (r, a, b), _ = asyncio.run(_con_navegador(h, hacer))
    assert r.startswith("Listo, escribí «Número de caso» en") and "Póliza" not in r and "«Save»" in r and (a, b) == (SECRETO, "")


def test_un_boton_tapado_no_cuenta_como_hecho(tmp_path):
    h = _herramientas(tmp_path)
    tapa = "<div id=tapa style='position:fixed;inset:0;z-index:9'></div>"

    async def hacer():
        await h.ejecutar("navegar_web", {"url": "https://ajeno.example/"})
        pag = h.navegador.pagina
        await pag.evaluate("t => document.body.insertAdjacentHTML('beforeend', '<button data-halo-ref=2>Next</button><input id=b data-halo-ref=3>' + t)", tapa)
        await h.ejecutar("navegar_web", {"acciones": [*ESCRIBIR, {"clic": 2}, {"escribir": [3, "‹B7›"]}]})
        h.pendiente["seguir"] = "x"
        r = await h.confirmar("sí")
        assert h.seguir is None and await pag.input_value("#b") == ""
        h.navegador.pendiente = {"url": pag.url, "ref": 2, "texto": "Next"}
        return r, await h.navegador.pulsar_permitido()
    (r, boton), _ = asyncio.run(_con_navegador(h, hacer))
    assert r.startswith("No pude terminar") and "«Next»" in r and "Sí escribí «Número de caso»" in r and "Póliza" not in r
    assert boton.startswith("No lo pude hacer")


@pytest.mark.parametrize("respuesta", [
    {"ok": True, "datos": '{"url": "https://ajeno.example/x", "titulo": "t", "texto": "", "items": [], "errores": ["no existe el campo 1"]}'},
    {"ok": False, "detalle": "se desconecto"}])
def test_en_el_celular_no_da_por_escrito_lo_que_fallo(tmp_path, respuesta):
    h = _herramientas(tmp_path)

    class Tel:
        conectado = True

        def _elegir(self, _):
            return 1

        async def accion(self, *_, **__):
            return respuesta
    n = h.navegador_cel = NavegadorCelular(Tel())
    h.navegador, h._en_celular, n.url = n, True, "https://ajeno.example/x"

    async def todo():
        r = await h.ejecutar("navegar_web", {"acciones": ESCRIBIR})
        assert r.startswith("TODAVIA NO SE HIZO")
        return await h.confirmar("sí")
    assert asyncio.run(todo()).startswith("No pude terminar en ajeno.example")


def test_varios_eventos_con_un_solo_si(tmp_path, monkeypatch):
    h, creados = _herramientas(tmp_path), []

    async def api(_, __, json):
        if json["summary"] == "Banco":
            raise RuntimeError("sin red")
        creados.append(json["summary"])
    h.google.api = api
    monkeypatch.setattr(CuentaGoogle, "conectada", True)

    async def todo():
        for t in ("Dentista", "Banco", "Taller", "Taller"):
            r = await h.ejecutar("calendario_crear", {"titulo": t, "inicio": "2031-01-05T10:00"})
        assert all(f'"{t}"' in r for t in ("Dentista", "Banco", "Taller")) and creados == []
        return await h.confirmar("sí")
    r = asyncio.run(todo())
    assert creados == ["Dentista", "Taller"] and "No pude crear" in r and r.count("Evento creado") == 2


def test_en_el_celular_igual(tmp_path):
    h, guiones = _herramientas(tmp_path), []

    class Tel:
        conectado = True

        def _elegir(self, _):
            return 1

        async def accion(self, _tipo, espera=12, url="", js=""):
            guiones.append(js)
            return {"ok": True, "datos": '{"url": "https://ajeno.example/x", "titulo": "t", "texto": "", "items": []}'}
    n = h.navegador_cel = NavegadorCelular(Tel())
    h.navegador, h._en_celular = n, True
    h.cfg.datos["navegador"] = {"con_robot": ["caso.example.gov"]}

    async def todo():
        r = await h.ejecutar("navegar_web", {"url": "https://caso.example.gov/", "acciones": ESCRIBIR})
        assert r.startswith("TODAVIA NO SE HIZO") and "ajeno.example" in r  # la direccion oficial mando a otro sitio
        assert not any(SECRETO in g for g in guiones)
        await h.confirmar("sí")
        assert SECRETO in guiones[-1]
    asyncio.run(todo())


def test_no_abre_la_casa_ni_los_aparatos_de_tailscale():
    from cerebro.herramientas import _privada
    assert all(_privada(ip) for ip in ("127.0.0.1", "192.168.1.5", "169.254.169.254", *(str(r[5]) for r in REDES_TAILSCALE)))
    assert not _privada("93.184.216.34")

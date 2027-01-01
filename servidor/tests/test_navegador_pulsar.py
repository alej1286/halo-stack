"""Con el "si" del usuario, "Listo, " solo si de verdad se pulso ese boton."""
import asyncio
import re

import pytest

from cerebro.navegador import Navegador

URL = "https://portal.ejemplo.gov/x"


def _pulsar(cuerpo, texto="Confirm", ref=1):
    """Lo que contesta al pulsar el boton pendiente en esa pagina, y cuantas veces se pulso algo."""
    async def todo():
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            chrome = await pw.chromium.launch(channel="chrome", headless=True)
            ctx = await chrome.new_context()

            async def servir(route):
                await route.fulfill(content_type="text/html", body=cuerpo + (
                    "<script>window.n=0; document.addEventListener('click',e=>{e.preventDefault(); n++})</script>"))
            await ctx.route("**/*", servir)

            class WA:
                async def contexto(self):
                    return ctx
            nav = Navegador(WA(), privada=lambda host: host == "192.168.1.5")
            nav.pendiente = {"url": URL, "ref": ref, "texto": texto}
            try:
                r = await nav.pulsar_permitido()
                return r, await nav.pagina.evaluate("window.n")
            finally:
                await chrome.close()
    return asyncio.run(todo())


@pytest.mark.parametrize("cuerpo, porque", [
    ("<button>Confirm</button><input autocomplete=cc-number>", "tarjeta"),
    ("<a href='http://192.168.1.5/admin'>Confirm</a>", "red de la casa"),
    ("<button>Delete</button>", "ya no esta"),
    ("<p>nada</p>", "ya no esta"),
])
def test_si_no_pulso_lo_dice_y_por_que(cuerpo, porque):
    r, veces = _pulsar(cuerpo)
    assert not r.startswith("Listo") and r.startswith("No lo pude hacer") and porque in r and "Diselo" not in r and veces == 0


def test_pulsa_el_boton_aunque_cambie_su_numero():
    r, veces = _pulsar("<button>Delete</button><button>Confirm</button>")
    assert r.startswith("Listo, pulse «Confirm»") and veces == 1


def _filas(*nombres, boton="Delete"):
    return "<ul>" + "".join(f"<li><span>{n}</span> <button data-f='{n}'>{boton}</button></li>" for n in nombres) + "</ul>"


def _pedir_y_pulsar(antes, despues=None, cual=0, al_pedir=None):
    """Pide permiso por el boton numero `cual` de la pagina `antes`; antes del "si" la pagina pasa a `despues`
    (None: sigue igual). Devuelve (lo que contesta, que boton se pulso)."""
    async def todo():
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            chrome = await pw.chromium.launch(channel="chrome", headless=True)
            ctx = await chrome.new_context()

            async def servir(route):
                await route.fulfill(content_type="text/html", body=f"<div id=z>{antes}</div><script>window.pulsados=[];"
                                    "document.addEventListener('click',e=>{e.preventDefault(); pulsados.push(e.target.dataset.f)})</script>")
            await ctx.route("**/*", servir)

            class WA:
                async def contexto(self):
                    return ctx
            nav = Navegador(WA())
            try:
                await nav.navegar(URL)
                n = [k for k, it in nav.items.items() if it["clase"] == "boton"][cual]
                assert (await nav.navegar("", [{"clic": n}])).startswith("PERMISO")
                if al_pedir:
                    al_pedir(nav.pendiente)
                if despues is not None:
                    await nav.pagina.evaluate("h => { z.innerHTML = h }", despues)
                r = await nav.pulsar_permitido()
                return r, await nav.pagina.evaluate("window.pulsados")
            finally:
                await chrome.close()
    return asyncio.run(todo())


@pytest.mark.parametrize("despues", [
    None,                              # la pagina no cambio
    _filas("Uno", "Dos", "Tres"),      # se redibujo igual
    _filas("Cero", "Uno", "Dos"),      # cambio de lugar
])
def test_con_varios_iguales_pulsa_el_de_su_fila(despues):
    r, pulsados = _pedir_y_pulsar(_filas("Uno", "Dos", "Tres"), despues, cual=1)
    assert r.startswith("Listo") and pulsados == ["Dos"]


@pytest.mark.parametrize("antes, despues", [
    (_filas("Uno", "Dos"), _filas("Uno", "Tres")),                        # la suya ya no esta
    (_filas("Uno", "Dos"), _filas("Uno")),                                # queda solo el de otra
    ("<div><button>Delete</button></div>" * 2, "<div><button>Delete</button></div>" * 2),  # nada los distingue
    (_filas("Dos", "Dos"), _filas("Dos")),                                # eran iguales: no se sabe cual quedo
])
def test_si_no_se_sabe_cual_era_no_pulsa(antes, despues):
    r, pulsados = _pedir_y_pulsar(antes, despues, cual=1)
    assert r.startswith("No lo pude hacer") and pulsados == []


def test_el_mismo_elemento_vale_aunque_haya_otro_identico():
    r, pulsados = _pedir_y_pulsar(_filas("Dos", "Dos"), cual=1)
    assert r.startswith("Listo") and len(pulsados) == 1


def test_un_boton_largo_con_varios_bloques_se_encuentra():
    largo = "<div>Confirm the appointment</div>\n\n<div>   for the second week   </div>\n\n<div>of the following month</div>"
    boton = f"<button data-f=largo style='pointer-events:auto'>{largo}</button>".replace("<div>", "<div style='pointer-events:none'>")
    def al_pedir(p):  # el texto guardado: primero se juntan los espacios y despues se corta
        assert p["texto"] == "Confirm the appointment for the second week of the following"[:60]
        del p["boton"]  # aun sin lo demas, por el texto solo se encuentra
    r, pulsados = _pedir_y_pulsar(boton, boton, al_pedir=al_pedir)
    assert r.startswith("Listo") and len(pulsados) == 1


def _en_celular(antes, despues, otra_url=False):
    """El navegador del celular sobre una pagina de mentira: items por pagina y que numero se pulso."""
    from cerebro.navegador_celular import NavegadorCelular

    def items(filas):
        return [{"n": i + 1, "clase": "boton", "texto": "Delete", "nombre": "delete", "fila": f, "id": f"id-{f}-{i}",
                 "repetido": filas.count(f) > 1} for i, f in enumerate(filas)]
    pagina, pulsados = {"items": items(antes), "url": URL}, []

    class Tel:
        conectado = True

        async def accion(self, _tipo, espera=12, **d):
            import json
            pulsados.extend(int(x) for x in re.findall(r'\[\{"clic": (\d+)\}\]', d["js"]))
            return {"ok": True, "datos": json.dumps({"titulo": "t", "texto": "listo", "marcos": "", **pagina})}

    async def todo():
        cel = NavegadorCelular(Tel())
        await cel.navegar(URL)
        assert (await cel.navegar("", [{"clic": 2}])).startswith("PERMISO")
        pagina.update(items=items(despues), url=URL + ("/otra" if otra_url else ""))
        await cel._correr("", [])  # otra consulta miro la pagina mientras contestaba
        return await cel.pulsar_permitido()
    return asyncio.run(todo()), pulsados


def test_en_el_celular_tambien_pulsa_el_de_su_fila():
    r, pulsados = _en_celular(["Uno", "Dos"], ["Cero", "Uno", "Dos"])
    assert r.startswith("Listo") and pulsados == [3]


@pytest.mark.parametrize("antes, despues, otra_url", [
    (["Uno", "Dos"], ["Uno"], False),          # queda solo el de otra fila
    (["Dos", "Dos"], ["Dos"], False),          # eran iguales: no se sabe cual quedo
    (["Uno", "Dos"], ["Uno", "Dos"], True),    # otra pagina
])
def test_en_el_celular_si_no_es_seguro_no_pulsa(antes, despues, otra_url):
    r, pulsados = _en_celular(antes, despues, otra_url)
    assert r.startswith("No lo pude hacer") and pulsados == []


@pytest.mark.parametrize("acciones, url", [
    ([{"clic": 1}], URL + "/otra"),              # abrir y pulsar en la misma orden
    ([{"clic": 2}, {"clic": 1}], ""),            # el primer clic cambia la pagina
    ([{"clic": 9}], ""),                         # un numero que no esta en la pagina
])
@pytest.mark.parametrize("boton", ["Pay now", "Delete"])
def test_en_el_celular_no_pulsa_sin_saber_que_dice_el_boton(acciones, url, boton):
    import json

    from cerebro.navegador_celular import NavegadorCelular
    pulsados, estado = [], {"textos": ["Next", "More"]}

    class Tel:
        conectado = True

        async def accion(self, _tipo, espera=12, **d):
            nuevos = [int(x) for x in re.findall(r'"clic": (\d+)', d["js"])]
            pulsados.extend(nuevos)
            if nuevos or d["url"].endswith("/otra"):
                estado["textos"] = [boton, "Help"]
            return {"ok": True, "datos": json.dumps({
                "titulo": "t", "texto": "", "marcos": "", "url": d["url"] or URL,
                "items": [{"n": i + 1, "clase": "boton", "texto": t} for i, t in enumerate(estado["textos"])]})}

    async def todo():
        cel = NavegadorCelular(Tel())
        await cel.navegar(URL)
        return await cel.navegar(url, acciones)
    r = asyncio.run(todo())
    assert 1 not in pulsados and 9 not in pulsados and r.startswith(("PERMISO", "No puls"))

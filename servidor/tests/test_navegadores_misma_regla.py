"""Una sola regla para los dos navegadores: la misma tabla de casos corre en el de la PC y en el del celular, los dos
sobre Chromium de verdad (el del celular, con el mismo JavaScript que corre el telefono)."""
import asyncio
import time

import pytest

from cerebro.navegador import PERMISO, PERMISO_DATO, Navegador
from cerebro.navegador_celular import NavegadorCelular

URL = "https://portal.ejemplo.gov/x"
# anota lo que se pulsa y lo que se envia, y que nada se vaya de la pagina
ESPIA = ("<script>window.pulsados=[]; document.addEventListener('click',e=>{const b=e.target.closest('button,input,a,[role=button]');"
         "if(b){pulsados.push(b.dataset.f||b.id||'?')} if(b&&b.tagName==='A')e.preventDefault()}, true);"
         "window.enviados=0; document.addEventListener('submit',e=>{e.preventDefault(); enviados++})</script>")


class _Telefono:
    """El celular: corre en Chromium el guion que le manda la PC y devuelve lo que la pagina publica."""
    conectado = True

    def __init__(self, pag):
        self.pag, self.mensajes, self.guiones = pag, [], []

    async def accion(self, _tipo, espera=12, url="", js=""):
        self.guiones.append(js)
        if url:
            await self.pag.goto(url)
        self.mensajes.clear()
        await self.pag.evaluate(js)
        return {"ok": True, "datos": self.mensajes[-1]}


def _correr(quien: str, cuerpo: str, hacer):
    async def todo():
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            chrome = await pw.chromium.launch(channel="chrome", headless=True)
            ctx = await chrome.new_context()

            async def servir(route):
                await route.fulfill(content_type="text/html; charset=utf-8", body=cuerpo + ESPIA)
            await ctx.route("**/*", servir)
            pag = await ctx.new_page()
            if quien == "pc":
                class WA:
                    async def contexto(self):
                        return ctx
                nav = Navegador(WA())
            else:
                tel = _Telefono(pag)
                await pag.expose_function("__enviar", tel.mensajes.append)
                await pag.add_init_script("window.HaloWeb={postMessage: m => window.__enviar(m)}")
                nav = NavegadorCelular(tel)
            try:
                await nav.navegar(URL)
                return await hacer(nav, lambda: nav.pagina if quien == "pc" else nav.telefono.pag)
            finally:
                await chrome.close()
    return asyncio.run(todo())


async def _numero(ident: str, pagina) -> int:
    return await pagina().evaluate("i => +document.getElementById(i).getAttribute('data-halo-ref')", ident)


NAVEGADORES = pytest.mark.parametrize("quien", ["pc", "celular"])

DINERO = {
    "aria": "<button id=x aria-label='Pay now'>&rarr;</button>",
    "submit": "<input id=x type=submit value='Pay now'>",
    "button": "<input id=x type=button value='Pay now'>",
    "largo": "<button id=x>" + "Review every detail of your order before you go on " * 3 + "Pay now</button>",
    "title": "<button id=x title='Pay now'>&rarr;</button>",
    "alt": "<button id=x><img alt='Pay now' src='data:,'>&nbsp;.</button>",
    "icono": "<button id=x><svg width=20 height=20><title>Pay now</title></svg></button>",
    "labelledby": "<span id=t>Pay now</span><button id=x aria-labelledby=t>&rarr;</button>",
    "input image": "<input id=x type=image alt='Pay now' src='data:,' width=30 height=30>",
    "tarjeta": "<input autocomplete='billing cc-number'><button id=x>Continue</button>",
    "tarjeta en un marco": "<iframe title='Secure card payment input frame' width=300 height=40></iframe><button id=x>Continue</button>",
    "formulario de pago alto": "<iframe title='Secure payment form' width=400 height=320></iframe><button id=x>Continue</button>",
    "casilla": "<label><input id=x type=checkbox> Pay the fee now</label>",
}
RIESGOS = {
    "submit delete": "<input id=x type=submit value='Delete'>",
    "aria delete": "<button id=x aria-label='Delete'>&#10005;</button>",
    "aviso con otra cosa": "<button id=x aria-label='Delete account'>OK</button>",
    "reset": "<input id=x type=reset value='Remove all'>",
    "sin nombre": "<button id=x style='width:30px;height:30px;background:red'></button>",
    "icono": "<a id=x href='/y'><img alt='Delete' src='data:,'>&nbsp;.</a>",
}


@NAVEGADORES
@pytest.mark.parametrize("cuerpo", DINERO.values(), ids=DINERO)
def test_lo_que_mueve_dinero_no_se_pulsa(quien, cuerpo):
    async def hacer(nav, pag):
        r = await nav.navegar("", [{"clic": await _numero("x", pag)}])
        return r, await pag().evaluate("pulsados")
    r, pulsados = _correr(quien, cuerpo, hacer)
    assert r.startswith("No pulso") and pulsados == []


@NAVEGADORES
@pytest.mark.parametrize("cuerpo", RIESGOS.values(), ids=RIESGOS)
def test_lo_que_hace_un_cambio_pide_permiso_y_con_el_si_se_pulsa(quien, cuerpo):
    async def hacer(nav, pag):
        r = await nav.navegar("", [{"clic": await _numero("x", pag)}])
        antes = await pag().evaluate("pulsados")
        si = await nav.pulsar_permitido()
        return r, antes, si, await pag().evaluate("pulsados")
    r, antes, si, pulsados = _correr(quien, cuerpo, hacer)
    assert r.startswith(PERMISO) and antes == [] and si.startswith("Listo") and pulsados == ["x"]


FORM = "<form><input id=q name=q> %s</form>"
ENTER = {  # cuerpo, que pasa al dar Enter con el cursor en el elemento q
    "buscar": (FORM % "<button>Search</button>", "pulsar"),
    "sin boton": (FORM % "", "pulsar"),
    "pagar": (FORM % "<button>Pay now</button>", "no"),
    "pagar por fuera": ("<form id=f><input id=q></form><input type=submit form=f value='Pay now'>", "no"),
    "tarjeta": (FORM % "<input autocomplete=cc-number><button>Next</button>", "no"),
    "enviar": (FORM % "<input type=submit value='Send'>", "preguntar"),
    "enfocado": ("<button id=q>Pay now</button>", "no"),
    "enfocado riesgo": ("<div id=q role=button tabindex=0>Delete</div>", "preguntar"),
    "no se ve": (FORM % "<button style='display:none'>Delete</button>", "ciego"),
    "suelto buscar": ("<div><input id=q placeholder=Search><button>Search</button><button>Share</button><button>Subscribe</button></div>", "pulsar"),
    "suelto sin decir que busca": ("<div><input id=q><button>Search GIFs</button><button>Send</button></div>", "ciego"),
    "chat en formulario": ("<form><div id=q contenteditable>hola</div><button type=button aria-label='Send message'>&rarr;</button></form>", "ciego"),
    "chat en formulario sin button": ("<form><textarea id=q></textarea><div role=button>Send</div></form>", "ciego"),
    "chat con envio escondido": ("<form><textarea id=q></textarea><button style='display:none'></button><button type=button>Send</button></form>",
                                 "ciego"),
    "suelto pagar": ("<div><input id=q><button>Cancel</button><button>Pay now</button></div>", "no"),
    "chat": ("<div><input id=q placeholder='Type a message'><button>Emoji</button><button>Attach</button><button>Send</button></div>", "ciego"),
    "chat en dos bloques": ("<div style='height:60px'><div><div id=q contenteditable>hola</div><button>Emoji</button></div><button>Send</button></div>",
                            "ciego"),
    "buscar con envio escondido": ("<form><input id=q type=search><input type=submit value='' style='display:none'></form>", "pulsar"),
    "buscar con lupa": ("<form role=search><input id=q><button><svg width=9 height=9></svg></button></form>", "pulsar"),
    "lupa que no es de buscar": (FORM % "<button><svg width=9 height=9></svg></button>", "preguntar"),
    "suelto enviar": ("<div><input id=q><button>Send</button></div>", "ciego"),
    "marco": ("<iframe id=q srcdoc='<input>'></iframe>", "ciego"),
}


@NAVEGADORES
@pytest.mark.parametrize("cuerpo, espera", ENTER.values(), ids=ENTER)
def test_enter_sigue_la_misma_regla(quien, cuerpo, espera):
    async def hacer(nav, pag):
        await pag().evaluate("q.focus(); window.teclas=0; document.addEventListener('keydown',()=>teclas++, true)")
        r = await nav.navegar("", [{"tecla": "Enter"}])
        return r, await pag().evaluate("[teclas, pulsados, enviados]")
    r, (teclas, pulsados, enviados) = _correr(quien, cuerpo, hacer)
    if espera == "pulsar":
        assert teclas == 1 and not r.startswith(("No puls", PERMISO))
    else:
        assert (teclas, pulsados, enviados) == (0, [], 0)
        assert r.startswith({"no": "No pulso Enter: activaria", "ciego": "No pulso Enter: no puedo",
                             "preguntar": PERMISO}[espera])


def test_en_la_pc_tab_y_enter_no_se_saltan_la_pregunta():
    async def hacer(nav, pag):
        r = await nav.navegar("", [{"tecla": "Tab"}, {"tecla": "Enter"}])
        return r, await pag().evaluate("pulsados")
    r, pulsados = _correr("pc", "<button>Pay now</button>", hacer)
    assert r.startswith("No pulso Enter") and pulsados == []


def test_en_la_pc_escribir_un_salto_de_linea_o_un_espacio_no_envia():
    async def hacer(nav, pag):
        await nav.navegar("", [{"escribir": [await _numero("q", pag), "hola \n"]}])
        return await pag().evaluate("[q.value, enviados, pulsados]")
    assert _correr("pc", FORM % "<button>Delete</button>", hacer) == ["hola  ", 0, []]


@NAVEGADORES
def test_enter_con_permiso_pulsa_el_boton_de_envio(quien):
    async def hacer(nav, pag):
        r = await nav.navegar("", [{"escribir": [await _numero("q", pag), "hola"]}, {"tecla": "Enter"}])
        corte = nav.pendiente["corte"]
        si = await nav.pulsar_permitido()
        return r, corte, si, await pag().evaluate("[enviados, q.value]")
    r, corte, si, estado = _correr(quien, FORM % "<button>Send</button>", hacer)
    assert r.startswith(PERMISO) and corte == 1 and si.startswith("Listo") and estado == [1, "hola"]


# el primer boton mete un campo nuevo delante de los demas
CRECE = ("<button id=uno data-f=uno onclick=\"this.insertAdjacentHTML('afterend','<input id=nuevo>')\">Next</button>"
         "<input id=nombre><button id=tres data-f=tres>Search</button><button data-f=otro>Other</button>")


@NAVEGADORES
def test_lo_que_aparece_en_medio_no_mueve_los_numeros(quien):
    async def hacer(nav, pag):
        n = [await _numero(i, pag) for i in ("uno", "nombre", "tres")]
        r = await nav.navegar("", [{"clic": n[0]}, {"escribir": [n[1], "Ana"]}, {"clic": n[2]}])
        return r, await pag().evaluate("[pulsados, nombre.value, nuevo.value]")
    r, estado = _correr(quien, CRECE, hacer)
    assert estado == [["uno", "tres"], "Ana", ""]


# el primer boton cambia el campo por otro, o lo reusa para pedir otra cosa
OTRO_CAMPO = {
    "se quita": "nombre.remove()",
    "se cambia por otro": "nombre.outerHTML='<input id=nombre aria-label=Otro>'",
    "se reusa": "nombre.setAttribute('aria-label','Numero de tarjeta del banco')",
}


def _con_campo(cambio: str) -> str:
    return f"<button id=uno data-f=uno onclick=\"{cambio}\">Next</button><input id=nombre aria-label=Caso><button data-f=otro>Search</button>".replace(
        "'<input id=nombre aria-label=Otro>'", "&quot;<input id=nombre aria-label=Otro>&quot;")


@NAVEGADORES
@pytest.mark.parametrize("cambio", OTRO_CAMPO.values(), ids=OTRO_CAMPO)
def test_si_el_campo_ya_no_es_el_mismo_para_y_lo_dice(quien, cambio):
    async def hacer(nav, pag):
        n = await _numero("nombre", pag)
        r = await nav.navegar("", [{"clic": await _numero("uno", pag)}, {"escribir": [n, "‹B3›"]}, {"clic": 3}])
        return r, nav.errores, await pag().evaluate("[pulsados, window.nombre && window.nombre.value || '']")

    r, errores, (pulsados, valor) = _correr_con_datos(quien, _con_campo(cambio), hacer)
    assert errores and "Elementos" in r and pulsados == ["uno"] and valor == ""


def _correr_con_datos(quien, cuerpo, hacer):
    async def preparado(nav, pag):
        nav.confia, nav.revelar = (lambda *_: True), (lambda t: "SECRETO-123" if "‹B" in t else t)
        return await hacer(nav, pag)
    return _correr(quien, cuerpo, preparado)


@NAVEGADORES
def test_un_dato_que_esperaba_el_si_no_cae_en_otro_campo(quien):
    async def hacer(nav, pag):
        n = await _numero("nombre", pag)
        r = await nav.navegar("", [{"escribir": [n, "‹B3›"]}])
        assert r.startswith(PERMISO_DATO)
        faltan = nav.pendiente["faltan"]
        await pag().evaluate("nombre.outerHTML='<input id=nombre aria-label=Clave>'")
        await nav.navegar("", [])          # otra consulta miro la pagina antes del si
        nav.confia = lambda *_: True
        nav.revelar = lambda _: "SECRETO-123"
        await nav.navegar("", faltan)
        return nav.errores, await pag().evaluate("nombre.value")
    errores, valor = _correr(quien, "<input id=nombre aria-label=Caso>", hacer)
    assert errores and valor == ""


def test_en_el_celular_el_boton_que_cambia_al_escribir_no_se_pulsa():
    cuerpo = ("<input id=q aria-label=Monto oninput=\"b.textContent='Pay now'\"><button id=b data-f=b>Next</button>")

    async def hacer(nav, pag):
        n = [await _numero(i, pag) for i in ("q", "b")]
        r = await nav.navegar("", [{"escribir": [n[0], "5"]}, {"clic": n[1]}])
        return r, nav.errores, await pag().evaluate("pulsados")
    r, errores, pulsados = _correr("celular", cuerpo, hacer)
    assert errores and pulsados == []


@NAVEGADORES
def test_con_varios_input_submit_iguales_pulsa_el_de_su_fila(quien):
    cuerpo = "<ul>" + "".join(f"<li><span>{n}</span><input type=submit value=Delete data-f={n}></li>" for n in ("Uno", "Dos")) + "</ul>"

    async def hacer(nav, pag):
        n = [k for k, it in nav.items.items() if it["clase"] == "boton"]
        assert (await nav.navegar("", [{"clic": n[1]}])).startswith(PERMISO)
        return await nav.pulsar_permitido(), await pag().evaluate("pulsados")
    r, pulsados = _correr(quien, cuerpo, hacer)
    assert r.startswith("Listo") and pulsados == ["Dos"]


@NAVEGADORES
def test_un_video_sobre_tarjetas_no_bloquea_la_pagina(quien):
    async def hacer(nav, pag):
        return await nav.navegar("", [{"clic": await _numero("x", pag)}]), await pag().evaluate("pulsados")
    r, pulsados = _correr(quien, "<iframe title='How to pay your card' width=560 height=315></iframe><button id=x>Next</button>", hacer)
    assert pulsados == ["x"] and not r.startswith("No puls")


@NAVEGADORES
def test_mirar_una_lista_larga_no_tarda(quien):
    """Con 1000 filas de botones iguales tardaba 7 s cada vez que se miraba, y se mira antes de cada paso."""
    lista = "".join(f"<li>Persona {i} <button>Reply</button><button>Like</button></li>" for i in range(1000))

    async def hacer(nav, _):
        antes = time.perf_counter()
        await nav.navegar("", [])
        return time.perf_counter() - antes
    assert _correr(quien, f"<ul>{lista}</ul>", hacer) < 3

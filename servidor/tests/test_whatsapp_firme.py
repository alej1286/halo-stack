"""WhatsApp y Discord no se quedan muertos ni ocupados, y nunca abren el chat de otra persona."""
import asyncio
import sys
import types

import pytest

from cerebro import whatsapp as W
from cerebro.config import Config
from cerebro.discord_web import DiscordWeb


class _Pagina:
    def __init__(self, ctx):
        self.ctx, self.cerrada, self.fue = ctx, False, 0

    def is_closed(self):
        return self.cerrada

    def on(self, *_):
        pass

    async def close(self):
        self.cerrada = True

    async def evaluate(self, js, *_):
        return "Chrome/140.0" if js == "navigator.userAgent" else []

    async def wait_for_selector(self, *_, **__):
        pass

    async def goto(self, *_, **__):
        if not self.ctx.internet["hay"]:
            raise RuntimeError("net::ERR_INTERNET_DISCONNECTED")
        self.fue += 1


class _Contexto:
    def __init__(self, internet):
        self.internet, self.pages, self.cerrado = internet, [], False

    async def new_page(self):
        self.pages.append(_Pagina(self))
        return self.pages[-1]

    async def close(self):
        self.cerrado = True

    async def add_init_script(self, _):
        pass


@pytest.fixture
def falso(tmp_path, monkeypatch):
    """Un navegador de mentira: internet se prende y se apaga."""
    internet, abiertos, parados = {"hay": True}, [], []

    class Chromium:
        async def launch_persistent_context(self, *_, **k):
            abiertos.append(_Contexto(internet))
            abiertos[-1].visible = not k["headless"]
            return abiertos[-1]

    class PW:
        chromium = Chromium()

        async def start(self):
            return self

        async def stop(self):
            parados.append(1)
    modulo = types.ModuleType("playwright.async_api")
    modulo.async_playwright, modulo.Error = PW, type("Error", (Exception,), {})
    monkeypatch.setitem(sys.modules, "playwright.async_api", modulo)
    wa = W.WhatsApp(Config(tmp_path / "config.toml"))

    async def nada(_):
        pass
    monkeypatch.setattr(wa, "_cerrar_avisos", nada)
    return types.SimpleNamespace(wa=wa, internet=internet, abiertos=abiertos, parados=parados)


def test_sin_internet_al_arrancar_el_siguiente_intento_carga(falso):
    async def todo():
        falso.internet["hay"] = False
        with pytest.raises(RuntimeError):
            await falso.wa.iniciar()
        assert falso.wa.pagina is None and all(c.cerrado for c in falso.abiertos) and falso.parados == [1]
        falso.internet["hay"] = True
        await falso.wa.iniciar()
        assert falso.wa.pagina.fue == 1
    asyncio.run(todo())


def test_discord_sin_internet_tambien_vuelve(falso):
    async def todo():
        await falso.wa.iniciar()
        dc = DiscordWeb(falso.wa.cfg, falso.wa)
        falso.internet["hay"] = False
        with pytest.raises(RuntimeError):
            await dc.iniciar()
        assert dc.pagina is None
        falso.internet["hay"] = True
        await dc.iniciar()
        assert dc.pagina.fue == 1
    asyncio.run(todo())


def test_si_el_navegador_se_cerro_leer_lo_abre_y_no_se_traba(falso):
    async def todo():
        await falso.wa.iniciar()
        falso.wa.pagina.cerrada = True
        assert await asyncio.wait_for(falso.wa.chats(), 5) == []
        assert not falso.wa.pagina.cerrada
    asyncio.run(todo())


def test_la_ventana_para_iniciar_sesion_sale_aunque_haya_una_lectura_esperando(falso):
    async def todo():
        wa = falso.wa
        await wa.iniciar()
        await wa._lock.acquire()  # hay una lectura en marcha y otra esperando su turno
        espera = asyncio.create_task(wa.chats())
        await asyncio.sleep(0)
        reabre = asyncio.create_task(wa.reabrir(visible=True))
        await asyncio.sleep(0)
        despues = asyncio.create_task(wa.chats())
        await asyncio.sleep(0)
        wa._lock.release()
        await asyncio.gather(espera, reabre, despues)
        assert wa._ctx.visible and falso.abiertos[-1] is wa._ctx
    asyncio.run(todo())


def test_elegir_chat():
    lista = ["Mariana Ejemplo", "Ana", "Taller de Luis"]
    assert W.elegir_chat(lista, "ana") == 1
    assert W.elegir_chat(["Mariana Ejemplo", "Ana Ejemplo"], "Ana") == 1
    assert W.elegir_chat(["Alejandra Ejemplo"], "ale") == 0
    assert W.elegir_chat(["Mariana Ejemplo"], "Ana") is None
    assert W.elegir_chat(["Ana Uno", "Ana Uno"], "Ana") == 0  # el mismo nombre dos veces no es una duda
    with pytest.raises(W.ErrorWhatsApp, match="Ana Uno, Ana Dos"):
        W.elegir_chat(["Ana Uno", "Ana Dos"], "Ana")


PAGINA = """<body><div id=side><input type=text><button id=g>Groups 1</button><button id=a>All</button></div><div id=pane-side></div>
<div id=main></div><script>
const chats=["Mariana Ejemplo","Taller"], ocultos=["Ana Ejemplo"]; window.abiertos=[];
const pintar=l=>{document.getElementById('pane-side').innerHTML=l.map(n=>`<div role=listitem><span title="${n}">${n}</span><span title="Ana: hola">Ana: hola</span></div>`).join('');
 document.querySelectorAll('[role=listitem]').forEach((f,i)=>f.onclick=()=>window.abiertos.push(l[i]));};
pintar(chats); g.onclick=()=>pintar(["Taller"]); a.onclick=()=>pintar(chats);
document.querySelector('input').oninput=e=>pintar([...chats,...ocultos].filter(n=>n.toLowerCase().includes(e.target.value.toLowerCase())));
</script></body>"""


async def _con_chrome(tmp_path, hacer):
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        nav = await pw.chromium.launch(channel="chrome", headless=True)
        try:
            wa = W.WhatsApp(Config(tmp_path / "config.toml"))
            wa.pagina = await nav.new_page()
            await wa.pagina.set_content(PAGINA)
            return await hacer(wa, wa.pagina)
        finally:
            await nav.close()


def test_pedir_ana_no_abre_mariana(tmp_path):
    async def hacer(wa, p):
        await wa._abrir_chat(p, "Ana")
        return await p.evaluate("window.abiertos")
    assert asyncio.run(_con_chrome(tmp_path, hacer)) == ["Ana Ejemplo"]


def test_la_lista_no_se_queda_en_grupos_si_se_acaba_el_tiempo(tmp_path):
    async def hacer(wa, p):
        real, veces = wa._filtro, []

        async def lento(pagina, nombre):
            veces.append(nombre)
            r = await real(pagina, nombre)
            if nombre.startswith("Groups"):
                await asyncio.sleep(30)
            return r
        wa._filtro = lento
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(wa.chats_de_grupos(), 2)
        assert veces == ["Groups|Grupos", "All|Todos"]
        return [c["nombre"] for c in await wa.chats()]
    assert asyncio.run(_con_chrome(tmp_path, hacer)) == ["Mariana Ejemplo", "Taller"]


def test_una_pregunta_entra_entre_nota_y_nota(falso):
    """Leer un grupo con muchas notas de voz no deja esperando a "¿que me escribio Ana?"."""
    async def todo():
        wa, abiertos, oidas = falso.wa, [], []
        await wa.iniciar()
        mensajes = [{"tipo": "nota de voz", "id": f"n{i}", "i": i, "texto": ""} for i in range(6)]

        async def evaluar(js, *_):
            return {"mensajes": mensajes, "divisor": True, "n_divisor": 6} if js == W.JS_NO_LEIDOS else [{"texto": "hola"}]

        async def abrir(_, chat):
            abiertos.append(chat)
            wa._abierto = chat

        async def escuchar(_p, ident, *__):
            assert wa._abierto == "Grupo"  # nunca se oye la nota de otro chat
            await asyncio.sleep(.1)
            oidas.append(int(ident[1:]))
            return b""

        async def transcribir(_):
            return "x"

        async def esperar(_):
            pass
        wa.pagina.evaluate, wa.pagina.wait_for_timeout = evaluar, esperar
        wa._abrir_chat, wa._escuchar = abrir, escuchar
        fondo = asyncio.create_task(wa.no_leidos("Grupo", transcribir))
        await asyncio.sleep(.05)
        await wa.leer("Ana")
        assert len(oidas) < 3
        await fondo
        assert oidas == list(range(6)) and abiertos == ["Grupo", "Ana", "Grupo"] and all(m["texto"] == "x" for m in mensajes)
    asyncio.run(todo())


def test_discord_colgado_no_espera_para_siempre(falso, monkeypatch):
    monkeypatch.setattr("cerebro.discord_web.ESPERA_API", .1)
    dc = DiscordWeb(falso.wa.cfg, falso.wa)
    dc._cab = {"authorization": "x"}

    class P:
        async def evaluate(self, *_):
            await asyncio.sleep(60)
    assert asyncio.run(asyncio.wait_for(dc._api(P(), "/users/@me"), 5)) is None

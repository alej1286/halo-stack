import asyncio

from cerebro import navegador as nav


class _Ctx:
    def __init__(self, galletas):
        self.galletas = galletas

    async def cookies(self, urls):
        return self.galletas

    async def new_page(self):
        raise AssertionError("no deberia abrir una pagina")


class _WA:
    def __init__(self, galletas):
        self.ctx = _Ctx(galletas)

    async def contexto(self):
        return self.ctx


def test_sesion_de_google_y_keep_sin_sesion():
    n = nav.Navegador(_WA([{"name": "NID"}]))
    assert asyncio.run(n.google_conectado()) is False
    assert "Navegador de Halo" in asyncio.run(n.keep_buscar("lista"))  # sin sesion: le pide al usuario que entre
    assert asyncio.run(nav.Navegador(_WA([{"name": "__Secure-3PSID"}])).google_conectado()) is True


def test_no_abre_la_red_de_la_casa():
    n = nav.Navegador(_WA([]), privada=lambda host: host in ("127.0.0.1", "192.168.1.5"))
    assert "red de la casa" in asyncio.run(n._permitida("http://192.168.1.5/admin"))
    assert "http" in asyncio.run(n._permitida("file:///C:/secreto.txt"))
    assert asyncio.run(n._permitida("https://acis.eoir.justice.gov/en/")) is None


def test_desafio_visible_y_dinero():
    assert nav.DESAFIO.search("Please verify you are human")
    assert not nav.DESAFIO.search("hCaptcha Privacy Policy hCaptcha Terms of Service")  # el pie no es un desafio
    for t in ("Pay now", "Buy", "Checkout", "Transfer money", "Donate"):
        assert nav.DINERO.search(t), t
    assert not nav.DINERO.search("I ACCEPT") and nav.RIESGO.search("I ACCEPT")  # se pide permiso, no se niega


def test_botones_que_hacen_cambios():
    for t in ("Pay now", "Enviar", "Place order", "Delete", "Confirmar", "Firmar", "Transfer money"):
        assert nav.RIESGO.search(t), t
    for t in ("Search", "Buscar", "Check status", "Submit", "Next", "Siguiente", "Consultar"):
        assert not nav.RIESGO.search(t), t
    assert nav.CAPTCHA.search("https://www.google.com/recaptcha/api2/anchor")


def test_herramientas_solo_si_hay_navegador(tmp_path):
    from cerebro.config import Config
    from cerebro.google_cuenta import CuentaGoogle
    from cerebro.herramientas import Herramientas
    cfg = Config(tmp_path / "config.toml")
    h = Herramientas(cfg, CuentaGoogle(tmp_path / "halo"))
    assert "navegar_web" not in {e["function"]["name"] for e in h.esquemas()}
    h.navegador = nav.Navegador(_WA([]))
    nombres = {e["function"]["name"] for e in h.esquemas()}
    assert {"navegar_web", "keep_buscar"} <= nombres and "navegar_web" in h.FUENTES
    h.telefono = type("Tel", (), {"conectado": True})()  # con el celular conectado tambien esta el navegar de Waze
    todos = [e["function"]["name"] for e in h.esquemas()]
    assert "navegar" in todos
    assert len(todos) == len(set(todos))  # ningun nombre repetido (el "navegar" de Waze es otra herramienta)

    class Falso:
        async def navegar(self, url="", acciones=None):
            return f"abri {url}"
    h.navegador = Falso()
    assert asyncio.run(h.ejecutar("navegar_web", {"url": "https://ejemplo.gov/"})) == "abri https://ejemplo.gov/"


def test_pide_permiso_y_con_si_pulsa(tmp_path):
    from cerebro.config import Config
    from cerebro.google_cuenta import CuentaGoogle
    from cerebro.herramientas import Herramientas

    class Falso:
        pendiente = None
        pulsado = False

        async def navegar(self, url="", acciones=None):
            self.pendiente = {"url": "https://portal.ejemplo.gov/x", "ref": 3, "texto": "I ACCEPT"}
            return nav.PERMISO + "I ACCEPT"

        async def pulsar_permitido(self):
            self.pulsado = True
            return "Listo, pulse «I ACCEPT»."
    cfg = Config(tmp_path / "config.toml")
    h = Herramientas(cfg, CuentaGoogle(tmp_path / "halo"))
    h.navegador = Falso()
    r = asyncio.run(h.ejecutar("navegar_web", {"acciones": [{"clic": 3}]}))
    assert "TODAVIA NO SE HIZO" in r and "Pulso «I ACCEPT» en portal.ejemplo.gov" in r and not h.navegador.pulsado
    assert asyncio.run(h.confirmar("sí")) == "Listo, pulse «I ACCEPT»." and h.navegador.pulsado

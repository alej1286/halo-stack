"""Abre la web de Halo en un navegador oculto y pasa por cada pantalla, como lo harias tu, para saber si alguna se rompe.

La web es el mismo codigo que la app del telefono. Aqui se recorre la version de verdad, ya compilada, con los datos que haya:
los del usuario en su PC (chequeo.py) y unos inventados al compilar en GitHub (tools/probar_pantallas.py).

Solo mira: todo lo que no sea leer se contesta aqui mismo y nunca llega al cerebro, asi abrir una pantalla no marca nada como
visto ni cambia un ajuste. El resultado no lleva lo que decian las pantallas, solo cual fallo y por que.
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

ESPERA_ABRIR = 60_000  # la primera carga, con la PC ocupada
ESPERA_PANTALLA = 25.0  # Ajustes vuelve a leer parte de lo suyo cada 20 s: con menos, daba por rota una pantalla sana


class SinNavegador(RuntimeError):
    """En esta PC no se pudo abrir un navegador: no dice nada de las pantallas."""


class NoAbre(RuntimeError):
    """La app ni siquiera arranca."""


@dataclass(frozen=True)
class Pantalla:
    nombre: str
    toques: tuple[str, ...]  # lo que se toca, en orden, desde la pestaña
    debe: str                # lo que tiene que leerse al abrirla
    clase: str = ""          # la pantalla en app/lib/pantallas (test_pantallas.py comprueba que no falte ninguna)
    atras: int = 1           # cuantas veces volver
    dentro: str = ""         # la seccion de Ajustes que hay que tener abierta


def _ajuste(nombre: str, debe: str) -> Pantalla:
    return Pantalla(nombre, (nombre,), debe, atras=0)


def _mas(nombre: str, debe: str, clase: str) -> Pantalla:
    return Pantalla(nombre, ("Más", nombre), debe, clase)


# Las secciones de Ajustes van de abajo hacia arriba: abrir una empuja a las de abajo, que ya se miraron
RECORRIDO: dict[str, tuple[Pantalla, ...]] = {
    "Asistente": (Pantalla("Asistente", (), r"Adjuntar foto", "ChatPantalla", 0),),
    "Memoria": (
        Pantalla("Memoria", (), r"recuerdos? · ocupa", "MemoriaPantalla", 0),
        Pantalla("Por confirmar", ("Por confirmar",), r"no lo pudo confirmar", "PorConfirmarPantalla"),
        Pantalla("Bóveda", ("Bóveda",), r"Agregar un dato[\s\S]*Todos \(", "BovedaPantalla"),
        Pantalla("Copias de seguridad", ("Bóveda", "Copias de seguridad"), r"Última copia", "CopiasPantalla", 2),
        Pantalla("Notas", ("Notas",), r"Halo lee tus notas", "NotasKeepPantalla"),
        Pantalla("Cambios", ("Cambios",), r"Actualizados \d", "BitacoraPantalla"),
        _mas("Plazos y pagos", r"Próximos 90 días", "PlazosPantalla"),
        _mas("Datos que chocan", r"Elige el bueno", "ContradiccionesPantalla"),
        _mas("Fichas", r"Halo completa lo que falta", "FichasPantalla"),
        _mas("Lecciones", r"Repensar cada respuesta", "LeccionesPantalla"),
        _mas("Grafo", r"\d+ de \d+ nodos", "GrafoPantalla"),
        _mas("Fiabilidad", r"Ultima auditoria", "SaludPantalla"),
        _mas("Vectores", r"Cada punto es un recuerdo", "VectoresPantalla"),
        _mas("Espacio", r"Que hay guardado", "EspacioPantalla"),
    ),
    "Ajustes": (
        Pantalla("Ajustes", (), r"Lo principal", "AjustesPantalla", 0),
        _ajuste("Mantenimiento", r"Optimizar memoria ahora"),
        _ajuste("Versión de la web", r"Volver a la versión anterior"),
        _ajuste("Navegador de Halo", r"Aceptar avisos legales"),
        _ajuste("Búsqueda web gratis", r"Tavily da"),
        _ajuste("Más herramientas (Composio)", r"Más apps con tu cuenta"),
        _ajuste("Reloj (Galaxy Watch)", r"Instalar en el reloj"),
        _ajuste("Cuentas de Google", r"Gmail, Calendario y Drive"),
        _ajuste("Voz", r"Velocidad de la voz"),
        Pantalla("Entrenar mi voz", ("Entrenar mi voz",), r"frases", "EntrenarVozPantalla", dentro="Voz"),
        _ajuste("Modelos", r"Automatico \(recomendado\)"),
        _ajuste("Tu PC", r"Conectada"),
        _ajuste("Lentes Halo", r"Ver el emulador de los lentes"),
        Pantalla("Apps de los lentes", ("Apps de los lentes",), r"Subtítulos en inglés", "AppsLentesPantalla", dentro="Lentes Halo"),
    ),
}
# Las que la web no tiene o no puede abrir sin hacer algo: se dicen, no se callan
SIN_RECORRER = {
    "LlamadaPantalla": "empieza una llamada y usa el microfono",
    "LentesVirtualesPantalla": "usa la camara del telefono",
    "EmuladorPantalla": "solo en el telefono",
    "ExplorarComposio": "necesita una clave de Composio",
}

# lo que se lee en la pantalla (las piezas que Flutter describe para los lectores de pantalla)
_JS_TEXTO = """() => [...document.querySelectorAll('flt-semantics')].map(e =>
  (e.getAttribute('aria-label') || (e.querySelector('flt-semantics') ? '' : e.textContent) || '').trim()).filter(Boolean).join('\\n')"""
# la pieza que se toca con ese nombre (o que empieza con el). Lo nuevo sin ver pone su numerito delante: "3 Memoria".
# Un clic de raton caeria en la pieza de encima
_JS_BUSCAR = """(t) => {
  const piezas = [...document.querySelectorAll('flt-semantics[flt-tappable]')].map(e =>
    [e, (e.getAttribute('aria-label') || e.textContent || '').trim().replace(/^\\d+\\+?\\s*\\n\\s*/, '')]);
  const e = (piezas.find(([, x]) => x.split('\\n')[0].trim() === t) || piezas.find(([, x]) => x.startsWith(t)) || [])[0];
  %s
  return !!e;
}"""
_JS_TOCAR, _JS_ESTA = _JS_BUSCAR % "if (e) e.click();", _JS_BUSCAR % ""
# un dato que no llego como la pantalla esperaba: la pantalla abre, pero con el error escrito en medio. Solo al principio de la
# pieza: un recuerdo o un aviso viejo puede hablar de un error sin que haya ninguno
_ROTA = re.compile(r"^(?:\w+: )?(Esta parte no se pudo mostrar|type '[^\n]* is not a subtype|NoSuchMethodError|"
                   r"Null check operator used|RangeError|FormatException|minified:)", re.M)
_CLASE = re.compile(r"\b\w*(?:Error|Exception)\b")


class Recorrido:
    """Una pasada. `pagina` es una pestaña de Playwright en un perfil limpio."""

    def __init__(self, pagina, url: str, espera: float = ESPERA_PANTALLA, detalle: bool = False):
        self.p, self.url, self.espera, self.detalle = pagina, url.rstrip("/"), espera, detalle
        self.ruidos: list[str] = []  # lo que fallo desde la ultima pantalla mirada

    async def preparar(self):
        sitio = urlsplit(self.url).netloc

        async def pedido(route):
            r = route.request
            u = urlsplit(r.url)
            if u.netloc != sitio:
                await route.abort()  # nada sale a internet
            elif r.method in ("GET", "HEAD"):
                await route.continue_()
            else:
                if u.path == "/sistema/fallo-app":
                    self._fallo_de_la_app(r.post_data or "")
                await route.fulfill(status=200, content_type="application/json", body="{}")

        def canal(ws):
            pc = ws.connect_to_server()
            # solo el latido: ni preguntas ni nada que la PC tome como tuyo
            ws.on_message(lambda m: pc.send(m) if isinstance(m, str) and '"ping"' in m else None)

        await self.p.route("**/*", pedido)
        await self.p.route_web_socket(re.compile(r"/ws\b"), canal)
        self.p.on("pageerror", lambda e: self.ruidos.append(f"error de la página: {self._error(str(e))}"))
        self.p.on("response", self._respuesta)

    def _fallo_de_la_app(self, cuerpo: str):
        que = "sin detalle"
        try:
            que = str(json.loads(cuerpo).get("que") or que)
        except (ValueError, AttributeError):
            pass
        self.ruidos.append(f"una parte no se pudo dibujar: {self._error(que)}")

    def _error(self, que: str) -> str:
        """Entero solo con datos inventados: con los tuyos, el mensaje de un error puede citar lo que leia."""
        if self.detalle:
            return " ".join(que.split())[:160]
        m = _CLASE.search(que)
        return m.group(0) if m else "error al dibujar"

    def _respuesta(self, r):
        u = urlsplit(r.url)
        if u.netloc == urlsplit(self.url).netloc and (r.status >= 500 or r.status == 404):
            self.ruidos.append(f"la PC contestó {r.status} a {u.path}")

    async def abrir(self):
        from playwright.async_api import Error
        try:
            await self.p.goto(f"{self.url}/web/", timeout=ESPERA_ABRIR)
            await self.p.wait_for_selector("flt-semantics-placeholder", state="attached", timeout=ESPERA_ABRIR)
        except Error:
            raise NoAbre("la app no llegó a abrir") from None
        await self.p.evaluate("document.querySelector('flt-semantics-placeholder').click()")
        if not await self._hasta(lambda: self._dice(r"PC conectada")):
            raise NoAbre("la app abrió pero no se conectó con la PC")

    async def _dice(self, patron: str) -> bool:
        return bool(re.search(patron, await self.p.evaluate(_JS_TEXTO)))

    async def _hasta(self, cond, espera: float | None = None) -> bool:
        fin = asyncio.get_running_loop().time() + (self.espera if espera is None else espera)
        while True:
            if await cond():
                return True
            if asyncio.get_running_loop().time() > fin:
                return False
            await asyncio.sleep(.15)

    async def _tocar(self, texto: str) -> bool:
        ok = await self._hasta(lambda: self.p.evaluate(_JS_TOCAR, texto))
        await asyncio.sleep(.4)  # que termine la animacion: un toque a mitad se pierde
        return ok

    async def mirar(self, q: Pantalla) -> str:
        """"" si abrio bien; si no, por que."""
        if q.dentro and not await self._hasta(lambda: self.p.evaluate(_JS_ESTA, q.toques[0]), 1):
            await self._tocar(q.dentro)  # se abrio de nuevo la app: la seccion esta cerrada
        for t in q.toques:
            if not await self._tocar(t):
                return f"no apareció «{t}»"
        abrio = await self._hasta(lambda: self._dice(q.debe))
        await asyncio.sleep(.4)  # lo que se dibuja al llegar los datos
        if self.ruidos:
            return self.ruidos[0]
        if not abrio:
            return "se quedó sin mostrar lo suyo"
        if q.clase != "ChatPantalla" and _ROTA.search(await self.p.evaluate(_JS_TEXTO)):  # en el chat todo es texto libre
            return "muestra un error en medio"
        for _ in range(q.atras):
            if not await self._tocar("Back"):
                return "no se puede volver atrás"
        return ""

    async def todo(self, recorrido=None) -> dict:
        await self.preparar()
        await self.abrir()
        vistas, fallos = 0, []
        for pestana, pantallas in (recorrido or RECORRIDO).items():
            await self._tocar(pestana)
            for q in pantallas:
                vistas += 1
                for _ in (1, 2):  # lo que esta roto falla las dos veces; un tropiezo de la PC, no
                    por_que = await self.mirar(q)
                    self.ruidos.clear()
                    if not por_que:
                        break
                    # desde cero: lo que quedo roto o abierto no puede culpar a la siguiente
                    await self.abrir()
                    await self._tocar(pestana)
                    self.ruidos.clear()
                if por_que:
                    fallos.append({"pantalla": q.nombre, "por_que": por_que})
        return {"vistas": vistas, "fallos": fallos}


async def recorrer(url: str, espera: float = ESPERA_PANTALLA, recorrido=None, detalle: bool = False) -> dict:
    """{"vistas": cuantas, "fallos": [{"pantalla", "por_que"}]}. Un navegador propio y limpio: no toca el de WhatsApp."""
    from playwright.async_api import Error, async_playwright
    async with async_playwright() as pw:
        nav = None
        for canal in ("chrome", "msedge", ""):
            try:
                nav = await pw.chromium.launch(headless=True, args=["--disable-gpu", "--mute-audio"],
                                               **({"channel": canal} if canal else {}))
                break
            except Error:  # falta ese navegador: el siguiente
                pass
        if nav is None:
            raise SinNavegador("no pude abrir un navegador")
        try:
            # muy alta: las listas solo dibujan lo que se ve, y asi se dibuja todo
            ctx = await nav.new_context(viewport={"width": 480, "height": 5000}, locale="es-US", service_workers="block")
            return await Recorrido(await ctx.new_page(), url, espera, detalle).todo(recorrido)
        finally:
            await nav.close()

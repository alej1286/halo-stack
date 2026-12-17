"""WhatsApp en la PC: un navegador propio del asistente (oculto) con tu WhatsApp Web vinculado.
(Discord Web usa este mismo navegador, en otra pestana: ver discord_web.py.)

- Usa WhatsApp Web oficial en Chrome, con su propia sesion guardada en ~/HaloStack/whatsapp.
- Lo maneja leyendo la pagina y haciendo clics como una persona; no toca el codigo interno de WhatsApp.
- Por ahora SOLO LEE: lista de chats, mensajes de un chat. Enviar queda apagado.
- Vincular: la pagina http://127.0.0.1:8765/whatsapp muestra el codigo QR para escanear desde
  WhatsApp > Dispositivos vinculados (o un codigo de 8 letras con tu numero).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import unicodedata
from pathlib import Path

log = logging.getLogger("cerebro")
URL = "https://web.whatsapp.com/"

# lee la lista de chats de la pagina (solo lectura del DOM visible)
JS_CHATS = r"""
() => {
  const panel = document.querySelector('#pane-side');
  if (!panel) return null;
  const filas = panel.querySelectorAll('[role="listitem"], [role="row"]');
  const out = [];
  for (const f of filas) {
    const t = f.querySelector('span[title]');
    if (!t) continue;
    const nombre = t.getAttribute('title');
    const spans = [...f.querySelectorAll('span[title]')].map(s => s.getAttribute('title'));
    const vista = spans.length > 1 ? spans[spans.length - 1] : '';
    let sinLeer = 0;
    for (const s of f.querySelectorAll('span[aria-label]')) {
      const m = (s.getAttribute('aria-label') || '').match(/(\d+)\s+unread/i);
      if (m) sinLeer = parseInt(m[1]);
    }
    const hora = [...f.querySelectorAll('div, span')].map(e => e.childElementCount === 0 ? e.textContent.trim() : '')
      .find(x => /^(\d{1,2}:\d{2}\s?(AM|PM)?|Yesterday|Today|[A-Z][a-z]+day|\d{1,2}\/\d{1,2}\/\d{2,4})$/.test(x)) || '';
    out.push({nombre, vista: vista === nombre ? '' : vista, sin_leer: sinLeer, hora});
  }
  return out;
}
"""

# lee los mensajes del chat abierto
JS_MENSAJES = r"""
(n) => {
  const main = document.querySelector('#main');
  if (!main) return null;
  const titulo = (main.querySelector('header span[title]') || main.querySelector('header span[dir="auto"]'));
  const out = [];
  const filas = main.querySelectorAll('[role="row"]');
  for (const f of filas) {
    const pre = f.querySelector('[data-pre-plain-text]');
    const salida = !!f.querySelector('.message-out');
    let quien = '', cuando = '';
    if (pre) {
      const m = pre.getAttribute('data-pre-plain-text').match(/^\[([^\]]+)\]\s*(.*?):\s*$/);
      if (m) { cuando = m[1]; quien = m[2]; }
    }
    const texto = [...f.querySelectorAll('span.selectable-text')].map(s => s.innerText).join('\n').trim();
    const voz = !!f.querySelector('[data-icon*="audio-play"], [data-icon*="ptt"], button[aria-label*="voice message" i]');
    const imagen = !!f.querySelector('img[src^="blob:"]');
    const doc = f.querySelector('[data-icon*="document"], [title^="Download"]');
    let tipo = texto ? 'texto' : (voz ? 'nota de voz' : (imagen ? 'imagen' : (doc ? 'documento' : '')));
    if (!tipo) continue;
    out.push({de: salida ? 'Tu' : (quien || 'Ellos'), cuando, texto, tipo});
  }
  return {chat: titulo ? (titulo.getAttribute('title') || titulo.innerText) : '', mensajes: out.slice(-n)};
}
"""


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c)).strip()


class ErrorWhatsApp(Exception):
    pass


async def _clic(elemento):
    """Clic rapido: si una capa de WhatsApp tapa la fila (pasa a veces), se fuerza en vez de esperar 30 s."""
    try:
        await elemento.click(timeout=4000)
    except Exception:
        await elemento.click(force=True, timeout=4000)


class WhatsApp:
    def __init__(self, cfg):
        self.cfg = cfg
        self.carpeta = Path(cfg.carpeta) / "whatsapp"
        self._pw = None
        self._ctx = None
        self.pagina = None
        self._lock = asyncio.Lock()
        self._iniciando: asyncio.Task | None = None
        self.ultimo_error = ""

    @property
    def conf(self) -> dict:
        c = {"activo": False, "enviar": False, "motor": "chrome", "identidad": "opera"}
        c.update(self.cfg.datos.get("whatsapp", {}) or {})
        return c

    # ------------------------------------------------------------------ navegador
    async def iniciar(self):
        """Abre el navegador propio (oculto) con la sesion guardada."""
        if self.pagina is not None and not self.pagina.is_closed():
            return
        async with self._lock:
            if self.pagina is not None and not self.pagina.is_closed():
                return
            try:
                from playwright.async_api import async_playwright
            except ImportError as e:
                raise ErrorWhatsApp("falta instalar Playwright en la PC (se instala con actualizar)") from e
            self.carpeta.mkdir(parents=True, exist_ok=True)
            self._pw = await async_playwright().start()
            # navegador propio del asistente (oculto, con su propio perfil, separado de tu Chrome).
            # Se presenta como "Opera": en WhatsApp > Dispositivos vinculados lo distingues de tu Edge y tu Chrome.
            canal = str(self.conf.get("motor", "chrome"))  # "motor": el ajuste viejo "navegador" ya no se usa
            opciones = dict(
                headless=True, locale="en-US", viewport={"width": 1280, "height": 900},
                args=["--lang=en-US", "--disable-blink-features=AutomationControlled",
                      "--disable-gpu"],  # oculto: no necesita la GPU (la memoria de video queda para los modelos)
                ignore_default_args=["--enable-automation"])
            self._ctx = None
            for c in dict.fromkeys([canal, "chrome", ""]):  # el elegido y, si falta, otro
                perfil = str(self.carpeta / f"perfil-{c or 'chromium'}")
                extra = {"channel": c} if c else {}
                try:
                    ctx = await self._pw.chromium.launch_persistent_context(perfil, **extra, **opciones)
                except Exception as e:
                    log.warning("[whatsapp] navegador %s no disponible: %s", c or "chromium", e)
                    continue
                # su version real (asi WhatsApp nunca pide "actualiza tu navegador")
                pag = ctx.pages[0] if ctx.pages else await ctx.new_page()
                ua = (await pag.evaluate("navigator.userAgent")).replace("HeadlessChrome", "Chrome")
                await ctx.close()
                m = re.search(r"Chrome/(\d+)\.", ua)
                identidad = str(self.conf.get("identidad", "opera"))
                ua = re.sub(r"\s+(Edg|OPR)/[\d.]+", "", ua)  # una sola identidad, la elegida
                if m:
                    if identidad == "opera":  # Opera = Chromium con "OPR/" (su numero va ~15 detras)
                        ua += f" OPR/{max(int(m.group(1)) - 15, 100)}.0.0.0"
                    elif identidad == "edge":
                        ua += f" Edg/{m.group(1)}.0.0.0"
                self._ctx = await self._pw.chromium.launch_persistent_context(perfil, user_agent=ua, **extra,
                                                                               **opciones)
                self.navegador = c or "chromium"
                break
            if self._ctx is None:
                raise ErrorWhatsApp("no pude abrir ningun navegador para WhatsApp")
            self.pagina = self._ctx.pages[0] if self._ctx.pages else await self._ctx.new_page()
            await self.pagina.goto(URL, wait_until="domcontentloaded", timeout=60000)
            log.info("[whatsapp] navegador listo")

    async def contexto(self):
        """El navegador oculto ya abierto (lo comparte Discord: es una pestana mas del mismo "Opera")."""
        if self._ctx is None or self.pagina is None or self.pagina.is_closed():
            await self.iniciar()
        return self._ctx

    async def apagar(self):
        async with self._lock:
            with contextlib.suppress(Exception):
                if self._ctx:
                    await self._ctx.close()
            with contextlib.suppress(Exception):
                if self._pw:
                    await self._pw.stop()
            self._ctx = self._pw = self.pagina = None

    async def _pagina(self):
        if self.pagina is None or self.pagina.is_closed():
            await self.iniciar()
        return self.pagina

    # ------------------------------------------------------------------ estado y vinculacion
    async def estado(self) -> dict:
        if self.pagina is None or self.pagina.is_closed():
            return {"estado": "apagado", "activo": self.conf["activo"], "error": self.ultimo_error}
        nav = {"navegador": getattr(self, "navegador", "")}
        p = self.pagina
        try:
            if await p.locator("#pane-side").count():
                return {"estado": "vinculado", "activo": True, **nav}
            if await p.locator("canvas").count():
                return {"estado": "esperando_qr", "activo": self.conf["activo"], **nav}
            texto = (await p.locator("body").inner_text(timeout=3000))[:300]
            if re.search(r"Enter code on phone|Enter the code", texto, re.I):
                return {"estado": "esperando_codigo", "activo": self.conf["activo"]}
            return {"estado": "cargando", "detalle": texto[:120]}
        except Exception as e:
            return {"estado": "cargando", "detalle": str(e)[:120]}

    async def qr(self) -> bytes | None:
        p = await self._pagina()
        c = p.locator("canvas").first
        if not await c.count():
            return None
        caja = c.locator("xpath=..")  # el canvas con su marco blanco (asi se escanea mejor)
        return await caja.screenshot(type="png")

    async def codigo_con_numero(self, numero: str) -> str:
        """Vincular sin escanear: WhatsApp da un codigo de 8 letras para escribir en el telefono."""
        p = await self._pagina()
        digitos = re.sub(r"\D", "", numero)
        boton = p.get_by_text(re.compile(r"Log in with phone number|Link with phone number", re.I)).first
        await boton.click(timeout=15000)
        campo = p.locator("input[type='text'], input[aria-label*='phone' i]").first
        await campo.click(timeout=10000)
        await p.keyboard.press("Control+A")
        await p.keyboard.type("+" + digitos, delay=60)
        await p.get_by_role("button", name=re.compile("^Next$", re.I)).click(timeout=10000)
        await p.wait_for_timeout(3500)
        texto = await p.locator("body").inner_text()
        m = re.search(r"\b([A-Z0-9]{4})[\s-]?([A-Z0-9]{4})\b", texto)
        if not m:
            raise ErrorWhatsApp("WhatsApp no mostro el codigo; usa el QR")
        return f"{m.group(1)}-{m.group(2)}"

    async def pantalla(self) -> bytes:
        p = await self._pagina()
        return await p.screenshot(type="jpeg", quality=70)

    # ------------------------------------------------------------------ leer
    async def _cerrar_avisos(self, p):
        """WhatsApp a veces muestra ventanas ("Novedades", "Descarga la app"...): se cierran como lo haria uno."""
        for _ in range(3):
            dialogo = p.locator("[role='dialog'], [data-wds-dialog-overlay='true'], [data-animate-modal-popup='true']")
            if not await dialogo.count():
                return
            boton = p.get_by_role("button", name=re.compile(
                r"^(Continue|OK|Got it|Not now|Close|Done|Skip|Dismiss|Maybe later|Cancel)$", re.I)).last
            try:
                if await boton.count():
                    await boton.click(timeout=3000)
                else:
                    await p.keyboard.press("Escape")
            except Exception:
                await p.keyboard.press("Escape")
            await p.wait_for_timeout(600)

    async def _vinculado(self):
        p = await self._pagina()
        try:
            await p.wait_for_selector("#pane-side", timeout=20000)
        except Exception as e:
            raise ErrorWhatsApp("WhatsApp no esta vinculado en la PC (abre http://127.0.0.1:8765/whatsapp)") from e
        await self._cerrar_avisos(p)
        return p

    async def chats(self, solo_sin_leer: bool = False, cantidad: int = 15) -> list[dict]:
        async with self._lock:
            p = await self._vinculado()
            lista = await p.evaluate(JS_CHATS) or []
        if solo_sin_leer:
            lista = [c for c in lista if c.get("sin_leer")]
        return lista[:cantidad]

    async def leer(self, chat: str, cantidad: int = 20) -> dict:
        async with self._lock:
            p = await self._vinculado()
            try:
                await self._abrir_chat(p, chat)
                await p.wait_for_timeout(1200)
                datos = await p.evaluate(JS_MENSAJES, int(cantidad))
            except ErrorWhatsApp:
                raise
            except Exception as e:
                log.warning("[whatsapp] leer %s: %s", chat, str(e)[:300])
                with contextlib.suppress(Exception):
                    await p.keyboard.press("Escape")
                raise ErrorWhatsApp(f"no pude abrir el chat de {chat}") from e
        if not datos:
            raise ErrorWhatsApp(f"no pude abrir el chat de {chat}")
        return datos

    async def _abrir_chat(self, p, chat: str):
        buscado = plano(chat)
        # 1) si esta en la lista visible, clic en esa fila
        titulos = p.locator("#pane-side span[title]")
        n = await titulos.count()
        for i in range(min(n, 60)):
            t = titulos.nth(i)
            titulo = await t.get_attribute("title") or ""
            if plano(titulo) == buscado or (buscado and buscado in plano(titulo)):
                await _clic(t)
                return
        # 2) si no, el buscador de WhatsApp (escribe como una persona)
        caja = p.locator("#side [contenteditable='true']").first
        await caja.click(timeout=10000)
        await p.keyboard.press("Control+A")
        await p.keyboard.type(chat, delay=70)
        await p.wait_for_timeout(1800)
        res = p.locator("#pane-side span[title]")
        if not await res.count():
            await p.keyboard.press("Escape")
            raise ErrorWhatsApp(f"no encontre el chat '{chat}' en WhatsApp")
        await _clic(res.first)
        await p.keyboard.press("Escape")

    async def diagnostico(self) -> dict:
        """Solo para ajustar el codigo (desde la misma PC): que ve el navegador."""
        p = await self._pagina()
        return {"estado": await self.estado(), "url": p.url,
                "chats": (await p.evaluate(JS_CHATS) or [])[:3],
                "html_lista": await p.evaluate("() => (document.querySelector('#pane-side')||{}).outerHTML?.slice(0, 4000)"),
                "html_chat": await p.evaluate("() => (document.querySelector('#main')||{}).outerHTML?.slice(-6000)")}


def formatear_chats(lista: list[dict]) -> str:
    if not lista:
        return "No hay chats."
    return "\n".join(f"- {c['nombre']}" + (f" ({c['sin_leer']} sin leer)" if c.get("sin_leer") else "")
                     + (f" [{c['hora']}]" if c.get("hora") else "") + (f": {c['vista']}" if c.get("vista") else "")
                     for c in lista)


def formatear_mensajes(d: dict) -> str:
    lineas = [f"Chat de WhatsApp: {d.get('chat', '')}"]
    for m in d.get("mensajes", []):
        cuerpo = m["texto"] if m["texto"] else f"[{m['tipo']}]"
        lineas.append(f"- {m['cuando']} {m['de']}: {cuerpo}")
    return "\n".join(lineas)


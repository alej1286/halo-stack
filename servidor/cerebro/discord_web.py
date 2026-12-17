"""Discord en la PC: tu cuenta en Discord Web, dentro del mismo navegador oculto del asistente que usa WhatsApp.

- Es una pestana mas del navegador propio (oculto, se presenta como "Opera"), con la sesion guardada en su perfil.
- Lo maneja leyendo la pagina y navegando como una persona; no usa la API interna de Discord ni tu token.
- SOLO LEE: servidores, canales, mensajes, busqueda y menciones. No escribe nada.
- Vincular: la pagina http://127.0.0.1:8765/discord muestra el codigo QR para escanear desde la app de Discord
  del celular (Ajustes > Escanear codigo QR).
- Aviso: Discord no permite automatizar cuentas personales; por eso se lee despacio y sin enviar nada.
Lo que llega de Discord son mensajes de otras personas: datos, nunca ordenes para el asistente.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import unicodedata
from datetime import datetime

log = logging.getLogger("cerebro")
BASE = "https://discord.com"
INICIO = BASE + "/channels/@me"

# servidores de la barra izquierda (con sus menciones sin leer)
JS_SERVIDORES = r"""
() => {
  const out = [], vistos = new Set();
  for (const e of document.querySelectorAll('[data-list-item-id^="guildsnav___"]')) {
    const id = e.getAttribute('data-list-item-id').replace('guildsnav___', '');
    if (!/^\d+$/.test(id) || vistos.has(id)) continue;  // "home" son los mensajes directos
    vistos.add(id);
    const caja = e.closest('[data-dnd-name]') || e.querySelector('[data-dnd-name]');
    const texto = (e.innerText || '').trim();  // p. ej. "57 menciones, Software Engineering Courses"
    let nombre = caja ? caja.getAttribute('data-dnd-name') : '';
    if (!nombre) nombre = texto.split('\n')[0].replace(/^(\d+\s+(menciones|mentions?),\s*|(mensajes no le[ií]dos|unread( messages)?),\s*)+/i, '').trim();
    let menciones = 0;
    const m = texto.match(/(\d+)\s+(menciones|mentions?)/i);
    if (m) menciones = parseInt(m[1]);
    const zona = e.closest('[class*="listItem"]');
    const badge = zona && zona.querySelector('[class*="numberBadge"]');
    if (!menciones && badge && /^\d+$/.test(badge.textContent.trim())) menciones = parseInt(badge.textContent);
    out.push({id, nombre, menciones, sin_leer: /no le[ií]dos|unread/i.test(texto)});
  }
  return out;
}
"""

# canales del servidor abierto
JS_CANALES = r"""
() => {
  const out = [], vistos = new Set();
  for (const a of document.querySelectorAll('a[data-list-item-id^="channels___"]')) {
    const m = (a.getAttribute('href') || '').match(/^\/channels\/(\d+)\/(\d+)$/);
    if (!m || vistos.has(m[2])) continue;
    vistos.add(m[2]);
    const n = a.querySelector('[class*="name"]');
    let nombre = (n ? n.textContent : '').trim();
    if (!nombre) nombre = (a.getAttribute('aria-label') || '').replace(/^(no le[ií]do|sin leer|unread),\s*/i, '')
      .replace(/\s*\([^)]*\)\s*$/, '').trim();
    const foro = /foro|forum/i.test(a.getAttribute('aria-label') || '');
    out.push({servidor_id: m[1], id: m[2], nombre, foro});
  }
  return out;
}
"""

# mensajes: sirve para el chat abierto y para los resultados de busqueda (los dos usan los mismos ids)
JS_MENSAJES = r"""
(donde) => {
  const busq = donde === 'busqueda';
  const raiz = busq ? document.querySelector('#search-results')
                    : document.querySelector('ol[data-list-id="chat-messages"]');
  if (!raiz) return null;
  const filas = raiz.querySelectorAll(busq ? '[id^="search-result-"]' : 'li[id^="chat-messages-"]');
  const out = [];
  let autor = '';  // en el chat, los mensajes seguidos de la misma persona no repiten el nombre
  for (const f of filas) {
    const id = (f.id.match(/(\d+)$/) || [])[1];
    if (!id) continue;
    const u = f.querySelector('#message-username-' + id + ' [data-text]');
    if (u) autor = u.getAttribute('data-text').trim();
    else if (busq) autor = '';
    // por id exacto: asi no se mezcla el mensaje citado de una respuesta
    const c = f.querySelector('#message-content-' + id);
    const t = f.querySelector('#message-timestamp-' + id) || f.querySelector('time[datetime]');
    const g = busq ? f.closest('[role="group"]') : null;  // aria-label "☕｜general, Chat"
    const canal = g ? (g.getAttribute('aria-label') || '').replace(/,[^,]*$/, '').trim() : '';
    const adjunto = !!f.querySelector('#message-accessories-' + id + ' :is(img, video, a[href*="attachments"])');
    const texto = c ? (c.innerText || '').trim() : '';
    if (!texto && !adjunto) continue;
    out.push({id, de: autor || '?', cuando: t ? t.getAttribute('datetime') : '', texto, canal, adjunto});
  }
  return out;
}
"""


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.replace("#", " ").replace("-", " ").replace("_", " ").split())


def _hora(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%d/%m/%Y %H:%M")
    except (ValueError, AttributeError):
        return iso or "?"


class ErrorDiscord(Exception):
    pass


class DiscordWeb:
    def __init__(self, cfg, whatsapp):
        self.cfg = cfg
        self.wa = whatsapp  # el navegador oculto es el de WhatsApp: Discord es una pestana mas
        self.pagina = None
        self._lock = asyncio.Lock()
        self._servidores: tuple[float, list[dict]] | None = None
        self._canales: dict[str, tuple[float, list[dict]]] = {}
        self.ultimo_error = ""
        self._vio_filtro = False  # ¿el buscador mostro la opcion "De:"/"from:"?

    @property
    def conf(self) -> dict:
        c = {"activo": False}
        c.update({k: v for k, v in (self.cfg.datos.get("discord", {}) or {}).items() if k != "token"})
        return c

    @property
    def configurado(self) -> bool:
        return bool(self.conf.get("activo"))

    # ------------------------------------------------------------------ pestana
    async def iniciar(self):
        if self.pagina is not None and not self.pagina.is_closed():
            return
        ctx = await self.wa.contexto()
        self.pagina = await ctx.new_page()
        await self.pagina.goto(INICIO, wait_until="domcontentloaded", timeout=60000)
        log.info("[discord] pestana lista en el navegador oculto")

    async def _pagina(self):
        if self.pagina is None or self.pagina.is_closed():
            self.pagina = None
            await self.iniciar()
        return self.pagina

    async def apagar(self):
        with contextlib.suppress(Exception):
            if self.pagina is not None:
                await self.pagina.close()
        self.pagina = None

    # ------------------------------------------------------------------ estado y vinculacion
    async def estado(self) -> dict:
        if self.pagina is None or self.pagina.is_closed():
            return {"estado": "apagado", "activo": self.conf["activo"], "error": self.ultimo_error}
        p = self.pagina
        try:
            if "/login" in p.url:
                if await p.locator("[class*='qrCodeContainer'] svg, [class*='qrCode'] svg").count():
                    return {"estado": "esperando_qr", "activo": self.conf["activo"]}
                return {"estado": "cargando", "detalle": "pagina de inicio de sesion"}
            if await p.locator("[data-list-item-id^='guildsnav___']").count():
                return {"estado": "vinculado", "activo": True}
            return {"estado": "cargando", "detalle": p.url[:120]}
        except Exception as e:
            return {"estado": "cargando", "detalle": str(e)[:120]}

    async def qr(self) -> bytes | None:
        p = await self._pagina()
        if "/login" not in p.url:
            return None
        caja = p.locator("[class*='qrCodeContainer']").first
        if not await caja.count():
            return None
        return await caja.screenshot(type="png")

    async def pantalla(self) -> bytes:
        p = await self._pagina()
        return await p.screenshot(type="jpeg", quality=70)

    async def _vinculado(self):
        p = await self._pagina()
        try:
            await p.wait_for_selector("[data-list-item-id^='guildsnav___']", timeout=25000)
        except Exception as e:
            raise ErrorDiscord("Discord no esta vinculado en la PC (abre http://127.0.0.1:8765/discord)") from e
        await self._cerrar_avisos(p)
        return p

    async def _cerrar_avisos(self, p):
        """Ventanas de Discord ("Novedades", "Nitro"...): se cierran como lo haria uno."""
        for _ in range(3):
            if not await p.locator("[role='dialog']").count():
                return
            with contextlib.suppress(Exception):
                await p.keyboard.press("Escape")
            await p.wait_for_timeout(500)

    async def _ir(self, p, url: str, esperar: str):
        if p.url.split("?")[0] != url:
            await p.goto(url, wait_until="domcontentloaded", timeout=45000)
        await p.wait_for_selector(esperar, timeout=20000)
        await self._cerrar_avisos(p)

    # ------------------------------------------------------------------ servidores y canales
    async def servidores(self) -> list[dict]:
        if self._servidores and time.time() - self._servidores[0] < 120:
            return self._servidores[1]
        async with self._lock:
            p = await self._vinculado()
            lista = [s for s in (await p.evaluate(JS_SERVIDORES) or []) if s.get("nombre")]
        self._servidores = (time.time(), lista)
        return lista

    async def _servidor(self, nombre: str) -> dict:
        lista = await self.servidores()
        n = plano(nombre)
        exacto = [s for s in lista if plano(s["nombre"]) == n]
        parecido = [s for s in lista if n and (n in plano(s["nombre"]) or plano(s["nombre"]) in n)]
        if exacto or parecido:
            return (exacto or parecido)[0]
        raise ErrorDiscord(f"No estas en un servidor llamado \"{nombre}\". Tus servidores: "
                           + ", ".join(s["nombre"] for s in lista[:25]))

    async def canales(self, servidor: dict) -> list[dict]:
        guardado = self._canales.get(servidor["id"])
        if guardado and time.time() - guardado[0] < 600:
            return guardado[1]
        async with self._lock:
            p = await self._vinculado()
            await self._ir(p, f"{BASE}/channels/{servidor['id']}", "a[href^='/channels/" + servidor["id"] + "/']")
            await p.wait_for_timeout(800)
            lista = [c for c in (await p.evaluate(JS_CANALES) or [])
                     if c["servidor_id"] == servidor["id"] and c["nombre"]]
        for c in lista:
            c["servidor"] = servidor["nombre"]
        self._canales[servidor["id"]] = (time.time(), lista)
        return lista

    async def resumen(self) -> str:
        lista = await self.servidores()
        if not lista:
            return "No estas en ningun servidor de Discord."
        return "\n".join(f"- {s['nombre']}" + (f" ({s['menciones']} menciones sin leer)" if s["menciones"] else "")
                         for s in lista)

    async def resumen_canales(self, servidor: str) -> str:
        s = await self._servidor(servidor)
        cs = await self.canales(s)
        return f"Canales de {s['nombre']}: " + (", ".join("#" + c["nombre"] for c in cs) or "(ninguno visible)")

    # ------------------------------------------------------------------ leer
    async def leer(self, canal: str, servidor: str = "", cantidad: int = 20) -> str:
        servidores = [await self._servidor(servidor)] if servidor else await self.servidores()
        n = plano(canal)
        elegido = None
        for s in servidores[:12]:
            cs = await self.canales(s)
            elegido = next((c for c in cs if plano(c["nombre"]) == n), None) or \
                next((c for c in cs if n and n in plano(c["nombre"])), None)
            if elegido:
                break
        if not elegido:
            raise ErrorDiscord(f"No encontre el canal \"{canal}\"" + (f" en {servidor}" if servidor else "")
                               + ". Dime tambien el servidor.")
        async with self._lock:
            p = await self._vinculado()
            if elegido.get("foro"):
                raise ErrorDiscord(f"#{elegido['nombre']} es un foro (temas sueltos): busca con discord_buscar")
            await self._ir(p, f"{BASE}/channels/{elegido['servidor_id']}/{elegido['id']}",
                           "ol[data-list-id='chat-messages']")
            await p.wait_for_timeout(1200)
            msgs = await p.evaluate(JS_MENSAJES, "chat") or []
        msgs = msgs[-max(1, min(int(cantidad), 50)):]
        lineas = [f"- {_hora(m['cuando'])} {m['de']}: " + (m["texto"][:500] or "[adjunto]") for m in msgs]
        return (f"#{elegido['nombre']} ({elegido['servidor']}), ultimos {len(lineas)} mensajes:\n"
                + ("\n".join(lineas) or "(sin mensajes)"))

    # ------------------------------------------------------------------ buscar (el buscador de Discord)
    # la caja del buscador (nunca la caja que envia mensajes)
    _CAJA = "[class*='searchBar'] [role='combobox']"

    async def _opciones(self, p) -> list[str]:
        return await p.evaluate("() => [...document.querySelectorAll('[role=\"option\"]')]"
                                ".map(o => (o.innerText || '').trim())")

    async def _elegir_autor(self, p, autor: str) -> bool:
        """Pone el filtro "De:"/"from:" (en el idioma de tu Discord) y elige a la persona de la lista.
        Discord sugiere personas mientras se escribe; a veces con el nombre completo tarda, asi que se va
        acortando hasta que aparece."""
        opciones = await self._opciones(p)
        idx = next((i for i, o in enumerate(opciones)
                    if re.search(r"^(from|de):$", o.split("\n")[1].strip() if "\n" in o else "", re.I)), None)
        self._vio_filtro = idx is not None
        if idx is None:
            return False
        await p.locator("[role='option']").nth(idx).click(timeout=5000)
        await p.wait_for_timeout(500)
        buscado = plano(autor)
        escrito = autor
        await p.keyboard.type(escrito, delay=60)
        for _ in range(max(1, len(autor) - 2)):
            await p.wait_for_timeout(1800)
            for i, o in enumerate(await self._opciones(p)):
                lineas = [plano(x) for x in o.split("\n") if x.strip()]
                if lineas and "«" not in o and any(x.startswith(buscado) or buscado in x for x in lineas):
                    await p.locator("[role='option']").nth(i).click(timeout=5000)
                    await p.wait_for_timeout(500)
                    return True
            if len(escrito) <= 3:
                break
            escrito = escrito[:-1]
            await p.keyboard.press("Backspace")
        return False

    async def _buscar_en(self, p, s: dict, consulta: str, autor: str, paginas: int = 1,
                         desde: str = "") -> list[dict] | None:
        """Busca en un servidor (25 resultados por pagina, del mas nuevo al mas viejo).
        desde: fecha ISO; se deja de pasar paginas al llegar a mensajes mas viejos.
        None si esa persona no esta en ese servidor."""
        await self._ir(p, f"{BASE}/channels/{s['id']}", self._CAJA)
        caja = p.locator(self._CAJA).first
        await caja.click(timeout=10000)
        await p.keyboard.press("Control+A")
        await p.keyboard.press("Backspace")
        await p.wait_for_timeout(700)
        if autor and not await self._elegir_autor(p, autor):
            if not self._vio_filtro:  # el buscador quedo en otro estado (no mostro "De:"): de cero, una vez
                await p.reload(wait_until="domcontentloaded")
                await p.wait_for_selector(self._CAJA, timeout=20000)
                await p.locator(self._CAJA).first.click(timeout=10000)
                await p.wait_for_timeout(700)
                if await self._elegir_autor(p, autor):
                    return await self._terminar_busqueda(p, s, consulta, paginas, desde)
            with contextlib.suppress(Exception):
                await p.keyboard.press("Escape")
            return None
        return await self._terminar_busqueda(p, s, consulta, paginas, desde)

    async def _terminar_busqueda(self, p, s: dict, consulta: str, paginas: int, desde: str) -> list[dict]:
        if consulta:
            await p.keyboard.type(consulta, delay=50)
            await p.wait_for_timeout(400)
        await p.keyboard.press("Enter")
        try:  # resultados (del mas nuevo al mas viejo, el orden que trae Discord) o "sin resultados"
            await p.wait_for_function(
                "() => document.querySelector('#search-results [id^=\"search-result-\"]') || "
                "/(sin resultados|no results|ning[uú]n resultado|0 resultados)/i.test("
                "(document.querySelector('section[class*=\"searchResultsWrap\"]') || {}).innerText || '')",
                timeout=15000)
        except Exception:
            return []
        await p.wait_for_timeout(600)
        res = await p.evaluate(JS_MENSAJES, "busqueda") or []
        for _ in range(max(1, min(int(paginas), 6)) - 1):
            if not res or (desde and (res[-1].get("cuando") or "") < desde):
                break
            siguiente = p.locator("button[class*='endButton']").last  # "Siguiente" / "Next"
            if not await siguiente.count() or await siguiente.is_disabled():
                break
            primero = await p.evaluate(
                "() => (document.querySelector('#search-results [id^=\"search-result-\"]') || {}).id || ''")
            await siguiente.click(timeout=5000)
            try:
                await p.wait_for_function(
                    "(a) => { const e = document.querySelector('#search-results [id^=\"search-result-\"]');"
                    " return e && e.id !== a; }", arg=primero, timeout=12000)
            except Exception:
                break
            await p.wait_for_timeout(500)
            res += await p.evaluate(JS_MENSAJES, "busqueda") or []
        if desde:
            res = [m for m in res if (m.get("cuando") or "") >= desde]
        for m in res:
            m["servidor"] = s["nombre"]
        return res

    async def buscar(self, texto: str = "", autor: str = "", servidor: str = "", cantidad: int = 25,
                     dias: int = 0) -> str:
        """Usa el buscador de Discord (como una persona). texto: palabras; autor: nombre de quien lo escribio.
        cantidad: hasta 100 mensajes (pasa paginas de 25); dias: solo los de los ultimos N dias."""
        texto, autor = (texto or "").strip(), (autor or "").strip().lstrip("@")
        if not texto and not autor:
            raise ErrorDiscord("Dime que palabras o de quien busco.")
        servidores = [await self._servidor(servidor)] if servidor else await self.servidores()
        cantidad = max(1, min(int(cantidad or 25), 100))
        paginas = -(-cantidad // 25)
        desde = ""
        if dias and int(dias) > 0:
            from datetime import timedelta, timezone
            desde = (datetime.now(timezone.utc) - timedelta(days=int(dias))).strftime("%Y-%m-%dT%H:%M:%S")
        hallados: list[dict] = []
        revisados, sin_persona = [], []
        inicio = time.monotonic()
        async with self._lock:
            p = await self._vinculado()
            for s in servidores:
                if time.monotonic() - inicio > 30:  # no dejar esperando: lo revisado hasta aqui
                    break
                try:
                    r = await self._buscar_en(p, s, texto, autor, paginas, desde)
                    revisados.append(s["nombre"])
                    if r is None:
                        sin_persona.append(s["nombre"])
                    else:
                        hallados += r
                except Exception as e:
                    log.info("[discord] buscar en %s: %s", s["nombre"], str(e)[:200])
                await p.wait_for_timeout(600)
        que = " ".join(x for x in (f"de {autor}" if autor else "", f"\"{texto}\"" if texto else "") if x)
        donde = ", ".join(revisados) or "ningun servidor"
        faltan = [s["nombre"] for s in servidores if s["nombre"] not in revisados]
        nota = (f" No alcance a revisar: {', '.join(faltan[:10])}." if faltan else "")
        if autor and sin_persona and len(sin_persona) == len(revisados):
            return (f"No encontre a nadie llamado \"{autor}\" en tus servidores de Discord (revise: {donde}).{nota} "
                    "Preguntale al usuario como aparece esa persona en Discord.")
        if not hallados:
            return f"No encontre mensajes {que} en Discord (revise: {donde}).{nota}"
        hallados.sort(key=lambda m: m.get("cuando") or "", reverse=True)
        lineas = [f"- {_hora(m['cuando'])} {m['servidor']}" + (f" #{m['canal']}" if m.get("canal") else "")
                  + f" {m['de']}: " + (m["texto"][:600] or "[adjunto]") for m in hallados[:cantidad]]
        return (f"Mensajes {que} en Discord, del mas nuevo al mas viejo (revise: {donde}):{nota}\n"
                + "\n".join(lineas))

    # ------------------------------------------------------------------ avisos (solo mira la barra, sin navegar)
    async def nuevos(self, vistos: dict) -> list[dict]:
        """Menciones nuevas por servidor. vistos: {id_servidor: menciones ya avisadas}; se actualiza.
        La primera vez solo marca (no avisa de lo viejo)."""
        if (await self.estado()).get("estado") != "vinculado":
            return []  # sin vincular o cargando: no se espera
        self._servidores = None
        salida = []
        primera = "_" not in vistos
        for s in await self.servidores():
            antes = int(vistos.get(s["id"], 0))
            vistos[s["id"]] = s["menciones"]
            if not primera and s["menciones"] > antes:
                n = s["menciones"] - antes
                salida.append({"origen": "Discord", "chat": s["nombre"], "de": s["nombre"],
                               "texto": f"{n} mencion{'es' if n > 1 else ''} nueva{'s' if n > 1 else ''} para ti",
                               "clave": f"dc|{s['id']}|{s['menciones']}"})
        vistos["_"] = 0  # ya no es la primera vez
        return salida

    async def diagnostico(self) -> dict:
        """Solo para ajustar el codigo (desde la misma PC): que ve el navegador."""
        p = await self._pagina()
        return {"estado": await self.estado(), "url": p.url,
                "servidores": (await p.evaluate(JS_SERVIDORES) or [])[:30],
                "canales": (await p.evaluate(JS_CANALES) or [])[:40],
                "mensajes": (await p.evaluate(JS_MENSAJES, "chat") or [])[-5:],
                "busqueda": (await p.evaluate(JS_MENSAJES, "busqueda") or [])[:5],
                "opciones": await self._opciones(p),
                "html_barra": await p.evaluate(
                    "() => (document.querySelector('nav[aria-label]')||{}).outerHTML?.slice(0, 5000)"),
                "html_chat": await p.evaluate(
                    "() => (document.querySelector('[data-list-id=\"chat-messages\"]')||{}).outerHTML?.slice(-5000)"),
                "html_busqueda": await p.evaluate(
                    "() => (document.querySelector('#search-results')||{}).outerHTML?.slice(0, 6000)")}

"""WhatsApp en la PC: un navegador propio del asistente (oculto) con tu WhatsApp Web vinculado.
(Discord Web usa este mismo navegador, en otra pestana: ver discord_web.py.)

- Usa WhatsApp Web oficial en Chrome, con su propia sesion guardada en ~/HaloStack/whatsapp.
- Lo maneja leyendo la pagina y haciendo clics como una persona; no toca el codigo interno de WhatsApp.
- Por ahora SOLO LEE: lista de chats, mensajes de un chat. Enviar queda apagado.
- Resumen de grupos: abre los grupos con mensajes sin leer, toma lo que hay despues de "N mensajes no leidos" y
  escucha las notas de voz: al darles play (en silencio) la pagina crea el audio ya descifrado; se copia de ahi
  y se transcribe en la PC con Whisper. Ojo: abrir un chat lo marca como leido en WhatsApp, igual que si lo
  abrieras tu.
- Vincular: la pagina http://127.0.0.1:8765/whatsapp muestra el codigo QR para escanear desde
  WhatsApp > Dispositivos vinculados (o un codigo de 8 letras con tu numero).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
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
    const limpia = (vista || '').replace(/[\u200e\u200f\u202a-\u202e~]/g, '').trim();
    const grupo = !!f.querySelector('[data-icon*="group"]') || /^[^:\n]{1,40}:\s/.test(limpia)
      || [...f.querySelectorAll('svg title')].some(t => /group/i.test(t.textContent || ''))
      || !!f.querySelector('[data-testid*="group"]');
    out.push({nombre, vista: vista === nombre ? '' : vista, sin_leer: sinLeer, hora, grupo});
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


# notas de voz: anota que audio suena de verdad (y todo en silencio: es el navegador oculto del asistente). Solo mirar los
# audios que la pagina CREA no basta: WhatsApp baja muchos por su cuenta y entonces, al darles play, no crea ninguno
JS_AUDIO = r"""
(() => {
  const h = window.__halo = {urls: new Map(), n: 0, plays: 0, src: '', otros: {},
                            voces: 0, fuentes: [], medios: new Set(), toques: [], nToques: 0};
  const contar = k => { h.otros[k] = (h.otros[k] || 0) + 1; };
  const sonar = f => { h.voces++; h.fuentes.push(f); if (h.fuentes.length > 6) h.fuentes.shift(); };
  const crear = URL.createObjectURL;
  URL.createObjectURL = function (o) {
    const u = crear.apply(this, arguments);
    try {
      if (o instanceof Blob) {
        contar(o.type || 'sin tipo');
        if (!/^(image|text)\//.test(o.type)) { h.urls.set(u, o); if (h.urls.size > 60) h.urls.delete(h.urls.keys().next().value); }
        if (/^audio\//.test(o.type)) h.n++;
      } else contar('flujo');
    } catch (e) {}
    return u;
  };
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    try {
      this.muted = true; this.volume = 0; h.plays++;
      const src = this.currentSrc || this.src || '';
      // un GIF o un video que arranca solo, o el aviso de un mensaje, no son la nota de voz
      if (!(this instanceof HTMLVideoElement)) {
        h.src = src; h.medios.add(this);
        if (h.medios.size > 8) h.medios.delete(h.medios.values().next().value);
        if (src.startsWith('blob:')) sonar(src);
      }
    } catch (e) {}
    return play.apply(this, arguments);
  };
  const Ctx = window.BaseAudioContext;
  if (Ctx) {
    const abrir = Ctx.prototype.decodeAudioData;
    // lo decodificado solo cuenta si despues se reproduce: WhatsApp decodifica audios que nadie pidio (la onda)
    const decodificados = new WeakMap();
    Ctx.prototype.decodeAudioData = function (d, bien, mal) {
      let copia = null;
      try { copia = new Blob([d.slice(0)]); h.n++; } catch (e) {}
      const anotar = b => { if (b && copia) decodificados.set(b, copia); return b; };
      const r = abrir.call(this, d, bien && (b => bien(anotar(b))), mal);
      return r && r.then(anotar);
    };
    const empezar = window.AudioBufferSourceNode && AudioBufferSourceNode.prototype.start;
    if (empezar) AudioBufferSourceNode.prototype.start = function () {
      try { const f = decodificados.get(this.buffer); if (f) { h.plays++; h.medios.add(this); sonar(f); } } catch (e) {}
      return empezar.apply(this, arguments);
    };
  }
  // donde cayo cada clic: el audio solo vale si el clic llego a la fila de esa nota
  const tocar = ev => {
    try {
      const t = ev.target, fila = t.closest('[role="row"]'), propio = t.closest('[data-id]');
      const ids = propio ? [propio.getAttribute('data-id')]
        : fila ? [...fila.querySelectorAll('[data-id]')].map(e => e.getAttribute('data-id')) : [];
      const pre = fila && fila.querySelector('[data-pre-plain-text]');
      h.nToques++; h.toques.push({ids, pre: pre ? pre.getAttribute('data-pre-plain-text') : ''});
      if (h.toques.length > 8) h.toques.shift();
    } catch (e) {}
  };
  window.addEventListener('pointerdown', tocar, true);
  window.addEventListener('click', tocar, true);
})();
"""

# los mensajes despues de "N mensajes no leidos" del chat abierto
JS_NO_LEIDOS = r"""
(maximo) => {
  const main = document.querySelector('#main');
  if (!main) return null;
  const titulo = (main.querySelector('header span[title]') || main.querySelector('header span[dir="auto"]'));
  const filas = [...main.querySelectorAll('[role="row"]')];
  const esDivisor = f => /^\s*\d+\s+(unread messages?|mensajes? no le[ií]dos?)\s*$/i.test(f.innerText || '');
  let i0 = filas.findIndex(esDivisor);
  const divisor = i0 >= 0;
  const nDivisor = divisor ? parseInt((filas[i0].innerText || '').match(/\d+/)[0], 10) : 0;
  const out = [], autores = new Set();
  filas.forEach((f, i) => {
    if (divisor && i <= i0) return;
    const pre = f.querySelector('[data-pre-plain-text]');
    const salida = !!f.querySelector('.message-out');
    let quien = '', cuando = '';
    if (pre) {
      const m = pre.getAttribute('data-pre-plain-text').match(/^\[([^\]]+)\]\s*(.*?):\s*$/);
      if (m) { cuando = m[1]; quien = m[2]; }
    }
    const texto = [...f.querySelectorAll('span.selectable-text')].map(s => s.innerText).join('\n').trim();
    // un video tambien tiene boton de play: solo es nota de voz si lo dice o si trae la barra para adelantar el audio
    const voz = !!f.querySelector('[data-icon*="audio-play"], [data-icon*="ptt"], button[aria-label*="voice message" i], button[aria-label*="mensaje de voz" i]')
      || (!!f.querySelector('button[aria-label*="play" i], button[aria-label*="reproducir" i]') && !!f.querySelector('[role="slider"], input[type="range"]')
          && !f.querySelector('video, [data-icon*="video"], [data-icon*="media-play"]'));
    const imagen = !!f.querySelector('img[src^="blob:"]');
    const doc = f.querySelector('[data-icon*="document"], [title^="Download"]');
    const tipo = voz ? 'nota de voz' : (texto ? 'texto' : (imagen ? 'imagen' : (doc ? 'documento' : '')));
    if (!tipo) return;
    if (!salida && quien) autores.add(quien);
    const conId = f.querySelector('[data-id]') || f.closest('[data-id]');
    const id = conId ? conId.getAttribute('data-id') : '';
    out.push({i, id, de: salida ? 'Tu' : (quien || '?'), cuando, texto, tipo});
  });
  const sub = main.querySelector('header [title*=","]');
  return {chat: titulo ? (titulo.getAttribute('title') || titulo.innerText) : '', divisor, n_divisor: nDivisor,
          grupo: autores.size >= 2 || !!sub, mensajes: out.slice(-maximo)};
}
"""

# calla lo que estuviera sonando: asi la nota anterior no salta sola a la siguiente y el boton vuelve a ser "play"
JS_CALLAR = "() => { for (const m of (window.__halo || {}).medios || []) try { m.pause ? m.pause() : m.stop(); } catch (e) {} }"

JS_AUDIO_MARCA = "() => { const h = window.__halo || {}; return {n: h.n || 0, plays: h.plays || 0, voces: h.voces || 0, toques: h.nToques || 0}; }"

# de que fila fueron los clics desde la marca: "ok" (de la nota pedida), "otra" o "nada"
JS_TOQUE = r"""
([antes, ident, pre]) => {
  const h = window.__halo;
  const nuevos = h && h.nToques > antes.toques ? h.toques.slice(-(h.nToques - antes.toques)) : [];
  if (!nuevos.length) return 'nada';
  return nuevos.every(t => ident ? t.ids.includes(ident) : t.pre === pre) ? 'ok' : 'otra';
}
"""

JS_AUDIO_TOMAR = r"""
async (antes) => {
  // SOLO lo que se puso a sonar despues del clic: un audio que la pagina baja o decodifica sin reproducir puede ser el de
  // otra persona. Si suenan dos distintos no se adivina
  const h = window.__halo;
  if (!h || h.voces <= antes.voces) return null;
  const nuevas = [...new Set(h.fuentes.slice(-(h.voces - antes.voces)))];
  if (h.voces - antes.voces > h.fuentes.length) return {varios: true};
  const blobs = [];
  for (const f of nuevas) {
    let b = typeof f === 'string' ? h.urls.get(f) : f;
    if (!b) try { b = await (await fetch(f)).blob(); } catch (e) {}
    if (!b || /^(video|image)\//.test(b.type)) return null;
    blobs.push(new Uint8Array(await b.arrayBuffer()));
  }
  const buf = blobs[0];
  if (blobs.some(x => x.length !== buf.length || x.some((v, i) => v !== buf[i]))) return {varios: true};
  if (!buf.length || buf.length > 40e6) return null;
  let s = '';
  for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  return {b64: btoa(s)};
}
"""

# la pausa en OTRA fila: lo que suena es de esa (una descarga atrasada que la pagina reproduce al llegar)
JS_OTRA_SONANDO = r"""
([ident, pre]) => [...document.querySelectorAll('#main [role="row"]')].some(f => {
  if (!f.querySelector('button[aria-label*="pause" i], button[aria-label*="pausar" i], [data-icon*="pause"]')) return false;
  if (!ident) { const p = f.querySelector('[data-pre-plain-text]'); return !p || p.getAttribute('data-pre-plain-text') !== pre; }
  return !(f.closest('[data-id]')?.getAttribute('data-id') === ident
           || [...f.querySelectorAll('[data-id]')].some(e => e.getAttribute('data-id') === ident));
})
"""

# si no llega, por que: cuantos archivos creo la pagina de cada clase, si algo sono y que botones tiene la fila (solo
# palabras conocidas: la etiqueta de un boton puede traer un nombre)
JS_AUDIO_DIAG = r"""
([fila, antes, ident]) => {
  const h = window.__halo || {otros: {}};
  const b = fila ? [...fila.querySelectorAll('button, [data-icon]')].slice(0, 8).map(x => x.getAttribute('data-icon')
      || ((x.getAttribute('aria-label') || '').match(/play|pause|download|reproducir|pausar|descargar/i) || ['?'])[0]) : [];
  const ids = [...document.querySelectorAll('#main [data-id]')];
  return JSON.stringify({sono: (h.plays || 0) - antes.plays, nuevos: (h.n || 0) - antes.n, creados: h.otros, fila: b,
    con_ese_id: ids.filter(e => e.getAttribute('data-id') === ident).length,
    filas: document.querySelectorAll('#main [role="row"]').length, clase: (h.src || '').slice(0, 5)});
}
"""

# la unica fila con esa hora y ese autor (para las notas sin id); -1 si no hay o hay varias
JS_FILA_SIN_ID = r"""
([cuando, de]) => {
  const halladas = [];
  document.querySelectorAll('#main [role="row"]').forEach((f, i) => {
    const pre = f.querySelector('[data-pre-plain-text]');
    const m = pre && pre.getAttribute('data-pre-plain-text').match(/^\[([^\]]+)\]\s*(.*?):\s*$/);
    if (m && m[1] === cuando && (de === 'Tu' ? !!f.querySelector('.message-out') : m[2] === de))
      halladas.push([i, pre.getAttribute('data-pre-plain-text')]);
  });
  return halladas.length === 1 ? halladas[0] : [-1, ''];
}
"""

# centra el mensaje (si no lo esta ya) y dice si su fila ya trae uno de esos botones
JS_AL_CENTRO = r"""
([ident, botones]) => {
  const e = [...document.querySelectorAll('#main [data-id]')].find(x => x.getAttribute('data-id') === ident);
  if (!e) return false;
  const f = e.closest('[role="row"]') || e, r = f.getBoundingClientRect();
  if (r.top < 0 || r.bottom > innerHeight || !r.height) f.scrollIntoView({block: 'center'});
  return !!f.querySelector(botones);
}
"""

# que mensajes estan dibujados y donde: si no cambia al desplazar, se llego al tope
JS_DIBUJADOS = """
() => [...document.querySelectorAll('#main [data-id]')].map(e => [e.getAttribute('data-id'), Math.round(e.getBoundingClientRect().top)])
"""


def _sin_ids(texto: str) -> str:
    """Los errores de Playwright citan el selector, y el id de un mensaje trae numeros de telefono."""
    return re.sub(r"data-id='[^']*'", "data-id=...", texto)


def _juntar_mensajes(previos: list[dict], vista: list[dict], arriba: bool) -> list[dict]:
    """Une lo ya visto con lo que se ve ahora (WhatsApp dibuja solo un pedazo del chat): sin repetir, en orden."""
    def clave(m):
        return m.get("id") or (m.get("cuando"), m.get("de"), m.get("texto"), m.get("tipo"))
    ids = {clave(m) for m in previos}
    nuevos = [m for m in vista if clave(m) not in ids]
    if not nuevos:
        return previos
    comunes = [k for k, m in enumerate(vista) if clave(m) in ids]
    if comunes:
        antes = [m for m in vista[:comunes[0]] if m in nuevos]
        despues = [m for m in vista[comunes[-1] + 1:] if m in nuevos]
        return antes + previos + despues
    return nuevos + previos if arriba else previos + nuevos



def audio_a_pcm(datos: bytes) -> bytes:
    """Nota de voz (ogg/opus) -> PCM 16 bits, mono, 16 kHz (lo que usa Whisper)."""
    import io
    import av
    salida = bytearray()
    with av.open(io.BytesIO(datos)) as cont:
        rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for marco in cont.decode(audio=0):
            for m in rs.resample(marco):
                salida += bytes(m.planes[0])[: m.samples * 2]
        for m in rs.resample(None):
            salida += bytes(m.planes[0])[: m.samples * 2]
    return bytes(salida)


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


def elegir_chat(nombres: list[str], pedido: str) -> int | None:
    """Cual de esos chats es el pedido: el que se llama igual; si no, el unico que tiene esa palabra ("Ana" no es
    "Mariana"); si no, el unico que tiene una que empieza asi. Si hay varios no se adivina: abrir uno lo marca como leido."""
    buscado = plano(pedido)
    if not buscado:
        return None
    planos = [plano(n) for n in nombres]
    if buscado in planos:
        return planos.index(buscado)
    for patron in (rf"(?<!\w){re.escape(buscado)}(?!\w)", rf"(?<!\w){re.escape(buscado)}"):
        hallados = {planos[i]: i for i in reversed(range(len(planos))) if re.search(patron, planos[i])}
        if len(hallados) > 1:
            raise ErrorWhatsApp(f"hay varios chats con «{pedido}»: " + ", ".join(nombres[i] for i in sorted(hallados.values())[:6])
                                + ". Di cual, con su nombre completo")
        if hallados:
            return next(iter(hallados.values()))
    return None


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
        self._abierto = ""      # el chat que esta abierto en la pagina
        self._filtrado = False  # la lista muestra solo grupos
        self.dia = GruposDelDia(self, Path(cfg.carpeta) / "grupos_hoy.json")

    @property
    def conf(self) -> dict:
        c = {"activo": False, "enviar": False, "motor": "chrome", "identidad": "opera",
             "leer_de_fondo": True, "leer_cada_min": 3}  # los grupos se leen solos: el resumen sale al instante
        c.update(self.cfg.datos.get("whatsapp", {}) or {})
        return c

    # ------------------------------------------------------------------ navegador
    async def iniciar(self, visible: bool = False):
        """Abre el navegador propio (oculto) con la sesion guardada. visible=True: con ventana en la PC, para que
        el usuario inicie sesion el mismo en una pagina (Google)."""
        if self.pagina is not None and not self.pagina.is_closed():
            return
        async with self._lock:
            await self._abrir_navegador(visible)

    async def _abrir_navegador(self, visible: bool = False):
        """Con el candado ya tomado. Si algo falla (sin internet al prender la PC) no queda nada a medias: el
        proximo intento empieza de cero. Antes la pagina en blanco pasaba por buena y WhatsApp no volvia hasta reiniciar."""
        if self.pagina is not None and not self.pagina.is_closed():
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError as e:
            raise ErrorWhatsApp("falta instalar Playwright en la PC (se instala con actualizar)") from e
        await self._cerrar_navegador()
        listo = False
        try:
            self.carpeta.mkdir(parents=True, exist_ok=True)
            self._pw = await async_playwright().start()
            # navegador propio del asistente (oculto, con su propio perfil, separado de tu Chrome).
            # Se presenta como "Opera": en WhatsApp > Dispositivos vinculados lo distingues de tu Edge y tu Chrome.
            canal = str(self.conf.get("motor", "chrome"))  # "motor": el ajuste viejo "navegador" ya no se usa
            opciones = dict(
                headless=not visible, locale="en-US", viewport={"width": 1280, "height": 900},
                args=["--lang=en-US", "--mute-audio", "--disable-blink-features=AutomationControlled",
                      "--disable-gpu",  # oculto: no necesita la GPU (la memoria de video queda para los modelos)
                      "--renderer-process-limit=4",  # menos procesos: cada uno ocupaba memoria (21 procesos, 3.5 GB)
                      "--disable-features=Translate,MediaRouter,OptimizationHints"],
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
            with contextlib.suppress(Exception):
                await self._ctx.add_init_script(JS_AUDIO)
            pagina = self._ctx.pages[0] if self._ctx.pages else await self._ctx.new_page()
            await pagina.goto(URL, wait_until="domcontentloaded", timeout=60000)
            self.pagina, listo = pagina, True
            log.info("[whatsapp] navegador listo")
        finally:
            if not listo:
                await self._cerrar_navegador()

    async def contexto(self):
        """El navegador oculto ya abierto (lo comparte Discord: es una pestana mas del mismo "Opera")."""
        if self._ctx is None or self.pagina is None or self.pagina.is_closed():
            await self.iniciar()
        return self._ctx

    async def reabrir(self, visible: bool = False):
        """Cerrar y abrir sin soltar el candado: si no, una lectura de fondo que esperaba lo abria oculto en medio y la ventana
        para iniciar sesion no salia."""
        async with self._lock:
            await self._cerrar_navegador()
            await self._abrir_navegador(visible)

    async def apagar(self):
        async with self._lock:
            await self._cerrar_navegador()

    async def _cerrar_navegador(self):
        ctx, pw = self._ctx, self._pw
        self._ctx = self._pw = self.pagina = None
        self._abierto, self._filtrado = "", False
        with contextlib.suppress(Exception):
            if ctx:
                await ctx.close()
        with contextlib.suppress(Exception):
            if pw:
                await pw.stop()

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
        """Con el candado tomado: por eso el navegador se abre aqui y no con iniciar(), que esperaria ese mismo candado."""
        await self._abrir_navegador()
        p = self.pagina
        try:
            await p.wait_for_selector("#pane-side", timeout=20000)
        except Exception as e:
            raise ErrorWhatsApp("WhatsApp no esta vinculado en la PC (abre http://127.0.0.1:8765/whatsapp)") from e
        await self._cerrar_avisos(p)
        return p

    async def chats(self, solo_sin_leer: bool = False, cantidad: int = 15) -> list[dict]:
        async with self._lock:
            p = await self._vinculado()
            await self._todos(p)
            lista = await p.evaluate(JS_CHATS) or []
        if solo_sin_leer:
            lista = [c for c in lista if c.get("sin_leer")]
        return lista[:cantidad]

    async def leer(self, chat: str, cantidad: int = 20) -> dict:
        async with self._lock:
            p = await self._vinculado()
            try:
                await self._todos(p)
                await self._abrir_chat(p, chat)
                await p.wait_for_timeout(1200)
                datos = await p.evaluate(JS_MENSAJES, int(cantidad))
            except ErrorWhatsApp:
                raise
            except Exception as e:
                log.warning("[whatsapp] leer %s: %s", chat, str(e)[:300])
                self._abierto = ""
                with contextlib.suppress(Exception):
                    await p.keyboard.press("Escape")
                raise ErrorWhatsApp(f"no pude abrir el chat de {chat}") from e
        if not datos:
            raise ErrorWhatsApp(f"no pude abrir el chat de {chat}")
        return datos

    TOPE_BUSCAR = 12    # s desplazando el chat para volver a una fila
    TOPE_NOTA = 30      # s de WhatsApp ocupado por una nota, sumando sus intentos: al llegar se corta

    async def _buscar_fila(self, p, ident: str) -> bool:
        """WhatsApp solo dibuja lo que esta a la vista: se desplaza el chat, a pasos cortos para no saltarse la
        fila, hasta que aparezca (con tope de tiempo)."""
        suya = p.locator(f"#main [data-id='{ident}']")
        if await suya.count():
            return True
        orden = getattr(self, "_orden", [])
        vistos = [orden.index(i) for i, _ in await p.evaluate(JS_DIBUJADOS) if i in orden]
        # primero hacia donde debe estar: abajo si lo dibujado es anterior a ella
        primero = 600 if ident in orden and vistos and max(vistos) < orden.index(ident) else -600
        fin = time.monotonic() + self.TOPE_BUSCAR
        for paso in (primero, -primero):
            antes, quietas = None, 0
            while quietas < 3 and time.monotonic() < fin:
                await self._rueda(p, paso, 300)
                if await suya.count():
                    return True
                ahora = await p.evaluate(JS_DIBUJADOS)
                quietas = quietas + 1 if ahora == antes else 0
                antes = ahora
        return False

    # WhatsApp en ingles ("Play") o en espanol ("Reproducir"), y los iconos de sus versiones
    PLAY = ("button[aria-label*='play' i], button[aria-label*='reproducir' i], [aria-label*='reproducir' i][role='button'], "
            "[data-icon*='audio-play'], [data-icon*='ptt-play'], [data-icon*='play']")
    DESCARGAR = "button[aria-label*='download' i], button[aria-label*='descargar' i], [data-icon*='audio-download']"

    async def _a_la_vista(self, p, ident: str):
        """Lleva el mensaje al centro y espera (hasta 4 s) a que tenga el boton de play o el de descargar: lejos de la vista,
        WhatsApp deja la fila en su sitio pero vacia por dentro, y se daba por encontrada sin boton."""
        fin = time.monotonic() + 4
        while time.monotonic() < fin:
            if await p.evaluate(JS_AL_CENTRO, [ident, f"{self.PLAY}, {self.DESCARGAR}"]):
                return
            await p.wait_for_timeout(250)

    async def _tocar(self, p, boton, antes: dict | None = None) -> str:
        """Clic en un boton de la nota. Si no entra, se le manda el clic al boton mismo: forzarlo por posicion
        podia caer en la nota de otra persona. Devuelve "" o por que no entro el clic normal."""
        from playwright.async_api import Error as ErrorPagina
        try:
            await boton.click(timeout=4000)
            return ""
        except ErrorPagina as e:
            causa = "el clic no entro"
            with contextlib.suppress(Exception):
                if await boton.evaluate("""e => { const r = e.getBoundingClientRect();
                        const t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                        return !!t && !e.contains(t); }""", timeout=1000):
                    causa = "boton tapado"
            log.debug("[whatsapp] clic: %s", type(e).__name__)
            # si ya sono, el clic si llego: otro lo pausaria
            if antes is None or (await p.evaluate(JS_AUDIO_MARCA))["voces"] == antes["voces"]:
                with contextlib.suppress(Exception):
                    await boton.dispatch_event("click", timeout=3000)
            return causa

    async def _escuchar(self, p, ident: str = "", firma: tuple = ("", "")) -> bytes:
        """Da play (en silencio) a la nota de voz y devuelve su audio descifrado (PCM). La nota se reconoce por su
        id de WhatsApp (o, sin id, por su hora y autor si no hay otra igual): nunca por la posicion, que cambia al
        redibujar."""
        play = self.PLAY
        inicio = await p.evaluate(JS_AUDIO_MARCA)
        await p.evaluate(JS_CALLAR)
        pre, esta = "", True
        self._paso = "buscando la fila"
        if ident:
            esta = await self._buscar_fila(p, ident)
            if esta:
                await self._a_la_vista(p, ident)
            fila = p.locator(f"#main [data-id='{ident}']").first
            boton = fila.locator(play).first
            # segun la version, el id esta en un pedazo del mensaje y el boton en otro de la misma fila. Un
            # contenedor con varias filas no vale: su primer boton puede ser de otro
            if not await boton.count() or await fila.locator("[role='row']").count() > 1:
                fila = p.locator("#main [role='row']").filter(has=p.locator(f"[data-id='{ident}']")).first
                boton = fila.locator(play).first
        else:
            n, pre = await p.evaluate(JS_FILA_SIN_ID, list(firma))
            esta = n >= 0
            fila = p.locator("#main [role='row']").nth(n) if esta else p.locator("#main [data-halo-nada]")
            boton = fila.locator(play).first
        if not await boton.count():
            # todavia no se bajo: el boton es "Descargar"; se pide y se espera el de play
            bajar = fila.locator(self.DESCARGAR).first
            if await bajar.count():
                self._paso = "descargando"
                await self._tocar(p, bajar)
                with contextlib.suppress(Exception):
                    await boton.wait_for(state="attached", timeout=15000)
        if not await boton.count():
            # la fila se redibujo o aun no carga: se reintenta (antes se daba por perdida al primer intento)
            causa = "sin boton de play" if esta else "fila fuera de la pagina"
            raise ErrorWhatsApp(f"no encontre el boton de play de la nota de voz ({causa}) "
                                f"{await self._por_que(p, fila, inicio, ident)}")
        with contextlib.suppress(Exception):
            await boton.scroll_into_view_if_needed(timeout=3000)
        antes = await p.evaluate(JS_AUDIO_MARCA)
        self._paso = "dando play"
        fallo = await self._tocar(p, boton, antes)
        self._paso = "esperando el audio"
        b64, causa = None, ""
        for _ in range(20):
            await p.wait_for_timeout(400)
            toque = await p.evaluate(JS_TOQUE, [antes, ident, pre])
            if toque == "otra":
                causa = "el clic cayo en otra fila"
                break
            r = await p.evaluate(JS_AUDIO_TOMAR, antes)
            if not r or toque != "ok":
                continue
            if r.get("varios"):
                causa = "varios audios a la vez"
            elif await p.evaluate(JS_OTRA_SONANDO, [ident, pre]):
                causa = "suena la nota de otra fila"
            else:
                b64 = r["b64"]
            break
        with contextlib.suppress(Exception):  # pausa
            pausa = fila.locator("button[aria-label*='pause' i], button[aria-label*='pausar' i], "
                                 "[data-icon*='audio-pause'], [data-icon*='pause']").first
            if await pausa.count():
                await pausa.click(timeout=3000)
        await p.evaluate(JS_CALLAR)
        if not b64:
            if not causa:
                causa = fallo or "sin audio"
                if not await fila.count():
                    causa += ", fila fuera de la pagina"
            raise ErrorWhatsApp(f"la nota de voz no llego a descargarse ({causa}) {await self._por_que(p, fila, antes, ident)}")
        import base64
        return await asyncio.to_thread(audio_a_pcm, base64.b64decode(b64))

    async def _por_que(self, p, fila, antes: dict, ident: str = "") -> str:
        """Lo que se vio al fallar, para el registro (sin nombres ni mensajes)."""
        with contextlib.suppress(Exception):
            e = await fila.element_handle(timeout=500) if await fila.count() else None
            return str(await p.evaluate(JS_AUDIO_DIAG, [e, antes, ident]))[:400]
        return ""

    async def no_leidos(self, chat: str, transcribir=None, maximo: int = 200, max_audios: int = 20) -> dict:
        """Los mensajes sin leer de un chat (lo que hay despues de "N mensajes no leidos"), con las notas de
        voz transcritas. Abrirlo lo marca como leido en WhatsApp."""
        async with self._lock:
            p = await self._vinculado()
            await self._abrir_chat(p, chat)
            await p.wait_for_timeout(1500)
            datos = await p.evaluate(JS_NO_LEIDOS, 100000)
            if not datos:
                raise ErrorWhatsApp(f"no pude abrir el chat de {chat}")
            # WhatsApp solo dibuja los mensajes que estan a la vista: se recorre el chat y se juntan todos.
            # Sin el aviso "N no leidos" a la vista, se sube hasta encontrarlo; con el aviso, se baja hasta el final.
            juntos = list(datos["mensajes"])
            subir = not datos.get("divisor")
            sin_novedad = 0
            for _ in range(40):
                meta = datos.get("n_divisor") or 0
                if not subir and meta and len(juntos) >= meta:
                    break
                if subir and not datos.get("divisor") and len(juntos) >= maximo:
                    break  # sin el aviso a la vista: ya se tienen los que faltaban (la lista dice cuantos), no se
                    # sigue subiendo por todo el chat (eso tardaba hasta 40 s por grupo)
                await self._rueda(p, -2500 if subir else 2500)
                otra = await p.evaluate(JS_NO_LEIDOS, 100000)
                if not otra:
                    break
                antes = len(juntos)
                juntos = _juntar_mensajes(juntos, otra["mensajes"], arriba=subir)
                if otra.get("divisor"):
                    datos.update(divisor=True, n_divisor=otra.get("n_divisor"))
                    if subir:
                        subir = False  # ya se vio donde empiezan: ahora hacia abajo, por si falta el final
                        sin_novedad = 0
                        continue
                sin_novedad = sin_novedad + 1 if len(juntos) == antes else 0
                if sin_novedad >= 2:
                    break  # arriba del todo sin aviso, o abajo del todo: ya no hay mas
            datos["mensajes"] = juntos[-max(maximo, int(datos.get("n_divisor") or 0)):]
            log.info("[whatsapp] %s: %d mensajes nuevos leidos (aviso dice %s)", chat, len(datos["mensajes"]),
                     datos.get("n_divisor") or "?")
        if transcribir is not None:
            await self._oir_notas(chat, datos["mensajes"], transcribir, max_audios)
        return datos

    async def _oir_notas(self, chat: str, mensajes: list[dict], transcribir, max_audios: int):
        """Las notas de voz, soltando WhatsApp entre una y otra: con 20 notas, "¿que me escribio Ana?" esperaba a la ultima."""
        fallidas = self.__dict__.setdefault("_fallidas", {})
        orden = [m.get("id") or "" for m in mensajes]
        for m in [m for m in mensajes if m["tipo"] == "nota de voz"][-max_audios:]:
            ident = m.get("id") or ""
            if ident and time.time() - fallidas.get(ident, 0) < 6 * 3600:
                # ya fallo hace poco: no se vuelve a intentar cada pocos minutos (cada intento tenia
                # WhatsApp ocupado ~45 s y lo demas esperaba)
                m["texto"] = "(nota de voz que no se pudo escuchar)"
                continue
            gastado = 0.0
            for intento in range(3):
                try:
                    async with self._lock:
                        p = await self._vinculado()
                        if self._abierto != chat and not ident:
                            break  # sin su id no se sabe cual era: mejor sin escuchar que la de otro
                        inicio, self._paso = time.monotonic(), "abriendo el chat"
                        try:
                            pcm = await asyncio.wait_for(
                                self._audio_de_nota(p, chat, ident, (m.get("cuando", ""), m.get("de", "")), orden, intento),
                                self.TOPE_NOTA - gastado)
                        except asyncio.TimeoutError:
                            gastado = self.TOPE_NOTA
                            with contextlib.suppress(Exception):  # cortado a medias: que no siga sonando
                                await asyncio.wait_for(p.evaluate(JS_CALLAR), 3)
                            raise ErrorWhatsApp(f"la nota de voz paso su tope de tiempo ({self._paso})") from None
                        finally:
                            gastado += time.monotonic() - inicio
                    m["texto"] = (await transcribir(pcm)).strip()  # ya sin tener WhatsApp ocupado
                    break
                except Exception as e:
                    # de un error de Playwright, solo la primera linea: las demas copian la pagina (con nombres)
                    que = _sin_ids(str(e) if isinstance(e, ErrorWhatsApp) else str(e).split("\n", 1)[0])
                    if intento == 2 or gastado >= self.TOPE_NOTA:
                        log.warning("[whatsapp] no pude escuchar una nota de voz: %s", que[:420])
                        if ident:
                            fallidas[ident] = time.time()
                            if len(fallidas) > 500:
                                fallidas.clear()
                        break
                    log.info("[whatsapp] nota de voz (intento %d): %s", intento + 1, que[:200])

    async def _audio_de_nota(self, p, chat: str, ident: str, firma: tuple, orden: list, intento: int) -> bytes:
        """Un intento, con el candado tomado: vuelve al chat si hace falta y saca el audio."""
        if self._abierto != chat:  # mientras tanto se leyo otro chat
            from playwright.async_api import Error as ErrorPagina
            try:
                await self._abrir_chat(p, chat)
            except (ErrorWhatsApp, ErrorPagina):
                raise ErrorWhatsApp("no pude volver a abrir el chat de la nota") from None  # el error lleva su nombre
            await p.wait_for_timeout(1500)
        elif intento:
            # WhatsApp redibuja la lista al cargar: la fila se busca otra vez
            await p.wait_for_timeout(700)
        self._orden = orden
        return await self._escuchar(p, ident, firma)

    async def _rueda(self, p, cuanto: int, espera: int = 600):
        """Desplaza la lista de mensajes del chat abierto, como con la rueda del mouse."""
        with contextlib.suppress(Exception):
            caja = await p.locator("#main").bounding_box()
            await p.mouse.move(caja["x"] + caja["width"] / 2, caja["y"] + caja["height"] / 2)
            await p.mouse.wheel(0, cuanto)
        await p.wait_for_timeout(espera)

    _BOTONES = "#side button, #side [role='tab'], #side [role='button'], [role='tablist'] button, [role='tab']"

    async def _filtro(self, p, nombre: str) -> bool:
        """Toca un filtro de la lista ("Groups 4", "All"...). True si lo encontro."""
        b = p.locator(self._BOTONES).filter(has_text=re.compile(rf"^\s*({nombre})\s*\d*\s*$", re.I)).first
        if not await b.count():
            return False
        self._filtrado = not nombre.startswith("All")  # antes del clic: si se corta a medias, igual se deshace
        await _clic(b)
        await p.wait_for_timeout(1200)
        return True

    async def _todos(self, p):
        """Quita el filtro "Grupos" si quedo puesto: con el, los chats directos no aparecen."""
        if self._filtrado:
            with contextlib.suppress(Exception):
                await self._filtro(p, "All|Todos")

    async def chats_de_grupos(self, dejar_filtro: bool = False) -> list[dict]:
        """Tus grupos, con el filtro "Grupos" de la lista de WhatsApp (no abre ningun chat). Si no aparece ese
        filtro, se adivina por la lista. dejar_filtro: la lista queda mostrando solo grupos (asi estan a mano)."""
        async with self._lock:
            p = await self._vinculado()
            dejar = False
            try:
                if await self._filtro(p, "Groups|Grupos"):
                    lista = await p.evaluate(JS_CHATS) or []
                    for c in lista:
                        c["grupo"] = True
                    dejar = dejar_filtro
                    return lista
            finally:  # tambien si se acabo el tiempo a la mitad
                if not dejar:
                    await self._todos(p)
            log.info("[whatsapp] no vi el filtro Grupos: los adivino por la lista")
            return [c for c in (await p.evaluate(JS_CHATS) or []) if c.get("grupo")]

    async def grupos_no_leidos(self, transcribir=None, max_grupos: int = 8, segundos: int = 240,
                               max_audios: int = 20, lista: list[dict] | None = None) -> list[dict]:
        """Lo que no has leido en tus grupos (con los audios). Los grupos con mas mensajes primero.
        lista: los grupos ya vistos con chats_de_grupos (asi no se vuelve a mirar la lista)."""
        import time
        if lista is None:
            lista = await self.chats_de_grupos(dejar_filtro=True)
        lista = [c for c in lista if c.get("sin_leer")]
        lista.sort(key=lambda c: -int(c.get("sin_leer") or 0))
        inicio, out = time.monotonic(), []
        try:
            for c in lista[:max_grupos]:
                if time.monotonic() - inicio > segundos:
                    break
                try:
                    d = await self.no_leidos(c["nombre"], transcribir, maximo=max(int(c.get("sin_leer") or 0), 10),
                                             max_audios=max_audios)
                except Exception as e:
                    log.info("[whatsapp] grupo %s: %s", c["nombre"], str(e)[:200])
                    continue
                if d.get("mensajes"):
                    d["chat"] = c["nombre"]  # el nombre de la lista (el encabezado a veces trae los participantes)
                    d["sin_leer"] = c.get("sin_leer")
                    out.append(d)
        finally:
            with contextlib.suppress(Exception):
                async with self._lock:
                    p = await self._vinculado()
                    self._abierto = ""
                    with contextlib.suppress(Exception):
                        await p.keyboard.press("Escape")
                    await self._filtro(p, "All|Todos")
        return out

    async def _titulos(self, p) -> tuple[list, list[str]]:
        """El nombre de cada fila de la lista (el primer titulo; el segundo es la vista previa del mensaje)."""
        filas = p.locator("#pane-side [role='listitem'], #pane-side [role='row']")
        sitios, nombres = [], []
        for i in range(min(await filas.count(), 60)):
            t = filas.nth(i).locator("span[title]").first
            if await t.count():
                sitios.append(t)
                nombres.append(await t.get_attribute("title") or "")
        return sitios, nombres

    async def _abrir_chat(self, p, chat: str):
        self._abierto = ""
        # 1) si esta en la lista visible con ese mismo nombre, clic en esa fila
        sitios, nombres = await self._titulos(p)
        iguales = [t for t, n in zip(sitios, nombres, strict=True) if plano(n) == plano(chat)]
        if iguales:
            with contextlib.suppress(Exception):
                await iguales[0].scroll_into_view_if_needed(timeout=3000)
            await _clic(iguales[0])
            self._abierto = chat
            return
        # 2) si no, el buscador de WhatsApp (escribe como una persona), que mira en todos los chats
        caja = p.locator("#side [contenteditable='true'], #side input[type='text'], #side [role='textbox'], "
                         "#side input[aria-label*='Search' i]").first
        await caja.click(timeout=10000)
        await p.keyboard.press("Control+A")
        await p.keyboard.type(chat, delay=70)
        await p.wait_for_timeout(1800)
        try:
            sitios, nombres = await self._titulos(p)
            cual = elegir_chat(nombres, chat)
            if cual is None:
                raise ErrorWhatsApp(f"no encontre el chat '{chat}' en WhatsApp")
            await _clic(sitios[cual])
            self._abierto = chat
        finally:
            await p.keyboard.press("Escape")

    async def diagnostico(self) -> dict:
        """Solo para ajustar el codigo (desde la misma PC): que ve el navegador."""
        p = await self._pagina()
        return {"estado": await self.estado(), "url": p.url,
                "chats": (await p.evaluate(JS_CHATS) or [])[:3],
                "html_lista": await p.evaluate("() => (document.querySelector('#pane-side')||{}).outerHTML?.slice(0, 4000)"),
                "html_chat": await p.evaluate("() => (document.querySelector('#main')||{}).outerHTML?.slice(-6000)")}


class GruposDelDia:
    """Lo de tus grupos de hoy, guardado en la PC (sobrevive reinicios): el resumen de la manana y lo que se
    fue leyendo despues. Asi "¿que se hablo en mis grupos?" contesta al instante y solo busca lo nuevo
    (abrir un grupo en WhatsApp lo marca como leido, asi que lo leido se queda aqui)."""

    MAX_NUEVOS = 12000  # caracteres de "lo nuevo" que se guardan (lo mas reciente)
    VERIFICAR_CADA = 1800  # s entre comprobaciones en internet de lo que se dijo en tus grupos

    def __init__(self, wa, ruta):
        self.wa = wa
        self.ruta = ruta
        self._fondo: asyncio.Task | None = None
        self.verificar = None  # async fn(texto) -> lista: comprueba en internet los datos de lo nuevo (proactivo)
        self._por_verificar: list[str] = []
        self._ultima_verificacion = -1e9
        self._verificando: set = set()
        self._ultima_lectura = 0.0  # cuando termino la ultima lectura de fondo (monotonic)
        self.ideas = None  # async fn(esperar) -> str | None: lo nuevo ya resumido por ideas (proactivo)
        self.al_leer = None  # fn(grupos): lo nuevo de tus grupos, para juzgar si algo te toca a ti (proactivo)

    def _hoy(self) -> dict:
        import json
        from datetime import date
        hoy = date.today().isoformat()
        try:
            d = json.loads(self.ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if d.get("fecha") != hoy:
            d = {"fecha": hoy, "resumen": "", "hora": "", "nuevos": []}
        return d

    def _guardar(self, d: dict):
        import json
        with contextlib.suppress(OSError):
            self.ruta.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")

    def guardar_resumen(self, texto: str):
        from datetime import datetime
        d = self._hoy()
        d.update(resumen=(texto or "").strip(), hora=datetime.now().strftime("%H:%M"), nuevos=[])
        self._guardar(d)

    def guardar_verificados(self, verificados: list[dict]):
        d = self._hoy()
        d["verificados"] = (d.get("verificados") or []) + verificados
        self._guardar(d)

    MAX_PENDIENTES = 800  # mensajes leidos de fondo que esperan al resumen (los mas recientes)

    def _ruta_pendientes(self) -> Path:
        return self.ruta.with_name("grupos_pendientes.json")

    def pendientes(self) -> list[dict]:
        """Lo leido de fondo desde el ultimo resumen, ENTERO (con fecha que pase la medianoche). Al leer de fondo se
        abre el grupo y WhatsApp lo marca como leido: sin esto, el resumen de la manana ya no encontraba nada."""
        import json
        with contextlib.suppress(OSError, ValueError):
            return json.loads(self._ruta_pendientes().read_text(encoding="utf-8")).get("grupos") or []
        return []

    def _guardar_pendientes(self, grupos: list[dict]):
        import json
        juntos: dict[str, list] = {}
        vistos = set()
        for g in grupos:
            for m in g.get("mensajes") or []:
                clave = (g["chat"], m.get("cuando", ""), m.get("texto", ""))
                if clave not in vistos:
                    vistos.add(clave)
                    juntos.setdefault(g["chat"], []).append(
                        {k: m.get(k, "") for k in ("cuando", "de", "texto", "tipo")})
        total = sum(len(v) for v in juntos.values())
        while total > self.MAX_PENDIENTES:  # se van primero los mas viejos del grupo mas lleno
            mas = max(juntos, key=lambda k: len(juntos[k]))
            juntos[mas].pop(0)
            total -= 1
        with contextlib.suppress(OSError):
            self._ruta_pendientes().write_text(json.dumps(
                {"grupos": [{"chat": k, "mensajes": v} for k, v in juntos.items() if v]}, ensure_ascii=False),
                encoding="utf-8")

    def limpiar_pendientes(self):
        with contextlib.suppress(OSError):
            self._ruta_pendientes().unlink()

    def _agregar(self, grupos: list[dict]):
        from datetime import datetime
        if not grupos:
            return
        with contextlib.suppress(Exception):
            self._guardar_pendientes(self.pendientes() + [g for g in grupos if g.get("mensajes")])
        d = self._hoy()
        nuevo = formatear_grupos(grupos, 8000)
        d["nuevos"].append({"hora": datetime.now().strftime("%H:%M"), "texto": nuevo})
        if self.al_leer is not None:
            with contextlib.suppress(Exception):
                self.al_leer(grupos)
        if self.verificar is not None:  # lo de hechos que se dijo se comprueba en internet de fondo
            # como mucho cada 30 min y con todo lo nuevo junto: antes era a cada lectura (cada 3 min), y eso
            # saturaba los buscadores y la cuota por minuto de los modelos gratis
            self._por_verificar.append(nuevo)
            if not self._verificando and time.monotonic() - self._ultima_verificacion >= self.VERIFICAR_CADA:
                texto = "\n\n".join(self._por_verificar)[-8000:]
                self._por_verificar.clear()
                self._ultima_verificacion = time.monotonic()
                with contextlib.suppress(RuntimeError):
                    t = asyncio.get_running_loop().create_task(self.verificar(texto))
                    self._verificando.add(t)
                    t.add_done_callback(self._verificando.discard)
        while len(d["nuevos"]) > 1 and sum(len(n["texto"]) for n in d["nuevos"]) > self.MAX_NUEVOS:
            d["nuevos"].pop(0)
        self._guardar(d)

    async def para_leer(self, transcribir=None, segundos: int = 75) -> str | None:
        """El resumen listo para mostrar tal cual, sin pasar por otro modelo. None: no hay ideas, que conteste el modelo."""
        crudo = await self.al_dia(transcribir, segundos=segundos)
        ideas = await self.ideas(False) if self.ideas is not None and self._con_ideas else None
        if ideas is None or "sin abrir todavia" in crudo:
            return None
        d = self._hoy()
        partes = [d.get("resumen") or "", f"🕐 {'Después de las ' + d['hora'] if d.get('resumen') else 'Hoy'}:\n{ideas}" if ideas else ""]
        return "\n\n".join(x for x in partes if x) or "Nada que valga la pena en tus grupos hoy."

    def _componer(self, d: dict, pendientes: list[dict], ideas: str | None = None) -> str:
        partes = []
        if d.get("resumen"):
            partes.append(f"Resumen de esta manana ({d['hora']}), ya hecho:\n{d['resumen']}")
        if d.get("verificados") and "Comprobado en internet" not in d.get("resumen", ""):
            from .proactivo import formatear_verificados
            partes.append(formatear_verificados(d["verificados"]))
        if ideas:
            partes.append("Ideas de lo que se hablo despues (ya resumido):\n" + ideas)
        for n in d.get("nuevos", []) if ideas is None else []:
            partes.append(f"Lo que se leyo despues, a las {n['hora']}:\n{n['texto']}")
        if pendientes:
            partes.append("Grupos con mensajes nuevos sin abrir todavia (solo la vista previa del ultimo mensaje; "
                          "dile que ya los estas revisando a fondo):\n" + formatear_chats(pendientes))
        elif partes:
            partes.append("No hay nada nuevo sin leer en sus grupos desde entonces.")
        return "\n\n".join(partes)

    _con_ideas = False

    async def al_dia(self, transcribir=None, rapido: bool = False, segundos: int = 60, crudo: bool = False) -> str:
        """Lo de tus grupos, resumido por ideas; con crudo (preguntas por algo en concreto), tambien los mensajes."""
        return await self._al_dia(transcribir, rapido, segundos, crudo)

    async def _ideas(self, rapido: bool, crudo: bool) -> str | None:
        self._con_ideas = False
        if crudo or self.ideas is None:
            return None
        with contextlib.suppress(Exception):
            r = await self.ideas(not rapido)
            self._con_ideas = r is not None
            return r
        return None

    async def _al_dia(self, transcribir, rapido: bool, segundos: int, crudo: bool) -> str:
        """El contexto para contestar. rapido (en llamada): no abre grupos; usa lo guardado y la vista previa de
        la lista (~2 s) y abre lo nuevo de fondo para la siguiente pregunta."""
        import time
        d = self._hoy()
        inicio = time.monotonic()
        if self._fondo is not None and not self._fondo.done() and not rapido:
            # ya se esta leyendo de fondo: se espera a que termine (no se contesta con vistas previas)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(self._fondo), segundos)
            d = self._hoy()
        ocupado = self._fondo is not None and not self._fondo.done()
        lista = []
        if not ocupado:
            try:
                lista = [c for c in await asyncio.wait_for(self.wa.chats_de_grupos(), 8 if rapido else 20)
                         if c.get("sin_leer")]
            except Exception as e:
                log.info("[whatsapp] lista de grupos: %s", str(e)[:200])
        if rapido:
            if lista:
                self._fondo = asyncio.create_task(self._leer_de_fondo(transcribir, lista))
            hay = d.get("resumen") or d.get("nuevos") or lista
            return self._componer(d, lista, await self._ideas(True, crudo)) if hay else ""
        if lista:
            resta = max(20, segundos - int(time.monotonic() - inicio))
            grupos = await self.wa.grupos_no_leidos(transcribir, max_grupos=8, segundos=resta, lista=lista)
            self._agregar(grupos)
            d = self._hoy()
            sin_abrir = [c for c in lista if c["nombre"] not in {g["chat"] for g in grupos}]
            if sin_abrir:  # lo que no alcanzo, de fondo: para la siguiente pregunta
                self._fondo = asyncio.create_task(self._leer_de_fondo(transcribir, sin_abrir))
            return self._componer(d, sin_abrir, await self._ideas(False, crudo))
        return self._componer(d, [], await self._ideas(False, crudo))

    async def programar(self, transcribir_de=None):
        """Cada pocos minutos lee de fondo los grupos con mensajes nuevos y los guarda. Asi, cuando preguntas por
        tu WhatsApp, ya esta todo leido y el resumen sale en segundos (antes abria cada grupo en ese momento).
        Ojo: abrir un grupo en WhatsApp Web lo marca como leido tambien en tu telefono."""
        await asyncio.sleep(90)  # que el navegador termine de arrancar
        while True:
            conf = self.wa.conf
            try:
                if conf.get("activo") and conf.get("leer_de_fondo", True) and (
                        self._fondo is None or self._fondo.done()):
                    lista = [c for c in await asyncio.wait_for(self.wa.chats_de_grupos(), 30) if c.get("sin_leer")]
                    if lista:
                        log.info("[whatsapp] de fondo: %d grupo(s) con mensajes nuevos", len(lista))
                        transcribir = transcribir_de() if transcribir_de else None
                        self._fondo = asyncio.create_task(self._leer_de_fondo(transcribir, lista))
                        await asyncio.shield(self._fondo)
                    else:
                        import time
                        self._ultima_lectura = time.monotonic()  # nada nuevo: lo guardado esta al dia
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("[whatsapp] lectura de fondo: %s", str(e)[:200])
            await asyncio.sleep(max(3, int(conf.get("leer_cada_min", 10))) * 60)

    async def _leer_de_fondo(self, transcribir, lista):
        import time
        try:
            self._agregar(await self.wa.grupos_no_leidos(transcribir, max_grupos=6, segundos=150, lista=lista))
            self._ultima_lectura = time.monotonic()
        except Exception as e:
            log.info("[whatsapp] grupos de fondo: %s", str(e)[:200])

    def leido_hace_poco(self, segundos: int = 300) -> bool:
        """La lectura de fondo paso hace poco: lo guardado esta al dia y se puede contestar al instante."""
        import time
        return bool(self._ultima_lectura) and time.monotonic() - self._ultima_lectura < segundos


def formatear_chats(lista: list[dict]) -> str:
    if not lista:
        return "No hay chats."
    return "\n".join(f"- {c['nombre']}" + (f" ({c['sin_leer']} sin leer)" if c.get("sin_leer") else "")
                     + (f" [{c['hora']}]" if c.get("hora") else "") + (f": {c['vista']}" if c.get("vista") else "")
                     for c in lista)


# Como quiere el usuario que le cuenten lo que no ha leido: hablado, por ideas, sin quien dijo que.
RESUMEN_HABLADO = (
    "Ponlo al dia como alguien que ya leyo todo y se lo cuenta en voz, en 20 a 40 segundos: solo las ideas, "
    "noticias y datos valiosos que se dijeron desde la ultima vez que entro, juntados por tema (no chat por chat "
    "ni persona por persona). En prosa corrida, sin listas, vinetas, negritas ni titulos; sin decir quien dijo "
    "que, sin nombres de grupos salvo que haga falta para entender, sin numeros de telefono, sin citas textuales "
    "y sin sugerirle 'acciones posibles'. Hablale de tu, directo a el ('te pidieron...', no 'le pidieron' ni "
    "'el usuario'). OJO: lo que otra persona del grupo conto de SU caso (su jueza, su corte, su cita) es de esa "
    "persona, nunca del usuario: dilo como 'alguien en el grupo conto que su jueza...', jamas 'tu jueza'. "
    "Si alguien le pidio algo directamente a el, dilo primero en una frase. "
    "Un dato de hechos (noticia, ley, tramite, fecha oficial, precio) que no este comprobado en internet dilo como "
    "'se comento en un grupo, sin confirmar'; si esta comprobado, di si es cierto o falso y de que fuente. "
    "Cada idea tiene que dejarle algo: que paso, que se aprende o que cambia; no enumeres mensajes. Maximo 5 ideas y unas 130 palabras en total, lo que mas le sirve primero. "
    "No cuentes rumores ni videos compartidos, a quien solo le toca esperar, ni un mensaje directo que no le pide nada. Conserva los tiempos, "
    "requisitos, fechas y como termino cada cosa. "
    "Ignora saludos, cadenas, mensajes motivacionales, memes, stickers, publicidad, preguntas que nadie contesto y gente "
    "que solo dice que tambien espera. Si no hubo nada valioso, "
    "dilo en una frase. Para leer quien dijo que, el entra al chat.")

_TELEFONO = re.compile(r"^\+?[\d\s().-]{7,}$")


def formatear_grupos(grupos: list[dict], max_chars: int = 14000, autores: bool = False) -> str:
    """Para el modelo: cada grupo con sus mensajes sin leer; las notas de voz ya transcritas.
    max_chars: tope total (cabe en los modelos rapidos gratis); de cada grupo se quedan los mas recientes.
    autores: para el resumen no hace falta quien dijo que (y asi no se cuelan numeros de telefono)."""
    if not grupos:
        return "No hay mensajes sin leer en tus grupos de WhatsApp."
    partes = []
    por_grupo = max(1500, max_chars // len(grupos))
    for g in grupos:
        cab = f"## Grupo: {g['chat']} ({len(g['mensajes'])} mensajes sin leer)"
        cuerpo = []
        for m in g["mensajes"]:
            if m["tipo"] == "nota de voz":
                texto = f"[nota de voz] {m['texto']}" if m["texto"] else "[nota de voz que no se pudo escuchar]"
            else:
                texto = m["texto"] or f"[{m['tipo']}]"
            de = m.get("de") or ""
            de = "alguien" if _TELEFONO.match(de) else de
            cuerpo.append(f"- {m['cuando']} {de}: {texto[:700]}" if autores and de else f"- {m['cuando']} {texto[:700]}")
        usado, quedan = 0, []
        for linea in reversed(cuerpo):  # de lo mas nuevo hacia atras, hasta llenar su parte
            if usado + len(linea) > por_grupo:
                quedan.append("- (hay mensajes mas viejos que no caben aqui)")
                break
            quedan.append(linea)
            usado += len(linea)
        partes.append("\n".join([cab] + list(reversed(quedan))))
    return "\n\n".join(partes)


def formatear_mensajes(d: dict) -> str:
    lineas = [f"Chat de WhatsApp: {d.get('chat', '')}"]
    for m in d.get("mensajes", []):
        cuerpo = m["texto"] if m["texto"] else f"[{m['tipo']}]"
        lineas.append(f"- {m['cuando']} {m['de']}: {cuerpo}")
    return "\n".join(lineas)


"""El navegador del celular: cuando una pagina le pone "no soy un robot" al navegador oculto de la PC, Halo sigue en
una pagina de verdad dentro de la app del celular (puesta detras de la pantalla), con las mismas reglas:
- nunca escribe contrasenas ni pulsa nada que pague o pida una tarjeta;
- acepta los avisos legales y de cookies (el usuario lo autorizo); lo que envia o borra algo pide su "si";
- si la pagina tambien ahi pide la verificacion de robot, NO se resuelve: se le dice al usuario.
Mismo formato y mismas acciones que navegar_web, asi el modelo no nota la diferencia.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse

from .navegador import _MIRAR_JS, AVISO, DINERO, PERMISO, PERMISO_DATO, RIESGO, con_datos, datos_de, formatear, lleva_dato

log = logging.getLogger("cerebro")

# hace las acciones en la pagina como una persona (escribir avisando a la pagina, pulsar, teclas)
_ACCIONES_JS = r"""
async (ACC) => {
  const espera = ms => new Promise(r => setTimeout(r, ms));
  const el = n => document.querySelector(`[data-halo-ref="${n}"]`);
  const poner = (e, v) => {
    const proto = e.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const d = Object.getOwnPropertyDescriptor(proto, 'value');
    e.focus(); d.set.call(e, v);
    e.dispatchEvent(new Event('input', {bubbles: true}));
    e.dispatchEvent(new Event('change', {bubbles: true}));
  };
  const tecla = (e, k, c) => {
    for (const t of ['keydown', 'keypress', 'keyup'])
      e.dispatchEvent(new KeyboardEvent(t, {key: k, code: k, keyCode: c, which: c, bubbles: true}));
  };
  const errores = [];
  let clics = false;
  for (const a of ACC) {
    try {
      if (a.escribir) {
        const e = el(a.escribir[0]); if (!e) throw 'no existe el campo ' + a.escribir[0];
        poner(e, String(a.escribir[1])); await espera(700);
      } else if (a.escribir_digitos) {
        let ch = String(a.escribir_digitos[1]).replace(/[^0-9a-z]/gi, '').split('');
        const refs = a.escribir_digitos[0];
        if (ch.length > refs.length) ch = ch.filter(c => /\d/.test(c));
        refs.forEach((n, i) => { const e = el(n); if (ch[i] === undefined) return; if (!e) throw 'no existe la casilla ' + n; poner(e, ch[i]); });
        await espera(300);
      } else if (a.elegir) {
        const e = el(a.elegir[0]); if (!e) throw 'no existe ' + a.elegir[0];
        const o = [...e.options].find(o => o.text.trim().toLowerCase() === String(a.elegir[1]).trim().toLowerCase());
        if (!o) throw 'no hay la opcion ' + a.elegir[1];
        e.value = o.value; e.dispatchEvent(new Event('change', {bubbles: true}));
      } else if (a.clic) {
        const e = el(a.clic); if (!e) throw 'no existe el boton ' + a.clic;
        e.scrollIntoView({block: 'center'}); e.click(); clics = true; await espera(1500);
      } else if (a.tecla) {
        const e = document.activeElement || document.body;
        tecla(e, a.tecla, {Enter: 13, Tab: 9, Escape: 27}[a.tecla] || 0); await espera(800);
      }
    } catch (x) { errores.push(String(x)); }
  }
  if (clics) await espera(3000);
  return errores;
}"""


def script(acciones: list, marcar: bool = False) -> str:
    """El JavaScript que corre el celular: hace las acciones, mira la pagina y manda todo de vuelta."""
    antes = ("try { (" + _MIRAR_JS + ")(); } catch (x) {} ") if marcar else ""  # numera los elementos primero
    return ("(async () => { " + antes + "let err = []; try { err = await (" + _ACCIONES_JS + ")(" +
            json.dumps(acciones) +
            "); } catch (x) { err = [String(x)]; } let d; try { d = (" + _MIRAR_JS + ")(); } catch (x) { "
            "d = {titulo: document.title, url: location.href, texto: (document.body || {}).innerText || '', "
            "items: [], marcos: ''}; } d.errores = err; HaloWeb.postMessage(JSON.stringify(d)); })();")


class NavegadorCelular:
    def __init__(self, telefono):
        self.telefono = telefono
        self.items: dict[int, dict] = {}
        self.url = ""
        self.pendiente: dict | None = None
        self.siempre: set[str] = set()
        self.aceptar_avisos = True
        self.aceptados: list[str] = []
        self.errores: list[str] = []        # lo que no se pudo hacer en la ultima pagina
        self.escritos: set[str] = set()     # aqui no se sabe cual si: la pagina solo cuenta lo que fallo
        self.confia = lambda host, datos: False  # ¿se puede escribir ahi un dato protegido sin preguntar? (herramientas)
        self.revelar = lambda texto: texto  # marcador -> valor real, solo al escribirlo en la pagina

    @property
    def disponible(self) -> bool:
        return self.telefono is not None and self.telefono.conectado and self.telefono._elegir("web") is not None

    async def _correr(self, url: str, acciones: list) -> str:
        r = await self.telefono.accion("web", espera=75, url=url or "", js=script(acciones, bool(url)))
        if not r.get("ok"):
            return f"No pude usar el navegador del celular: {r.get('detalle', 'sin respuesta')}"
        try:
            d = json.loads(r.get("datos") or "{}")
        except ValueError:
            return "El navegador del celular devolvio algo que no entiendo."
        self.url = d.get("url") or self.url
        self.items = {int(it["n"]): it for it in d.get("items") or [] if "n" in it}
        texto = formatear(d)
        self.errores = [str(e) for e in d.get("errores") or []][:4]
        if self.errores:
            texto += "\nNo se pudo: " + "; ".join(self.errores)
        if self.aceptados:
            texto = (f"(El usuario autorizo aceptar avisos legales por el: acepte {', '.join(self.aceptados)}. "
                     "Diselo en una linea.)\n" + texto)
            self.aceptados = []
        return "(Navegador del celular)\n" + texto

    async def navegar(self, url: str = "", acciones: list | None = None, permitidos: set[int] | None = None) -> str:
        permitidos = permitidos or set()
        self.errores = []
        if url:
            p = urllib.parse.urlparse(url)
            if p.scheme not in ("http", "https") or not p.hostname:
                return "Solo se abren direcciones http o https."
            self.items = {}
        elif not self.url:
            return "No hay ninguna pagina abierta en el celular: pasa la direccion en url."
        hechas = []
        pasos = [a for a in (acciones or [])[:24] if isinstance(a, dict)]
        for i, a in enumerate(pasos):
            if lleva_dato(a):
                if url or any("clic" in x or "tecla" in x for x in hechas):
                    # primero lo de antes, para saber en que sitio quedo la pagina de verdad
                    r = await self._correr(url, hechas)
                    if self.errores or not r.startswith("(Navegador del celular)"):
                        return r
                    url, hechas = "", []
                host = (urllib.parse.urlparse(self.url).hostname or "").lower()
                if not self.confia(host, datos_de([a])):
                    if hechas:
                        r = await self._correr("", hechas)
                        if self.errores or not r.startswith("(Navegador del celular)"):
                            return r
                    self.pendiente = {"url": self.url, "host": host, "faltan": pasos[i:]}
                    return PERMISO_DATO + host
                a = con_datos(a, self.revelar)
            if "escribir" in a:
                n = int((list(a["escribir"]) + [0])[0])
                if (self.items.get(n) or {}).get("tipo", "").lower() == "password":
                    return "No escribo contrasenas: el usuario tiene que iniciar sesion el mismo."
            if "clic" in a:
                n = int(a["clic"])
                texto = str((self.items.get(n) or {}).get("texto") or "")
                if DINERO.search(texto) or any(str(it.get("tipo", "")).startswith("cc-") for it in self.items.values()):
                    return f"No pulso '{texto[:60]}': mueve dinero o pide una tarjeta, y eso lo hace solo el usuario."
                host = (urllib.parse.urlparse(self.url).hostname or "").lower()
                ya = f"{host}|{' '.join(texto.lower().split())[:60]}" in self.siempre
                if self.aceptar_avisos and AVISO.match(texto):
                    ya = True
                    self.aceptados.append(f"«{texto.strip()[:40]}» en {host}")
                    log.info("[celular-web] acepte por el usuario el aviso «%s» en %s", texto.strip()[:40], host)
                if RIESGO.search(texto) and n not in permitidos and not ya:
                    if hechas:  # lo de antes si se hace (llenar), el boton espera su si
                        r = await self._correr(url, hechas)
                        if self.errores or not r.startswith("(Navegador del celular)"):
                            return r  # no se lleno: no se le pregunta por el boton como si estuviera listo
                        url = ""
                    self.pendiente = {"url": self.url, "ref": n, "texto": texto.strip()[:60]}
                    return PERMISO + texto.strip()[:60]
            hechas.append(a)
        return await self._correr(url, hechas)

    def clave_siempre(self) -> str | None:
        p = self.pendiente
        if not p:
            return None
        host = (urllib.parse.urlparse(p["url"]).hostname or "").lower()
        return f"{host}|{' '.join(p['texto'].lower().split())[:60]}"

    async def pulsar_permitido(self) -> str:
        p, self.pendiente = self.pendiente, None
        if not p:
            return "No habia nada esperando."
        ref = next((n for n, it in self.items.items()
                    if " ".join(str(it.get("texto", "")).lower().split()) == " ".join(p["texto"].lower().split())),
                   p["ref"])
        r = await self.navegar("", [{"clic": ref}], permitidos={ref})
        if self.errores or not r.startswith("(Navegador del celular)"):
            return f"No lo pude hacer: {('; '.join(self.errores) or r)[:300]}"
        texto = r.split("Texto:\n", 1)[-1].split("\nElementos", 1)[0].strip()
        texto = re.sub(r"\s+", " ", texto)[:700]
        return f"Listo, pulse «{p['texto']}». Ahora la pagina dice: {texto}"

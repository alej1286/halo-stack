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

from .navegador import (_COMUN_JS, _MIRAR_JS, NO_SE_QUE_ACTIVA, PERMISO, PERMISO_DATO, TECLAS, cambiado, clave, con_datos,
                        con_identidad, datos_de, decidir, decidir_enter, elegir_boton, formatear, identidad, lleva_dato,
                        no_pulso, referencias)

log = logging.getLogger("cerebro")

# hace las acciones en la pagina como una persona (escribir avisando a la pagina, pulsar, teclas)
# ERA: como se llamaba cada numero cuando se decidio; si al tocarlo se llama distinto, no se toca
_ACCIONES_JS = r"""
async (ACC, ERA) => {""" + _COMUN_JS + r"""
  const mismo = (n, e) => {
    if (ERA[n] !== undefined && nombre(e) !== ERA[n]) throw 'el elemento ' + n + ' ahora es otra cosa';
  };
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
        mismo(a.escribir[0], e);
        poner(e, String(a.escribir[1])); await espera(700);
      } else if (a.escribir_digitos) {
        let ch = String(a.escribir_digitos[1]).replace(/[^0-9a-z]/gi, '').split('');
        const refs = a.escribir_digitos[0];
        if (ch.length > refs.length) ch = ch.filter(c => /\d/.test(c));
        refs.forEach((n, i) => { const e = el(n); if (ch[i] === undefined) return; if (!e) throw 'no existe la casilla ' + n; mismo(n, e); poner(e, ch[i]); });
        await espera(300);
      } else if (a.elegir) {
        const e = el(a.elegir[0]); if (!e) throw 'no existe ' + a.elegir[0];
        mismo(a.elegir[0], e);
        const o = [...e.options].find(o => o.text.trim().toLowerCase() === String(a.elegir[1]).trim().toLowerCase());
        if (!o) throw 'no hay la opcion ' + a.elegir[1];
        e.value = o.value; e.dispatchEvent(new Event('change', {bubbles: true}));
      } else if (a.clic) {
        const e = el(a.clic); if (!e) throw 'no existe el boton ' + a.clic;
        mismo(a.clic, e);
        if (tarjeta()) throw 'la pagina pide una tarjeta: eso lo hace solo el usuario';
        e.scrollIntoView({block: 'center'}); e.click(); clics = true; await espera(1500);
      } else if (a.tecla) {
        const e = document.activeElement || document.body;
        tecla(e, a.tecla, {Enter: 13, Tab: 9, Escape: 27}[a.tecla] || 0); await espera(800);
      }
    } catch (x) { errores.push(String(x)); break; }  // lo demas contaba con ese paso
  }
  if (clics) await espera(3000);
  return errores;
}"""


def script(acciones: list, marcar: bool = False, era: dict | None = None) -> str:
    """El JavaScript que corre el celular: hace las acciones, mira la pagina y manda todo de vuelta."""
    antes = ("try { (" + _MIRAR_JS + ")(); } catch (x) {} ") if marcar else ""  # numera los elementos primero
    return ("(async () => { " + antes + "let err = []; try { err = await (" + _ACCIONES_JS + ")(" +
            json.dumps(acciones) + ", " + json.dumps(era or {}) +
            "); } catch (x) { err = [String(x)]; } let d; try { d = (" + _MIRAR_JS + ")(); } catch (x) { "
            "d = {titulo: document.title, url: location.href, texto: (document.body || {}).innerText || '', "
            "items: [], marcos: ''}; } d.errores = err; HaloWeb.postMessage(JSON.stringify(d)); })();")


class NavegadorCelular:
    def __init__(self, telefono):
        self.telefono = telefono
        self.items: dict[int, dict] = {}
        self.enter: dict | None = None      # lo que activaria Enter en la pagina
        self.tarjeta = False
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
        era = {n: self.items[n]["nombre"] for a in acciones for n in referencias(a) if "nombre" in self.items.get(n, {})}
        r = await self.telefono.accion("web", espera=75, url=url or "", js=script(acciones, bool(url), era))
        if not r.get("ok"):
            return f"No pude usar el navegador del celular: {r.get('detalle', 'sin respuesta')}"
        try:
            d = json.loads(r.get("datos") or "{}")
        except ValueError:
            return "El navegador del celular devolvio algo que no entiendo."
        self.url = d.get("url") or self.url
        self.items = {int(it["n"]): it for it in d.get("items") or [] if "n" in it}
        self.enter, self.tarjeta = d.get("enter"), bool(d.get("tarjeta"))
        texto = formatear(d)
        self.errores = [str(e) for e in d.get("errores") or []][:4]
        if self.errores:
            texto += "\nNo se pudo: " + "; ".join(self.errores)
        if self.aceptados:
            texto = (f"(El usuario autorizo aceptar avisos legales por el: acepte {', '.join(self.aceptados)}. "
                     "Diselo en una linea.)\n" + texto)
            self.aceptados = []
        return "(Navegador del celular)\n" + texto

    async def _abrir(self, url: str) -> str:
        """Abre la pagina y la mira: sin eso no se sabe que es cada numero."""
        p = urllib.parse.urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return "Solo se abren direcciones http o https."
        self.items = {}
        return await self._correr(url, [])

    def _juzgar(self, a: dict, enter: bool, host: str, permitidos: set[int]) -> tuple[str, str, int]:
        """Si se puede hacer esa accion: ("no", por que no, _), ("preguntar", como se llama el boton, su numero) o "pulsar"."""
        que, texto, n = "pulsar", "", 0
        if "escribir" in a and (self.items.get(int((list(a["escribir"]) + [0])[0])) or {}).get("tipo", "").lower() == "password":
            return "no", "No escribo contrasenas: el usuario tiene que iniciar sesion el mismo.", n
        if "clic" in a:
            n = int(a["clic"])
            if n not in self.items:  # sin saber que dice no se pulsa: podria ser de los que piden permiso
                return "no", f"No pulse el boton {n}: no esta entre los elementos de la pagina. Mirala otra vez.", n
            que, texto = decidir(self.items[n], self.tarjeta, host, self.siempre, n in permitidos, self.aceptar_avisos)
        elif enter:
            que, texto = decidir_enter(self.enter, self.tarjeta, self.items, host, self.siempre, self.aceptar_avisos)
            n = (self.enter or {}).get("n") or 0
        if que == "ciego":
            return "no", NO_SE_QUE_ACTIVA, n
        if que == "no":
            return "no", no_pulso(texto, enter), n
        if que == "aviso":
            self.aceptados.append(f"«{texto[:40]}» en {host}")
            log.info("[celular-web] acepte por el usuario el aviso «%s» en %s", texto[:40], host)
        return que, texto, n

    async def navegar(self, url: str = "", acciones: list | None = None, permitidos: set[int] | None = None) -> str:
        permitidos = permitidos or set()
        self.errores, self.escritos = [], set()
        pasos = [a for a in (acciones or [])[:24] if isinstance(a, dict)]
        r = await self._abrir(url) if url else ""
        if r and (not pasos or self.errores or not r.startswith("(Navegador del celular)")):
            return r
        if not self.url:
            return "No hay ninguna pagina abierta en el celular: pasa la direccion en url."
        visto = {n: identidad(it) for n, it in self.items.items()}  # lo que el modelo vio
        hechas, con_dato = [], set()

        async def adelantar(mirar: bool = False) -> str:
            """Hace lo que va hasta aqui y mira como quedo (con mirar, aunque no haya nada por hacer). "" si salio bien."""
            if not hechas and not mirar:
                return ""
            r = await self._correr("", list(hechas))
            if self.errores or not r.startswith("(Navegador del celular)"):
                return r
            self.escritos |= con_dato
            hechas.clear()
            return ""

        async def parar(porque: str) -> str:
            if mal := await adelantar():
                return mal
            r = await self._correr("", [])
            self.errores = [porque]
            return f"(Navegador del celular)\n{porque}\n{r.split(chr(10), 1)[-1]}"

        for i, a in enumerate(pasos):
            enter = "tecla" in a and str(a["tecla"]) == "Enter"
            # antes de un Enter, y despues de un clic o una tecla, hay que ver como quedo la pagina
            if enter or (("clic" in a or "escribir" in a or lleva_dato(a)) and any("clic" in x or "tecla" in x for x in hechas)):
                if mal := await adelantar(enter):  # el cursor pudo moverse desde la ultima vez que se miro
                    return mal
            host = (urllib.parse.urlparse(self.url).hostname or "").lower()
            original = a
            if lleva_dato(a):
                if not self.confia(host, datos_de([a])):
                    if mal := await adelantar():
                        return mal
                    self.pendiente = {"url": self.url, "host": host, "faltan": con_identidad(pasos[i:], visto)}
                    return PERMISO_DATO + host
                a = con_datos(a, self.revelar)
            if "tecla" in a and str(a["tecla"]) not in TECLAS:
                continue
            if mal := cambiado(a, visto, self.items, lleva_dato(original)):
                return await parar(mal)
            a = {k: v for k, v in a.items() if k != "_era"}
            que, texto, n = self._juzgar(a, enter, host, permitidos)
            if que == "no":
                return texto
            if que == "preguntar":  # lo de antes si se hace (llenar), el boton espera su si
                boton = self.items[n]
                if mal := await adelantar():
                    return mal  # no se lleno: no se le pregunta por el boton como si estuviera listo
                boton = next((it for it in self.items.values() if boton.get("id") and it.get("id") == boton["id"]), boton)
                self.pendiente = {"url": self.url, "ref": n, "texto": texto, "corte": i,
                                  "boton": boton if "nombre" in boton else None}
                return PERMISO + texto
            hechas.append(a)
            con_dato |= datos_de([original])
        return await self._correr("", hechas)

    def clave_siempre(self) -> str | None:
        p = self.pendiente
        if not p:
            return None
        host = (urllib.parse.urlparse(p["url"]).hostname or "").lower()
        return clave(host, p["texto"])

    async def pulsar_permitido(self) -> str:
        p, self.pendiente = self.pendiente, None
        if not p:
            return "No habia nada esperando."
        self.errores = []
        r = await self._correr("", [])  # como esta la pagina del celular ahora
        if not r.startswith("(Navegador del celular)"):
            return f"No lo pude hacer: {r[:300]}"
        ref, porque = elegir_boton(list(self.items.values()), p)
        if self.url != p["url"]:
            ref, porque = None, "en el celular ahora hay otra pagina"
        if ref is None:
            return f"No lo pude hacer: {porque}."
        r = await self.navegar("", [{"clic": ref, "_era": {ref: identidad(self.items[ref])}}], permitidos={ref})
        if self.errores or not r.startswith("(Navegador del celular)"):
            return f"No lo pude hacer: {('; '.join(self.errores) or r)[:300]}"
        texto = r.split("Texto:\n", 1)[-1].split("\nElementos", 1)[0].strip()
        texto = re.sub(r"\s+", " ", texto)[:700]
        return f"Listo, pulse «{p['texto']}». Ahora la pagina dice: {texto}"

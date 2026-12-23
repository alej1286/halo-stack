"""Consulta asistida en el celular: para paginas que le piden "no soy un robot" al navegador oculto de Halo.

La app abre la pagina dentro de Halo en el celular (un navegador de verdad, con el usuario delante), Halo llena los
datos y pulsa consultar; si aparece la verificacion, la hace el usuario. Despues Halo lee el resultado y lo explica.
Halo nunca resuelve ni esquiva la verificacion: la hace la persona.

Cada receta es el CUERPO de una funcion async de JavaScript (termina en return) que se corre en la pagina con
VALORES = {"a_number": "...", "nacionalidad": "..."}.
Se mandan desde la PC, asi se pueden corregir sin compilar la app.
"""
from __future__ import annotations

import re

# llena un campo de React (escribir el valor y avisar a la pagina como si se tecleara)
_UTIL = r"""
const halo_poner = (el, val) => {
  const d = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
  el.focus(); d.set.call(el, val);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
};
const halo_tecla = (el, key, code) => {
  for (const t of ['keydown', 'keyup'])
    el.dispatchEvent(new KeyboardEvent(t, {key, code: key, keyCode: code, which: code, bubbles: true}));
};
const halo_boton = (re) => [...document.querySelectorAll('button, input[type=submit]')]
  .find(b => re.test((b.innerText || b.value || '').trim()));
const halo_esperar = (ms) => new Promise(r => setTimeout(r, ms));
"""

RECETAS: dict[str, dict] = {
    "acis": {
        "nombre": "Corte de inmigración (EOIR · ACIS)",
        "url": "https://acis.eoir.justice.gov/en/",
        "host": "acis.eoir.justice.gov",
        "datos": ["a_number", "nacionalidad"],
        "llenar": _UTIL + r"""
return (async (V) => {
  const acepto = halo_boton(/^(i accept|acepto)$/i);
  if (acepto) { acepto.click(); await halo_esperar(800); }
  const cajas = [...document.querySelectorAll('input[type=number]')].slice(0, 9);
  const dig = String(V.a_number || '').replace(/\D/g, '');
  if (cajas.length < 9 || dig.length !== 9) return 'faltan casillas o el A-Number no tiene 9 digitos';
  for (let i = 0; i < 9; i++) { halo_poner(cajas[i], dig[i]); await halo_esperar(40); }
  const nac = [...document.querySelectorAll('input[type=text]')].find(e => e.offsetParent !== null);
  if (!nac) return 'no encontre el campo de nacionalidad';
  halo_poner(nac, String(V.nacionalidad || ''));
  await halo_esperar(900);
  halo_tecla(nac, 'Enter', 13);
  await halo_esperar(500);
  const elegido = document.body.innerText.match(/\b[A-Z][A-Z .'-]+ \([A-Z]{2}\)/);
  return elegido ? 'listo: ' + elegido[0] : 'no se pudo elegir la nacionalidad';
})(VALORES)""",
        "consultar": _UTIL + r"""
const b = halo_boton(/^submit$/i); if (!b) return 'sin boton'; b.click(); return 'pulsado';""",
        "pregunta": ("Este es el resultado de la consulta de la corte de inmigracion (EOIR, ACIS) que acabo de hacer "
                     "en mi celular. Explicame en palabras simples si tengo audiencia, cuando y donde, que significa "
                     "y que sigue:\n\n"),
    },
}


def lista() -> list[dict]:
    return [{"id": k, "nombre": r["nombre"], "url": r["url"], "host": r["host"]} for k, r in RECETAS.items()]


def para_host(host: str) -> str | None:
    host = (host or "").lower()
    return next((k for k, r in RECETAS.items() if host == r["host"] or host.endswith("." + r["host"])), None)


def candidatos_a_number(boveda) -> list[dict]:
    """Los A-Number de la boveda (9 digitos): el usuario elige el suyo en el celular (puede haber el de su familia)."""
    salida = []
    for x in boveda.lista():
        if x["categoria"] != "identidad" or not re.search(r"(?i)a[- ]?number|a#|n[uú]mero a|alien", x["titulo"]):
            continue
        v = boveda.valor(x["id"]) or ""
        d = re.sub(r"\D", "", v)
        if len(d) == 9 and d not in {c["valor"] for c in salida}:
            salida.append({"id": x["id"], "titulo": x["titulo"], "valor": d})
    return salida

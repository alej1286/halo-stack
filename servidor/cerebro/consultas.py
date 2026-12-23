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
        # el resultado ya salio (o un error de la pagina): se lee solo, sin que el usuario toque nada
        "listo_si": r"No case found|No se encontr|Next hearing|Pr[oó]xima audiencia|Hearing information|"
                    r"Informaci[oó]n de (la )?audiencia|Case status|Estado del caso|Court decision|Decisi[oó]n|"
                    r"Appeal|Apelaci[oó]n|Invalid|inv[aá]lido",
        "pregunta": ("Resultado de la consulta de la corte de inmigracion (EOIR, ACIS) que Halo acaba de hacer con mi "
                     "A-Number. Interpretalo junto con lo que sabes de mis casos (mis documentos y correos): tengo "
                     "caso o audiencia en la corte? cuando y donde? que significa para mi y que sigue? Contesta "
                     "directo, en pocas lineas.\n"
                     "Guia de ACIS (EOIR): ACIS solo muestra casos registrados en la corte de inmigracion. "
                     "'No case found for this A-Number' quiere decir que la corte no tiene un caso registrado con ese "
                     "A-Number, asi que no hay audiencia programada en la corte (por ejemplo, porque DHS todavia no "
                     "presento el Notice to Appear ante la corte). Si hay caso, ACIS muestra la proxima audiencia "
                     "(fecha, hora, juez y direccion de la corte) o la decision. Lo unico oficial son los documentos "
                     "de la corte.\n\nTexto de la pagina:\n"),
    },
}


def lista() -> list[dict]:
    return [{"id": k, "nombre": r["nombre"], "url": r["url"], "host": r["host"]} for k, r in RECETAS.items()]


def resumen_resultado(rid: str, texto: str) -> str:
    """Del texto de la pagina, lo que importa (sin menus ni pie): asi Halo no se distrae."""
    r = RECETAS.get(rid) or {}
    lineas = [x.strip() for x in (texto or "").splitlines() if x.strip()]
    if rid == "acis":
        utiles = [x for x in lineas if re.search(r["listo_si"], x, re.I) or re.search(
            r"(?i)hearing|audiencia|judge|juez|court address|direcci[oó]n|date|fecha|time|hora|decision|decisi|"
            r"appeal|apelac|\([A-Z]{2}\)$", x)]
        if utiles:
            return "\n".join(dict.fromkeys(utiles))[:3000]
    return "\n".join(lineas)[:4000]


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

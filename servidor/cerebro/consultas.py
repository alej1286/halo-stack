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
  if (dig.length !== 9) return 'el A-Number no tiene 9 digitos';
  if (cajas.length < 9) return 'esperando';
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
    "uscis": {
        "nombre": "Estado de casos en USCIS",
        "url": "https://egov.uscis.gov/",
        "host": "egov.uscis.gov",
        "datos": ["recibo"],
        "llenar": _UTIL + r"""
if (/just a moment|security verification/i.test(document.title + ' ' + document.body.innerText.slice(0, 300)))
  return 'esperando';
const visibles = [...document.querySelectorAll('input')].filter(e => e.offsetParent !== null &&
  !/hidden|checkbox|radio|submit|button/i.test(e.type));
const campo = visibles.find(e => /receipt|recibo/i.test([e.id, e.name, e.placeholder, e.getAttribute('aria-label'),
  (e.labels && e.labels[0] ? e.labels[0].innerText : '')].join(' '))) || visibles[0];
if (!campo) return 'esperando';
halo_poner(campo, String(VALORES.recibo || ''));
await halo_esperar(300);
return 'listo';""",
        "consultar": _UTIL + r"""
const b = halo_boton(/^(check status|consultar|verificar( el)? estado|check|submit|enviar|buscar)$/i);
if (b) { b.click(); return 'pulsado'; }
const f = document.querySelector('form'); if (f) { f.requestSubmit ? f.requestSubmit() : f.submit(); return 'enviado'; }
return 'sin boton';""",
        "listo_si": r"\b(Case|Card|Interview|Fingerprint|Biometrics|Notice|Fees?|Response|Decision|Document|Name|"
                    r"Appointment|Request)s?\b[^\n]{0,60}\b(Was|Were|Is|Has|Have)\b|Validation Error|not a valid|"
                    r"invalid|no es v[aá]lido|Caso (fue|ha sido|est[aá])",
        "pregunta": "",
        "guia": ("Guia de USCIS (Case Status Online): cada recibo muestra un titulo con el ultimo paso (por ejemplo "
                 "Case Was Received, Interview Was Scheduled, Request for Evidence Was Sent, Case Was Approved, "
                 "Case Was Transferred) y un parrafo con la fecha y lo que sigue. 'Validation Error' o 'not a valid' "
                 "quiere decir que USCIS no reconocio ese numero en esta herramienta (los de asilo o FOIA a veces no "
                 "salen)."),
    },
}

# recibos de USCIS: centros de servicio (EAC, WAC, LIN, SRC, NBC, MSC, IOE, YSC, TSC, VSC, CSC) y oficinas de
# asilo (Z..). Fuera quedan FOIA (NRC) y numeros de otras agencias (por ejemplo los del Notice to Appear)
RECIBO = re.compile(r"\b(?:EAC|WAC|LIN|SRC|NBC|MSC|IOE|YSC|TSC|VSC|CSC|Z[A-Z]{2})\d{10}\b")


def recibos(mem, cfg) -> list[dict]:
    """Numeros de recibo de USCIS que constan en su memoria (o los que el fijo en ajustes), con su tramite."""
    fijos = (cfg.datos.get("consultas") or {}).get("recibos")
    vistos: dict[str, str] = {}
    if fijos:
        return [{"recibo": r, "etiqueta": r} for r in fijos][:8]
    with mem._lock:
        filas = mem.db.execute("SELECT texto FROM recuerdos ORDER BY id DESC").fetchall()
    for (texto,) in filas:
        for m in RECIBO.finditer(texto or ""):
            n = m.group(0)
            if n in vistos:
                continue
            cerca = texto[max(0, m.start() - 80):m.end() + 40]
            forma = re.search(r"\bI-\d{3}[A-Z]?\b|\basilo\b|\bresidencia\b|\bparole\b", cerca, re.I)
            vistos[n] = f"{forma.group(0)} {n}" if forma else n
    return [{"recibo": n, "etiqueta": e} for n, e in vistos.items()][:8]


def pregunta(resultados: list[dict]) -> str:
    """Una sola pregunta para Halo con lo que importa de cada consulta y como entenderla."""
    partes, guias = [], []
    for r in resultados:
        rid = r.get("id")
        rec = RECETAS.get(rid) or {}
        if rid == "acis" and rec.get("pregunta"):
            guias.append(rec["pregunta"].split("Guia de ACIS", 1)[-1].split("Texto de la pagina")[0].strip())
        elif rec.get("guia") and rec["guia"] not in guias:
            guias.append(rec["guia"])
        partes.append(f"=== {r.get('etiqueta') or rec.get('nombre', rid)} ===\n{resumen_resultado(rid, r.get('texto', ''))}")
    return ("Resultado de la consulta en vivo que Halo acaba de hacer en las paginas oficiales (corte de inmigracion "
            "EOIR y/o USCIS). Interpretalo junto con lo que sabes de mis casos (documentos y correos): para cada "
            "tramite, en que estado esta, que significa para mi y que sigue; y si tengo caso o audiencia en la corte. "
            "Contesta directo y ordenado, sin mezclar tramites.\n"
            + "\n".join(f"Guia: {g}" for g in guias) + "\n\nResultados:\n" + "\n\n".join(partes))


def lista() -> list[dict]:
    return [{"id": k, "nombre": r["nombre"], "url": r["url"], "host": r["host"]} for k, r in RECETAS.items()]


def resumen_resultado(rid: str, texto: str) -> str:
    """Del texto de la pagina, lo que importa (sin menus ni pie): asi Halo no se distrae."""
    r = RECETAS.get(rid) or {}
    lineas = [x.strip() for x in (texto or "").splitlines() if x.strip()]
    if rid == "uscis":
        utiles = [x for x in lineas if re.search(r["listo_si"], x, re.I)]
        if utiles:
            i = lineas.index(utiles[0])
            return "\n".join(lineas[i:i + 4])[:1500]  # el titulo del estado y su parrafo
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


# ------------------------------------------------------------------ revision automatica (sin que el usuario pida)
def ajustes_auto(cfg) -> dict:
    c = cfg.datos.get("consultas") or {}
    # apagada por defecto: el usuario quiere que se revise solo cuando el lo pida (23/12/2026)
    return {"vigilar": c.get("vigilar", []), "cada_horas": float(c.get("cada_horas_auto", 24)),
            "ultima": float(c.get("ultima_auto") or 0), "pedida": float(c.get("pedida_auto") or 0)}


def toca(cfg, ahora: float) -> bool:
    a = ajustes_auto(cfg)
    return bool(a["vigilar"]) and ahora - a["ultima"] >= a["cada_horas"] * 3600 and ahora - a["pedida"] >= 2 * 3600


def comparar(cfg, resultados: list[dict]) -> tuple[list[dict], bool]:
    """Guarda lo ultimo visto de cada tramite y devuelve (lo que cambio, si es la primera vez)."""
    c = cfg.datos.setdefault("consultas", {})
    previos = c.setdefault("ultimos", {})
    primera = not previos
    cambios = []
    for r in resultados:
        clave = r.get("etiqueta") or r.get("id")
        resumen = resumen_resultado(r.get("id"), r.get("texto", ""))
        if previos.get(clave) != resumen:
            cambios.append(r)
        previos[clave] = resumen
    return cambios, primera

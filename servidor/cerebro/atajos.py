"""Ordenes simples que se resuelven al instante en la PC, sin modelo (respuesta en milisegundos):

- cuentas cortas ("cuanto es 17 por 23", "15% de 80") y horas o dias ("si salgo a las 5:40 y tardo 47 minutos..."),
- dias que faltan ("cuantos dias faltan para el 31 de enero", "para navidad"),
- ir a un lugar ("llevame a 123 Main St", "navega al aeropuerto"): abre Waze y Google Maps en el celular.
La hora y la fecha ya las contesta el reloj (asistente.hora_o_fecha). Todo lo demas sigue al modelo."""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from . import calculo
from .plazos import MESES, fechas

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
FIJAS = {"navidad": (12, 25), "nochebuena": (12, 24), "ano nuevo": (1, 1), "fin de ano": (12, 31),
         "dia de reyes": (1, 6), "san valentin": (2, 14), "dia de la independencia": (7, 4)}
PIDE_DIAS = re.compile(r"^(?:y\s+)?cuantos dias (?:faltan|quedan|hay) (?:para|hasta) (?:el |la )?(.+?)\??$")
PIDE_IR = re.compile(r"^(?:por favor\s+)?(?:llevame|ll[eé]vame|navega|navegar|ruta|direcciones|como llego|"
                     r"quiero ir|abre (?:waze|maps|google maps) (?:a|hacia|para))\s+(?:a|hacia|hasta|para)?\s*(.+?)\.?$")
# destinos que necesitan tu memoria (cual es tu casa, tu trabajo): esos los resuelve el modelo
NECESITA_MEMORIA = re.compile(r"^(?:la |el |mi |mis )?(casa|trabajo|oficina|escuela|daycare|guarderia|doctor|"
                              r"medico|abogad[ao]|banco|casa de .+)$")


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"[¿?¡!]", "", t).strip()


def cuenta(pregunta: str) -> str | None:
    """Una cuenta o una hora/dia calculado, si la pregunta es solo eso (corta)."""
    if len(pregunta) > 90:
        return None
    r = calculo.resolver(pregunta) or calculo.tiempo(pregunta)
    return f"{r}." if r and not r.endswith(".") else r


def _fecha_de(texto: str, hoy: date) -> date | None:
    t = _plano(texto)
    for nombre, (m, d) in FIJAS.items():
        if t.startswith(nombre) or t == f"el {nombre}":
            f = date(hoy.year, m, d)
            return f if f >= hoy else date(hoy.year + 1, m, d)
    if (fs := fechas(t)):
        return fs[0]
    m = re.match(r"(\d{1,2}) de (" + "|".join(MESES) + r")\b", t)
    if m:
        with_year = date(hoy.year, MESES.index(m.group(2)) + 1, int(m.group(1)))
        return with_year if with_year >= hoy else date(hoy.year + 1, with_year.month, with_year.day)
    m = re.match(r"(\d{1,2})/(\d{1,2})$", t)
    if m:
        try:
            f = date(hoy.year, int(m.group(2)), int(m.group(1)))
            return f if f >= hoy else date(hoy.year + 1, f.month, f.day)
        except ValueError:
            return None
    return None


def dias_faltan(pregunta: str, hoy: date | None = None) -> str | None:
    hoy = hoy or date.today()
    m = PIDE_DIAS.match(_plano(pregunta))
    if not m:
        return None
    f = _fecha_de(m.group(1), hoy)
    if f is None:
        return None
    n = (f - hoy).days
    cuando = f"{DIAS[f.weekday()]} {f.day} de {MESES[f.month - 1]} de {f.year}"
    if n == 0:
        return f"Es hoy ({cuando})."
    if n < 0:
        return f"Ya pasó: fue hace {-n} días ({cuando})."
    return f"Falta {n} día ({cuando})." if n == 1 else f"Faltan {n} días ({cuando})."


def destino(pregunta: str) -> str | None:
    """El lugar de "llevame a ..." si se puede abrir tal cual (no "a casa": eso lo sabe tu memoria)."""
    p = (pregunta or "").strip().rstrip("?.!")
    m = PIDE_IR.match(_plano(p))
    if not m:
        return None
    lugar = m.group(1).strip()
    if len(lugar) < 3 or NECESITA_MEMORIA.match(lugar) or re.search(r"\b(mi|mis|tu|su)\b", lugar):
        return None
    # el lugar tal como lo escribiste (con mayusculas y acentos), no la version sin acentos
    i = _plano(p).find(lugar)
    return p[i:i + len(lugar)].strip() if i >= 0 and len(p) == len(_plano(p)) else lugar


# "cuantos seguros sociales tengo guardados?", "que pasaportes tengo guardados": se cuenta en la boveda (solo titulos,
# nunca valores) al instante. Antes iba al modelo y tardaba hasta 80 s en algo que es contar.
_TIPOS_BOVEDA = {  # (plural, singular, femenino): (lo que pide, como se llama el titulo o None = por categoria)
    ("números de seguro social", "número de seguro social", False):
        (r"seguros? social(?:es)?|ssn|social security", r"seguro social|ssn|social security"),
    ("pasaportes", "pasaporte", False): (r"pasaportes?", r"pasaporte"),
    ("A-Numbers", "A-Number", False): (r"a-?numbers?|numeros? a|alien numbers?", r"a-?number|alien"),
    ("licencias", "licencia", True): (r"licencias?(?: de conducir)?|driver licenses?", r"licencia|driver"),
    ("tarjetas", "tarjeta", True): (r"tarjetas?", None),
    ("cuentas", "cuenta", True): (r"cuentas?(?: de banco| bancarias?)?", None),
    ("claves", "clave", True): (r"claves|contrasenas|passwords", None),
}
_CAT = {"tarjetas": "tarjeta", "cuentas": "cuenta", "claves": "contrasena"}
PIDE_BOVEDA = re.compile(r"^(?:y\s+)?(cuant[oa]s|que|cuales)\s+(?:numeros? de\s+)?(.+?)\s+(?:tengo|hay|tienes)"
                         r"(?:\s+(?:guardad[oa]s|en la boveda|protegid[oa]s))+$")


def boveda_cuantos(pregunta: str, lista: list[dict]) -> str | None:
    p = _plano(pregunta)
    m = PIDE_BOVEDA.match(p)
    if not m or len(p) > 80:
        return None
    que = m.group(2)
    for (plural, singular, fem), (pide, titulo) in _TIPOS_BOVEDA.items():
        if not re.fullmatch(rf"(?:los |las |mis )?(?:{pide})", que):
            continue
        hallados = [x["titulo"] for x in lista
                    if (titulo and re.search(titulo, _plano(x.get("titulo", ""))))
                    or (not titulo and x.get("categoria") == _CAT.get(plural))]
        o = "a" if fem else "o"
        if not hallados:
            return f"No tienes {plural} guardad{o}s en la bóveda."
        uno = len(hallados) == 1
        return (f"Tienes {len(hallados)} {singular if uno else plural} guardad{o}{'' if uno else 's'} en la bóveda: "
                + "; ".join(hallados[:12]) + ".")
    return None


# "¿cual es el telefono del Dr. Ramiro?", "direccion de la escuela Springfield": de las fichas ya comprobadas, al
# instante y con su fuente. Si no hay ficha, sigue el camino normal (el modelo busca en contactos, correo, etc.).
_CAMPO = {"telefono": "telefono", "numero": "telefono", "celular": "telefono", "correo": "correo",
          "email": "correo", "direccion": "direccion", "horario": "horario", "web": "web", "pagina": "web",
          "pagina web": "web", "sitio web": "web"}
_NOMBRE_CAMPO = {"telefono": "El teléfono", "correo": "El correo", "direccion": "La dirección",
                 "horario": "El horario", "web": "La página web"}
PIDE_FICHA = re.compile(r"^(?:y\s+)?(?:cual es |cuales son |dime |me das |pasame |sabes )?(?:el |la |los )?"
                        r"(telefono|numero|celular|correo|email|direccion|horario|pagina web|sitio web|web|pagina)s?"
                        r"(?: de telefono)? (?:de |del |de la )(.{2,60})$")
_VACIAS = {"el", "la", "los", "las", "de", "del", "dr", "dra", "doctor", "doctora", "senor", "senora", "sr", "sra"}


def ficha(pregunta: str, fichas: list[dict]) -> str | None:
    m = PIDE_FICHA.match(_plano(pregunta))
    if not m:
        return None
    campo = _CAMPO[m.group(1)]
    quien = m.group(2).strip()
    if re.match(r"(mi|mis|tu|su)\b", quien):
        return None  # "de mi esposa": no es una ficha, lo resuelve el camino normal
    pide = {w for w in re.findall(r"[a-z0-9]+", quien) if w not in _VACIAS and len(w) > 1}
    if not pide:
        return None
    hallados = []
    for f in fichas:
        if f.get("estado") not in ("aceptada", "en_contacto") or f.get("campo") != campo:
            continue
        tiene = set(re.findall(r"[a-z0-9]+", _plano(f.get("sujeto", ""))))
        if pide <= tiene:
            hallados.append(f)
    if not hallados:
        return None
    import urllib.parse
    sujeto = hallados[0]["sujeto"]
    if len({f["sujeto"] for f in hallados}) > 1:  # dos personas distintas: no se adivina cual
        return None
    valores = list(dict.fromkeys(f["valor"] for f in hallados))[:2]
    fuente = urllib.parse.urlparse(hallados[0].get("fuente") or "").hostname or "su ficha"
    return f"{_NOMBRE_CAMPO[campo]} de {sujeto} es {' o '.join(valores)} (según {fuente})."


# "¿que pagos tengo esta semana?", "¿tengo algo que vence este mes?", "¿que plazos tengo?": de tu memoria, al instante
PIDE_PROXIMOS = re.compile(r"^(?:y\s+)?(?:que|cuales|tengo (?:algun|alguna|algo)|hay (?:algun|alguna|algo))\s*"
                           r"(pagos?|plazos?|vencimientos?|cosas? que (?:pagar|vence)|que (?:pagar|vence)|"
                           r"vence|citas?)?\s*(?:tengo|me toca|hay|vence|vencen|que pagar)?\s*"
                           r"(hoy|manana|esta semana|la semana que viene|la proxima semana|este mes|pronto|"
                           r"en los proximos (\d{1,2}) dias)$")
MESES_ES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
            "noviembre", "diciembre"]
_DIAS_SEM = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _ultimo(x: dict) -> str:
    """'(ultimo cobro el 2/12)', salvo que el texto ya diga esa fecha."""
    u = x["ultimo"]
    return "" if f"{u.day}/{u.month}/" in x["texto"] else f" (último cobro el {u.day}/{u.month})"


def pide_proximos(pregunta: str):
    p = re.sub(r"\bque tengo que pagar\b", "que pagos tengo", _plano(pregunta))
    p = re.sub(r"\btengo que pagar algo\b", "tengo algun pago", p)
    return PIDE_PROXIMOS.match(p), p


def proximos(pregunta: str, recuerdos: list[dict], hoy: date | None = None) -> str | None:
    from . import plazos as pl
    m, p = pide_proximos(pregunta)
    if not m or not (m.group(1) or "pag" in p or "vence" in p or "plazo" in p or "cita" in p):
        return None
    hoy = hoy or date.today()
    cuando = m.group(2)
    desde, dias = 0, 7
    if cuando == "hoy":
        dias = 0
    elif cuando == "manana":
        desde, dias = 1, 1
    elif cuando in ("la semana que viene", "la proxima semana"):
        desde, dias = 7 - hoy.weekday(), 13 - hoy.weekday()
    elif cuando == "este mes":
        siguiente = date(hoy.year + (hoy.month == 12), hoy.month % 12 + 1, 1)
        dias = (siguiente - hoy).days - 1
    elif m.group(3):
        dias = int(m.group(3))
    lista = [x for x in pl.proximos(recuerdos, hoy, dias) if (x["fecha"] - hoy).days >= desde]
    solo = m.group(1) or ""
    if solo.startswith("pago") or "pagar" in solo:
        lista = [x for x in lista if x["tipo"] in ("pago", "estimado")]
    elif solo.startswith(("plazo", "venc", "cita")) or solo == "vence":
        lista = [x for x in lista if x["tipo"] == "plazo"]
    que = ("pagos" if solo.startswith("pago") or "pagar" in solo else "citas" if "cita" in solo
           else "plazos" if solo.startswith(("plazo", "venc")) or solo == "vence" else "pagos ni plazos")
    periodo = {"hoy": "hoy", "manana": "mañana", "este mes": "lo que queda del mes"}.get(
        cuando, f"los próximos {dias} días" if m.group(3) else "la semana que viene"
        if "semana" in cuando and cuando != "esta semana" else "los próximos 7 días")
    return formatear(lista, hoy, periodo, que)


def formatear(lista: list[dict], hoy: date, periodo: str, que: str = "pagos ni plazos") -> str:
    """Pagos y plazos dichos como persona: el dia, que es, y si es estimado, por que."""
    if not lista:
        return f"En lo que tengo anotado no hay {que} {'para ' if periodo in ('hoy', 'mañana') else 'en '}{periodo}."

    def corto(t: str) -> str:
        # como lo diria una persona: sin "En diciembre de 2026 el usuario..." ni la fuente entre parentesis
        t = re.sub(r"^En (?:" + "|".join(MESES_ES) + r") de \d{4},?\s+", "", t.strip(), flags=re.I)
        t = re.sub(r"^(?:el usuario|El usuario|El)\s+", "", t)
        t = re.sub(r"\s*\((?:correo|segun|según|pag|pág|movimientos)[^)]*\)", "", t)
        # la fecha ya va al lado: "cerca del dia 2 de cada mes" o "el dia 8" sobra
        t = re.sub(r",?\s*(?:aproximadamente |alrededor del? |cerca del? )?(?:el )?d[ií]a \d{1,2}(?: de cada mes)?", "", t)
        t = re.sub(r",?\s*aproximadamente(?=[.;]|$)", "", t)
        t = re.sub(r"\s+cada mes(?=[.;]|$)", "", t)  # la lista ya es de pagos de cada mes
        t = t[0].upper() + t[1:] if t else t
        return t if len(t) <= 160 else t[:157].rsplit(" ", 1)[0] + "…"

    def dia(f: date) -> str:
        n = (f - hoy).days
        base = f"{_DIAS_SEM[f.weekday()]} {f.day}/{f.month}"
        return f"hoy ({base})" if n == 0 else f"mañana ({base})" if n == 1 else base

    seguros = [x for x in lista if x["tipo"] != "estimado"]
    estimados = [x for x in lista if x["tipo"] == "estimado"]
    if not seguros:  # solo deducidos del ultimo cobro: se dice claro que es estimado y por que
        filas = [f"{dia(x['fecha'])}: {corto(x['texto'])}" + _ultimo(x) for x in estimados[:4]]
        cuerpo = filas[0] if len(filas) == 1 else "\n" + "\n".join(f"- {f}" for f in filas)
        return (f"No tengo anotado un pago con fecha fija en {periodo}, pero por la fecha del último cobro "
                f"probablemente toca{'n' if len(filas) > 1 else ''}: {cuerpo}")
    lista = sorted(seguros + estimados, key=lambda x: x["fecha"])
    filas = [f"{dia(x['fecha'])}: {corto(x['texto'])}"
             + (" (estimado" + (_ultimo(x).replace(" (", ": ") or ")") if x["tipo"] == "estimado" else "")
             for x in lista[:6]]
    extra = f" (y {len(lista) - 6} más)" if len(lista) > 6 else ""
    cap = periodo.capitalize() if periodo in ("hoy", "mañana") else f"En {periodo}"
    if len(filas) == 1:
        return f"{cap} tienes una: {filas[0]}"
    # el total de lo que se paga, si cada pago dice su monto (lo que una persona sumaria)
    montos = [_monto(x["texto"]) for x in lista if x["tipo"] in ("pago", "estimado")]
    total = (f"\nEn total, unos {sum(montos):,.2f} dólares."
             if len(montos) >= 2 and all(m is not None for m in montos) else "")
    return f"{cap} tienes {len(lista)}{extra}:\n" + "\n".join(f"- {f}" for f in filas) + total


def _monto(texto: str) -> float | None:
    """'245.10 dolares' o '$245.10' (el mantenimiento a veces reescribe el formato)."""
    m = (re.search(r"\$\s?(\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\d+(?:\.\d{2})?)", texto)
         or re.search(r"(\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\d+(?:\.\d{2})?) d[oó]lares", texto))
    return float(m.group(1).replace(",", "")) if m else None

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

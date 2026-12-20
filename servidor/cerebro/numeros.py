"""Numeros y abreviaturas escritos en palabras para la voz local.

La voz local (Qwen3-TTS) a veces lee mal las cifras escritas con digitos: en una direccion ("numero 9480,
unidad 207") dijo algo que no se entendia. Antes de hablar, las cifras pasan a palabras en espanol:
"9480" -> "nueve mil cuatrocientos ochenta", "$1,250.50" -> "mil doscientos cincuenta dolares con cincuenta
centavos", "305-555-1234" -> digito por digito.
"""
from __future__ import annotations

import re

_UNIDADES = ["cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "once",
             "doce", "trece", "catorce", "quince", "dieciséis", "diecisiete", "dieciocho", "diecinueve", "veinte",
             "veintiuno", "veintidós", "veintitrés", "veinticuatro", "veinticinco", "veintiséis", "veintisiete",
             "veintiocho", "veintinueve"]
_DECENAS = ["", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"]
_CENTENAS = ["", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos", "seiscientos",
             "setecientos", "ochocientos", "novecientos"]
_DIGITOS = ["cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve"]


def _menor_mil(n: int) -> str:
    if n < 30:
        return _UNIDADES[n]
    if n < 100:
        d, u = divmod(n, 10)
        return _DECENAS[d] + (f" y {_UNIDADES[u]}" if u else "")
    if n == 100:
        return "cien"
    c, r = divmod(n, 100)
    return _CENTENAS[c] + (f" {_menor_mil(r)}" if r else "")


def _apocope(t: str) -> str:
    """"veintiuno mil" -> "veintiún mil", "uno millones" no existe: "un millón"."""
    t = re.sub(r"veintiuno$", "veintiún", t)
    return re.sub(r"(^|\s)uno$", r"\1un", t)


def en_palabras(n: int) -> str:
    if n < 0:
        return "menos " + en_palabras(-n)
    if n < 1000:
        return _menor_mil(n)
    if n < 1_000_000:
        m, r = divmod(n, 1000)
        mil = "mil" if m == 1 else f"{_apocope(_menor_mil(m))} mil"
        return mil + (f" {_menor_mil(r)}" if r else "")
    if n < 1_000_000_000_000:
        m, r = divmod(n, 1_000_000)
        mill = "un millón" if m == 1 else f"{_apocope(en_palabras(m))} millones"
        return mill + (f" {en_palabras(r)}" if r else "")
    return digitos(str(n))


def digitos(s: str) -> str:
    return " ".join(_DIGITOS[int(c)] for c in s if c.isdigit())


# abreviaturas que la voz no sabe leer (direcciones en Miami, unidades)
_RUMBOS = {"SW": "suroeste", "NW": "noroeste", "NE": "noreste", "SE": "sureste"}
_VIAS = {"st": "calle", "street": "calle", "ave": "avenida", "avenue": "avenida", "ct": "corte", "court": "corte",
         "ter": "terraza", "terrace": "terraza", "pl": "plaza", "place": "plaza", "rd": "camino", "road": "camino"}


def _via(m: re.Match) -> str:
    # "SW 8th St" -> "calle 8 suroeste" (como se dice en espanol)
    return f"{_VIAS[m.group(3).lower()]} {m.group(2)} {_RUMBOS[m.group(1)]}"


_ABREV = [
    (r"\b(SW|NW|NE|SE)\s+(\d+)(?:st|nd|rd|th)?\s+(St|Street|Ave|Avenue|Ct|Court|Ter|Terrace|Pl|Place|Rd|Road)\b\.?",
     _via),
    # "47 St" -> "calle 47" (en Miami las calles van por numero)
    (r"\b(\d+)(?:st|nd|rd|th)?\s+(?:St|Street)\b\.?", r"calle \1"),
    (r"\b(\d+)(?:st|nd|rd|th)?\s+(?:Ave|Avenue)\b\.?", r"avenida \1"),
    (r"\b(\d+)(?:st|nd|rd|th)?\s+(?:Ct|Court)\b\.?", r"corte \1"),
    (r"\b(\d+)(?:st|nd|rd|th)?\s+(?:Ter|Terrace)\b\.?", r"terraza \1"),
    (r"\b(\d+)(?:st|nd|rd|th)?\s+(?:Pl|Place)\b\.?", r"plaza \1"),
    (r"\b(\d+)(?:st|nd|rd|th)?\s+(?:Rd|Road)\b\.?", r"camino \1"),
    (r"\bUnit\b", "unidad"),
    (r"\b(?:FL|Florida)\s+(\d{5})\b", lambda m: "Florida, código postal " + digitos(m.group(1))),
    (r"\bFL\b", "Florida"),
    (r"\bSW\b", "suroeste"), (r"\bNW\b", "noroeste"), (r"\bNE\b", "noreste"), (r"\bSE\b", "sureste"),
    (r"\b(Apt|Apto|Apartment)\.?(?=\s*#?\s*\w)", "apartamento"), (r"\bSte\.?(?=\s*#?\s*\d)", "suite"),
    (r"\bAve\.?(?=[\s,]|$)", "avenida"), (r"\bBlvd\.?(?=[\s,]|$)", "bulevar"), (r"\bSt\.?(?=[\s,]|$)", "calle"),
    (r"\bDr\.(?=\s+[A-ZÁÉÍÓÚ])", "doctor"), (r"\bDra\.(?=\s+[A-ZÁÉÍÓÚ])", "doctora"),
    (r"\bSr\.(?=\s+[A-ZÁÉÍÓÚ])", "señor"), (r"\bSra\.(?=\s+[A-ZÁÉÍÓÚ])", "señora"),
    (r"#\s*(?=\d)", "número "), (r"(?<=\d)\s*%", " por ciento"), (r"(?<=\d)\s*km\b", " kilómetros"),
]
_ORDINALES = {1: "primero", 2: "segundo", 3: "tercero", 4: "cuarto", 5: "quinto", 6: "sexto", 7: "séptimo",
              8: "octavo", 9: "noveno", 10: "décimo"}
_ORDINAL = re.compile(r"\b(\d{1,2})(?:ro|ero|do|to|vo|mo|no|º|°)\b|\b(\d{1,2})(?:ra|era|da|ta|va|ma|na|ª)\b")
_TELEFONO = re.compile(r"(?<![\d.,])(\+?1[\s.-]?)?\(?(\d{3})\)?[\s.-](\d{3})[\s.-](\d{4})(?!\d)")
_HORA = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_DINERO = re.compile(r"(?:US)?\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?")
_DECIMAL = re.compile(r"(?<![\d,.])(\d+)[.,](\d+)(?![\d,.])")
_MILES = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})+)(?![\d])")
_ENTERO = re.compile(r"\d+")


def _tel(m: re.Match) -> str:
    return ", ".join(digitos(g) for g in m.groups()[1:])


def _hora(m: re.Match) -> str:
    h, mi = int(m.group(1)), int(m.group(2))
    return en_palabras(h) + ("" if mi == 0 else f" y {en_palabras(mi)}" if mi < 10 else f" {en_palabras(mi)}")


def _dinero(m: re.Match) -> str:
    n = int(m.group(1).replace(",", ""))
    t = ("un dólar" if n == 1 else f"{_apocope(en_palabras(n))} dólares")
    if m.group(2) and int(m.group(2)):
        t += f" con {en_palabras(int(m.group(2)))} centavos"
    return t


def _entero(m: re.Match) -> str:
    s = m.group(0)
    if len(s) > 1 and s.startswith("0") or len(s) > 12:
        return digitos(s)  # codigos, cuentas, numeros con ceros delante: digito por digito
    return en_palabras(int(s))


def _ordinal(m: re.Match) -> str:
    n = int(m.group(1) or m.group(2))
    o = _ORDINALES.get(n)
    if o is None:
        return en_palabras(n)
    return o if m.group(1) else o[:-1] + "a"


def _decimal(m: re.Match) -> str:
    entero, resto = m.group(1), m.group(2)
    if len(resto) == 3 and len(entero) <= 3 and m.group(0)[len(entero)] == ".":
        return entero + resto  # 1.250 (miles a la espanola)
    return f"{en_palabras(int(entero))} punto {digitos(resto)}"


def para_voz(texto: str) -> str:
    """El texto con cifras y abreviaturas en palabras (espanol)."""
    if not re.search(r"\d|#|\b(SW|NW|NE|SE|Apt|Ave|St|Dr|Sr|Sra|km)\b", texto):
        return texto
    t = texto
    for patron, cambio in _ABREV:
        t = re.sub(patron, cambio, t)
    t = _TELEFONO.sub(_tel, t)
    t = _HORA.sub(_hora, t)
    t = _DINERO.sub(_dinero, t)
    t = _ORDINAL.sub(_ordinal, t)
    t = _MILES.sub(lambda m: m.group(1).replace(",", ""), t)  # 9,480 -> 9480
    t = _DECIMAL.sub(_decimal, t)
    t = _ENTERO.sub(_entero, t)
    t = re.sub(r"\bveintiuno (?=mil\b|millones\b|kilómetros\b|dólares\b|personas\b|años\b|días\b)", "veintiún ", t)
    t = re.sub(r"(?<!\w)uno (?=mil\b)", "", t)
    return re.sub(r"\s+", " ", t).strip()

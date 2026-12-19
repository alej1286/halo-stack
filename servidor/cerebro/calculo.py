"""Cuentas exactas: "cuanto es 17 por 23", "15% de 80", "raiz de 81".

La PC hace la cuenta (sin internet y sin que el modelo adivine) y el modelo solo la explica.
Se evalua con un arbol de sintaxis restringido: solo numeros y + - * / ** %, nunca codigo.
"""
from __future__ import annotations

import ast
import math
import operator
import re
import unicodedata

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}

_PALABRAS = [
    (r"\bmultiplicado por\b|\bpor\b|\bx\b|×|·", "*"),
    (r"\bdividido (?:por|entre)\b|\bentre\b|÷", "/"),
    (r"\bmas\b", "+"),
    (r"\bmenos\b", "-"),
    (r"\belevado a(?: la)?\b|\^", "**"),
    (r"\bal cuadrado\b", "**2"),
    (r"\bal cubo\b", "**3"),
]
_PREFIJO = re.compile(r"^\s*(?:hola\s+)?(?:cuanto (?:es|da|son)|calcula(?:me)?|cual es el resultado de|"
                      r"resultado de|dime cuanto es|y)\s+")


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _evaluar(nodo):
    if isinstance(nodo, ast.Expression):
        return _evaluar(nodo.body)
    if isinstance(nodo, ast.Constant) and isinstance(nodo.value, (int, float)):
        return nodo.value
    if isinstance(nodo, ast.BinOp) and type(nodo.op) in _OPS:
        a, b = _evaluar(nodo.left), _evaluar(nodo.right)
        if isinstance(nodo.op, ast.Pow) and (abs(b) > 100 or abs(a) > 1e6):
            raise ValueError("potencia demasiado grande")
        return _OPS[type(nodo.op)](a, b)
    if isinstance(nodo, ast.UnaryOp) and type(nodo.op) in _OPS:
        return _OPS[type(nodo.op)](_evaluar(nodo.operand))
    raise ValueError("no es una cuenta")


def _bonito(v: float) -> str:
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        v = int(v)
    if isinstance(v, int):
        return f"{v:,}"
    return f"{v:,.6f}".rstrip("0").rstrip(".")


def resolver(pregunta: str) -> str | None:
    """Devuelve "17 × 23 = 391" si la pregunta es una cuenta simple; si no, None."""
    p = _plano(pregunta).strip()
    p = re.sub(r"[¿?¡!]", " ", p).strip().rstrip(".").strip()
    p = _PREFIJO.sub("", p).strip()
    p = re.sub(r"^(?:el|la|los|las)\s+", "", p).strip()
    if not p or not re.search(r"\d", p):
        return None
    # porcentaje: "15% de 80" / "15 por ciento de 80"
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(?:%|por ciento)\s+de\s+(\d+(?:[.,]\d+)?)", p)
    if m:
        a, b = (float(x.replace(",", ".")) for x in m.groups())
        return f"{_bonito(a)}% de {_bonito(b)} = {_bonito(a * b / 100)}"
    m = re.fullmatch(r"(?:la )?raiz(?: cuadrada)? de\s+(\d+(?:[.,]\d+)?)", p)
    if m:
        a = float(m.group(1).replace(",", "."))
        return f"√{_bonito(a)} = {_bonito(math.sqrt(a))}"
    expr = p
    for patron, simbolo in _PALABRAS:
        expr = re.sub(patron, f" {simbolo} ", expr)
    expr = re.sub(r"(\d),(\d{3})\b", r"\1\2", expr)  # 1,000 -> 1000
    expr = re.sub(r"(\d),(\d)", r"\1.\2", expr)  # 2,5 -> 2.5
    if not re.fullmatch(r"[\d\s.+\-*/()%]+", expr) or not re.search(r"\d\s*(\*\*|[+\-*/%])\s*[\d(-]", expr):
        return None
    try:
        valor = _evaluar(ast.parse(expr.strip(), mode="eval"))
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError):
        return None
    mostrado = re.sub(r"\s+", " ", expr.strip()).replace("**", "^").replace("*", "×").replace("/", "÷")
    return f"{mostrado} = {_bonito(valor)}"


# ---------------------------------------------------------------- horas y dias: tambien los cuenta la PC
_DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
_DIAS_ACENTO = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_HORA = re.compile(r"\b(?:a las |las |la )?(\d{1,2})(?::(\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?|de la manana|de la tarde|"
                   r"de la noche|del mediodia)?(?=[\s,.;]|$)")
_DURACION = re.compile(r"(\d+(?:[.,]\d+)?|una?|media)\s*(horas?|hrs?|h|minutos?|mins?)\b(?:\s+y\s+(media|"
                       r"(\d+)\s*minutos?))?")


def _num(t: str) -> float:
    return {"un": 1, "una": 1, "media": 0.5}.get(t) or float(t.replace(",", "."))


def _decir_hora(minutos: int) -> str:
    minutos %= 24 * 60
    h, m = divmod(minutos, 60)
    parte = "de la mañana" if h < 12 else ("de la tarde" if h < 19 else "de la noche")
    return f"{h % 12 or 12}:{m:02d} {parte}"


def tiempo(pregunta: str, hoy: int | None = None) -> str | None:
    """'Si salgo a las 5:40 de la tarde y tardo 47 minutos, ¿a que hora llego?' -> la hora exacta.
    'Si hoy es sabado, ¿que dia sera dentro de 10 dias?' -> el dia exacto. hoy: 0=lunes (por defecto, hoy)."""
    p = _plano(pregunta)
    # dia de la semana dentro de / hace N dias o semanas
    m = re.search(r"\b(?:dentro de|en|hace|pasados?)\s+(\d+)\s+(dias?|semanas?)\b", p)
    if m and re.search(r"\b(que dia|dia de la semana|cae|caera|sera|fue|era)\b", p):
        n = int(m.group(1)) * (7 if m.group(2).startswith("semana") else 1)
        n = -n if "hace" in m.group(0) else n
        base = re.search(r"\bhoy es (" + "|".join(_DIAS) + r")\b", p)
        if base:
            d0 = _DIAS.index(base.group(1))
        elif hoy is not None:
            d0 = hoy
        else:
            from datetime import datetime
            d0 = datetime.now().weekday()
        destino = _DIAS_ACENTO[(d0 + n) % 7]
        cuando = f"dentro de {abs(n)} días" if n >= 0 else f"hace {abs(n)} días"
        return f"{_DIAS_ACENTO[d0]} y {cuando}: {destino}"
    # hora + duracion
    if not re.search(r"\b(a que hora|que hora|cuando)\b", p):
        return None
    durs = list(_DURACION.finditer(p))
    if not durs:
        return None
    horas = [h for h in _HORA.finditer(p) if not any(d.start() <= h.start() < d.end() for d in durs)]
    horas = [h for h in horas if h.group(2) or h.group(3) or re.search(r"\blas? $", p[:h.start() + 4][-8:])
             or "a las" in p[max(0, h.start() - 6):h.start() + 6]]
    if not horas:
        return None
    h0 = horas[0]
    h, mi = int(h0.group(1)), int(h0.group(2) or 0)
    if h > 23 or mi > 59:
        return None
    sufijo = (h0.group(3) or "").replace(" ", "").replace(".", "")
    if sufijo in ("pm", "delatarde", "delanoche") and h < 12:
        h += 12
    elif sufijo in ("am", "delamanana") and h == 12:
        h = 0
    total = 0.0
    for d in durs:
        v = _num(d.group(1))
        mins = v * 60 if d.group(2).startswith("h") else v
        if d.group(3) == "media":
            mins += 30
        elif d.group(4):
            mins += int(d.group(4))
        total += mins
    if not total:
        return None
    menos = re.search(r"\b(antes|menos|tengo que salir)\b", p) and not re.search(r"\b(llego|llegare|termino)\b", p)
    resultado = h * 60 + mi + (-total if menos else total)
    signo = "-" if menos else "+"
    return f"{_decir_hora(h * 60 + mi)} {signo} {int(total)} minutos = {_decir_hora(int(resultado))}"

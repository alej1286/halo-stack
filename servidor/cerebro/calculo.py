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

"""Anclas de un dato: lo que lo hace UNICO (fechas, cifras, nombres propios).

Dos frases distintas pueden decir lo mismo: "Marta nacio el 02/10/1990" y "Marta Ruiz Pino nacio el 2 de
octubre de 1990 en Springfield". El buscador por significado no siempre las ve iguales (una trae mas palabras), y asi
la memoria llego a tener el matrimonio guardado 6 veces. Si un dato nuevo no trae ninguna ancla que no este ya en los
recuerdos parecidos, no aporta nada: no se guarda (se refuerza el que ya estaba).

Tambien sirve para ver fechas leidas al reves: un documento de EE. UU. escribe 09/08/2021 (mes/dia) y el modelo lo
copio como si fuera dia/mes. Si la memoria ya tiene la misma fecha con dia y mes cambiados, el dato queda por confirmar.
"""
from __future__ import annotations

import re
import unicodedata

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
# palabras con mayuscula que no son nombres propios (empiezan frase, cargos, meses...)
COMUNES = {"el", "la", "los", "las", "un", "una", "en", "de", "del", "al", "su", "sus", "segun", "para", "con", "por",
           "usuario", "usuaria", "esposa", "esposo", "hijo", "hija", "documento", "pag", "pagina", "correo",
           "whatsapp", "keep", "nota", "tarjeta", "ley", "formulario", "carta", "aviso", "estados", "unidos", "ee", "uu",
           "dr", "dra", "sr", "sra", "md", "inc", "llc", "pa", "pllc", "fl", "tx", *MESES, *MONTHS}


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def fechas(texto: str) -> set[tuple[int, int, int]]:
    """(dia, mes, ano) de cada fecha completa. Las numericas se leen dia/mes (como guarda la memoria)."""
    t = _plano(texto)
    out = set()
    for m in re.finditer(r"\b(\d{1,2}) de (" + "|".join(MESES) + r")(?: de| del)? (\d{4})\b", t):
        out.add((int(m.group(1)), MESES.index(m.group(2)) + 1, int(m.group(3))))
    for m in re.finditer(r"\b(" + "|".join(MONTHS) + r") (\d{1,2}),? (\d{4})\b", t):
        out.add((int(m.group(2)), MONTHS.index(m.group(1)) + 1, int(m.group(3))))
    for m in re.finditer(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", t):
        d, mes, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= d <= 31 and 1 <= mes <= 12:
            out.add((d, mes, y))
        elif 1 <= mes <= 31 and 1 <= d <= 12:  # 09/25/2022: solo puede ser mes/dia
            out.add((mes, d, y))
    return out


def cifras(texto: str) -> set[str]:
    """Numeros que identifican: montos, recibos, casos, telefonos (3+ digitos, sin separadores)."""
    t = re.sub(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{4}\b", " ", texto)  # las fechas ya cuentan aparte
    out = set()
    for m in re.finditer(r"\d[\d,.\-]*\d|\d", t):
        n = re.sub(r"[,.\-]", "", m.group(0))
        if len(n) >= 3 and not re.fullmatch(r"(19|20)\d\d", n):  # un ano solo no identifica nada
            out.add(n.lstrip("0") or "0")
    out |= {m.group(0) for m in re.finditer(r"‹B\d+›", texto)}
    out |= {_plano(m.group(0)) for m in re.finditer(r"\b[A-Z]{2,4}\d{6,}\b", texto)}  # recibos como ABC1234567890
    return out


def nombres(texto: str) -> set[str]:
    out = set()
    for m in re.finditer(r"\b([A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,})\b", texto):
        w = _plano(m.group(1))
        if w not in COMUNES:
            out.add(w)
    return out


def de(texto: str) -> set:
    """Todas las anclas del dato."""
    return {("f", f) for f in fechas(texto)} | {("n", c) for c in cifras(texto)} | {("p", n) for n in nombres(texto)}


VACIAS = {"usuario", "esposa", "esposo", "segun", "desde", "hasta", "sobre", "entre", "para", "como", "pero", "tiene",
          "tenia", "fueron", "esta", "estaba", "este", "esta", "cuando", "donde", "tambien", "documento", "pagina"}


def _palabras(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", _plano(t)) if w not in VACIAS}


def cubre(nuevo: str, otro: str) -> bool:
    """`otro` dice todo lo de `nuevo`: tiene todas sus anclas y casi todas sus palabras (una nota como "es muy cara"
    o "respondio Si a la pregunta 25" no se pierde por compartir una direccion o un numero de formulario)."""
    if not de(nuevo) <= de(otro):
        return False
    pal = _palabras(nuevo)
    return not pal or len(pal & _palabras(otro)) / len(pal) >= 0.6


def no_aporta(nuevo: str, parecidos: list[str]) -> bool:
    """UN solo recuerdo parecido ya tiene todas las fechas, cifras y nombres del dato nuevo (y el nuevo trae al
    menos una fecha o cifra: sin eso no hay como saber si dice lo mismo). Juntar las anclas de varios recuerdos no
    vale: cada uno puede contar otra cosa con la misma fecha."""
    a = de(nuevo)
    if not any(k in ("f", "n") for k, _ in a):
        return False
    return any(cubre(nuevo, p) for p in parecidos)


def fecha_al_reves(nuevo: str, conocidos: list[str]) -> tuple[int, int, int] | None:
    """Una fecha del dato nuevo que la memoria tiene con dia y mes cambiados (y no tal cual): leida al reves."""
    ya = set().union(*(fechas(c) for c in conocidos)) if conocidos else set()
    for d, m, y in fechas(nuevo):
        if d != m and d <= 12 and (m, d, y) in ya and (d, m, y) not in ya:
            return (d, m, y)
    return None


# documentos de EE. UU.: la fecha va mes/dia/ano ("Date (mm/dd/yyyy) 09/08/2021" es el 8 de septiembre)
INGLES = {"the", "and", "of", "to", "for", "date", "number", "name", "address", "signature", "applicant", "birth",
          "your", "you", "if", "any", "status", "place", "city", "state", "form", "page", "with", "this", "is", "are"}
ESPANOL = {"el", "la", "los", "las", "de", "del", "y", "que", "en", "para", "con", "por", "fecha", "nombre", "es"}


def es_ingles(fuente: str) -> bool:
    ws = re.findall(r"[a-z]+", (fuente or "").lower())
    en = sum(w in INGLES for w in ws)
    es = sum(w in ESPANOL for w in ws)
    return en >= 8 and en > 1.5 * es


def fechas_de_eeuu(texto: str, fuente: str) -> str:
    """Una fecha numerica copiada TAL CUAL de un documento en ingles se lee mes/dia y se escribe con el mes en
    palabras ("09/08/2021" -> "8 de septiembre de 2021"): copiada asi, la memoria la leia como 9 de agosto."""
    if not fuente or not es_ingles(fuente):
        return texto

    def cambiar(m):
        a, b, y = int(m.group(1)), int(m.group(3)), m.group(4)
        if m.group(0) not in fuente or not (1 <= a <= 12 and 1 <= b <= 31) or a == b:
            return m.group(0)
        return f"{b} de {MESES[a - 1]} de {y}"
    return re.sub(r"\b(\d{1,2})([/-])(\d{1,2})\2(\d{4})\b", cambiar, texto)

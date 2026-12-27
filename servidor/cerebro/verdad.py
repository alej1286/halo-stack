"""Que nada inventado se diga ni se guarde.

Un modelo (local o de la nube) puede escribir un nombre, una fecha o una cifra que no estaba en lo que leyo. Aqui se
revisa, sin otro modelo y en microsegundos, que cada nombre propio, fecha y numero de un texto este escrito en su
fuente (lo que se le dio al modelo: el correo, el documento, la conversacion, la memoria, la busqueda en internet).

- Antes de guardar un dato en la memoria: si algo no esta en la fuente, no se guarda (queda en cuarentena, donde se
  puede revisar y rescatar).
- Antes de dar por buena una respuesta con datos del usuario: lo que no esta en lo que se le dio al modelo se avisa
  como no confirmado.
"""
from __future__ import annotations

import re
import unicodedata

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
# no son nombres inventados: titulos, palabras de todos los dias que se escriben con mayuscula y los servicios de
# donde Halo saca los datos
NO_SON_NOMBRES = {"dr", "dra", "sr", "sra", "srta", "lic", "ing", "estados", "unidos", "usuario", "halo", "gmail",
                  "whatsapp", "discord", "drive", "google", "calendar", "calendario", "correo", "chat", "internet",
                  "lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo", "usted", "tu",
                  # palabras de instituciones que el modelo traduce del ingles (Secretary of Homeland Security ->
                  # Secretario de Seguridad Nacional): no son nombres inventados
                  "secretario", "secretaria", "seguridad", "nacional", "departamento", "tribunal", "corte", "oficina",
                  "distrito", "federal", "apelaciones", "inmigracion", "servicio", "servicios", "ciudadania", "junta",
                  "juez", "jueza", "gobierno", "administracion", "presidente", "congreso", "senado", "camara",
                  "sur", "norte", "este", "oeste", "estado", "fiscal", "fiscalia", "ministerio", "aduanas",
                  "proteccion", "fronteriza", "control", "centro", "registro", "sistema", "caso", "demanda",
                  # fiestas y saludos ("Feliz Navidad" en un aviso no es un nombre inventado)
                  "navidad", "nochebuena", "nochevieja", "feliz", "pascua", "pascuas",
                  # partes de una direccion que el modelo escribe en ingles o en espanol (Southwest Street, Avenida)
                  "street", "avenue", "avenida", "calle", "southwest", "northwest", "southeast", "northeast",
                  "suite", "boulevard", "road", "terrace", "unidad", "apartamento",
                  # palabras de tramites que van con mayuscula (Division de Corporaciones, Cambio de direccion)
                  "division", "corporaciones", "cambio", "direccion", "formulario", "solicitud", "aviso", "recibo",
                  "notificacion", "permiso", "licencia", "certificado"} | set(MESES)


def plano(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t or "") if unicodedata.category(c) != "Mn")


def _norm(t: str) -> str:
    return plano(t).lower()


# el modelo resume en espanol documentos en ingles: un nombre traducido o abreviado sigue siendo el mismo
# ("Policía" = "Police", "La Habana" = "Havana", "Texas" = "TX")
TRADUCCIONES = {
    "policia": ["police"], "suplemento": ["supplement"], "habana": ["havana"], "tecnologias": ["technolog"],
    "tecnologia": ["technolog"], "politecnico": ["polytechnic"], "ciencias": ["science"], "ciencia": ["science"],
    "informatica": ["informatic", "computer"], "ingenieria": ["engineer"], "ingeniero": ["engineer"],
    "universidad": ["university"], "escuela": ["school"], "hospital": ["hospital"], "banco": ["bank"],
    "cuba": ["cuba"], "mexico": ["mexico"], "espana": ["spain"], "estadounidense": ["american", "u.s."],
    "patrulla": ["patrol"], "frontera": ["border"], "aduana": ["customs"], "condado": ["county"],
    "ciudad": ["city"], "corte": ["court"], "notificacion": ["notice"], "aviso": ["notice"], "recibo": ["receipt"],
    "permiso": ["permit", "authorization"], "residencia": ["residence"], "asilo": ["asylum"],
    "parole": ["parole"], "seguro": ["security", "insurance"], "salud": ["health"], "refugiados": ["refugee"],
    "terraza": ["ter", "terrace"], "term": ["ter", "terrace"], "avenida": ["ave", "avenue"], "calle": ["st", "street"],
}
ESTADOS_EEUU = {"alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar", "california": "ca",
                "colorado": "co", "connecticut": "ct", "delaware": "de", "florida": "fl", "georgia": "ga",
                "hawai": "hi", "hawaii": "hi", "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia",
                "kansas": "ks", "kentucky": "ky", "luisiana": "la", "louisiana": "la", "maine": "me",
                "maryland": "md", "massachusetts": "ma", "michigan": "mi", "minnesota": "mn", "misisipi": "ms",
                "mississippi": "ms", "misuri": "mo", "missouri": "mo", "montana": "mt", "nebraska": "ne",
                "nevada": "nv", "ohio": "oh", "oklahoma": "ok", "oregon": "or", "pensilvania": "pa",
                "pennsylvania": "pa", "tennessee": "tn", "texas": "tx", "utah": "ut", "vermont": "vt",
                "virginia": "va", "washington": "wa", "wisconsin": "wi", "wyoming": "wy"}


def _esta(palabra: str, ctx: str) -> bool:
    """La palabra (o su traduccion, su abreviatura de estado de EE. UU.) aparece en el contexto."""
    p = _norm(palabra)
    if re.search(rf"\b{re.escape(p)}\b", ctx):
        return True
    for t in TRADUCCIONES.get(p, []):
        if re.search(rf"\b{re.escape(t)}", ctx):
            return True
    if (ab := ESTADOS_EEUU.get(p)) and re.search(rf"\b{ab}\b", ctx):
        return True
    return _abreviatura(p, ctx)


def _abreviatura(p: str, ctx: str) -> bool:
    """"Moex" de "Moe Express", "BofS" de "Bank of Springfield": la palabra se arma con el comienzo de 2 o 3
    palabras seguidas del contexto (cada pedazo empieza una palabra, en orden). Solo con 4 letras o mas."""
    if len(p) < 4:
        return False
    for m in re.finditer(rf"\b{re.escape(p[0])}\w*(?:\s+\w+){{1,2}}", ctx):
        ws = m.group(0).split()

        def arma(resto: str, i: int) -> bool:
            if not resto:
                return i >= 2
            if i >= len(ws):
                return False
            return any(resto.startswith(ws[i][:k]) and arma(resto[k:], i + 1)
                       for k in range(min(len(ws[i]), len(resto)), 0, -1))
        if arma(p, 0):
            return True
    return False


def nombres_sin_respaldo(texto: str, contexto: str) -> list[str]:
    """Palabras con mayuscula a mitad de frase (nombres de personas, lugares, empresas) que no aparecen en ningun
    lado del contexto: senal de que el modelo las invento. Tambien fechas que no estan en el contexto."""
    ctx = _norm(contexto)
    raros = []
    for m in re.finditer(r"(?<![.!?¿¡:\n]\s)(?<!^)\b([A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,})\b", texto):
        antes = texto[:m.start()].rstrip()
        if not antes or antes[-1] in ".!?¿¡:\n\"(":
            continue  # empieza una frase: no es senal de nombre
        palabra = m.group(1)
        if _norm(palabra) in NO_SON_NOMBRES:
            continue
        if not _esta(palabra, ctx):
            raros.append(palabra)
    return raros + fechas_sin_respaldo(texto, ctx)


def _formas_de_fecha(d: int, m: int, y: int) -> list[str]:
    mes, month = MESES[m - 1], MONTHS[m - 1]
    formas = [f"{d} de {mes} de {y}", f"{d} de {mes} del {y}", f"{y}-{m:02d}-{d:02d}", f"{y}/{m:02d}/{d:02d}",
              f"{month} {d}, {y}", f"{month} {d} {y}", f"{d} {month} {y}", f"{month[:3]} {d}, {y}",
              f"{month[:3]} {d} {y}", f"{d} {month[:3]} {y}", f"{month[:3]}. {d}, {y}", f"{d:02d} {month[:3]} {y}"]
    for a, b in ((d, m), (m, d)):  # dia/mes o mes/dia (documentos de EE. UU.)
        for fa in (str(a), f"{a:02d}"):
            for fb in (str(b), f"{b:02d}"):
                formas += [f"{fa}/{fb}/{y}", f"{fa}-{fb}-{y}", f"{fa}.{fb}.{y}", f"{fa}/{fb}/{y % 100:02d}"]
    return formas


def fechas_sin_respaldo(texto: str, ctx: str) -> list[str]:
    """Fechas completas (dia, mes y ano) del texto que no estan escritas de ninguna forma en el contexto:
    un modelo a veces cambia un dia ("03/12/2021" se vuelve "11 de diciembre de 2021")."""
    t = _norm(texto)
    ctx = _norm(ctx)
    raros = []
    hallado = []
    for m in re.finditer(r"\b(\d{1,2}) de (" + "|".join(MESES) + r") (?:de |del )?(\d{4})\b", t):
        hallado.append((m.group(0), [(int(m.group(1)), MESES.index(m.group(2)) + 1)], int(m.group(3))))
    # "7th", "19th", "1st" de los documentos en ingles: el numero solo
    ctx = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", ctx)
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t):
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # dia/mes (como escribe Halo) y, si cabe, mes/dia: antes solo se probaba mes/dia cuando el dia era 12 o
        # menos, y "11/12/2026" no encontraba "December 11, 2026" en la fuente (154 datos buenos en cuarentena)
        lecturas = [(d, mes) for d, mes in ((a, b), (b, a)) if 1 <= d <= 31 and 1 <= mes <= 12]
        if lecturas:
            hallado.append((m.group(0), lecturas, y))
    for crudo, lecturas, y in hallado:
        if crudo in ctx:
            continue
        if not any(f in ctx for d, mes in lecturas if 1 <= d <= 31 and 1 <= mes <= 12
                   for f in _formas_de_fecha(d, mes, y)):
            raros.append(crudo)
    return raros


_NUMERO = re.compile(r"(?<![\w/])\$?\d[\d,.]*\d(?![\w/])|(?<![\w/.,])\d{3,}(?![\w/])")


def _digitos(n: str) -> str:
    return re.sub(r"\D", "", n)


def _valor(n: str) -> float | None:
    """"$12,000.04" -> 12000.04; "1.250,50" -> 1250.5; "12.000" -> 12000 (miles con punto)."""
    t = n.strip("$ ")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+", t) else t.replace(",", ".")
    elif "." in t and re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def numeros_sin_respaldo(texto: str, contexto: str) -> list[str]:
    """Cifras de 3 o mas digitos (montos, numeros de caso, recibos, cuentas, codigos, anos) que no estan en el
    contexto: ni el mismo numero escrito de otra forma ("12,000.00" = "12000") ni los mismos digitos (un codigo).
    Las fechas se revisan aparte."""
    t = re.sub(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", " ", texto)  # las fechas ya se revisan con su formato
    crudos = re.findall(r"\d[\d,.]*\d|\d", contexto or "")
    ctx_digitos = {_digitos(x) for x in crudos} | set(re.findall(r"\d+", contexto or ""))
    ctx_valores = {v for v in (_valor(x) for x in crudos) if v is not None}
    # una cuenta hecha a la vista ("1,450 al mes por 12 meses: 17,400") tiene respaldo: sale de numeros que si
    # estan (o son chicos, como 12 meses) y la respuesta muestra con cuales se hizo
    from itertools import combinations
    en_texto = [v for v in (_valor(x.group(0).rstrip(".,")) for x in _NUMERO.finditer(t)) if v is not None][:14]
    operandos = {v for v in en_texto if v in ctx_valores or abs(v) <= 100}

    def sale_de(v: float, base: set) -> bool:
        cerca = (lambda r: r is not None and abs(r - v) <= max(0.011, abs(v) * 1e-6))
        ops = sorted(base - {v})
        for a, b in combinations(ops, 2):
            if any(cerca(r) for r in (a * b, a + b, abs(a - b), a / b if b else None, b / a if a else None)):
                return True
        for n in (3, 4):  # "suman 250.59: 1.99 + 3.50 + 245.10"
            for grupo in combinations(ops, n):
                if cerca(sum(grupo)):
                    return True
        return False

    # cuentas encadenadas: un total ya comprobado sirve para la siguiente ("te quedan 1,749.41" = saldo - total)
    for _ in range(2):
        nuevos = {v for v in en_texto if v not in operandos and sale_de(v, operandos)}
        if not nuevos:
            break
        operandos |= nuevos

    def es_cuenta(v: float) -> bool:
        return v in operandos

    raros = []
    for m in _NUMERO.finditer(t):
        crudo = m.group(0).rstrip(".,")
        d = _digitos(crudo)
        if len(d) < 3:
            continue
        if d in ctx_digitos or _valor(crudo) in ctx_valores:
            continue
        if (v := _valor(crudo)) is not None and es_cuenta(v):
            continue
        raros.append(crudo)
    return raros


def sin_respaldo(texto: str, fuente: str) -> list[str]:
    """Todo lo del texto (nombres, fechas, cifras) que no esta escrito en la fuente. Vacio: todo tiene respaldo."""
    vistos = []
    for x in nombres_sin_respaldo(texto, fuente) + numeros_sin_respaldo(texto, fuente):
        if x not in vistos:
            vistos.append(x)
    return vistos

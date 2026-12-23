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
                  "proteccion", "fronteriza", "control", "centro", "registro", "sistema", "caso", "demanda"} | set(MESES)


def plano(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t or "") if unicodedata.category(c) != "Mn")


def _norm(t: str) -> str:
    return plano(t).lower()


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
        if not re.search(rf"\b{re.escape(_norm(palabra))}\b", ctx):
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
        hallado.append((m.group(0), int(m.group(1)), MESES.index(m.group(2)) + 1, int(m.group(3))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t):
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if a <= 12:
            hallado.append((m.group(0), b if b <= 31 else a, a, y))  # el texto ya trae los dos ordenes abajo
        elif b <= 12:
            hallado.append((m.group(0), a, b, y))
    for crudo, d, mes, y in hallado:
        if not (1 <= d <= 31 and 1 <= mes <= 12):
            continue
        if crudo in ctx:
            continue
        if not any(f in ctx for f in _formas_de_fecha(d, mes, y)):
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
    raros = []
    for m in _NUMERO.finditer(t):
        crudo = m.group(0).rstrip(".,")
        d = _digitos(crudo)
        if len(d) < 3:
            continue
        if d in ctx_digitos or _valor(crudo) in ctx_valores:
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

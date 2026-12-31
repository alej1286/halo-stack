"""Partir, leer y ordenar textos de los modelos."""
from __future__ import annotations

import json
import re
import time
import unicodedata


def texto_de_hecho(x) -> str:
    """Un hecho que el modelo devolvio como objeto ({"fecha":..., "detalle":...}) se guarda como frase, no como texto
    de programa (quedaban recuerdos que empezaban con "{'fecha': ...")."""
    if isinstance(x, dict):
        partes = [str(x.get(k) or "").strip() for k in ("texto", "hecho", "detalle", "dato")]
        t = next((p for p in partes if p), "")
        if t and (f := str(x.get("fecha") or "").strip()) and f not in t:
            t = f"{t} ({f})"
        return t
    return str(x or "").strip() if not isinstance(x, (list, tuple)) else ""


def bloques_de_pruebas(pruebas: str) -> list[tuple[str, str]]:
    """Las pruebas de investigar() en bloques con su herramienta (para poner de fuente el correo o el contacto real,
    no "investigación sobre X")."""
    nombres = {"CORREOS ENCONTRADOS": "gmail_buscar", "CORREO": "gmail_leer", "CONTACTOS": "contactos_buscar",
               "DISCORD": "discord_buscar", "DOCUMENTOS": "drive_leer"}
    bloques: list[list] = []
    for ln in pruebas.splitlines():
        m = re.fullmatch(r"([A-ZÁÉÍÓÚ][A-ZÁÉÍÓÚ ]{3,}?)(?: (?=\S*[a-z0-9])\S+)?:", ln.strip())
        if m and m.group(1).strip() in nombres:
            bloques.append([nombres[m.group(1).strip()], []])
        elif m:
            bloques.append([None, []])
        elif bloques:
            bloques[-1][1].append(ln)
    out = []
    for nombre, lineas in bloques:
        if nombre is None:
            continue
        texto = "\n".join(lineas)
        if nombre == "gmail_leer" and (a := re.search(r"(?im)^(?:asunto|subject):\s*(.+)$", texto)):
            nombre = f"gmail_leer|{a.group(1).strip()[:90]}"
        out.append((nombre, texto))
    return out or [("investigacion", pruebas)]


FUENTE_LEGIBLE = {"gmail_buscar": "correo", "gmail_leer": "correo", "whatsapp_chats": "WhatsApp",
                  "whatsapp_leer": "WhatsApp", "whatsapp_grupos": "WhatsApp", "calendario_ver": "calendario",
                  "tareas_ver": "tareas", "drive_buscar": "Drive", "drive_leer": "Drive", "discord_leer": "Discord",
                  "discord_buscar": "Discord", "contactos_buscar": "contactos", "investigacion": "búsqueda de Halo",
                  "movimientos": "movimientos del banco", "keep": "Keep"}


def ref_concreta(hecho: str, fuentes: list[tuple[str, str]]) -> str:
    """De donde sale un dato, concreto: el bloque leido que mas palabras comparte con el y, si es un correo, su
    asunto ("correo: Reparacion del aire"), no la lista de herramientas usadas ("gmail_buscar, tareas_ver")."""
    pal = {w for w in re.findall(r"\w{4,}", hecho.lower())}
    mejor, linea = None, ""
    puntos = -1
    for nombre, texto in fuentes:
        for ln in texto.splitlines():
            n = len(pal & {w for w in re.findall(r"\w{4,}", ln.lower())})
            if n > puntos:
                puntos, mejor, linea = n, nombre, ln
    if mejor is None:
        return "lo que Halo leyó"
    if "|" in mejor:  # "gmail_leer|Asunto del correo": la fuente ya viene con su asunto
        n, _, asunto = mejor.partition("|")
        return f"{FUENTE_LEGIBLE.get(n, n)}: {asunto}"[:120]
    tipo = next((v for k, v in FUENTE_LEGIBLE.items() if mejor.startswith(k)), mejor.split(",")[0].strip())
    asunto = ""
    if m := re.search(r"\|\s*([^|]{4,90}?)\s*\|", linea):  # "- id X: de Y | Asunto | fecha"
        asunto = m.group(1).strip()
    elif m := re.search(r"(?i)^asunto:\s*(.+)$", linea.strip()):
        asunto = m.group(1).strip()
    corto = " ".join(linea.split())[:70]
    return (f"{tipo}: {asunto}" if asunto else f"{tipo} ({corto})")[:120]


def puesto_actual(mem, maximo: int = 2) -> list[str]:
    """Los recuerdos vigentes que dicen su puesto ("El usuario trabaja como X en Y"), el mas nuevo primero."""
    with mem._lock:
        filas = mem.db.execute(
            "SELECT texto FROM recuerdos WHERE (texto LIKE 'El usuario trabaja como %' OR texto LIKE "
            "'El usuario es % en %' AND texto LIKE '%trabaj%') AND vigente_hasta IS NULL ORDER BY creado DESC LIMIT ?",
            (maximo,)).fetchall()
    return [f[0] for f in filas]


def con_nota(mensajes: list[dict], nota: str) -> list[dict]:
    """La nota va al final del ultimo mensaje (lo que cambia en cada pregunta): no toca lo que el modelo ya leyo."""
    if not mensajes or not isinstance(mensajes[-1].get("content"), str) or mensajes[-1]["content"].endswith(nota):
        return mensajes
    return [*mensajes[:-1], {**mensajes[-1], "content": mensajes[-1]["content"] + "\n\n" + nota}]


def _en_pedazos(pagina: str, largo: int = 3000) -> list[str]:
    """Una pagina (o un documento sin paginas) muy larga, en pedazos de tamano parecido con su encabezado: si no, un
    texto enorme le gana a todo solo por tener mas palabras y tapa la pagina que de verdad contesta."""
    if len(pagina) <= largo + 500:
        return [pagina]
    cabeza = pagina.split("\n", 1)[0] if pagina.startswith("--- Pagina") else ""
    cuerpo = pagina[len(cabeza):] if cabeza else pagina
    pedazos, i = [], 0
    while i < len(cuerpo):
        fin = min(len(cuerpo), i + largo)
        if fin < len(cuerpo):  # cortar en un fin de linea o de frase cercano, no a mitad de palabra
            corte = max(cuerpo.rfind("\n", i + largo // 2, fin), cuerpo.rfind(". ", i + largo // 2, fin))
            fin = corte + 1 if corte > 0 else fin
        trozo = cuerpo[i:fin].strip()
        if trozo:
            pedazos.append(f"{cabeza} (parte {len(pedazos) + 1})\n{trozo}" if cabeza else trozo)
        i = fin
    return pedazos


def _tramo_con_claves(pagina: str, claves: set[str], largo: int) -> str:
    """Si la pagina es larga, el tramo que mas palabras de la pregunta tiene (con su encabezado de pagina), para no
    cortar justo la parte que contesta."""
    if len(pagina) <= largo:
        return pagina
    cabeza = pagina.split("\n", 1)[0] if pagina.startswith("--- Pagina") else ""
    bajo = pagina.lower()
    pos = sorted(m.start() for k in claves for m in re.finditer(re.escape(k), bajo))
    if not pos:
        return pagina[:largo]
    mejor_ini, mejor_n, j = 0, -1, 0
    for i, ini in enumerate(pos):  # ventana que empieza en cada aparicion: cuantas caen dentro
        while j < len(pos) and pos[j] < ini + largo - 300:
            j += 1
        if j - i > mejor_n:
            mejor_n, mejor_ini = j - i, ini
    ini = max(0, mejor_ini - 300)  # un poco de lo de antes, para el contexto de la frase
    trozo = pagina[ini:ini + largo - len(cabeza) - 2]
    return trozo if ini == 0 or not cabeza else f"{cabeza}\n…{trozo}"


async def _medido(etapas: dict, nombre: str, coro):
    """Corre una fuente y anota cuanto tardo (en ms), llegue a tiempo o no."""
    t = time.perf_counter()
    try:
        return await coro
    finally:
        etapas[nombre] = int((time.perf_counter() - t) * 1000)


def sin_repetidos(hechos: list[tuple[str, object]]) -> list[tuple[str, object]]:
    """Un lote de datos sacados de una misma fuente, sin los repetidos: igual salvo acentos y mayusculas, o
    cubierto por otro del lote (mismas fechas, cifras y nombres, y casi las mismas palabras). Queda el mas completo."""
    from .. import anclas
    from ..memoria import _plano
    orden = sorted(range(len(hechos)), key=lambda i: -len(hechos[i][0]))  # primero los mas completos
    quedan: list[int] = []
    vistos: set[str] = set()
    for i in orden:
        h = hechos[i][0]
        p = " ".join(_plano(h).split())
        if p in vistos or any(anclas.cubre(h, hechos[j][0]) for j in quedan):
            continue
        vistos.add(p)
        quedan.append(i)
    return [hechos[i] for i in sorted(quedan)]


def _merece_revision(respuesta: str) -> bool:
    """Respuestas con varias cosas (lista) o con estados, fechas o montos: ahi se cuelan las contradicciones."""
    lineas = [ln for ln in respuesta.splitlines() if re.match(r"\s*(\d+[.)]|[-•*])\s", ln)]
    estados = re.search(r"(?i)pendiente|aprobad|vencid|cerrad|sin decisi|estado|plazo|debe|deuda|cita|audiencia|"
                        r"recib|\d{1,2}/\d{1,2}/\d{2,4}|\$\s?\d", respuesta)
    return len(lineas) >= 2 or bool(estados)


def _solo_forma(viejo: str, nuevo: str, sabido: str = "") -> bool:
    """Una correccion de forma no trae palabras nuevas: todo lo que dice ya estaba en el dato o en lo que se sabe del
    usuario (asi una revision no puede agregar "otra persona conto que..." ni cambiar de quien es el dato)."""
    def palabras(t: str) -> set[str]:
        t = unicodedata.normalize("NFKD", (t or "").lower())
        t = "".join(c for c in t if not unicodedata.combining(c))
        return {w for w in re.findall(r"[a-z0-9]{4,}", t)}
    nuevas = palabras(nuevo) - palabras(viejo) - palabras(sabido)
    return len(nuevas) <= 1


def _leer_objeto(texto: str) -> dict:
    a, b = texto.find("{"), texto.rfind("}")
    if a == -1 or b <= a:
        return {}
    try:
        d = json.loads(texto[a:b + 1])
        return d if isinstance(d, dict) else {}
    except json.JSONDecodeError:
        return {}


def _partir(texto: str, tam: int) -> list[str]:
    """Parte un texto largo en trozos de ~tam caracteres, cortando en saltos de pagina o de linea."""
    if len(texto) <= tam:
        return [texto]
    trozos, i = [], 0
    while i < len(texto):
        fin = min(len(texto), i + tam)
        if fin < len(texto):
            corte = max(texto.rfind("--- Pagina", i + tam // 2, fin), texto.rfind("\n", i + tam // 2, fin))
            fin = corte if corte > i else fin
        trozos.append(texto[i:fin])
        i = fin
    return trozos


def leer_lista(texto: str) -> list[str]:
    a, b = texto.find("["), texto.rfind("]")
    if a == -1 or b <= a:
        return []
    try:
        datos = json.loads(texto[a:b + 1])
    except json.JSONDecodeError:
        return []
    return [str(x).strip() for x in datos if isinstance(x, str) and str(x).strip()]

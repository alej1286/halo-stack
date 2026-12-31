"""Como se reconoce lo que el usuario pide: palabras, horas, fechas, saldos y saludos."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta

PIDE_ADJUNTOS = re.compile(r"\badjunt(o|os|a|as)\b.*\b(correo|mail|email|e-mail|gmail|mensaje)|"
                           r"\b(correo|mail|email|gmail)\b.*\badjunt")
DE_QUIEN = re.compile(r"\b(?:de|del)\s+(?!mi\b|mis\b|los\b|las\b|un\b|una\b|correo\b|adjunt)"
                      r"([A-Za-z0-9@.\-]+(?:\s+[A-Z][A-Za-z0-9.\-]+)?)", re.U)
PIDE_CORREOS = re.compile(r"\b(correos?|e-?mails?|mails?|gmail|bandeja)\b.*\b(nuevos?|sin leer|importantes?|"
                         r"llegado|llegaron|recibido|recib[ií]|pendientes?|hoy)\b|"
                         r"\b(nuevos?|importantes?)\b.*\b(correos?|e-?mails?|mails?)\b")
ESCRIBE_CORREO = re.compile(r"\b(manda|mandale|envia|enviale|escribe|escribele|redacta|responde|respondele|contesta|"
                            r"borrador|archiva|marca|borra)\b")
RE_MODO_CLAUDE = re.compile(r"\bclaude\b.*\bmodo (ahorro|equilibrado|normal|maximo|maxima)\b|"
                            r"\bmodo (?:de )?(ahorro|equilibrado|maximo)\b.*\bclaude\b")
PIDE_WA = re.compile(r"\b(whats ?app|wasap|guasap|whatsap)\b")
# "resumen de discord", "¿que hay nuevo en discord?", "ponme al dia con discord"
DISCORD_RESUMEN = re.compile(r"\bdiscord\b.*\b(resumen|resume|nuevo|nuevos|novedades|que hay|que se hablo|"
                             r"que paso|al dia|ultimo|sin leer)\b|\b(resumen|resume|nuevo|novedades|que hay|"
                             r"que se hablo|que paso|al dia|ultimo|sin leer)\b.*\bdiscord\b")
GRUPOS_WA = re.compile(r"\b(mis grupos|los grupos|en grupos|de grupos|grupos de whats ?app|grupos)\b")
# "¿que se hablo en mis grupos?" sin decir WhatsApp: sus grupos son los de WhatsApp (salvo que nombre otra app)
# "¿que se hablo en mis grupos?", "resumen de los grupos de hoy": todo, no algo en concreto
PALABRAS_RESUMEN = frozenset((
    "a al anoche app ayer comentan comentaron comento con cual cuentame dame de del dia dicen diciendo dijeron dijo dime el "
    "en esta estan favor grupo grupos ha habla hablado hablando hablo halo han hay haz hazme he horas hoy hubo importante "
    "interesante las leer leido lo los manana me mi mis no noche noticias novedades nuevo oye para pasa pasado paso ponme "
    "por que quiero resume resumeme resumen se sin tarde todos ultimas ultimo un util ver visto wasap whats whatsapp y ").split())


def pide_resumen_grupos(pregunta: str) -> bool:
    return all(w in PALABRAS_RESUMEN for w in re.findall(r"[a-z0-9]+", plano(pregunta).lower()))


SUS_GRUPOS = re.compile(r"\b(mis grupos|los grupos)\b")
OTRA_APP = re.compile(r"\b(discord|telegram|signal|facebook|slack|teams)\b")
MANDA_WA = re.compile(r"\b(manda|mandale|mandarle|envia|enviale|enviarle|escribe|escribele|escribirle|responde|"
                      r"respondele|contesta|contestale|dile|avisale)\b")
QUIEN_WA = re.compile(r"(?:\b(?:de|con|del chat de|el chat de|chat con|grupo|el grupo)\s+|"
                      r"\b[Qq]u[eé] (?:me )?(?:escribi[oó]|dijo|mand[oó]|puso|dice)\s+)"
                      r"(?!mi\b|mis\b|los\b|las\b|[Ww]hats|[Ww]asap|[Gg]uasap)([A-ZÁÉÍÓÚÑ][\wáéíóúñ.\-]+(?:\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñ.\-]+)?)")
MI_PARIENTE = re.compile(r"\bmi (esposa|esposo|mama|madre|papa|padre|hijo|hija|hermano|hermana|jefe|jefa|"
                         r"novia|novio|abuela|abuelo|tia|tio|prima|primo|suegra|suegro)\b")
DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
DIAS_ACENTO = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
PIDE_HORA = re.compile(r"^\W*(?:oye\W+|halo\W+)?(?:me dices |sabes )?(?:que|q) hora (?:es|son|tienes)\W*(?:ahora|ya)?\W*$")
PIDE_FECHA = re.compile(r"^\W*(?:oye\W+|halo\W+)?(?:que|q) (?:dia|fecha) es (?:hoy|mañana|manana|ayer)?\W*$|"
                        r"^\W*(?:a (?:cuanto|que) estamos|en que fecha estamos)( hoy)?\W*$")
PIDE_HORA_EN = re.compile(r"^\W*(?:oye\W+|halo\W+)?(?:me dices |sabes )?(?:que|q) hora (?:es|son|sera|hay) "
                         r"(?:ahora (?:mismo )?)?en (?:la ciudad de )?(.+?)(?: ahora(?: mismo)?| ya)?\W*$")
# ciudades y paises mas preguntados (sin acentos, como sale plano()); la hora sale del reloj y la zona, sin internet
ZONAS = {
    "madrid": "Europe/Madrid", "espana": "Europe/Madrid", "barcelona": "Europe/Madrid", "canarias": "Atlantic/Canary",
    "habana": "America/Havana", "la habana": "America/Havana", "cuba": "America/Havana",
    "miami": "America/New_York", "nueva york": "America/New_York", "new york": "America/New_York",
    "washington": "America/New_York", "florida": "America/New_York", "orlando": "America/New_York",
    "chicago": "America/Chicago", "houston": "America/Chicago", "dallas": "America/Chicago", "texas": "America/Chicago",
    "denver": "America/Denver", "los angeles": "America/Los_Angeles", "california": "America/Los_Angeles",
    "las vegas": "America/Los_Angeles", "toronto": "America/Toronto", "mexico": "America/Mexico_City",
    "ciudad de mexico": "America/Mexico_City", "cancun": "America/Cancun", "guatemala": "America/Guatemala",
    "el salvador": "America/El_Salvador", "san salvador": "America/El_Salvador", "honduras": "America/Tegucigalpa",
    "nicaragua": "America/Managua", "managua": "America/Managua", "costa rica": "America/Costa_Rica",
    "panama": "America/Panama", "republica dominicana": "America/Santo_Domingo", "santo domingo": "America/Santo_Domingo",
    "puerto rico": "America/Puerto_Rico", "venezuela": "America/Caracas", "caracas": "America/Caracas",
    "colombia": "America/Bogota", "bogota": "America/Bogota", "medellin": "America/Bogota",
    "ecuador": "America/Guayaquil", "quito": "America/Guayaquil", "peru": "America/Lima", "lima": "America/Lima",
    "bolivia": "America/La_Paz", "la paz": "America/La_Paz", "chile": "America/Santiago",
    "santiago de chile": "America/Santiago", "argentina": "America/Argentina/Buenos_Aires",
    "buenos aires": "America/Argentina/Buenos_Aires", "uruguay": "America/Montevideo",
    "montevideo": "America/Montevideo", "paraguay": "America/Asuncion", "brasil": "America/Sao_Paulo",
    "sao paulo": "America/Sao_Paulo", "londres": "Europe/London", "inglaterra": "Europe/London",
    "lisboa": "Europe/Lisbon", "portugal": "Europe/Lisbon", "paris": "Europe/Paris", "francia": "Europe/Paris",
    "roma": "Europe/Rome", "italia": "Europe/Rome", "berlin": "Europe/Berlin", "alemania": "Europe/Berlin",
    "moscu": "Europe/Moscow", "rusia": "Europe/Moscow", "dubai": "Asia/Dubai", "india": "Asia/Kolkata",
    "china": "Asia/Shanghai", "pekin": "Asia/Shanghai", "beijing": "Asia/Shanghai", "japon": "Asia/Tokyo",
    "tokio": "Asia/Tokyo", "corea": "Asia/Seoul", "seul": "Asia/Seoul", "australia": "Australia/Sydney",
    "sidney": "Australia/Sydney", "sydney": "Australia/Sydney",
}


def _hora_dicha(t: datetime) -> str:
    h = t.hour % 12 or 12
    parte = "de la mañana" if t.hour < 12 else ("de la tarde" if t.hour < 19 else "de la noche")
    return f"la {h}:{t.minute:02d} {parte}" if h == 1 else f"las {h}:{t.minute:02d} {parte}"


def hora_o_fecha(p_plano: str, ahora: datetime | None = None) -> str | None:
    """Respuesta exacta para '¿que hora es?', '¿que hora es en Madrid?' o '¿que dia es hoy?' (con el reloj de la PC);
    si no, None."""
    m = PIDE_HORA_EN.match(p_plano)
    lugar = m.group(1).strip() if m else ""
    if lugar not in ZONAS:
        lugar = re.sub(r"^(el|la|los|las) ", "", lugar)  # "en la India", "en el Peru"; "La Habana" va completa
    if m and lugar in ZONAS:
        from zoneinfo import ZoneInfo
        zona = ZoneInfo(ZONAS[lugar])
        aqui = ahora if ahora and ahora.tzinfo else datetime.now().astimezone()
        alla = aqui.astimezone(zona)
        dia = "" if alla.date() == aqui.date() else (" (ya es mañana allá)" if alla.date() > aqui.date()
                                                     else " (allá todavía es ayer)")
        dif = round((alla.utcoffset() - aqui.utcoffset()).total_seconds() / 3600, 1)
        dif_txt = "la misma hora que aquí" if dif == 0 else (
            f"{abs(dif):g} hora{'s' if abs(dif) != 1 else ''} {'más' if dif > 0 else 'menos'} que aquí")
        verbo = "Es" if alla.hour % 12 == 1 else "Son"
        return f"En {lugar.title()} {verbo.lower()} {_hora_dicha(alla)}{dia}: {dif_txt}."
    ahora = ahora or datetime.now()
    if PIDE_HORA.match(p_plano):
        h = ahora.hour % 12 or 12
        parte = "de la mañana" if ahora.hour < 12 else ("de la tarde" if ahora.hour < 19 else "de la noche")
        return f"Son las {h}:{ahora.minute:02d} {parte}." if h != 1 else f"Es la 1:{ahora.minute:02d} {parte}."
    if PIDE_FECHA.match(p_plano):
        dia = ahora
        if "manana" in p_plano or "mañana" in p_plano:
            dia = ahora + timedelta(days=1)
        elif "ayer" in p_plano:
            dia = ahora - timedelta(days=1)
        cual = "Mañana es" if dia > ahora else ("Ayer fue" if dia < ahora else "Hoy es")
        return f"{cual} {DIAS_ACENTO[dia.weekday()]} {dia.day} de {MESES[dia.month - 1]} de {dia.year}."
    return None


# "¿cuanto debo?", "¿me alcanza?", "¿cuanto tengo?": se contesta con los saldos del banco (de menos de 1 hora), sin
# mandar al agente a planear (3 rondas con el modelo local: ~40 s)
SALDO_PREG = re.compile(r"\b(debo|saldo|saldos|cuanto tengo|tengo en|me alcanza|alcanza|me falta|me queda|cuanto hay|"
                        r"cuanto me queda|cuanto falta)\b")
# "¿cuanto me sobra?", "¿cuanto puedo gastar?", "¿cuanto tengo libre?": el presupuesto ya calculado
PIDE_LIBRE = re.compile(r"\b(me sobra|sobra|puedo gastar|tengo libre|libre para gastar|presupuesto)\b")
# una cuenta o tarjeta en particular ("¿cuanto debo en la Amex?"): no se sueltan los saldos de las demas
UNA_CUENTA = re.compile(r"\b(en la|en el|de la|del) (amex|american express|visa|mastercard|discover|chase|capital one|"
                        r"citi|sofi|wells|bank of america|boa|tarjeta \w+|cuenta \w+)\b")


def solo_la_cuenta(saldos: str, p: str) -> str:
    """"¿Cuanto debo en la Amex?": solo las lineas de esa cuenta (y si pregunta lo que debe, solo las de credito).
    El modelo nombraba tambien la cuenta de ahorros del mismo banco: lo que no ve, no lo suelta."""
    m = UNA_CUENTA.search(p)
    if not m:
        return saldos
    nombre = m.group(2)
    claves = {"amex": ("amex", "american express"), "american express": ("amex", "american express")}.get(
        nombre, (nombre.replace("tarjeta ", "").replace("cuenta ", ""),))
    cab, _, cuerpo = saldos.partition("\n")
    lineas = [x for x in cuerpo.splitlines() if any(k in plano(x).lower() for k in claves)]
    if re.search(r"\b(debo|deuda|debe|pagar)\b", p):
        lineas = [x for x in lineas if "credit" in x.lower()] or lineas
    return (cab + "\n" + "\n".join(lineas)) if lineas else saldos


BANCO = re.compile(r"\b(banco|bancos|cuenta|cuentas|tarjeta|tarjetas|dinero|plata|saldo|saldos|ahorro|ahorros|"
                   r"debo|deuda|deudas|chequera|checking|savings)\b")
PIDE_AGENDA = re.compile(r"\b(calendario|agenda|citas?|eventos?|reuniones?|compromisos?)\b|"
                         r"\bque tengo (hoy|manana|pasado manana|esta semana|la semana que viene|el (lunes|martes|"
                         r"miercoles|jueves|viernes|sabado|domingo))\b")


def rango_agenda(p: str, hoy: datetime) -> tuple[datetime, int]:
    """(desde, dias) de lo que pregunta: hoy, mañana, pasado mañana, un dia de la semana, esta semana; si no dice,
    los proximos 7 dias."""
    p = p.lower()
    base = hoy.replace(hour=0, minute=0, second=0, microsecond=0)
    if "pasado manana" in p:
        return base + timedelta(days=2), 1
    if re.search(r"\bmanana\b", p):
        return base + timedelta(days=1), 1
    if re.search(r"\bhoy\b", p):
        return base, 1
    m = re.search(r"\b(lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b", p)
    if m:
        dif = (DIAS.index(m.group(1)) - base.weekday()) % 7
        return base + timedelta(days=dif or (7 if "proximo" in p or "que viene" in p else 0)), 1
    if "semana que viene" in p or "proxima semana" in p:
        return base + timedelta(days=7 - base.weekday()), 7
    return base, 7


# la pregunta habla de ti: "mi", "tengo", "trabajo", "debo"...
_SOLO_SALUDO = re.compile(r"^(hola|hey|oye|ey|buenas|buenas (tardes|noches)|buenos dias|buen dia|que tal|"
                          r"saludos)( halo| jarvis)?$")
_ME_OYES = re.compile(r"^(hola |oye |halo )?(me (oyes|escuchas)|estas ahi|estas ahi halo|me copias)$")


def saludo_corto(p_plano: str, ahora: datetime | None = None) -> str | None:
    """Solo un saludo o "¿me oyes?": respuesta corta al instante, sin modelo."""
    t = re.sub(r"[¿?¡!.,]", " ", p_plano.lower())
    t = " ".join(t.split())
    if _ME_OYES.match(t):
        return "Sí, te oigo."
    if _SOLO_SALUDO.match(t):
        h = (ahora or datetime.now()).hour
        return "Buenos días." if 5 <= h < 12 else "Buenas tardes." if 12 <= h < 19 else "Buenas noches."
    return None


TUYO = re.compile(r"\b(mi|mis|me|yo|tengo|tuve|tenia|mio|mia|mios|mias|nuestro|nuestra|nuestros|nuestras|conmigo|"
                  r"trabajo|vivo|debo|pago|gano|cobro|necesito|puedo|estoy|soy|fui)\b")


def pide_saldo(p: str) -> bool:
    """¿Pregunta por la plata que tiene o debe? ("¿cuanto tengo en el banco?", "¿me alcanza?"). "¿que tengo en el
    calendario?" tambien dice "tengo en", pero no es de dinero: sin palabra de banco o de dinero no cuenta."""
    p = p.lower()
    return bool(SALDO_PREG.search(p) and (BANCO.search(p) or DE_DINERO.search(p)))


# respuestas que no dicen nada ("no se dispone", "consulte el documento"): un revisor no puede cambiar a esto
NO_SE_SABE = re.compile(r"no se (?:dispone|puede determinar|puede saber)|no (?:tengo|hay|dispongo de) (?:ese |esa |la |el )?"
                        r"(?:dato|informacion|fecha)|no (?:lo )?encuentro|no encontre|consulte|contacte "
                        r"directamente|con la informacion disponible")
# preguntas de dinero: van con todos sus pagos fijos a la vista
DE_DINERO = re.compile(r"\b(pago|pagos|pagar|pague|pagas|alcanza|alcanzar|seguro|prestamo|prestamos|cuota|renta|"
                       r"factura|facturas|gasto|gastos|gasto fijo|deuda|deudas|debo|dinero|plata|presupuesto|"
                       r"ahorro|ahorrar|mensualidad|cobro|cobran|cargo|cargos)\b")
PIDE_CODIGO = re.compile(r"\b(c[oó]digo|script|programa|programar|comando|f[oó]rmula|json|python|html|regex)\b", re.I)
CHARLA = re.compile(r"^(hola|buenas|buenos|gracias|ok|okay|vale|perfecto|genial|chao|adios|que tal|como estas|"
                    r"como andas|como te va|como vas|como te sientes|que haces|jaja|bien|muy bien|si|no|claro)\b")
SOBRE_MI = re.compile(r"\b(mi|mis|me|yo|conmigo|recuerdas|te dije|te conte|sabes de mi|mio|mia)\b")
PREGUNTA_DE_HECHOS = re.compile(
    r"^(que|quien|quienes|cual|cuales|cuando|donde|como|cuanto|cuantos|cuanta|cuantas|por que|para que|es cierto|"
    r"es verdad|existe|explica|explicame|dime|cuentame|sabes|investiga|busca|averigua|compara)\b")
NUEVA_REGLA = re.compile(r"^\s*(nueva regla|regla nueva|regla|agrega (una|esta) regla|anade (una|esta) regla)\b[\s:,.-]*")
# "¿como se llama mi hijo?", "mi esposa se llama?", "¿como me llamo?"
PREGUNTA_NOMBRE = re.compile(r"^\s*(como|cual es el nombre de|cual es)?\s*(se llama )?(mi|el nombre de mi) "
                             r"(hijo|hija|esposa|esposo|mama|madre|papa|padre)( se llama)?\s*\??\s*$"
                             r"|^\s*como se llama mi (hijo|hija|esposa|esposo|mama|madre|papa|padre)\s*\??\s*$")
PREGUNTA_MI_NOMBRE = re.compile(r"^\s*(como me llamo|cual es mi nombre( completo)?)\s*\??\s*$")
# el usuario ensena o corrige algo de su vida: se aplica en su memoria antes de contestar
ENSENA = re.compile(r"\b(correccion|corrige|corrijo|corregir|no es asi|esta mal|en realidad|se escribe|sin acentos?|"
                    r"con acentos?|sin tilde|con tilde|ya no|ahora (vivo|vivimos|trabajo)|recuerda que|anota que|"
                    r"apunta que|guarda que|actualiza|cambia(lo)? a|cambio de)\b"
                    # "mi hijo se llama X" (un dato, no la pregunta "¿como se llama mi hijo?")
                    r"|^(?!.*\?)(?!\s*(como|cual|quien)\b).*\b(mi|mis|su|nuestro|nuestra)\s+\w+\s+se llama\s+\w+")
# preguntas sobre la propia conversacion: nunca se buscan en internet
SOBRE_LA_CHARLA = re.compile(r"\b(que|lo que) (te )?(pregunte|dije|hablamos|te pedi|conversamos)\b|"
                             r"\b(anteriormente|hace un momento|lo ultimo que)\b", re.I)
# una pregunta que sigue hablando del documento que acaba de pasar
SOBRE_EL_DOCUMENTO = re.compile(
    r"\b(el documento|ese documento|el archivo|el pdf|el foia|completo|entero|todas las paginas|revisalo|"
    r"rev[ií]salo|pagina|paginas|que mas dice|que dice)\b")
# palabras que indican que el usuario hablo de si mismo (filtro barato antes de gastar GPU)
PERSONAL = re.compile(
    r"\b(mi|mis|me|yo|mio|mia|tengo|soy|estoy|trabajo|vivo|prefiero|me gusta|odio|esposa|esposo|"
    r"hijo|hija|mama|papa|jefe|cumpleanos|siempre|nunca|quiero|voy a|planeo)\b", re.I)
RE_RECUERDA = re.compile(r"^\s*(?:por favor\s*,?\s*)?(?:recuerda|apunta|anota|guarda|memoriza)(?:\s+que)?\s*[:,]?\s+(.+)$", re.I)
# "¿cuanto Claude llevo?", "¿como voy de consumo de Claude?", "¿cuanto me queda de Claude?"
RE_CONSUMO_CLAUDE = re.compile(r"\b(cuanto|como voy|como va|que tanto|consumo|limite|queda|gastado|usado|uso)\b.*"
                               r"\bclaude\b|\bclaude\b.*\b(consumo|limite|cuota|me queda|llevo|gastado|usado)\b")
RE_OLVIDA = re.compile(r"^\s*(?:por favor\s*,?\s*)?(?:olvida|borra|elimina)(?:\s+(?:lo de|que|el recuerdo de|eso de))?\s*[:,]?\s+(.+)$", re.I)


def plano(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


# El modelo local (9B) como respaldo en preguntas de datos: solo lo escrito, corto, y revisado antes de decirlo
LOCAL_ESTRICTO = {"personal", "google", "actual", "resumen", "complejo", "pesado", "normal"}
# "¿donde trabajo?", "¿en que trabajo?", "¿cual es mi puesto?", "¿de que trabajo?", "¿a que me dedico?"
PREGUNTA_TRABAJO = re.compile(r"\b(d[oó]nde|en que|de que|para quien|para que empresa) trabajo\b|\bmi (puesto|cargo|"
                              r"empleo|trabajo actual)\b|\ba que me dedico\b|\bcual es mi (puesto|cargo|trabajo)\b")
# fin de frase: punto, ! o ? seguido de espacio, sin cortar abreviaturas (Dra. M. EE. UU. Apt. St.) ni numeros
FIN_DE_FRASE = re.compile(r"(?<!\b[A-ZÁÉÍÓÚÑ])(?<!\b[A-Z][a-z])(?<!\b[A-Z][a-z]{2})(?<!\bUU)(?<!\bEE)(?<!\b\d)"
                          r"[.!?]+[\"')]*\s+(?=[A-ZÁÉÍÓÚÑ¿¡\"(\d])")
ORIGENES_CACHE = ("telefono", "voz", "llamada", "halo", "reloj", "web")
# pide un consejo, una idea o una explicacion general (no un dato de su vida): el modelo puede usar lo que sabe
PIDE_CONSEJO = re.compile(r"(?i)\b(recomiend|recomendaci|aconsej|consejo|sugier|sugerenc|ideas? (para|de)|"
                          r"qu[eé] (puedo|podr[ií]a|deber[ií]a) hacer|c[oó]mo (puedo|hago|hacer|se hace|mejorar)|"
                          r"expl[ií]ca|qu[eé] (es|significa) (un|una|el|la)\b)")

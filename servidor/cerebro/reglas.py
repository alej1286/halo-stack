"""Tus reglas para la memoria, como chequeos fijos que corren ANTES de guardar cualquier dato (no dependen de que el
modelo "se acuerde"). Lo que no pasa queda en cuarentena con el motivo, nunca se pierde en silencio.

Confianza de cada dato:
- confirmado: lo dijiste tu, un documento tuyo, o un correo/chat directo contigo.
- por_confirmar: lo comentaron en un grupo, lo dedujo la IA buscando, o una noticia sin fuente oficial.
"""
from __future__ import annotations

import re
import unicodedata

CONFIRMADO, POR_CONFIRMAR = "confirmado", "por_confirmar"


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


DE_GRUPO = re.compile(r"\b(grupo|grupos|discord|canal #|en el chat de grupo)\b")
AJENO = re.compile(r"\b(otra persona|otras personas|alguien|un miembro|una persona|varios miembros|experiencia ajena|"
                   r"se comento|se comentaron|comentaron|contaron|conto|segun comentarios)\b")
# frases que convierten lo de otro en algo del usuario
COMO_SI_FUERA_SUYO = re.compile(r"\b(te informaron|te dijeron que tienes|tienes una cita|tu corte|tu jueza|tu juez|"
                                r"tu audiencia|tu caso|del caso del usuario|la jueza del usuario|el juez del usuario|"
                                r"la corte del usuario|el usuario tiene (una )?(cita|corte|audiencia))\b")
SECRETO = re.compile(r"(sk-ant-[a-z0-9_-]{10,}|sk-[a-z0-9]{20,}|gsk_[a-z0-9]{20,}|AIza[0-9a-z_-]{20,}|"
                     r"\bcontrase(n|ñ)a\s*(es|:)\s*\S+|\bpassword\s*(is|:)\s*\S+)", re.I)
TARJETA = re.compile(r"\b(?:\d[ -]?){15,16}\b")
SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# la etiqueta con la que el sistema le muestra un dato al modelo ("[POR CONFIRMAR · documento tuyo]", "[790] (...)")
# nunca es parte del dato: si un modelo la copia al corregir un recuerdo, se quita antes de guardar
ETIQUETA_PEGADA = re.compile(r"^\s*(?:\[\d+\]\s*)?\(?\s*\[(?:por[ _]confirmar|confirmado)\s*·[^\]]*\]\s*\)?\s*", re.I)


def sin_etiqueta(texto: str) -> str:
    t, antes = texto or "", None
    while antes != t:
        antes, t = t, ETIQUETA_PEGADA.sub("", t)
    return t


# "(por_confirmar)" escrito dentro del dato: la duda es una marca del dato, no parte del texto
DUDA_EN_TEXTO = re.compile(r"\s*\((?:por[ _]confirmar|sin confirmar)\)", re.I)
# lo que es una deduccion y no un hecho ("sugiere que", "probablemente")
DEDUCCION = re.compile(r"\b(sugiere|sugieren|lo que sugiere|probablemente|al parecer|parece que|posiblemente|"
                       r"se deduce|sin confirmar)\b")
# un dato que no dice de quien habla ("Su numero es...", "Es el barbero...", "La persona mencionada..."): suelto en la
# memoria no se sabe de quien es, y el grafo lo termina pegando a quien no es
SIN_SUJETO = re.compile(r"^(su|sus|es|son|era|eran|fue|tiene|tienen|ella|la persona mencionada|el mencionado|"
                        r"la mencionada|esta persona|dicha persona)\b")


# un dato que quedo como texto de programa ("{'fecha': ..., 'detalle': ...}"): el modelo devolvio un objeto
COMO_CODIGO = re.compile(r"^\s*[\[{]|'(fecha|detalle|fuente|texto|hecho)'\s*:")
# lo que no es un dato duradero de su vida: publicidad, noticias de grupos, avisos del dia
NO_DURADERO = re.compile(r"\b(oferta|ofertas|promocion|promociones|descuento|apr de introduccion|apr introductori|"
                         r"boletin|newsletter|suscribete|resumen diario de entregas|para la fecha actual|tiroteo|"
                         r"se reporto un|accidente de transito|noticias? de ultima hora|verificar (la|su|tu) cuenta|"
                         r"completar la configuracion|configuracion del perfil|estado de cuenta (mas reciente|disponible)|"
                         r"saldo del estado de cuenta|realizo (el )?pagos? (de|a) la tarjeta|pagos? a la tarjeta)\b")
# lo que cuenta OTRA inteligencia artificial (Muse, otro asistente): es su resumen, no la fuente
OTRA_IA = re.compile(r"\b(muse|meta ai|chatgpt|gemini) (informo|dijo|reporto|indico|conto)\b")
# un dato que dice que sale de la propia memoria: no es una fuente, es repetir lo que ya se sabia
DE_LA_MEMORIA = re.compile(r"\((?:fuente: )?memoria(?: del usuario)?\b|\bsegun (?:la|su) memoria\b|"
                           r"\bfuente: memoria\b")
# "presente", "continuan viviendo" en un dato de un documento o correo viejo: era presente ENTONCES
PRESENTE = re.compile(r"(?:[-\u2011\u2013]\s*presente\b|\bhasta (?:el )?presente\b|\bal presente\b|\bactualmente\b|"
                      r"\bcontinuan? viviendo\b|\btodavia viven?\b|\bhasta hoy\b|\bhasta la fecha\b)")


def presente_viejo(p: str, hoy_ano: int) -> bool:
    anos = [int(a) for a in re.findall(r"\b(19\d\d|20\d\d)\b", p)]
    return bool(PRESENTE.search(p)) and bool(anos) and max(anos) < hoy_ano - 1


def revisar(texto: str, origen: str) -> tuple[str | None, str, str]:
    """Devuelve (texto a guardar o None, confianza, motivo si se rechazo o se marco)."""
    t = sin_etiqueta(" ".join((texto or "").split()))
    dudoso = bool(DUDA_EN_TEXTO.search(t))
    t = DUDA_EN_TEXTO.sub("", t).strip()
    p = _plano(t)
    if len(t) < 12:
        return None, "", "regla: dato vacio o demasiado corto"
    if origen != "usuario" and SIN_SUJETO.match(p):
        return None, "", "regla: el dato no dice de quien habla (tiene que nombrar a la persona o la cosa)"
    if SECRETO.search(t):
        return None, "", "regla: nunca se guardan claves, tokens ni contrasenas"
    if TARJETA.search(t) or SSN.search(t):
        return None, "", "regla: nunca se guardan numeros de tarjeta ni de seguro social completos"
    if origen != "usuario":
        if COMO_CODIGO.search(t):
            return None, "", "regla: el dato quedo como texto de programa, no como frase"
        if NO_DURADERO.search(p):
            return None, "", "regla: no es un dato duradero de tu vida (publicidad, noticia o aviso del dia)"
        if DE_LA_MEMORIA.search(p):
            return None, "", "regla: dice que sale de la propia memoria (no es una fuente nueva)"
        if OTRA_IA.search(p):
            return t, POR_CONFIRMAR, "lo cuenta otra inteligencia artificial: queda por confirmar con la fuente"
        import datetime as _dt
        if origen in ("archivo", "fuente", "keep") and presente_viejo(p, _dt.date.today().year):
            return t, POR_CONFIRMAR, "dice 'presente' pero viene de una fuente vieja: queda por confirmar"
    if DE_GRUPO.search(p):
        if COMO_SI_FUERA_SUYO.search(p) and not AJENO.search(p):
            return None, "", ("regla: lo que cuenta otra persona en un grupo no es del usuario "
                              "(se guardo como si fuera tuyo)")
        return t, POR_CONFIRMAR, "viene de un grupo: queda por confirmar"
    if origen in ("investigacion", "habitos"):
        return t, POR_CONFIRMAR, "lo dedujo el sistema: queda por confirmar"
    if dudoso or (origen != "usuario" and DEDUCCION.search(p)):
        return t, POR_CONFIRMAR, "es una deduccion o estaba marcado como dudoso: queda por confirmar"
    return t, CONFIRMADO, ""


def etiqueta(origen: str, confianza: str, texto: str = "") -> str:
    """Como se le presenta el dato al modelo que contesta (para que diga de donde sale y no lo de por seguro)."""
    de = {"usuario": "lo dijiste tu", "archivo": "documento tuyo", "fuente": "correo/chat/agenda",
          "auto": "de tus conversaciones", "investigacion": "buscado por el sistema", "habitos": "deducido",
          "keep": "nota tuya de Google Keep"}.get(
        origen, origen or "?")
    if DE_GRUPO.search(_plano(texto)):
        de = "grupo de WhatsApp/Discord"
    return f"[{'POR CONFIRMAR' if confianza == POR_CONFIRMAR else 'confirmado'} · {de}]"


# ---- clase de recuerdo (fase 2): hecho estable, estado que cambia, episodio de un dia ----
_ESTADO = re.compile(
    r"\b(trabaja (como|en|para)|vive en|reside en|su (medico|doctor|doctora|pediatra|dentista|abogad[oa]|"
    r"jefe|jefa|direccion|telefono|correo|plan|seguro|banco|carro|auto) (es|son|actual)|"
    r"tiene (un|una) (cita|plan|seguro|carro|auto|cuenta|prestamo|deuda)|esta (casad[oa]|embarazada|de baja|"
    r"desemplead[oa])|el saldo|tiene \$?[\d.,]+ (en|de)|paga\b.{0,40}\b(cada mes|al mes|mensual)|"
    r"(renta|alquiler) mensual|su (salario|sueldo|renta|alquiler)|actualmente|ahora (es|esta|tiene|trabaja|vive))\b")
_PASADO = re.compile(
    r"\b(envio|envi[oó]|firmo|llego|pago|recibio|fue|tuvo|compro|llamo|hizo|vendio|viajo|termino|empezo|"
    r"presento|aprobo|nego|ocurrio|paso|dijo|escribio|mando|visito|nacio|murio|se mudo|se caso)\b")
_FECHA_CONCRETA = re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b|\b\d{1,2} de [a-z]+ de \d{4}\b")


def clase_de(texto: str) -> str:
    """"estado" (vale hasta que cambia: donde trabaja, donde vive, su medico, un saldo), "episodio" (paso un dia: algo
    con fecha concreta y verbo en pasado) o "hecho" (estable). Por reglas: sin modelo y sin adivinar."""
    p = _plano_simple(texto)
    if _ESTADO.search(p):
        return "estado"
    if _FECHA_CONCRETA.search(p) and _PASADO.search(p):
        return "episodio"
    return "hecho"


def _plano_simple(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")

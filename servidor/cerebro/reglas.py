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

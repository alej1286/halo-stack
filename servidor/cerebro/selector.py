"""Modo automatico: elige el modelo segun la pregunta (rapido y eficiente).

La decision se toma con reglas simples (menos de un milisegundo), antes de llamar a ningun modelo:
- saludos y charla corta        -> el modelo local rapido (sin internet, responde al instante)
- cosas tuyas o de tu familia   -> modelo local (tus datos no salen de la PC)
- Gmail, Drive, calendario...   -> Gemini (usa mejor las herramientas); si no hay, el local
- noticias, precios, hoy...     -> se busca en internet y Gemini resume con fuentes
- foto                          -> Gemini (ve imagenes)
- preguntas complejas o largas  -> Gemini Flash; en el chat, las muy pesadas van a Gemini Pro
Si el modelo elegido falla (por ejemplo se acabo la cuota gratis), responde el local.
"""
from __future__ import annotations

import re
import unicodedata

from .herramientas import NECESITA_GOOGLE, NECESITA_INTERNET, NECESITA_TELEFONO


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[¿?¡!.,;:]", " ", t).strip()


SALUDO = re.compile(r"^(hola|oye|hey|buenas( tardes| noches)?|buenos dias|buen dia)\b\s*")
CHARLA = re.compile(r"^(hola|buenas|buenos|gracias|ok|okay|vale|perfecto|genial|chao|adios|que tal|como estas|"
                    r"como andas|como te va|como vas|que haces|jaja|bien|muy bien|si|no|claro|dale|listo)\b")
PERSONAL = re.compile(r"\b(mi|mis|me|yo|conmigo|recuerdas|te dije|te conte|sabes de mi|mio|mia|mi esposa|mi hijo|"
                      r"mi familia|mi casa|mi trabajo|mis jefes)\b")
COMPLEJO = re.compile(r"\b(explica|explicame|por que|porque|como funciona|compara|comparame|diferencia|analiza|"
                      r"analizame|resume|resumeme|redacta|escribe|traduce|planifica|plan|estrategia|ventajas|"
                      r"desventajas|recomienda|recomiendame|codigo|programa|script|funcion|error|calcula|ecuacion|"
                      r"matematica|demuestra|investiga|paso a paso|detalle|detallado)\b")
CODIGO = re.compile(r"\b(codigo|programa|programar|script|funcion|python|javascript|sql|bug|compilar)\b")
PESADO = re.compile(r"\b(codigo|programa|script|ecuacion|demuestra|analiza|analizame|investiga|paso a paso|"
                    r"detallado|estrategia)\b")

# preferencias por tipo de pregunta (el primero que este listo). "LOCAL" = el modelo local preferido:
# se usa UNO solo porque la GPU (8 GB) no tiene lugar para los dos y cambiar de uno a otro tarda 5-8 s.
RUTAS = {
    "charla": ["LOCAL", "gemini"],
    "personal": ["LOCAL", "gemini"],
    "google": ["gemini", "LOCAL"],
    "actual": ["gemini", "LOCAL", "claude_pro"],
    "foto": ["gemini", "claude_pro", "anthropic", "openai", "LOCAL"],
    "complejo": ["gemini", "claude_pro", "LOCAL"],
    "pesado": ["gemini_pro", "gemini", "claude_pro", "LOCAL"],
    "normal": ["gemini", "LOCAL"],
    "corto": ["LOCAL", "gemini"],
}


def local_preferido(activos: dict, preferido: str = "local") -> str | None:
    """El modelo local que se usa para todo (respuestas y aprendizaje), asi nunca se cambia de modelo."""
    if preferido in activos and activos[preferido].get("tipo") == "ollama":
        return preferido
    return next((k for k, v in activos.items() if v.get("tipo") == "ollama"), None)


def tipo_de_pregunta(pregunta: str, origen: str = "telefono", foto: bool = False,
                     google_conectada: bool = False, telefono: bool = False) -> str:
    if foto:
        return "foto"
    p = _plano(pregunta)
    sin_saludo = SALUDO.sub("", p).strip()
    palabras = len(sin_saludo.split())
    if not sin_saludo or (palabras <= 6 and CHARLA.search(sin_saludo)):
        return "charla"
    if CODIGO.search(sin_saludo):  # programar: modelo fuerte (aunque diga "archivos" o "documento")
        return "pesado" if origen != "llamada" else "complejo"
    if (google_conectada and NECESITA_GOOGLE.search(pregunta)) or (telefono and NECESITA_TELEFONO.search(pregunta)):
        return "google"  # tus cuentas o tu celular: un modelo que use bien las herramientas
    if NECESITA_INTERNET.search(pregunta):
        return "actual"
    if COMPLEJO.search(sin_saludo) or palabras > 25:
        # en llamada importa la rapidez: nada de Pro
        return "pesado" if origen != "llamada" and (PESADO.search(sin_saludo) or palabras > 60) else "complejo"
    if PERSONAL.search(sin_saludo) and palabras <= 15:
        return "personal"
    if palabras <= 8:
        return "corto"
    return "normal"


def elegir(pregunta: str, activos: dict, origen: str = "telefono", foto: bool = False,
           google_conectada: bool = False, local: str = "local", tipo: str | None = None) -> tuple[str | None, str]:
    """Devuelve (proveedor, tipo). proveedor None si no hay ninguno listo."""
    tipo = tipo or tipo_de_pregunta(pregunta, origen, foto, google_conectada)
    elegido_local = local_preferido(activos, local)
    for nombre in RUTAS[tipo]:
        nombre = elegido_local if nombre == "LOCAL" else nombre
        if nombre and nombre in activos:
            return nombre, tipo
    return (next(iter(activos)) if activos else None), tipo

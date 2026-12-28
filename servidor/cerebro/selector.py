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

from .herramientas import (NECESITA_EXPEDIENTE, NECESITA_FINANZAS, NECESITA_GOOGLE, PIDE_SU_DIA,
                           PREGUNTA_POR_ALGUIEN)
from .config import RESPALDOS_GRATIS, entrena_con_datos
from .herramientas import NECESITA_INTERNET, NECESITA_TELEFONO


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[¿?¡!.,;:]", " ", t).strip()


SALUDO = re.compile(r"^(hola|oye|hey|buenas( tardes| noches)?|buenos dias|buen dia)\b\s*")
CHARLA = re.compile(r"^(hola|buenas|buenos|gracias|ok|okay|vale|perfecto|genial|chao|adios|que tal|como estas|"
                    r"como andas|como te va|como vas|que haces|jaja|bien|muy bien|si|no|claro|dale|listo)\b")
# lo que de verdad pide internet aunque hable de ti ("precio de mi seguro" no; "busca..." si)
INTERNET_FUERTE = re.compile(r"\b(busca|buscame|en internet|noticia|noticias|precio|precios|clima|pronostico|"
                             r"temperatura|va a llover|dolar|euro|bitcoin|cotiza|cotizacion|quien gano|resultado|"
                             r"marcador|elecciones?|tiempo hace|hace frio|hace calor|llueve|lluvia|trafico)\b")
# preguntas sobre su propia vida: su familia, donde vive, su nombre ("¿donde vivimos actualmente?")
SOBRE_SU_VIDA = re.compile(r"\b(mi|mis|me llamo|como me llamo|mi nombre|vivo|vivimos|nuestra|nuestro|nuestros|"
                           r"nuestras)\b")
# verbos en primera persona ("¿cuando llegue?", "¿donde vivi?", "¿cuando naci?"): la pregunta es de su vida aunque no
# diga "mi". Con acento final (llegué, viví) o los irregulares mas comunes.
_PRIMERA = re.compile(r"\b(\w{3,}[éí]|fui|estuve|tuve|hice|puse|vine|dije|supe|pude|quise|traje|anduve)\b", re.I)
_NO_ES_PRIMERA = {"aquí", "allí", "ahí", "así", "café", "bebé", "josé", "perú", "maní", "ají", "colibrí", "esquí",
                  "sofá", "rubí", "jabalí", "tabú", "menú", "también", "después", "través", "inglés", "francés"}


def primera_persona(pregunta: str) -> bool:
    return any(m.group(1).lower() not in _NO_ES_PRIMERA for m in _PRIMERA.finditer(pregunta or ""))


PERSONAL = re.compile(r"\b(mi|mis|me|yo|conmigo|recuerdas|te dije|te conte|sabes de mi|mio|mia|mi esposa|mi hijo|"
                      r"mi familia|mi casa|mi trabajo|mis jefes)\b")
COMPLEJO = re.compile(r"\b(explica|explicame|por que|porque|como funciona|compara|comparame|diferencia|analiza|"
                      r"analizame|resume|resumeme|redacta|escribe|traduce|planifica|plan|estrategia|ventajas|"
                      r"desventajas|recomienda|recomiendame|codigo|programa|script|funcion|error|calcula|ecuacion|"
                      r"matematica|demuestra|investiga|paso a paso|detalle|detallado)\b")
CODIGO = re.compile(r"\b(codigo|programa|programar|script|funcion|python|javascript|sql|bug|compilar)\b")
PESADO = re.compile(r"\b(codigo|programa|script|ecuacion|demuestra|analiza|analizame|investiga|paso a paso|"
                    r"detallado|estrategia)\b")

# preferencias por tipo de pregunta, de mejor a peor (se usa el primero listo; si falla, el siguiente).
# Gratis: "gemini" (el mas capaz), "gemini_rapido", "groq" (el mas rapido); el modelo de cada uno lo elige
# catalogo.py (el mejor gratis comprobado, revisado cada 12 horas). Claude Pro (tu suscripcion) para lo dificil.
# "LOCAL" = el modelo de tu PC: instantaneo, privado y sin limites (charla y cosas tuyas).
# Uno solo local porque la GPU (8 GB) no tiene lugar para dos y cambiar tarda 5-8 s.
RUTAS = {
    "charla": ["LOCAL", "gemini_rapido", "groq"],
    # tus datos: Claude Pro (usa tu memoria sin inventar); el local pequeno confundia nombres
    "personal": ["claude_pro", "LOCAL", "gemini"],
    "corto": ["LOCAL", "groq", "gemini_rapido"],
    # cultura general (no habla de ti ni de nadie de tu vida): sin tus datos, al mas rapido
    "general": ["groq", "gemini_rapido", "claude_pro", "LOCAL"],
    "normal": ["groq", "gemini_rapido", "gemini", "claude_pro", "LOCAL"],
    "actual": ["gemini", "groq", "gemini_rapido", "claude_pro", "LOCAL"],   # con la busqueda web hecha antes
    "google": ["claude_pro", "gemini", "gemini_rapido", "groq", "LOCAL"],   # tus cuentas: tu Claude Pro con las herramientas de Halo
    "foto": ["gemini", "gemini_rapido", "claude_pro", "anthropic", "openai", "LOCAL"],
    "complejo": ["claude_pro", "gemini", "gemini_pro", "groq", "LOCAL"],
    "pesado": ["claude_pro", "gemini_pro", "gemini", "groq", "LOCAL"],
    # resumir datos que el codigo ya trajo (WhatsApp, correos nuevos): rapido y fiable
    "resumen": ["claude_pro", "gemini_rapido", "gemini", "groq", "LOCAL"],
}
# en una llamada importa la rapidez: Groq y Flash van primero
RUTAS_LLAMADA = {
    # en llamada, lo personal y lo corto no los contesta el modelo local (contestaba de memoria, sin revisar
    # nada, y a veces inventaba): un modelo de la nube que use la memoria y, si hace falta, tus cuentas
    "personal": ["claude_pro", "gemini_rapido", "groq", "LOCAL"],
    # Claude Pro (proceso ya arrancado) contesta en ~1.5-2 s; Groq a veces rechaza el pedido por grande y
    # Gemini se tarda: en llamada manda la rapidez
    "corto": ["claude_pro", "groq", "gemini_rapido", "LOCAL"],
    # cultura general (sin tus datos): Groq da la primera palabra en ~0.6 s; Claude tardaba 2.5 a 7.7 s en llamada
    "general": ["groq", "claude_pro", "gemini_rapido", "LOCAL"],
    "normal": ["claude_pro", "groq", "gemini_rapido", "LOCAL"],
    "actual": ["claude_pro", "groq", "gemini_rapido", "gemini", "LOCAL"],
    "complejo": ["claude_pro", "groq", "gemini", "LOCAL"],
    # "no te oigo", "¿me escuchas?": en llamada tambien rapido (el local tardaba ~9 s con la GPU ocupada
    # transcribiendo y hablando)
    "charla": ["groq", "claude_pro", "gemini_rapido", "LOCAL"],
}
PRIVADOS = {"personal", "resumen", "google", "foto"}
# Claude Pro: modelo segun la dificultad (Haiku rapido; Sonnet para lo pesado)
# Claude por tarea: Sonnet (razona mejor) para lo que no puede tener errores (tus datos, tramites, cuentas, documentos,
# resumenes); Haiku (rapido y gasta menos de tu plan) para charla, preguntas generales y cosas rapidas.
MODELO_CLAUDE = {"complejo": "sonnet", "pesado": "sonnet", "google": "sonnet", "resumen": "sonnet",
                 "personal": "sonnet"}


def ruta(tipo: str, origen: str = "telefono") -> list[str]:
    return (RUTAS_LLAMADA.get(tipo) if origen == "llamada" else None) or RUTAS.get(tipo, RUTAS["normal"])


def alternativas(tipo: str, activos: dict, origen: str = "telefono", local: str = "local",
                 sin: str | None = None) -> list[str]:
    """Todos los proveedores listos para ese tipo, en orden de preferencia (sin repetir)."""
    elegido_local = local_preferido(activos, local)
    salida = []
    for nombre in ruta(tipo, origen):
        nombre = elegido_local if nombre == "LOCAL" else nombre
        if nombre in ("gemini", "gemini_rapido", "gemini_pro") and nombre not in activos:
            nombre = "gemini_gratis"
        if nombre and nombre in activos and nombre not in salida and nombre != sin and not (
                (tipo in PRIVADOS or origen == "fondo") and entrena_con_datos(nombre, activos)):
            salida.append(nombre)  # tus datos nunca van a un plan que entrena con ellos (Gemini sin facturacion)
    # respaldos gratis (si los confirmaste): antes del modelo local, despues de los de siempre. Los que entrenan
    # con lo que reciben no se usan con tus datos (tu vida, tus cuentas, tus fotos, resumenes de tus chats, ni el
    # trabajo de fondo con tus documentos y correos)
    extra = [n for n in RESPALDOS_GRATIS if n in activos and n not in salida and n != sin
             and not (entrena_con_datos(n, activos) and (tipo in PRIVADOS or origen == "fondo"))]
    if extra:
        # detras de los de siempre y antes del local de respaldo; si la ruta empieza por el local ("corto",
        # "charla": tus preguntas rapidas las contesta tu PC), van al final: antes quedaban PRIMERO y "¿donde
        # trabajo?" esperaba 16 s a un gratis saturado
        nube = [k for k, n in enumerate(salida) if activos[n].get("tipo") != "ollama"]
        i = next((k for k, n in enumerate(salida) if activos[n].get("tipo") == "ollama" and nube and k > nube[0]),
                 len(salida))
        salida[i:i] = extra
    return salida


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
    if re.search(r"\bdiscord\b", p):
        return "google"  # Discord: datos del bot, se leen con herramientas (no hace falta buscar en internet)
    if google_conectada and (PIDE_SU_DIA.search(pregunta) or PREGUNTA_POR_ALGUIEN.search(pregunta)):
        return "google"  # su dia o "¿ya me respondio X?": se revisa su correo, agenda y pendientes
    if google_conectada and NECESITA_EXPEDIENTE.search(pregunta):
        return "google"  # sus casos y pendientes: memoria + revisar su correo (incluido lo que el envio)
    if NECESITA_FINANZAS.search(pregunta):
        return "google"  # tu dinero: un modelo que use bien las herramientas (si Plaid no esta, lo dira)
    if (google_conectada and NECESITA_GOOGLE.search(pregunta)) or (telefono and NECESITA_TELEFONO.search(pregunta)):
        return "google"  # tus cuentas o tu celular: un modelo que use bien las herramientas
    if (SOBRE_SU_VIDA.search(sin_saludo) and not INTERNET_FUERTE.search(sin_saludo)
            and (palabras <= 25 or (palabras <= 50 and not COMPLEJO.search(sin_saludo)))):
        # "¿como se llama mi hijo y donde vivimos actualmente?": su memoria, no internet. En una llamada se
        # juntan varias preguntas de su vida en un solo turno (mas de 25 palabras): siguen siendo de su vida
        return "personal"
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
    lista = alternativas(tipo, activos, origen, local)
    if lista:
        return lista[0], tipo
    return (next(iter(activos)) if activos else None), tipo


# ---------------------------------------------------------------- Cloudflare gratis con contexto largo
# En los registros (27-28/12) Cloudflare gratis falla ("no contesto a tiempo" o "respuesta vacia") con las preguntas
# de contexto completo (~14 000 caracteres de reglas + 4 000-6 500 de pregunta y memoria + herramientas: unos
# 5 000-7 000 tokens) y perdia 6-13 s antes de pasar al siguiente; con lo corto (su prueba) contesta en 0.7-1.4 s.
CLOUDFLARE_MAX_TOKENS = 3000  # por encima, se salta directo al siguiente (o al local)
CLOUDFLARE_ESPERA_S = 4.0     # lo corto: si no dice la primera palabra en 4 s, contesta el siguiente


def es_cloudflare(nombre: str, prov: dict) -> bool:
    return nombre.startswith("cloudflare") or "api.cloudflare.com" in str(prov.get("url") or "")


def tokens_aprox(mensajes: list[dict], herramientas=None) -> int:
    """Cuantos tokens lleva el pedido, por encima (unos 3.5 caracteres por token en espanol), con las herramientas."""
    import json

    texto = sum(len(m["content"]) if isinstance(m.get("content"), str) else len(json.dumps(m.get("content"),
                                                                                         ensure_ascii=False))
                for m in mensajes)
    if herramientas is not None:
        try:
            texto += len(json.dumps(herramientas.esquemas(), ensure_ascii=False))
        except Exception:  # noqa: BLE001
            pass
    return int(texto / 3.5)


def salta_por_largo(nombre: str, prov: dict, tokens: int) -> bool:
    """Cloudflare gratis no se usa con contexto largo: casi nunca contesta y frena la respuesta."""
    return es_cloudflare(nombre, prov) and tokens > CLOUDFLARE_MAX_TOKENS



def ordenar_por_metricas(lista: list[str], resumen: dict[str, dict], movible, puntaje, minimo: int = 3) -> list[str]:
    """Orden de respaldo por lo que de verdad paso en las ultimas 24 h (acierto, latencia, tiempos agotados, con un
    poco de exploracion). Solo se mueven los `movible(nombre)`, dentro de sus mismos lugares: tus cuentas Claude y el
    modelo local quedan donde estaban; los que estan en pausa ya vienen fuera de la lista. Con menos de 2 modelos con
    `minimo` intentos no se cambia nada (sin datos no se adivina)."""
    lugares = [i for i, k in enumerate(lista) if movible(k)]
    con_datos = [k for k in (lista[i] for i in lugares) if (resumen.get(k) or {}).get("intentos", 0) >= minimo]
    if len(lugares) < 2 or len(con_datos) < 2:
        return lista
    total = sum((resumen.get(lista[i]) or {}).get("intentos", 0) for i in lugares)
    ordenados = sorted((lista[i] for i in lugares),
                       key=lambda k: (-puntaje(resumen.get(k) or {}, total), lugares.index(lista.index(k))))
    out = list(lista)
    for i, k in zip(lugares, ordenados):
        out[i] = k
    return out

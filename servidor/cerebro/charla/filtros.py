"""Lo que se limpia de la respuesta mientras sale: relleno, negritas, codigo."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import unicodedata

from .patrones import plano

log = logging.getLogger("cerebro")


class SinNegritas:
    """Quita los ** de negrita: la app muestra texto plano y se veian los asteriscos ("**30 de junio**").
    Funciona sobre el texto que llega por partes (un "*" al final espera al siguiente trozo)."""

    def __init__(self):
        self.cola = ""

    def pasar(self, trozo: str) -> str:
        t = (self.cola + trozo).replace("**", "")
        self.cola = ""
        if t.endswith("*"):
            self.cola, t = "*", t[:-1]
        return t

    def resto(self) -> str:
        r, self.cola = self.cola, ""
        return r


class SinCodigo:
    """Quita los bloques de codigo (```...```) que un modelo suelte sin que el usuario los pidiera: el usuario
    habla con una persona, no lee codigo. Funciona sobre el texto que va llegando por partes."""

    def __init__(self):
        self.dentro = False
        self.cola = ""  # por si las comillas ``` llegan partidas entre dos trozos

    def pasar(self, trozo: str) -> str:
        t, out = self.cola + trozo, []
        self.cola = ""
        while t:
            i = t.find("```")
            if i < 0:
                n = len(t) - len(t.rstrip("`"))  # comillas al final: pueden ser el inicio de ```
                if n:
                    self.cola, t = t[-n:], t[:-n]
                if not self.dentro:
                    out.append(t)
                break
            if not self.dentro:
                out.append(t[:i])
            self.dentro = not self.dentro
            t = t[i + 3:]
        return "".join(out)


# Coletillas de maquina que cuentan lo que el modelo hace en vez de decir lo que encontro ("Voy a revisar de
# nuevo…", "Solo revise el servidor de…"). Se comparan sin acentos y solo frases cortas (<=120 letras).
RELLENO = re.compile(
    r"^(?:(?:perfecto|entendido|bien|ok|okay|listo|claro|vale|de acuerdo|muy bien)[,.!]?\s+)?(?:"
    r"(?:voy a|vamos a|dejame|permiteme|ahora voy a|primero voy a|tambien voy a|intentare|intentemos)\s+"
    r"(?:volver a\s+|otra vez\s+)?(?:revisar|buscar|mirar|consultar|leer|verificar|comprobar|intentar|ver|chequear|"
    r"investigar|hacer|probar|traer|abrir|usar)"
    r"|(?:ahora |primero |tambien |de nuevo |otra vez )?(?:reviso|busco|consulto|miro|verifico|compruebo|intento)\b"
    r"|(?:solo|solamente|unicamente) (?:revise|busque|mire|consulte|lei|pude revisar|pude buscar|pude ver|tengo acceso)"
    r"|(?:revise|busque|consulte|lei) (?:solo|solamente|unicamente)"
    r"|(?:la busqueda|el resultado|la herramienta) (?:no )?(?:devolvio|arrojo|dio|trajo|mostro)"
    # avance del trabajo dicho en voz alta ("Ya tengo el costo; me falta confirmar el tiempo."): no es respuesta
    r"|(?:ya )?(?:tengo|encontre|consegui|revise|lei)\b[^.!?\n]{0,120}(?:me falta|falta|solo falta|ahora (?:busco|reviso|"
    r"confirmo|verifico|leo))"
    r"|(?:me falta|solo me falta|falta) (?:confirmar|revisar|buscar|ver|leer|verificar|comprobar)\b"
    r"|(?:encontre|tengo|ya tengo) (?:la informacion|los resultados|resultados|lo que necesitaba)\s*[.:!]"
    # cierres de robot: ofrecer ayuda en vez de terminar
    r"|(?:y )?(?:en que|que mas|en que mas) (?:mas )?(?:te|le) (?:puedo|podria) (?:ayudar|servir)"
    r"|(?:y )?si (?:necesitas|quieres|deseas) (?:\w+ ){0,3}(?:algo mas|mas ayuda|ayuda|cualquier cosa|otra cosa)"
    r"|(?:quieres|deseas|necesitas) (?:que (?:haga|revise|busque|te ayude con) )?algo mas"
    r"|no dudes en|espero que (?:esto )?(?:te )?(?:ayude|sirva)|estoy aqui para (?:ayudarte|lo que necesites)"
    r")")
# primeras palabras con que puede empezar una coletilla: solo esas frases se retienen hasta saber si lo son
INICIOS_RELLENO = {"perfecto", "entendido", "bien", "ok", "okay", "listo", "claro", "vale", "de", "muy", "voy",
                   "vamos", "dejame", "permiteme", "ahora", "primero", "tambien", "intentare", "intentemos", "otra",
                   "reviso", "busco", "consulto", "miro", "verifico", "compruebo", "intento", "solo", "solamente",
                   "unicamente", "revise", "busque", "consulte", "lei", "la", "el", "encontre", "tengo", "ya",
                   "en", "que", "y", "si", "quieres", "deseas", "necesitas", "no", "espero", "estoy"}


def _con_respaldo_propio(x: str, respuesta: str) -> bool:
    """Lo que no es un dato sin respaldo: la primera palabra de un renglon, de una lista o de una celda (Tarifa,
    Copia, Prueba...) y lo que esta en un renglon que trae su propio enlace a la fuente."""
    for linea in respuesta.splitlines():
        if x not in linea:
            continue
        if re.search(r"https?://", linea):
            continue
        if re.match(r"^\s*(?:[-*•]|\d+[.)]|\|)?\s*" + re.escape(x) + r"\b", linea) and x[:1].isupper() and not \
                any(ch.isdigit() for ch in x):
            continue
        if re.search(r"\|\s*" + re.escape(x) + r"\b", linea) and not any(ch.isdigit() for ch in x):
            continue
        return False  # hay un renglon donde aparece sin fuente ni como titulo: se marca
    return True


class SinRelleno:
    """Quita las coletillas de maquina frase por frase. Solo retiene una frase si su primera palabra puede
    empezar una coletilla; el resto pasa al instante (el chat sigue apareciendo palabra por palabra)."""

    _FIN = re.compile(r"[.!?…:](?=\s)|\n")

    def __init__(self):
        self.cola = ""
        self.libre = False  # la frase actual ya se sabe que no es coletilla

    @staticmethod
    def _es_relleno(frase: str) -> bool:
        f = plano(frase.strip()).lower().lstrip("¿¡ ")
        return bool(f) and len(f) <= 120 and bool(RELLENO.match(f))

    def pasar(self, trozo: str) -> str:
        self.cola += trozo
        out = []
        while self.cola:
            m = self._FIN.search(self.cola)
            if self.libre:
                if not m:
                    # un punto al final del trozo puede ser fin de frase: se guarda hasta ver lo que sigue
                    corte = len(self.cola) - 1 if self.cola[-1] in ".!?…:" else len(self.cola)
                    out.append(self.cola[:corte])
                    self.cola = self.cola[corte:]
                    break
                out.append(self.cola[:m.end()])
                self.cola = self.cola[m.end():]
                self.libre = False
                continue
            if m:  # frase completa: se decide
                frase, self.cola = self.cola[:m.end()], self.cola[m.end():]
                if not self._es_relleno(frase):
                    out.append(frase)
                continue
            w = re.match(r"[\s¿¡]*([^\s,.!?:¡¿]+)[\s,.!?:]", self.cola)
            if w and plano(w.group(1)).lower() not in INICIOS_RELLENO:
                self.libre = True
                continue
            if len(self.cola) > 300:  # sin fin de frase a la vista: no se puede retener mas
                out.append(self.cola)
                self.cola = ""
            break
        return "".join(out)

    def antes_de_herramienta(self):
        """Lo que quedo a medias justo antes de usar una herramienta es casi siempre "Voy a revisar…:"."""
        c, libre = self.cola, self.libre
        self.cola, self.libre = "", False
        return "" if (not libre and (self._es_relleno(c) or c.rstrip().endswith(":"))) else c

    def fin(self) -> str:
        c, libre = self.cola, self.libre
        self.cola, self.libre = "", False
        return "" if (not libre and self._es_relleno(c)) else c


class SoloMemoria:
    """Las herramientas de siempre (mismo comienzo para el modelo: su cache sirve), pero sin salir a buscar: la
    respuesta ya esta en la memoria."""

    def __init__(self, herramientas):
        self._h = herramientas

    def __getattr__(self, nombre):
        return getattr(self._h, nombre)

    async def ejecutar(self, nombre: str, args: dict) -> str:
        log.info("[asistente] %s no hacia falta: la respuesta esta en su memoria", nombre)
        return "No hace falta buscar: la respuesta ya esta en su memoria (arriba). Contesta con eso."


async def aviso_si_tarda(fuente, segundos: float):
    """Pasa los trozos de `fuente`; si el primero tarda mas de `segundos`, antes produce {"t": "tarda"} (una vez)."""
    it = fuente.__aiter__()
    sig = asyncio.ensure_future(it.__anext__())
    try:
        hecho, _ = await asyncio.wait({sig}, timeout=segundos)
        if not hecho:
            yield {"t": "tarda"}
        while True:
            try:
                trozo = await sig
            except StopAsyncIteration:
                return
            yield trozo
            sig = asyncio.ensure_future(it.__anext__())
    finally:
        if not sig.done():
            sig.cancel()
            with contextlib.suppress(BaseException):
                await sig
        with contextlib.suppress(BaseException):
            await it.aclose()


def _repite(previa: dict, pregunta: str, minutos: float = 15) -> bool:
    """La pregunta nueva es casi la misma que la anterior (hecha hace poco): la respuesta no sirvio."""
    if time.time() - float(previa.get("ts") or 0) > minutos * 60:
        return False

    def palabras(t: str) -> set[str]:
        t = unicodedata.normalize("NFKD", (t or "").lower())
        return {w for w in re.findall(r"[a-z0-9]{4,}", "".join(c for c in t if not unicodedata.combining(c)))}
    a, b = palabras(previa.get("pregunta") or ""), palabras(pregunta)
    return len(a) >= 3 and len(b) >= 3 and len(a & b) / len(a | b) >= 0.6

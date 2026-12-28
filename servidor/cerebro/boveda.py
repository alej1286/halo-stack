"""Boveda: datos confidenciales del usuario (notas de Google Keep, contrasenas, numeros de cuenta o de identidad)
guardados CIFRADOS en su base de datos.

- Cifrado AES-256-GCM. La clave se guarda protegida por Windows (DPAPI, usuario actual): solo la cuenta de Windows
  del usuario, en esta PC, puede abrirla. Una copia de la base o de la clave en otro lado no sirve.
- Ningun modelo (ni Claude ni el local) ve un valor: ven un marcador con un titulo que no revela nada
  ("‹B12› = numero de cuenta de Chase"). El cerebro pone el valor real solo en lo que le muestra al usuario y en lo
  que escribe en una pagina que el pidio consultar; lo que vuelve de esas paginas se tapa otra vez.
- Las conversaciones y la memoria guardan el marcador, nunca el valor. Los registros (logs) nunca llevan valores.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import contextlib
import logging
import os
import re
import sys
import time
from pathlib import Path

log = logging.getLogger("cerebro")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS boveda (
    id INTEGER PRIMARY KEY,
    titulo TEXT NOT NULL,          -- lo unico que ven los modelos (no revela el valor)
    categoria TEXT NOT NULL,       -- contrasena | cuenta | tarjeta | identidad | nota | otro
    nonce BLOB NOT NULL,
    cifrado BLOB NOT NULL,
    huella TEXT NOT NULL UNIQUE,   -- HMAC del valor: para no guardar dos veces lo mismo sin tener que leerlo
    origen TEXT NOT NULL DEFAULT 'usuario',
    creado REAL NOT NULL
);
"""

MARCA = re.compile(r"‹B(\d+)›")

# lo que se reconoce como secreto dentro de un texto (antes de que lo lea ningun modelo)
_DETECTORES = [
    ("contrasena", re.compile(r"(?i)\b(contrase[nñ]as?|passwords?|passcode|clave|pin|pass)\b[^\n:=]{0,30}?[:=]\s*(\S{4,})")),
    # "mi clave del wifi es Perro#77": solo si parece una clave (lleva numero o simbolo), asi "es facil" no cuenta
    ("contrasena", re.compile(r"(?i)\b(contrase[nñ]a|password|clave|pin)\b[^\n:=]{0,30}?\b(?:es|is)\s+"
                              r"((?=\S*[\d#@$%!&*_.-])\S{4,})")),
    ("identidad", re.compile(r"(?i)\b(a-?number|a\s?#|alien(?: number)?|n[uú]mero a)(?!\w)\s*[:#]?\s*(A?\s?\d{3}[-\s]?\d{3}[-\s]?\d{3})(?!\d)")),
    # "El numero A del usuario es A123-...", "el expediente A-file A123...": la etiqueta y el numero con palabras en medio
    ("identidad", re.compile(r"(?i)\b(n[uú]mero a|a-?number|a-?file|uscis\s?#|expediente)\b[^\n\d‹]{0,25}?"
                             r"(A?\s?\d{3}[-\s]?\d{3}[-\s]?\d{3})(?!\d)")),
    ("identidad", re.compile(r"(?i)\b(pasaporte|passport|carn[eé] de identidad|n[uú]mero de identidad|"
                             r"identificaci[oó]n de conductor|n[uú]mero de cuenta uscis|uscis online account)\b"
                             r"[^\n\d‹]{0,30}?\b((?=[A-Z0-9]*\d)[A-Z]{0,2}\d{6,12})\b")),
    # Seguro Social con su etiqueta, escrito como sea (591123456, 591 12 3456, 591.12.3456)
    ("identidad", re.compile(r"(?i)\b(ssn|ss ?#|social security(?: number| no\.?| #)?|seguro social|soc\.? ?sec\.?|"
                             r"s\.s\.?|ss|social|seguro|security)"
                             r"(?!\w)[^\n\d‹]{0,30}?(\d{3}[-.\s]?\d{2}[-.\s]?\d{4})(?![\d-])")),
    # SSN sin etiqueta (3-2-4 con guiones; un telefono es 3-3-4 y con puntos son secciones de leyes: 8 CFR 1003.38)
    ("identidad", re.compile(r"(?<![\d.§-])(\d{3}-\d{2}-\d{4})(?![\d-]|\.\d)")),
    # A-Number por su forma, sin etiqueta: la letra A y 8 o 9 digitos (A123456789, A-123-456-789, A 123 456 789)
    ("identidad", re.compile(r"(?<![\w-])(A[- ]?\d{3}[- ]?\d{3}[- ]?\d{3}|A[- ]?\d{8})(?![\w-])")),
    # numero de socio o de ruta del banco o cooperativa
    ("cuenta", re.compile(r"(?i)\b(member(?:ship)?(?: number| no\.?| #)?|n[uú]mero de (?:miembro|socio)|miembro|socio|"
                          r"rout(?:ing|e)(?: number| no\.?| #)?|n[uú]mero de ruta|ruta|aba)(?!\w)[^\n\d‹]{0,20}?(\d{6,17})\b")),
    # llaves y tokens con su etiqueta (API keys, AWS, tokens de acceso)
    ("contrasena", re.compile(r"(?i)\b(api[_ -]?key|access[_ -]?key(?: id)?|secret(?:[_ -]?access)?[_ -]?key|secret|"
                              r"token|aws_secret_access_key|aws_access_key_id)\b[^\n:=]{0,20}[:=]\s*"
                              r"([A-Za-z0-9_\-/+=.]{16,})")),
    ("contrasena", re.compile(r"\b(AKIA[0-9A-Z]{16})\b")),
    ("identidad", re.compile(r"(?i)\b(pasaporte|passport|licencia|license|dl|id)\b\s*(?:no\.?|#|num(?:ero)?\.?)?\s*[:#]?\s*((?=[A-Z0-9]*\d)[A-Z0-9]{6,12})\b")),
    ("cuenta", re.compile(r"(?i)\b(cuenta|account|acct|routing|aba|iban|swift)\b[^\n\d‹]{0,30}([A-Z]{0,4}\d[\d\s-]{5,30}\d)")),
    ("tarjeta", re.compile(r"\b((?:\d[ -]?){13,19})\b")),
]


def _luhn(numero: str) -> bool:
    d = [int(c) for c in numero if c.isdigit()]
    if not 13 <= len(d) <= 19:
        return False
    s = 0
    for i, x in enumerate(reversed(d)):
        if i % 2:
            x = x * 2 - 9 if x * 2 > 9 else x * 2
        s += x
    return s % 10 == 0


_PALABRA_SEMILLA = re.compile(r"[a-z]{3,12}")  # Monero y otras listas tienen palabras de 9 o mas
_COMUNES = {"para", "con", "que", "los", "las", "del", "una", "por", "como", "pero", "the", "and", "for", "with",
            "that", "this", "you", "are", "from", "have", "not", "your", "una", "este", "esta", "son", "hay",
            # palabras de union que nunca trae una frase de billetera (las cartas del banco en ingles si)
            "will", "can", "may", "more", "than", "into", "after", "before", "also", "been", "has", "had", "was",
            "were", "they", "them", "their", "there", "which", "what", "when", "where", "who", "how", "our", "its",
            "his", "her", "she", "him", "must", "should", "would", "could", "per", "via", "each", "only", "such",
            "some", "mas", "sin", "sobre", "entre", "cuando", "donde", "tiene", "puede", "sus", "les", "nos", "muy"}
# "fechas clave", "puntos clave": la palabra clave como "importante" (ahi no viene una contrasena)
_CLAVE_ADJETIVO = re.compile(r"(?i)\b(fechas?|puntos?|datos?|ideas?|temas?|momentos?|aspectos?|preguntas?|palabras?|"
                             r"cosas?|partes?|pasos?|elementos?|factores?|documentos?|personas?|piezas?|hechos?|"
                             r"razones|detalles?|cifras?|n[uú]meros?)\s+$")
# una frase de recuperacion tiene 12, 13 (Monero corto), 15, 18, 21, 24 o 25 (Monero) palabras
_LARGOS_SEMILLA = {12, 13, 15, 18, 21, 24, 25}
# "Transaction ID", "Session Id", "Accession ID": numeros de un tramite o un examen, no tu identidad
_ID_DE_TRAMITE = re.compile(r"(?i)\b(transaction|session|accession|spec(?:imen)?|event|order|confirmation|customer|"
                            r"ref(?:erence)?|request|message|device|scan|lab|claim|ticket|invoice|sign)\W{0,3}$")
_ETIQUETA_TARJETA = re.compile(r"(?i)(card|tarjeta|visa|master ?card|amex|american express|discover|cr[eé]dito|"
                               r"debit|d[eé]bito|ending in|terminada en)")
_CODIGO = re.compile(r"(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6,12}")


def _frases_y_codigos(texto: str) -> list[tuple[int, int, str, str]]:
    """Lo que no tiene etiqueta pero es un secreto por su forma:
    - una frase de recuperacion de billetera (12 a 24 palabras sueltas en minuscula, sin puntuacion);
    - codigos de respaldo (3 o mas codigos seguidos de letras mayusculas y numeros, como los de 2 pasos)."""
    out = []
    toks = list(re.finditer(r"\S+", texto))
    i = 0
    while i < len(toks):
        j = i
        while j < len(toks) and _PALABRA_SEMILLA.fullmatch(toks[j].group(0)) and (
                j == i or "\n" not in texto[toks[j - 1].end():toks[j].start()]):  # en la misma linea
            j += 1
        comunes = sum(t.group(0) in _COMUNES for t in toks[i:j])
        if j - i in _LARGOS_SEMILLA and comunes < 2:  # una frase normal tiene "de", "the", "your"...
            out.append((toks[i].start(), toks[j - 1].end(), "contrasena", "frase de recuperación"))
            i = j
            continue
        j = i
        while j < len(toks) and _CODIGO.fullmatch(toks[j].group(0).strip(",;")):
            j += 1
        if j - i >= 3:
            out.append((toks[i].start(), toks[j - 1].end(), "contrasena", "códigos de respaldo"))
            i = j
            continue
        i += 1
    return out


_PARIENTES = (r"hij[oa]s?|espos[oa]|mujer|marido|pareja|madre|mama|padre|papa|herman[oa]s?|suegr[oa]|abuel[oa]|"
              r"ti[oa]|prim[oa]|sobrin[oa]|cunad[oa]|nuera|yerno|niet[oa]")


def _sin_relacion(t: str) -> str:
    """"hijo del usuario", "su esposa", "mi hijo": el pariente es el dueño, no el usuario. Se quita la palabra que
    apunta al usuario para que no gane por estar mas cerca (antes "El SSN de Pedro, hijo del usuario, es ‹B1›"
    quedaba como tuyo)."""
    t = re.sub(rf"\b({_PARIENTES})\s+(?:del|de|al)\s+(?:usuario|ti)\b", r"\1", t)
    return re.sub(rf"\b(?:mi|mis|su|sus|tu|tus)\s+(?=(?:{_PARIENTES})\b)", "", t)


def _sin_acentos(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


_FECHA = re.compile(r"\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}")


def _es_fecha(valor: str) -> bool:
    """03-17-2025, 2025-03-17, 3/17/25: una fecha no es un secreto (en un estado del IRS sale junto a "account")."""
    v = (valor or "").strip()
    if not _FECHA.fullmatch(v):
        return False
    p = [int(x) for x in re.split(r"[-/.]", v)]
    m, d = (p[1], p[2]) if p[0] > 31 else (p[0], p[1])
    return (1 <= m <= 12 and 1 <= d <= 31) or (1 <= d <= 12 and 1 <= m <= 31)


# palabras de los nombres de campos de formularios (PDF rellenables, OCR de cabeceras)
_CAMPO = re.compile(r"(?i)(number|num|card|field|text|name|date|line|box|part|item|page|check|sig|code|acct|"
                    r"account|ssn|alien|receipt|passport|license|cuenta|numero|campo|fecha|nombre)")
_ETIQUETAS = re.compile(r"(?i)^(a[- ]?number|alien registration number|uscis online account number|passport number|"
                        r"social security number|ssn|card number|receipt number|account number|routing number|"
                        r"driver'?s? license number|document number|id number|numero de cuenta|numero de pasaporte|"
                        r"numero de seguro social|n[uú]mero)\s*:?$")
_RELLENO = re.compile(r"(?i)^(n/?a|none|null|unknown|desconocido|no aplica|x+|\*+|-+|0+|9+|"
                      r"000-00-0000|xxx-xx-xxxx)$")


def motivo_dudoso(valor: str, categoria: str, titulo: str = "") -> str:
    """Por que un valor guardado no parece el dato real ('' si parece bien). No devuelve ni repite el valor."""
    v = " ".join(str(valor or "").split())
    if not v:
        return "vacío"
    if _ETIQUETAS.match(v):
        return "es el nombre de un campo, no el dato"
    if re.fullmatch(r"[A-Za-z_]+\d{0,3}", v) and re.search(r"[a-z][A-Z]|_", v) and _CAMPO.search(v):
        return "parece el nombre de un campo de un formulario (letras pegadas), no el dato"
    if re.fullmatch(r"[A-Za-z]+\d{1,3}", v) and _CAMPO.search(v):
        return "parece el nombre de un campo de un formulario, no el dato"
    if _RELLENO.match(re.sub(r"[\s.]", "", v)) or len(set(re.sub(r"\W", "", v))) == 1:
        return "es un relleno, no el dato"
    digitos = re.sub(r"\D", "", v)
    if categoria in ("identidad", "cuenta", "tarjeta") and not digitos and len(v) < 25:
        return "un número de identidad, cuenta o tarjeta sin ninguna cifra"
    if categoria in ("identidad", "cuenta", "tarjeta") and len(re.sub(r"\W", "", v)) < 4:
        return "demasiado corto para ese tipo de dato"
    if categoria == "tarjeta" and 13 <= len(digitos) <= 19 and not _luhn(digitos):
        return "el número de tarjeta no pasa la comprobación (puede estar mal leído)"
    if categoria == "tarjeta" and not 13 <= len(digitos) <= 19:
        return "no tiene la forma de un número de tarjeta (puede ser texto mal leído de un escaneo)"
    # la forma que debe tener segun lo que dice el titulo
    t = _sin_acentos(titulo or "").lower()
    letras = re.sub(r"[^A-Za-z]", "", v)
    if "pasaporte" in t and not (5 <= len(digitos) <= 9 and len(letras) <= 3):
        return "no tiene la forma de un pasaporte (letras y cifras)"
    if "a-number" in t and len(digitos) not in (8, 9):
        return "un A-Number tiene 8 o 9 cifras"
    if ("seguro social" in t or "ssn" in t) and len(digitos) != 9:
        return "un Seguro Social tiene 9 cifras"
    if "cuenta uscis" in t and len(digitos) != 12:
        return "un número de cuenta de USCIS tiene 12 cifras"
    if "ruta" in t and (len(digitos) != 9 or sum(int(a) * b for a, b in zip(digitos, (3, 7, 1) * 3)) % 10):
        return "un número de ruta del banco tiene 9 cifras con su comprobación"
    return ""


def solo_marcadores(valor: str) -> bool:
    """El "valor" es uno o mas marcadores de la boveda (con signos o espacios alrededor): no es un dato."""
    return bool(MARCA.search(valor or "")) and not re.sub(r"[\s.,;:()\[\]'\"-]", "", MARCA.sub("", valor or ""))


def detectar(texto: str) -> list[tuple[int, int, str, str]]:
    """[(inicio, fin, categoria, etiqueta)] de cada secreto encontrado (el valor, sin la etiqueta)."""
    halla = [h for h in _frases_y_codigos(texto) if "‹" not in texto[h[0]:h[1]]]
    for cat, pat in _DETECTORES:
        for m in pat.finditer(texto):
            g = m.lastindex or 0
            ini, fin = (m.start(g), m.end(g)) if g else (m.start(), m.end())
            valor = texto[ini:fin]
            if "‹" in valor or "›" in valor:
                # "tu clave es ‹B215›": eso ya es un marcador de la boveda, no un secreto nuevo. Antes se guardaba
                # el marcador como clave nueva, y en cada revision del historial salia otra ("clave (de tu historial)")
                continue
            etiqueta = m.group(1) if g >= 2 else cat
            if cat == "contrasena" and g >= 2 and etiqueta.strip().lower() == "clave" and \
                    _CLAVE_ADJETIVO.search(texto[max(0, m.start(1) - 25):m.start(1)]):
                continue  # "Fechas clave del proyecto: entrega del informe": clave de "importante", no una clave
            if cat == "tarjeta" and not _luhn(valor):
                continue
            if cat == "tarjeta" and not (re.fullmatch(r"[3-6]\d{3}(?:[ -]?\d{4}){3}\d{0,3}", valor.strip())
                                         or _ETIQUETA_TARJETA.search(texto[max(0, ini - 50):fin + 50])
                                         or re.search(r"\b(0[1-9]|1[0-2])/\d{2}\b", texto[fin:fin + 30])):
                continue  # 1 de cada 10 numeros largos pasa Luhn de casualidad: sin forma ni nombre de tarjeta, no es
            if cat == "identidad" and g >= 2 and re.fullmatch(r"(?i)id", etiqueta.strip()) and \
                    _ID_DE_TRAMITE.search(texto[max(0, m.start(1) - 25):m.start(1)]):
                continue  # "Transaction ID: 123456" es el numero de un tramite, no un documento tuyo
            if cat != "contrasena" and _es_fecha(valor):
                continue  # una fecha ("Credit to your account 03-17-2025") no es un numero de cuenta
            d = re.sub(r"\D", "", valor)
            if d and set(d) == {"0"}:
                continue  # un formulario en blanco ("000-000-000") no es un secreto
            if re.search(r"(?i)a-?number|a-?file|\ba\s?#|n[uú]mero a|alien|uscis\s?#|expediente", etiqueta) and \
                    not Boveda.es_anumber(valor):
                continue
            if re.search(r"(?i)ssn|social|seguro|soc", etiqueta) and not Boveda.es_ssn(valor):
                continue
            if re.fullmatch(r"\d{3}[-. ]\d{2}[-. ]\d{4}", valor) and not Boveda.es_ssn(valor):
                continue  # con forma de SSN pero imposible (000-xx, 666, 9xx, -00-, -0000)
            if cat in ("identidad", "cuenta", "tarjeta") and motivo_dudoso(valor, cat):
                continue  # el nombre de un campo de un formulario ("CardNumber3"), un relleno o algo sin cifras
            if any(not (fin <= a or ini >= b) for a, b, *_ in halla):
                continue  # ya cubierto por otro detector
            halla.append((ini, fin, cat, etiqueta.strip()))
    return sorted(halla)


# ------------------------------------------------------------------ clave protegida por Windows
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(datos: bytes, proteger: bool) -> bytes:
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = ctypes.create_string_buffer(datos, len(datos))
    entrada, salida = _Blob(len(datos), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    fn = crypt32.CryptProtectData if proteger else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(entrada), None, None, None, None, 0x1, ctypes.byref(salida))  # 0x1 = sin ventanas
    if not ok:
        raise OSError("Windows no pudo proteger/abrir la clave de la boveda")
    try:
        return ctypes.string_at(salida.pbData, salida.cbData)
    finally:
        kernel32.LocalFree(salida.pbData)


def _envolver_windows(clave: bytes) -> bytes:
    return _dpapi(clave, True) if sys.platform == "win32" else b"PRUEBA:" + base64.b64encode(clave)


def _abrir_windows(datos: bytes) -> bytes:
    if sys.platform == "win32":
        return _dpapi(datos, False)
    if not datos.startswith(b"PRUEBA:"):
        raise OSError("llave de otra PC")
    return base64.b64decode(datos[7:])


# contrasena de recuperacion: scrypt (lento a proposito: probar contrasenas al azar cuesta mucho)
SCRYPT = {"n": 2 ** 17, "r": 8, "p": 1}


def derivar(contrasena: str, sal: bytes, params: dict | None = None) -> bytes:
    q = params or SCRYPT
    return hashlib.scrypt(contrasena.encode("utf-8"), salt=sal, n=int(q["n"]), r=int(q["r"]), p=int(q["p"]),
                          maxmem=2 ** 29, dklen=32)


def envolver_con_clave(llave: bytes, contrasena: str) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    sal, nonce = os.urandom(16), os.urandom(12)
    ct = AESGCM(derivar(contrasena, sal)).encrypt(nonce, llave, b"halo-boveda")
    return {"kdf": "scrypt", **SCRYPT, "sal": base64.b64encode(sal).decode(), "nonce": base64.b64encode(nonce).decode(),
            "llave": base64.b64encode(ct).decode()}


def abrir_con_clave(sobre: dict, contrasena: str) -> bytes | None:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        k = derivar(contrasena, base64.b64decode(sobre["sal"]), sobre)
        return AESGCM(k).decrypt(base64.b64decode(sobre["nonce"]), base64.b64decode(sobre["llave"]), b"halo-boveda")
    except (InvalidTag, KeyError, ValueError):
        return None


def verificador(llave: bytes) -> str:
    """Huella publica de la llave: sirve para saber si una llave es la correcta sin guardarla."""
    return hmac.new(llave, b"halo-boveda-verificador", hashlib.sha256).hexdigest()


def prueba(llave: bytes, texto: str) -> str:
    """Lo que calcula el celular despues de tu huella (sin mandar la llave): demuestra que pusiste el dedo."""
    return base64.b64encode(hmac.new(llave, texto.encode("utf-8"), hashlib.sha256).digest()).decode()


class Bloqueada(RuntimeError):
    pass


ESQUEMA_LLAVES = """
CREATE TABLE IF NOT EXISTS boveda_llaves (
    tipo TEXT PRIMARY KEY,   -- windows | clave | verificador | celular
    datos BLOB NOT NULL,
    creado REAL NOT NULL
);
"""


class Boveda:
    """Una sola llave maestra, guardada DENTRO de la base y cifrada de tres formas:
    - por Windows (DPAPI): asi Halo la usa solo, en esta PC;
    - por tu contrasena de recuperacion (scrypt): para abrirla en otra PC o tras reinstalar Windows;
    - tu celular guarda una copia en su chip seguro que solo se abre con tu huella.
    Exportar la base (o una copia de seguridad) se lleva todo; se abre con la contrasena o con la huella."""

    def __init__(self, mem, carpeta: Path, clave: bytes | None = None):
        self.mem = mem
        self.carpeta = Path(carpeta)
        self._clave: bytes | None = None
        self._aes = None
        self._cache: dict[int, str] | None = None  # valores en RAM (para tapar y destapar rapido)
        self._retos: dict[str, float] = {}
        with mem._lock:
            mem.db.executescript(ESQUEMA + ESQUEMA_LLAVES)
        self.cargar(clave)

    # ------------------------------------------------------------------ la llave
    def _llave_db(self, tipo: str):
        with self.mem._lock:
            self.mem.db.executescript(ESQUEMA + ESQUEMA_LLAVES)  # por si la base se reemplazo al importar
            f = self.mem.db.execute("SELECT datos FROM boveda_llaves WHERE tipo=?", (tipo,)).fetchone()
        return f[0] if f else None

    def _poner_llave_db(self, tipo: str, datos):
        with self.mem._lock:
            self.mem.db.execute("INSERT OR REPLACE INTO boveda_llaves (tipo, datos, creado) VALUES (?,?,?)",
                                (tipo, datos, time.time()))

    def cargar(self, clave: bytes | None = None):
        """Abre la llave de la base con Windows. Si la base viene de otra PC queda BLOQUEADA hasta la huella o la
        contrasena. Si no hay llave (primera vez), se crea; una llave vieja en archivo se pasa a la base."""
        self._clave, self._aes, self._cache = None, None, None
        ver = self._llave_db("verificador")
        if clave is None:
            win = self._llave_db("windows")
            if win is not None:
                try:
                    clave = _abrir_windows(bytes(win))
                except Exception:
                    clave = None
            if clave is None and ver is None:
                viejo = self.carpeta / "boveda.clave"
                if viejo.is_file():  # bovedas de la version anterior: la llave estaba en un archivo
                    datos = viejo.read_bytes()
                    clave = _dpapi(datos, False) if sys.platform == "win32" else base64.b64decode(datos)
                elif not self._hay_datos():
                    clave = os.urandom(32)
        if clave is None:
            log.warning("[boveda] bloqueada: la base viene de otra PC; se abre con tu huella o tu contrasena")
            return
        if ver is not None and verificador(clave) != (ver.decode() if isinstance(ver, bytes) else ver):
            log.warning("[boveda] bloqueada: la llave de esta PC no es la de esta base")
            return
        self._activar(clave)

    def _hay_datos(self) -> bool:
        with self.mem._lock:
            return self.mem.db.execute("SELECT 1 FROM boveda LIMIT 1").fetchone() is not None

    def _activar(self, clave: bytes):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self._clave, self._aes, self._cache = clave, AESGCM(clave), None
        self._poner_llave_db("verificador", verificador(clave))
        self._poner_llave_db("windows", _envolver_windows(clave))
        viejo = self.carpeta / "boveda.clave"
        if viejo.is_file():
            viejo.unlink()  # ya esta en la base, protegida por Windows: no queda una copia suelta
            log.info("[boveda] la llave paso a la base de datos (un solo lugar)")

    @property
    def bloqueada(self) -> bool:
        return self._aes is None

    def _abierta(self):
        if self._aes is None:
            raise Bloqueada("La bóveda está bloqueada: ábrela con tu huella o tu contraseña")
        return self._aes

    def desbloquear(self, llave: bytes | None = None, contrasena: str | None = None) -> bool:
        if llave is None and contrasena:
            sobre = self._llave_db("clave")
            llave = abrir_con_clave(json.loads(sobre), contrasena) if sobre else None
        if not llave or len(llave) != 32:
            return False
        ver = self._llave_db("verificador")
        if ver is not None and verificador(llave) != (ver.decode() if isinstance(ver, bytes) else ver):
            return False
        self._activar(llave)
        return True

    def estado(self) -> dict:
        cel = self._llave_db("celular")
        return {"bloqueada": self.bloqueada, "tiene_contrasena": self._llave_db("clave") is not None,
                "celular": json.loads(cel) if cel else None}

    def poner_contrasena(self, nueva: str, actual: str | None = None) -> None:
        if len(nueva) < 10:
            raise ValueError("La contraseña debe tener al menos 10 caracteres")
        clave = bytes(self._clave) if self._clave else None
        if clave is None:
            raise Bloqueada("Primero abre la bóveda")
        sobre = self._llave_db("clave")
        if sobre is not None and (not actual or abrir_con_clave(json.loads(sobre), actual) is None):
            raise PermissionError("La contraseña actual no es correcta")
        self._poner_llave_db("clave", json.dumps(envolver_con_clave(clave, nueva)))

    def sobre_contrasena(self) -> dict | None:
        s = self._llave_db("clave")
        return json.loads(s) if s else None

    def llave_para_celular(self, contrasena: str, nombre: str = "celular") -> bytes:
        """Activar la huella: con tu contrasena (prueba que eres tu) el celular recibe la llave y la guarda en su
        chip seguro, atada a tu huella."""
        sobre = self._llave_db("clave")
        if sobre is None:
            raise PermissionError("Primero pon tu contraseña de la bóveda")
        llave = abrir_con_clave(json.loads(sobre), contrasena)
        if llave is None:
            raise PermissionError("La contraseña no es correcta")
        self._poner_llave_db("celular", json.dumps({"nombre": nombre[:60], "desde": time.time()}))
        return llave

    def olvidar_celular(self):
        with self.mem._lock:
            self.mem.db.execute("DELETE FROM boveda_llaves WHERE tipo='celular'")

    def reto(self) -> str:
        ahora = time.time()
        self._retos = {k: v for k, v in self._retos.items() if v > ahora}
        r = base64.urlsafe_b64encode(os.urandom(18)).decode()
        self._retos[r] = ahora + 120
        return r

    def comprobar(self, reto: str, firma: str, accion: str = "mostrar") -> bool:
        """El celular firmo el reto con la llave que solo sale con tu huella. Cada reto sirve una vez."""
        if self._clave is None or self._retos.get(reto, 0) < time.time():
            return False
        if not hmac.compare_digest(prueba(self._clave, f"{accion}|{reto}"), firma or ""):
            return False
        self._retos.pop(reto, None)
        return True

    # ------------------------------------------------------------------ guardar y leer (solo el cerebro)
    def _huella(self, valor: str) -> str:
        self._abierta()
        return hmac.new(self._clave, valor.strip().encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def _igual(valor: str) -> str:
        """El mismo numero escrito de otra forma (A123-456-789 = A123456789 = 123 456 789) es el mismo dato."""
        v = re.sub(r"[^A-Z0-9]", "", valor.upper())
        return v[1:] if re.fullmatch(r"A\d{8,9}", v) else v

    def guardar(self, valor: str, titulo: str, categoria: str = "otro", origen: str = "usuario") -> int:
        """Guarda un valor cifrado (o devuelve el id si ya estaba). El titulo no debe revelar el valor."""
        valor = valor.strip()
        if not valor:
            raise ValueError("vacio")
        if solo_marcadores(valor):  # un marcador no se guarda como dato: se usa el dato al que apunta
            ref = int(MARCA.search(valor).group(1))
            if any(x["id"] == ref for x in self.lista()):
                return ref
            raise ValueError("el valor es un marcador de un dato que ya no existe")
        if categoria != "nota" and len(k := self._igual(valor)) >= 6:
            for i, v in self._valores().items():
                if self._igual(v) == k:
                    return i
        if categoria == "identidad" and (i := self.mal_leido(valor)) is not None:
            log.info("[boveda] numero casi igual al dato %d (lectura mala de un escaneo): se usa ese", i)
            return i
        huella = self._huella(valor)
        with self.mem._lock:
            f = self.mem.db.execute("SELECT id FROM boveda WHERE huella=?", (huella,)).fetchone()
            if f and self.valor(f[0]) is not None:
                return f[0]
            if f:  # la copia vieja no se puede abrir (cifrada con otro titulo): se reemplaza por esta
                self.mem.db.execute("DELETE FROM boveda WHERE id=?", (f[0],))
                log.info("[boveda] dato %d que no se podia abrir reemplazado por una copia nueva", f[0])
            # el titulo que se guarda es el mismo con el que se cifra (antes se cifraba con el titulo entero y se
            # guardaba recortado a 120: las notas con titulo largo quedaban imposibles de abrir)
            t = titulo.strip()[:120] or categoria
            nonce = os.urandom(12)
            cif = self._abierta().encrypt(nonce, valor.encode("utf-8"), t.encode("utf-8"))
            rid = self.mem.db.execute(
                "INSERT INTO boveda (titulo, categoria, nonce, cifrado, huella, origen, creado) VALUES (?,?,?,?,?,?,?)",
                (t, categoria, nonce, cif, huella, origen, time.time())).lastrowid
        self._cache = None
        return rid

    def mal_leido(self, valor: str) -> int | None:
        """El id de un dato de identidad ya guardado del que este numero es una mala lectura de un escaneo: mismo
        largo y 1 o 2 cifras distintas en el medio. Si solo cambian las ultimas cifras no cuenta: dos numeros
        seguidos (los de una familia tramitada junta) son datos distintos."""
        d = re.sub(r"\D", "", valor or "")
        if len(d) < 8:
            return None
        ids = {x["id"] for x in self.lista() if x["categoria"] == "identidad"}
        for i, v in self._valores().items():
            o = re.sub(r"\D", "", v)
            if i not in ids or len(o) != len(d) or o == d:
                continue
            dif = [k for k, (a, b) in enumerate(zip(o, d)) if a != b]
            if len(dif) <= 2 and min(dif) < len(d) - 2:
                return i
        return None

    def descartar(self, cambios: dict[int, str]) -> dict:
        """Saca de la boveda datos que estaban mal (una mala lectura, el numero de otra persona). Cada marcador se
        cambia en todos los textos por lo que se indique: otro marcador (el dato bueno) o un texto como
        "[numero ilegible]". Nunca vuelve el valor en claro. Un recuerdo que dependia de un dato descartado (sin
        dato bueno que lo reemplace) se borra con su motivo."""
        hecho = {"descartados": [], "recuerdos_borrados": 0, "recuerdos_corregidos": 0}
        for id_, poner in cambios.items():
            marca = self.marcador(int(id_))
            if not any(x["id"] == int(id_) for x in self.lista()):
                continue
            es_marca = bool(MARCA.fullmatch(poner))
            with self.mem._lock:
                db = self.mem.db
                filas = db.execute("SELECT id, texto FROM recuerdos WHERE instr(texto, ?) > 0", (marca,)).fetchall()
                for tabla, col in (("conversaciones", "pregunta"), ("conversaciones", "respuesta"),
                                   ("cuarentena", "texto"), ("entidades", "nombre")):
                    with contextlib.suppress(Exception):
                        db.execute(f"UPDATE {tabla} SET {col}=replace({col}, ?, ?) WHERE instr({col}, ?) > 0",
                                   (marca, poner, marca))
                with contextlib.suppress(Exception):
                    db.execute("UPDATE keep_notas SET texto=replace(texto, ?, ?) WHERE instr(texto, ?) > 0",
                               (marca, poner, marca))
            for f in filas:
                if es_marca:
                    with self.mem._lock:
                        self.mem.db.execute("UPDATE recuerdos SET texto=? WHERE id=?",
                                            (f["texto"].replace(marca, poner), f["id"]))
                    hecho["recuerdos_corregidos"] += 1
                elif self.mem.borrar(f["id"], f"dependia de un dato de la boveda que estaba mal ({marca})"):
                    hecho["recuerdos_borrados"] += 1
            self._quitar_de_biblioteca(marca, poner)
            if self.borrar(int(id_)):
                hecho["descartados"].append(int(id_))
        if hecho["descartados"]:
            log.info("[boveda] descartados %s", hecho)
        return hecho

    def revisar_contenido(self) -> list[dict]:
        """Para revisar la boveda SIN mostrar ningun valor: de cada dato, si su valor es solo un marcador (y a que
        dato apunta al final), si repite el valor de otro, cuantos textos lo usan y que forma tiene."""
        # las notas de Keep no estan en el cache (no hacen falta para tapar): se abren una por una
        valores = {x["id"]: v for x in self.lista() if (v := self.valor(x["id"])) is not None}
        usados: dict[int, int] = {}
        import gzip
        carpeta = self.carpeta / "biblioteca"
        for f in (carpeta.glob("*.txt.gz") if carpeta.is_dir() else []):  # tus documentos guardados tambien cuentan
            with contextlib.suppress(Exception):
                for n in MARCA.findall(gzip.decompress(f.read_bytes()).decode("utf-8", "ignore")):
                    usados[int(n)] = usados.get(int(n), 0) + 1
        with self.mem._lock:
            for tabla, col in (("recuerdos", "texto"), ("conversaciones", "pregunta"), ("conversaciones", "respuesta"),
                               ("cuarentena", "texto"), ("keep_notas", "texto"), ("keep_notas", "resumen")):
                with contextlib.suppress(Exception):
                    for (t,) in self.mem.db.execute(f"SELECT {col} FROM {tabla} WHERE instr({col}, '‹B') > 0"):
                        for n in MARCA.findall(t or ""):
                            usados[int(n)] = usados.get(int(n), 0) + 1

        def final(i, vistos=()):
            v = valores.get(i, "")
            if not solo_marcadores(v):
                return i
            j = int(MARCA.search(v).group(1))
            return None if j in vistos or j not in valores else final(j, (*vistos, i))
        por_valor: dict[str, int] = {}
        out = []
        for x in sorted(self.lista(), key=lambda x: x["id"]):
            v = valores.get(x["id"])
            fila = {"id": x["id"], "titulo": x["titulo"], "categoria": x["categoria"], "origen": x["origen"],
                    "usos": usados.get(x["id"], 0), "se_abre": v is not None}
            if v is None:
                out.append({**fila, "forma": "no se puede abrir"})
                continue
            if solo_marcadores(v):
                out.append({**fila, "forma": "solo un marcador", "apunta_a": final(x["id"])})
                continue
            clave = " ".join(v.split()).lower()
            if clave in por_valor:
                fila["repite"] = por_valor[clave]
            else:
                por_valor[clave] = x["id"]
            fila["forma"] = ("frase" if len(v.split()) > 3 else "numero" if re.fullmatch(r"[\d\s-]+", v)
                             else "corto" if len(v) < 6 else "texto")
            fila["largo"] = len(v)
            out.append(fila)
        return out

    def auditar(self) -> list[dict]:
        """Datos guardados cuyo valor NO parece el dato real: el nombre de un campo de un formulario ("CardNumber3"),
        un relleno (N/A, XXXX, 000000), un numero de identidad o de cuenta sin cifras, una tarjeta que no pasa la
        prueba de Luhn o algo demasiado corto. Solo ids, titulos y el motivo: nunca el valor."""
        out = []
        for x in self.lista():
            if x["categoria"] == "nota":
                continue
            v = self.valor(x["id"])
            if v is None or solo_marcadores(v):
                continue
            motivo = motivo_dudoso(v, x["categoria"], x["titulo"])
            if motivo:
                out.append({"id": x["id"], "titulo": x["titulo"], "categoria": x["categoria"], "origen": x["origen"],
                            "motivo": motivo, "largo": len(v)})
        return out

    def quitar_mal_leidos(self, ids: list[int], texto: str = "[dato mal leído del documento]",
                          devolver_texto: bool = False) -> dict:
        """Saca de la boveda datos cuyo valor no es el dato real (lo que auditar() senala). En cada texto el marcador
        pasa a decir que el dato estaba mal leido, o, con devolver_texto, vuelve la palabra que de verdad decia el
        documento (no era secreta: "ESTE PASAPORTE CONSTA DE 32 PAGINAS"). Nunca borra un recuerdo."""
        permitidos = {x["id"] for x in self.auditar()}
        hecho = []
        for i in ids:
            if int(i) not in permitidos:
                continue
            marca = self.marcador(int(i))
            if devolver_texto:
                texto = self.valor(int(i)) or texto
            with self.mem._lock:
                db = self.mem.db
                for tabla, col in (("recuerdos", "texto"), ("conversaciones", "pregunta"), ("conversaciones", "respuesta"),
                                   ("cuarentena", "texto"), ("keep_notas", "texto"), ("keep_notas", "resumen"),
                                   ("entidades", "nombre")):
                    with contextlib.suppress(Exception):
                        db.execute(f"UPDATE {tabla} SET {col}=replace({col}, ?, ?) WHERE instr({col}, ?) > 0",
                                   (marca, texto, marca))
            self._quitar_de_biblioteca(marca, texto)
            if self.borrar(int(i)):
                hecho.append(int(i))
        if hecho:
            log.info("[boveda] %d datos mal leidos quitados (sin borrar recuerdos)", len(hecho))
        return {"quitados": hecho}

    def donde_se_usa(self, id_: int, maximo: int = 3, antes: int = 140, despues: int = 60) -> list[str]:
        """Pedazos de texto (con marcadores, nunca valores) donde aparece un dato: para saber que es."""
        marca, out = self.marcador(id_), []
        with self.mem._lock:
            for tabla, col in (("recuerdos", "texto"), ("conversaciones", "pregunta"), ("conversaciones", "respuesta"),
                               ("keep_notas", "resumen")):
                with contextlib.suppress(Exception):
                    for (t,) in self.mem.db.execute(f"SELECT {col} FROM {tabla} WHERE instr({col}, ?) > 0 LIMIT 3",
                                                    (marca,)):
                        i = t.index(marca)
                        out.append(f"{tabla}: …{t[max(0, i - antes):i + despues]}…")
                        if len(out) >= maximo:
                            return [self.tapar(x) for x in out]
        import gzip
        carpeta = self.carpeta / "biblioteca"
        for f in (carpeta.glob("*.txt.gz") if carpeta.is_dir() else []):
            with contextlib.suppress(Exception):
                t = gzip.decompress(f.read_bytes()).decode("utf-8", "ignore")
                if marca in t:
                    i = t.index(marca)
                    out.append(f"documento {f.name[:-7]}: …{t[max(0, i - antes):i + despues]}…")
                    if len(out) >= maximo:
                        break
        return [self.tapar(x) for x in out]

    def _textos_con(self, marca: str) -> list[str]:
        out = []
        with self.mem._lock:
            for tabla, col in (("recuerdos", "texto"), ("conversaciones", "pregunta"), ("conversaciones", "respuesta"),
                               ("cuarentena", "texto"), ("keep_notas", "texto")):
                with contextlib.suppress(Exception):
                    out += [t for (t,) in self.mem.db.execute(
                        f"SELECT {col} FROM {tabla} WHERE instr({col}, ?) > 0", (marca,))]
        import gzip
        carpeta = self.carpeta / "biblioteca"
        for f in (carpeta.glob("*.txt.gz") if carpeta.is_dir() else []):
            with contextlib.suppress(Exception):
                t = gzip.decompress(f.read_bytes()).decode("utf-8", "ignore")
                if marca in t:
                    out.append(t)
        return out

    def falsos_positivos(self) -> list[dict]:
        """Datos que las reglas de ahora ya NO tomarian por secretos en ninguno de los textos donde estan (una
        palabra comun, el numero de un tramite, una linea de OCR). Solo ids y titulos, nunca valores."""
        out = []
        for x in self.lista():
            if x["categoria"] == "nota":
                continue
            v = self.valor(x["id"])
            if not v or solo_marcadores(v):
                continue
            marca = self.marcador(x["id"])
            textos = self._textos_con(marca)
            if not textos:
                continue
            secreto = False
            for t in textos:
                for k in [m.start() for m in re.finditer(re.escape(marca), t)][:5]:
                    ventana = t[max(0, k - 120):k] + v + t[k + len(marca):k + len(marca) + 80]
                    ini = len(t[max(0, k - 120):k])
                    if any(not (b <= ini or a >= ini + len(v)) for a, b, *_ in detectar(ventana)):
                        secreto = True
                        break
                if secreto:
                    break
            if not secreto:
                out.append({"id": x["id"], "titulo": x["titulo"], "categoria": x["categoria"], "textos": len(textos)})
        return out

    def devolver(self, ids: list[int]) -> dict:
        """Lo que no era secreto vuelve a su lugar en cada texto (el valor reemplaza al marcador) y sale de la
        boveda. Solo para los que falsos_positivos() senala."""
        import gzip
        permitidos = {x["id"] for x in self.falsos_positivos()}
        hecho = []
        for i in ids:
            if i not in permitidos or (v := self.valor(i)) is None:
                continue
            marca = self.marcador(i)
            with self.mem._lock:
                db = self.mem.db
                for tabla, col in (("recuerdos", "texto"), ("conversaciones", "pregunta"), ("conversaciones", "respuesta"),
                                   ("cuarentena", "texto"), ("keep_notas", "texto"), ("keep_notas", "resumen"),
                                   ("entidades", "nombre")):
                    with contextlib.suppress(Exception):
                        db.execute(f"UPDATE {tabla} SET {col}=replace({col}, ?, ?) WHERE instr({col}, ?) > 0",
                                   (marca, v, marca))
            self._quitar_de_biblioteca(marca, v)
            if self.borrar(i):
                hecho.append(i)
        if hecho:
            log.info("[boveda] %d datos que no eran secretos devueltos a sus textos", len(hecho))
        return {"devueltos": hecho}

    def arreglar_marcadores(self, aplicar: bool = False) -> dict:
        """Datos cuyo "valor" es solo un marcador (o que repiten exacto el valor de otro): no sirven. Cada marcador
        suyo pasa, en todos los textos, al dato real al que apuntaba, y el dato sobrante se quita."""
        rev = self.revisar_contenido()
        cambios: dict[int, str] = {}
        for x in rev:
            if x.get("forma") == "solo un marcador" and x.get("apunta_a"):
                cambios[x["id"]] = self.marcador(x["apunta_a"])
            elif x.get("repite"):
                cambios[x["id"]] = self.marcador(x["repite"])
        sin_destino = [x["id"] for x in rev if x.get("forma") == "solo un marcador" and not x.get("apunta_a")]
        hecho = self.descartar(cambios) if aplicar and cambios else {}
        return {"a_quitar": len(cambios), "sin_destino": sin_destino, "hecho": hecho,
                "detalle": [{"id": i, "pasa_a": v} for i, v in cambios.items()]}

    def tiene(self, valor: str) -> bool:
        """Si ya esta guardado y se puede abrir (una copia rota no cuenta: se vuelve a guardar)."""
        with self.mem._lock:
            f = self.mem.db.execute("SELECT id FROM boveda WHERE huella=?", (self._huella(valor),)).fetchone()
        return f is not None and self.valor(f[0]) is not None

    def valor(self, id_: int) -> str | None:
        with self.mem._lock:
            f = self.mem.db.execute("SELECT titulo, nonce, cifrado FROM boveda WHERE id=?", (id_,)).fetchone()
        if not f:
            return None
        from cryptography.exceptions import InvalidTag
        try:
            return self._abierta().decrypt(f["nonce"], f["cifrado"], f["titulo"].encode("utf-8")).decode("utf-8")
        except InvalidTag:
            # guardado con el titulo entero y la base con el titulo recortado: se prueba con espacios de mas
            for t in (f["titulo"] + " ", f["titulo"] + "\n", " " + f["titulo"]):
                with contextlib.suppress(InvalidTag):
                    return self._abierta().decrypt(f["nonce"], f["cifrado"], t.encode("utf-8")).decode("utf-8")
            return None

    def danados(self) -> list[int]:
        """Datos que no se pueden abrir (se cifraron con un titulo distinto al guardado)."""
        with self.mem._lock:
            ids = [f[0] for f in self.mem.db.execute("SELECT id FROM boveda")]
        return [i for i in ids if self.valor(i) is None]

    def lista(self) -> list[dict]:
        """Titulos y categorias (sin valores): lo que puede ver un modelo o la app sin abrir nada."""
        with self.mem._lock:
            return [dict(f) for f in self.mem.db.execute(
                "SELECT id, titulo, categoria, origen, creado FROM boveda ORDER BY id DESC")]

    def borrar(self, id_: int) -> bool:
        with self.mem._lock:
            ok = self.mem.db.execute("DELETE FROM boveda WHERE id=?", (id_,)).rowcount > 0
        self._cache = None
        return ok

    def renombrar(self, id_: int, titulo: str) -> bool:
        """El titulo va pegado al cifrado (dato asociado): se vuelve a cifrar con el nuevo."""
        v = self.valor(id_)
        if v is None:
            return False
        nonce = os.urandom(12)
        cif = self._abierta().encrypt(nonce, v.encode("utf-8"), titulo.strip()[:120].encode("utf-8"))
        with self.mem._lock:
            self.mem.db.execute("UPDATE boveda SET titulo=?, nonce=?, cifrado=? WHERE id=?",
                                (titulo.strip()[:120], nonce, cif, id_))
        return True

    def _valores(self) -> dict[int, str]:
        if self.bloqueada:
            return {}
        if self._cache is None:
            with self.mem._lock:
                ids = [f[0] for f in self.mem.db.execute("SELECT id FROM boveda WHERE categoria != 'nota'")]
            self._cache = {i: v for i in ids if (v := self.valor(i))}
        return self._cache

    # ------------------------------------------------------------------ marcadores
    @staticmethod
    def marcador(id_: int) -> str:
        return f"‹B{id_}›"

    def destapar(self, texto: str) -> str:
        """Pone los valores reales en lugar de los marcadores (solo para el usuario o para escribir en una pagina)."""
        if "‹B" not in texto:
            return texto

        def poner(m):
            try:
                v = self.valor(int(m.group(1)))
            except Bloqueada:
                return m.group(0)
            return v if v is not None else m.group(0)
        return MARCA.sub(poner, texto)

    def tapar(self, texto: str) -> str:
        """Cambia cualquier valor guardado que aparezca en un texto (una pagina, un correo) por su marcador."""
        if not texto:
            return texto
        for i, v in sorted(self._valores().items(), key=lambda x: -len(x[1])):
            if len(v) >= 4 and v in texto:  # palabra entera: un PIN 1234 no se tapa dentro de $12345
                texto = re.sub(rf"(?<![\w]){re.escape(v)}(?![\w])", self.marcador(i), texto)
            digitos = re.sub(r"\D", "", v)
            if len(digitos) >= 7 and len(digitos) >= len(re.sub(r"[\s.#-]", "", v)) - 1:
                # un numero se escribe de muchas formas (123-456-789, 123 456 789, A123456789): se tapa igual
                patron = r"(?<![\w])(?:A\s?#?\s?)?" + r"[\s.-]?".join(digitos) + r"(?!\d)"
                texto = re.sub(patron, self.marcador(i), texto, flags=re.I)
        return texto

    def tapar_nuevos(self, texto: str, titulo_base: str, origen: str = "keep") -> tuple[str, list[int]]:
        """Busca secretos en un texto, los guarda cifrados y devuelve el texto con marcadores."""
        ids = []
        if self.bloqueada:  # no se puede guardar: se oculta igual, nunca llega en claro a un modelo
            for ini, fin, *_ in reversed(detectar(texto)):
                texto = texto[:ini] + "‹oculto: bóveda bloqueada›" + texto[fin:]
            return texto, ids
        for ini, fin, cat, etiqueta in reversed(detectar(texto)):
            rid = self.guardar(texto[ini:fin], f"{etiqueta} ({titulo_base})"[:120], cat, origen)
            ids.append(rid)
            texto = texto[:ini] + self.marcador(rid) + texto[fin:]
        return self.tapar(texto), ids

    async def proteger_existentes(self) -> int:
        """Lo que ya estaba en la memoria, el historial o la cuarentena antes de la boveda: cada secreto se guarda
        cifrado y el texto queda con el marcador (los recuerdos se vuelven a indexar)."""
        from . import reglas as _reglas
        db, n = self.mem.db, 0
        with self.mem._lock:
            filas = db.execute("SELECT id, texto, origen, confianza FROM recuerdos").fetchall()
        import asyncio
        for k, f in enumerate(filas):
            if k % 10 == 0:
                await asyncio.sleep(0)  # cientos de textos: que el cerebro siga respondiendo mientras tanto
            t = f["texto"] or ""
            # un secreto nuevo (con su etiqueta) o uno que ya esta en la boveda escrito en otro recuerdo
            nuevo = self.tapar_nuevos(t, "de tu memoria", "memoria")[0] if detectar(t) else self.tapar(t)
            if nuevo != t and _reglas.revisar(nuevo, f["origen"] or "auto")[0] is None:
                with self.mem._lock:  # el dato no pasa otra regla: igual el secreto no queda en claro
                    self.mem.db.execute("UPDATE recuerdos SET texto=? WHERE id=?", (nuevo, f["id"]))
                n += 1
            elif nuevo != t and await self.mem.editar(f["id"], nuevo, f["origen"] or "auto",
                                                    "dato confidencial movido a la boveda", f["confianza"]):
                n += 1
        for tabla, cols in (("conversaciones", ("pregunta", "respuesta")), ("cuarentena", ("texto", "motivo"))):
            with self.mem._lock:
                filas = db.execute(f"SELECT id, {', '.join(cols)} FROM {tabla}").fetchall()
            for k, f in enumerate(filas):
                if k % 10 == 0:
                    await asyncio.sleep(0)
                nuevos = {}
                for c in cols:
                    t = f[c] or ""
                    if detectar(t):
                        nuevos[c] = self.tapar_nuevos(t, "de tu historial", "memoria")[0]
                    elif (tt := self.tapar(t)) != t:
                        nuevos[c] = tt
                if nuevos:
                    with self.mem._lock:
                        db.execute(f"UPDATE {tabla} SET {', '.join(f'{c}=?' for c in nuevos)} WHERE id=?",
                                   (*nuevos.values(), f["id"]))
                    n += 1
        # notas de Keep ya ordenadas y titulos de la boveda: un secreto que se colo (por una regla nueva o una forma
        # que antes no se reconocia) se tapa solo, sin que nadie tenga que darse cuenta
        with contextlib.suppress(Exception):
            with self.mem._lock:
                filas = db.execute("SELECT id, texto, titulo, resumen FROM keep_notas").fetchall()
            for k, f in enumerate(filas):
                if k % 10 == 0:
                    await asyncio.sleep(0)
                cambios = {}
                for c in ("texto", "titulo", "resumen"):
                    t = f[c] or ""
                    nuevo = self.tapar_nuevos(t, "nota de Keep", "keep")[0] if detectar(t) else self.tapar(t)
                    if nuevo != t:
                        cambios[c] = nuevo
                if cambios:
                    with self.mem._lock:
                        db.execute(f"UPDATE keep_notas SET {', '.join(f'{c}=?' for c in cambios)} WHERE id=?",
                                   (*cambios.values(), f["id"]))
                    n += 1
        for x in self.lista():
            if detectar(x["titulo"]) or self.tapar(x["titulo"]) != x["titulo"]:
                with contextlib.suppress(Exception):
                    self.renombrar(x["id"], f"{x['categoria'].capitalize()} protegido")
                    n += 1
        if n:
            log.info("[boveda] %d textos viejos protegidos (el secreto quedo cifrado)", n)
        return n

    _ETIQUETAS = [  # (palabras del contexto, nombre claro)
        (r"cuenta uscis|uscis online|online account", "Número de cuenta USCIS"),
        (r"a-?number|n[uú]mero a\b|\ba#|uscis ?#|a-?file|expediente", "A-Number"),
        (r"seguro social|ssn|social security", "Seguro Social (SSN)"),
        (r"pasaporte|passport", "Pasaporte"),
        (r"carn[eé]|identidad cubano|n[uú]mero de identidad", "Carné de identidad"),
        (r"conductor|licencia|driver", "Licencia o ID de conductor"),
        (r"sujeto|subject id", "Número de sujeto de ICE"),
        (r"shots", "SHOTS ID (vacunas)"),
        (r"medicaid|simply|liberty dental", "ID de Medicaid"),
        (r"miembro|member", "Número de miembro"),
        (r"ruta|routing|route", "Número de ruta del banco"),
        (r"frase de recuperaci[oó]n", "Frase de recuperación"),
        (r"c[oó]digos de respaldo", "Códigos de respaldo"),
        (r"cuenta|account", "Número de cuenta"),
    ]
    _GENERICO = re.compile(r"\((de tu memoria|de tu historial|nota de Keep|dicho en el chat|documento|"
                           r"de tus documentos)\)\s*$")

    _ROLES = {"esposa": "tu esposa", "esposo": "tu esposo", "pareja": "tu pareja", "hijo": "tu hijo",
              "hija": "tu hija", "madre": "tu madre", "padre": "tu padre", "hermano": "tu hermano",
              "hermana": "tu hermana"}

    def _familia(self) -> list[tuple[set[str], str]]:
        """De quien puede ser un dato: tu familia por su nombre (lo que dijiste y el grafo) o por su rol."""
        out = []
        g = getattr(self.mem, "grafo", None)
        tuyos: set[str] = set()
        with contextlib.suppress(Exception):
            ident = g.identidades()
            tuyos = set(ident["usuario"]["tokens"])  # tu hijo lleva tu nombre: lo que es tuyo no cuenta como suyo
            for rol, f in ident["familia"].items():
                out.append(({w for w in f["clave"].split() if len(w) >= 3} - tuyos, self._ROLES.get(rol, rol)))
        with contextlib.suppress(Exception), self.mem._lock:
            for nombre, tipo in self.mem.db.execute(
                    "SELECT e.clave, r.tipo FROM relaciones r JOIN entidades e ON e.id=r.origen JOIN entidades u "
                    "ON u.id=r.destino WHERE u.clave='usuario' AND r.tipo IN ('esposa_de','esposo_de','casada_con',"
                    "'pareja_de','hijo_de','hija_de','madre_de','padre_de','hermano_de','hermana_de')"):
                out.append(({w for w in nombre.split() if len(w) >= 3} - tuyos,
                            self._ROLES.get(tipo.split("_")[0], "")))
        # lo que dicen tus recuerdos con evidencia ("El usuario se caso con Ana Perez Gil", "su esposa Ana ..."),
        # aunque nadie haya escrito "mi esposa se llama": asi el grafo incompleto no confunde a tu esposa con tu hijo
        nombre = r"([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+(?:de\s+)?[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){0,3})"
        patrones = [(rf"(?:se cas[oó] con|casad[oa] con|su esposa(?: es| se llama|,)?|la esposa del usuario"
                     rf"(?: es| se llama|,)?)\s+{nombre}", "tu esposa"),
                    (rf"(?:su esposo(?: es| se llama|,)?|el esposo del usuario(?: es| se llama|,)?)\s+{nombre}",
                     "tu esposo"),
                    (rf"(?:su hijo(?: es| se llama|,)?|el hijo del usuario(?: es| se llama|,)?)\s+{nombre}", "tu hijo"),
                    (rf"(?:su hija(?: es| se llama|,)?|la hija del usuario(?: es| se llama|,)?)\s+{nombre}", "tu hija")]
        with contextlib.suppress(Exception), self.mem._lock:
            for (t,) in self.mem.db.execute(
                    "SELECT texto FROM recuerdos WHERE texto LIKE '%espos%' OR texto LIKE '%cas_ con%' "
                    "OR texto LIKE '%hij%'"):
                for pat, et in patrones:
                    for m in re.finditer(pat, t):
                        palabras = {_sin_acentos(w.lower()) for w in m.group(1).split() if len(w) >= 3}
                        palabras -= {_sin_acentos(w) for w in tuyos} | {"usuario", "cuba", "miami"}
                        if palabras:
                            out.append((palabras, et))
        # un apellido que comparten dos familiares (tu hijo lleva el de su mama) no dice de quien es: se quita
        por_quien: dict[str, set[str]] = {}
        for p, e in out:
            for w in p:
                por_quien.setdefault(_sin_acentos(w.lower()), set()).add(e)
        out = [({w for w in p if len(por_quien.get(_sin_acentos(w.lower()), ())) < 2}, e) for p, e in out]
        out += [({rol}, et) for rol, et in self._ROLES.items()]
        return [(p, e) for p, e in out if p and e]

    @staticmethod
    def forma(valor: str) -> str:
        """Como es un valor, sin mostrarlo: "A-Number valido", "SSN valido", "9 digitos", "texto"..."""
        v = (valor or "").strip()
        d = re.sub(r"\D", "", v)
        if Boveda.forma_anumber(v):
            return "A-Number valido"
        if Boveda.forma_ssn(v):
            return "SSN valido"
        if Boveda.es_anumber(v) and len(d) in (8, 9):
            return "8-9 digitos sin la A"
        if d and set(d) == {"0"}:
            return "solo ceros"
        if re.fullmatch(r"[A-Za-z]*[\d\s.-]+", v):
            return f"{len(d)} digitos"
        return "texto" if len(v.split()) > 1 else "letras y numeros"

    @staticmethod
    def es_ssn(valor: str) -> bool:
        d = re.sub(r"[\s.-]", "", valor or "")
        return bool(re.fullmatch(r"\d{9}", d)) and d[:3] not in ("000", "666") and d[0] != "9" \
            and d[3:5] != "00" and d[5:] != "0000"

    @staticmethod
    def forma_anumber(valor: str) -> bool:
        """Un A-Number por su forma: empieza con la letra A y siguen 8 o 9 digitos."""
        v = re.sub(r"[\s.#-]", "", (valor or "").strip())
        return bool(re.fullmatch(r"[Aa]\d{8,9}", v)) and set(v[1:]) != {"0"}

    @staticmethod
    def forma_ssn(valor: str) -> bool:
        """Un SSN por su forma: 3-2-4 digitos (123-45-6789) y que pueda existir."""
        return bool(re.fullmatch(r"\d{3}[- ]\d{2}[- ]\d{4}", (valor or "").strip())) and Boveda.es_ssn(valor)

    @staticmethod
    def es_anumber(valor: str) -> bool:
        d = re.sub(r"[\s.#-]", "", (valor or "").upper())
        return bool(re.fullmatch(r"A?\d{8,9}", d)) and set(d.lstrip("A")) != {"0"}

    def limpiar_invalidos(self) -> int:
        """Lo que se guardo como secreto pero no lo es (un A-Number "000-000-000" de un formulario en blanco, un
        "numero" que en realidad es texto): vuelve a su lugar en los textos y sale de la boveda."""
        if self.bloqueada:
            return 0
        n = 0
        for x in self.lista():
            if x["categoria"] == "nota":
                continue
            v = self.valor(x["id"]) or ""
            d = re.sub(r"\D", "", v)
            texto = len(re.findall(r"[A-Za-zÁÉÍÓÚáéíóúñÑ]{2,}", v)) >= 1 and len(d) < 6  # palabras, no un numero
            falso = (d and set(d) == {"0"}) or len(v.strip()) < 4 or (
                x["categoria"] in ("identidad", "cuenta") and _es_fecha(v)) or (
                x["categoria"] == "identidad" and re.fullmatch(r"\d{3}\.\d{2}\.\d{4}", v.strip())) or (
                x["categoria"] in ("identidad", "cuenta") and len(d) < 4 and not re.search(r"[A-Za-z]{2}", v)) or (
                x["categoria"] == "identidad" and re.search(r"(?i)a-?number|\ba#|n[uú]mero a\b", x["titulo"])
                and texto)
            if not falso:
                continue
            marca = self.marcador(x["id"])
            with self.mem._lock:
                db = self.mem.db
                filas = db.execute("SELECT id, texto, origen, confianza FROM recuerdos WHERE instr(texto, ?) > 0",
                                   (marca,)).fetchall()
                for tabla, col in (("conversaciones", "pregunta"), ("conversaciones", "respuesta"),
                                   ("cuarentena", "texto"), ("entidades", "nombre")):
                    db.execute(f"UPDATE {tabla} SET {col}=replace({col}, ?, ?) WHERE instr({col}, ?) > 0",
                               (marca, v, marca))
                with contextlib.suppress(Exception):
                    db.execute("UPDATE keep_notas SET texto=replace(texto, ?, ?) WHERE instr(texto, ?) > 0",
                               (marca, v, marca))
                for f in filas:
                    db.execute("UPDATE recuerdos SET texto=? WHERE id=?", (f["texto"].replace(marca, v), f["id"]))
            self._quitar_de_biblioteca(marca, v)
            self.borrar(x["id"])
            n += 1
        if n:
            log.info("[boveda] %d datos que no eran secretos volvieron a su lugar", n)
        return n

    def _quitar_de_biblioteca(self, marca: str, valor: str):
        import gzip
        carpeta = self.carpeta / "biblioteca"
        for f in (carpeta.glob("*.txt.gz") if carpeta.is_dir() else []):
            with contextlib.suppress(Exception):
                t = gzip.decompress(f.read_bytes()).decode("utf-8", "ignore")
                if marca in t:
                    f.write_bytes(gzip.compress(t.replace(marca, valor).encode("utf-8")))

    def revision(self) -> list[dict]:
        """Para revisar la boveda sin ver nada: titulo, como es cada valor y si su titulo le corresponde."""
        finales = self._finales_ssn()
        out = []
        digitos = {i: re.sub(r"\D", "", v) for i, v in self._valores().items()}
        for x in self.lista():
            if x["categoria"] == "nota":
                continue
            v = self.valor(x["id"]) or ""
            f = self.forma(v)
            d = re.sub(r"\D", "", v)
            t = x["titulo"]
            cuadra = not ((re.search(r"(?i)a-?number", t) and f not in ("A-Number valido", "8-9 digitos sin la A"))
                          or (re.search(r"(?i)ssn|seguro social", t) and not (f == "SSN valido" or self.es_ssn(v))))
            # casi igual a otro dato (1 o 2 cifras distintas, mismo largo): suele ser el mismo numero leido mal
            # de un documento escaneado
            parecido = [i for i, o in digitos.items() if i != x["id"] and len(d) >= 7 and len(o) == len(d)
                        and 0 < sum(a != b for a, b in zip(o, d)) <= 2]
            unico = re.fullmatch(r"(A-Number|Seguro Social \(SSN\)) \((tú|tu [a-záéíóúñ]+)\)", t)
            repetido = [o["id"] for o in self.lista() if unico and o["id"] != x["id"] and o["titulo"] == t]
            out.append({"id": x["id"], "titulo": t, "categoria": x["categoria"], "forma": f, "cuadra": cuadra,
                        "mismo_titulo": repetido,
                        "termina_como_tu_ssn": len(d) == 9 and d[-4:] in finales, "parecido_a": parecido})
        return out

    def _textos_notas(self) -> list[str]:
        """Tus notas guardadas enteras en la boveda (las de Keep), con cada secreto ya como su marcador."""
        out = []
        for x in self.lista():
            if x["categoria"] == "nota":
                with contextlib.suppress(Exception):
                    out.append(self.tapar(self.valor(x["id"]) or ""))
        return out

    def notas_para_revisar(self) -> list[dict]:
        """Tus notas de la boveda para revisar como estan escritas, SIN ningun valor: cada secreto como su marcador,
        y cualquier otro numero o palabra rara (claves) tapados. Solo para la revision desde esta PC."""
        out = []
        for x in self.lista():
            if x["categoria"] != "nota":
                continue
            t = self.tapar(self.valor(x["id"]) or "")  # lo guardado: su marcador (y abajo, que es)
            for a, b, *_ in sorted(detectar(t), reverse=True):  # lo demas que parece secreto, tapado
                if not re.fullmatch(r"‹B\d+›", t[a:b]):
                    t = t[:a] + "▒" + t[b:]
            titulos = {f"‹B{y['id']}›": y["titulo"] for y in self.lista()}
            t = re.sub(r"‹B\d+›", lambda m: f"{m.group(0)}{{{titulos.get(m.group(0), '?')}}}", t)
            lineas = []
            for linea in t.splitlines():
                palabras = []
                if len(re.findall(r"\b[a-z]{3,12}\b", linea)) >= 4 and not re.search(r"[A-ZÁÉÍÓÚ.,:;]", linea):
                    lineas.append("▒")  # palabras sueltas en minuscula: puede ser parte de una frase de recuperacion
                    continue
                for w in linea.split():
                    if "‹B" in w:
                        palabras.append(re.sub(r"(‹B\d+›)|\d", lambda m: m.group(1) or "#", w))
                    elif re.search(r"\d", w):
                        palabras.append(re.sub(r"\d", "#", re.sub(r"[A-Za-z]", "x", w)) if re.search(r"[A-Za-z]", w)
                                        else re.sub(r"\d", "#", w))
                    elif re.search(r"[^\wÁÉÍÓÚáéíóúñÑ.,:;()¿?¡!/'\"-]", w) or (
                            re.search(r"[a-z]", w) and re.search(r"[A-Z]", w[1:])):
                        palabras.append("▒")  # parece una clave
                    else:
                        palabras.append(w)
                lineas.append(" ".join(palabras))
            out.append({"id": x["id"], "titulo": x["titulo"], "texto": "\n".join(lineas)[:3000]})
        return out

    def _textos_biblioteca(self) -> list[str]:
        """Las frases de tus documentos guardados donde aparece cada marcador (para saber que es cada dato)."""
        import gzip
        carpeta = self.carpeta / "biblioteca"
        out = []
        if carpeta.is_dir():
            for f in carpeta.glob("*.txt.gz"):
                with contextlib.suppress(Exception):
                    t = gzip.decompress(f.read_bytes()).decode("utf-8", "ignore")
                    out += [m.group(0) for m in re.finditer(r"[^\n]{0,120}‹B\d+›[^\n]{0,40}", t)]
        return out

    def _finales_ssn(self) -> set[str]:
        """Los ultimos 4 de TU Seguro Social segun tu memoria. Solo oraciones que no hablan de un familiar: "el SSN de
        tu esposa termina en 1234" no dice nada del tuyo (antes se colaba y el SSN de la esposa quedaba como tuyo)."""
        ajenos = {_sin_acentos(w.lower()) for p, _ in self._familia() for w in p}
        ajenos |= {"esposa", "esposo", "conyuge", "spouse", "hijo", "hija", "madre", "padre", "hermano", "hermana",
                   "pareja"}
        out = set()
        with self.mem._lock:
            filas = self.mem.db.execute(
                "SELECT texto FROM recuerdos WHERE lower(texto) LIKE '%seguro social%' OR lower(texto) LIKE '%ssn%'"
            ).fetchall()
        for (t,) in filas:
            for oracion in re.split(r"(?<=[.;])\s+", t):
                antes_de_ssn = _sin_acentos(oracion.lower())
                for m in re.finditer(r"(?i)(?:seguro social|ssn)\D{0,60}?termina(?:do|da)? en (\d{4})", oracion):
                    trozo = antes_de_ssn[:m.end()]
                    if not any(re.search(rf"\b{re.escape(w)}\b", trozo) for w in ajenos if len(w) >= 3):
                        out.add(m.group(1))
        return out

    def titular(self) -> int:
        """Titulos claros para lo guardado ("A-Number (tu esposa)" en vez de "ID (de tu memoria)"), sacados de la frase
        donde se usa cada dato en tu memoria: que es y de quien. Nunca con el valor. Solo cambia titulos genericos
        (los que pusiste tu se respetan)."""
        if self.bloqueada:
            return 0
        n = 0
        with self.mem._lock:
            textos = [f[0] for f in self.mem.db.execute("SELECT texto FROM recuerdos WHERE texto LIKE '%‹B%'")]
        with self.mem._lock:  # lo que tu le dijiste en el chat o en una llamada: tus palabras, lo mas fiable
            textos += [f[0] for f in self.mem.db.execute(
                "SELECT pregunta FROM conversaciones WHERE pregunta LIKE '%‹B%' AND origen != 'aviso' "
                "ORDER BY id DESC LIMIT 400")]
        textos += self._textos_notas()  # tus notas (Keep): lo que escribiste tu cuenta como tu memoria
        n_mem = len(textos)
        textos += self._textos_biblioteca()
        familia = self._familia()
        yo = self._tus_palabras(familia)
        todos_tuyos: set[str] = set()
        with contextlib.suppress(Exception):
            todos_tuyos = {_sin_acentos(w) for w in self.mem.grafo.identidades()["usuario"]["tokens"] if len(w) >= 3}
        finales = self._finales_ssn()
        # los A-Number que se saben con seguridad (los que tu memoria nombra asi): esos nunca son un SSN
        anumeros = set()
        for t in textos:
            for mm in re.finditer(r"(?i)(?:a-?number|n[uú]mero a)\W{0,12}(‹B(\d+)›)", t):
                anumeros.add(re.sub(r"\D", "", self.valor(int(mm.group(2))) or ""))
        for x in self.lista():
            # generico, o puesto por esta misma funcion (se revisa otra vez: puede haber mejor informacion)
            generico = bool(self._GENERICO.search(x["titulo"])) or any(
                re.fullmatch(rf"{re.escape(e)} \((tú|tu [a-záéíóúñ]+|sin confirmar)\)", x["titulo"]) for _, e in self._ETIQUETAS)
            if x["categoria"] == "nota" or not generico:
                continue
            # tu Seguro Social: 9 digitos que terminan en lo que tus documentos dicen del tuyo (aunque se haya
            # guardado con otro nombre, como "identidad")
            v = re.sub(r"\D", "", self.valor(x["id"]) or "")
            if len(v) == 9 and v[-4:] in finales and v not in anumeros and self.es_ssn(v):
                if self.renombrar(x["id"], "Seguro Social (SSN) (tú)"):
                    n += 1
                continue
            marca = self.marcador(x["id"])
            bruto = self.valor(x["id"]) or ""
            frase = next((t for t in textos if marca in t), "")
            antes = frase[:frase.find(marca)][-90:].lower() if frase else ""
            cerca_txt = frase[max(0, frase.find(marca) - 60):frase.find(marca) + 60] if frase else ""
            # de otra persona: viene en una lista de antecedentes (APELLIDO,NOMBRE ... XXX-XX-1234) sin tu nombre
            if frase and (len(re.findall(r"\b[A-Z]{3,},[A-Z]{3,}\b", cerca_txt)) >= 2
                          or re.search(r"X{3}-\s?X{2}-", cerca_txt)) \
                    and not (todos_tuyos and len({w for w in todos_tuyos
                                                 if re.search(rf"\b{re.escape(w)}\b", _sin_acentos(cerca_txt.lower()))}) >= 2):
                if x["titulo"] != "Número de otra persona (documento)" and \
                        self.renombrar(x["id"], "Número de otra persona (documento)"):
                    n += 1
                continue
            # 1) la forma ayuda (A + 8/9 digitos, 3-2-4 digitos) pero sola no basta: muchas cosas empiezan con A y
            # siguen numeros (y un escaneo malo inventa numeros). Hace falta la etiqueta cerca, o un recuerdo tuyo
            etiqueta_a = bool(re.search(r"a-?number|n[uú]mero a\b|\ba\s?#|a-?file|alien|file ?no", antes))
            etiqueta_s = bool(re.search(r"seguro social|ssn|social security", antes))
            nombre = "A-Number" if self.forma_anumber(bruto) and etiqueta_a else \
                "Seguro Social (SSN)" if self.forma_ssn(bruto) and (etiqueta_s or not etiqueta_a) else None
            if not nombre and not frase:
                continue  # sin forma clara ni una frase que diga que es, no se adivina
            if not nombre:
                # 2) la etiqueta mas cercana (en "A-Number: ... SSN: ‹B5›" el dato es el SSN, no el A-Number)
                cerca = [(max(m.end() for m in re.finditer(p, antes)), e) for p, e in self._ETIQUETAS
                         if re.search(p, antes)]
                nombre = max(cerca)[1] if cerca else None
            # el nombre tiene que cuadrar con como es el valor: un A-Number son 8 o 9 digitos, un SSN 9 validos
            if nombre == "A-Number" and not self.es_anumber(self.valor(x["id"]) or ""):
                nombre = None
            if nombre == "Seguro Social (SSN)" and not self.es_ssn(self.valor(x["id"]) or ""):
                nombre = None
            if not nombre:
                if any(re.fullmatch(rf"{re.escape(e)} \((tú|tu [a-záéíóúñ]+|sin confirmar)\)", x["titulo"])
                       for _, e in self._ETIQUETAS):
                    self.renombrar(x["id"], "Dato protegido (de tus documentos)")  # un nombre que estaba mal
                    n += 1
                continue
            quien = self._duenio(marca, textos, familia, yo, n_mem, todos_tuyos)
            titulo = f"{nombre} ({quien})"
            if titulo != x["titulo"] and self.renombrar(x["id"], titulo):
                n += 1
        return n

    def _tus_palabras(self, familia: list[tuple[set[str], str]]) -> set[str]:
        """Tus nombres que no comparte nadie de tu familia (tu hijo lleva tu nombre: ese no sirve para decidir)."""
        with contextlib.suppress(Exception):
            ident = self.mem.grafo.identidades()
            tuyos = set(ident["usuario"]["tokens"])
            de_otros = set().union(*(p for p, _ in familia)) if familia else set()
            # los nombres COMPLETOS de tu familia (sin quitarles lo tuyo): si tu hijo lleva tu nombre y apellido, comparte
            # esos nombres contigo, asi que no dicen que el dato sea tuyo
            for f in ident.get("familia", {}).values():
                de_otros |= set(str(f.get("clave", "")).split())
            with self.mem._lock:
                for (nombre,) in self.mem.db.execute(
                        "SELECT e.clave FROM relaciones r JOIN entidades e ON e.id=r.origen JOIN entidades u "
                        "ON u.id=r.destino WHERE u.clave='usuario' AND r.tipo IN ('esposa_de','esposo_de',"
                        "'casada_con','pareja_de','hijo_de','hija_de','madre_de','padre_de','hermano_de','hermana_de')"):
                    de_otros |= set(nombre.split())
            return {_sin_acentos(w) for w in tuyos if len(w) >= 3} - {_sin_acentos(w.lower()) for w in de_otros}
        return set()

    @staticmethod
    def _duenio(marca: str, textos: list[str], familia: list[tuple[set[str], str]], yo: set[str] | None = None,
                n_mem: int | None = None, tuyos: set[str] | None = None) -> str:
        """De quien es un dato segun donde aparece. En cada aparicion manda el nombre mas cercano ANTES del dato
        (sin pasar otro dato protegido: "Pedro ‹B1› Ana ‹B2›" -> B1 de Pedro, B2 de Ana); despues del dato solo cuenta
        si no viene otro dato detras. Lo de tu memoria pesa mas que el texto leido de un documento. Sin ninguna
        pista: tuyo si sale en tu memoria; si solo sale en documentos, "sin confirmar"."""
        candidatos = [({_sin_acentos(w) for w in pal}, et) for pal, et in familia]
        candidatos.append(({"mi", "mis", "yo", "usuario"}, "tú"))
        yo = {_sin_acentos(w) for w in (yo or ())}
        todos = {_sin_acentos(w) for w in (tuyos or ())} | yo
        votos: dict[str, float] = {}
        en_memoria = False
        for k, t in enumerate(textos):
            de_memoria = n_mem is None or k < n_mem
            low = _sin_acentos(t.lower())
            for m in re.finditer(re.escape(marca), t):
                en_memoria |= de_memoria
                ini = max(0, m.start() - 160)
                previo = [x.end() for x in re.finditer(r"‹B\d+›", low[ini:m.start()])]
                antes = low[ini + (previo[-1] if previo else 0):m.start()]
                # solo la misma oracion: en "fue con su esposa al banco. Datos: numero ‹B1›" la esposa no es la duena
                # del numero (un recuerdo largo no le pasa a un familiar un numero que es tuyo)
                corte = [x.end() for x in re.finditer(r"[.!?;]\s+(?=[a-záéíóúñ¿¡])", antes)]
                antes = _sin_relacion(antes[corte[-1]:] if corte else antes)
                despues = _sin_relacion(low[m.end():m.end() + 60])
                if re.search(r"‹B\d+›", despues):
                    despues = ""  # el nombre de despues es del dato que sigue
                mejor = None
                for pal, et in candidatos:
                    for w in pal:
                        for h in re.finditer(rf"\b{re.escape(w)}\b", antes):
                            d = len(antes) - h.end()
                            mejor = min(mejor or (d, et), (d, et))
                        for h in re.finditer(rf"\b{re.escape(w)}\b", despues):
                            d = 30 + h.start() * 3
                            mejor = min(mejor or (d, et), (d, et))
                # tu nombre cuenta solo completo: dos de tus nombres juntos y al menos uno que nadie de tu familia
                # comparte (nombre y segundo apellido tuyos si; el nombre y apellido que tambien lleva tu hijo, no)
                vistos = [(len(antes) - h.end(), w) for w in (todos or yo)
                          for h in re.finditer(rf"\b{re.escape(w)}\b", antes)]
                if len({w for _, w in vistos}) >= 2 and any(w in yo for _, w in vistos):
                    d = min(x for x, _ in vistos)
                    mejor = min(mejor or (d, "tú"), (d, "tú"))
                if mejor:
                    votos[mejor[1]] = votos.get(mejor[1], 0) + (3 if de_memoria else 1) / (1 + mejor[0] / 40)
        if votos:
            return max(votos, key=votos.get)
        return "tú" if en_memoria else "sin confirmar"

    async def unir_repetidos(self, conservar: set[int] | None = None) -> int:
        """El mismo secreto guardado dos veces (escrito distinto): queda uno, y los marcadores de todos lados pasan a el.
        conservar: ids que otras partes usan (el A-Number de las consultas) y por eso son los que quedan."""
        if self.bloqueada:
            return 0
        conservar = conservar or set()
        grupos: dict[str, list[int]] = {}
        for i, v in self._valores().items():
            if len(k := self._igual(v)) >= 6:
                grupos.setdefault(k, []).append(i)
        n = 0
        for ids in grupos.values():
            if len(ids) < 2:
                continue
            queda = min((i for i in ids if i in conservar), default=min(ids))
            for i in ids:
                if i == queda:
                    continue
                viejo, nuevo = self.marcador(i), self.marcador(queda)
                with self.mem._lock:
                    db = self.mem.db
                    filas = db.execute("SELECT id, texto, origen, confianza FROM recuerdos WHERE instr(texto, ?) > 0",
                                       (viejo,)).fetchall()
                    for tabla, col in (("conversaciones", "pregunta"), ("conversaciones", "respuesta"),
                                       ("cuarentena", "texto"), ("cuarentena", "motivo"), ("entidades", "nombre")):
                        db.execute(f"UPDATE {tabla} SET {col}=replace({col}, ?, ?) WHERE instr({col}, ?) > 0",
                                   (viejo, nuevo, viejo))
                for f in filas:
                    await self.mem.editar(f["id"], f["texto"].replace(viejo, nuevo), f["origen"] or "auto",
                                          "dato repetido de la boveda unido", f["confianza"])
                self.borrar(i)
                n += 1
        if n:
            log.info("[boveda] %d datos repetidos unidos", n)
        return n

    def relevantes(self, consulta: str, maximo: int = 25) -> list[dict]:
        """Los datos protegidos que pueden servir para la pregunta (por su titulo). Si son pocos, todos."""
        todos = [x for x in self.lista() if x["categoria"] != "nota"]
        if len(todos) <= maximo:
            return todos
        from .conocimiento import normalizar
        q = set(normalizar(consulta).split())
        puntos = [(len(q & set(normalizar(f"{x['titulo']} {x['categoria']}").split())), x) for x in todos]
        return [x for p, x in sorted(puntos, key=lambda t: -t[0]) if p][:maximo]

    def para_el_modelo(self, consulta: str) -> str:
        """Linea de contexto: que datos protegidos hay y como usarlos sin verlos."""
        rel = self.relevantes(consulta)
        if not rel:
            return ""
        return ("\nDatos protegidos del usuario (boveda cifrada). NO ves su valor: cuando haga falta, escribe el "
                "marcador exacto (por ejemplo ‹B3›) y Halo pone el valor real solo al mostrarselo al usuario o al "
                "escribirlo en una pagina con navegar_web. Nunca intentes adivinar ni deletrear un valor:\n" +
                "\n".join(f"- {self.marcador(x['id'])} = {x['titulo']}" for x in rel))


class Destapador:
    """Para la respuesta que se va mostrando: cambia los marcadores por su valor aunque lleguen partidos en dos
    trozos ("‹B1" + "2›")."""

    def __init__(self, boveda: Boveda | None):
        self.b = boveda
        self.resto = ""

    def __call__(self, trozo: str) -> str:
        if self.b is None:
            return trozo
        t = self.resto + trozo
        corte = t.rfind("‹")
        if corte != -1 and "›" not in t[corte:] and len(t) - corte < 12:
            self.resto, t = t[corte:], t[:corte]
        else:
            self.resto = ""
        return self.b.destapar(t)

    def final(self) -> str:
        t, self.resto = self.resto, ""
        return self.b.destapar(t) if self.b else t

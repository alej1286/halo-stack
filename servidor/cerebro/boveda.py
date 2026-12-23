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
    # "El numero A del usuario es A220-...", "el expediente A-file A220...": la etiqueta y el numero con palabras en medio
    ("identidad", re.compile(r"(?i)\b(n[uú]mero a|a-?number|a-?file|uscis\s?#|expediente)\b[^\n\d‹]{0,25}?"
                             r"(A?\s?\d{3}[-\s]?\d{3}[-\s]?\d{3})(?!\d)")),
    ("identidad", re.compile(r"(?i)\b(pasaporte|passport|carn[eé] de identidad|n[uú]mero de identidad|"
                             r"identificaci[oó]n de conductor|n[uú]mero de cuenta uscis|uscis online account)\b"
                             r"[^\n\d‹]{0,30}?\b((?=[A-Z0-9]*\d)[A-Z]{0,2}\d{6,12})\b")),
    # Seguro Social con su etiqueta, escrito como sea (591123456, 591 12 3456, 591.12.3456)
    ("identidad", re.compile(r"(?i)\b(ssn|ss ?#|social security(?: number| no\.?| #)?|seguro social|soc\.? ?sec\.?)"
                             r"(?!\w)[^\n\d‹]{0,20}?(\d{3}[-.\s]?\d{2}[-.\s]?\d{4})(?!\d)")),
    ("identidad", re.compile(r"\b(\d{3}[-. ]\d{2}[-. ]\d{4})\b")),  # SSN (3-2-4: un telefono es 3-3-4)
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


_PALABRA_SEMILLA = re.compile(r"[a-z]{3,8}")
_COMUNES = {"para", "con", "que", "los", "las", "del", "una", "por", "como", "pero", "the", "and", "for", "with",
            "that", "this", "you", "are", "from", "have", "not", "your", "una", "este", "esta", "son", "hay"}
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
        if j - i >= 12 and comunes < 2:  # una frase normal en espanol o ingles tiene "de", "the", "para"...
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


def detectar(texto: str) -> list[tuple[int, int, str, str]]:
    """[(inicio, fin, categoria, etiqueta)] de cada secreto encontrado (el valor, sin la etiqueta)."""
    halla = list(_frases_y_codigos(texto))
    for cat, pat in _DETECTORES:
        for m in pat.finditer(texto):
            g = m.lastindex or 0
            ini, fin = (m.start(g), m.end(g)) if g else (m.start(), m.end())
            valor = texto[ini:fin]
            etiqueta = m.group(1) if g >= 2 else cat
            if cat == "tarjeta" and not _luhn(valor):
                continue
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
        if categoria != "nota" and len(k := self._igual(valor)) >= 6:
            for i, v in self._valores().items():
                if self._igual(v) == k:
                    return i
        huella = self._huella(valor)
        with self.mem._lock:
            f = self.mem.db.execute("SELECT id FROM boveda WHERE huella=?", (huella,)).fetchone()
            if f:
                return f[0]
            nonce = os.urandom(12)
            cif = self._abierta().encrypt(nonce, valor.encode("utf-8"), titulo.encode("utf-8"))
            rid = self.mem.db.execute(
                "INSERT INTO boveda (titulo, categoria, nonce, cifrado, huella, origen, creado) VALUES (?,?,?,?,?,?,?)",
                (titulo.strip()[:120] or categoria, categoria, nonce, cif, huella, origen, time.time())).lastrowid
        self._cache = None
        return rid

    def tiene(self, valor: str) -> bool:
        with self.mem._lock:
            return self.mem.db.execute("SELECT 1 FROM boveda WHERE huella=?", (self._huella(valor),)).fetchone() \
                is not None

    def valor(self, id_: int) -> str | None:
        with self.mem._lock:
            f = self.mem.db.execute("SELECT titulo, nonce, cifrado FROM boveda WHERE id=?", (id_,)).fetchone()
        if not f:
            return None
        return self._abierta().decrypt(f["nonce"], f["cifrado"], f["titulo"].encode("utf-8")).decode("utf-8")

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
        for f in filas:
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
            for f in filas:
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
            for f in filas:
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
        out += [({rol}, et) for rol, et in self._ROLES.items()]
        return [(p, e) for p, e in out if p and e]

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
        with self.mem._lock:
            return {m.group(1) for (t,) in self.mem.db.execute(
                "SELECT texto FROM recuerdos WHERE lower(texto) LIKE '%seguro social%' OR lower(texto) LIKE '%ssn%'")
                for m in re.finditer(r"(?i)(?:seguro social|ssn)\D{0,40}?terminad[oa] en (\d{4})", t)}

    def titular(self) -> int:
        """Titulos claros para lo guardado ("A-Number (tu esposa)" en vez de "ID (de tu memoria)"), sacados de la frase
        donde se usa cada dato en tu memoria: que es y de quien. Nunca con el valor. Solo cambia titulos genericos
        (los que pusiste tu se respetan)."""
        if self.bloqueada:
            return 0
        n = 0
        with self.mem._lock:
            textos = [f[0] for f in self.mem.db.execute("SELECT texto FROM recuerdos WHERE texto LIKE '%‹B%'")]
        textos += self._textos_biblioteca()
        familia = self._familia()
        finales = self._finales_ssn()
        # los A-Number que se saben con seguridad (los que tu memoria nombra asi): esos nunca son un SSN
        anumeros = set()
        for t in textos:
            for mm in re.finditer(r"(?i)(?:a-?number|n[uú]mero a)\W{0,12}(‹B(\d+)›)", t):
                anumeros.add(re.sub(r"\D", "", self.valor(int(mm.group(2))) or ""))
        for x in self.lista():
            # generico, o puesto por esta misma funcion (se revisa otra vez: puede haber mejor informacion)
            generico = bool(self._GENERICO.search(x["titulo"])) or any(
                re.fullmatch(rf"{re.escape(e)} \((tú|tu [a-záéíóúñ]+)\)", x["titulo"]) for _, e in self._ETIQUETAS)
            if x["categoria"] == "nota" or not generico:
                continue
            # tu Seguro Social: 9 digitos que terminan en lo que tus documentos dicen del tuyo (aunque se haya
            # guardado con otro nombre, como "identidad")
            v = re.sub(r"\D", "", self.valor(x["id"]) or "")
            if len(v) == 9 and v[-4:] in finales and v not in anumeros:
                if self.renombrar(x["id"], "Seguro Social (SSN) (tú)"):
                    n += 1
                continue
            marca = self.marcador(x["id"])
            frase = next((t for t in textos if marca in t), "")
            if not frase:
                continue  # sin una frase que diga de quien es, no se adivina
            antes = frase[:frase.find(marca)][-90:].lower()
            # la etiqueta mas cercana al dato (en "A-Number: ... SSN: ‹B5›" el dato es el SSN, no el A-Number)
            cerca = [(max(m.end() for m in re.finditer(p, antes)), e) for p, e in self._ETIQUETAS if re.search(p, antes)]
            nombre = max(cerca)[1] if cerca else None
            if not nombre:
                continue
            oracion = frase.lower()
            quien = next((et for pal, et in familia if any(re.search(rf"\b{re.escape(w)}\b", oracion) for w in pal)),
                         "tú")
            titulo = f"{nombre} ({quien})"
            if titulo != x["titulo"] and self.renombrar(x["id"], titulo):
                n += 1
        return n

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

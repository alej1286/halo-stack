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
    ("identidad", re.compile(r"(?i)\b(a-?number|a#|alien(?: number)?|n[uú]mero a)\b\s*[:#]?\s*(A?\s?\d{3}[-\s]?\d{3}[-\s]?\d{3})")),
    ("identidad", re.compile(r"\b(\d{3}-\d{2}-\d{4})\b")),  # SSN
    ("identidad", re.compile(r"(?i)\b(pasaporte|passport|licencia|license|dl|id)\b\s*(?:no\.?|#|num(?:ero)?\.?)?\s*[:#]?\s*((?=[A-Z0-9]*\d)[A-Z0-9]{6,12})\b")),
    ("cuenta", re.compile(r"(?i)\b(cuenta|account|acct|routing|aba|iban|swift)\b[^\n\d]{0,20}([A-Z]{0,4}\d[\d\s-]{5,30}\d)")),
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


def detectar(texto: str) -> list[tuple[int, int, str, str]]:
    """[(inicio, fin, categoria, etiqueta)] de cada secreto encontrado (el valor, sin la etiqueta)."""
    halla = []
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


def cargar_clave(carpeta: Path) -> bytes:
    """La clave de 32 bytes de la boveda. En Windows queda protegida por la cuenta del usuario (DPAPI)."""
    ruta = Path(carpeta) / "boveda.clave"
    windows = sys.platform == "win32"
    if ruta.is_file():
        datos = ruta.read_bytes()
        return _dpapi(datos, False) if windows else base64.b64decode(datos)
    clave = os.urandom(32)
    ruta.write_bytes(_dpapi(clave, True) if windows else base64.b64encode(clave))
    if not windows:
        os.chmod(ruta, 0o600)
        log.warning("[boveda] fuera de Windows la clave no queda protegida por el sistema (solo pruebas)")
    return clave


class Boveda:
    def __init__(self, mem, carpeta: Path, clave: bytes | None = None):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self.mem = mem
        self._clave = clave or cargar_clave(carpeta)
        self._aes = AESGCM(self._clave)
        with mem._lock:
            mem.db.executescript(ESQUEMA)
        self._cache: dict[int, str] | None = None  # valores en RAM (para tapar y destapar rapido)

    # ------------------------------------------------------------------ guardar y leer (solo el cerebro)
    def _huella(self, valor: str) -> str:
        return hmac.new(self._clave, valor.strip().encode("utf-8"), hashlib.sha256).hexdigest()

    def guardar(self, valor: str, titulo: str, categoria: str = "otro", origen: str = "usuario") -> int:
        """Guarda un valor cifrado (o devuelve el id si ya estaba). El titulo no debe revelar el valor."""
        valor = valor.strip()
        if not valor:
            raise ValueError("vacio")
        huella = self._huella(valor)
        with self.mem._lock:
            f = self.mem.db.execute("SELECT id FROM boveda WHERE huella=?", (huella,)).fetchone()
            if f:
                return f[0]
            nonce = os.urandom(12)
            cif = self._aes.encrypt(nonce, valor.encode("utf-8"), titulo.encode("utf-8"))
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
        return self._aes.decrypt(f["nonce"], f["cifrado"], f["titulo"].encode("utf-8")).decode("utf-8")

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
        cif = self._aes.encrypt(nonce, v.encode("utf-8"), titulo.strip()[:120].encode("utf-8"))
        with self.mem._lock:
            self.mem.db.execute("UPDATE boveda SET titulo=?, nonce=?, cifrado=? WHERE id=?",
                                (titulo.strip()[:120], nonce, cif, id_))
        return True

    def _valores(self) -> dict[int, str]:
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
            v = self.valor(int(m.group(1)))
            return v if v is not None else m.group(0)
        return MARCA.sub(poner, texto)

    def tapar(self, texto: str) -> str:
        """Cambia cualquier valor guardado que aparezca en un texto (una pagina, un correo) por su marcador."""
        if not texto:
            return texto
        for i, v in sorted(self._valores().items(), key=lambda x: -len(x[1])):
            if len(v) >= 4 and v in texto:  # palabra entera: un PIN 1234 no se tapa dentro de $12345
                texto = re.sub(rf"(?<![\w]){re.escape(v)}(?![\w])", self.marcador(i), texto)
        return texto

    def tapar_nuevos(self, texto: str, titulo_base: str, origen: str = "keep") -> tuple[str, list[int]]:
        """Busca secretos en un texto, los guarda cifrados y devuelve el texto con marcadores."""
        ids = []
        for ini, fin, cat, etiqueta in reversed(detectar(texto)):
            rid = self.guardar(texto[ini:fin], f"{etiqueta} ({titulo_base})"[:120], cat, origen)
            ids.append(rid)
            texto = texto[:ini] + self.marcador(rid) + texto[fin:]
        return self.tapar(texto), ids

    async def proteger_existentes(self) -> int:
        """Lo que ya estaba en la memoria, el historial o la cuarentena antes de la boveda: cada secreto se guarda
        cifrado y el texto queda con el marcador (los recuerdos se vuelven a indexar)."""
        db, n = self.mem.db, 0
        with self.mem._lock:
            filas = db.execute("SELECT id, texto, origen, confianza FROM recuerdos").fetchall()
        for f in filas:
            if detectar(f["texto"] or ""):
                nuevo, ids = self.tapar_nuevos(f["texto"], "de tu memoria", "memoria")
                if ids and await self.mem.editar(f["id"], nuevo, f["origen"] or "auto",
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
        if n:
            log.info("[boveda] %d textos viejos protegidos (el secreto quedo cifrado)", n)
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

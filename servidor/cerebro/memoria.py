"""Memoria local optimizada (un solo archivo SQLite).

- WAL + synchronous=NORMAL: escrituras rapidas y sin corrupcion si se va la luz.
- Busqueda hibrida: vectores int8 en RAM (milisegundos) + FTS5/BM25, fusionados con RRF.
- Sin duplicados: un recuerdo casi igual a otro refuerza el existente en vez de repetirse.
- Crece poco sin perder nada: las conversaciones viejas se resumen por dia (para buscar)
  y el texto completo se guarda comprimido en el archivo; las fotos viejas se reducen
  en vez de borrarse; la base se compacta sola.
- Se puede exportar e importar entera (un .zip con la base y las fotos).
"""
from __future__ import annotations

import asyncio
import contextvars
import io
import json
import contextlib
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unicodedata
import zipfile
import zlib
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

from .embeddings import Embeddings, cuantizar

ESQUEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA temp_store=MEMORY;
PRAGMA mmap_size=134217728;
PRAGMA cache_size=-16000;
CREATE TABLE IF NOT EXISTS recuerdos (
    id INTEGER PRIMARY KEY,
    creado REAL NOT NULL,
    usado REAL NOT NULL,
    texto TEXT NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'hecho',      -- hecho | diario | nota
    origen TEXT NOT NULL DEFAULT 'auto',     -- auto | usuario
    peso INTEGER NOT NULL DEFAULT 1,         -- cuantas veces se confirmo
    fijo INTEGER NOT NULL DEFAULT 0,         -- fijado por el usuario: nunca caduca
    modelo_vec TEXT,
    vec BLOB
);
CREATE TABLE IF NOT EXISTS conversaciones (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    origen TEXT NOT NULL DEFAULT 'telefono',
    proveedor TEXT,
    pregunta TEXT NOT NULL,
    respuesta TEXT NOT NULL,
    foto TEXT,
    ms INTEGER
);
CREATE INDEX IF NOT EXISTS conversaciones_ts ON conversaciones(ts);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
-- bitacora de la memoria: cada recuerdo creado, actualizado o borrado (lo escriben triggers: no se escapa nada)
CREATE TABLE IF NOT EXISTS bitacora (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    accion TEXT NOT NULL,                   -- creado | actualizado | borrado
    recuerdo INTEGER NOT NULL,
    antes TEXT,
    despues TEXT,
    origen TEXT,
    motivo TEXT
);
CREATE INDEX IF NOT EXISTS bitacora_ts ON bitacora(ts);
CREATE TRIGGER IF NOT EXISTS b_ai AFTER INSERT ON recuerdos BEGIN
    INSERT INTO bitacora (ts, accion, recuerdo, despues, origen)
    VALUES ((julianday('now') - 2440587.5) * 86400.0, 'creado', new.id, new.texto, new.origen); END;
CREATE TRIGGER IF NOT EXISTS b_au AFTER UPDATE OF texto ON recuerdos WHEN old.texto <> new.texto BEGIN
    INSERT INTO bitacora (ts, accion, recuerdo, antes, despues, origen)
    VALUES ((julianday('now') - 2440587.5) * 86400.0, 'actualizado', new.id, old.texto, new.texto, new.origen); END;
CREATE TRIGGER IF NOT EXISTS b_ad AFTER DELETE ON recuerdos BEGIN
    INSERT INTO bitacora (ts, accion, recuerdo, antes, origen)
    VALUES ((julianday('now') - 2440587.5) * 86400.0, 'borrado', old.id, old.texto, old.origen); END;
-- conversaciones viejas: un registro por dia, texto completo comprimido (zlib)
CREATE TABLE IF NOT EXISTS archivo (
    id INTEGER PRIMARY KEY,
    dia TEXT NOT NULL,
    n INTEGER NOT NULL,
    datos BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS archivo_dia ON archivo(dia);
"""

FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS recuerdos_fts USING fts5(
    texto, content='recuerdos', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS r_ai AFTER INSERT ON recuerdos BEGIN
    INSERT INTO recuerdos_fts(rowid, texto) VALUES (new.id, new.texto); END;
CREATE TRIGGER IF NOT EXISTS r_ad AFTER DELETE ON recuerdos BEGIN
    INSERT INTO recuerdos_fts(recuerdos_fts, rowid, texto) VALUES ('delete', old.id, old.texto); END;
CREATE TRIGGER IF NOT EXISTS r_au AFTER UPDATE OF texto ON recuerdos BEGIN
    INSERT INTO recuerdos_fts(recuerdos_fts, rowid, texto) VALUES ('delete', old.id, old.texto);
    INSERT INTO recuerdos_fts(rowid, texto) VALUES (new.id, new.texto); END;
"""

# palabras de relleno que no sirven para buscar por palabra exacta
VACIAS = {"del", "los", "las", "que", "con", "por", "para", "como", "donde", "quien", "cual", "cuando", "esta",
          "este", "eso", "esa", "esto", "mis", "tus", "sus", "una", "uno", "unos", "unas", "hay", "fue", "ser",
          "son", "era", "muy", "mas", "pero", "sin", "sobre", "entre", "tengo", "tiene", "tienes", "cuanto",
          "cuanta", "cuantos", "cuantas", "dime", "sabes", "algo", "todo", "nada", "porque", "les",
          "nos", "ella", "ellos", "usted", "ustedes", "aqui", "alli", "ahora", "hoy", "ayer", "the", "and"}

# palabras de la vida diaria que se dicen de varias formas (la busqueda por palabras exactas no las une sola)
_GRUPOS_SIN = [("renta", "alquiler", "arrendamiento", "rent", "lease", "arrendador"),
               ("trabajo", "empleo", "empleador", "trabaja"),
               ("carro", "auto", "vehiculo", "coche"),
               ("medico", "doctor", "doctora"),
               ("sueldo", "salario", "nomina", "brutos", "gano", "ganaba", "ingresos"),
               ("abogado", "abogada", "bufete"),
               ("casa", "vivienda", "apartamento", "direccion")]
SINONIMOS = {w: tuple(x for x in g if x != w) for g in _GRUPOS_SIN for w in g}

DUPLICADO = 0.90
# "tiene que ver": con 0.30 se descartaba la mitad de las respuestas correctas (medido el 26/12: el recuerdo correcto
# tenia 0.30 de mediana); la escala ya viene calibrada por modelo
MINIMO = 0.12
RRF_K = 60
FORMATO_PAQUETE = 1



def _marcadores_ajenos(texto: str, fuente: str) -> str:
    """Marcadores de la boveda (‹Bn›) que el texto usa y su fuente no tiene: un modelo los puso donde no van."""
    ajenos = set(re.findall(r"‹B\d+›", texto or "")) - set(re.findall(r"‹B\d+›", fuente or ""))
    return ", ".join(sorted(ajenos))

def _clave(texto: str) -> set[str]:
    """Palabras con contenido (sin acentos ni mayusculas) para comparar detalles."""
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return {w for w in re.findall(r"[a-z0-9]+", t) if len(w) > 2 or w.isdigit()}


def _plano(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _nombre_seguro(nombre: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._-]{1,120}", nombre)) and not nombre.startswith(".")


def _titular_en_silencio(b):
    import logging
    log = logging.getLogger("cerebro")
    try:
        if n := b.titular():
            log.info("[boveda] %d datos nuevos con nombre claro", n)
    except Exception as e:  # noqa: BLE001
        log.info("[boveda] no pude ponerles nombre: %s", e)


# una pregunta de prueba (medir rapidez con las rutas de verdad) no se guarda ni se aprende
PRUEBA: contextvars.ContextVar[bool] = contextvars.ContextVar("halo_prueba", default=False)
# la medicion nocturna es trabajo de fondo: nunca gasta tu cuenta personal de Claude (acuerdo)
SIN_PERSONAL: contextvars.ContextVar[bool] = contextvars.ContextVar("halo_sin_personal", default=False)
# una pregunta que hace la PC sola: al modelo le llega sin tu memoria ni lo que venias hablando
SIN_DATOS: contextvars.ContextVar[bool] = contextvars.ContextVar("halo_sin_datos", default=False)



# palabras de pregunta: no salen en los recuerdos, asi que no cuentan para "la memoria ya lo sabe"
PREGUNTONAS = {"donde", "cuando", "cual", "cuales", "como", "cuanto", "cuanta", "cuantos", "cuantas", "quien",
               "quienes", "que", "porque", "dime", "sabes", "recuerdas", "acuerdas", "esta", "estan", "queda", "hay"}

class Memoria:
    def __init__(self, carpeta: Path, emb: Embeddings, lado_foto: int = 1024):
        self.carpeta = Path(carpeta)
        self.fotos = self.carpeta / "fotos"
        self.fotos.mkdir(parents=True, exist_ok=True)
        self.emb = emb
        self.lado_foto = lado_foto
        self._lock = threading.RLock()
        self._tiempos = deque(maxlen=50)  # ms de las ultimas busquedas
        self._abrir()

    def _abrir(self):
        nueva = not (self.carpeta / "memoria.db").exists()
        self.db = sqlite3.connect(self.carpeta / "memoria.db", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        # una segunda conexion SOLO para leer (WAL deja leer mientras otro escribe): la busqueda de cada pregunta ya
        # no espera a que termine de guardarse un lote de un documento o de Keep
        self.db_lectura = sqlite3.connect(self.carpeta / "memoria.db", check_same_thread=False, isolation_level=None)
        self.db_lectura.row_factory = sqlite3.Row
        self._lock_lectura = threading.RLock()
        if nueva:
            self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        self.db.executescript(ESQUEMA)
        # de donde sale cada dato y cuanto confiar en el (y lo que tus reglas no dejaron guardar)
        cols = {f[1] for f in self.db.execute("PRAGMA table_info(recuerdos)")}
        if "confianza" not in cols:
            self.db.execute("ALTER TABLE recuerdos ADD COLUMN confianza TEXT NOT NULL DEFAULT 'confirmado'")
        if "revisado" not in cols:  # cuando decidiste dejar un dato "por confirmar" (sale de la lista de pendientes)
            self.db.execute("ALTER TABLE recuerdos ADD COLUMN revisado REAL")
        # de donde salio cada dato: la fuente (tu mensaje, el correo, el documento, la nota de Keep) y el pedazo que
        # lo dice; asi cualquier dato se puede comprobar
        if "ref" not in cols:
            self.db.execute("ALTER TABLE recuerdos ADD COLUMN ref TEXT")
        if "cita" not in cols:
            self.db.execute("ALTER TABLE recuerdos ADD COLUMN cita TEXT")
        self.db.execute("CREATE TABLE IF NOT EXISTS cuarentena (id INTEGER PRIMARY KEY, ts REAL NOT NULL, "
                        "texto TEXT NOT NULL, origen TEXT, motivo TEXT)")
        # clase y vigencia (fase 2): un estado nuevo cierra el anterior en vez de borrarlo o reescribirlo
        for col in ("clase TEXT", "vigente_desde REAL", "vigente_hasta REAL"):
            with contextlib.suppress(sqlite3.OperationalError):
                self.db.execute(f"ALTER TABLE recuerdos ADD COLUMN {col}")
        self._clasificar_pendientes()
        # con su fuente, lo rechazado se puede volver a revisar con reglas nuevas sin reimportar nada
        for col in ("fuente TEXT", "ref TEXT"):
            with contextlib.suppress(sqlite3.OperationalError):
                self.db.execute(f"ALTER TABLE cuarentena ADD COLUMN {col}")
        try:
            self.db.executescript(FTS)
            self.fts = True
        except sqlite3.OperationalError:
            self.fts = False
        self._ids = np.zeros(0, dtype=np.int64)
        self._mat = np.zeros((0, 0), dtype=np.int8)
        self._matf = None
        self._cargar_indice()
        from .conocimiento import Conocimiento
        self.grafo = Conocimiento(self)

    # ------------------------------------------------------------ indice en RAM
    def _cargar_indice(self):
        with self._lock:
            filas = self.db.execute(
                "SELECT id, vec FROM recuerdos WHERE vec IS NOT NULL AND modelo_vec = ? AND coalesce(clase,'')!='oculto'", (self.emb.nombre,)
            ).fetchall()
            if filas:
                self._ids = np.array([f["id"] for f in filas], dtype=np.int64)
                self._mat = np.stack([np.frombuffer(f["vec"], dtype=np.int8) for f in filas])
            else:
                self._ids = np.zeros(0, dtype=np.int64)
                self._mat = np.zeros((0, 0), dtype=np.int8)
            self._matf = None

    def _indice_agregar(self, id_: int, vec8: bytes):
        v = np.frombuffer(vec8, dtype=np.int8)[None, :]
        if self._mat.size == 0:
            self._mat, self._ids = v.copy(), np.array([id_], dtype=np.int64)
        elif self._mat.shape[1] == v.shape[1]:
            self._mat = np.vstack([self._mat, v])
            self._ids = np.append(self._ids, id_)
        self._matf = None

    def _indice_quitar(self, id_: int):
        m = self._ids != id_
        self._ids, self._mat = self._ids[m], self._mat[m] if self._mat.size else self._mat
        self._matf = None

    def _similares(self, q: np.ndarray, k: int) -> list[tuple[int, float]]:
        if self._mat.size == 0 or self._mat.shape[1] != q.shape[0]:
            return []
        if self._matf is None:  # copia en float32 lista para multiplicar (se arma una sola vez)
            self._matf = self._mat.astype(np.float32) / 127.0
        sims = self._matf @ q.astype(np.float32)
        if hasattr(self.emb, "escala"):
            sims = self.emb.escala(sims)  # a la escala de siempre (cada modelo mide distinto)
        k = min(k, len(sims))
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]
        return [(int(self._ids[i]), float(sims[i])) for i in top]

    # ------------------------------------------------------------ recuerdos
    async def agregar(self, texto: str, origen: str = "auto", tipo: str = "hecho", fijo: bool = False,
                      fuente: str | None = None, ref: str | None = None) -> int | None:
        """fuente: de donde lo saco un modelo (el correo, el documento, la conversacion). Si el dato trae un nombre,
        una fecha o una cifra que no esta en la fuente, el modelo lo invento: no se guarda (queda en cuarentena).
        ref: que fuente es ("documento: I-485", "lo dijiste en el chat"); con la fuente se guarda tambien el pedazo
        que lo dice (cita), para poder comprobar el dato siempre."""
        from . import reglas, verdad
        # una etiqueta que el modelo pega al final ("... estilista. (Memoria)") no es parte del dato
        texto = re.sub(r"\.?\s*\((?:Memoria|Recuerdo)\)\s*\.?\s*$", ".", texto.strip())
        if (b := getattr(self, "boveda", None)) is not None:  # un valor de la boveda nunca queda en claro
            texto = b.tapar(texto)
            fuente = b.tapar(fuente) if fuente else fuente
            # el modelo copio un marcador sin sus signos ("es B8"): si la fuente lo trae como ‹B8›, vuelve a serlo
            if fuente:
                for n in set(re.findall(r"‹B(\d+)›", fuente)):
                    texto = re.sub(rf"(?<![‹\w])B{n}(?![\w›])", f"‹B{n}›", texto)
        if fuente and origen in ("archivo", "fuente"):
            from . import anclas as _an
            texto = _an.fechas_de_eeuu(texto, fuente)  # "09/08/2021" de un formulario de EE. UU. es 8 de septiembre
        if fuente is not None and (raro := _marcadores_ajenos(texto, fuente)):
            # un modelo copio el marcador de otro dato protegido (dijo que el numero de ponchar era el A-Number de la
            # esposa): eso no lo dice la fuente
            self.a_cuarentena(texto, origen, f"usa un dato protegido que no esta en la fuente ({raro})", fuente, ref)
            return None
        if fuente is not None:
            raros = verdad.sin_respaldo(reglas.sin_etiqueta(texto), fuente)
            if raros:
                self.a_cuarentena(texto, origen, "no esta en la fuente (posible invento): " + ", ".join(raros[:6]),
                                  fuente, ref)
                return None
        revisado, confianza, motivo = reglas.revisar(texto, origen)
        if revisado is None:
            self.a_cuarentena(texto, origen, motivo, fuente, ref)
            return None
        texto = revisado
        ahora = time.time()
        m = await self.emb.vectores([texto])
        with self._lock:
            igual = self.db.execute("SELECT id FROM recuerdos WHERE lower(texto)=lower(?) AND coalesce(clase,'')!='oculto'",
                                    (texto,)).fetchone()
            if igual and origen == "usuario":
                self._vuelve(igual["id"])
            if not igual:  # igual salvo acentos o mayusculas ("José" = "Jose")
                plano = _plano(texto)
                igual = next((f for f in self.db.execute(
                    "SELECT id, texto FROM recuerdos WHERE length(texto)=? AND coalesce(clase,'')!='oculto'", (len(texto),))
                    if _plano(f["texto"]) == plano), None)
                if igual and origen == "usuario" and igual["texto"] != texto:
                    # el usuario lo escribe distinto (acentos, mayusculas): manda como lo escribe el
                    self.db.execute("UPDATE recuerdos SET texto=?, origen='usuario', confianza='confirmado', "
                                    "usado=?, peso=peso+1 WHERE id=?", (texto, ahora, igual["id"]))
                    self._motivo(igual["id"], "actualizado", "el usuario lo escribe asi")
                    self._vuelve(igual["id"])
                    return igual["id"]
            if igual:
                self.db.execute("UPDATE recuerdos SET peso=peso+1, usado=?, fijo=max(fijo, ?) WHERE id=?",
                                (ahora, int(fijo), igual["id"]))
                return None
            vec8 = None
            duda = ""
            cierra = None  # estado viejo que este dato reemplaza como vigente
            if m is not None and origen != "usuario":
                # lo que ya se sabe con otras palabras (mismas fechas, cifras y nombres): no se repite
                from . import anclas
                cerca = [(i, s) for i, s in self._similares(m[0], 8)]
                textos = {f["id"]: f["texto"] for f in self.db.execute(
                    f"SELECT id, texto FROM recuerdos WHERE id IN ({','.join('?' * len(cerca))})",
                    [i for i, _ in cerca])} if cerca else {}
                afines = [textos[i] for i, s in cerca if s >= 0.55 and i in textos]
                if afines and anclas.no_aporta(texto, afines):
                    pid = next(i for i, s in cerca if s >= 0.55 and i in textos
                               and anclas.cubre(texto, textos[i]))
                    self.db.execute("UPDATE recuerdos SET peso=peso+1, usado=? WHERE id=?", (ahora, pid))
                    return None
                if (al_reves := anclas.fecha_al_reves(texto, list(textos.values()))) is not None:
                    # un documento de EE. UU. escribe mes/dia: esta fecha la memoria la tiene con dia y mes cambiados
                    confianza = reglas.POR_CONFIRMAR
                    duda = (f"la fecha {al_reves[0]:02d}/{al_reves[1]:02d}/{al_reves[2]} puede estar leída al revés "
                            "(día/mes): la memoria la tiene con el día y el mes cambiados")
            if m is not None:
                vec8 = cuantizar(m[0])
                parecidos = self._similares(m[0], 1)
                if parecidos and parecidos[0][1] >= DUPLICADO:
                    pid = parecidos[0][0]
                    previo = self.db.execute("SELECT texto, vigente_hasta FROM recuerdos WHERE id=?", (pid,)).fetchone()
                    viejas, nuevas = _clave(previo["texto"]) if previo else set(), _clave(texto)
                    from . import anclas as _an
                    # "02/10" y "10/02" tienen las mismas palabras pero son otra fecha: eso no es repetido
                    misma_fecha = _an.fechas(texto) <= _an.fechas(previo["texto"]) if previo else True
                    if nuevas <= viejas and misma_fecha:  # no aporta nada nuevo: solo lo refuerza
                        self.db.execute("UPDATE recuerdos SET peso=peso+1, usado=? WHERE id=?", (ahora, pid))
                        if origen == "usuario":
                            self._vuelve(pid)
                        return None
                    if origen == "usuario" and not previo["vigente_hasta"]:  # la historia no se reescribe: va aparte
                        # lo que dice el usuario corrige la version anterior
                        self.db.execute(
                            "UPDATE recuerdos SET texto=?, origen='usuario', usado=?, peso=peso+1, vec=? WHERE id=?",
                            (texto, ahora, vec8, pid))
                        self._indice_quitar(pid)
                        self._indice_agregar(pid, vec8)
                        return pid
                    if origen != "usuario" and viejas <= nuevas and misma_fecha:  # mismo recuerdo con mas detalle: la version completa
                        self.db.execute("UPDATE recuerdos SET texto=?, usado=?, peso=peso+1, vec=? WHERE id=?",
                                        (texto, ahora, vec8, pid))
                        self._indice_quitar(pid)
                        self._indice_agregar(pid, vec8)
                        return pid
                    # parecido pero con un detalle distinto: se guarda aparte para no perderlo; si los dos son un
                    # estado (donde trabaja, donde vive, su medico), el nuevo reemplaza al viejo como VIGENTE y el viejo
                    # queda como historia (antes quedaban los dos como actuales)
                    if reglas.clase_de(texto) == "estado" and previo and reglas.clase_de(previo["texto"]) == "estado":
                        cierra = pid
            cita = None
            if fuente:
                from .auditar_memoria import _cita
                cita = _cita(texto, fuente)[:400]
            elif origen == "usuario":
                cita = texto[:400]  # lo dijiste tu: el dato es tu propia frase
            ref = ref or {"usuario": "lo dijiste tú", "habitos": "deducido de tus preguntas (hábito)",
                          "keep": "Keep", "archivo": "documento", "fuente": "lo que Halo leyó"}.get(origen, origen)
            cur = self.db.execute(
                "INSERT INTO recuerdos (creado, usado, texto, tipo, origen, fijo, modelo_vec, vec, confianza, ref, "
                "cita, clase, vigente_desde) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ahora, ahora, texto, tipo, origen, int(fijo), self.emb.nombre if vec8 else None, vec8, confianza,
                 ref[:120] if ref else None, cita, reglas.clase_de(texto), ahora))
            if vec8:
                self._indice_agregar(cur.lastrowid, vec8)
            if cierra:
                self.db.execute("UPDATE recuerdos SET vigente_hasta=? WHERE id=? AND vigente_hasta IS NULL",
                                (ahora, cierra))
                self._reemplazado(cierra, cur.lastrowid)
            if duda or motivo:
                self._motivo(cur.lastrowid, "creado", duda or motivo)
            return cur.lastrowid

    async def buscar(self, consulta: str, k: int = 6) -> list[dict]:
        return (await self.buscar_hibrido(consulta, k))[0]

    # cuanto pesa cada forma de buscar al juntarlas. Medido el 26/12 con 26 preguntas reales de respuesta conocida
    # (/interno/vectores/pesos): todo igual 65%; solo significado 92%; significado x2 + palabras 88%. Se dejan las
    # palabras (numeros de recibo, codigos, marcadores de la boveda los encuentra mejor la busqueda exacta). El grafo
    # metia ruido en el orden: sus hechos siguen yendo al contexto, pero no deciden que recuerdos van primero.
    # "grafo_nombrado": peso del grafo SOLO cuando la pregunta nombra a alguien o algo conocido (fase 3). Queda en 0
    # hasta que la prueba de preguntas de respuesta conocida demuestre que ayuda sin bajar del 92 %.
    PESOS = {"vectores": 2.0, "palabras": 1.0, "palabras_preciso": 1.0, "grafo": 0.0, "grafo_nombrado": 0.0}

    async def buscar_hibrido(self, consulta: str, k: int = 6, pesos: dict | None = None,
                             vec=None) -> tuple[list[dict], list[str]]:
        """Lo mejor de los dos mundos, fusionado con RRF:
        - vectores (significado: "algo parecido a esto"),
        - palabras exactas (FTS5: nombres, numeros, siglas),
        - grafo (quien es quien y relaciones encadenadas).
        Devuelve (recuerdos, hechos del grafo para el contexto)."""
        consulta = consulta.strip()
        if not consulta or k <= 0:
            return [], []
        w = {**self.PESOS, **(pesos or {})}
        t_emb = time.perf_counter()
        # vec: el de la misma pregunta ya calculado (la cache de respuestas lo calcula primero): no se repite
        m = vec[None, :] if vec is not None else await self.emb.vectores([consulta], consulta=True)
        self.ms_embedding = (time.perf_counter() - t_emb) * 1000  # medido aparte de la busqueda
        self.ultimo_vec = (consulta, m[0]) if m is not None and pesos is None else None  # de que pregunta es
        t0 = time.perf_counter()
        puntos: dict[int, float] = {}
        sim_de: dict[int, float] = {}
        hechos: list[str] = []
        with self._lock:  # solo el indice en RAM (lo cambian las escrituras)
            similares = self._similares(m[0], k * 3) if m is not None else []
        for rango, (id_, s) in enumerate(similares):
            if s >= MINIMO:
                puntos[id_] = puntos.get(id_, 0) + w["vectores"] / (RRF_K + rango)
                sim_de[id_] = s
        with self._lock_lectura:
            db = self.db_lectura
            self._fts_preciso = False
            por_palabras = self._palabras(consulta, k * 3, db=db)
            peso = w["palabras_preciso"] if self._fts_preciso else w["palabras"]
            for rango, id_ in enumerate(por_palabras):
                puntos[id_] = puntos.get(id_, 0) + peso / (RRF_K + rango)
            cercanos = sorted(puntos, key=lambda i: -puntos[i])[:3]
            try:
                del_grafo, hechos = self.grafo.consultar(consulta, cercanos, db=db)
            except sqlite3.Error as e:
                print(f"[memoria] grafo no disponible: {e}")
                del_grafo = []
            peso_g = w["grafo"]
            if w.get("grafo_nombrado"):
                with contextlib.suppress(Exception):
                    if self.grafo.en_texto(consulta, parciales=False):
                        peso_g = max(peso_g, w["grafo_nombrado"])
            for rango, id_ in enumerate(del_grafo[: k * 3] if peso_g else []):
                puntos[id_] = puntos.get(id_, 0) + peso_g / (RRF_K + rango)
            if not puntos:
                self._tiempos.append((time.perf_counter() - t0) * 1000)
                return [], hechos
            mejores = sorted(puntos, key=lambda i: -puntos[i])[:k]
            marcas = ",".join("?" * len(mejores))
            filas = {f["id"]: f for f in db.execute(
                f"SELECT id, texto, tipo, origen, fijo, creado, clase, vigente_hasta FROM recuerdos WHERE id IN ({marcas}) "
                "AND coalesce(clase,'')!='oculto'",
                mejores)}
        if pesos is None:  # una prueba de pesos no cuenta como uso; anotar el uso es escribir: va aparte, sin esperar
            ahora_ = time.time()

            def _usados():
                with self._lock:
                    self.db.execute(f"UPDATE recuerdos SET usado=? WHERE id IN ({marcas})", [ahora_, *mejores])
            try:
                asyncio.get_running_loop().run_in_executor(None, _usados)
            except RuntimeError:
                _usados()
        self._tiempos.append((time.perf_counter() - t0) * 1000)
        return [dict(filas[i], similitud=round(sim_de.get(i, 0.0), 3)) for i in mejores if i in filas], hechos

    async def entidades_por_significado(self, consulta: str, k: int = 25) -> list[dict]:
        """Busqueda semantica en el grafo: los recuerdos mas parecidos por significado (vectores) y las entidades que
        mencionan, con la similitud del mejor recuerdo de cada una."""
        m = await self.emb.vectores([consulta.strip()], consulta=True) if consulta.strip() else None
        if m is None:
            return []
        with self._lock:
            sims = [(i, s) for i, s in self._similares(m[0], 60) if s >= MINIMO]
            if not sims:
                return []
            mejor: dict[int, float] = {}
            de_rec = dict(sims)
            marcas = ",".join("?" * len(de_rec))
            for f in self.db.execute(f"SELECT m.recuerdo, m.entidad, e.nombre, e.tipo FROM menciones m JOIN entidades e "
                                     f"ON e.id=m.entidad WHERE m.recuerdo IN ({marcas}) AND e.clave != 'usuario'",
                                     list(de_rec)):
                mejor[f["entidad"]] = max(mejor.get(f["entidad"], 0), de_rec[f["recuerdo"]])
            nombres = {f["id"]: (f["nombre"], f["tipo"]) for f in self.db.execute(
                f"SELECT id, nombre, tipo FROM entidades WHERE id IN ({','.join('?' * len(mejor))})", list(mejor))} \
                if mejor else {}
        return [{"id": e, "nombre": nombres[e][0], "tipo": nombres[e][1], "similitud": round(s, 3)}
                for e, s in sorted(mejor.items(), key=lambda x: -x[1])[:k] if e in nombres]

    async def sugerencias_enlace(self, recuerdo: int, k: int = 3) -> list[dict]:
        """Para la bandeja: las entidades mas probables para un recuerdo suelto (las que nombra y las de los
        recuerdos que mas se le parecen)."""
        with self._lock:
            f = self.db.execute("SELECT texto, vec FROM recuerdos WHERE id=?", (recuerdo,)).fetchone()
        if not f:
            return []
        puntos: dict[int, float] = {e: 1.0 for e in self.grafo.en_texto(f["texto"])}
        m = await self.emb.vectores([f["texto"]])
        if m is not None:
            with self._lock:
                sims = [(i, s) for i, s in self._similares(m[0], 12) if i != recuerdo and s >= MINIMO]
                if sims:
                    de = dict(sims)
                    for x in self.db.execute(f"SELECT recuerdo, entidad FROM menciones WHERE recuerdo IN "
                                             f"({','.join('?' * len(de))})", list(de)):
                        puntos[x[1]] = max(puntos.get(x[1], 0), de[x[0]])
        yo = self.grafo.id_usuario()
        orden = [e for e in sorted(puntos, key=lambda e: -puntos[e]) if e != yo][:k]
        if not orden:
            return []
        with self._lock:
            nombres = {x["id"]: (x["nombre"], x["tipo"]) for x in self.db.execute(
                f"SELECT id, nombre, tipo FROM entidades WHERE id IN ({','.join('?' * len(orden))})", orden)}
        return [{"id": e, "nombre": nombres[e][0], "tipo": nombres[e][1], "puntos": round(puntos[e], 3)}
                for e in orden if e in nombres]

    def _palabras(self, consulta: str, k: int, db=None) -> list[int]:
        db = db or self.db  # la busqueda usa la conexion de solo lectura
        # sin palabras de relleno ("del", "los", "que"...): solo las que distinguen
        palabras = [p for p in "".join(c if c.isalnum() else " " for c in consulta).split()
                    if len(p) > 2 and _plano(p) not in VACIAS]
        if not palabras:
            return []
        if self.fts:
            try:
                originales = list(palabras)
                # sinonimos de la vida diaria: "renta" tambien encuentra "arrendamiento" o "alquiler"
                extra = [x for p in palabras for x in SINONIMOS.get(_plano(p).lower(), ())]
                palabras = list(dict.fromkeys(palabras + extra))
                # las palabras que salen en casi todo ("pago", "año") tapaban la que importa ("renta"): si hay
                # palabras raras, se busca solo con esas
                total = max(1, db.execute("SELECT count(*) FROM recuerdos").fetchone()[0])
                df = {p: db.execute("SELECT count(*) FROM recuerdos_fts WHERE recuerdos_fts MATCH ?",
                                         (f'"{p}"',)).fetchone()[0] for p in palabras}
                # rara = sale en pocos recuerdos comparada con la mas rara de la pregunta ("renta" 1 vs "pago" 10)
                con_df = [df[p] for p in palabras if df[p]]
                tope = max(2, 3 * min(con_df)) if con_df else 0
                raras = [p for p in palabras if 0 < df[p] <= min(tope, max(4, total * 0.06))]
                self._fts_preciso = False
                if raras and len(raras) < len([p for p in palabras if df[p]]):
                    palabras = raras + [p for p in palabras if p in extra and p not in raras]
                    self._fts_preciso = True  # lo que sale aqui nombra justo lo que se pregunta: pesa el doble
                q = " OR ".join(f'"{p}"' for p in palabras)
                ids = [f[0] for f in db.execute(
                    "SELECT rowid FROM recuerdos_fts WHERE recuerdos_fts MATCH ? ORDER BY rank LIMIT ?", (q, k))]
                # "la memoria ya lo dice": el primero trae TODAS las palabras de la pregunta que existen en la memoria
                # (no los sinonimos). Con eso no hace falta mandar al agente a buscar en el correo.
                propias = [p for p in palabras if p not in extra and df.get(p)]
                self.completo_top = None
                # todas las palabras de la pregunta tienen que existir en la memoria: "capital de Australia" no la
                # completa un recuerdo de "Capital Springfield" (Australia no sale en ninguno)
                # (las de pregunta como "donde" o "cual" no cuentan: no estan en los recuerdos)
                faltan = [p for p in originales if not df.get(p) and _plano(p).lower() not in PREGUNTONAS]
                if ids and propias and not faltan:
                    t = _plano(db.execute("SELECT texto FROM recuerdos WHERE id=?", (ids[0],)).fetchone()[0])
                    if all(re.search(rf"\b{re.escape(_plano(p))}\b", t) for p in propias):
                        self.completo_top = ids[0]
                return ids
            except sqlite3.OperationalError:
                pass
        cond = " OR ".join("texto LIKE ?" for _ in palabras)
        return [f[0] for f in db.execute(
            f"SELECT id FROM recuerdos WHERE {cond} ORDER BY usado DESC LIMIT ?", [f"%{p}%" for p in palabras] + [k])]

    async def olvidar(self, consulta: str) -> list[str]:
        candidatos = await self.buscar(consulta, k=3)
        if not candidatos:
            return []
        fuertes = [c for c in candidatos if c["similitud"] >= 0.6] or candidatos[:1]
        for c in fuertes:
            self.borrar(c["id"])
        return [c["texto"] for c in fuertes]

    def borrar(self, id_: int, motivo: str = "") -> bool:
        with self._lock:
            cur = self.db.execute("DELETE FROM recuerdos WHERE id=?", (id_,))
            self._indice_quitar(id_)
            if cur.rowcount and motivo:
                self._motivo(id_, "borrado", motivo)
            return cur.rowcount > 0

    def retirar(self, id_: int, motivo: str = "") -> bool:
        """En vez de borrar: el recuerdo queda guardado pero marcado como ya no vigente (sale como historia y se puede
        volver atras). Asi ninguna limpieza automatica pierde un recuerdo."""
        with self._lock:
            n = self.db.execute("UPDATE recuerdos SET vigente_hasta=? WHERE id=? AND vigente_hasta IS NULL",
                                (time.time(), id_)).rowcount
            if n:
                self.db.execute("INSERT INTO bitacora (ts, accion, recuerdo, origen, motivo) VALUES (?,?,?,?,?)",
                                (time.time(), "retirado", id_, "limpieza", (motivo or "ya no vigente")[:200]))
            return n > 0

    def ocultar(self, id_: int, motivo: str = "") -> bool:
        """Para lo que ya esta entero en otro recuerdo (un repetido, una union, una division) o lo que una limpieza
        automatica quita: NO se borra (tu regla: nunca se borran originales). Queda guardado, se puede volver atras
        (mostrar), pero sale de las busquedas para no repetir datos. Borrar de verdad solo lo haces tu a mano."""
        with self._lock:
            return self._ocultar_sin_lock(id_, motivo)

    def _ocultar_sin_lock(self, id_: int, motivo: str = "") -> bool:
        n = self.db.execute("UPDATE recuerdos SET clase='oculto', vigente_hasta=coalesce(vigente_hasta, ?) "
                            "WHERE id=? AND coalesce(clase,'')!='oculto'", (time.time(), id_)).rowcount
        if n:
            self._indice_quitar(id_)
            self.db.execute("INSERT INTO bitacora (ts, accion, recuerdo, origen, motivo) VALUES (?,?,?,?,?)",
                            (time.time(), "oculto", id_, "limpieza", (motivo or "repetido")[:200]))
        return n > 0

    def mostrar(self, id_: int) -> bool:
        """Deshace ocultar: vuelve a las busquedas como estaba."""
        with self._lock:
            n = self.db.execute("UPDATE recuerdos SET clase=NULL, vigente_hasta=NULL WHERE id=? AND clase='oculto'",
                                (id_,)).rowcount
        if n:
            self._cargar_indice()
        return n > 0

    REEMPLAZA = "ya no vigente: lo reemplaza el recuerdo "

    def _reemplazado(self, id_: int, por: int):
        self.db.execute("INSERT INTO bitacora (ts, accion, recuerdo, origen, motivo) VALUES (?,?,?,?,?)",
                        (time.time(), "retirado", id_, "limpieza", f"{self.REEMPLAZA}{por}"))

    def _vuelve(self, id_: int):
        """El usuario repite algo que estaba como ya no vigente: vuelve a ser lo actual. Solo si lo dice el; un correo viejo
        que lo repite no lo revive."""
        if self.db.execute("UPDATE recuerdos SET vigente_hasta=NULL, vigente_desde=?, confianza='confirmado' "
                           "WHERE id=? AND vigente_hasta IS NOT NULL", (time.time(), id_)).rowcount:
            self.db.execute("INSERT INTO bitacora (ts, accion, recuerdo, origen, motivo) VALUES (?,?,?,?,?)",
                            (time.time(), "vigente", id_, "usuario", "lo volviste a decir"))
            # y lo que lo habia reemplazado deja de ser lo actual: si no, quedaban dos trabajos o dos direcciones
            actual, vistos = id_, {id_}
            while (f := self.db.execute("SELECT motivo FROM bitacora WHERE recuerdo=? AND motivo LIKE ? ORDER BY id DESC LIMIT 1",
                                        (actual, self.REEMPLAZA + "%")).fetchone()):
                actual = int(f["motivo"][len(self.REEMPLAZA):])
                if actual in vistos:
                    break
                vistos.add(actual)
                if self.db.execute("UPDATE recuerdos SET vigente_hasta=? WHERE id=? AND vigente_hasta IS NULL",
                                   (time.time(), actual)).rowcount:
                    self._reemplazado(actual, id_)

    def restaurar_desde_respaldo(self, zip_ruta: Path, ids: list[int], motivo: str, como_estaban: bool = False) -> dict:
        """Vuelve a poner recuerdos que se borraron (por id), copiados tal cual del respaldo .zip. Por defecto quedan
        como ya no vigentes (no compiten con lo actual); con como_estaban=True vuelven igual que antes (un borrado
        automatico que nadie aprobo se deshace del todo). Los que ya existen no se tocan."""
        rep = {"restaurados": 0, "ya_estaban": 0, "no_en_respaldo": 0}
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(zip_ruta) as z:
                z.extract("memoria.db", tmp)
            vieja = sqlite3.connect(Path(tmp) / "memoria.db")
            vieja.row_factory = sqlite3.Row
            try:
                with self._lock:
                    cols_vivas = {f[1] for f in self.db.execute("PRAGMA table_info(recuerdos)")}
                    for i in ids:
                        if self.db.execute("SELECT 1 FROM recuerdos WHERE id=?", (int(i),)).fetchone():
                            rep["ya_estaban"] += 1
                            continue
                        f = vieja.execute("SELECT * FROM recuerdos WHERE id=?", (int(i),)).fetchone()
                        if not f:
                            rep["no_en_respaldo"] += 1
                            continue
                        fila = {k: f[k] for k in f.keys() if k in cols_vivas}
                        if not como_estaban:
                            fila["vigente_hasta"] = fila.get("vigente_hasta") or time.time()
                        if "enlazado" in fila:
                            fila["enlazado"] = 0  # sus relaciones se borraron con el: el grafo lo vuelve a leer
                        self.db.execute(f"INSERT INTO recuerdos ({','.join(fila)}) VALUES ({','.join('?' * len(fila))})",
                                        list(fila.values()))
                        if fila.get("vec"):
                            self._indice_agregar(int(i), fila["vec"])
                        self.db.execute("INSERT INTO bitacora (ts, accion, recuerdo, origen, motivo) VALUES (?,?,?,?,?)",
                                        (time.time(), "restaurado", int(i), "respaldo", motivo[:200]))
                        rep["restaurados"] += 1
            finally:
                vieja.close()
        return rep

    def _motivo(self, id_: int, accion: str, motivo: str):
        self.db.execute("UPDATE bitacora SET motivo=? WHERE id=(SELECT max(id) FROM bitacora WHERE recuerdo=? "
                        "AND accion=?)", (motivo[:200], id_, accion))

    def bitacora(self, desde: float = 0, limite: int = 300) -> dict:
        """Lo que cambio en la memoria desde 'desde': cuantos creados, actualizados y borrados, y el detalle."""
        with self._lock:
            filas = [dict(f) for f in self.db.execute(
                "SELECT id, ts, accion, recuerdo, antes, despues, origen, motivo FROM bitacora WHERE ts > ? "
                "ORDER BY id DESC LIMIT ?", (float(desde), int(limite)))]
            cuenta = {a: n for a, n in self.db.execute(
                "SELECT accion, count(*) FROM bitacora WHERE ts > ? GROUP BY accion", (float(desde),))}
        return {"creados": cuenta.get("creado", 0), "actualizados": cuenta.get("actualizado", 0),
                "borrados": cuenta.get("borrado", 0), "cambios": filas, "hasta": time.time()}

    def fijar(self, id_: int, fijo: bool) -> bool:
        with self._lock:
            return self.db.execute("UPDATE recuerdos SET fijo=? WHERE id=?", (int(fijo), id_)).rowcount > 0

    async def editar(self, id_: int, texto: str, origen: str = "usuario", motivo: str = "",
                     confianza: str | None = None, fuente: str | None = None) -> bool:
        """fuente: con que corrigio un modelo este recuerdo; si la correccion trae algo que no esta ahi, no se aplica."""
        from . import reglas, verdad
        if origen != "usuario":
            # los pagos fijos los escribe el codigo con los movimientos del banco (dia y monto reales): un modelo que
            # "mejora la redaccion" les cambiaba el formato. Solo los cambian tu (en la app) o el banco (se reemplazan)
            with self._lock:
                fila = self.db.execute("SELECT ref FROM recuerdos WHERE id=?", (id_,)).fetchone()
            if fila and (fila["ref"] or "").startswith("movimientos del banco"):
                print(f"[memoria] no se reescribe el pago fijo {id_} (viene del banco)")
                return False
        if (b := getattr(self, "boveda", None)) is not None:
            # quien edita (tu en la app, un modelo) puede escribir el numero real: vuelve a quedar el marcador
            with contextlib.suppress(Exception):
                texto = b.tapar(texto)
                fuente = b.tapar(fuente) if fuente else fuente
        if fuente is not None and (raro := _marcadores_ajenos(texto, fuente)):
            self.a_cuarentena(texto, origen, f"correccion del recuerdo {id_} con un dato protegido que no es de la "
                              f"fuente ({raro})")
            return False
        if fuente is not None:
            raros = verdad.sin_respaldo(reglas.sin_etiqueta(texto), fuente)
            if raros:
                self.a_cuarentena(texto, origen, f"correccion del recuerdo {id_} con algo que no esta en la fuente "
                                  "(posible invento): " + ", ".join(raros[:6]))
                return False
        revisado, conf, por_que = reglas.revisar(texto, origen)
        if revisado is None:  # la correccion rompe una regla: no se aplica, queda en cuarentena
            self.a_cuarentena(texto, origen, por_que + f" (al corregir el recuerdo {id_})")
            return False
        texto = revisado
        confianza = confianza or (reglas.CONFIRMADO if origen == "usuario" else conf)
        m = await self.emb.vectores([texto])
        vec8 = cuantizar(m[0]) if m is not None else None
        with self._lock:
            ok = self.db.execute(
                "UPDATE recuerdos SET texto=?, vec=?, modelo_vec=?, origen=?, usado=?, peso=peso+1, confianza=? "
                "WHERE id=?", (texto, vec8, self.emb.nombre if vec8 else None, origen, time.time(), confianza,
                               id_)).rowcount > 0
            if ok:
                self._indice_quitar(id_)
                if vec8:
                    self._indice_agregar(id_, vec8)
                if motivo:
                    self._motivo(id_, "actualizado", motivo)
            return ok

    async def restaurar_lo_del_usuario(self) -> int:
        """Si una revision automatica cambio un dato despues de que el usuario lo confirmo o lo corrigio, vuelve a
        quedar como lo dejo el usuario (lo suyo manda)."""
        with self._lock:
            filas = [dict(f) for f in self.db.execute(
                "SELECT b.recuerdo, b.id, b.despues FROM bitacora b WHERE b.motivo LIKE '%por el usuario%' "
                "AND b.despues IS NOT NULL AND b.id = (SELECT max(id) FROM bitacora c WHERE c.recuerdo=b.recuerdo "
                "AND c.motivo LIKE '%por el usuario%')")]
        n = 0
        for f in filas:
            with self._lock:
                despues = self.db.execute(
                    "SELECT count(*) FROM bitacora WHERE recuerdo=? AND id>? AND motivo LIKE 'auditoria%'",
                    (f["recuerdo"], f["id"])).fetchone()[0]
                actual = self.db.execute("SELECT texto FROM recuerdos WHERE id=?", (f["recuerdo"],)).fetchone()
            if despues and actual and actual[0] != f["despues"] and await self.editar(
                    f["recuerdo"], f["despues"], "usuario", "vuelve a como lo dejo el usuario (una revision automatica "
                    "lo habia cambiado)", "confirmado"):
                n += 1
        return n

    def _clasificar_pendientes(self) -> int:
        """Pone la clase a los recuerdos que no la tienen (solo clasifica: no borra ni cambia textos)."""
        from . import reglas
        with self._lock:
            filas = self.db.execute("SELECT id, texto, creado FROM recuerdos WHERE clase IS NULL").fetchall()
            for f in filas:
                self.db.execute("UPDATE recuerdos SET clase=?, vigente_desde=coalesce(vigente_desde, ?) WHERE id=?",
                                (reglas.clase_de(f["texto"]), f["creado"], f["id"]))
        return len(filas)

    def a_cuarentena(self, texto: str, origen: str, motivo: str, fuente: str | None = None, ref: str | None = None):
        """Lo que tus reglas no dejaron guardar: se anota con el motivo y la fuente (se puede revisar y rescatar)."""
        import logging
        if (b := getattr(self, "boveda", None)) is not None:
            texto, motivo = b.tapar(texto or ""), b.tapar(motivo or "")
            fuente = b.tapar(fuente) if fuente else fuente
        with self._lock:
            self.db.execute("INSERT INTO cuarentena (ts, texto, origen, motivo, fuente, ref) VALUES (?,?,?,?,?,?)",
                            (time.time(), (texto or "")[:2000], origen, motivo, (fuente or "")[:8000] or None, ref))
        logging.getLogger("cerebro").info("[reglas] no se guardo (%s): %s", motivo, (texto or "")[:120])

    def reevaluar_cuarentena(self, limite: int = 500) -> list[dict]:
        """Lo de la cuarentena que, con las reglas de HOY, si se guardaria (solo las entradas que guardaron su fuente).
        No guarda ni borra nada: es la lista para que el usuario decida."""
        from . import reglas, verdad
        with self._lock:
            filas = [dict(f) for f in self.db.execute(
                "SELECT id, texto, origen, motivo, fuente, ref FROM cuarentena WHERE fuente IS NOT NULL "
                "ORDER BY ts DESC LIMIT ?", (limite,))]
        pasan = []
        for f in filas:
            if verdad.sin_respaldo(reglas.sin_etiqueta(f["texto"]), f["fuente"]):
                continue
            if reglas.revisar(f["texto"], f["origen"] or "auto")[0] is None:
                continue
            pasan.append({k: f[k] for k in ("id", "texto", "origen", "motivo", "ref")})
        return pasan

    async def rescatar_cuarentena(self, ids: list[int]) -> int:
        """Guarda (con las reglas de hoy y su fuente) las entradas elegidas por el usuario y las saca de la cuarentena."""
        n = 0
        for id_ in ids:
            with self._lock:
                f = self.db.execute("SELECT texto, origen, fuente, ref FROM cuarentena WHERE id=? AND fuente IS NOT NULL",
                                    (int(id_),)).fetchone()
            if not f:
                continue
            if await self.agregar(f["texto"], f["origen"] or "auto", fuente=f["fuente"], ref=f["ref"]) is not None:
                n += 1
            with self._lock:  # guardado o repetido: ya no esta en cuarentena (si lo rechazo de nuevo, quedo otra fila)
                self.db.execute("DELETE FROM cuarentena WHERE id=?", (int(id_),))
        return n

    def cuarentena(self, limite: int = 100) -> list[dict]:
        with self._lock:
            return [dict(f) for f in self.db.execute(
                "SELECT id, ts, texto, origen, motivo FROM cuarentena ORDER BY ts DESC LIMIT ?", (limite,))]

    def por_confirmar(self, todos: bool = False, limite: int = 200) -> list[dict]:
        """Lo que el sistema no pudo confirmar (de grupos, deducido, marcado por la auditoria), para que tu decidas.
        Sin 'todos', solo los que aun no revisaste; con 'todos', tambien los que dejaste por confirmar."""
        from . import reglas
        with self._lock:
            filas = [dict(f) for f in self.db.execute(
                "SELECT id, creado, usado, texto, tipo, origen, revisado, ref, cita FROM recuerdos WHERE confianza=? "
                + ("" if todos else "AND revisado IS NULL ") + "ORDER BY creado DESC LIMIT ?",
                (reglas.POR_CONFIRMAR, int(limite)))]
            for f in filas:
                m = self.db.execute("SELECT motivo FROM bitacora WHERE recuerdo=? AND motivo IS NOT NULL "
                                    "ORDER BY id DESC LIMIT 1", (f["id"],)).fetchone()
                f["motivo"] = m[0] if m else ""
                f["de"] = reglas.etiqueta(f["origen"], reglas.POR_CONFIRMAR, f["texto"]).split("· ", 1)[-1].rstrip("]")
        return filas

    def pedir_aclaracion(self, id_: int, pregunta: str) -> bool:
        """El sistema no sabe algo de este recuerdo (de quien habla): queda en Por confirmar con la pregunta."""
        from . import reglas
        with self._lock:
            ok = self.db.execute("UPDATE recuerdos SET confianza=?, revisado=NULL WHERE id=? AND origen != 'usuario'",
                                 (reglas.POR_CONFIRMAR, id_)).rowcount > 0
            if ok:
                self.db.execute("INSERT INTO bitacora (ts, accion, recuerdo, origen, motivo) VALUES (?,?,?,?,?)",
                                (time.time(), "duda", id_, "auto", pregunta[:200]))
        return ok

    def limpiar_etiquetas(self) -> int:
        """Recuerdos que quedaron con la etiqueta del sistema pegada al texto ("[POR CONFIRMAR · ...] ...", que un
        modelo copio al corregirlos): se les quita. El texto cambia, asi que se vuelven a enlazar al grafo."""
        from . import reglas
        n = 0
        with self._lock:
            filas = [tuple(f) for f in self.db.execute(
                "SELECT id, texto FROM recuerdos WHERE texto LIKE '[%' OR texto LIKE '([%'")]
            for id_, texto in filas:
                limpio = reglas.sin_etiqueta(texto)
                if limpio != texto and len(limpio) >= 12:
                    self.db.execute("UPDATE recuerdos SET texto=? WHERE id=?", (limpio, id_))
                    self._motivo(id_, "actualizado", "se quito la etiqueta del sistema que quedo pegada al texto")
                    n += 1
        return n

    def mantener(self, id_: int) -> bool:
        """Lo revisaste y decides dejarlo por confirmar: sigue marcado como dudoso, pero ya no te lo vuelve a pedir."""
        with self._lock:
            return self.db.execute("UPDATE recuerdos SET revisado=? WHERE id=? AND confianza='por_confirmar'",
                                   (time.time(), id_)).rowcount > 0

    def confirmar(self, id_: int) -> bool:
        """Tu dices que es cierto: pasa a confirmado y dicho por ti."""
        with self._lock:
            ok = self.db.execute("UPDATE recuerdos SET confianza='confirmado', origen='usuario', revisado=NULL "
                                 "WHERE id=?", (id_,)).rowcount > 0
            if ok:
                self.db.execute("INSERT INTO bitacora (ts, accion, recuerdo, despues, origen, motivo) "
                                "SELECT ?, 'actualizado', id, texto, 'usuario', 'confirmado por el usuario' "
                                "FROM recuerdos WHERE id=?", (time.time(), id_))
            return ok

    def descartar_cuarentena(self, id_: int) -> bool:
        with self._lock:
            return self.db.execute("DELETE FROM cuarentena WHERE id=?", (id_,)).rowcount > 0

    def confianza_de(self, ids: list[int]) -> dict[int, tuple[str, str]]:
        if not ids:
            return {}
        with self._lock:
            return {f[0]: (f[1], f[2]) for f in self.db.execute(
                f"SELECT id, origen, confianza FROM recuerdos WHERE id IN ({','.join('?' * len(ids))})", ids)}

    def salud(self) -> dict:
        """Cuanto de tu memoria esta confirmado, por confirmar, corregido y en cuarentena."""
        with self._lock:
            conf = {f[0]: f[1] for f in self.db.execute("SELECT confianza, count(*) FROM recuerdos GROUP BY confianza")}
            corr = self.db.execute("SELECT count(*) FROM bitacora WHERE accion='actualizado'").fetchone()[0] \
                if self.db.execute("SELECT name FROM sqlite_master WHERE name='bitacora'").fetchone() else 0
            cua = self.db.execute("SELECT count(*) FROM cuarentena").fetchone()[0]
            pend = self.db.execute("SELECT count(*) FROM recuerdos WHERE confianza='por_confirmar' "
                                   "AND revisado IS NULL").fetchone()[0]
        return {"confirmados": conf.get("confirmado", 0), "por_confirmar": conf.get("por_confirmar", 0),
                "pendientes": pend, "corregidos": corr, "en_cuarentena": cua}

    def fijos(self, maximo: int = 20) -> list[str]:
        """Tus datos fijados (nombre, familia, trabajo): van siempre en el mensaje fijo del modelo."""
        with self._lock:
            return [f[0] for f in self.db.execute(
                "SELECT texto FROM recuerdos WHERE fijo=1 AND coalesce(clase,'')!='oculto' ORDER BY creado LIMIT ?", (maximo,))]

    def listar(self, limite: int = 200, desde: int = 0, tipo: str | None = None) -> list[dict]:
        sql = ("SELECT id, creado, usado, texto, tipo, origen, peso, fijo, confianza, ref, cita, clase, vigente_hasta "
               "FROM recuerdos WHERE coalesce(clase,'')!='oculto'")
        args: list = []
        if tipo:
            sql += " AND tipo=?"
            args.append(tipo)
        sql += " ORDER BY fijo DESC, usado DESC LIMIT ? OFFSET ?"
        with self._lock:
            return [dict(f) for f in self.db.execute(sql, [*args, limite, desde])]

    async def revectorizar(self, solo_pendientes: bool = False) -> int:
        with self._lock:
            sql = "SELECT id, texto FROM recuerdos"
            args: tuple = ()
            if solo_pendientes:
                sql += " WHERE vec IS NULL OR modelo_vec IS NOT ?"
                args = (self.emb.nombre,)
            filas = self.db.execute(sql, args).fetchall()
        n = 0
        for i in range(0, len(filas), 16):  # lotes chicos: entre lote y lote las preguntas no esperan
            lote = filas[i:i + 16]
            m = await self.emb.vectores([f["texto"] for f in lote])
            if m is None:
                break
            with self._lock:
                for f, v in zip(lote, m):
                    self.db.execute("UPDATE recuerdos SET vec=?, modelo_vec=? WHERE id=?",
                                    (cuantizar(v), self.emb.nombre, f["id"]))
                    n += 1
        self._cargar_indice()
        return n

    def fusionar_duplicados(self) -> int:
        """Junta recuerdos repetidos (mismo texto salvo acentos, o casi iguales por significado) cuando uno
        contiene todos los detalles del otro. Se queda el mas completo; si alguno estaba fijado, queda fijado."""
        with self._lock:
            filas = {f["id"]: f for f in self.db.execute("SELECT id, texto, fijo, peso FROM recuerdos")}
            if self._mat.size and self._matf is None:
                self._matf = self._mat.astype(np.float32) / 127.0
            borrados: set[int] = set()
            pares = []
            planos: dict[str, int] = {}
            for i, f in filas.items():
                k = _plano(" ".join(f["texto"].split()))
                if k in planos:
                    pares.append((planos[k], i))
                else:
                    planos[k] = i
            if self._mat.size:
                sims = self._matf @ self._matf.T
                if hasattr(self.emb, "escala"):
                    sims = self.emb.escala(sims)
                a, b = np.where(np.triu(sims, 1) >= DUPLICADO)
                pares += [(int(self._ids[x]), int(self._ids[y])) for x, y in zip(a, b)]
            for x, y in pares:
                if x in borrados or y in borrados or x not in filas or y not in filas:
                    continue
                kx, ky = _clave(filas[x]["texto"]), _clave(filas[y]["texto"])
                if ky <= kx:
                    queda, va = x, y
                elif kx <= ky:
                    queda, va = y, x
                else:
                    continue  # cada uno tiene un detalle distinto: se guardan los dos
                self.db.execute("UPDATE recuerdos SET peso=peso+?, fijo=max(fijo, ?) WHERE id=?",
                                (filas[va]["peso"] or 1, filas[va]["fijo"], queda))
                self._ocultar_sin_lock(va, f"repetido: todo esta en el recuerdo {queda}")
                borrados.add(va)
            return len(borrados)

    def _contradicciones_abiertas(self) -> int:
        try:
            with self._lock:
                return self.db.execute("SELECT count(*) FROM contradicciones WHERE estado='abierta'").fetchone()[0]
        except Exception:  # noqa: BLE001
            return 0  # todavia no se busco ninguna

    async def preparar(self):
        """Al arrancar: si cambio el modelo de embeddings, recalcula vectores."""
        with self._lock:
            pendientes = self.db.execute(
                "SELECT count(*) FROM recuerdos WHERE modelo_vec IS NOT ? ", (self.emb.nombre,)).fetchone()[0]
        if pendientes and self.emb.activo:
            await self.revectorizar(solo_pendientes=True)
        self.fusionar_duplicados()

    # ------------------------------------------------------------ conversaciones
    def guardar_foto(self, jpeg: bytes) -> str | None:
        try:
            from PIL import Image

            img = Image.open(io.BytesIO(jpeg))
            img = img.convert("RGB")
            img.thumbnail((self.lado_foto, self.lado_foto))
            nombre = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".webp"
            img.save(self.fotos / nombre, "WEBP", quality=70, method=4)
            return nombre
        except Exception as e:
            print(f"[memoria] no pude guardar la foto: {e}")
            return None

    def guardar_intercambio(self, pregunta: str, respuesta: str, origen: str, proveedor: str,
                            foto: str | None = None, ms: int | None = None) -> int:
        if origen == "examen" or PRUEBA.get():
            return 0  # las preguntas del examen nocturno (o de prueba) no son tuyas: no van a tu historial
        if (b := getattr(self, "boveda", None)) is not None:
            pregunta, respuesta = b.tapar(pregunta), b.tapar(respuesta)
        with self._lock:
            rid = self.db.execute(
                "INSERT INTO conversaciones (ts, origen, proveedor, pregunta, respuesta, foto, ms) VALUES (?,?,?,?,?,?,?)",
                (time.time(), origen, proveedor, pregunta, respuesta, foto, ms)).lastrowid
        # le dijiste un dato secreto ("el SSN de mi hijo es ..."): se le pone nombre y dueno YA, no esta noche
        if b is not None and "‹B" in (pregunta or ""):
            import threading
            threading.Thread(target=_titular_en_silencio, args=(b,), daemon=True).start()
        return rid

    def recientes(self, minutos: float, maximo: int = 8) -> list[dict]:
        """Ultimos intercambios para dar contexto. La ventana avanza a saltos (de 4 en 4)
        y no de uno en uno: asi el inicio de la conversacion queda igual varias preguntas
        seguidas y el modelo reutiliza su cache en vez de releerlo todo (respuesta mas rapida)."""
        with self._lock:
            filas = self.db.execute(
                "SELECT id, pregunta, respuesta FROM conversaciones WHERE ts>=? ORDER BY id DESC LIMIT ?",
                (time.time() - minutos * 60, maximo)).fetchall()
        if not filas:
            return []
        salto = max(1, maximo // 2)
        ancla = ((filas[0]["id"] - salto) // salto) * salto + 1
        return [{"pregunta": f["pregunta"], "respuesta": f["respuesta"]}
                for f in reversed(filas) if f["id"] >= ancla]

    def historial(self, limite: int = 50, antes: float | None = None) -> list[dict]:
        with self._lock:
            return [dict(f) for f in self.db.execute(
                "SELECT id, ts, origen, proveedor, pregunta, respuesta, foto, ms FROM conversaciones "
                "WHERE ts < ? ORDER BY ts DESC LIMIT ?", (antes or time.time() + 1, limite))]

    def conversaciones_desde(self, desde: float) -> list[dict]:
        """Lo hablado desde una fecha, la mas vieja primero (para revisar como fue la comunicacion)."""
        with self._lock:
            return [dict(f) for f in self.db.execute(
                "SELECT id, ts, origen, proveedor, pregunta, respuesta, ms FROM conversaciones "
                "WHERE ts >= ? ORDER BY ts", (desde,))]

    def estadisticas(self) -> dict:
        with self._lock:
            r = self.db.execute("SELECT count(*), coalesce(sum(fijo),0), min(creado) FROM recuerdos").fetchone()
            tipos = {f[0]: f[1] for f in self.db.execute("SELECT tipo, count(*) FROM recuerdos GROUP BY tipo")}
            c = self.db.execute("SELECT count(*), min(ts) FROM conversaciones").fetchone()
            a = self.db.execute("SELECT count(*), coalesce(sum(n),0), coalesce(sum(length(datos)),0), min(dia) "
                                "FROM archivo").fetchone()
            from . import reglas as _reglas
            por_confirmar = self.db.execute("SELECT count(*) FROM recuerdos WHERE confianza=? AND revisado IS NULL",
                                            (_reglas.POR_CONFIRMAR,)).fetchone()[0]
            sin_vector = self.db.execute("SELECT count(*) FROM recuerdos WHERE vec IS NULL OR modelo_vec IS NOT ?",
                                         (self.emb.nombre,)).fetchone()[0]

        def peso(patron, carpeta=self.carpeta):
            return sum(p.stat().st_size for p in carpeta.glob(patron) if p.is_file())

        base = peso("memoria.db")
        wal = peso("memoria.db-*")
        fotos = peso("*", self.fotos)
        n_fotos = sum(1 for p in self.fotos.glob("*") if p.is_file())
        respaldos = peso("*", self.carpeta / "respaldos") if (self.carpeta / "respaldos").is_dir() else 0
        desde = min([x for x in (r[2], c[1]) if x] or [None]) if (r[2] or c[1]) else None
        if a[3]:
            d = datetime.strptime(a[3], "%Y-%m-%d").timestamp()
            desde = min(desde, d) if desde else d
        tiempos = list(self._tiempos)
        return {
            "recuerdos": r[0], "fijos": r[1], "por_tipo": tipos, "sin_vector": sin_vector,
            "por_confirmar": por_confirmar,  # lo que espera tu revision (sale como numerito en la app)
            "contradicciones": self._contradicciones_abiertas(),
            "embeddings_error": getattr(self.emb, "ultimo_error", None) if sin_vector else None,
            "conversaciones": c[0], "dias_archivados": a[0], "conversaciones_archivadas": a[1],
            "fotos": n_fotos,
            "bytes": {"base": base, "wal": wal, "fotos": fotos, "respaldos": respaldos,
                      "archivo": a[2], "total": base + wal + fotos},
            "indice_ram_kb": round((self._mat.nbytes + (self._matf.nbytes if self._matf is not None else 0)) / 1024, 1),
            "ms_busqueda": round(sum(tiempos) / len(tiempos), 2) if tiempos else None,
            "desde": desde,
            "embeddings": self.emb.nombre,
            "grafo": self.grafo.estadisticas(),
            # compatibilidad con la app vieja
            "mb_base": round((base + wal) / 1e6, 2), "mb_fotos": round(fotos / 1e6, 2),
        }

    # ------------------------------------------------------------ archivo comprimido
    def archivar_dia(self, dia: str, convs: list[dict]):
        """Guarda el texto completo de un dia de conversaciones, comprimido (~4x mas chico)."""
        datos = zlib.compress(json.dumps(convs, ensure_ascii=False, separators=(",", ":")).encode(), 9)
        with self._lock:
            self.db.execute("INSERT INTO archivo (dia, n, datos) VALUES (?,?,?)", (dia, len(convs), datos))

    def archivo_dia(self, dia: str) -> list[dict]:
        with self._lock:
            filas = self.db.execute("SELECT datos FROM archivo WHERE dia=? ORDER BY id", (dia,)).fetchall()
        salida: list[dict] = []
        for f in filas:
            salida += json.loads(zlib.decompress(f["datos"]))
        return salida

    def dias_archivados(self) -> list[dict]:
        with self._lock:
            return [dict(f) for f in self.db.execute(
                "SELECT dia, sum(n) AS n FROM archivo GROUP BY dia ORDER BY dia DESC")]

    # ------------------------------------------------------------ mapa (grafo)
    def mapa_semantico(self, maximo: int = 300, vecinos: int = 3, umbral: float = 0.5) -> dict:
        """Mapa de tus recuerdos: cada punto es un recuerdo, las lineas unen los que hablan
        de lo mismo (por significado). La posicion se calcula aqui (rapido, con numpy)."""
        with self._lock:
            firma = (maximo, *self.db.execute(
                "SELECT count(*), coalesce(max(id),0), coalesce(sum(length(texto)),0) FROM recuerdos").fetchone())
        guardado = getattr(self, "_grafo_cache", None)
        if guardado and guardado[0] == firma:
            return guardado[1]
        resultado = self._grafo(maximo, vecinos, umbral)
        self._grafo_cache = (firma, resultado)
        return resultado

    def _filas_con_vector(self, maximo: int):
        with self._lock:
            filas = self.db.execute(
                "SELECT id, texto, tipo, peso, fijo, creado, vec FROM recuerdos "
                "WHERE vec IS NOT NULL AND modelo_vec = ? ORDER BY fijo DESC, peso DESC, usado DESC LIMIT ?",
                (self.emb.nombre, int(maximo))).fetchall()
        if not filas:
            return filas, None
        V = np.stack([np.frombuffer(f["vec"], dtype=np.int8) for f in filas]).astype(np.float32) / 127.0
        return filas, V

    @staticmethod
    def _vecinos_y_grupos(V: np.ndarray, filas, vecinos: int, umbral: float):
        n = len(V)
        S = V @ V.T
        np.fill_diagonal(S, -1)
        aristas: dict[tuple[int, int], float] = {}
        if n > 1:
            k = min(vecinos, n - 1)
            cerca = np.argpartition(-S, k - 1, axis=1)[:, :k]
            for i in range(n):
                for j in cerca[i]:
                    s = float(S[i, j])
                    if s >= umbral:
                        aristas[(min(i, int(j)), max(i, int(j)))] = s
        padre = list(range(n))  # grupos: union-find sobre las uniones fuertes

        def raiz(x):
            while padre[x] != x:
                padre[x] = padre[padre[x]]
                x = padre[x]
            return x

        for (a, b), s in aristas.items():
            if s >= umbral + 0.1:
                padre[raiz(a)] = raiz(b)
        miembros: dict[int, list[int]] = {}
        for i in range(n):
            miembros.setdefault(raiz(i), []).append(i)
        grupo = [0] * n
        grupos = []
        for g, idx in enumerate(sorted(miembros.values(), key=len, reverse=True)):
            for i in idx:
                grupo[i] = g
            central = max(idx, key=lambda i: (filas[i]["peso"], filas[i]["fijo"]))
            grupos.append({"id": g, "tamano": len(idx), "nombre": filas[central]["texto"][:48]})
        return aristas, grupo, grupos

    @staticmethod
    def _nodo(f, i, grupo, x, y) -> dict:
        return {"id": f["id"], "texto": f["texto"], "tipo": f["tipo"], "peso": f["peso"], "fijo": f["fijo"],
                "creado": f["creado"], "grupo": grupo[i], "x": round(float(x), 4), "y": round(float(y), 4)}

    def _grafo(self, maximo: int, vecinos: int, umbral: float) -> dict:
        filas, V = self._filas_con_vector(maximo)
        if V is None:
            return {"nodos": [], "aristas": [], "grupos": []}
        aristas, grupo, grupos = self._vecinos_y_grupos(V, filas, vecinos, umbral)
        pos = self._acomodar(V, aristas)
        return {"nodos": [self._nodo(f, i, grupo, *pos[i]) for i, f in enumerate(filas)],
                "aristas": [{"a": a, "b": b, "s": round(s, 3)} for (a, b), s in aristas.items()],
                "grupos": grupos}

    async def vectores(self, maximo: int = 400, consulta: str = "", vecinos: int = 3,
                       umbral: float = 0.5) -> dict:
        """Proyeccion real de los vectores a 2D (PCA, sin fuerzas): la distancia en la
        pantalla refleja la del significado. Si mandas una consulta, se ubica en el mismo
        plano y se marcan sus recuerdos mas cercanos (lo mismo que hace la busqueda)."""
        q = None
        if consulta.strip():
            m = await self.emb.vectores([consulta.strip()], consulta=True)
            q = m[0].astype(np.float32) if m is not None else None
        filas, V = await asyncio.to_thread(self._filas_con_vector, maximo)
        if V is None:
            return {"puntos": [], "vecinos": [], "grupos": [], "consulta": None, "explicado": 0}
        n, centro = len(V), V.mean(axis=0)
        if n >= 3:
            _, sv, vt = np.linalg.svd(V - centro, full_matrices=False)
            ejes = vt[:2]
            explicado = float((sv[:2] ** 2).sum() / max((sv ** 2).sum(), 1e-9))
        else:
            ejes = np.eye(2, V.shape[1], dtype=np.float32)
            explicado = 1.0
        P = (V - centro) @ ejes.T
        todos = P if q is None else np.vstack([P, (q - centro) @ ejes.T])
        mn, rango = todos.min(0), np.ptp(todos, 0) + 1e-9
        norm = 0.04 + (todos - mn) / rango * 0.92
        aristas, grupo, grupos = self._vecinos_y_grupos(V, filas, vecinos, umbral)
        salida_q = None
        if q is not None:
            sims = V @ q
            top = np.argsort(-sims)[:5]
            salida_q = {"texto": consulta.strip(), "x": round(float(norm[-1, 0]), 4), "y": round(float(norm[-1, 1]), 4),
                        "cercanos": [{"i": int(i), "s": round(float(sims[i]), 3)} for i in top]}
        return {"puntos": [self._nodo(f, i, grupo, *norm[i]) for i, f in enumerate(filas)],
                "vecinos": [{"a": a, "b": b, "s": round(s, 3)} for (a, b), s in aristas.items()],
                "grupos": grupos, "consulta": salida_q, "explicado": round(explicado, 3)}

    @staticmethod
    def _acomodar(V: np.ndarray | None, aristas: dict, vueltas: int = 90, n: int | None = None) -> np.ndarray:
        """Posiciones 2D: empieza por PCA (lo parecido queda cerca) y lo afina con fuerzas.
        Sin vectores (grafo de entidades) empieza en un circulo."""
        n = len(V) if V is not None else int(n or 0)
        if n == 1:
            return np.array([[0.5, 0.5]])
        rng = np.random.default_rng(7)
        if V is None:
            ang = np.linspace(0, 2 * np.pi, n, endpoint=False)
            pos = np.stack([np.cos(ang), np.sin(ang)], 1) + rng.normal(0, 0.05, (n, 2))
        else:
            c = V - V.mean(axis=0)
            try:
                u, sv, _ = np.linalg.svd(c, full_matrices=False)
                pos = u[:, :2] * sv[:2]
            except np.linalg.LinAlgError:
                pos = rng.random((n, 2))
        pos = pos + rng.normal(0, 1e-3, pos.shape)
        pos = (pos - pos.min(0)) / (np.ptp(pos, 0) + 1e-9)
        k = np.sqrt(1.0 / n)
        a = np.array([e[0] for e in aristas], dtype=np.int64)
        b = np.array([e[1] for e in aristas], dtype=np.int64)
        w = np.array(list(aristas.values()), dtype=np.float32)
        pos = pos.astype(np.float32)
        temp = 0.1
        enfriar = 0.02 ** (1 / vueltas)
        for _ in range(vueltas):
            d = pos[:, None, :] - pos[None, :, :]
            d2 = np.einsum("ijk,ijk->ij", d, d) + 1e-8
            disp = np.einsum("ij,ijk->ik", (k * k) / d2, d)
            if len(a):
                da = pos[a] - pos[b]
                dl = np.sqrt(np.einsum("ij,ij->i", da, da)) + 1e-4
                f = (dl / k * w)[:, None] * da
                np.add.at(disp, a, -f)
                np.add.at(disp, b, f)
            disp -= (pos - 0.5) * (0.05 * n)  # gravedad suave al centro
            largo = np.sqrt(np.einsum("ij,ij->i", disp, disp)) + 1e-9
            pos += disp * (np.minimum(largo, temp) / largo)[:, None]
            temp *= enfriar
        pos = (pos - pos.min(0)) / (np.ptp(pos, 0) + 1e-9)
        return 0.04 + pos * 0.92

    # ------------------------------------------------------------ exportar / importar
    def exportar(self, destino: Path, fotos: bool = True) -> Path:
        """Toda la memoria en un .zip: la base SQLite completa (recuerdos, vectores, grafo de entidades y
        relaciones, bitacora de cambios, conversaciones, archivo) + el texto de tus documentos (biblioteca) +
        las fotos + un manifiesto."""
        destino = Path(destino)
        with tempfile.TemporaryDirectory() as tmp:
            copia = Path(tmp) / "memoria.db"
            with self._lock:
                self.db.execute("VACUUM INTO ?", (str(copia),))
            manifiesto = {"formato": FORMATO_PAQUETE, "creado": datetime.now().isoformat(timespec="seconds"),
                          "embeddings": self.emb.nombre, **{k: v for k, v in self.estadisticas().items()
                                                            if k in ("recuerdos", "conversaciones",
                                                                     "conversaciones_archivadas", "fotos")}}
            with zipfile.ZipFile(destino, "w") as z:
                z.writestr("manifest.json", json.dumps(manifiesto, ensure_ascii=False, indent=1))
                z.write(copia, "memoria.db", compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
                for f in sorted((self.carpeta / "biblioteca").glob("*.txt.gz")):
                    if _nombre_seguro(f.name):
                        z.write(f, f"biblioteca/{f.name}", compress_type=zipfile.ZIP_STORED)  # ya comprimido
                if fotos:
                    for f in sorted(self.fotos.glob("*")):
                        if f.is_file() and _nombre_seguro(f.name):
                            z.write(f, f"fotos/{f.name}", compress_type=zipfile.ZIP_STORED)  # webp ya comprimido
        return destino

    @staticmethod
    def _abrir_paquete(origen: Path, tmp: Path) -> tuple[Path, Path]:
        """Saca la base y las fotos de un .zip exportado (o acepta un .db suelto). Valida todo."""
        origen = Path(origen)
        db = tmp / "memoria.db"
        fotos = tmp / "fotos"
        fotos.mkdir()
        (tmp / "biblioteca").mkdir()
        with open(origen, "rb") as f:
            cabecera = f.read(16)
        if cabecera.startswith(b"SQLite format 3"):
            shutil.copyfile(origen, db)
        elif zipfile.is_zipfile(origen):
            with zipfile.ZipFile(origen) as z:
                if "memoria.db" not in z.namelist():
                    raise ValueError("el .zip no tiene memoria.db")
                for nombre in z.namelist():
                    if nombre == "memoria.db":
                        with z.open(nombre) as src, open(db, "wb") as dst:
                            shutil.copyfileobj(src, dst, 1 << 20)
                    elif nombre.startswith("fotos/") and _nombre_seguro(nombre[6:]):
                        with z.open(nombre) as src, open(fotos / nombre[6:], "wb") as dst:
                            shutil.copyfileobj(src, dst, 1 << 20)
                    elif (nombre.startswith("biblioteca/") and nombre.endswith(".txt.gz")
                          and _nombre_seguro(nombre[11:])):
                        with z.open(nombre) as src, open(tmp / "biblioteca" / nombre[11:], "wb") as dst:
                            shutil.copyfileobj(src, dst, 1 << 20)
        else:
            raise ValueError("no es un archivo de memoria de Halo Stack (.zip o .db)")
        con = sqlite3.connect(db)
        try:
            if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("la base esta danada")
            tablas = {f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "recuerdos" not in tablas:
                raise ValueError("no es una memoria de Halo Stack")
        finally:
            con.close()
        return db, fotos

    async def importar(self, origen: Path, modo: str = "combinar") -> dict:
        """modo 'combinar': suma lo importado a lo que ya hay (sin duplicar).
        modo 'reemplazar': deja exactamente lo importado (antes guarda una copia de lo actual)."""
        if modo not in ("combinar", "reemplazar"):
            raise ValueError("modo debe ser combinar o reemplazar")
        with tempfile.TemporaryDirectory() as t:
            db, fotos = self._abrir_paquete(Path(origen), Path(t))
            biblio = self.carpeta / "biblioteca"
            biblio.mkdir(exist_ok=True)
            if modo == "reemplazar":
                respaldos = self.carpeta / "respaldos"
                respaldos.mkdir(exist_ok=True)
                copia = self.exportar(respaldos / f"antes-de-importar-{datetime.now():%Y%m%d-%H%M%S}.zip")
                nueva = self.carpeta / "memoria.db.nueva"
                shutil.copyfile(db, nueva)  # antes de cerrar nada: si no hay sitio, la memoria sigue como estaba
                with self._lock, self._lock_lectura:
                    self.db.close()
                    self.db_lectura.close()
                    try:
                        for extra in ("memoria.db-wal", "memoria.db-shm"):
                            (self.carpeta / extra).unlink(missing_ok=True)
                        os.replace(nueva, self.carpeta / "memoria.db")
                        for f in [*self.fotos.glob("*"), *biblio.glob("*.txt.gz")]:
                            with contextlib.suppress(OSError):  # una foto abierta en otro programa no detiene lo demas
                                f.unlink(missing_ok=True)
                        for f in fotos.glob("*"):
                            shutil.copyfile(f, self.fotos / f.name)
                        for f in (Path(t) / "biblioteca").glob("*.txt.gz"):
                            shutil.copyfile(f, biblio / f.name)
                    finally:
                        self._abrir()  # pase lo que pase, Halo no se queda sin memoria hasta reiniciar
                        with contextlib.suppress(OSError):  # el antivirus puede tenerla abierta: la proxima la reemplaza
                            nueva.unlink(missing_ok=True)
                    if self.fts:
                        self.db.execute("INSERT INTO recuerdos_fts(recuerdos_fts) VALUES('rebuild')")
                rep = {"modo": modo, "copia_anterior": copia.name}
            else:
                rep = {"modo": modo, **self._combinar(db, fotos)}
                rep["documentos_nuevos"] = 0
                for f in (Path(t) / "biblioteca").glob("*.txt.gz"):
                    if not (biblio / f.name).exists():
                        shutil.copyfile(f, biblio / f.name)
                        rep["documentos_nuevos"] += 1
        rep["revectorizados"] = await self.revectorizar(solo_pendientes=True) if self.emb.activo else 0
        rep.update({k: v for k, v in self.estadisticas().items() if k in ("recuerdos", "conversaciones", "fotos")})
        return rep

    def _combinar(self, db: Path, fotos: Path) -> dict:
        otra = sqlite3.connect(db)
        otra.row_factory = sqlite3.Row
        tablas = {f[0] for f in otra.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        rep = {"recuerdos_nuevos": 0, "conversaciones_nuevas": 0, "dias_archivo_nuevos": 0, "fotos_nuevas": 0}
        try:
            with self._lock:
                self.db.execute("BEGIN")
                try:
                    # si estaba oculto o ya no era vigente, llega igual: combinar no revive una direccion vieja
                    for f in otra.execute("SELECT * FROM recuerdos"):
                        f = dict(f)
                        if self.db.execute("SELECT 1 FROM recuerdos WHERE lower(texto)=lower(?)",
                                           (f["texto"],)).fetchone():
                            continue
                        vec = f.get("vec") if f.get("modelo_vec") == self.emb.nombre else None
                        cur = self.db.execute(
                            "INSERT INTO recuerdos (creado, usado, texto, tipo, origen, peso, fijo, modelo_vec, vec, confianza, "
                            "ref, cita, clase, vigente_desde, vigente_hasta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (f.get("creado") or time.time(), f.get("usado") or time.time(), f["texto"],
                             f.get("tipo") or "hecho", f.get("origen") or "auto", f.get("peso") or 1,
                             f.get("fijo") or 0, self.emb.nombre if vec else None, vec,
                             f.get("confianza") or "confirmado", *(f.get(k) for k in (
                                 "ref", "cita", "clase", "vigente_desde", "vigente_hasta"))))
                        if vec and f.get("clase") != "oculto":
                            self._indice_agregar(cur.lastrowid, vec)
                        rep["recuerdos_nuevos"] += 1
                    if "conversaciones" in tablas:
                        for f in otra.execute("SELECT ts, origen, proveedor, pregunta, respuesta, foto, ms "
                                              "FROM conversaciones"):
                            if self.db.execute("SELECT 1 FROM conversaciones WHERE ts=? AND pregunta=?",
                                               (f["ts"], f["pregunta"])).fetchone():
                                continue
                            self.db.execute("INSERT INTO conversaciones (ts, origen, proveedor, pregunta, respuesta, "
                                            "foto, ms) VALUES (?,?,?,?,?,?,?)", tuple(f))
                            rep["conversaciones_nuevas"] += 1
                    if {"boveda", "boveda_llaves"} <= tablas:
                        # datos cifrados: solo si vienen de la MISMA boveda (misma llave); si no, no se podrian abrir
                        suyo = otra.execute("SELECT datos FROM boveda_llaves WHERE tipo='verificador'").fetchone()
                        mio = self.db.execute("SELECT datos FROM boveda_llaves WHERE tipo='verificador'").fetchone() \
                            if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='boveda_llaves'").fetchone() \
                            else None
                        rep["boveda_nuevos"] = 0
                        if suyo and mio and suyo[0] == mio[0]:
                            for f in otra.execute("SELECT titulo, categoria, nonce, cifrado, huella, origen, creado "
                                                  "FROM boveda"):
                                if not self.db.execute("SELECT 1 FROM boveda WHERE huella=?", (f["huella"],)).fetchone():
                                    self.db.execute("INSERT INTO boveda (titulo, categoria, nonce, cifrado, huella, "
                                                    "origen, creado) VALUES (?,?,?,?,?,?,?)", tuple(f))
                                    rep["boveda_nuevos"] += 1
                        elif otra.execute("SELECT 1 FROM boveda LIMIT 1").fetchone():
                            rep["boveda_omitida"] = "la bóveda del archivo es de otra llave: usa una copia .halo"
                    if "archivo" in tablas:
                        for f in otra.execute("SELECT dia, n, datos FROM archivo"):
                            if self.db.execute("SELECT 1 FROM archivo WHERE dia=? AND datos=?",
                                               (f["dia"], f["datos"])).fetchone():
                                continue
                            self.db.execute("INSERT INTO archivo (dia, n, datos) VALUES (?,?,?)", tuple(f))
                            rep["dias_archivo_nuevos"] += 1
                    self.db.execute("COMMIT")
                except Exception:
                    self.db.execute("ROLLBACK")
                    self._cargar_indice()
                    raise
        finally:
            otra.close()
        for f in fotos.glob("*"):
            if not (self.fotos / f.name).exists():
                shutil.copyfile(f, self.fotos / f.name)
                rep["fotos_nuevas"] += 1
        return rep

    def meta(self, k: str, v: str | None = None) -> str | None:
        with self._lock:
            if v is None:
                f = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
                return f[0] if f else None
            self.db.execute("INSERT INTO meta(k, v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
            return v

    def cerrar(self):
        with self._lock:
            try:
                self.db.execute("PRAGMA optimize")
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                self.db.close()
                with contextlib.suppress(Exception):
                    self.db_lectura.close()

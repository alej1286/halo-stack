"""Memoria local optimizada (un solo archivo SQLite).

- WAL + synchronous=NORMAL: escrituras rapidas y sin corrupcion si se va la luz.
- Busqueda hibrida: vectores int8 en RAM (milisegundos) + FTS5/BM25, fusionados con RRF.
- Sin duplicados: un recuerdo casi igual a otro refuerza el existente en vez de repetirse.
- Crece poco: las conversaciones viejas se resumen por dia, las fotos se guardan en
  WebP reducidas y caducan, y la base se compacta sola.
"""
from __future__ import annotations

import io
import sqlite3
import threading
import time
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

DUPLICADO = 0.90
MINIMO = 0.30
RRF_K = 60


class Memoria:
    def __init__(self, carpeta: Path, emb: Embeddings, lado_foto: int = 1024):
        self.carpeta = Path(carpeta)
        self.fotos = self.carpeta / "fotos"
        self.fotos.mkdir(parents=True, exist_ok=True)
        self.emb = emb
        self.lado_foto = lado_foto
        self._lock = threading.RLock()
        nueva = not (self.carpeta / "memoria.db").exists()
        self.db = sqlite3.connect(self.carpeta / "memoria.db", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if nueva:
            self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        self.db.executescript(ESQUEMA)
        try:
            self.db.executescript(FTS)
            self.fts = True
        except sqlite3.OperationalError:
            self.fts = False
        self._ids = np.zeros(0, dtype=np.int64)
        self._mat = np.zeros((0, 0), dtype=np.int8)
        self._cargar_indice()

    # ------------------------------------------------------------ indice en RAM
    def _cargar_indice(self):
        with self._lock:
            filas = self.db.execute(
                "SELECT id, vec FROM recuerdos WHERE vec IS NOT NULL AND modelo_vec = ?", (self.emb.nombre,)
            ).fetchall()
            if filas:
                self._ids = np.array([f["id"] for f in filas], dtype=np.int64)
                self._mat = np.stack([np.frombuffer(f["vec"], dtype=np.int8) for f in filas])
            else:
                self._ids = np.zeros(0, dtype=np.int64)
                self._mat = np.zeros((0, 0), dtype=np.int8)

    def _indice_agregar(self, id_: int, vec8: bytes):
        v = np.frombuffer(vec8, dtype=np.int8)[None, :]
        if self._mat.size == 0:
            self._mat, self._ids = v.copy(), np.array([id_], dtype=np.int64)
        elif self._mat.shape[1] == v.shape[1]:
            self._mat = np.vstack([self._mat, v])
            self._ids = np.append(self._ids, id_)

    def _indice_quitar(self, id_: int):
        m = self._ids != id_
        self._ids, self._mat = self._ids[m], self._mat[m] if self._mat.size else self._mat

    def _similares(self, q: np.ndarray, k: int) -> list[tuple[int, float]]:
        if self._mat.size == 0 or self._mat.shape[1] != q.shape[0]:
            return []
        sims = (self._mat.astype(np.float32) @ q) / 127.0
        k = min(k, len(sims))
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]
        return [(int(self._ids[i]), float(sims[i])) for i in top]

    # ------------------------------------------------------------ recuerdos
    async def agregar(self, texto: str, origen: str = "auto", tipo: str = "hecho", fijo: bool = False) -> int | None:
        texto = " ".join(texto.split()).strip()
        if not texto:
            return None
        ahora = time.time()
        m = await self.emb.vectores([texto])
        with self._lock:
            igual = self.db.execute("SELECT id FROM recuerdos WHERE lower(texto)=lower(?)", (texto,)).fetchone()
            if igual:
                self.db.execute("UPDATE recuerdos SET peso=peso+1, usado=? WHERE id=?", (ahora, igual["id"]))
                return None
            vec8 = None
            if m is not None:
                vec8 = cuantizar(m[0])
                parecidos = self._similares(m[0], 1)
                if parecidos and parecidos[0][1] >= DUPLICADO:
                    pid = parecidos[0][0]
                    if origen == "usuario":
                        # lo que dice el usuario corrige la version anterior
                        self.db.execute(
                            "UPDATE recuerdos SET texto=?, origen='usuario', usado=?, peso=peso+1, vec=? WHERE id=?",
                            (texto, ahora, vec8, pid))
                        self._indice_quitar(pid)
                        self._indice_agregar(pid, vec8)
                        return pid
                    self.db.execute("UPDATE recuerdos SET peso=peso+1, usado=? WHERE id=?", (ahora, pid))
                    return None
            cur = self.db.execute(
                "INSERT INTO recuerdos (creado, usado, texto, tipo, origen, fijo, modelo_vec, vec) VALUES (?,?,?,?,?,?,?,?)",
                (ahora, ahora, texto, tipo, origen, int(fijo), self.emb.nombre if vec8 else None, vec8))
            if vec8:
                self._indice_agregar(cur.lastrowid, vec8)
            return cur.lastrowid

    async def buscar(self, consulta: str, k: int = 6) -> list[dict]:
        consulta = consulta.strip()
        if not consulta or k <= 0:
            return []
        m = await self.emb.vectores([consulta])
        puntos: dict[int, float] = {}
        sim_de: dict[int, float] = {}
        with self._lock:
            if m is not None:
                for rango, (id_, s) in enumerate(self._similares(m[0], k * 3)):
                    if s >= MINIMO:
                        puntos[id_] = puntos.get(id_, 0) + 1 / (RRF_K + rango)
                        sim_de[id_] = s
            for rango, id_ in enumerate(self._palabras(consulta, k * 3)):
                puntos[id_] = puntos.get(id_, 0) + 1 / (RRF_K + rango)
            if not puntos:
                return []
            mejores = sorted(puntos, key=lambda i: -puntos[i])[:k]
            marcas = ",".join("?" * len(mejores))
            filas = {f["id"]: f for f in self.db.execute(
                f"SELECT id, texto, tipo, origen, fijo, creado FROM recuerdos WHERE id IN ({marcas})", mejores)}
            self.db.execute(f"UPDATE recuerdos SET usado=? WHERE id IN ({marcas})", [time.time(), *mejores])
        return [dict(filas[i], similitud=round(sim_de.get(i, 0.0), 3)) for i in mejores if i in filas]

    def _palabras(self, consulta: str, k: int) -> list[int]:
        palabras = [p for p in "".join(c if c.isalnum() else " " for c in consulta).split() if len(p) > 2]
        if not palabras:
            return []
        if self.fts:
            try:
                q = " OR ".join(f'"{p}"' for p in palabras)
                return [f[0] for f in self.db.execute(
                    "SELECT rowid FROM recuerdos_fts WHERE recuerdos_fts MATCH ? ORDER BY rank LIMIT ?", (q, k))]
            except sqlite3.OperationalError:
                pass
        cond = " OR ".join("texto LIKE ?" for _ in palabras)
        return [f[0] for f in self.db.execute(
            f"SELECT id FROM recuerdos WHERE {cond} ORDER BY usado DESC LIMIT ?", [f"%{p}%" for p in palabras] + [k])]

    async def olvidar(self, consulta: str) -> list[str]:
        candidatos = await self.buscar(consulta, k=3)
        if not candidatos:
            return []
        fuertes = [c for c in candidatos if c["similitud"] >= 0.6] or candidatos[:1]
        for c in fuertes:
            self.borrar(c["id"])
        return [c["texto"] for c in fuertes]

    def borrar(self, id_: int) -> bool:
        with self._lock:
            cur = self.db.execute("DELETE FROM recuerdos WHERE id=?", (id_,))
            self._indice_quitar(id_)
            return cur.rowcount > 0

    def fijar(self, id_: int, fijo: bool) -> bool:
        with self._lock:
            return self.db.execute("UPDATE recuerdos SET fijo=? WHERE id=?", (int(fijo), id_)).rowcount > 0

    async def editar(self, id_: int, texto: str) -> bool:
        m = await self.emb.vectores([texto])
        vec8 = cuantizar(m[0]) if m is not None else None
        with self._lock:
            ok = self.db.execute(
                "UPDATE recuerdos SET texto=?, vec=?, modelo_vec=?, origen='usuario' WHERE id=?",
                (texto, vec8, self.emb.nombre if vec8 else None, id_)).rowcount > 0
            if ok:
                self._indice_quitar(id_)
                if vec8:
                    self._indice_agregar(id_, vec8)
            return ok

    def listar(self, limite: int = 200, desde: int = 0, tipo: str | None = None) -> list[dict]:
        sql = "SELECT id, creado, usado, texto, tipo, origen, peso, fijo FROM recuerdos"
        args: list = []
        if tipo:
            sql += " WHERE tipo=?"
            args.append(tipo)
        sql += " ORDER BY fijo DESC, usado DESC LIMIT ? OFFSET ?"
        with self._lock:
            return [dict(f) for f in self.db.execute(sql, [*args, limite, desde])]

    async def revectorizar(self) -> int:
        with self._lock:
            filas = self.db.execute("SELECT id, texto FROM recuerdos").fetchall()
        n = 0
        for i in range(0, len(filas), 64):
            lote = filas[i:i + 64]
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

    async def preparar(self):
        """Al arrancar: si cambio el modelo de embeddings, recalcula vectores."""
        with self._lock:
            pendientes = self.db.execute(
                "SELECT count(*) FROM recuerdos WHERE modelo_vec IS NOT ? ", (self.emb.nombre,)).fetchone()[0]
        if pendientes and self.emb.activo:
            await self.revectorizar()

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
        with self._lock:
            return self.db.execute(
                "INSERT INTO conversaciones (ts, origen, proveedor, pregunta, respuesta, foto, ms) VALUES (?,?,?,?,?,?,?)",
                (time.time(), origen, proveedor, pregunta, respuesta, foto, ms)).lastrowid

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

    def estadisticas(self) -> dict:
        with self._lock:
            r = self.db.execute("SELECT count(*), coalesce(sum(fijo),0) FROM recuerdos").fetchone()
            c = self.db.execute("SELECT count(*) FROM conversaciones").fetchone()[0]
        db = sum(p.stat().st_size for p in self.carpeta.glob("memoria.db*") if p.is_file())
        fotos = sum(p.stat().st_size for p in self.fotos.glob("*") if p.is_file())
        return {"recuerdos": r[0], "fijos": r[1], "conversaciones": c,
                "mb_base": round(db / 1e6, 2), "mb_fotos": round(fotos / 1e6, 2),
                "embeddings": self.emb.nombre}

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

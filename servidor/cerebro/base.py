"""Como se abren las bases pequenas (lo que ve la camara, lo aprendido, la casa, los papeles): igual que la memoria."""
from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path


def abrir(ruta: Path) -> sqlite3.Connection:
    """WAL: leer no espera a quien escribe y cada guardado no frena al disco (la camara guarda varias veces por segundo)."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    b = sqlite3.connect(ruta, check_same_thread=False, timeout=10)
    b.row_factory = sqlite3.Row
    b.execute("pragma journal_mode=WAL")
    b.execute("pragma synchronous=NORMAL")
    return b


def compactar(b: sqlite3.Connection) -> bool:
    """Devuelve al disco el espacio de lo borrado, si es mas de la cuarta parte."""
    b.commit()
    total, libres = b.execute("pragma page_count").fetchone()[0], b.execute("pragma freelist_count").fetchone()[0]
    if total < 200 or libres * 4 < total:
        return False
    b.execute("vacuum")
    b.execute("pragma wal_checkpoint(truncate)")
    return True


def sana(ruta: Path) -> bool:
    """¿Se puede leer entera?"""
    with contextlib.closing(sqlite3.connect(ruta, timeout=10)) as b:
        try:
            return b.execute("pragma quick_check").fetchone()[0] == "ok"
        except sqlite3.OperationalError:
            raise  # ocupada: no se sabe
        except sqlite3.DatabaseError:
            return False


def restaurar(copia: Path, destino: Path):
    """Pone en una base lo que hay en una copia, tambien con la base en uso: por SQLite. Cambiar solo el archivo dejaba al
    lado el -wal de antes, y al abrirla lo viejo volvia a quedar encima de lo restaurado."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists() and not sana(destino):  # dañada: SQLite no escribe encima, se empieza de cero
        for f in (destino, Path(f"{destino}-wal"), Path(f"{destino}-shm")):
            f.unlink(missing_ok=True)
    a, b = sqlite3.connect(copia), sqlite3.connect(destino, timeout=10)
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()


def guardar_json(ruta: Path, datos):
    """Entero o nada: si se va la luz a la mitad, queda lo anterior."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    tmp.replace(ruta)


def copiar(origen: Path, destino: Path):
    """Copia entera y coherente aunque se este usando: copiar el archivo dejaria fuera lo que sigue en el -wal."""
    a, b = sqlite3.connect(origen, timeout=10), sqlite3.connect(destino)
    try:
        a.backup(b)
        b.execute("pragma journal_mode=DELETE")
    finally:
        a.close()
        b.close()

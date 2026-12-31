"""Como se abren las bases pequenas (lo que ve la camara, lo aprendido, la casa, los papeles): igual que la memoria."""
from __future__ import annotations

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


def copiar(origen: Path, destino: Path):
    """Copia entera y coherente aunque se este usando: copiar el archivo dejaria fuera lo que sigue en el -wal."""
    a, b = sqlite3.connect(origen, timeout=10), sqlite3.connect(destino)
    try:
        a.backup(b)
        b.execute("pragma journal_mode=DELETE")
    finally:
        a.close()
        b.close()

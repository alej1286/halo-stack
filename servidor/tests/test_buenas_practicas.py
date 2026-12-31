"""Lo que sostiene a todo lo demas: quien puede llamar al cerebro, las bases, las tareas sueltas y el registro."""
import asyncio
import gc
import logging
import sqlite3

import pytest
from starlette.websockets import WebSocketDisconnect
from test_cerebro import entorno  # noqa: F401

from cerebro.__main__ import texto_de_consola
from cerebro.base import abrir, compactar, copiar
from cerebro.acceso import pagina_ajena
from cerebro.tareas import lanzar


@pytest.mark.parametrize("cabeceras, ajena", [
    ({"host": "127.0.0.1:8765"}, False),  # la app del telefono y los programas no dicen de que pagina vienen
    ({"host": "localhost:8765", "origin": "http://localhost:8765"}, False),
    ({"host": "[::1]:8765", "origin": "http://[::1]:8765"}, False),
    ({"host": "192.168.1.9:8765", "origin": "http://192.168.1.9:8765"}, False),
    ({"host": "pc.red.ts.net", "origin": "https://pc.red.ts.net"}, False),
    ({"host": "mi-pc:8765", "origin": "http://mi-pc:8765"}, False),
    ({"host": "127.0.0.1:8765", "sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}, False),  # la vuelta de Google
    ({"host": "127.0.0.1:8765", "origin": "https://malo.example"}, True),
    ({"host": "127.0.0.1:8765", "origin": "http://127.0.0.1:9000"}, True),
    ({"host": "127.0.0.1:8765", "origin": "null"}, True),
    ({"host": "127.0.0.1:8765", "sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors"}, True),
    ({"host": "malo.example:8765", "origin": "http://malo.example:8765"}, True),  # un dominio que apunta a 127.0.0.1
])
def test_quien_llama(cabeceras, ajena):
    assert pagina_ajena(cabeceras) is ajena


def test_una_web_no_toca_las_paginas_locales_ni_los_lentes(entorno):
    _, _, cliente, _ = entorno
    fuera = {"origin": "https://malo.example"}
    assert cliente.get("/salud").status_code == 200
    assert cliente.get("/salud", headers={"origin": "http://testserver"}).status_code == 200
    assert cliente.get("/salud", headers=fuera).status_code == 403
    assert cliente.post("/google/desconectar", headers=fuera).status_code == 403
    for ruta in ("/emulador/ws", "/ws"):
        with pytest.raises(WebSocketDisconnect), cliente.websocket_connect(ruta, headers=fuera) as s:
            s.receive()


def test_base_copia_lo_que_sigue_en_el_wal_y_devuelve_espacio(tmp_path):
    b = abrir(tmp_path / "a" / "x.db")
    assert b.execute("pragma journal_mode").fetchone()[0] == "wal"
    b.execute("create table t (x blob)")
    b.executemany("insert into t values (?)", [(b"x" * 4000,)] * 600)
    b.commit()
    copiar(tmp_path / "a" / "x.db", tmp_path / "copia.db")  # con la base abierta y lo nuevo sin pasar al archivo
    c = sqlite3.connect(tmp_path / "copia.db")
    assert c.execute("select count(*) from t").fetchone()[0] == 600
    c.close()
    assert not compactar(b)
    b.execute("delete from t where rowid>50")
    assert compactar(b) and b.execute("pragma freelist_count").fetchone()[0] == 0
    assert b.execute("select count(*) from t").fetchone()[0] == 50
    b.close()


def test_tarea_suelta_termina_y_si_falla_se_sabe(caplog):
    hechas = []

    async def bien():
        await asyncio.sleep(.02)
        hechas.append(1)

    async def mal():
        raise ValueError("se rompio")

    async def todo():
        lanzar(bien())
        lanzar(mal(), "la mala")
        gc.collect()
        await asyncio.sleep(.08)

    with caplog.at_level(logging.WARNING, "cerebro"):
        asyncio.run(todo())
    assert hechas == [1] and "la mala fallo: se rompio" in caplog.text


def test_barras_de_descarga_no_son_errores():
    assert texto_de_consola("\r 45%|####      | 10.2M/22M [00:01<00:01, 9.8MB/s]") == ""
    assert texto_de_consola("\x1b[31mNo encontre el modelo\x1b[0m\n") == "No encontre el modelo"


def test_dos_preguntas_a_la_vez_no_se_mezclan():
    """Mientras te contesta, Halo puede estar investigando otra cosa: cada una con su documento y lo que leyo."""
    from cerebro import por_pregunta
    from cerebro.asistente import Asistente
    from cerebro.herramientas import Herramientas
    a, h = object.__new__(Asistente), object.__new__(Herramientas)
    assert getattr(a, "_doc", None) is None and getattr(h, "registro", None) is None

    async def leer(x):
        h.registro.append(x)  # una herramienta, en su propia tarea

    async def pregunta(quien):
        por_pregunta.empezar()
        a._doc, h.registro = quien, []
        await asyncio.sleep(.01)
        await asyncio.gather(leer(quien), leer(quien))
        await asyncio.sleep(.01)
        return a._doc, h.registro

    async def todo():
        return await asyncio.gather(*(asyncio.create_task(pregunta(q)) for q in ("tuya", "de fondo")))

    assert asyncio.run(todo()) == [("tuya", ["tuya"] * 2), ("de fondo", ["de fondo"] * 2)]
    assert a._doc == "de fondo"  # desde fuera, la ultima


def test_al_salir_no_queda_un_proceso_suelto_ni_una_queja():
    import subprocess
    import sys
    codigo = ("from cerebro import documentos, recursos\nimport asyncio\n"
              "if __name__ == '__main__':\n"
              "    print(asyncio.run(documentos.leer_aparte('a.txt', b'hola'))[0], recursos.proceso().submit(abs, -3).result())\n"
              "    print(*[p for x in (documentos, recursos) for p in x._POOL._processes])\n")
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, timeout=90)
    assert r.returncode == 0 and r.stderr == "" and r.stdout.startswith("hola 3"), r.stderr
    import psutil
    assert not any(psutil.pid_exists(int(p)) for p in r.stdout.split()[2:])

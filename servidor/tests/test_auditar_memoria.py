import asyncio

from test_cerebro import entorno  # noqa: F401
from cerebro import auditar_memoria as am


def test_auditoria_respaldo_y_cuarentena(entorno, tmp_path):  # noqa: F811
    cfg, est, cliente, _ = entorno
    mem = est.mem
    import time
    from cerebro import importar_keep
    with mem._lock:
        mem.db.executescript(importar_keep.ESQUEMA)
        mem.db.execute("INSERT INTO conversaciones(ts, origen, pregunta, respuesta) VALUES (?,?,?,?)",
                       (time.time(), "telefono", "mi barbero se llama Eddie y trabaja en Kendall", "ok"))
        mem.db.execute("INSERT INTO keep_notas(huella, tipo, titulo, resumen, texto, vigente, creado) "
                       "VALUES ('h','nota','Compras','','Comprar leche y pan en Publix el sabado',1,0)")
    a = asyncio.run(mem.agregar("El barbero del usuario se llama Eddie y trabaja en Kendall.", origen="auto"))
    b = asyncio.run(mem.agregar("El usuario compra leche en Publix.", origen="keep"))
    c = asyncio.run(mem.agregar("La hermana del usuario vive en Orlando con Marta.", origen="fuente"))
    rep = am.auditar(mem, tmp_path, aplicar=False)
    ids_malos = [x["id"] for x in rep["sin_respaldo"]]
    assert c in ids_malos and a not in ids_malos and b not in ids_malos
    am.auditar(mem, tmp_path, aplicar=True)
    with mem._lock:
        fila = mem.db.execute("SELECT ref, cita FROM recuerdos WHERE id=?", (a,)).fetchone()
        assert "lo dijiste" in fila["ref"] and "Eddie" in fila["cita"]
        assert mem.db.execute("SELECT count(*) FROM recuerdos WHERE id=?", (c,)).fetchone()[0] == 0
        assert mem.db.execute("SELECT count(*) FROM cuarentena WHERE texto LIKE '%Orlando%'").fetchone()[0] == 1


def test_agregar_guarda_fuente_y_cita(entorno):  # noqa: F811
    cfg, est, cliente, _ = entorno
    mem = est.mem
    rid = asyncio.run(mem.agregar("El dentista del usuario es el Dr. Pedro Gil.", origen="archivo",
                                  fuente="Factura del Dr. Pedro Gil, dentista, consulta del martes",
                                  ref="documento: factura"))
    with mem._lock:
        f = mem.db.execute("SELECT ref, cita FROM recuerdos WHERE id=?", (rid,)).fetchone()
    assert f["ref"] == "documento: factura" and "Pedro Gil" in f["cita"]

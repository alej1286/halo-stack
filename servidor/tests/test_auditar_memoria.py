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
                       (time.time(), "telefono", "mi carpintero se llama Ramiro y trabaja en Springfield", "ok"))
        mem.db.execute("INSERT INTO keep_notas(huella, tipo, titulo, resumen, texto, vigente, creado) "
                       "VALUES ('h','nota','Compras','','Comprar leche y pan en Publix el sabado',1,0)")
    a = asyncio.run(mem.agregar("El carpintero del usuario se llama Ramiro y trabaja en Springfield.", origen="auto"))
    b = asyncio.run(mem.agregar("El usuario compra leche en Publix.", origen="keep"))
    c = asyncio.run(mem.agregar("La hermana del usuario vive en Orlando con Marta.", origen="fuente"))
    rep = am.auditar(mem, tmp_path, aplicar=False)
    ids_malos = [x["id"] for x in rep["inventados"]]
    assert c in ids_malos and a not in ids_malos and b not in ids_malos
    am.auditar(mem, tmp_path, aplicar=True)
    with mem._lock:
        fila = mem.db.execute("SELECT ref, cita FROM recuerdos WHERE id=?", (a,)).fetchone()
        assert "lo dijiste" in fila["ref"] and "Ramiro" in fila["cita"]
        # no se borra: queda "por confirmar" con lo que no se encontro
        f = mem.db.execute("SELECT confianza, ref FROM recuerdos WHERE id=?", (c,)).fetchone()
        assert f["confianza"] == "por_confirmar" and "Orlando" in f["ref"]


def test_agregar_guarda_fuente_y_cita(entorno):  # noqa: F811
    cfg, est, cliente, _ = entorno
    mem = est.mem
    rid = asyncio.run(mem.agregar("El dentista del usuario es el Dr. Pedro Gil.", origen="archivo",
                                  fuente="Factura del Dr. Pedro Gil, dentista, consulta del martes",
                                  ref="documento: factura"))
    with mem._lock:
        f = mem.db.execute("SELECT ref, cita FROM recuerdos WHERE id=?", (rid,)).fetchone()
    assert f["ref"] == "documento: factura" and "Pedro Gil" in f["cita"]


def test_verdad_acepta_traducciones_y_estados():
    from cerebro import verdad
    src = "Miami-Dade Police Department: No Local Record. Born in Havana. Address: 123 SW 42nd Ter, San Angel, TX"
    assert verdad.nombres_sin_respaldo("Según la Policía de Miami, nació en La Habana, cerca de San Angel, Texas", src) == []
    assert verdad.nombres_sin_respaldo("Lo detuvo la Policía de Orlando", src) == ["Orlando"]


def test_rescatar_de_cuarentena(entorno, tmp_path):  # noqa: F811
    cfg, est, cliente, _ = entorno
    mem = est.mem
    (tmp_path / "biblioteca").mkdir()
    import gzip
    with gzip.open(tmp_path / "biblioteca" / "carta-policia.txt.gz", "wt", encoding="utf-8") as f:
        f.write("Miami-Dade Police Department. Records search for Juan Perez: No Local Record. Date 08/19/2020.")
    mem.a_cuarentena("La Policía de Miami-Dade indicó el 19/08/2020 que Juan Perez no tiene registros locales.",
                     "archivo", "no esta en la fuente (posible invento): Policía")
    r = asyncio.run(am.rescatar_cuarentena(mem, tmp_path, aplicar=True))
    assert r["rescatados"] == 1
    with mem._lock:
        f = mem.db.execute("SELECT ref, cita FROM recuerdos WHERE texto LIKE '%Juan Perez%'").fetchone()
    assert f and "carta-policia" in f["ref"] and "Police" in f["cita"]


def test_recursos_reparte_procesos_de_halo():
    from cerebro import recursos
    car = "c:/users/x/documents/halostack"
    pr = {1: recursos._que_es("python.exe", "python -m cerebro servir", car),
          2: recursos._que_es("python.exe", "python -c spawn_main", car),
          3: recursos._que_es("chrome.exe", f"chrome --user-data-dir={car}/navegador", car),
          4: recursos._que_es("chrome.exe", "chrome --type=renderer", car),
          5: recursos._que_es("chrome.exe", "chrome", car),
          6: recursos._que_es("llama-server.exe", "", car)}
    recursos.heredar(pr, {2: 1, 3: 1, 4: 3, 5: 99})
    assert pr[1] == ("Cerebro de Halo", True) and pr[2] == ("Voz y otros procesos de Halo", True)
    assert pr[4] == ("Navegador de Halo (WhatsApp, Discord)", True) and pr[5] == ("chrome", False)
    assert pr[6][0] == "Modelo grande (Gemma)"


def test_aviso_no_es_fuente_y_primero_la_propia():
    from cerebro import auditar_memoria as am
    c = am.Corpus()
    c.agregar("aviso del 18/12/2026: grupos", "El usuario cumple años en diciembre y Ramiro escribio en el grupo.")
    c.agregar("documento: expediente", "Los jefes en Springfield Tools son Ramiro Lopez y su padre Tomas Lopez.")
    c.agregar("lo dijiste el 14/12/2026 (chat)", "mis jefes en Springfield Tools son Ramiro Lopez y su padre Tomas Lopez")
    r = {"origen": "keep", "tipo": "hecho", "texto": "El usuario cumple años en diciembre.", "creado": 0}
    est, ref, _, _ = am._clasificar(r, c)
    assert est != "respaldado" and not ref.startswith("aviso")
    r = {"origen": "usuario", "tipo": "hecho", "creado": 0,
         "texto": "Los jefes del usuario en Springfield Tools son Ramiro Lopez y su padre Tomas Lopez."}
    assert am._clasificar(r, c)[1].startswith("lo dijiste")

"""Restaurar deja lo de la copia, guarda antes todo lo que cambia y nunca deja a Halo sin memoria. Y la memoria no pierde ni
revive lo que no debe."""
import asyncio
import json
import shutil
import sqlite3
import time
import types
import zipfile
from pathlib import Path

import pytest

from cerebro import contradicciones, copias
from cerebro.aprender import Aprender
from cerebro.casa import Casa
from cerebro.config import Config
from cerebro.memoria import Memoria
from cerebro.vigilante import Vigilante


class Emb:
    nombre, activo, ultimo_error = "x", False, None

    async def vectores(self, *_, **__):
        return None


@pytest.fixture
def pc(tmp_path):
    raiz = tmp_path / "halo"
    raiz.mkdir()
    mem = Memoria(raiz, Emb())
    mem.db.execute("create table if not exists boveda (id integer)")
    casa = Casa(raiz)
    nada = types.SimpleNamespace(cerrar=lambda: None)
    return types.SimpleNamespace(cfg=Config(raiz / "config.toml"), mem=mem, boveda=None, asistente=types.SimpleNamespace(), raiz=raiz,
                                 casa=casa, aprender=None, objetos=nada, papeles=nada)


def _zonas(ruta: Path) -> int:
    c = sqlite3.connect(ruta)
    try:
        assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
        return c.execute("select count(*) from zonas").fetchone()[0]
    finally:
        c.close()


@pytest.mark.parametrize("huerfano", [False, True])
def test_restaurar_no_deja_lo_viejo_encima(pc, tmp_path, huerfano):
    pc.casa.crear("la cocina")
    copia, db = tmp_path / "c.zip", pc.raiz / "vision/casa/casa.db"
    copias.armar_paquete(pc, copia)
    for i in range(200):
        pc.casa.crear(f"cuarto {i}")
    if huerfano:  # la PC se apago de golpe: queda el -wal y nadie tiene la base abierta
        otro = tmp_path / "wal"
        shutil.copyfile(f"{db}-wal", otro)
        solo_db = tmp_path / "db"
        shutil.copyfile(db, solo_db)
        pc.casa.cerrar()
        shutil.copyfile(solo_db, db)
        shutil.copyfile(otro, f"{db}-wal")
    else:  # la camara la vuelve a abrir en medio
        pc.casa.cerrar = lambda: None
    asyncio.run(copias.restaurar_paquete(pc, copia))
    assert _zonas(db) == 1


def test_restaurar_guarda_antes_todo_lo_que_cambia(pc, tmp_path):
    habitos, copia = pc.raiz / "habitos.json", tmp_path / "c.zip"
    habitos.write_text('{"de": "antes"}')
    copias.armar_paquete(pc, copia)
    habitos.write_text('{"de": "ahora"}')
    pc.casa.crear("la sala")
    rep = asyncio.run(copias.restaurar_paquete(pc, copia))
    assert json.loads(habitos.read_text()) == {"de": "antes"}
    with zipfile.ZipFile(pc.raiz / "respaldos" / rep["todo_lo_anterior"]) as z:
        assert json.loads(z.read("habitos.json")) == {"de": "ahora"}
        z.extract("vision/casa/casa.db", tmp_path)
    assert _zonas(tmp_path / "vision/casa/casa.db") == 1


def test_restaurar_no_apaga_solo_costo_cero(pc, tmp_path):
    m = pc.cfg["modelo"]
    m.update(solo_costo_cero=False)
    copias.armar_paquete(pc, tmp_path / "c.zip")
    m.update(solo_costo_cero=True)
    asyncio.run(copias.restaurar_paquete(pc, tmp_path / "c.zip"))
    assert pc.cfg["modelo"]["solo_costo_cero"] is True


def test_un_fallo_al_importar_no_deja_la_memoria_cerrada(pc, tmp_path, monkeypatch):
    asyncio.run(pc.mem.agregar("El usuario vive en Springfield", "usuario"))
    copia = pc.mem.exportar(tmp_path / "m.zip")
    (pc.raiz / "biblioteca").mkdir(exist_ok=True)

    def lleno(*_, **__):
        raise OSError("no hay espacio")
    monkeypatch.setattr("cerebro.memoria.shutil.copyfile", lleno)
    with pytest.raises(OSError, match="espacio"):
        asyncio.run(pc.mem.importar(copia, "reemplazar"))
    monkeypatch.setattr("cerebro.memoria.os.replace", lleno)
    monkeypatch.setattr("cerebro.memoria.shutil.copyfile", lambda a, b: Path(b).write_bytes(Path(a).read_bytes()))
    with pytest.raises(OSError, match="espacio"):
        asyncio.run(pc.mem.importar(copia, "reemplazar"))
    assert pc.mem.estadisticas()["recuerdos"] == 1 and not (pc.raiz / "memoria.db.nueva").exists()
    real = Path.unlink

    def ocupado(self, **k):  # en Windows, el antivirus la tiene abierta
        if self.name == "memoria.db.nueva":
            raise PermissionError(self.name)
        return real(self, **k)
    monkeypatch.setattr(Path, "unlink", ocupado)
    with pytest.raises(OSError, match="espacio"):
        asyncio.run(pc.mem.importar(copia, "reemplazar"))
    assert pc.mem.estadisticas()["recuerdos"] == 1


@pytest.mark.parametrize("donde", ["pc", "copia"])
def test_una_base_danada_no_impide_restaurar_lo_demas(pc, tmp_path, donde):
    pc.casa.crear("la cocina")
    db, copia, habitos = pc.raiz / "vision/casa/casa.db", tmp_path / "c.zip", pc.raiz / "habitos.json"
    habitos.write_text('{"de": "antes"}')

    def danar():
        pc.casa.cerrar()
        for x in ("-wal", "-shm"):
            Path(f"{db}{x}").unlink(missing_ok=True)
        sana = db.read_bytes()
        db.write_bytes(b"basura" * 2000)
        return sana
    if donde == "pc":
        copias.armar_paquete(pc, copia)
        danar()
    else:
        sana = danar()
        copias.armar_paquete(pc, copia)
        db.write_bytes(sana)
    habitos.write_text('{"de": "ahora"}')
    rep = asyncio.run(copias.restaurar_paquete(pc, copia))
    assert json.loads(habitos.read_text()) == {"de": "antes"} and _zonas(db) == 1
    if donde == "pc":  # la dañada queda guardada, por si algun dia hace falta
        with zipfile.ZipFile(pc.raiz / "respaldos" / rep["todo_lo_anterior"]) as z:
            assert z.read("vision/casa/casa.db").startswith(b"basura")


def test_si_no_se_puede_guardar_lo_actual_no_queda_media_copia(pc, tmp_path, monkeypatch):
    copia = tmp_path / "c.zip"
    copias.armar_paquete(pc, copia)

    def falla(_, destino):
        Path(destino).write_bytes(b"PK")
        raise OSError("sin espacio")
    monkeypatch.setattr(copias, "armar_paquete", falla)
    with pytest.raises(OSError, match="espacio"):
        asyncio.run(copias.restaurar_paquete(pc, copia))
    assert list((pc.raiz / "respaldos").glob("antes-*")) == []


def _estado(mem, id_):
    return mem.db.execute("SELECT vigente_hasta, clase FROM recuerdos WHERE id=?", (id_,)).fetchone()


def test_repetir_un_dato_retirado_lo_vuelve_actual_solo_si_lo_dices_tu(pc):
    i = asyncio.run(pc.mem.agregar("El usuario trabaja en Acme", "usuario"))
    pc.mem.retirar(i, "cambio")
    asyncio.run(pc.mem.agregar("El usuario trabaja en Acme", "archivo"))
    assert _estado(pc.mem, i)["vigente_hasta"]
    asyncio.run(pc.mem.agregar("El usuario trabaja en Acme", "usuario"))
    assert _estado(pc.mem, i)["vigente_hasta"] is None


def test_repetir_el_anterior_retira_el_que_lo_reemplazo(pc):
    import numpy as np
    v = np.ones((1, 8), dtype="float32") / 8 ** .5

    class Iguales(Emb):
        activo = True

        async def vectores(self, *_, **__):
            return v
    pc.mem.emb = Iguales()
    a = asyncio.run(pc.mem.agregar("El usuario trabaja en Acme", "usuario"))
    f = asyncio.run(pc.mem.agregar("El usuario trabaja en Faro", "archivo"))
    assert _estado(pc.mem, a)["vigente_hasta"] and _estado(pc.mem, f)["vigente_hasta"] is None
    asyncio.run(pc.mem.agregar("El usuario trabaja en Acme", "usuario"))
    assert _estado(pc.mem, a)["vigente_hasta"] is None and _estado(pc.mem, f)["vigente_hasta"]


def test_combinar_no_revive_lo_retirado_ni_lo_oculto(pc, tmp_path):
    viejo = asyncio.run(pc.mem.agregar("El usuario vive en 100 Calle Vieja", "usuario"))
    pc.mem.retirar(viejo, "se mudo")
    pc.mem.ocultar(asyncio.run(pc.mem.agregar("El perro del usuario se llama Rex", "usuario")), "repetido")
    copia = pc.mem.exportar(tmp_path / "m.zip")
    (tmp_path / "otra").mkdir()
    otra = Memoria(tmp_path / "otra", Emb())
    asyncio.run(otra.importar(copia, "combinar"))
    filas = {f["texto"]: f for f in otra.db.execute("SELECT texto, clase, vigente_hasta, cita FROM recuerdos")}
    assert filas["El usuario vive en 100 Calle Vieja"]["vigente_hasta"] and filas["El perro del usuario se llama Rex"]["clase"] == "oculto"


def test_la_historia_no_contradice_a_lo_de_hoy(pc):
    a = asyncio.run(pc.mem.agregar("El usuario vive en 100 Calle Vieja", "usuario"))
    b = asyncio.run(pc.mem.agregar("El usuario vive en 200 Calle Nueva", "usuario"))

    async def si(_):
        return '{"contradicen": true}'
    assert asyncio.run(contradicciones.buscar(pc.mem, si))["nuevas"] == 1
    pc.mem.retirar(a, "se mudo")
    assert contradicciones.abiertas(pc.mem) == []  # la que ya estaba abierta se cierra sola
    pc.mem.db.execute("DELETE FROM contradicciones")
    assert asyncio.run(contradicciones.buscar(pc.mem, si))["revisadas"] == 0 and _estado(pc.mem, b)["vigente_hasta"] is None


def test_una_segunda_caida_meses_despues_avisa_otra_vez(pc):
    avisos = []

    async def avisar(texto, **_):
        avisos.append(texto)
    v = Vigilante(pc.mem, pc.raiz, None, avisar)
    linea = ["2031-10-01 10:00:00,000 WARNING cerebro: [google] invalid_grant"]
    asyncio.run(v.actuar(v.revisar(linea)))
    asyncio.run(v.actuar(v.revisar(linea)))
    assert len(avisos) == 1
    pc.mem.db.execute("UPDATE problemas SET ultimo=?", (time.time() - 90 * 86400,))
    v.revisar([])
    asyncio.run(v.actuar(v.revisar(linea)))
    assert len(avisos) == 2


def test_ajustes_de_la_camara_cortados_no_encienden_a_claude(tmp_path):
    a = Aprender(tmp_path, huellas=object())
    assert a.claude
    a.poner(claude=False)
    a._ajustes.write_bytes(a._ajustes.read_bytes()[:10])
    assert not Aprender(tmp_path, huellas=object()).claude

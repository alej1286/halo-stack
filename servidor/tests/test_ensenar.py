import base64
import io
import json

import pytest
from test_cerebro import entorno  # noqa: F401

from cerebro.ensenar_objetos import Ensenar


def _foto(semilla=0, lado=(640, 480), liso=False):
    import numpy as np
    from PIL import Image
    a = np.full((lado[1], lado[0], 3), 120, np.uint8) if liso else \
        np.kron(np.random.default_rng(semilla).integers(0, 255, (lado[1] // 40, lado[0] // 40, 3), np.uint8), np.ones((40, 40, 1), np.uint8))
    b = io.BytesIO()
    Image.fromarray(a).save(b, "JPEG", quality=92)
    return b.getvalue()


def test_tanda_guarda_solo_fotos_buenas_y_distintas(tmp_path):
    e = Ensenar(tmp_path)
    e.empezar("Mis llaves")
    assert not e.llego(_foto(liso=True)) and "movida" in e.tanda["aviso"]
    assert e.llego(_foto(1))
    e.tanda["ultima"] = 0
    assert not e.llego(_foto(1)) and "parecida" in e.tanda["aviso"]
    for i in range(2, 40):
        if e.tanda:
            e.tanda["ultima"] = 0
            e.llego(_foto(i))
    s = e.estado()
    assert s["tanda"] is None and s["fotos"] == s["nuevas"] == 24 and s["cosas"] == [{"nombre": "Mis llaves", "buenas": 0}]


def test_marcar_revisar_y_examen(tmp_path):
    e = Ensenar(tmp_path)
    ids = [e.agregar(_foto(i), "Mis llaves") for i in range(5)]
    d = e._leer()
    assert [d["fotos"][i]["examen"] for i in ids] == [False] * 4 + [True]
    assert e.marcar({ids[0]: [{"cosa": "Mis llaves", "c": [.1, .1, .2, .2]}, {"cosa": "Mi billetera", "c": [.5, .5, .2, .2]}],
                     ids[1]: [], "no-existe": []}) == 2
    s = e.siguiente()
    assert s["id"] == ids[0] and [c["nombre"] for c in s["cajas"]] == ["Mis llaves", "Mi billetera"]
    e.revisar(ids[0], "buena")
    assert e.marcar({ids[0]: []}) == 0  # lo que ya reviso el usuario no se pisa
    assert {c["nombre"]: c["buenas"] for c in e.estado()["cosas"]} == {"Mis llaves": 1, "Mi billetera": 1}
    for malo in ([.9, .9, .5, .5], [.1, .1, 0, 0]):
        with pytest.raises(ValueError):
            e.marcar({ids[2]: [{"cosa": "x", "c": malo}]})
    e.borrar(ids[1])
    assert not (e.fotos / f"{ids[1]}.jpg").exists() and e.estado()["fotos"] == 4


def test_la_foto_se_guarda_sin_ubicacion(tmp_path):
    from PIL import Image
    b = io.BytesIO()
    im = Image.open(io.BytesIO(_foto(3)))
    ex = Image.Exif()
    ex[0x010F] = "marca"
    ex[0x0112] = 6
    im.save(b, "JPEG", exif=ex)
    e = Ensenar(tmp_path)
    g = Image.open(e.fotos / f"{e.agregar(b.getvalue())}.jpg")
    assert g.size == (480, 640) and not dict(g.getexif())


def test_desde_la_pagina(entorno):
    cfg, est, c, _ = entorno

    def hasta(ws, tipo):
        for _ in range(40):
            d = json.loads(ws.receive_text())
            if d["t"] == tipo:
                return d
        raise AssertionError(tipo)
    with c.websocket_connect("/emulador/ws") as ws:
        ws.send_text(json.dumps({"t": "ens_subir", "nombre": "Mis llaves", "jpeg": base64.b64encode(_foto(4)).decode()}))
        while hasta(ws, "ens_estado")["fotos"] == 0:
            pass
        id_ = next(iter(est.ensenar._leer()["fotos"]))
        r = c.post("/interno/ensenar/marcar", headers={"Authorization": "Bearer " + cfg["servidor"]["token"]},
                   json={"marcas": {id_: [{"cosa": "Mis llaves", "c": [.2, .2, .3, .3]}]}})
        assert r.json()["marcadas"] == 1
        ws.send_text(json.dumps({"t": "ens_siguiente"}))
        d = hasta(ws, "ens_revisar")
        assert d["id"] == id_ and d["jpeg"] and d["cajas"][0]["nombre"] == "Mis llaves"
        ws.send_text(json.dumps({"t": "ens_revisar", "id": id_, "estado": "buena"}))
        assert hasta(ws, "ens_revisar")["id"] == "" and hasta(ws, "ens_estado")["buenas"] == 1
        ws.send_text(json.dumps({"t": "ens_foto"}))
        assert "No hay imagen" in hasta(ws, "aviso")["texto"]

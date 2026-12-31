"""Cada ruta llega a su funcion: con las rutas en varios modulos, el orden de uno no puede tapar a otro."""
import re
from types import SimpleNamespace

from starlette.routing import Match
from test_cerebro import entorno  # noqa: F401

from cerebro.rutas import AREAS


def test_ninguna_ruta_tapa_a_otra(entorno):
    est = entorno[1]
    rutas = [r for a in AREAS for r in a.montar(est).routes]
    assert len(rutas) > 250
    vistas = set()
    for r in rutas:
        ws = not hasattr(r, "methods")
        for metodo in (["WS"] if ws else r.methods):
            assert (metodo, r.path) not in vistas, f"repetida: {metodo} {r.path}"
            vistas.add((metodo, r.path))
            pedido = {"type": "websocket" if ws else "http", "method": metodo, "headers": [], "root_path": "",
                      "path": re.sub(r"\{[^}]*\}", "7", r.path)}
            primera = next(x for x in rutas if x.matches(dict(pedido))[0] == Match.FULL)
            assert primera is r, f"{metodo} {r.path} cae en {primera.path}"


def test_la_prueba_de_voz_corre_en_orden_y_para_si_falla(entorno, monkeypatch):
    import time
    _, est, cliente, _ = entorno
    corridas = []

    def run(orden, **_):
        corridas.append(orden[-2])
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr("subprocess.run", run)
    h = {"authorization": f"Bearer {est.cfg['servidor']['token']}"}
    with cliente:
        for fase, esperadas in (("todo", ["disenar"]), ("livianas", ["supertonic", "pocket"])):
            corridas.clear()
            assert cliente.post("/voz/local/probar", json={"fase": fase}, headers=h).json() == {"ok": True}
            for _ in range(50):
                e = cliente.get("/voz/local/estado", headers=h).json()
                if not e["corriendo"]:
                    break
                time.sleep(.02)
            assert corridas == esperadas and e["codigo"] == 1

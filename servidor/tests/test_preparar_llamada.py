from test_cerebro import entorno  # noqa: F401
import time

from cerebro import preparar_llamada as pl


class A:
    _ultima = 0.0
    _ultimo_origen = ""


def test_en_llamada_y_colgar():
    a = A()
    pl.LLAMADA.update(activa=False, colgada_en=0.0)
    assert not pl.en_llamada(a)
    pl.LLAMADA["activa"] = True
    assert pl.en_llamada(a)
    a._ultima, a._ultimo_origen = time.monotonic(), "llamada"
    pl.LLAMADA.update(activa=False, colgada_en=time.monotonic() + 1)  # colgo despues de la ultima frase
    assert not pl.en_llamada(a)
    a._ultima = time.monotonic() + 2  # vuelve a hablarle
    assert pl.en_llamada(a)
    a._ultimo_origen = "telefono"  # escribir en el chat no cuenta
    assert not pl.en_llamada(a)


def test_estado_progreso():
    pl._pasos("uno", "dos")
    pl._hecho(0)
    pl.ESTADO["fase"] = "preparando"
    pl.ESTADO["desde"] = time.time() - pl._FIJO  # la barra va por tiempo: lo que lleva contra lo que falta
    e = pl.estado()
    assert abs(e["progreso"] - 0.5) <= 0.02 and not e["lista"] and e["faltan_s"] == pl._FIJO


def test_todo_cargado_no_aparta_nada():
    class Cfg(dict):
        pass
    a = A()
    a.cfg = Cfg(voz={"todo_cargado": True})
    pl.LLAMADA.update(activa=True, colgada_en=0.0)
    assert not pl.en_llamada(a)
    a.cfg = Cfg(voz={})
    assert pl.en_llamada(a)
    pl.LLAMADA["activa"] = False


def test_config_voz_muestra_todo_cargado(entorno):
    cfg, _, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    r = c.get("/config/voz", headers=h).json()
    assert r["todo_cargado"] is False
    r = c.put("/config/voz", json={"todo_cargado": True}, headers=h).json()
    assert r["todo_cargado"] is True

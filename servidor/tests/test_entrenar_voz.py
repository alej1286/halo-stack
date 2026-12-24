import base64
import time

import numpy as np

from test_cerebro import entorno  # noqa: F401
from cerebro import entrenar_voz as ev
from cerebro.boveda import detectar


def _pcm(seg=1.5, vol=0.2):
    t = np.arange(int(16000 * seg)) / 16000
    return (np.sin(2 * np.pi * 220 * t) * vol * 32767).astype(np.int16).tobytes()


def test_guion_sin_secretos_y_con_lo_tuyo(entorno):  # noqa: F811
    cfg, est, cliente, _ = entorno
    mem = est.mem
    with mem._lock:
        for q in ["Cuanto me queda del plan de Netflix este mes", "mi seguro social es 123-45-6789 guardalo",
                  "Llama a Carla para la fiesta del sabado", "hola", "Revisa el caso en USCIS por favor ya"]:
            mem.db.execute("INSERT INTO conversaciones(ts, origen, pregunta, respuesta) VALUES (?,?,?,?)",
                           (time.time(), "telefono", q, "ok"))
        mem.db.commit()
    fr = ev.armar_guion(mem, detectar=detectar, terminos=["USCIS", "Netflix"], vocabulario=["Carla"])
    textos = [f["texto"] for f in fr]
    assert any("Netflix este mes" in t for t in textos) and any("Carla" in t for t in textos)
    assert not any("6789" in t for t in textos) and "hola" not in textos
    assert len({f["id"] for f in fr}) == len(fr) and len(fr) > 60
    assert any(f["origen"] == "ingles" for f in fr)


def test_grabar_saltar_y_datos(entorno):  # noqa: F811
    cfg, est, cliente, _ = entorno
    cliente.headers.update({"Authorization": f"Bearer {cfg['servidor']['token']}"})
    r = cliente.post("/voz/entreno/empezar", json={}).json()
    assert r["activo"] and r["total"] > 60 and r["siguiente"]
    primero = r["siguiente"]["id"]
    malo = cliente.post("/voz/entreno/grabar", json={"id": primero, "audio": base64.b64encode(_pcm(0.2)).decode()})
    assert malo.status_code == 400 and "corta" in malo.json()["detail"]
    ok = cliente.post("/voz/entreno/grabar", json={"id": primero, "audio": base64.b64encode(_pcm()).decode()}).json()
    assert ok["ok"] and ok["estado"]["hechas"] == 1 and ok["estado"]["siguiente"]["id"] != primero
    seg = ok["estado"]["siguiente"]["id"]
    s = cliente.post("/voz/entreno/saltar", json={"id": seg}).json()
    assert s["saltadas"] == 1 and s["siguiente"]["id"] != seg
    assert cliente.get("/voz/entreno/audio", params={"tipo": "guion", "nombre": primero}).json()["wav"]
    rep = cliente.post("/voz/entreno/repetir", json={"id": primero}).json()
    assert rep["hechas"] == 0


def test_frases_de_llamadas_solo_activo_y_corregir(entorno):  # noqa: F811
    cfg, est, cliente, _ = entorno
    cliente.headers.update({"Authorization": f"Bearer {cfg['servidor']['token']}"})
    ev.guardar_de_llamada(cfg.carpeta, _pcm(), "hola")
    assert ev.lista_llamadas(cfg.carpeta) == []  # sin activar no se guarda nada
    ev.activar(cfg.carpeta, True)
    ev.guardar_de_llamada(cfg.carpeta, _pcm(), "busca en google kit")
    ll = cliente.get("/voz/entreno/llamadas").json()["frases"]
    assert len(ll) == 1 and ll[0]["whisper"] == "busca en google kit"
    c = cliente.post("/voz/entreno/corregir", json={"archivo": ll[0]["archivo"], "texto": "busca en Google Keep"})
    assert c.json()["texto"] == "busca en Google Keep"
    entreno, prueba = ev.datos(cfg.carpeta)
    assert len(entreno) + len(prueba) == 1
    assert cliente.get("/voz/entreno").json()["llamadas_corregidas"] == 1


def test_whisper_no_guarda_voces_de_otros(tmp_path, monkeypatch):
    from cerebro.voz import Whisper
    import asyncio
    w = Whisper({}, carpeta=tmp_path)
    ev.activar(tmp_path, True)
    monkeypatch.setattr(w, "_transcribir", lambda *a, **k: "hola que tal")
    monkeypatch.setattr(w, "precargar", lambda: asyncio.sleep(0))
    asyncio.run(w.transcribir(_pcm(2.5), idioma=None))  # nota de voz de otra persona
    assert not list((tmp_path / "voz_muestras").glob("*.wav")) if (tmp_path / "voz_muestras").exists() else True
    assert ev.lista_llamadas(tmp_path) == []
    asyncio.run(w.transcribir(_pcm(2.5)))  # tu voz en una llamada
    assert len(ev.lista_llamadas(tmp_path)) == 1


def test_prueba_fija_uno_de_cada_cinco(tmp_path):
    fr = [{"id": f"x{i}", "texto": f"frase numero {i} de prueba", "origen": "t"} for i in range(100)]
    ev.poner_guion(tmp_path, fr)
    for f in fr:
        ev._wav(ev.base(tmp_path) / "grab" / f"{f['id']}.wav", _pcm(0.7))
    entreno, prueba = ev.datos(tmp_path)
    assert len(entreno) + len(prueba) == 100 and 8 <= len(prueba) <= 35
    assert ev.datos(tmp_path)[1] == prueba  # siempre las mismas

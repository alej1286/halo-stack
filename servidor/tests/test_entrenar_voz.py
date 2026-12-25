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


def test_solo_las_que_salen_mal(tmp_path):
    class Seg:
        def __init__(self, t):
            self.text = t

    class Modelo:
        def transcribe(self, audio, **k):
            # la de "Carla" la entiende mal; las demas bien
            return iter([Seg(Modelo.siguiente.pop(0))]), None

    class W:
        def _cargar(self):
            return Modelo()

        def _prompt(self):
            return ""

    class E:
        whisper = W()
        cfg = {"voz": {"whisper": "x"}}

    fr = [{"id": "a1", "texto": "Llama a Carla mañana", "origen": "t"},
          {"id": "a2", "texto": "Revisa el correo de hoy", "origen": "t"}]
    ev.poner_guion(tmp_path, fr)
    for f in fr:
        ev._wav(ev.base(tmp_path) / "grab" / f"{f['id']}.wav", _pcm(1.0))
    Modelo.siguiente = ["Llama a Carlos mañana", "Revisa el correo de hoy"]
    r = ev._revisar(E(), tmp_path)
    assert r == {"revisadas": 2, "malas": 1}
    m = ev.malas(tmp_path)
    assert len(m) == 1 and m[0]["id"] == "a1" and m[0]["oido"] == "Llama a Carlos mañana"
    ev.actualizar_revision(tmp_path, "a1", "Llama a Carla mañana")  # la regrabo y ya la entiende
    assert ev.malas(tmp_path) == []
    ev.actualizar_revision(tmp_path, "a2", "Revisa el corre de hoy")
    assert [x["id"] for x in ev.malas(tmp_path)] == ["a2"]
    ev.marcar_bien(tmp_path, "a2")
    assert ev.malas(tmp_path) == []
    ev.cambiar_texto(tmp_path, "a1", "Llama a Carla pasado mañana")
    assert next(f for f in ev.guion(tmp_path) if f["id"] == "a1")["texto"] == "Llama a Carla pasado mañana"


def test_llamadas_dudosas(tmp_path):
    ev.activar(tmp_path, True)
    ev.guardar_de_llamada(tmp_path, _pcm(), "hola que tal", 0.9)
    time.sleep(0.01)
    ev.guardar_de_llamada(tmp_path, _pcm(), "busca en google kit", 0.3)
    time.sleep(0.01)
    ev.guardar_de_llamada(tmp_path, _pcm(), "", 0.8)
    d = ev.lista_llamadas(tmp_path, solo_dudosas=True)
    assert [x["whisper"] for x in d] == ["", "busca en google kit"]
    ev.corregir(tmp_path, d[1]["archivo"], "busca en Google Keep")
    assert len(ev.lista_llamadas(tmp_path, solo_dudosas=True)) == 1


def test_barra_de_progreso(tmp_path):
    assert ev.progreso(tmp_path) is None
    ev.ESTADO.update(entrenando=True, fase="entrenando (unos 15 a 30 minutos)")
    try:
        ev._escribir(ev.base(tmp_path) / "progreso.json", {"fraccion": 0.5, "texto": "vuelta 2 de 4", "falta_s": 300})
        p = ev.progreso(tmp_path)
        assert 0.4 < p["fraccion"] < 0.5 and p["texto"] == "vuelta 2 de 4" and p["falta_s"] == 450
        ev.ESTADO.update(fase="comparando con el actual", desde_fase=time.time())
        assert 0.85 <= ev.progreso(tmp_path)["fraccion"] < 0.93
    finally:
        ev.ESTADO.update(entrenando=False, fase="")


def test_refuerzo_para_palabra_que_sale_mal(tmp_path):
    import asyncio
    import json as _json
    fr = [{"id": "z1", "texto": "Cuanto tiempo llevo yo esperando mis lentes", "origen": "t"}]
    ev.poner_guion(tmp_path, fr)
    ev._wav(ev.base(tmp_path) / "grab" / "z1.wav", _pcm(1.0))
    ev._escribir(ev.base(tmp_path) / "revision.json", {"cuando": 1, "malas": {"z1": {
        "texto": fr[0]["texto"], "oido": "Cuanto tiempo llego yo esperando mis lentes", "wer": 12.5}}})
    c = ev.confusiones(tmp_path)
    assert c[0]["palabra"] == "llevo" and c[0]["oida"] == "llego"

    class A:
        async def completar(self, prompt, **k):
            assert "llevo" in prompt and "llego" in prompt
            return _json.dumps({"frases": ["Llevo una hora esperando el bus", "¿Cuánto llevo pagado este mes?",
                                           "Hoy llego tarde a casa", "Llevo 123456789 en la cuenta"]})

    class E:
        asistente = A()

        class cfg:
            carpeta = tmp_path
    r = asyncio.run(ev.refuerzo(E()))
    assert r["agregadas"] == 2  # sin "llevo" o con numeros largos no entran
    g = ev.guion(tmp_path)
    assert g[0]["origen"] == "refuerzo" and ev.palabras_extra(tmp_path) == ["llevo"]
    assert ev.estado(tmp_path)["siguiente"]["origen"] == "refuerzo"


def test_criterio_para_cambiar_y_peso(tmp_path):
    # ya casi perfecto en las de prueba: igual se cambia si arregla frases que salian mal sin empeorar
    assert ev._gana({"wer_actual": 0.35, "wer_nuevo": 0.6, "dificiles_actual": 7, "dificiles_nuevo": 1})
    assert not ev._gana({"wer_actual": 0.35, "wer_nuevo": 1.16, "dificiles_actual": 7, "dificiles_nuevo": 0})
    assert not ev._gana({"wer_actual": 0.35, "wer_nuevo": 0.35, "dificiles_actual": 2, "dificiles_nuevo": 2})
    assert ev._gana({"wer_actual": 13.6, "wer_nuevo": 3.5})
    fr = [{"id": "r1", "texto": "Llevo una hora aqui", "origen": "refuerzo"}, {"id": "n1", "texto": "hola que tal", "origen": "t"}]
    ev.poner_guion(tmp_path, fr)
    e = [{"clave": "r1", "wav": "x", "texto": "a"}, {"clave": "n1", "wav": "y", "texto": "b"}]
    assert len(ev._con_peso(tmp_path, e)) == 4

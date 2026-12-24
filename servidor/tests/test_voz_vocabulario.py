from pathlib import Path

from cerebro.voz import Whisper, TASA


def test_palabras_clave_primero_lo_tuyo_y_sin_repetir(tmp_path):
    w = Whisper({}, vocabulario=lambda: ["Pedro Ruiz", "Carla", "uscis"], carpeta=tmp_path)
    claves = w._palabras_clave()
    assert claves.startswith("Pedro Ruiz, Carla, uscis") and "I-589" in claves and claves.count("USCIS") == 0


def test_guarda_las_ultimas_frases(tmp_path):
    w = Whisper({}, carpeta=tmp_path)
    for i in range(3):
        w._guardar_muestra(b"\x00\x01" * TASA, f"frase {i}")
    d = Path(tmp_path) / "voz_muestras"
    assert len(list(d.glob("*.wav"))) >= 1 and any("frase" in f.read_text() for f in d.glob("*.txt"))
    w2 = Whisper({"guardar_muestras": False}, carpeta=tmp_path / "otro")
    w2._guardar_muestra(b"\x00\x01" * TASA, "x")
    assert not (tmp_path / "otro" / "voz_muestras").exists()


def test_vocabulario_va_en_el_prompt_y_no_como_hotwords(tmp_path, monkeypatch):
    # prompt + hotwords juntos cortaban la frase a la mitad: todo debe ir en una sola pista
    w = Whisper({}, nombres=lambda: ["Ana Gil"], vocabulario=lambda: ["Pedro Ruiz"], carpeta=tmp_path)
    p = w._prompt()
    assert "Pedro Ruiz" in p and "Ana Gil" in p and "USCIS" in p and len(p) < 700
    vistos = {}
    monkeypatch.setattr(w, "_transcribir", lambda a, pr, i, c: vistos.update(c=c) or "hola")
    monkeypatch.setattr(w, "precargar", lambda: __import__("asyncio").sleep(0))
    import asyncio
    import numpy as np
    pcm = (np.sin(np.arange(TASA) / 5) * 8000).astype(np.int16).tobytes()
    asyncio.run(w.transcribir(pcm))
    assert vistos["c"] == ""


def test_comparar_whisper_mide_igual_numeros_y_siglas():
    from cerebro.comparar_whisper import acierta, wer
    assert wer("a las diez sobre el I-765", "a las 10 sobre el I 765") == 0.0
    assert acierta("Home Depot", "pasa por el home depot de bird road") and not acierta("USCIS", "la pagina de UCIS")

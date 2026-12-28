"""Silencio que Whisper convertia en palabras, la barra de carga de modelos y la ruta rapida en llamada."""
import time

import numpy as np

from cerebro import cargas, selector, voz

TASA = voz.TASA


def _ruido(seg, nivel):
    rng = np.random.default_rng(1)
    return (rng.standard_normal(int(TASA * seg)) * nivel / 32768).astype(np.float32)


def _voz(seg, nivel=5000):
    t = np.arange(int(TASA * seg)) / TASA
    return (np.sin(2 * np.pi * 180 * t) * nivel / 32768).astype(np.float32)


def test_energia_separa_silencio_de_voz():
    nivel, con_voz = voz.energia(_ruido(2.0, 60))
    assert nivel < voz.NIVEL_MINIMO and con_voz == 0
    audio = np.concatenate([_ruido(1.0, 60), _voz(1.2), _ruido(0.5, 60)])
    nivel, con_voz = voz.energia(audio)
    assert nivel > voz.NIVEL_MINIMO and 1.0 <= con_voz <= 1.3
    golpe = np.concatenate([_ruido(1.0, 60), _voz(0.12), _ruido(1.0, 60)])
    assert voz.energia(golpe)[1] < voz.VOZ_MINIMA_S


class _Seg:
    def __init__(self, texto):
        self.text, self.no_speech_prob, self.avg_logprob = texto, 0.1, -0.3


class _Modelo:
    def __init__(self, texto):
        self.texto = texto

    def transcribe(self, *a, **k):
        return [_Seg(self.texto)], None

    def detect_language(self, audio):
        return None, None, [("es", 0.9)]


def _w(texto):
    w = voz.Whisper.__new__(voz.Whisper)
    w.cfg = {"idioma": "es"}
    w._m = _Modelo(texto)
    w._seguridad = 0.0
    return w


def test_silencio_y_golpes_no_se_vuelven_palabras():
    assert _w("¿Qué?")._transcribir(_ruido(2.3, 60), "") == ""  # silencio: ni se transcribe
    golpe = np.concatenate([_ruido(1.0, 60), _voz(0.15), _ruido(1.0, 60)])
    assert _w("Gracias.")._transcribir(golpe, "") == ""  # una palabra con un golpe de sonido
    frase = np.concatenate([_ruido(0.5, 60), _voz(1.5), _ruido(0.5, 60)])
    assert _w("¿Dónde trabajo?")._transcribir(frase, "") == "¿Dónde trabajo?"
    assert _w("Sí")._transcribir(np.concatenate([_voz(0.5), _ruido(0.4, 60)]), "") == "Sí"  # un "sí" de verdad
    # las notas de voz de otras personas (idioma None) no pasan por este filtro: pueden venir bajas
    assert _w("Hola")._transcribir(_ruido(2.0, 60), "", idioma=None) == "Hola"


def test_barra_de_carga(tmp_path):
    cargas.configurar(tmp_path)
    cargas.empezar("local_moe")
    e = cargas.estado()
    assert e[0]["que"] == "local_moe" and 0 <= e[0]["progreso"] <= 0.95 and e[0]["faltan_s"] >= 1
    cargas._activas["local_moe"]["desde"] -= 30  # como si llevara 30 s
    cargas.terminar("local_moe")
    assert cargas.estado() == [] and 29 <= cargas.esperado("local_moe") <= 32  # la proxima vez estima con esto
    cargas.empezar("whisper")
    cargas._activas["whisper"]["desde"] = time.time() - 100  # tarda mas que lo normal: nunca llega a 100 %
    assert cargas.estado()[0]["progreso"] <= 0.95
    cargas.terminar("whisper", ok=False)


def test_llamada_rapida_para_charla_y_general():
    assert selector.ruta("charla", "llamada")[0] == "groq"
    assert selector.ruta("general", "llamada")[0] == "groq"
    assert selector.ruta("personal", "llamada")[0] == "claude_pro"  # lo tuyo sigue con Claude
    assert selector.ruta("complejo", "llamada")[0] == "claude_pro"

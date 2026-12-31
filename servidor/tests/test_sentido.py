import json

from cerebro import sentido


def test_reglas_fijas():
    assert "narra lo que va a hacer en vez de contestar" in sentido.reglas("x", "Déjame revisar tu correo.")
    assert "pide que repitas en vez de contestar" in sentido.reglas("x", "Perdona, se me fue la idea. ¿Me lo repites?")
    assert sentido.reglas("¿Cuánto debo?", "Debes $120 (actualizado a las 14:04).")
    assert not sentido.reglas("¿Qué hora es?", "Son las 3:05, a las 15:05.")
    assert sentido.reglas("Hola", "") == ["no contesto"]
    assert sentido.reglas("Hola", "¡Hola! ¿En qué te ayudo?") == []


def test_cargar_suma_los_tuyos_sin_repetir(tmp_path):
    (tmp_path / sentido.ARCHIVO).write_text(json.dumps([
        {"id": "x1", "pregunta": "¿A?", "debe": ["a"], "no_debe": []},
        {"id": "saludo", "pregunta": "duplicado"}]), encoding="utf-8")
    casos = sentido.cargar(tmp_path)
    assert [c["id"] for c in casos].count("saludo") == 1
    assert any(c["id"] == "x1" and c["origen"] == "tuyo" for c in casos)


def test_detecta_consejo_libre_y_una_cuenta():
    from cerebro.charla.patrones import PIDE_CONSEJO, PIDE_LIBRE, UNA_CUENTA
    assert PIDE_CONSEJO.search("Estoy cansado, ¿me recomiendas algo para dormir mejor?")
    assert PIDE_CONSEJO.search("¿Cómo puedo mejorar mi crédito?")
    assert not PIDE_CONSEJO.search("¿Cuándo se vence mi licencia?")
    assert PIDE_LIBRE.search("cuanto me sobra esta semana")
    assert not PIDE_LIBRE.search("cuanto debo en la amex")
    assert UNA_CUENTA.search("cuanto debo en la amex")
    assert not UNA_CUENTA.search("cuanto debo en total")


def test_solo_la_cuenta_que_pregunta():
    from cerebro.charla.patrones import solo_la_cuenta
    saldos = ("Saldos (actualizados hoy):\n- American Express Gold ...1001 [credit card]: 0.00 USD (debes 0.00 de un limite de 5,000.00)\n"
              "- American Express HYSA ...5630 [savings]: 13,000.00 USD\n- Chase Total ...2222 [checking]: 900.00 USD")
    r = solo_la_cuenta(saldos, "cuanto debo en la amex")
    assert "Gold" in r and "HYSA" not in r and "Chase" not in r
    assert solo_la_cuenta(saldos, "cuanto debo en total") == saldos

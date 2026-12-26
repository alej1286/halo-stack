

def test_cuenta_en_la_boveda_sin_modelo():
    from cerebro import atajos
    lista = [{"titulo": "Número de Seguro Social (Ramiro)", "categoria": "identidad"},
             {"titulo": "Número de Seguro Social (Marta Ruiz Pino)", "categoria": "identidad"},
             {"titulo": "Cuenta de ahorro Springfield", "categoria": "cuenta"}]
    r = atajos.boveda_cuantos("¿Cuántos números de seguro social tengo guardados?", lista)
    assert r.startswith("Tienes 2 números de seguro social guardados") and "Ramiro" in r
    assert atajos.boveda_cuantos("cuantas cuentas tengo guardadas", lista).startswith("Tienes 1 cuenta guardada")
    assert atajos.boveda_cuantos("cuantas tarjetas hay en la bóveda", lista) == "No tienes tarjetas guardadas en la bóveda."
    assert atajos.boveda_cuantos("cuantos hijos tengo", lista) is None
    assert atajos.boveda_cuantos("cual es mi seguro social", lista) is None


def test_no_chocan_datos_de_otra_persona_ni_del_pasado():
    from cerebro import contradicciones as c
    viejo = {"id": 1, "texto": "El teléfono del usuario es (786) 111-2222 (consta desde 2021 hasta agosto de 2025)."}
    otro = {"id": 2, "texto": "El número de teléfono de Ramiro Perez (305) 333-4444 aparece como contacto del usuario."}
    hoy = {"id": 3, "texto": "El teléfono del usuario es (305) 999-0000."}
    otro_hoy = {"id": 4, "texto": "El número de teléfono del usuario es (954) 777-1111."}
    assert c._quien(otro["texto"]) == "ramiro perez"
    assert c.candidatos([viejo, hoy], set()) == []
    assert [(a["id"], b["id"]) for a, b, _ in c.candidatos([otro, hoy, otro_hoy], set())] == [(3, 4)]

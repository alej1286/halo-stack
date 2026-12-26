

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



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


def test_llamada_no_espera_callada_mas_del_tope():
    import asyncio
    from cerebro.servidor import con_tope_de_llamada

    avisos = []

    async def avisar(texto, titulo, urgente=False):
        avisos.append((titulo, texto))

    async def lento():
        yield {"t": "delta", "texto": "Dame un segundo. "}
        await asyncio.sleep(0.4)
        yield {"t": "delta", "texto": "Tu cita es el lunes."}
        yield {"t": "fin", "texto": "Tu cita es el lunes."}

    async def rapido():
        yield {"t": "delta", "texto": "Si."}
        await asyncio.sleep(0.3)
        yield {"t": "fin", "texto": "Si, claro."}

    async def correr(gen):
        out = [e async for e in con_tope_de_llamada(gen, "¿cuando es mi cita?", avisar, tope=0.15)]
        await asyncio.sleep(0.6)
        return out

    out = asyncio.run(correr(lento()))
    assert out[-1]["t"] == "fin" and "por mensaje" in out[-1]["texto"]
    assert avisos and "Tu cita es el lunes." in avisos[0][1]
    avisos.clear()
    out = asyncio.run(correr(rapido()))  # ya empezo a responder: no se corta aunque pase el tope
    assert out[-1] == {"t": "fin", "texto": "Si, claro."} and not avisos


def test_pagos_plazos_y_fichas_al_instante():
    from datetime import date
    from cerebro import atajos
    rec = [{"texto": "El usuario paga el préstamo de Springfield Bank el día 28 de cada mes."},
           {"texto": "La cita de biometría es el 30/12/2026 en Springfield."}]
    hoy = date(2026, 12, 26)
    r = atajos.proximos("¿Qué pagos tengo esta semana?", rec, hoy)
    assert r.startswith("En los próximos 7 días tienes una: lunes 28/12: Paga el préstamo")
    assert atajos.proximos("¿qué tengo que pagar hoy?", rec, hoy) == "En lo que tengo anotado no hay pagos para hoy."
    assert "30/12" in atajos.proximos("que citas tengo la semana que viene", rec, hoy)
    assert atajos.proximos("que hora es", rec, hoy) is None
    fichas = [{"sujeto": "Dr. Ramiro Pérez", "campo": "telefono", "valor": "(305) 555-0101", "estado": "aceptada",
               "fuente": "https://clinica-springfield.com/equipo"},
              {"sujeto": "Ramiro Gómez", "campo": "telefono", "valor": "(305) 555-0199", "estado": "aceptada",
               "fuente": "https://ejemplo.com"}]
    assert atajos.ficha("¿Cuál es el teléfono del Dr. Ramiro Pérez?", fichas).startswith(
        "El teléfono de Dr. Ramiro Pérez es (305) 555-0101 (según clinica-springfield.com)")
    assert atajos.ficha("teléfono de Ramiro", fichas) is None  # dos Ramiros: no se adivina
    assert atajos.ficha("teléfono de mi esposa", fichas) is None

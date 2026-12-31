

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
    from cerebro.tope_llamada import con_tope_de_llamada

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


def test_pago_estimado_por_el_ultimo_cobro():
    from datetime import date
    from cerebro import atajos
    rec = [{"texto": "En diciembre de 2026 el usuario paga el préstamo de Springfield CU del carro: 245.10 dólares el "
                     "1/12/2026 (correo de Springfield CU)."}]
    r = atajos.proximos("¿Qué pagos tengo esta semana?", rec, date(2026, 12, 26))
    assert r.startswith("No tengo anotado un pago con fecha fija en los próximos 7 días, pero por la fecha del último "
                        "cobro probablemente toca: viernes 1/1: Paga el préstamo de Springfield CU")
    assert "(correo" not in r


def test_busqueda_no_pierde_la_palabra_que_importa(tmp_path):
    import asyncio
    from cerebro.memoria import Memoria

    class SinVectores:
        nombre, ultimo_error = "x", None

        async def vectores(self, t, consulta=False):
            return None

    m = Memoria(tmp_path, SinVectores(), 1024)

    async def correr():
        await m.agregar("El contrato de arrendamiento de Springfield es por 12 meses con renta de 1,450 dólares.",
                        "usuario", fijo=True)
        for i in range(40):
            await m.agregar(f"Ramiro hizo un pago de {i} dólares el año pasado por el servicio {i}.", "usuario",
                            fijo=True)
        a = await m.buscar("¿Cuánto pago de renta en un año?", k=3)
        b = await m.buscar("cuanto pago de alquiler", k=3)  # sinonimo
        return a, b
    a, b = asyncio.run(correr())
    assert "arrendamiento" in a[0]["texto"] and "arrendamiento" in b[0]["texto"]


def test_sin_asteriscos_de_negrita():
    from cerebro.charla.filtros import SinNegritas
    f = SinNegritas()
    assert "".join(f.pasar(x) for x in ["Vence el *", "*30 de junio*", "* de 2027."]) + f.resto() == \
        "Vence el 30 de junio de 2027."
    f = SinNegritas()
    assert "".join(f.pasar(x) for x in ["2 * 3 = 6", " y *", " nada"]) + f.resto() == "2 * 3 = 6 y * nada"


def test_cuenta_a_la_vista_no_es_invento():
    from cerebro.verdad import numeros_sin_respaldo
    assert numeros_sin_respaldo("Pagas 17,400 dólares al año: 1,450 al mes por 12 meses.", "renta de 1,450") == []
    assert numeros_sin_respaldo("Pagas 25,000 dólares al año.", "renta de 1,450") == ["25,000"]


def test_pagos_fijos_salen_del_banco():
    import asyncio
    from datetime import date
    from cerebro import plazos as pl
    from cerebro.finanzas import _texto_pago_fijo, pagos_que_se_repiten
    movs = [{"fecha": "2026-10-02", "monto": 245.10, "nombre": "SPRINGFIELD CU ACH 1234", "categoria": "LOAN_PAYMENTS"},
            {"fecha": "2026-11-02", "monto": 245.10, "nombre": "Springfield CU ACH 5678", "categoria": "LOAN_PAYMENTS"},
            {"fecha": "2026-12-03", "monto": 245.10, "nombre": "SPRINGFIELD CU", "categoria": "LOAN_PAYMENTS"},
            {"fecha": "2026-11-05", "monto": 30, "nombre": "Cafe Marta", "categoria": "FOOD_AND_DRINK"},
            {"fecha": "2026-12-05", "monto": 31, "nombre": "Cafe Marta", "categoria": "FOOD_AND_DRINK"},
            {"fecha": "2026-11-03", "monto": 20, "nombre": "Tienda Ramiro", "categoria": "OTHER"},
            {"fecha": "2026-12-20", "monto": 90, "nombre": "Tienda Ramiro", "categoria": "OTHER"}]
    fijos = pagos_que_se_repiten(movs, date(2026, 12, 26))
    assert [(p["nombre"], p["dia"]) for p in fijos] == [("SPRINGFIELD CU", 2)]
    texto = _texto_pago_fijo(fijos[0])
    # el plazo sale con fecha segura (no estimada) y dicho sin la fuente entre parentesis
    lista = pl.proximos([{"texto": texto}], date(2026, 12, 26), 7)
    assert lista[0]["tipo"] == "pago" and lista[0]["fecha"] == date(2027, 1, 2)
    from cerebro import atajos
    r = atajos.formatear(lista, date(2026, 12, 26), "la semana que viene")
    assert r == "En la semana que viene tienes una: sábado 2/1: Paga a Springfield Cu unos 245.10 dólares."


def test_lo_ya_revisado_sale_al_instante(tmp_path):
    from cerebro import ya_revisado as yr
    yr.guardar(tmp_path, "¿Cuánto me falta del préstamo del carro?", "Te faltan 9,000 dólares.", "claude")
    assert yr.buscar(tmp_path, "cuanto me falta del prestamo del carro")["texto"] == "Te faltan 9,000 dólares."
    assert yr.buscar(tmp_path, "¿cuánto me falta del préstamo del carro? revísalo de nuevo") is None
    yr.guardar(tmp_path, "¿Qué correos nuevos tengo?", "Dos.", "claude")  # "nuevos": siempre se revisa
    assert yr.buscar(tmp_path, "¿Qué correos nuevos tengo?") is None
    yr.guardar(tmp_path, "manda el correo a Ramiro", "Listo.", "claude")  # una orden nunca se repite sola
    assert yr.buscar(tmp_path, "manda el correo a Ramiro") is None
    yr.olvidar(tmp_path)
    assert yr.buscar(tmp_path, "cuanto me falta del prestamo del carro") is None


def test_nombres_del_banco_como_persona():
    from cerebro.finanzas import nombre_humano
    assert nombre_humano("Online Payment 3145792 To SPRINGFIELD CREDIT UNION LOAN 12/02") == \
        "Springfield Credit Union (préstamo)"
    t = nombre_humano("CONSUMER ONLINE INTERNATIONAL WIRE A/C: BANCO DE RAMIRO SPRINGFIELD REF:/CCT/XX TAXID123 "
                      "TEL18095550101 TRN: 99ES 12/16")
    assert t == "transferencia internacional a Banco de Ramiro" and "TEL" not in t
    assert nombre_humano("CONSUMER ONLINE USD INTL WIRE FEE") == "cargo del banco por transferencia internacional"


def test_cuentas_encadenadas_no_son_invento():
    from cerebro.verdad import numeros_sin_respaldo
    ctx = "Cafe Marta 1.99, estado 3.50, prestamo 245.10, Springfield Bank 2,000.00"
    r = "Suman 250.59 dólares: 1.99, 3.50 y 245.10. Tienes 2,000.00, te quedan unos 1,749.41."
    assert numeros_sin_respaldo(r, ctx) == []
    assert numeros_sin_respaldo("Te quedan 5,000.00.", ctx) == ["5,000.00"]


def test_cargos_evitables_con_su_costo_al_anio():
    from datetime import date
    from cerebro.finanzas import cargos_evitables, texto_cargo
    movs = [{"fecha": f"2026-{m:02d}-09", "monto": 25, "nombre": "ONLINE INTL WIRE FEE",
             "categoria": "BANK_FEES"} for m in (10, 11, 12)]
    movs += [{"fecha": f"2026-{m:02d}-09", "monto": 300, "nombre": "INTERNATIONAL WIRE A/C: BANCO DE RAMIRO REF:/X",
              "categoria": "TRANSFER_OUT"} for m in (10, 11, 12)]
    movs += [{"fecha": f, "monto": 2.0, "nombre": "Paper Statement Fee", "categoria": "BANK_FEES"}
             for f in ("2026-09-20", "2026-10-20", "2026-11-20")]
    t = [texto_cargo(c) for c in cargos_evitables(movs, date(2026, 12, 26))]
    assert t[0].startswith("Cada transferencia internacional de 300.00 dólares te cuesta 25.00 de cargo (8.3 %)")
    assert "24.00 al año" in t[1] and "electrónicos" in t[1]


def test_respuesta_vaga_detectada():
    from cerebro.charla.patrones import NO_SE_SABE
    from cerebro.verdad import plano
    assert NO_SE_SABE.search(plano("No se dispone de la fecha de vencimiento en la información proporcionada.").lower())
    assert NO_SE_SABE.search(plano("Para conocer la fecha, consulte el documento.").lower())
    assert not NO_SE_SABE.search(plano("Vence el 30 de junio de 2027.").lower())


def test_escala_calibrada_por_modelo():
    from cerebro.embeddings import Embeddings
    e5 = Embeddings("fastembed:intfloat/multilingual-e5-large")
    assert abs(float(e5.escala(0.819)) - 0.30) < 1e-6  # lo correcto tipico
    assert float(e5.escala(0.973)) < 0.90  # dos datos distintos muy parecidos no son duplicado
    assert float(e5.escala(0.99)) > 0.90
    viejo = Embeddings("fastembed:sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    assert viejo.escala(0.5) == 0.5  # sin calibracion: igual


def test_pagos_con_el_formato_reescrito_por_el_mantenimiento():
    from datetime import date
    from cerebro import atajos
    rec = [{"texto": "El usuario paga a Springfield CU (préstamo) $245.10 cada mes, aproximadamente el día 2 "
                     "(movimientos: 01/10, 02/11, 02/12)."},
           {"texto": "El usuario paga a Ramiro Seguros unos 150.00 dólares cerca del día 28 de cada mes."}]
    r = atajos.proximos("¿Qué pagos tengo la semana que viene?", rec, date(2026, 12, 26))
    assert "aproximadamente." not in r and r.endswith("En total, unos 395.10 dólares.")


def test_examen_del_buscador(tmp_path):
    import asyncio
    import json
    from cerebro import examen_busqueda as eb
    assert eb._copia_demasiado("¿Dónde trabaja Ramiro en Springfield?", "Ramiro trabaja en Springfield Tools.")
    assert not eb._copia_demasiado("¿Quién le paga el sueldo a mi vecino?", "Ramiro trabaja en Springfield Tools.")
    (tmp_path / eb.ARCHIVO).write_text(json.dumps([{"pregunta": "a", "dato_id": 1, "dato": "x"},
                                                   {"pregunta": "b", "dato_id": 2, "dato": "y"}]), encoding="utf-8")

    class Mem:
        async def buscar_hibrido(self, q, k, pesos=None):
            assert pesos == {}  # el examen no cuenta como uso
            return ([{"id": 1, "texto": "x"}] if q == "a" else [{"id": 9, "texto": "otra cosa"}]), []
    r = asyncio.run(eb.tomar(Mem(), tmp_path))
    assert r["bien"] == 1 and r["pct"] == 50
    assert not eb.empeoro(eb.historial(tmp_path))  # menos de 10 preguntas: no avisa


def test_el_mantenimiento_no_reescribe_pagos_del_banco(tmp_path):
    import asyncio
    from cerebro.memoria import Memoria

    class SinVectores:
        nombre, ultimo_error = "x", None

        async def vectores(self, t, consulta=False):
            return None
    m = Memoria(tmp_path, SinVectores(), 1024)

    async def correr():
        rid = await m.agregar("El usuario paga a Springfield Cu unos 245.10 dólares cerca del día 2 de cada mes.",
                              "usuario", ref="movimientos del banco (Plaid)")
        auto = await m.editar(rid, "El usuario paga $245.10 cada mes, aproximadamente el día 2.", origen="auto")
        tuyo = await m.editar(rid, "El usuario paga a Springfield Cu 245.10 dólares el día 2.", origen="usuario")
        return auto, tuyo
    auto, tuyo = asyncio.run(correr())
    assert auto is False and tuyo is True


def test_examen_buscador_acepta_el_mismo_dato_repetido():
    from cerebro.examen_busqueda import _mismo_dato
    assert _mismo_dato("El usuario trabaja en Springfield Tools.", "El usuario trabaja en Springfield Tools.")
    assert not _mismo_dato("Ramiro vive en Springfield.", "El usuario trabaja en Springfield Tools desde 2023.")


def test_modelos_que_fallan_quedan_en_pausa(tmp_path, monkeypatch):
    import asyncio
    from cerebro import catalogo, proveedores, salud_modelos

    class Cfg:
        carpeta = tmp_path

        def proveedores_activos(self):
            return {"bueno": {"tipo": "openai", "nombre": "Modelo Ramiro", "modelo": "x"},
                    "malo": {"tipo": "openai", "nombre": "Modelo Marta", "modelo": "y"},
                    "local": {"tipo": "ollama"}}

    async def probar(p, modelo):
        return {"ok": True, "estado": "comprobado"} if modelo == "x" else {"ok": False, "estado": "sin_cupo_gratis"}
    monkeypatch.setattr(catalogo, "probar", probar)
    avisos = []

    async def avisar(texto, titulo):
        avisos.append((titulo, texto))
    d = asyncio.run(salud_modelos.revisar(Cfg(), avisar))
    assert proveedores.en_pausa("malo") and not proveedores.en_pausa("bueno") and "local" not in d["modelos"]
    assert avisos and "Modelo Marta: sin cupo" in avisos[0][1]
    avisos.clear()
    asyncio.run(salud_modelos.revisar(Cfg(), avisar))  # misma lista: no vuelve a avisar
    assert not avisos
    proveedores._PAUSA.pop("malo", None)


def test_ambiguas_fuera_del_examen_del_buscador():
    from cerebro.examen_busqueda import ambigua
    assert ambigua("¿Qué dice ese documento sobre la residencia?")
    assert not ambigua("¿Cuánto pago este mes de renta?")


def test_tope_fondo_de_dia_y_madrugada(tmp_path):
    from datetime import datetime
    from cerebro import tope_fondo as tf
    dia = datetime(2030, 5, 4, 14, 0)
    noche = datetime(2030, 5, 4, 3, 0)
    for _ in range(2):
        assert tf.puede(tmp_path, "gemini", 2, dia)
        tf.contar(tmp_path, "gemini", dia)
    assert not tf.puede(tmp_path, "gemini", 2, dia)      # de dia se acabo su tope de fondo
    assert tf.puede(tmp_path, "groq", 2, dia)            # cada modelo lleva su cuenta
    assert tf.puede(tmp_path, "gemini", 2, noche)        # de madrugada no hay tope
    tf.contar(tmp_path, "gemini", noche)
    assert tf.usados(tmp_path, "gemini", dia) == 2       # lo de madrugada no gasta el tope del dia
    assert tf.puede(tmp_path, "gemini", -1, dia)         # tope negativo: sin tope
    assert tf.usados(tmp_path, "gemini", datetime(2030, 5, 5, 9, 0)) == 0  # otro dia empieza de cero


def test_examen_a_mano_no_llama_al_modelo(tmp_path):
    import asyncio, json
    from cerebro import examen_busqueda as eb

    class Mem:
        def __init__(self):
            self.datos = [{"id": 1, "texto": "Ramiro vive en Springfield desde hace diez anos"}]

    viejas = [{"pregunta": "¿Donde vive Ramiro ahora?", "dato_id": 1, "dato": "x"},
              {"pregunta": "¿Cual era el dato borrado?", "dato_id": 99, "dato": "y"}]
    (tmp_path / eb.ARCHIVO).write_text(json.dumps(viejas), encoding="utf-8")
    orig = eb._elegibles
    eb._elegibles = lambda mem: [{"id": 1, "texto": "Ramiro vive en Springfield"},
                                 {"id": 2, "texto": "Marta Ruiz Pino trabaja en Springfield CU"}]
    try:
        r = asyncio.run(eb.generar(Mem(), None, tmp_path, cuantas=0))  # completar=None: si llamara, fallaria
    finally:
        eb._elegibles = orig
    assert [p["dato_id"] for p in r] == [1]  # limpio la del dato borrado y no armo nuevas


def test_gemini_sin_facturacion_no_recibe_tus_datos():
    from cerebro.config import entrena_con_datos
    from cerebro import selector
    url = "https://generativelanguage.googleapis.com/v1beta/openai"
    activos = {"gemini": {"url": url, "tipo": "openai"}, "gemini_rapido": {"url": url, "tipo": "openai",
               "clave_de": "gemini"}, "groq": {"url": "https://api.groq.com/openai/v1", "tipo": "openai"},
               "local": {"url": "http://127.0.0.1:8090", "tipo": "ollama"}}
    assert entrena_con_datos("gemini", activos) and entrena_con_datos("gemini_rapido", activos)
    assert not entrena_con_datos("groq", activos) and entrena_con_datos("zai_gratis", activos)
    assert "gemini" not in selector.alternativas("personal", activos)        # tus datos: no
    assert "gemini" in selector.alternativas("actual", activos)              # internet sin datos tuyos: si
    activos["gemini"]["facturacion_confirmada"] = True                       # confirmas la facturacion
    assert not entrena_con_datos("gemini_rapido", activos)                   # la clave es la misma
    assert "gemini" in selector.alternativas("personal", activos)


def test_estimado_de_costo(tmp_path):
    from cerebro import uso_modelos as um
    um.configurar(tmp_path)
    assert um.estimado(1.5, 7.5) == {"dias": 0}
    um.sumar_tokens("https://ejemplo.com/v1", "m", 1_000_000, 200_000)
    um.sumar_tokens("http://127.0.0.1:8090", "m", 5_000_000, 0)  # el local no cuenta
    e = um.estimado(1.5, 7.5)
    assert e["dias"] == 1 and e["tokens_dia"] == 1_000_000
    assert e["dolares_dia"] == round(0.8 * 1.5 + 0.2 * 7.5, 2) and e["dolares_mes"] == round(e["dolares_dia"] * 30, 2)


def test_la_doctora_de_un_familiar_no_es_familia():
    from cerebro.fichas import es_profesional
    assert es_profesional("Marta Ruiz Pino", "La dermatóloga del hijo Ramiro es la doctora Marta Ruiz Pino.")
    assert es_profesional("Marta Ruiz Pino", "Marta Ruiz Pino, la pediatra de mi hija, atiende en Springfield.")
    assert not es_profesional("Marta Ruiz Pino", "Mi hermana Marta Ruiz Pino es doctora en Springfield.")
    assert not es_profesional("Marta Ruiz Pino", "Marta Ruiz Pino vive en Springfield.")


def test_resumen_semana_con_costo(tmp_path):
    from cerebro import uso_modelos as um
    from cerebro.proactivo import Proactivo
    um.configurar(tmp_path)
    p = Proactivo.__new__(Proactivo)
    p.e = type("E", (), {"cfg": {"modelo": {"precio_referencia": {"nombre": "Modelo X", "entrada": 1.0,
                                                                  "salida": 5.0, "claude_pro_mes": 20}}}})()
    assert p._linea_costo() == ""            # sin dias contados no dice nada
    um._datos["historial"] = {f"2030-01-0{i}": {"entrada": 1_000_000, "salida": 100_000} for i in range(1, 8)}
    linea = p._linea_costo()
    assert "Modelo X" in linea and "~$45.0/mes" in linea and "7 días" in linea and "$20/mes" in linea


def test_ficha_no_toma_telefonos_de_otros_recuerdos():
    import asyncio, sqlite3, threading
    from cerebro.fichas import Fichas

    class Mem:
        db = sqlite3.connect(":memory:", check_same_thread=False)
        _lock = threading.RLock()
    Mem.db.execute("CREATE TABLE recuerdos (id INTEGER PRIMARY KEY, texto TEXT, usado REAL DEFAULT 0)")
    Mem.db.executemany("INSERT INTO recuerdos (texto) VALUES (?)", [
        ("La pediatra de Ramiro es la doctora Ana Ruiz Pino.",),
        ("El plomero viene la semana que viene, su telefono es 305-555-0142.",),   # "semana" contiene "ana"
        ("Mariana Lopez, telefono 305-555-0199.",)])                              # otra persona

    class H:
        async def ejecutar(self, nombre, args):
            return "No encontre contactos"
    f = Fichas.__new__(Fichas)
    f.mem, f.h = Mem(), H()
    sabido, tels, correos, completo = asyncio.run(f._sabido("Ana Ruiz Pino"))
    assert tels == set() and completo == "Ana Ruiz Pino" and "plomero" not in sabido


def test_ficha_sin_buscadores_no_cuenta_como_revisada():
    import asyncio
    from cerebro.fichas import Fichas
    f = Fichas.__new__(Fichas)
    marcados = []
    f._revisado = marcados.append

    async def sabido(nombre):
        return "Memoria:\n- La doctora Ana Ruiz Pino", set(), set(), "Ana Ruiz Pino"
    f._sabido = sabido

    class H:
        async def ejecutar(self, nombre, args):
            return "No hay correos" if nombre == "gmail_buscar" else "No encontre resultados."
    f.h = H()
    rep = asyncio.run(f.completar_uno("Ana Ruiz Pino"))
    assert "no respondieron" in rep["motivo"] and marcados == []


def test_fichas_propuestas_y_varias_direcciones():
    import sqlite3, threading
    from datetime import datetime
    from cerebro import fichas as fx
    f = fx.Fichas.__new__(fx.Fichas)

    class Mem:
        db = sqlite3.connect(":memory:", check_same_thread=False)
        _lock = threading.RLock()
    Mem.db.row_factory = sqlite3.Row
    Mem.db.executescript(fx.ESQUEMA)
    for v, est in (("Calle 1, Springfield", "propuesta"), ("Calle 2, Springfield", "propuesta"),
                   ("Clinica Sol", "aceptada")):
        Mem.db.execute("INSERT INTO fichas (sujeto, clave, campo, valor, fuente, cita, ancla, estado, creado) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", ("Marta Ruiz Pino", "marta ruiz pino",
                       "trabajo" if v == "Clinica Sol" else "direccion", v, "ejemplo.org", v, "nombre", est, 1.0))
    f.mem = Mem()
    # la pregunta no dice el nombre, pero el recuerdo hallado si
    t = f.para_el_modelo("¿Donde atiende la dermatologa?", "La dermatologa es la doctora Marta Ruiz Pino.")
    assert "Clinica Sol" in t and "Calle 1" in t and "Calle 2" in t
    assert t.count("PROPUESTA sin confirmar") == 2 and "hay 2 distintos" in t
    assert f.para_el_modelo("¿Donde atiende la dermatologa?", "") == ""
    assert fx.varios_valores([{"sujeto": "Marta", "propuestos": ["Dirección A (x)", "Dirección B (y)", "Cargo C"]}]) \
        == [("Marta", "direcciones", 2)]
    assert fx.hasta_la_madrugada(datetime(2030, 1, 1, 14, 0)) == 14 * 3600
    assert fx.hasta_la_madrugada(datetime(2030, 1, 1, 3, 0)) == 3600


def test_armonia_base_de_datos():
    import sqlite3
    from cerebro import armonia
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE recuerdos (id INTEGER PRIMARY KEY, texto TEXT, ref TEXT, vec BLOB, modelo_vec TEXT);
    CREATE TABLE entidades (id INTEGER PRIMARY KEY, nombre TEXT);
    CREATE TABLE relaciones (id INTEGER PRIMARY KEY, origen INT, tipo TEXT, destino INT, recuerdo INT);
    CREATE TABLE menciones (recuerdo INT, entidad INT);
    INSERT INTO recuerdos VALUES (1,'Ramiro vive en Springfield','chat',x'00','e5'),
                                 (2,'La cuenta es ‹B3›','documento',x'00','e5');
    INSERT INTO entidades VALUES (1,'Ramiro'),(2,'Springfield');
    INSERT INTO relaciones VALUES (1,1,'vive_en',2,1);
    INSERT INTO menciones VALUES (1,1);
    """)
    bien = {c["nombre"]: c["ok"] for c in armonia.revisar_bd(db, {3}, "e5")}
    assert all(bien.values()), bien
    db.executescript("""
    INSERT INTO recuerdos VALUES (3,'ramiro vive en springfield ',NULL,NULL,NULL);
    INSERT INTO relaciones VALUES (2,1,'trabaja_en',9,1);
    """)
    mal = {c["nombre"]: c["ok"] for c in armonia.revisar_bd(db, set(), "e5")}
    assert not mal["bd: cada dato con su fuente"] and not mal["bd: sin datos repetidos"]
    assert not mal["bd: todo con su vector (buscador)"] and not mal["bd: grafo sin piezas sueltas"]
    assert not mal["bd: marcadores de la bóveda válidos"]


def test_armonia_privacidad_y_registro(tmp_path):
    from cerebro import armonia
    url = "https://generativelanguage.googleapis.com/v1beta/openai"
    activos = {"claude_pro": {"tipo": "claude_code"}, "gemini": {"url": url, "tipo": "openai"},
               "groq": {"url": "https://api.groq.com/openai/v1", "tipo": "openai"},
               "local": {"url": "http://127.0.0.1:8090", "tipo": "ollama"}}
    assert armonia.revisar_privacidad(activos, activos)[0]["ok"]
    (tmp_path / "logs").mkdir()
    import time as _t
    hoy = _t.strftime("%Y-%m-%d %H:%M:%S")
    (tmp_path / "logs" / "cerebro.log").write_text(
        f"{hoy},1 INFO cerebro: listo\n{hoy},2 WARNING x 429 busy\n2000-01-01 00:00:00,1 ERROR viejo\n", "utf-8")
    assert armonia.errores_del_registro(tmp_path)[0]["ok"]
    with (tmp_path / "logs" / "cerebro.log").open("a", encoding="utf-8") as f:
        f.write(f"{hoy},3 ERROR cerebro: algo se rompio\n")
    assert not armonia.errores_del_registro(tmp_path)[0]["ok"]


def test_armonia_web_y_app_misma_version(tmp_path):
    import os
    from cerebro import armonia
    (tmp_path / "app").mkdir(); (tmp_path / "web").mkdir()
    (tmp_path / "app" / "HaloStack.apk").write_bytes(b"x")
    (tmp_path / "app" / "version.txt").write_text("7")
    js = tmp_path / "web" / "main.dart.js"
    js.write_text("x")
    os.utime(js, (1_000_000, 1_000_000))  # el zip trae la hora de compilacion: no cuenta
    cfg = {"memoria": {"hora_mantenimiento": 3}, "modelo": {}}
    r = {c["nombre"]: c for c in armonia.revisar_acuerdos(type("C", (dict,), {"datos": {}})(cfg), tmp_path)}
    assert r["acuerdo: web y app de la misma versión"]["ok"]


def test_hora_en_otra_ciudad_y_saldo():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from cerebro.charla.patrones import hora_o_fecha, pide_saldo, plano
    ahora = datetime(2030, 1, 10, 18, 30, tzinfo=ZoneInfo("America/New_York"))
    r = hora_o_fecha(plano("¿Qué hora es en Madrid ahora mismo?").lower(), ahora)
    assert r == "En Madrid son las 12:30 de la mañana (ya es mañana allá): 6 horas más que aquí."
    r = hora_o_fecha(plano("¿Qué hora es en La Habana?").lower(), ahora)
    assert r.startswith("En La Habana ")  # la diferencia depende de las reglas de horario de Cuba (tzdata)
    assert hora_o_fecha(plano("¿qué hora es en Springfield?").lower(), ahora) is None  # no la conoce: el modelo
    assert pide_saldo(plano("¿Cuánto tengo en el banco ahora?"))
    assert pide_saldo(plano("¿Me alcanza para la renta?"))
    assert not pide_saldo(plano("¿Qué tengo en el calendario mañana?"))


def test_abreviaturas_de_bancos_no_son_inventos():
    from cerebro.verdad import nombres_sin_respaldo
    ctx = "Saldos: - Moe Express Savings 1,000.00 USD - Bank of Springfield Checking 20.00 USD"
    assert nombres_sin_respaldo("Tienes 1,000 en Moex y 20 en BofS.", ctx) == []
    assert nombres_sin_respaldo("Tienes 1,000 en la cuenta de Pedro.", ctx) == ["Pedro"]
    assert nombres_sin_respaldo("Lo tiene en Moebius.", ctx) == ["Moebius"]


def test_agenda_se_lee_antes_de_contestar():
    from datetime import datetime
    from cerebro.charla.patrones import PIDE_AGENDA, plano, rango_agenda
    sab = datetime(2030, 1, 5, 18, 0)  # sabado
    assert PIDE_AGENDA.search(plano("¿Qué tengo en el calendario mañana?").lower())
    assert PIDE_AGENDA.search(plano("¿qué tengo hoy?").lower())
    assert not PIDE_AGENDA.search(plano("¿Cuánto tengo en el banco?").lower())
    assert rango_agenda(plano("¿Qué tengo mañana?"), sab) == (datetime(2030, 1, 6), 1)
    assert rango_agenda(plano("¿Qué tengo el lunes?"), sab) == (datetime(2030, 1, 7), 1)
    assert rango_agenda(plano("¿Qué tengo pasado mañana?"), sab) == (datetime(2030, 1, 7), 1)
    assert rango_agenda(plano("¿Qué citas tengo la semana que viene?"), sab) == (datetime(2030, 1, 7), 7)
    assert rango_agenda(plano("¿Cuándo es mi cita con el abogado?"), sab) == (datetime(2030, 1, 5), 7)


def test_anclas_repetidos_con_otras_palabras():
    from cerebro import anclas
    viejo = "Marta Ruiz Pino, esposa de Ramiro, nacio el 02/10/1990 en Springfield y es estilista."
    assert anclas.no_aporta("Marta Ruiz Pino nacio el 2 de octubre de 1990.", [viejo])
    assert not anclas.no_aporta("Marta Ruiz Pino se mudo a Shelbyville el 02/10/2020.", [viejo])
    # una nota propia ("muy cara") no se pierde por compartir la direccion
    lista = "Propiedades anotadas: 742 Evergreen Terrace, Springfield 12345; 19 Plympton St, Springfield 12346."
    assert not anclas.no_aporta("La casa de 742 Evergreen Terrace, Springfield 12345 es muy cara y no bajara.", [lista])
    # juntar anclas de varios recuerdos no vale
    assert not anclas.no_aporta("Ramiro pago 1,450 el 05/03/2030 a Moe.",
                                ["Ramiro pago 1,450 de renta.", "El 05/03/2030 Moe abrio su bar."])
    # fecha leida al reves (documento de EE. UU. mes/dia)
    assert anclas.fecha_al_reves("Ramiro entro por Springfield el 09/08/2021.",
                                 ["Ramiro llego el 08/09/2021."]) == (9, 8, 2021)
    assert anclas.fecha_al_reves("Ramiro llego el 08/09/2021.", ["Ramiro llego el 08/09/2021."]) is None


def test_reglas_nuevas_al_guardar():
    from cerebro import reglas
    assert reglas.revisar("{'fecha': 'Fri, 25 Dec', 'detalle': 'Moe confirmo la cita'}", "fuente")[0] is None
    assert reglas.revisar("El 03/12/2030 Springfield CU envio una oferta de APR de introduccion bajo.", "fuente")[0] is None
    assert reglas.revisar("Se reporto un tiroteo en Springfield con un herido (WhatsApp de Noticias).", "fuente")[0] is None
    assert reglas.revisar("Moe es el jefe de Ramiro (Memoria del usuario).", "fuente")[0] is None
    t, conf, _ = reglas.revisar("Junio 2019-presente: Ramiro vive en 742 Evergreen Terrace con su tio.", "archivo")
    assert t and conf == reglas.POR_CONFIRMAR
    t, conf, _ = reglas.revisar("Ramiro tuvo una cita con el oficial y se presento el 10/09/2021.", "archivo")
    assert conf == reglas.CONFIRMADO  # "se presento" no es "presente"
    assert reglas.revisar("Lo que yo dije: la oferta es buena.", "usuario")[0]  # lo tuyo no se filtra


def test_hechos_como_objeto_y_fuente_concreta():
    from cerebro.charla.utiles import ref_concreta, texto_de_hecho
    assert texto_de_hecho({"fecha": "25/12/2030", "detalle": "Moe confirmo la reparacion"}) == \
        "Moe confirmo la reparacion (25/12/2030)"
    assert texto_de_hecho(["x"]) == ""
    fuentes = [("gmail_buscar", "- id 1a: de Moe <m@x.org> | Reparacion del aire | Fri, 25 Dec\n  Moe confirma el lunes"),
               ("tareas_ver", "- Comprar pan")]
    assert ref_concreta("Moe confirmo la reparacion del aire para el lunes.", fuentes) == "correo: Reparacion del aire"
    assert ref_concreta("Moe confirmo.", [("gmail_leer|Cita del lunes", "Moe confirmo")]) == "correo: Cita del lunes"


def test_habitos_sin_repetir_ni_banales():
    from cerebro import habitos
    ya = ["El usuario suele pedir informacion sobre su pedido de la tienda."]
    assert habitos.ya_esta("El usuario suele consultar sobre el estado de su pedido y la entrega.", ya)
    assert not habitos.ya_esta("El usuario suele preguntar por el precio del bitcoin.", ya)
    assert habitos.es_banal("El usuario suele preguntar si el asistente puede oirlo.")
    assert habitos.es_banal("El usuario suele realizar cálculos matemáticos rápidos.")


def test_copias_de_notas_en_la_boveda():
    from cerebro import importar_keep

    class B:
        notas = {1: ("Nota de Keep: Receta", "Sopa de tomate\\n2 tazas"), 2: ("Nota de Keep: Receta", "Sopa de tomate\\n2 tazas "),
                 3: ("Nota de Keep: Receta", "Otra receta distinta de lentejas con zanahoria"),
                 4: ("Nota de Keep: Lista", "leche y pan")}

        def lista(self):
            return [{"id": i, "titulo": t, "categoria": "nota"} for i, (t, _) in sorted(self.notas.items(), reverse=True)]

        def valor(self, i):
            return self.notas[i][1]
    r = importar_keep.copias_repetidas(B())
    assert r == [{"id": 1, "titulo": "Nota de Keep: Receta", "queda": 2}]
    assert importar_keep.copias_de(B(), "Nota de Keep: Receta", "Sopa de tomate 2 tazas") == [2, 1]


def test_memoria_no_guarda_lo_mismo_con_otras_palabras_y_limpieza(tmp_path):
    import asyncio
    from cerebro.embeddings import Embeddings
    from cerebro.memoria import Memoria
    from cerebro import limpieza
    mem = Memoria(tmp_path, Embeddings("prueba:hash"))

    async def todo():
        a = await mem.agregar("Marta Ruiz Pino, esposa de Ramiro, nacio el 02/10/1990 en Springfield.", "archivo",
                              fuente="Marta Ruiz Pino, esposa de Ramiro, nacio el 02/10/1990 en Springfield.",
                              ref="documento: acta")
        b = await mem.agregar("Marta Ruiz Pino, esposa de Ramiro, nacio el 02/10/1990.", "archivo",
                              fuente="Marta Ruiz Pino, esposa de Ramiro, nacio el 02/10/1990.", ref="documento: otra")
        c = await mem.agregar("Marta Ruiz Pino, esposa de Ramiro, nacio el 10/02/1990 en Springfield.", "archivo",
                              fuente="Marta Ruiz Pino, esposa de Ramiro, nacio el 10/02/1990 en Springfield.",
                              ref="documento: formulario")
        return a, b, c
    a, b, c = asyncio.run(todo())
    assert a and b is None  # la segunda no aporta nada: no se guarda
    conf = mem.db.execute("SELECT confianza FROM recuerdos WHERE id=?", (c,)).fetchone()[0]
    assert conf == "por_confirmar"  # la fecha con dia y mes cambiados queda por confirmar
    # lo que ya estaba repetido se limpia con las mismas reglas (sin tocar lo del usuario)
    with mem._lock:
        mem.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen, ref) VALUES (1,1,?, 'fuente', ?)",
                       ("Se reporto un tiroteo en Springfield con un herido (WhatsApp de Noticias).", "aviso: x"))
    r = limpieza.proponer(mem)
    assert any(x["accion"] == "borrar" and "duradero" in x["motivo"] for x in r["acciones"])
    hecho = limpieza.aplicar(mem, r["acciones"])
    assert hecho["borrados"] >= 1
    # no se borra (regla del usuario): queda guardado pero fuera de las busquedas
    assert not mem.db.execute("SELECT 1 FROM recuerdos WHERE texto LIKE '%tiroteo%' AND coalesce(clase,'')!='oculto'"
                              ).fetchone()
    assert mem.db.execute("SELECT 1 FROM recuerdos WHERE texto LIKE '%tiroteo%' AND clase='oculto'").fetchone()


def test_fechas_de_formularios_de_eeuu_y_otras_ia():
    from cerebro import anclas, reglas
    fuente = ("c. List each entry into the U.S. beginning with your most recent entry. List date (mm/dd/yyyy), place, "
              "and your status for each entry. Date 09/08/2021 Place Springfield TX Status of the applicant")
    assert anclas.fechas_de_eeuu("El 09/08/2021 Ramiro entro por Springfield.", fuente) == \
        "El 8 de septiembre de 2021 Ramiro entro por Springfield."
    # en un documento en espanol se queda como esta (dia/mes)
    assert anclas.fechas_de_eeuu("El 09/08/2021 Ramiro firmo.", "El dia 09/08/2021 firmo el contrato de la casa") == \
        "El 09/08/2021 Ramiro firmo."
    # si no esta copiada tal cual del documento, el modelo ya la convirtio: no se toca
    assert anclas.fechas_de_eeuu("El 08/09/2021 Ramiro entro.", fuente) == "El 08/09/2021 Ramiro entro."
    assert reglas.revisar("Moe Health envio el 25/12/2030 correos para verificar la cuenta de Ramiro.", "fuente")[0] is None
    assert reglas.revisar("Ramiro realizo pagos a la tarjeta Moe los dias 04/12 y 08/12.", "fuente")[0] is None
    t, conf, _ = reglas.revisar("Muse informo que Ramiro tiene cita el lunes con Moe.", "fuente")
    assert t and conf == reglas.POR_CONFIRMAR


def test_limpieza_corregir_y_confirmar(tmp_path):
    from cerebro.embeddings import Embeddings
    from cerebro.memoria import Memoria
    from cerebro import limpieza
    mem = Memoria(tmp_path, Embeddings("prueba:hash"))
    with mem._lock:
        a = mem.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen, ref, confianza) VALUES "
                           "(1,1,'El 09/10/2021 Ramiro recibio la orden de Moe.','archivo','documento: x',"
                           "'por_confirmar')").lastrowid
        b = mem.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen, ref, confianza) VALUES "
                           "(1,1,'Ramiro recibio un deposito de 1,200 el 09/12/2030.','fuente','investigacion',"
                           "'por_confirmar')").lastrowid
    r = limpieza.aplicar(mem, [{"id": a, "accion": "corregir", "texto": "El 10/09/2021 Ramiro recibio la orden de Moe.",
                                "motivo": "fecha mes/dia del formulario"},
                               {"id": b, "accion": "confirmar_fuente", "ref": "movimientos del banco (Plaid)"}])
    assert r["corregidos"] == 2
    f = mem.db.execute("SELECT texto, origen, confianza FROM recuerdos WHERE id=?", (a,)).fetchone()
    assert tuple(f) == ("El 10/09/2021 Ramiro recibio la orden de Moe.", "archivo", "confirmado")
    assert mem.db.execute("SELECT ref, confianza FROM recuerdos WHERE id=?", (b,)).fetchone()[0] == \
        "movimientos del banco (Plaid)"


def test_investigar_pone_la_fuente_real():
    from cerebro.charla.utiles import bloques_de_pruebas, ref_concreta
    pruebas = ("Moe Szyslak\nRECUERDO QUE HAY QUE ACLARAR:\nx\n\nCORREOS ENCONTRADOS:\n- id 1a: de Moe | Reparacion | Fri\n"
               "  Moe confirma\n\nCORREO 1a:\nDe: Moe <m@x.org>\nPara: Ramiro\nFecha: Fri\nAsunto: Reparacion del aire\n\n"
               "Moe confirma que el tecnico viene el lunes\n\nCONTACTOS:\n- Moe Szyslak: +1 555 0100")
    b = bloques_de_pruebas(pruebas)
    assert [n for n, _ in b] == ["gmail_buscar", "gmail_leer|Reparacion del aire", "contactos_buscar"]
    assert ref_concreta("Moe confirmo que el tecnico viene el lunes.", b) == "correo: Reparacion del aire"
    assert ref_concreta("Moe Szyslak tiene el telefono +1 555 0100.", b).startswith("contactos")


def test_pregunta_general_no_es_sobre_ti():
    from cerebro.charla.patrones import TUYO, plano
    assert not TUYO.search(plano("¿Cuál es la capital de Australia?").lower())
    assert TUYO.search(plano("¿Dónde trabajo?").lower()) and TUYO.search(plano("¿Cuánto debo?").lower())


def test_tema_de_noticias():
    from cerebro.herramientas import tema_de_noticias
    assert tema_de_noticias("¿Qué noticias hay hoy de tecnología?") == "tecnología"
    assert tema_de_noticias("dame las últimas noticias") == "noticias de hoy"
    assert tema_de_noticias("noticias sobre Springfield") == "Springfield"


def test_titulares_rss():
    from cerebro.herramientas import titulares_rss
    xml = ("<rss><channel><item><title>Springfield estrena robot - Diario Moe</title><link>https://x.test/1</link>"
           "<pubDate>Sun, 27 Dec 2026 10:00:00 GMT</pubDate><source url='https://x.test'>Diario Moe</source></item>"
           "</channel></rss>")
    assert titulares_rss(xml) == [("Springfield estrena robot - Diario Moe", "Sun, 27 Dec 2026 · Diario Moe",
                                   "https://x.test/1")]


def test_comparar_rapidez():
    from cerebro.armonia import comparar_rapidez
    antes = {"preguntas": [{"pregunta": "¿Dónde trabajo?", "total_s": 4.0, "quien": "local", "respuesta": "x"}]}
    nueva = {"promedio_total_s": 5, "preguntas": [
        {"pregunta": "¿Dónde trabajo?", "total_s": 12.0, "quien": "local", "respuesta": "En Acme."},
        {"pregunta": "¿Qué pagos tengo esta semana?", "total_s": 0, "quien": "memoria",
         "respuesta": "En los próximos 7 días tienes 3: ..."},
        {"pregunta": "¿Me alcanza el dinero para los pagos de esta semana?", "total_s": 4, "quien": "claude",
         "respuesta": "Sí, de hoy al domingo no te toca ninguno."},
        {"pregunta": "¿Qué noticias hay?", "total_s": 6, "quien": "error", "respuesta": "timeout"}]}
    c = {x["nombre"]: x for x in comparar_rapidez(nueva, antes)}
    assert not c["rapidez real: todas contestan"]["ok"]
    assert not c["rapidez real: nada empeoró"]["ok"]
    assert not c["rapidez real: respuestas coherentes"]["ok"]
    nueva["preguntas"][2]["respuesta"] = "Sí: tienes 3 pagos que suman $10."
    nueva["preguntas"][3]["quien"] = "groq"
    nueva["preguntas"][0]["total_s"] = 5
    assert all(x["ok"] for x in comparar_rapidez(nueva, antes))


def test_modelo_que_falla_seguido_va_detras():
    import time
    from cerebro import proveedores
    from cerebro.asistente import Asistente
    act = {"zai": {"tipo": "openai"}, "groq": {"tipo": "openai"}, "local": {"tipo": "ollama"}}
    ahora = time.monotonic()
    proveedores._FALLOS["zai"] = [ahora - 60, ahora - 10]
    try:
        assert Asistente._fiables_primero(["zai", "groq", "local"], act) == ["groq", "zai", "local"]
        proveedores._FALLOS["zai"] = [ahora - 10]  # un solo fallo: queda donde estaba
        assert Asistente._fiables_primero(["zai", "groq", "local"], act) == ["zai", "groq", "local"]
    finally:
        proveedores._FALLOS.pop("zai", None)


def test_ruta_general_primero_el_rapido():
    from cerebro import selector
    act = {"groq": {"tipo": "openai"}, "local": {"tipo": "ollama"}}
    assert selector.alternativas("general", act)[0] == "groq"


def test_pregunta_por_alguien_no_confunde_cultura_general():
    from cerebro.herramientas import PREGUNTA_POR_ALGUIEN as P
    assert not P.search("¿Quién escribió Cien años de soledad?")
    assert not P.search("¿Quién llamó a la puerta en el cuento?")
    for q in ("¿Ramiro me escribió?", "¿ya mandó Marta el papel?", "¿Moe respondió?", "¿me llamaron del banco?"):
        assert P.search(q), q


def test_respaldos_gratis_no_van_antes_del_local_en_lo_corto():
    from cerebro import selector
    act = {"local": {"tipo": "ollama"}, "groq": {"tipo": "openai"}, "zai_gratis": {"tipo": "openai"}}
    assert selector.alternativas("corto", act) == ["local", "groq", "zai_gratis"]
    # donde el local es el ultimo respaldo, el gratis va justo antes del local
    assert selector.alternativas("normal", act) == ["groq", "zai_gratis", "local"]


def test_resultados_wikipedia():
    from cerebro.herramientas import resultados_wikipedia
    d = {"query": {"search": [{"title": "Cien años de soledad",
                               "snippet": "novela del escritor <span>Ramiro Pino Ruiz</span>"}]}}
    t, r, u = resultados_wikipedia(d)[0]
    assert "Ramiro Pino Ruiz" in r and "<" not in r and u.endswith("Cien_a%C3%B1os_de_soledad")


def test_saludo_corto():
    from datetime import datetime
    from cerebro.charla.patrones import saludo_corto
    assert saludo_corto("hola", datetime(2026, 1, 1, 9)) == "Buenos días."
    assert saludo_corto("¡Hola!", datetime(2026, 1, 1, 21)) == "Buenas noches."
    assert saludo_corto("¿me oyes?") == "Sí, te oigo."
    assert saludo_corto("hola, ¿cuánto tengo en el banco?") is None


def test_cuota_por_porcentaje_real():
    from cerebro.cuota import Cuota
    q = Cuota.__new__(Cuota)
    q.reloj = lambda: 1_000_000.0
    q.cfg = {"modelo": {"claude_modo": "equilibrado"}}
    q.otras_cuentas = True
    q.datos = {"usos": [999_000.0] * 40, "planes": {"claude-pro-2": {
        "five_hour": {"porcentaje": 5.0, "renueva": 1_010_000.0},
        "seven_day": {"porcentaje": 2.0, "renueva": 1_500_000.0}, "visto": 999_900.0}}}
    # 40 usos pasan el tope de conteo (35), pero el plan real va en 5 %: Claude sigue disponible
    assert q.disponible() and q.cuenta_disponible("claude-pro-2")
    q.datos["planes"]["claude-pro-2"]["five_hour"]["porcentaje"] = 81.0  # pasa la reserva (80 %)
    assert not q.cuenta_disponible("claude-pro-2")
    q.datos["planes"]["claude-pro-2"]["visto"] = 1_000_000.0 - 3 * 3600  # lectura vieja: vuelve el conteo
    assert not q.disponible()


def test_fallos_de_modelos_sobreviven_al_reinicio(tmp_path):
    import time
    from cerebro import proveedores
    a = tmp_path / "fallos.json"
    proveedores.cargar_fallos(a)
    try:
        proveedores._FALLOS["zz"] = [time.monotonic() - 5, time.monotonic() - 1]
        proveedores._PAUSA["zz"] = time.monotonic() + 100
        proveedores.guardar_fallos()
        proveedores._FALLOS.pop("zz"); proveedores._PAUSA.pop("zz")
        proveedores.cargar_fallos(a)
        assert len(proveedores._FALLOS["zz"]) == 2 and proveedores.en_pausa("zz")
    finally:
        proveedores._FALLOS.pop("zz", None); proveedores._PAUSA.pop("zz", None)
        proveedores.ARCHIVO_FALLOS = None


def test_medicion_nocturna_sin_cuenta_personal():
    from cerebro.asistente import Asistente
    from cerebro.memoria import SIN_PERSONAL
    a = Asistente.__new__(Asistente)
    act = {"claude_pro_2": {"tipo": "claude_code", "rol": "personal"}, "groq": {"tipo": "openai"},
           "local": {"tipo": "ollama"}}
    a._activos_sin_pausa = lambda: act
    a.cfg = type("C", (), {"proveedores_activos": lambda s: act, "__getitem__": lambda s, k: {"modelo": {}}[k]})()
    a.cuota = type("Q", (), {"claude_primero": lambda s, t: True})()
    tok = SIN_PERSONAL.set(True)
    try:
        assert "claude_pro_2" not in a._orden_con_cuota("complejo", "telefono")
    finally:
        SIN_PERSONAL.reset(tok)
    assert a._orden_con_cuota("complejo", "telefono")[0] == "claude_pro_2"


def test_quita_marcas_de_cita_con_enlace():
    from cerebro.proveedores import _SinMarcas
    f = _SinMarcas()
    trozos = ["Canberra es la capital【1†https://es.wiki", "pedia.org/wiki/Camberra_(Australia)】 de Australia."]
    assert "".join(f(t) for t in trozos) + f.resto() == "Canberra es la capital de Australia."


def test_fechas_con_respaldo_en_cualquier_formato():
    from cerebro.verdad import fechas_sin_respaldo as f
    # dia/mes de Halo contra la fuente en ingles, ISO u ordinal: tiene respaldo
    assert f("El 11/12/2026 envio el correo.", "Sent: Thursday, December 11, 2026") == []
    assert f("El 12/06/2024 obtuvo 76.", "2024-06-12T10:00") == []
    assert f("El 07/12/2026 firmo.", "Signed Dec 7th, 2026") == []
    # una fecha cambiada sigue sin respaldo
    assert f("El 03/12/2021 llego.", "received 11 de diciembre de 2021") == ["03/12/2021"]
    assert f("El 15/12/2026 cita.", "cita el 16/12/2026") == ["15/12/2026"]


def test_lote_de_documento_sin_repetidos():
    from cerebro.charla.utiles import sin_repetidos
    hechos = [("El usuario firmó el contrato con Acme el 07/12/2026.", 1),
              ("El usuario firmo el contrato con Acme el 07/12/2026.", 2),  # igual salvo acentos
              ("El usuario firmó el contrato de renta con Acme el 07/12/2026 por 12 meses.", 3),  # el mas completo
              ("La renta mensual es de $1,450.", 4)]
    quedan = [x[1] for x in sin_repetidos(hechos)]
    assert quedan == [3, 4]


def test_reprocesar_keep_solo_quita_lo_que_ya_no_sale():
    from cerebro.importar_keep import ya_no_salen
    viejos = {1: "La clave del wifi de Springfield está en la bóveda.",
              2: "Moe pidió la factura del 12/03/2026.",
              3: "Recordar comprar pan."}
    sacados = ["La clave del wifi de Springfield esta en la boveda.", "Moe pidio la factura del 12/03/2026 al banco."]
    assert ya_no_salen(viejos, sacados) == [3]


def test_percentil():
    from cerebro.armonia import percentil
    assert percentil([1, 2, 3, 4], 50) == 2.5 and percentil([5], 95) == 5 and percentil([], 50) is None
    assert percentil([1, 2, 3, 4, 100], 95) == 80.8


def test_espera_adaptativa_por_modelo(tmp_path):
    from cerebro.asistente import Asistente
    a = Asistente.__new__(Asistente)
    a.mem = type("M", (), {"carpeta": tmp_path})()
    assert a.espera_de("groq") == 6.0  # sin mediciones: lo de siempre
    a._primera_cache = {"groq": [400, 500, 600, 450, 520, 480, 700, 650, 900],
                        "lento": [4000] * 10, "raro": [100] * 5}
    assert a.espera_de("groq") == 3.0  # rapido: minimo 3 s
    assert a.espera_de("lento") == 6.0  # tope de 6 s
    assert a.espera_de("raro") == 6.0  # pocas mediciones
    a._anotar_rapidez("groq", 800)
    assert (tmp_path / "primera_palabra.json").exists()


def test_vocabulario_cerrado_de_relaciones():
    from cerebro.conocimiento import CANONICOS, canon_relacion, tipo_por_nombre
    assert canon_relacion("trabaja_en") == ("trabaja_en", None)
    assert canon_relacion("es_esposa_de") == ("esposa_de", "es_esposa_de")
    assert canon_relacion("pediatra_de") == ("medico_de", "pediatra_de")
    assert canon_relacion("vivir_en")[0] == "vive_en" and canon_relacion("alojo_en")[0] == "vivio_en"
    assert canon_relacion("busca_asistente_de_voz_conectado_a")[0] in CANONICOS
    assert canon_relacion("algo_rarisimo_x")[0] == "relacionado_con"
    assert tipo_por_nombre("Formulario W-2 de Acme") == "documento"
    assert tipo_por_nombre("Ley de Springfield, articulo 5") == "norma"
    assert tipo_por_nombre("gotas de 5 mg") == "medicamento"
    assert tipo_por_nombre("cuenta corriente terminada en 1234") == "cuenta"
    assert tipo_por_nombre("Moe") is None

"""Orden de la memoria con evidencia: nodos sin sentido, relaciones que no encajan, datos sin sujeto, secretos en
claro y revisiones automaticas que no pueden pisar lo que confirmo el usuario. Todo con datos inventados."""
import asyncio

from cerebro import asistente, boveda as bv, conocimiento as K, reglas
from test_cerebro import entorno  # noqa: F401


def test_que_no_es_un_nodo():
    for n in ("+1 305-555-0100", "12/03/2025", "2024", "$1,250.00", "MSC1234567890", "A-file A123456789",
              "Número de cliente 99887766", "B4", "‹B7›", "28 de diciembre", "correo", "esposa"):
        assert K.no_es_entidad(n), n
    for n in ("USCIS", "Ana Diaz", "I-485", "I-589 ZMI1234567890", "123 SW 1st St, Miami, FL 33100",
              "Publix Pharmacy #0261", "Vuelo AA 4205", "Aprehensión (10/09/2021)", "Chase TOTAL CHECKING ...1234"):
        assert not K.no_es_entidad(n), n


def test_relacion_tiene_que_encajar_y_estar_dicha():
    tel = "Pedro (Barbero) tiene el telefono +1 305-555-0100."
    assert not K.relacion_valida("tiene_mascota", "persona", "objeto", tel)
    assert not K.relacion_valida("tiene_mascota", "persona", "otro", tel)
    assert K.relacion_valida("tiene_mascota", "persona", "mascota", "El usuario tiene un perro llamado Max.")
    # el recuerdo habla de una cuenta de banco, no de trabajo
    assert not K.relacion_valida("trabaja_en", "persona", "organizacion", "La cuenta de Banco Uno se abrio en 2022.")
    assert K.relacion_valida("trabaja_en", "persona", "organizacion", "La pediatra Ana atiende en Clinica Sol.")
    assert not K.relacion_valida("vive_en", "otro", "lugar", "Su direccion es 1 Main St", "I-765", "1 Main St")
    assert K.relacion_valida("vivio_en", "persona", "otro", "Vivio en 1 Main St desde 2020", "Tu", "1 Main St, Miami")
    assert K.relacion_valida("pago_a", "persona", "organizacion", "cualquier cosa")  # sin regla propia: se deja


def test_misma_direccion_escrita_distinto():
    a = K.clave_direccion("7700 SW 160 Ave")
    assert a == K.clave_direccion("7700 SW 160th Avenue, Miami, FL 33100") == K.clave_direccion("7700 SW 160 Ave, Apt 2")
    assert a != K.clave_direccion("7700 SW 161 Ave")
    assert K.clave_direccion("Clinica Sol") is None


def test_dato_sin_sujeto_y_dudas():
    assert reglas.revisar("Su numero de telefono es +1 305-555-0100 (contacto).", "fuente")[0] is None
    assert reglas.revisar("Es el barbero del usuario, llamado Pedro.", "fuente")[0] is None
    assert reglas.revisar("La persona mencionada es la hermana del usuario.", "fuente")[0] is None
    assert reglas.revisar("El 10/09/2021 el usuario viajo a Dallas.", "archivo")[1] == reglas.CONFIRMADO
    t, conf, _ = reglas.revisar("Pedro informo que ya tiene la empresa (por_confirmar).", "usuario")
    assert t == "Pedro informo que ya tiene la empresa." and conf == reglas.POR_CONFIRMAR
    assert reglas.revisar("Los correos de X sugieren que usa un sensor.", "fuente")[1] == reglas.POR_CONFIRMAR


def test_revision_no_agrega_contenido():
    viejo = "Pedro informo el 19/12/2026 que el usuario toma un medicamento (WhatsApp de Pedro)."
    assert asistente._solo_forma(viejo, "El 19/12/2026 Pedro informo que el usuario toma un medicamento.")
    assert not asistente._solo_forma(viejo, viejo[:-1] + " (en el grupo de WhatsApp, otra persona conto que...).")


def test_detecta_numeros_con_palabras_en_medio():
    t = ("El numero A del usuario es A123-456-789. Tiene un pasaporte cubano numero J123456. "
         "El carne de identidad cubano numero 80010112345. El numero de cuenta USCIS del usuario es 012345678901.")
    hallados = {t[a:b] for a, b, *_ in bv.detectar(t)}
    assert {"A123-456-789", "J123456", "80010112345", "012345678901"} <= hallados
    assert not bv.detectar("El expediente FOIA completo (paginas 1 a 329) y la cuenta terminada en 1234.")
    assert bv.Boveda._igual("A123-456-789") == bv.Boveda._igual("123456789") == bv.Boveda._igual("A 123 456 789")


def test_depurar_grafo_y_restaurar_lo_del_usuario(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo

    async def flujo():
        r1 = await m.agregar("Pedro (Barbero), el barbero del usuario, tiene el telefono +1 305-555-0100.", "fuente")
        r2 = await m.agregar("La esposa del usuario se llama Ana y se casaron en 2018.", "usuario")
        r3 = await m.agregar("Pedro conto que el usuario tiene una cita el lunes en la clinica.", "usuario")
        return r1, r2, r3
    r1, r2, r3 = asyncio.run(flujo())
    with m._lock:
        db = m.db
        yo = g.id_usuario()
        tel = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                         "('1 305 555 0100','+1 305-555-0100','objeto',1,1)").lastrowid
        ana = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                         "('ana','Ana','persona',1,1)").lastrowid
        for a, t, b, r in ((yo, "tiene_mascota", tel, r1), (ana, "esposa_de", yo, r2), (ana, "fue_esposa_de", yo, r2)):
            db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)", (a, t, b, r))
    g.recargar()
    rep = g.depurar()
    assert rep["nodos_sin_sentido"] >= 1
    with m._lock:
        tipos = {f[0] for f in m.db.execute("SELECT tipo FROM relaciones")}
        assert not m.db.execute("SELECT 1 FROM entidades WHERE id=?", (tel,)).fetchone()
    assert "esposa_de" in tipos and "fue_esposa_de" not in tipos and "tiene_mascota" not in tipos

    # el usuario confirmo un dato; una revision automatica le agrego algo despues: vuelve a como lo dejo el
    async def pisar():
        await m.editar(r3, "Pedro conto que el usuario tiene una cita el lunes en la clinica Sol.", "usuario",
                       "corregido por el usuario", "confirmado")
        await m.editar(r3, "Pedro conto que el usuario tiene una cita el lunes (otra persona, no el usuario).",
                       "usuario", "auditoria: regla 1", "confirmado")
        return await m.restaurar_lo_del_usuario()
    assert asyncio.run(pisar()) == 1
    with m._lock:
        assert m.db.execute("SELECT texto FROM recuerdos WHERE id=?", (r3,)).fetchone()[0].endswith("la clinica Sol.")

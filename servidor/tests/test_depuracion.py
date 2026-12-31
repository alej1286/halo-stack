"""Orden de la memoria con evidencia: nodos sin sentido, relaciones que no encajan, datos sin sujeto, secretos en
claro y revisiones automaticas que no pueden pisar lo que confirmo el usuario. Todo con datos inventados."""
import asyncio

from cerebro import boveda as bv, conocimiento as K, reglas
from cerebro.charla import utiles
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
    assert a != K.clave_direccion("1200 SW 99 Ave")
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
    assert utiles._solo_forma(viejo, "El 19/12/2026 Pedro informo que el usuario toma un medicamento.")
    assert not utiles._solo_forma(viejo, viejo[:-1] + " (en el grupo de WhatsApp, otra persona conto que...).")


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


def test_direccion_de_relaciones_por_tipo():
    o = K.orientar_relacion
    assert o("seguro_medico_de", "persona", "organizacion", "", "Tú", "Acme Salud", a_usuario=True)[0] == "invertir"
    assert o("tiene_cuenta_en", "organizacion", "persona", "", "Acme Bank", "Tú", b_usuario=True)[0] == "invertir"
    assert o("cliente_de", "organizacion", "persona", "", "Acme Clinic", "Tú", b_usuario=True)[0] == "invertir"
    assert o("trabaja_en", "organizacion", "persona", "", "Acme", "Tú", b_usuario=True)[0] == "invertir"
    assert o("trabaja_en", "persona", "organizacion", "", "Tú", "Acme", a_usuario=True) == ("bien", "trabaja_en")
    # la sede de una empresa no es donde "vive": esta ubicada ahi
    assert o("vive_en", "organizacion", "lugar", "", "Acme", "742 Evergreen Ter") == ("bien", "ubicado_en")
    assert o("vive_en", "lugar", "organizacion", "", "742 Evergreen Ter", "Acme") == ("invertir", "ubicado_en")
    assert o("vivio_en", "documento", "persona", "", "Carta de Marta", "Tú", b_usuario=True)[0] == "mala"
    # un evento no es un lugar: lo que paso alli es participo_en
    assert o("estuvo_en", "evento", "persona", "", "Cita en Springfield", "Tú", b_usuario=True)[0] == "mala"
    assert o("estuvo_en", "lugar", "persona", "", "Springfield", "Tú", b_usuario=True)[0] == "invertir"
    assert o("medico_de", "otro", "persona", "", "receta de gotas", "Tú", b_usuario=True)[0] == "mala"
    assert o("medico_de", "lugar", "persona", "", "Springfield", "Tú", b_usuario=True)[0] == "mala"  # no se invierte
    assert o("medico_de", "organizacion", "persona", "", "Clinica Mar", "Tú", b_usuario=True)[0] == "bien"
    assert o("seguro_medico_de", "otro", "persona", "", "Acme_Plan_Basico", "Tú", b_usuario=True)[0] == "mala"


def test_direccion_de_parentesco_sale_del_recuerdo():
    o = K.orientar_relacion
    t = "La madre del usuario es Marta Ruiz Pino, nacida en Springfield; el padre del usuario es Ramiro Pino."
    assert o("padre_de", "persona", "persona", t, "Tú", "Ramiro Pino", a_usuario=True) == ("invertir", "padre_de")
    assert o("padre_de", "persona", "persona", t, "Tú", "Marta Ruiz Pino", a_usuario=True) == ("invertir", "madre_de")
    assert o("madre_de", "persona", "persona", t, "Marta Ruiz Pino", "Tú", b_usuario=True) == ("bien", "madre_de")
    assert o("hijo_de", "persona", "persona", t, "Tú", "Ramiro Pino", a_usuario=True) == ("bien", "hijo_de")
    t2 = "El hijo del usuario es Moe y nacio en 2024."
    assert o("padre_de", "persona", "persona", t2, "Moe", "Tú", b_usuario=True) == ("invertir", "padre_de")
    assert o("hijo_de", "persona", "persona", t2, "Moe", "Tú", b_usuario=True) == ("bien", "hijo_de")


def test_lugar_de_otra_persona_no_va_al_usuario():
    o = K.orientar_relacion
    def v(tipo, texto, lugar):
        return o(tipo, "persona", "lugar", texto, "Tú", lugar, a_usuario=True)[0]
    assert v("nacio_en", "Marta Ruiz Pino, esposa del usuario, nació el 02/10/1990 en Springfield.", "Springfield") == "mala"
    assert v("estuvo_en", "En el formulario el usuario declara que su esposa entró por Springfield.", "Springfield") == "mala"
    assert v("vivio_en", "El documento indica que su madre residía entonces en Springfield.", "Springfield") == "mala"
    assert v("vivio_en", "El usuario y su esposa Marta vivieron en 742 Evergreen Ter.", "742 Evergreen Ter") == "bien"
    assert v("vivio_en", "Desde 2021 Ramiro Pino y su esposa Marta vivieron en Springfield.", "Springfield") == "bien"
    assert v("estuvo_en", "El usuario busca casa en Springfield para Marta y Moe (su hijo).", "Springfield") == "bien"
    assert v("vivio_en", "El usuario vivió en la casa de su madre en Shelbyville.", "Shelbyville") == "bien"
    # la otra persona en otra frase no cuenta
    assert v("nacio_en", "El usuario nació en Shelbyville. Su hijo nació en Springfield.", "Shelbyville") == "bien"
    assert v("nacio_en", "El usuario nació en Shelbyville. Su hijo nació en Springfield.", "Springfield") == "mala"


def test_nombres_cortados_y_genericos():
    assert K.completar_nombre("Acme Trading S", "trabaja en Acme Trading Services desde 2020") == "Acme Trading Services"
    assert K.completar_nombre("Acme Co", "Acme Co vende cosas") == "Acme Co"
    assert K.completar_nombre("Moe Szyslak", "Moe Szyslak") == "Moe Szyslak"
    assert K.es_generica("Banco") and K.es_generica("empresa")
    assert not K.es_generica("Banco Springfield") and not K.es_generica("Moe")


def test_guardar_orienta_y_arreglo_aprobado(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo

    async def agregar():
        r1 = await m.agregar("El padre del usuario es Ramiro Pino y vive en Springfield.", "usuario")
        r2 = await m.agregar("El usuario trabaja en Acme Trading Services y tiene cuenta en Banco.", "usuario")
        r3 = await m.agregar("Marta Ruiz Pino, esposa del usuario, nació en Shelbyville.", "usuario")
        r4 = await m.agregar("El usuario vive en Springfield desde 2020.", "usuario")
        return r1, r2, r3, r4
    r1, r2, r3, r4 = asyncio.run(agregar())
    g.guardar(r1, {"entidades": [["Usuario", "persona"], ["Ramiro Pino", "persona"]],
                   "relaciones": [["Usuario", "padre_de", "Ramiro Pino"]]})
    g.guardar(r2, {"entidades": [["Usuario", "persona"], ["Acme Trading S", "organizacion"], ["Banco", "organizacion"]],
                   "relaciones": [["Acme Trading S", "trabaja_en", "Usuario"], ["Banco", "tiene_cuenta_en", "Usuario"]]})
    g.guardar(r3, {"entidades": [["Usuario", "persona"], ["Shelbyville", "lugar"]],
                   "relaciones": [["Usuario", "nacio_en", "Shelbyville"]]})
    rels = {(x["de"], x["tipo"], x["a"]) for x in g.detalle(g.id_usuario())["relaciones"]}
    assert ("Ramiro Pino", "padre_de", "Tú") in rels and ("Tú", "padre_de", "Ramiro Pino") not in rels, rels
    assert ("Tú", "trabaja_en", "Acme Trading Services") in rels, rels
    assert not any(r[2] == "Banco" or r[0] == "Banco" for r in rels), rels
    assert not any(r[1] == "nacio_en" for r in rels), rels
    with m._lock:
        assert K.relaciones_sospechosas(m.db) == []
        db = m.db
        yo = g.id_usuario()
        lug = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                         "('springfield','Springfield','lugar',1,1)").lastrowid
        mala = db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                          (lug, "vive_en", yo, r4)).lastrowid
    assert [x["id"] for x in K.relaciones_sospechosas(m.db)] == [mala]
    cambios = [{"id": mala, "accion": "invertir", "antes": [lug, "vive_en", yo]}]
    prueba = g.corregir_direcciones(cambios)  # sin aplicar: no cambia nada
    assert prueba["invertidas"] == 1 and prueba["sospechosas_despues"] == 0
    assert [x["id"] for x in K.relaciones_sospechosas(m.db)] == [mala]
    # si cambio desde que se reviso, no se toca
    assert g.corregir_direcciones([{**cambios[0], "antes": [yo, "vive_en", lug]}], True)["no_coinciden"] == [mala]
    rep = g.corregir_direcciones(cambios, True)
    assert rep["invertidas"] == 1 and rep["relaciones_antes"] == rep["relaciones_despues"]
    assert K.relaciones_sospechosas(m.db) == []
    with m._lock:
        assert tuple(m.db.execute("SELECT origen, destino FROM relaciones WHERE id=?", (mala,)).fetchone()) == (yo, lug)
    # quitar y una inversion que ya existia (se quita la repetida); nunca se tocan recuerdos
    with m._lock:
        n_rec = m.db.execute("SELECT count(*) FROM recuerdos").fetchone()[0]
        dup = m.db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                           (lug, "vive_en", yo, r4)).lastrowid
    rep = g.corregir_direcciones([{"id": dup, "accion": "invertir", "antes": [lug, "vive_en", yo]}], True)
    assert rep["repetidas_quitadas"] == 1
    # una aprobada que se borro antes de aplicarla se vuelve a poner corregida, solo si encaja y su recuerdo la dice
    with m._lock:
        m.db.execute("DELETE FROM relaciones WHERE id=?", (mala,))
    rep = g.corregir_direcciones([{"accion": "crear", "despues": [yo, "vive_en", lug], "recuerdo": r4},
                                  {"id": 0, "accion": "crear", "despues": [lug, "vive_en", yo], "recuerdo": r4}], True)
    assert rep["creadas"] == 1 and rep["no_coinciden"] == [0]
    assert K.relaciones_sospechosas(m.db) == []
    # el medico puede ser una persona o un consultorio, y "Dr." tambien dice que es medico
    assert K.relacion_valida("medico_de", "persona", "persona", "El Dr. Moe Szyslak (cirugia general) lo atendio")
    assert K.relacion_valida("medico_de", "organizacion", "persona", "Acme Clinic, su medica de cabecera")
    with m._lock:
        assert m.db.execute("SELECT count(*) FROM recuerdos").fetchone()[0] == n_rec


def test_trabajo_y_estudio_de_otra_persona_y_titulos():
    o = K.orientar_relacion
    t = "En una llamada el usuario confirmó que su esposa Marta trabaja en Acme Salon."
    assert o("trabaja_en", "organizacion", "persona", t, "Acme Salon", "Tú", b_usuario=True)[0] == "mala"
    t2 = "El usuario trabaja en Acme Trading desde 2020."
    assert o("trabaja_en", "organizacion", "persona", t2, "Acme Trading", "Tú", b_usuario=True)[0] == "invertir"
    t3 = "Sus estudios en la Universidad de Springfield equivalen a un Bachelor of Science."
    assert o("estudio_en", "otro", "persona", t3, "Bachelor of Science", "Tú", b_usuario=True)[0] == "mala"


def test_lo_que_el_usuario_aprobo_quitar_no_vuelve(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("El usuario estuvo en la Cita de Springfield con Moe en 2024.", "usuario"))
    with m._lock:
        db = m.db
        yo = g.id_usuario()
        cita = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                          "('cita de springfield','Cita de Springfield','evento',1,1)").lastrowid
        moe = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                         "('moe','Moe','persona',1,1)").lastrowid
        db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (rid, cita))
        db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (rid, moe))
        r = db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                       (cita, "estuvo_en", yo, rid)).lastrowid
        db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                   (moe, "contacto_de", yo, rid))
    g.recargar()
    assert g.corregir_direcciones([{"id": r, "accion": "quitar", "antes": [cita, "estuvo_en", yo]}], True)["quitadas"] == 1
    # ni el modelo, ni la extraccion, ni "conectar por menciones" la vuelven a poner con ese recuerdo
    assert not g.conectar(cita, "relacionado_con", yo, rid)
    assert not g.conectar(yo, "participo_en", cita, rid)
    g.guardar(rid, {"entidades": [["Usuario", "persona"], ["Cita de Springfield", "evento"], ["Moe", "persona"]],
                    "relaciones": [["Usuario", "participo_en", "Cita de Springfield"], ["Moe", "contacto_de", "Usuario"]]})
    with m._lock:
        assert not m.db.execute("SELECT 1 FROM relaciones WHERE (origen=? AND destino=?) OR (origen=? AND destino=?)",
                                (cita, yo, yo, cita)).fetchone()
    assert g.corregir_direcciones([{"accion": "descartar", "antes": [moe, "contacto_de", yo], "recuerdo": rid}],
                                  True)["descartadas"] == 1
    assert not g.conectar(moe, "relacionado_con", yo, rid)
    # conectar por menciones prueba la siguiente: Moe, que si llega al usuario
    assert g.conectar_por_menciones(cita)
    with m._lock:
        assert m.db.execute("SELECT 1 FROM relaciones WHERE origen=? AND destino=?", (cita, moe)).fetchone()

    # borrarla a mano desde la app tambien la anota
    with m._lock:
        rel = m.db.execute("SELECT id FROM relaciones WHERE origen=? AND destino=?", (cita, moe)).fetchone()[0]
    assert g.borrar_relacion(rel) and not g.conectar(cita, "relacionado_con", moe, rid)


def test_unir_conserva_lo_descartado_y_quita_genericas_sobrantes(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("El usuario trabaja en Acme Trading Services Inc desde 2020.", "usuario"))
    rid2 = asyncio.run(m.agregar("Acme Trading S envio una carta al usuario.", "usuario"))
    with m._lock:
        db = m.db
        yo = g.id_usuario()
        largo = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                           "('acme trading services inc','ACME TRADING SERVICES INC','organizacion',1,1)").lastrowid
        corto = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                           "('acme trading s','Acme Trading S','organizacion',1,1)").lastrowid
        db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                   (yo, "trabaja_en", largo, rid))
        db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                   (corto, "relacionado_con", yo, rid))
        otra = db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                          (corto, "relacionado_con", yo, rid2)).lastrowid  # otra evidencia: se queda
        db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (rid2, corto))
        g._descartar(corto, yo, rid2)
    assert g.unir(largo, [corto]) == 1
    with m._lock:
        rels = [tuple(f) for f in m.db.execute("SELECT origen, tipo, destino FROM relaciones WHERE origen=? OR destino=?",
                                               (largo, largo))]
        assert sorted(rels) == sorted([(yo, "trabaja_en", largo), (largo, "relacionado_con", yo)]), rels
        assert m.db.execute("SELECT recuerdo FROM relaciones WHERE id=?", (otra,)).fetchone()[0] == rid2
        assert m.db.execute("SELECT 1 FROM menciones WHERE recuerdo=? AND entidad=?", (rid2, largo)).fetchone()
        assert g._descartada(largo, yo, rid2) and not m.db.execute(
            "SELECT 1 FROM relaciones_descartadas WHERE a=? OR b=?", (corto, corto)).fetchone()
    # si el motivo ya no existe, el usuario puede permitirla otra vez
    rep = g.corregir_direcciones([{"accion": "permitir", "antes": [largo, "x", yo], "recuerdo": rid2}], True)
    assert rep["permitidas"] == 1 and not g._descartada(largo, yo, rid2)


def test_medir_rapidez_es_de_fondo(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    from cerebro import armonia
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    vistos = []

    async def medir(estado, preguntas=None, espera=90, fondo=False):
        vistos.append(fondo)
        return {"ok": True}
    monkeypatch.setattr(armonia, "medir_rapidez", medir)
    assert c.post("/interno/rapidez/medir", json={"preguntas": ["hola"]}, headers=h).json() == {"ok": True}
    assert c.post("/interno/rapidez/medir", json={"preguntas": ["hola"], "fondo": False}, headers=h).json() == {"ok": True}
    assert vistos == [True, False]  # una prueba nunca usa la cuenta personal, salvo que se pida



def test_cambiar_a_tipo_actual_quita_la_fecha_de_fin(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("El usuario trabaja en Acme Trading desde 2020.", "usuario"))
    with m._lock:
        db = m.db
        yo = g.id_usuario()
        acme = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                          "('acme trading','Acme Trading','organizacion',1,1)").lastrowid
        r = db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado, vigente, hasta) VALUES "
                       "(?,?,?,?,1,0,'2026-12-27')", (yo, "trabajo_en", acme, rid)).lastrowid
    rep = g.corregir_direcciones([{"id": r, "accion": "cambiar", "antes": [yo, "trabajo_en", acme],
                                   "despues": [yo, "trabaja_en", acme]}], True)
    assert rep["cambiadas"] == 1
    with m._lock:
        assert tuple(m.db.execute("SELECT tipo, vigente, hasta FROM relaciones WHERE id=?", (r,)).fetchone()) == \
            ("trabaja_en", 1, None)



def test_crear_aprobada_con_entidad_que_se_borro(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("El usuario confirmó que su esposa Marta trabaja en Acme Salon.", "usuario"))
    with m._lock:
        marta = m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                             "('marta','Marta','persona',1,1)").lastrowid
    rep = g.corregir_direcciones([
        {"id": 1, "accion": "crear", "despues": [marta, "trabaja_en", {"nombre": "Acme Salon", "tipo": "organizacion"}],
         "recuerdo": rid},
        {"id": 2, "accion": "crear", "despues": [marta, "trabaja_en", {"nombre": "Moe Bar", "tipo": "organizacion"}],
         "recuerdo": rid}], True)  # Moe Bar no esta en el recuerdo: no se inventa
    assert rep["creadas"] == 1 and rep["no_coinciden"] == [2]
    with m._lock:
        acme = m.db.execute("SELECT id FROM entidades WHERE nombre='Acme Salon'").fetchone()[0]
        assert m.db.execute("SELECT 1 FROM menciones WHERE recuerdo=? AND entidad=?", (rid, acme)).fetchone()
        assert not m.db.execute("SELECT 1 FROM entidades WHERE nombre='Moe Bar'").fetchone()


def test_mismo_lugar_escrito_distinto():
    m = K.mismo_lugar
    assert m("Shelbyville, TX", "Shelbyville, Texas") and m("Shelbyville", "Shelbyville, Springfield, Acmelandia")
    assert m("EE. UU.", "Estados Unidos") and m("San Angel, TX", "San Ángel")
    assert m("Dirección física 742 Evergreen Ter", "742 Evergreen Terrace, Springfield, IL 62704")
    assert m("PO Box 555, Springfield, IL 62704", "PO Box 555")
    assert not m("PO Box 555", "PO Box 556") and not m("Springfield, IL", "Springfield, MA")
    assert not m("Panamá", "Ciudad de Panamá") and not m("Laredo", "Nuevo Laredo") and not m("Miami", "Miami-Dade")


def test_extraccion_no_crea_lugares_repetidos_y_dos_empleos(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo

    async def agregar():
        return [await m.agregar(t, "usuario") for t in (
            "El usuario vivió en Shelbyville, TX en 2019.", "El usuario estuvo en Shelbyville, Texas, Estados Unidos.",
            "El usuario trabaja en Acme Salon y también en Moe Bar.")]
    r1, r2, r3 = asyncio.run(agregar())
    g.guardar(r1, {"entidades": [["Usuario", "persona"], ["Shelbyville, TX", "lugar"]],
                   "relaciones": [["Usuario", "vivio_en", "Shelbyville, TX"]]})
    g.guardar(r2, {"entidades": [["Usuario", "persona"], ["Shelbyville, Texas, Estados Unidos", "lugar"]],
                   "relaciones": [["Usuario", "estuvo_en", "Shelbyville, Texas, Estados Unidos"]]})
    lugares = [e["nombre"] for e in g.lista(100) if e["nombre"].startswith("Shelbyville")]
    assert lugares == ["Shelbyville, Texas, Estados Unidos"], lugares  # un nodo, con el nombre mas completo
    g.guardar(r3, {"entidades": [["Usuario", "persona"], ["Acme Salon", "organizacion"], ["Moe Bar", "organizacion"]],
                   "relaciones": [["Usuario", "trabaja_en", "Acme Salon"], ["Usuario", "trabaja_en", "Moe Bar"]]})
    assert not [c for c in g.conflictos() if c["tipo"] == "trabaja_en"]  # dos empleos actuales a la vez valen


def test_suelta_nombrada_en_un_recuerdo_no_se_borra(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("Marta trabaja en Acme Salon desde 2024.", "usuario"))
    with m._lock:
        acme = m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                            "('acme salon','Acme Salon','organizacion',1,1)").lastrowid
        moe = m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                           "('moe bar','Moe Bar','organizacion',1,1)").lastrowid
        m.db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (rid, acme))
        m.db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (rid, moe))
    assert g.nombrada_en_recuerdos(acme) and not g.nombrada_en_recuerdos(moe)


def test_verificar_reconoce_a_la_familia_por_su_nombre(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("Marta Ruiz Pino es la esposa del usuario.", "usuario"))
    rid2 = asyncio.run(m.agregar("El usuario confirmó que su esposa Marta trabaja en Acme Salon.", "usuario"))
    with m._lock:
        db = m.db
        yo = g.id_usuario()
        marta = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                           "('marta ruiz pino','Marta Ruiz Pino','persona',1,1)").lastrowid
        acme = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                          "('acme salon','Acme Salon','organizacion',1,1)").lastrowid
        db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (rid, marta))
        db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                   (marta, "esposa_de", yo, rid))
        db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (rid2, acme))
        r = db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                       (marta, "trabaja_en", acme, rid2)).lastrowid
    g.recargar()
    assert g.verificar_relaciones()["quitadas"] == 0  # "su esposa Marta" es Marta Ruiz Pino
    with m._lock:
        assert m.db.execute("SELECT 1 FROM relaciones WHERE id=?", (r,)).fetchone()
        assert m.db.execute("SELECT 1 FROM menciones WHERE recuerdo=? AND entidad=?", (rid2, marta)).fetchone()


def test_evidencia_con_nombres_abreviados():
    assert K.Conocimiento.nombre_en("Estados Unidos", "Llegó a EE. UU. en 2021")
    assert K.Conocimiento.nombre_en("Shelbyville, Texas", "Estuvo en Shelbyville, TX")
    assert not K.Conocimiento.nombre_en("Alabama", "Fue al mercado y va a volver")


def test_tipo_para_lo_que_quedo_en_otro():
    t = K.tipo_para_otro
    assert t("moe@springfield.com") == "cuenta" and t("Acme Bank 1234") == "cuenta"
    assert t("Sargento Pérez") == "persona" and t("742 Evergreen Terrace, Springfield, IL 62704") == "lugar"
    assert t("Toyota Corolla 2019") == "objeto"
    assert t("Service Request SR1234567890ABC") == "documento" and t("Certified Cloud Practitioner") == "documento"
    assert t("carta_de_referencia") == "documento" and t("12_Acme-parte-1") == "documento"
    assert t("transferencia internacional") == "tema" and t("familia") == "tema"
    assert t("Moe Szyslak") is None and t("Springfield") is None  # un nombre propio no se adivina


def test_memoria_primero_antes_de_investigar():
    from cerebro import agente
    assert agente.vale_investigar("¿Dónde queda la oficina de mi trabajo?", 0.3)
    assert not agente.vale_investigar("¿Dónde queda la oficina de mi trabajo?", 0.7)  # la memoria ya lo sabe
    assert agente.vale_investigar("¿Cuándo es mi próxima cita con el dentista?", 0.9)  # lo que cambia se revisa


def test_caracter_separa_fechas_de_hechos_distintos():
    from cerebro.config import CARACTER
    assert "cada fecha va con SU hecho" in CARACTER and "no lo tengo anotado" in CARACTER


def test_fondo_espera_con_poca_ram(entorno, monkeypatch):
    _, est, _, _ = entorno
    from cerebro import local_moe
    monkeypatch.setattr(local_moe, "ram", lambda: {"libre_gb": 1.0})
    assert not est.asistente._hay_ram_para_fondo()
    monkeypatch.setattr(local_moe, "ram", lambda: {"libre_gb": 9.0})
    assert est.asistente._hay_ram_para_fondo()


def test_primera_persona_es_de_su_vida():
    from cerebro import selector
    assert selector.primera_persona("¿Cuándo llegué a Estados Unidos?") and selector.primera_persona("¿Dónde viví?")
    assert selector.primera_persona("¿Cuándo fui al médico?")
    assert not selector.primera_persona("¿Qué hora es aquí?") and not selector.primera_persona("¿Cuál es la capital?")


def test_falta_el_dato_se_dice_corto():
    from cerebro.charla.textos import NO_LO_TENGO
    from cerebro.armonia import NO_SUPO
    assert NO_LO_TENGO == "Eso no lo tengo anotado." and NO_SUPO.search(NO_LO_TENGO)


def test_limpieza_automatica_no_borra_y_se_restaura(entorno, tmp_path):
    _, est, _, _ = entorno
    m = est.mem
    rid = asyncio.run(m.agregar("Acme Salon abrió una sucursal en Springfield en 2024.", "auto"))
    zip_ = m.exportar(tmp_path / "antes.zip")
    assert m.retirar(rid, "repetido") and not m.retirar(rid, "otra vez")
    with m._lock:
        assert m.db.execute("SELECT vigente_hasta FROM recuerdos WHERE id=?", (rid,)).fetchone()[0]
    m.borrar(rid, "prueba")
    rep = m.restaurar_desde_respaldo(zip_, [rid, 999999], "volvio")
    assert rep == {"restaurados": 1, "ya_estaban": 0, "no_en_respaldo": 1}
    with m._lock:
        f = m.db.execute("SELECT texto, vigente_hasta FROM recuerdos WHERE id=?", (rid,)).fetchone()
    assert f[0].startswith("Acme Salon") and f[1]
    m.borrar(rid, "otra prueba")
    assert m.restaurar_desde_respaldo(zip_, [rid], "volvio igual", como_estaban=True)["restaurados"] == 1
    with m._lock:
        assert m.db.execute("SELECT vigente_hasta FROM recuerdos WHERE id=?", (rid,)).fetchone()[0] is None


def test_unir_solo_lo_mismo_y_respeta_lo_separado(entorno, tmp_path):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("Moe Szyslak trabaja en Moe Bar de Springfield y viajo a Shelbyville.", "usuario"))
    with m._lock:
        ins = lambda c, n, t: m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                                           "(?,?,?,1,1)", (c, n, t)).lastrowid
        moe, moe2 = ins("moe szyslak", "Moe Szyslak", "persona"), ins("moe", "Moe", "persona")
        bar = ins("moe bar", "Moe Bar", "organizacion")
        sh, sh2 = ins("shelbyville", "Shelbyville", "lugar"), ins("nuevo shelbyville", "Nuevo Shelbyville", "lugar")
        sp, sp2 = ins("springfield", "Springfield", "lugar"), ins("springfield il", "Springfield, IL", "lugar")
        m.db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (rid, moe))
        m.db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                     (moe, "trabaja_en", bar, rid))
    assert g.se_pueden_unir(moe, moe2) and not g.se_pueden_unir(moe, bar)  # otro tipo
    assert not g.se_pueden_unir(sh, sh2) and g.se_pueden_unir(sp, sp2)
    g.marcar_distintos([["Springfield", "Springfield, IL"]])
    assert not g.se_pueden_unir(sp, sp2)
    # volver el grafo a un respaldo: los recuerdos no cambian, lo nuevo se vuelve a leer
    zip_ = m.exportar(tmp_path / "grafo.zip")
    import time as _t
    desde = _t.time()
    g.borrar_entidad(bar)
    rid2 = asyncio.run(m.agregar("Moe Szyslak abrio otro bar en 2025.", "usuario"))
    rep = g.restaurar_grafo(zip_, desde)
    with m._lock:
        assert m.db.execute("SELECT 1 FROM entidades WHERE id=?", (bar,)).fetchone()
        assert m.db.execute("SELECT enlazado FROM recuerdos WHERE id=?", (rid2,)).fetchone()[0] == 0
        assert m.db.execute("SELECT count(*) FROM recuerdos").fetchone()[0] >= 2
    assert rep["relaciones"] >= 1


def test_retirado_no_cuenta_como_repetido(entorno):
    cfg, est, c, _ = entorno
    from cerebro import limpieza
    m = est.mem
    asyncio.run(m.agregar("Moe Szyslak vive en Springfield desde 2010 y tiene un bar.", "archivo"))
    b = asyncio.run(m.agregar("Desde 2010 Moe Szyslak vive en Springfield, donde tiene un bar.", "archivo"))
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    assert c.post(f"/memorias/{b}/retirar", json={"motivo": "repite"}, headers=h).json() == {"ok": True}
    assert c.post(f"/memorias/{b}/retirar", json={}, headers=h).status_code == 404
    assert b not in {x["id"] for x in limpieza.proponer(m)["acciones"]}
    with m._lock:
        assert m.db.execute("SELECT 1 FROM recuerdos WHERE id=?", (b,)).fetchone()  # sigue guardado


def test_memoria_contesta_por_palabras():
    assert K.memoria_contesta("¿Dónde queda la oficina de mi trabajo?",
                              ["El usuario trabaja en Acme Trading, cuya oficina está en Springfield."])
    assert K.memoria_contesta("¿Dónde trabajo?", ["El usuario trabaja en Acme Trading."])
    assert not K.memoria_contesta("¿Cómo se llama mi profesor de piano?", ["El usuario toca guitarra."])


def test_precisar_por_la_frase_del_recuerdo(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("El usuario trabaja en Acme Trading desde 2020.", "usuario"))
    rid2 = asyncio.run(m.agregar("Acme Trading tiene su oficina en Springfield.", "archivo"))
    with m._lock:
        db = m.db
        yo = g.id_usuario()
        acme = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                          "('acme trading','Acme Trading','organizacion',1,1)").lastrowid
        sp = db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                        "('springfield','Springfield','lugar',1,1)").lastrowid
        r1 = db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                        (acme, "relacionado_con", yo, rid)).lastrowid
        r2 = db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                        (acme, "relacionado_con", sp, rid2)).lastrowid
    assert g.precisar_por_reglas() == 2
    with m._lock:
        assert tuple(m.db.execute("SELECT origen, tipo, destino FROM relaciones WHERE id=?", (r1,)).fetchone()) == \
            (yo, "trabaja_en", acme)
        assert m.db.execute("SELECT tipo FROM relaciones WHERE id=?", (r2,)).fetchone()[0] == "ubicado_en"


def test_pareja_del_usuario_va_hacia_el():
    t = "En el formulario, el usuario declara que su esposa, Marta Ruiz Pino, nacio el 02/10/1990."
    assert K.orientar_relacion("esposa_de", "persona", "persona", t, "Tú", "Marta Ruiz Pino", True, False) == \
        ("invertir", "esposa_de")
    assert K.orientar_relacion("esposa_de", "persona", "persona", t, "Marta Ruiz Pino", "Tú", False, True) == \
        ("bien", "esposa_de")
    t2 = "Moe Szyslak, esposo del usuario, trabaja en Springfield."
    assert K.orientar_relacion("esposa_de", "persona", "persona", t2, "Tú", "Moe Szyslak", True, False) == \
        ("invertir", "esposo_de")


def test_consultar_trabajo_halla_trabaja_en_y_no_lo_que_solo_comparte_una_palabra(entorno):
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    rid = asyncio.run(m.agregar("El usuario trabaja en Acme Trading.", "usuario"))
    rid2 = asyncio.run(m.agregar("Acme Trading esta en 742 Evergreen, Springfield.", "archivo"))
    rid3 = asyncio.run(m.agregar("La Oficina del Alguacil de Shelbyville esta en Shelbyville.", "archivo"))
    with m._lock:
        db = m.db
        yo = g.id_usuario()
        ins = lambda c, n, t: db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "  # noqa
                                         "(?,?,?,1,1)", (c, n, t)).lastrowid
        acme, dire = ins("acme trading", "Acme Trading", "organizacion"), ins("742 evergreen", "742 Evergreen", "lugar")
        ofi, sh = ins("oficina del alguacil", "Oficina del Alguacil", "organizacion"), ins("shelbyville", "Shelbyville",
                                                                                          "lugar")
        for o, t, d, r in ((yo, "trabaja_en", acme, rid), (acme, "ubicado_en", dire, rid2), (ofi, "ubicado_en", sh, rid3)):
            db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado, vigente) VALUES (?,?,?,?,1,1)",
                       (o, t, d, r))
    _, hechos = g.consultar("¿Dónde queda la oficina de mi trabajo?", [])
    assert "Acme Trading ubicado en 742 Evergreen" in hechos[:2], hechos
    otra = "Oficina del Alguacil ubicado en Shelbyville"
    assert otra not in hechos or hechos.index(otra) > hechos.index("Acme Trading ubicado en 742 Evergreen")


def test_el_carro_y_el_seguro_con_su_tipo(entorno):
    """Leidos en un documento quedaban como "documento" u "otro": la revision los veia al reves y podia quitarlos."""
    from cerebro.conocimiento import relaciones_sospechosas
    _, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo
    r1 = asyncio.run(m.agregar("El usuario compro su primer carro: un Acme Cruiser 2020.", "usuario"))
    r2 = asyncio.run(m.agregar("El usuario tiene cobertura del seguro Plan Bronce Acme.", "usuario"))
    with m._lock:
        yo = g.id_usuario()
        ids = [m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES (?,?,?,1,1)", x).lastrowid
               for x in (("acme cruiser 2020", "Acme Cruiser 2020", "documento"), ("plan bronce acme", "Plan Bronce Acme", "otro"))]
        for a, t, b, r in ((yo, "tiene_carro", ids[0], r1), (ids[1], "seguro_medico_de", yo, r2)):
            m.db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)", (a, t, b, r))
        m.db.commit()
        assert len(relaciones_sospechosas(m.db)) == 1  # el carro; "otro" cabe en cualquier lado
    g.recargar()
    assert g.depurar()["tipos_corregidos"] == 2
    with m._lock:
        assert not relaciones_sospechosas(m.db)
        assert {f[0] for f in m.db.execute("SELECT tipo FROM relaciones")} >= {"tiene_carro", "seguro_medico_de"}

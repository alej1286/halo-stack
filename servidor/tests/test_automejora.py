"""Automejora: cache de respuestas, metricas de modelos, reflexion nocturna, alias y ejemplos de oro.
Todos los datos son inventados."""
import asyncio
import time
import zipfile

import pytest

from cerebro import automejora, selector
from cerebro.embeddings import Embeddings
from cerebro.memoria import Memoria


@pytest.fixture
def mem(tmp_path):
    m = Memoria(tmp_path, Embeddings("prueba:hash"))
    return m


def _recuerdo(mem, texto):
    return asyncio.run(mem.agregar(texto, origen="usuario"))


def _entidad(mem, nombre, tipo="persona"):
    with mem._lock:
        e = mem.grafo._entidad(nombre, tipo, time.time())
    mem.grafo.recargar()
    return e


def _conversacion(mem, pregunta, respuesta, ids=(), web=False, personal=True, solo=True):
    with mem._lock:
        cid = mem.db.execute("INSERT INTO conversaciones (ts, origen, proveedor, pregunta, respuesta) VALUES "
                             "(?, 'telefono', 'local', ?, ?)", (time.time(), pregunta, respuesta)).lastrowid
    automejora.anotar_interaccion(mem, cid, list(ids), ["buscar_web"] if web else [], web, personal, solo)
    return cid


# ---------------------------------------------------------------- esquema y respaldo
def test_respaldo_zip_antes_de_crear_las_tablas(mem):
    _recuerdo(mem, "Tomas Quiroga trabaja en Panaderia Luna.")
    copia = automejora.preparar(mem)
    assert copia and copia.startswith("antes-de-automejora-")
    ruta = mem.carpeta / "respaldos" / copia
    assert ruta.exists() and "memoria.db" in zipfile.ZipFile(ruta).namelist()
    tablas = {f[0] for f in mem.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(automejora.TABLAS) <= tablas
    mem._automejora_lista = False
    assert automejora.preparar(mem) is None  # ya estaban: ni copia ni cambios


# ---------------------------------------------------------------- 1. cache
def test_cache_misma_pregunta_y_equivalente(mem):
    r = _recuerdo(mem, "Tomas Quiroga trabaja como panadero en Panaderia Luna.")
    assert automejora.guardar_cache(mem, "¿Dónde trabaja Tomás Quiroga?", "Trabaja en Panadería Luna.", [r])
    hit, _ = asyncio.run(automejora.buscar_cache(mem, "donde trabaja tomas quiroga"))
    assert hit and hit["texto"] == "Trabaja en Panadería Luna."
    hit2, vec = asyncio.run(automejora.buscar_cache(mem, "Oye, ¿dónde trabaja Tomás Quiroga, por favor?"))
    assert hit2 is not None


def test_cache_rapida(mem):
    r = _recuerdo(mem, "Tomas Quiroga trabaja como panadero en Panaderia Luna.")
    automejora.guardar_cache(mem, "¿Dónde trabaja Tomás Quiroga?", "En Panadería Luna.", [r])
    t0 = time.perf_counter()
    for _ in range(20):
        hit, _ = asyncio.run(automejora.buscar_cache(mem, "¿Dónde trabaja Tomás Quiroga?"))
    assert hit and (time.perf_counter() - t0) / 20 < 0.2


def test_cache_se_invalida_si_cambia_o_deja_de_estar_vigente(mem):
    r = _recuerdo(mem, "Tomas Quiroga vive en Calle Falsa 123.")
    q = "¿Dónde vive Tomás Quiroga?"
    automejora.guardar_cache(mem, q, "En Calle Falsa 123.", [r])
    with mem._lock:
        mem.db.execute("UPDATE recuerdos SET texto='Tomas Quiroga vive en Avenida Sol 9.' WHERE id=?", (r,))
    assert asyncio.run(automejora.buscar_cache(mem, q))[0] is None
    # el recuerdo original sigue ahi: solo la respuesta guardada se descarto
    assert mem.db.execute("SELECT COUNT(*) FROM recuerdos WHERE id=?", (r,)).fetchone()[0] == 1
    r2 = _recuerdo(mem, "Tomas Quiroga tiene un perro llamado Bolita.")
    automejora.guardar_cache(mem, "¿Cómo se llama el perro de Tomás Quiroga?", "Bolita.", [r2])
    with mem._lock:
        mem.db.execute("UPDATE recuerdos SET vigente_hasta=? WHERE id=?", (time.time(), r2))
    assert asyncio.run(automejora.buscar_cache(mem, "¿Cómo se llama el perro de Tomás Quiroga?"))[0] is None


def test_cache_nunca_lo_que_cambia(mem):
    r = _recuerdo(mem, "Tomas Quiroga vive en Villa Ficticia.")
    for q in ("¿Qué clima hace hoy en Villa Ficticia?", "¿Qué hora es?", "¿Cuáles son las noticias?",
              "¿Cuál es mi saldo?", "¿Tengo correos nuevos?", "¿Cuándo es mi próxima cita?",
              "Manda un mensaje a Tomás"):
        assert not automejora.cacheable(q), q
        assert not automejora.guardar_cache(mem, q, "algo", [r])
    assert not automejora.guardar_cache(mem, "¿Dónde vive Tomás?", "Eso no lo tengo anotado.", [r])


def test_cache_no_confunde_personas(mem):
    assert automejora.compatibles(automejora.clave("¿Cuándo nació mi hijo?"), automejora.clave("cuando nacio mi hijo"))
    assert not automejora.compatibles(automejora.clave("¿Cuándo nació mi hijo?"),
                                      automejora.clave("¿Cuándo nació mi esposa?"))
    assert not automejora.compatibles(automejora.clave("¿Qué pasó en 2019?"), automejora.clave("¿Qué pasó en 2020?"))


# ---------------------------------------------------------------- 2. metricas
def test_metricas_y_orden_de_24h(mem):
    ahora = time.time()
    for _ in range(6):
        automejora.anotar_modelo(mem, "rapido", "m1", "corta", True, latencia_s=1.0, ahora=ahora)
    for _ in range(4):
        automejora.anotar_modelo(mem, "lento", "m2", "corta", True, latencia_s=9.0, ahora=ahora)
        automejora.anotar_modelo(mem, "lento", "m2", "corta", False, timeout=True, ahora=ahora)
    r = automejora.resumen_24h(mem, "corta")
    assert r["rapido"]["exitos"] == 6 and r["lento"]["timeouts"] == 4 and r["rapido"]["latencia_p50"] == 1.0
    fijo = {"cuenta_claude", "local"}
    orden = automejora.ordenar(mem, ["cuenta_claude", "lento", "rapido", "local"], "corta", lambda k: k not in fijo)
    assert orden == ["cuenta_claude", "rapido", "lento", "local"]  # Claude y el local en su lugar
    # lo de hace mas de 24 h no cuenta
    viejo = ahora - 30 * 3600
    for _ in range(10):
        automejora.anotar_modelo(mem, "viejo", "m3", "larga", True, latencia_s=0.5, ahora=viejo)
    assert "viejo" not in automejora.resumen_24h(mem, "larga")


def test_sin_datos_no_cambia_el_orden():
    lista = ["a", "b", "c"]
    assert selector.ordenar_por_metricas(lista, {"a": {"intentos": 5}}, lambda k: True, automejora.puntaje) == lista


def test_tipo_de_consulta():
    assert automejora.tipo_consulta(True, 100) == "con_herramientas"
    assert automejora.tipo_consulta(False, 5000) == "larga"
    assert automejora.tipo_consulta(False, 500) == "corta"


# ---------------------------------------------------------------- 3. reflexion nocturna
def test_reflexion_correccion_va_a_la_cola_sin_borrar(mem):
    r = _recuerdo(mem, "Tomas Quiroga trabaja en Panaderia Luna.")
    a = _conversacion(mem, "¿Dónde trabaja Tomás?", "Trabaja en Ferretería Sol.", [r])
    _conversacion(mem, "No, te equivocaste, trabaja en la panadería", "Perdona, trabaja en Panadería Luna.", [r])
    antes = mem.db.execute("SELECT COUNT(*) FROM recuerdos").fetchone()[0]
    rep = asyncio.run(automejora.reflexionar(mem))
    assert rep["correcciones"] == 1
    fila = mem.db.execute("SELECT tipo, conversacion, estado FROM reflexion").fetchone()
    assert tuple(fila) == ("correccion", a, "pendiente")
    assert mem.db.execute("SELECT COUNT(*) FROM recuerdos").fetchone()[0] == antes
    # la respuesta corregida nunca es ejemplo de oro
    assert not mem.db.execute("SELECT 1 FROM ejemplos_oro WHERE conversacion=?", (a,)).fetchone()
    # correr de nuevo no duplica
    asyncio.run(automejora.reflexionar(mem))
    assert mem.db.execute("SELECT COUNT(*) FROM reflexion").fetchone()[0] == 1


def test_reflexion_falso_no_lo_tengo(mem):
    r = _recuerdo(mem, "El perro de Tomas Quiroga se llama Bolita.")
    _entidad(mem, "Bolita", "animal")

    async def juez(_):
        return "SI"
    _conversacion(mem, "¿Cómo se llama el perro de Tomás Quiroga?", "Eso no lo tengo anotado.", [], solo=False)
    rep = asyncio.run(automejora.reflexionar(mem, juez=juez))
    assert rep["falsos_no_lo_tengo"] == 1
    det = mem.db.execute("SELECT detalle FROM reflexion WHERE tipo='falso_no_lo_tengo'").fetchone()[0]
    assert str(r) in det


def test_reflexion_web_innecesaria_anota_patron(mem):
    r = _recuerdo(mem, "Tomas Quiroga trabaja en Panaderia Luna.")
    for _ in range(2):
        _conversacion(mem, "¿Dónde trabaja Tomás Quiroga?", "En Panadería Luna.", [r], web=True, solo=False)
    rep = asyncio.run(automejora.reflexionar(mem))
    assert rep["web_innecesaria"] == 2
    assert automejora.evitar_web(mem, "¿dónde trabaja Tomás Quiroga?")
    assert not automejora.evitar_web(mem, "¿Dónde queda el museo?")


def test_reflexion_se_pausa_sin_ram(mem):
    _conversacion(mem, "¿Dónde trabaja Tomás?", "En Panadería Luna.")
    rep = asyncio.run(automejora.reflexionar(mem, puede=lambda: False))
    assert rep["pausada"] and rep["revisadas"] == 0


def test_noche_sin_claude_personal_y_con_espera(mem):
    llamadas = []

    class A:
        def _hay_ram_para_fondo(self):
            return False

        async def completar(self, prompt, max_tokens=5, solo_local=False):
            llamadas.append(solo_local)
            return "SI"
    rep = asyncio.run(automejora.noche(mem, A(), espera_max=0))
    assert rep["pausada"] and not llamadas


# ---------------------------------------------------------------- 4. alias
def test_alias_se_activa_al_repetirse_y_se_usa_en_el_grafo(mem):
    e = _entidad(mem, "Dra. Elena Prado")
    r = _recuerdo(mem, "La pediatra del nino es la Dra. Elena Prado.")
    with mem._lock:
        mem.db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (r, e))
    for _ in range(2):
        _conversacion(mem, "¿Cómo se llama la doctora de mi hijo?", "Se llama Dra. Elena Prado.", [r])

    async def juez(_):
        return "Si"
    rep = asyncio.run(automejora.reflexionar(mem, juez=juez))
    assert rep["alias_activados"] == 1
    assert automejora.entidades_por_alias(mem, "y la doctora de mi hijo atiende los sabados?") == [e]
    ids, _ = mem.grafo.consultar("¿la doctora de mi hijo atiende sábados?", [])
    assert r in ids


def test_alias_sin_duplicados_ni_pares_distintos(mem):
    a = _entidad(mem, "Rosa Vidal")
    b = _entidad(mem, "Rosa Vega")
    c = _entidad(mem, "Rosa Mares")
    assert automejora.proponer_alias(mem, "Rosa Vega", a) == "rechazado"  # ya es el nombre de otra
    mem.grafo.marcar_distintos([["mi tia rosa", "Rosa Vega"]])
    assert automejora.proponer_alias(mem, "mi tia rosa", b) == "rechazado"  # par marcado como distinto
    assert automejora.proponer_alias(mem, "mi tia rosa", a) == "sugerido"
    assert automejora.proponer_alias(mem, "mi tia rosa", a) == "listo"
    assert automejora.proponer_alias(mem, "mi tia rosa", c) == "conflicto"  # otra persona: nunca se activa
    assert not automejora.activar_alias(mem, "mi tia rosa")
    assert mem.db.execute("SELECT COUNT(*) FROM alias_entidades").fetchone()[0] == 1


def test_expresiones():
    assert automejora.expresiones("¿Cómo se llama la doctora de mi hijo?") == ["la doctora de mi hijo"]
    assert automejora.expresiones("¿Dónde trabaja mi jefe?") == ["mi jefe"]


# ---------------------------------------------------------------- 5. ejemplos de oro
def test_ejemplos_de_oro_seleccion_y_nota(mem):
    r = _recuerdo(mem, "Tomas Quiroga trabaja en Panaderia Luna desde 2019.")
    _conversacion(mem, "¿Dónde trabaja Tomás?", "Tomás trabaja en Panadería Luna desde 2019.", [r])
    _conversacion(mem, "¿Y su horario?", "- Lunes: 8\n- Martes: 8", [r])  # lista: no es de oro
    rep = asyncio.run(automejora.reflexionar(mem))
    assert rep["ejemplos_oro"] == 1
    vec = asyncio.run(mem.emb.vectores(["¿Dónde trabaja Lucía?"], consulta=True))[0]
    ej = automejora.ejemplos_parecidos(mem, vec, "¿Dónde trabaja Lucía?")
    nota = automejora.nota_ejemplos(ej)
    assert nota and len(nota) <= automejora.TOPE_NOTA_ORO + 200
    assert "Panadería" not in nota and "2019" not in nota and "[dato]" in nota  # estilo, nunca sus datos
    assert not automejora.respuesta_de_oro("**Tomás** trabaja en Luna.")
    assert not automejora.respuesta_de_oro("Eso no lo tengo anotado.")


def test_ejemplos_van_al_final_sin_tocar_el_comienzo():
    from cerebro.charla import utiles
    m = [{"role": "system", "content": "fijo"}, {"role": "user", "content": "pregunta"}]
    nota = automejora.nota_ejemplos([{"pregunta": "¿Dónde vive Ana?", "hechos": "Ana vive en Lima.",
                                      "respuesta": "Ana vive en Lima."}])
    out = utiles.con_nota(m, nota)
    assert out[0] == m[0] and out[-1]["content"].startswith("pregunta") and out[-1]["content"].endswith(nota.split("\n")[-1])


def test_limpiar_y_estado(mem):
    r = _recuerdo(mem, "Tomas Quiroga vive en Villa Ficticia.")
    automejora.guardar_cache(mem, "¿Dónde vive Tomás Quiroga?", "En Villa Ficticia.", [r])
    assert automejora.estado(mem)["memoria_cache"] == 1
    automejora.limpiar(mem, ahora=time.time() + 8 * 86400)
    assert automejora.estado(mem)["memoria_cache"] == 0

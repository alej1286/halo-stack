import asyncio
from datetime import date

from test_cerebro import entorno  # noqa: F401
from cerebro import atajos, examen, plazos


def test_atajos_al_instante():
    hoy = date(2026, 12, 26)
    assert atajos.cuenta("¿Cuánto es 17 por 23?") == "17 × 23 = 391."
    assert "364 días" in atajos.dias_faltan("¿cuántos días faltan para navidad?", hoy)
    assert atajos.dias_faltan("cuantos dias faltan para el 31 de enero", hoy).startswith("Faltan 36 días (domingo")
    assert atajos.destino("Llévame a Springfield Mall") == "Springfield Mall"
    assert atajos.destino("llevame a casa") is None and atajos.destino("llévame a casa de Ramiro") is None
    assert atajos.cuenta("cual es la capital de francia") is None


def test_plazos_y_pagos_de_la_memoria(tmp_path):
    hoy = date(2026, 12, 26)
    rec = [{"id": 1, "texto": "Ramiro tiene hasta el 31/12/2026 para renovar la licencia.", "ref": "Keep: x"},
           {"id": 2, "texto": "La audiencia en Springfield es el 2 de enero de 2027 a las 9.", "ref": "correo"},
           {"id": 3, "texto": "El 10/12/2026 Ramiro fue al banco.", "ref": "x"},
           {"id": 4, "texto": "Ramiro paga el prestamo el dia 27 de cada mes con pago automatico.", "ref": "x"}]
    p = plazos.plazos(rec, hoy)
    assert [x["id"] for x in p] == [1, 2] and p[0]["faltan"] == 5 and p[1]["faltan"] == 7
    assert plazos.pagos_del_mes(rec, hoy)[0]["cuando"] == "mañana"
    # avisa a los 7 dias una sola vez
    assert [x["id"] for x in plazos.por_avisar(p, tmp_path)] == [2]
    assert plazos.por_avisar(p, tmp_path) == []


def test_examen_no_inventa_ni_ensucia(entorno, tmp_path):
    cfg, est, c, _ = entorno
    asyncio.run(est.mem.agregar("Ramiro Lopez trabaja en Springfield Tools desde el 10/09/2021 como gerente.",
                                "usuario", fijo=True))
    m = est.mem
    with m._lock:
        m.db.execute("UPDATE recuerdos SET ref='lo dijiste tú' WHERE ref IS NULL OR ref=''")

    async def falso(prompt):
        return '{"pregunta": "¿Dónde trabaja Ramiro?", "clave": ["Springfield Tools"]}'

    async def inventa(prompt):
        return '{"pregunta": "¿Dónde trabaja Ramiro?", "clave": ["Shelbyville"]}'

    assert asyncio.run(examen.generar(m, inventa, tmp_path, 3)) == []  # la clave no esta en el dato: fuera
    preg = asyncio.run(examen.generar(m, falso, tmp_path, 3))
    assert preg and preg[0]["clave"] == ["Springfield Tools"]
    assert examen.acierta("Trabaja en springfield tools.", ["Springfield Tools"])[0]
    assert examen.acierta("Llego el 10 de septiembre de 2021", ["10/09/2021"])[0]
    assert not examen.acierta("No lo sé", ["Springfield Tools"])[0]
    antes = m.db.execute("SELECT count(*) FROM conversaciones").fetchone()[0]
    m.guardar_intercambio("¿Dónde trabaja Ramiro?", "En Springfield", "examen", "x")
    assert m.db.execute("SELECT count(*) FROM conversaciones").fetchone()[0] == antes
    assert examen.empeoro([{"pct": 95}, {"pct": 80}]) and not examen.empeoro([{"pct": 90}, {"pct": 85}])


def test_nombrar_un_pdf_no_es_pedir_uno():
    from cerebro import documentos as d
    assert d.formato_pedido("¿Qué documentos aparecen en el expediente Springfield_2_of_2.pdf?") is None
    assert d.formato_pedido("¿qué dice el pdf que te mandé?") is None
    assert d.formato_pedido("hazme un pdf con mis citas") == "pdf" and d.formato_pedido("pásalo a word") == "docx"


def test_datos_que_chocan(entorno):
    from cerebro import contradicciones as co
    cfg, est, c, _ = entorno
    m = est.mem
    a = asyncio.run(m.agregar("La dirección actual del usuario es 100 Springfield Ave, Unit 5, Shelbyville.", "usuario",
                              fijo=True))
    b = asyncio.run(m.agregar("El usuario vive en 742 Evergreen Terrace, Springfield.", "usuario", fijo=True))
    asyncio.run(m.agregar("Antes el usuario vivía en 31 Spooner Street, Quahog.", "usuario", fijo=True))
    asyncio.run(m.agregar("El médico de cabecera del usuario es Julius Hibbert.", "usuario", fijo=True))
    rec = [{"id": a, "texto": m.db.execute("SELECT texto FROM recuerdos WHERE id=?", (a,)).fetchone()[0]},
           {"id": b, "texto": m.db.execute("SELECT texto FROM recuerdos WHERE id=?", (b,)).fetchone()[0]}]
    assert len(co.candidatos(rec, set())) == 1

    async def si(_p):
        return '{"contradicen": true, "por_que": "dos direcciones actuales"}'

    r = asyncio.run(co.buscar(m, si))
    assert r["nuevas"] == 1 and asyncio.run(co.buscar(m, si))["revisadas"] == 0  # no se repite
    ab = co.abiertas(m)
    assert len(ab) == 1 and {ab[0]["a"], ab[0]["b"]} == {a, b}
    assert co.decidir(m, ab[0]["id"], "a")["borrado"] == max(a, b) if ab[0]["a"] == min(a, b) else True
    assert co.abiertas(m) == [] and m.estadisticas()["contradicciones"] == 0

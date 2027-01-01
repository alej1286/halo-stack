"""El examen de la noche mide respuestas, no manias; y lo tuyo nunca lo contesta un modelo que no lo puede ver."""
import asyncio
import json
import time

import pytest
from test_cerebro import entorno  # noqa: F401

from cerebro import armonia, examen


@pytest.mark.parametrize("respuesta, clave, bien", [
    ("Te dicen Luis.", ["Luis Mario Perez Gil", "Luis"], True),
    ("Te llamas Pedro.", ["Luis Mario Perez Gil", "Luis"], False),
    ("Al Dr. Carlos Sánchez-Correa.", ["Sanchez Correa"], True),
    ("Está en Miami.", ["12 SW 9th Ave, Miami", "Miami"], False),  # la ciudad no es la direccion
    ("Es Luis Gómez Ruiz.", ["Luis Perez Gil", "Luis"], False),  # otra persona
    ("Es José Gómez.", ["Jose Perez Gil", "Jose"], False),
    ("Es Luis\n\nSegún tus notas.", ["Luis Perez Gil", "Luis"], True),
    ("Es Luis Perez.", ["Luis Perez Gil", "Luis"], True),
    ("Fue el 08/06/2022, termina en 9370.", ["23/03/2022", "2393"], False),
])
def test_acierta(respuesta, clave, bien):
    assert examen.acierta(respuesta, clave)[0] is bien


def test_no_exige_repetir_lo_que_dice_la_pregunta():
    assert examen.claves_justas("¿A dónde tiene que ir mi hijo Luis?", ["Luis", "hospital"]) == ["hospital"]
    assert examen.claves_justas("¿A dónde va mi hijo Luis?", ["Luis", "Luis Perez Gil", "hospital"]) == ["hospital"]
    assert examen.claves_justas("¿Cómo se llama Luis completo?", ["Luis", "Luis Perez Gil"]) == ["Luis Perez Gil"]
    assert examen.claves_justas("¿Quién es la pediatra de Luis?", ["Luisa"]) == ["Luisa"]  # otra palabra


def test_las_preguntas_viejas_se_arreglan_y_las_de_datos_retirados_salen(entorno, tmp_path):
    m = entorno[1].mem
    ids = [asyncio.run(m.agregar(t, "usuario", ref="lo dijiste tú")) for t in (
        "El hijo Luis tiene que ir al hospital todos los meses con su madre.",
        "El expediente de ejemplo reune tres documentos distintos del usuario.")]
    with m._lock:
        m.db.execute("UPDATE recuerdos SET vigente_hasta=1 WHERE id=?", (ids[1],))
    viejas = [{"pregunta": "¿A dónde tiene que ir mi hijo Luis?", "clave": ["Luis", "hospital"], "dato_id": ids[0], "dato": ""},
              {"pregunta": "¿Cuántos documentos reúne el expediente?", "clave": ["tres"], "dato_id": ids[1], "dato": ""},
              {"pregunta": "¿Luis?", "clave": ["Luis"], "manual": True}]  # las que puso el usuario no se tocan
    (tmp_path / examen.ARCHIVO).write_text(json.dumps(viejas), encoding="utf-8")
    quedan = asyncio.run(examen.generar(m, None, tmp_path, cuantas=0))
    assert [(p["pregunta"], p["clave"]) for p in quedan] == [(viejas[0]["pregunta"], ["hospital"]), ("¿Luis?", ["Luis"])]


def test_apunta_que_modelo_contesto(tmp_path):
    (tmp_path / examen.ARCHIVO).write_text(json.dumps([{"pregunta": "a", "clave": ["si"]}, {"pregunta": "b", "clave": ["si"]}]))

    class A:
        async def responder(self, q, origen):
            yield {"t": "fin", "texto": "si" if q == "a" else "no", "proveedor": "nube"}
    r = asyncio.run(examen.tomar(A(), tmp_path))
    assert r["quienes"] == {"nube": [1, 2]} and r["fallas"][0]["quien"] == "nube"


def test_lo_tuyo_no_va_a_un_modelo_que_no_lo_ve(entorno, monkeypatch):
    """Una pregunta dificil cuya respuesta esta en la memoria: ni de primera ni de respaldo."""
    a = entorno[1].asistente
    monkeypatch.setattr(a, "_orden_base", lambda tipo, origen: ["openrouter_gratis", "groq", "mistral_gratis", "local"])
    monkeypatch.setattr(a, "_mas_rapidos_primero", lambda lista, origen: lista)
    assert a._orden_con_cuota("complejo", "telefono")[0] == "openrouter_gratis"
    assert a._orden_con_cuota("complejo", "telefono", de_ti=True) == ["groq", "local"]
    monkeypatch.setattr(a, "_orden_base", lambda tipo, origen: ["openrouter_gratis"])
    assert a._orden_con_cuota("complejo", "telefono", de_ti=True) == ["openrouter_gratis"]  # mejor eso que nada


def test_una_pregunta_dificil_sobre_ti_recorre_ese_camino(entorno, monkeypatch):
    est = entorno[1]
    asyncio.run(est.mem.agregar("La producción de los lentes de ejemplo se detuvo el 17/08/2026 por falta de personal.", "usuario"))
    from cerebro import selector
    monkeypatch.setattr(selector, "tipo_de_pregunta", lambda *_, **__: "complejo")
    vio = []
    orden = est.asistente._orden_con_cuota
    monkeypatch.setattr(est.asistente, "_orden_con_cuota", lambda t, o, de_ti=False: vio.append((t, de_ti)) or orden(t, o, de_ti))

    async def una():
        async for _ in est.asistente.responder("¿Cuándo y por qué la producción de los lentes de ejemplo se detuvo el 17/08/2026 por falta de personal?"):
            pass
    asyncio.run(una())
    assert vio and all(x == ("complejo", True) for x in vio) and len(vio) == 2


def test_el_aviso_del_examen_pasa_el_filtro(entorno, tmp_path, monkeypatch):
    from cerebro import filtro_avisos, mantenimiento
    cfg, est, _, _ = entorno

    async def no(*_):
        return False, "reporte de desempeño"
    monkeypatch.setattr(filtro_avisos, "vale_la_pena", no)
    llegaron = []

    async def entregar(texto, titulo, **_):
        llegaron.append(titulo)
    monkeypatch.setattr(est.proactivo, "_entregar", entregar)
    monkeypatch.setattr(est.proactivo, "en_horas_tranquilas", lambda: False)
    mala = {"bien": 1, "total": 20, "pct": 5, "fallas": [{"pregunta": "¿Dónde trabajo?", "faltan": ["Ejemplo"]}], "cuando": time.time()}
    (tmp_path / examen.RESULTADOS).write_text(json.dumps([mala]), encoding="utf-8")

    async def generar(*_, **__):
        return []

    async def tomar(*_):
        return mala
    monkeypatch.setattr(examen, "generar", generar)
    monkeypatch.setattr(examen, "tomar", tomar)

    def examenes():
        llegaron.clear()
        asyncio.run(mantenimiento.ejecutar(cfg, est.mem, est.asistente))
        return sum("Examen nocturno" in t for t in llegaron)
    assert examenes() == 1 and examenes() == 0  # a la noche siguiente, igual de flojo: ya lo sabes
    c = next(c for c in armonia.revisar_calidad(tmp_path) if c["nombre"].endswith("respuestas"))
    assert not c["ok"] and c["aparte"]  # y la revision de la noche no lo dice otra vez


def test_cuando_se_repite_el_aviso():
    dia = 86400
    flojo = [{"pct": 75, "avisado": 100 * dia}, {"pct": 75}]
    assert not examen.toca_avisar(flojo, True, 101 * dia) and examen.toca_avisar(flojo, True, 104 * dia)
    assert examen.toca_avisar([{"pct": 75, "avisado": 100 * dia}, {"pct": 50}], True, 101 * dia)  # cayo de golpe
    assert not examen.toca_avisar(flojo, False, 200 * dia)


@pytest.mark.parametrize("hacer", [
    lambda a: a.corregir_ya("No, mi perro se llama Max", "telefono"),
    lambda a: a.auditar_memoria(todo=True, buen_modelo=True)])
def test_los_recuerdos_en_crudo_nunca_van_a_quien_entrena(entorno, monkeypatch, hacer):
    """Sin Claude ni groq, corregir y auditar seguian con OpenRouter y Mistral y les mandaban los recuerdos."""
    from cerebro import proveedores
    a = entorno[1].asistente
    asyncio.run(a.mem.agregar("El perro del usuario se llama Maxi y es un labrador negro.", "usuario"))
    monkeypatch.setattr(a, "_orden_base", lambda tipo, origen: ["openrouter_gratis", "mistral_gratis", "groq"])
    monkeypatch.setattr(a, "proveedor", lambda n: (n, {"tipo": "openai", "nombre": n, "modelo": "m"}))
    fueron = []

    async def responder(p, *_, **__):
        fueron.append(p["nombre"])
        yield ""
    monkeypatch.setattr(proveedores, "responder", responder)
    asyncio.run(hacer(a))
    assert "groq" in fueron and not {"openrouter_gratis", "mistral_gratis"} & set(fueron)


def test_ni_la_pantalla_del_celular_ni_tus_mensajes_van_a_quien_entrena(entorno, monkeypatch):
    from types import SimpleNamespace

    from cerebro import celular_agente, proveedores
    a = entorno[1].asistente
    gemini = {"tipo": "openai", "nombre": "gemini", "url": "https://generativelanguage.googleapis.com/x"}
    libre = {"tipo": "openai", "nombre": "openrouter_gratis"}
    activos = {"gemini": gemini, "openrouter_gratis": libre}
    fueron = []

    async def responder(p, *_, **__):
        fueron.append(p["nombre"])
        yield '{"accion": "listo"}'

    async def local(*_, **__):
        return '{"accion": "local"}'
    monkeypatch.setattr(proveedores, "responder", responder)
    cel = celular_agente.AgenteCelular(SimpleNamespace(cfg=SimpleNamespace(proveedores_activos=lambda: activos),
                                                      asistente=SimpleNamespace(completar=local)))
    assert asyncio.run(cel._pensar("pantalla")) == {"accion": "local"} and fueron == []
    gemini["facturacion_confirmada"] = True
    assert asyncio.run(cel._pensar("pantalla")) == {"accion": "listo"} and fueron == ["gemini"]
    # completar() sin modelo local: antes caia en cualquiera
    fueron.clear()
    monkeypatch.setattr(type(a.cfg), "proveedores_activos", lambda _: {"openrouter_gratis": libre})
    with pytest.raises(RuntimeError):
        asyncio.run(a.completar("mensajes del usuario"))
    assert fueron == []

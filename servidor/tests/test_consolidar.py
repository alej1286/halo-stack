from cerebro.consolidar import union_valida, _datos_duros
from test_cerebro import entorno  # noqa: F401


def test_union_valida_conserva_todo_y_no_inventa():
    a = ["El usuario estudia el metodo String de ECMAScript 6.", "El usuario estudia el metodo Number de ECMAScript 6."]
    assert union_valida(a, "El usuario estudia los metodos String y Number de ECMAScript 6.")[0]
    assert not union_valida(a, "El usuario estudia ECMAScript.")[0]  # pierde el 6
    assert not union_valida(a, "El usuario estudia String y Number de ECMAScript 6 con Pedro.")[0]  # nombre nuevo
    b = ["El enlace https://maps.app.goo.gl/AAA es del abogado.", "El enlace https://maps.app.goo.gl/BBB es del abogado."]
    assert union_valida(b, "Enlaces del abogado: https://maps.app.goo.gl/AAA, https://maps.app.goo.gl/BBB.")[0]
    assert not union_valida(b, "Enlace del abogado: https://maps.app.goo.gl/AAA.")[0]
    assert "‹B3›" in _datos_duros("Su A-Number es ‹B3›.")


def test_consolidar_borra_lo_contenido_y_une_con_la_nube(entorno, monkeypatch):
    import asyncio
    from cerebro import consolidar
    _, est, _, _ = entorno
    m, a = est.mem, est.asistente
    i1 = asyncio.run(m.agregar("El usuario estudia el metodo String de ECMAScript 6.", "keep"))
    i2 = asyncio.run(m.agregar("El usuario estudia el metodo Number de ECMAScript 6.", "keep"))
    i3 = asyncio.run(m.agregar("Mi esposa nacio en Camaguey.", "usuario"))

    async def nube(prompt, *x, **k):
        return '{"unir": true, "texto": "El usuario estudia los metodos String y Number de ECMAScript 6."}'

    a._completar_nube = nube
    g = [[dict(id=i1, texto="El usuario estudia el metodo String de ECMAScript 6.", origen="keep", fijo=0, peso=1,
               confianza=None),
          dict(id=i2, texto="El usuario estudia el metodo Number de ECMAScript 6.", origen="keep", fijo=0, peso=1,
               confianza=None)]]
    monkeypatch.setattr(consolidar, "grupos", lambda mem, umbral=0.84: [list(x) for x in g])
    rep = asyncio.run(consolidar.consolidar(a))
    textos = [f[0] for f in m.db.execute("SELECT texto FROM recuerdos WHERE coalesce(clase,'')!='oculto'")]
    ocultos = [f[0] for f in m.db.execute("SELECT texto FROM recuerdos WHERE clase='oculto'")]
    assert ocultos  # el original unido no se borra: queda guardado fuera de las busquedas
    assert rep["unidos"] == 1 and "El usuario estudia los metodos String y Number de ECMAScript 6." in textos
    assert sum("ECMAScript" in t for t in textos) == 1 and "Mi esposa nacio en Camaguey." in textos

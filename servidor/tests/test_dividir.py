import asyncio
import json
from types import SimpleNamespace

from cerebro import dividir
from cerebro.embeddings import Embeddings
from cerebro.memoria import Memoria

BLOQUE = ("El usuario tuvo su examen medico de inmigracion el 01/09/2022 con la doctora Ana Ruiz en Miami. "
          "Ademas tiene una cita de urologia el 02/12/2026 con el doctor Pedro Gil en Doral. " * 4)


def _asist(tmp_path, respuesta):
    m = Memoria(tmp_path, Embeddings("prueba:hash"))
    asyncio.run(m.preparar())

    async def completar(prompt, **k):
        return respuesta

    return SimpleNamespace(mem=m, completar=completar), m


def _bloque(m):
    with m._lock:
        m.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen, ref, confianza) VALUES (1,1,?,?,?,?)",
                     (BLOQUE, "archivo", "documento: X", "confirmado"))
        return m.db.execute("SELECT max(id) FROM recuerdos").fetchone()[0]


def test_divide_sin_perder_y_sin_borrar(tmp_path):
    bien = json.dumps({"datos": [
        "El usuario tuvo su examen medico de inmigracion el 01/09/2022 con la doctora Ana Ruiz en Miami.",
        "El usuario tiene una cita de urologia el 02/12/2026 con el doctor Pedro Gil en Doral."]})
    a, m = _asist(tmp_path, bien)
    i = _bloque(m)
    rep = asyncio.run(dividir.dividir(a, aplicar=True))
    assert rep["divididos"] == 1, rep
    f = m.db.execute("SELECT clase FROM recuerdos WHERE id=?", (i,)).fetchone()
    assert f[0] == "oculto"  # el original sigue guardado
    vis = [r["texto"] for r in m.listar(50, 0, None)]
    assert any("Ana Ruiz" in t for t in vis) and any("Pedro Gil" in t for t in vis) and BLOQUE not in vis
    nuevos = rep["detalle"][0]["nuevos"]
    assert {r[0] for r in m.db.execute(f"SELECT ref FROM recuerdos WHERE id IN ({','.join(map(str, nuevos))})")} \
        == {"documento: X"}
    assert m.mostrar(i)  # se puede volver atras


def test_no_toca_si_pierde_o_inventa(tmp_path):
    pierde = json.dumps({"datos": ["El usuario tuvo un examen medico.", "El usuario tiene una cita."]})
    a, m = _asist(tmp_path, pierde)
    i = _bloque(m)
    rep = asyncio.run(dividir.dividir(a, aplicar=True))
    assert rep["divididos"] == 0 and rep["detalle"][0]["por_que"].startswith("pierde")
    assert m.db.execute("SELECT clase FROM recuerdos WHERE id=?", (i,)).fetchone()[0] != "oculto"
    inventa = json.dumps({"datos": [
        "El usuario tuvo su examen medico de inmigracion el 01/09/2022 con la doctora Ana Ruiz en Miami.",
        "El usuario tiene una cita de urologia el 02/12/2026 con el doctor Pedro Gil en Doral y Luis Mora."]})
    assert not dividir.valida(BLOQUE, json.loads(inventa)["datos"])[0]

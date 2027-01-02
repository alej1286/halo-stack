"""Lo que se mide es lo que esperas: un aviso de "Lo averiguo..." no es una respuesta, y averiguar tiene su costo apuntado."""
import asyncio
import json
import types

import pytest

from cerebro import agente, armonia


def _medir(tmp_path, eventos):
    class A:
        async def responder(self, q, foto, origen):
            for pausa, ev in eventos:
                await asyncio.sleep(pausa)
                yield ev
    cfg = types.SimpleNamespace(carpeta=tmp_path, datos={}, get=lambda *a: {})
    return asyncio.run(armonia.medir_rapidez(types.SimpleNamespace(cfg=cfg, asistente=A()), ["¿Ya llegó mi pedido?"]))


FIN = {"t": "fin", "texto": "Llegó ayer.", "proveedor": "nube"}


def test_el_aviso_de_espera_no_es_la_primera_respuesta(tmp_path):
    r = _medir(tmp_path, [(0, {"t": "delta", "texto": "Lo averiguo… ", "espera": True}),
                          (0, {"t": "herramienta", "nombre": "gmail_buscar"}),
                          (0, {"t": "herramienta", "nombre": "drive_buscar"}),
                          (0.4, {"t": "delta", "texto": "Llegó "}), (0.3, {"t": "delta", "texto": "ayer."}),
                          (0, {**FIN, "agente": {"planes": 2, "consultas": 2}})])
    f = r["preguntas"][0]
    assert 0.4 <= f["primera_s"] < f["total_s"]
    assert f["consultas"] == r["consultas"] == 2 and r["con_agente"] == 1 and f["agente"]["planes"] == 2


def test_si_otro_modelo_empieza_de_nuevo_cuenta_la_respuesta_que_vale(tmp_path):
    r = _medir(tmp_path, [(0, {"t": "delta", "texto": "Creo que"}), (0.4, {"t": "reinicia"}),
                          (0, {"t": "delta", "texto": "Llegó ayer."}), (0, FIN)])
    assert r["preguntas"][0]["primera_s"] >= 0.4


def test_sin_texto_la_primera_es_el_total(tmp_path):
    f = _medir(tmp_path, [(0, {"t": "delta", "texto": " "}), (0.3, FIN)])["preguntas"][0]
    assert f["primera_s"] == f["total_s"] >= 0.3 and f["agente"] is None


@pytest.mark.parametrize("a, b, igual", [
    ("from: ana to: luis", "from: luis to: ana", False),
    ("seguro auto", "Seguro  Auto", True), ("seguro auto", "auto seguro", True), ("póliza", "poliza", True),
    ("seguro auto", "seguro casa", False), ("from:tienda", "to:tienda", False), ("vence 2026", "vence 2027", False),
    ("a OR b c", "a c OR b", False), ('"seguro del auto"', '"auto del seguro"', False)])
def test_la_misma_busqueda_escrita_de_otra_forma(a, b, igual):
    def k(t):
        return agente.clave_paso({"herramienta": "gmail_buscar", "args": {"consulta": t}})
    assert (k(a) == k(b)) is igual
    assert k(a) != agente.clave_paso({"herramienta": "drive_buscar", "args": {"consulta": a}})


def test_un_id_no_se_iguala():
    def k(i):
        return agente.clave_paso({"herramienta": "drive_leer", "args": {"id": i}})
    assert k("aBc") != k("abc") and k("aBc") == k("aBc")


def test_en_internet_el_orden_cambia_el_sentido():
    def k(t, h="buscar_web"):
        return agente.clave_paso({"herramienta": h, "args": {"consulta": t}})
    assert k("vuelos de Miami a Madrid") != k("vuelos de Madrid a Miami")
    assert k("contrato casa", "drive_buscar") != k("casa contrato", "drive_buscar")
    assert k("Contrato  Casa", "drive_buscar") == k("contrato casa", "drive_buscar")


def test_apunta_lo_que_costo_sin_decir_que_busco(caplog):
    class H:
        def esquemas(self):
            return [{"function": {"name": n, "description": n, "parameters": {}}} for n in ("gmail_buscar", "drive_buscar")]

        async def ejecutar(self, n, a):
            return "[NOTA INTERNA, no la repitas] La herramienta no funciono" if n == "drive_buscar" else "Nada."

    class A:
        herramientas, k = H(), 0

        async def completar(self, prompt, **_):
            self.k += 1
            return json.dumps({"listo": self.k > 1, "pasos": [
                {"herramienta": n, "args": {"consulta": "palabraprivada"}} for n in ("gmail_buscar", "drive_buscar")]})

    async def todo():
        return [e async for e in agente.Agente(A()).investigar("¿Ya llegó mi pedido?", "telefono", "")]
    with caplog.at_level("INFO", logger="cerebro"):
        hizo = asyncio.run(todo())[-1]["hizo"]
    assert {k: hizo[k] for k in ("planes", "consultas", "repetidas", "fallidas")} == {
        "planes": 2, "consultas": 2, "repetidas": 0, "fallidas": 1}
    linea = next(r.getMessage() for r in caplog.records if "[agente] hizo" in r.getMessage())
    assert "consultas 2" in linea and "palabraprivada" not in linea

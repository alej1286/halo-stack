import asyncio
import json

from cerebro import agente


def test_vale_investigar():
    assert agente.vale_investigar("¿Cuándo llega mi pedido de Amazon que pedí la semana pasada?")
    assert agente.vale_investigar("¿Ya pagué la factura de la luz este mes?", similitud=0.9)  # cambia: se averigua
    # datos fijos que la memoria ya tiene: no se pierde tiempo planeando
    assert not agente.vale_investigar("¿Cómo se llama mi hijo y cuándo nació?")
    assert not agente.vale_investigar("¿Cuál es mi dirección de la casa donde vivo?")
    assert not agente.vale_investigar("¿Cuándo es la cita de mi hijo con el pediatra?", similitud=0.85)
    assert not agente.vale_investigar("hola qué tal")
    assert not agente.vale_investigar("¿Cuál es la capital de Francia y cuántos habitantes tiene?")


def test_calcular_fechas():
    t = agente.calcular_fechas("2026-01-01", "2026-03-15")
    assert "73 días" in t and "2 meses y 14 días" in t


class _Asist:
    """Asistente de prueba: el plan pide dos busquedas a la vez; cuenta cuantas veces se planea."""
    def __init__(self, local=True):
        self.planes = 0
        self.local = local
        self.herramientas = type("H", (), {
            "esquemas": lambda s: [{"function": {"name": "gmail_buscar", "description": "Busca correos",
                                                 "parameters": {"properties": {"consulta": {}}}}}],
            "ejecutar": self._ejecutar})()

    async def _ejecutar(self, nombre, args):
        return f"resultado de {args.get('consulta')}"

    async def completar(self, prompt, max_tokens=400, formato=None, *, solo_local=False):
        assert solo_local  # el plan nunca va a la nube
        if not self.local:
            raise RuntimeError("El modelo local no está disponible")
        self.planes += 1
        return json.dumps({"listo": False, "hechos": [], "falta": "",
                           "pasos": [{"herramienta": "gmail_buscar", "args": {"consulta": f"q{self.planes}"},
                                      "para": "buscar"}]})


async def _correr(a, origen):
    return [ev async for ev in agente.Agente(a).investigar("¿cuándo llega mi pedido?", origen, "")]


def test_en_llamada_una_sola_ronda():
    a = _Asist()
    evs = asyncio.run(_correr(a, "llamada"))
    assert a.planes == 1  # planea una vez, busca y contesta con lo crudo
    assert evs[-1]["t"] == "informe" and "resultado de q1" in evs[-1]["texto"]


def test_sin_modelo_local_no_investiga():
    a = _Asist(local=False)
    evs = asyncio.run(_correr(a, "telefono"))
    assert [(e["t"], e["texto"]) for e in evs] == [("informe", "")]  # contesta como siempre, con su memoria
    assert evs[0]["hizo"]["consultas"] == 0

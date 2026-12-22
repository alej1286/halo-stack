import asyncio
import json

from cerebro import agente, proactivo
from cerebro.verdad import sin_respaldo


FUENTE = ("De: Banco Ejemplo <avisos@ejemplo.com>\nFecha: Thu, 18 Dec 2026 10:02:11 -0500\n"
          "Su pago de $1,250.50 vence el 05/01/2027. Numero de cuenta terminada en 4417. Atentamente, Marta Ruiz.")


def test_lo_que_esta_en_la_fuente_pasa():
    assert sin_respaldo("El 18/12/2026 el Banco Ejemplo aviso que el pago de 1,250.50 dolares vence el "
                        "5 de enero de 2027 (cuenta 4417, firma Marta Ruiz).", FUENTE) == []


def test_lo_inventado_se_detecta():
    raros = sin_respaldo("El pago de 1,350.50 dolares vence el 06/01/2027 y lo firma Pedro Gomez.", FUENTE)
    assert {"1,350.50", "06/01/2027", "Pedro", "Gomez"} <= set(raros)


def test_agente_descarta_hechos_sin_respaldo():
    class A:
        herramientas = type("H", (), {
            "esquemas": lambda s: [{"function": {"name": "gmail_buscar", "description": "Busca correos",
                                                 "parameters": {"properties": {"consulta": {}}}}}]})()
        rondas = 0

        async def completar(self, prompt, max_tokens=400, formato=None, *, solo_local=False):
            self.rondas += 1
            if self.rondas == 1:
                return json.dumps({"listo": False, "hechos": [], "pasos": [
                    {"herramienta": "gmail_buscar", "args": {"consulta": "pago"}, "para": "ver"}]})
            return json.dumps({"listo": True, "hechos": ["El pago de 1,250.50 vence el 05/01/2027",
                                                         "El pago de 9,999 vence el 01/02/2027"], "pasos": []})

    async def ejecutar(nombre, args):
        return FUENTE
    a = A()
    a.herramientas.ejecutar = ejecutar

    async def correr():
        return [ev async for ev in agente.Agente(a).investigar("¿cuando vence mi pago?", "telefono", "")]
    informe = asyncio.run(correr())[-1]["texto"]
    assert "1,250.50" in informe.split("Lo que se encontró")[0] if "Lo que se encontró" in informe else True
    assert "9,999" not in informe and "01/02/2027" not in informe


def test_aviso_con_invento_usa_el_texto_original():
    t = proactivo._sin_inventos("Marta Ruiz dice que debes 5,000 dolares", FUENTE, "texto original del correo")
    assert t == "texto original del correo"
    assert proactivo._sin_inventos("Marta Ruiz recuerda el pago de 1,250.50", FUENTE, "x") == \
        "Marta Ruiz recuerda el pago de 1,250.50"

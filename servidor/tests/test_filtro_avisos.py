import asyncio
import json
from types import SimpleNamespace

from cerebro import filtro_avisos as fa

REPETIDOS = [
    ("💸 Algo raro en tu banco: Uber te cobró 106.43 el 27/12; normalmente son unos 3.29.",
     "🧭 Até cabos: El Uber te cobró 106.43 el 27/12, mucho más de lo habitual. Revisa con el banco."),
    ("⏰ Hoy a las 11:00: servicio de mantenimiento para el 2024 Buick Encore GX (luz de motor)",
     "⏰ Hoy a las 11:00: cita de servicio para el vehículo 2024 Buick Encore GX"),
    ("💬 Tus grupos: En el grupo te están preguntando directamente si el cargo que hay que negar es el de no admitido",
     "💬 Tus grupos: En el grupo te están preguntando si el cargo que hay que negar es el de no admitido."),
]
DISTINTOS = [
    ("💬 Mensaje importante: WhatsApp · Grupo X: En el grupo te preguntan si te cambiaron el MSC a IOE.",
     "💬 Mensaje importante: WhatsApp · Grupo X: Grupo X te pregunta para qué día te pusieron la cita."),
    ("🔔 Correo importante: Confirmaron tu cita de servicio del carro",
     "🧭 Até cabos: El Uber te cobró 106.43 el 27/12, mucho más de lo habitual."),
]


def test_repetidos_con_otras_palabras():
    for a, b in REPETIDOS:
        assert fa.repetido(a, [b]), a


def test_distintos_no_se_confunden():
    for a, b in DISTINTOS:
        assert not fa.repetido(a, [b]), a


def test_de_sistema():
    assert fa.de_sistema("🛠️ Modelos en pausa: 4", "")
    assert fa.de_sistema("🧩 Completé tu memoria", "")
    assert not fa.de_sistema("🔔 Correo importante", "tu cita")


class Mem:
    async def buscar_hibrido(self, q, k=6):
        return [], []


def test_juicio_local_y_sin_modelo_pasa():
    async def completar(prompt, max_tokens=0, formato=None, solo_local=False):
        assert solo_local
        return json.dumps({"avisar": False, "por_que": "promocion"})
    e = SimpleNamespace(mem=Mem(), asistente=SimpleNamespace(completar=completar))
    assert asyncio.run(fa.vale_la_pena(e, "🔔 Correo", "oferta", [])) == (False, "promocion")

    async def roto(*a, **k):
        raise RuntimeError("sin modelo")
    e2 = SimpleNamespace(mem=Mem(), asistente=SimpleNamespace(completar=roto))
    assert asyncio.run(fa.vale_la_pena(e2, "🔔 Correo", "tu plazo vence", []))[0] is True


def test_un_resumen_largo_no_se_traga_lo_nuevo():
    largo = ("📬 Lo demás que llegó (3): - Oscar Health: Oscar Unlocks ha vuelto con recompensas\n"
             "- Google: compartiste datos de tu cuenta con waze\n- En el grupo comentan cambios en politicas de casos")
    assert not fa.repetido("🔔 Correo importante: Tu cita biometrica de USCIS es el 8 de enero en Miami", [largo])
    assert fa.repetido("🔔 Correo importante: Oscar Unlocks ha vuelto con recompensas nuevas", [largo])


def test_aviso_largo_de_grupos_no_choca_con_un_correo():
    correo = ("🔔 Correo importante: De Williamson Cadillac: Service Appointment Confirmation. Confirmaron tu cita "
              "en Williamson Cadillac para el 12/30/2026 a las 11:00")
    grupos = ("📌 De tus grupos, sobre tus temas: — Expedientes\n• 3:48 PM, 12/28/2026 me dijeron en el social que "
              "no tengo que hacer nada hasta que tenga la residencia\n• 4:01 PM, 12/28/2026 alguien que haya hecho "
              "mandamus y el abogado le pidio cartas de empleadores y escuelas\n\n— Otro grupo\n• 4:17 PM, 12/28/2026 "
              "me cambiaron el juez para la proxima cita")
    assert not fa.repetido(grupos, [correo])
    assert fa.repetido(grupos, [grupos])

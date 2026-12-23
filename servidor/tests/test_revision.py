"""Antes de entregar una respuesta con datos, otra pasada razona sobre ella. Datos inventados."""
import asyncio
import json

from test_cerebro import entorno  # noqa: F401

RESP = ("Tus tramites pendientes:\n1. I-999 (ABC1234567890): sin decision.\n"
        "2. I-111 (XYZ1234567890): ya no esta pendiente, fue aprobado el 02/08/2024.")


def test_corrige_contradiccion_y_aprende(entorno):
    _, est, _, _ = entorno
    a = est.asistente
    a._ultimo_contexto = "I-999 ABC1234567890 sin decision. I-111 XYZ1234567890 aprobado el 02/08/2024."

    async def nube(prompt, *x):
        assert "RESPUESTA A REVISAR" in prompt
        return json.dumps({"ok": False, "problemas": ["incluye como pendiente un tramite aprobado"],
                           "respuesta": "Tu tramite pendiente:\n1. I-999 (ABC1234567890): sin decision.",
                           "leccion": "Si te piden lo pendiente, no incluyas lo que ya termino."})
    a._completar_nube = nube
    nueva = asyncio.run(a._revisar_respuesta("que tramites tengo pendientes", RESP, ""))
    assert nueva.startswith("Tu tramite pendiente") and "I-111" not in nueva
    assert any("pendiente" in x["regla"] for x in a.lecciones.lista())


def test_no_toca_lo_que_esta_bien_ni_acepta_inventos(entorno):
    _, est, _, _ = entorno
    a = est.asistente
    a._ultimo_contexto = "I-999 ABC1234567890 sin decision."

    async def bien(prompt, *x):
        return json.dumps({"ok": True})
    a._completar_nube = bien
    assert asyncio.run(a._revisar_respuesta("pendientes", RESP, "")) is None

    async def inventa(prompt, *x):
        return json.dumps({"ok": False, "respuesta": "Tu I-999 se aprueba el 15/03/2027 en la oficina de Tampa."})
    a._completar_nube = inventa
    assert asyncio.run(a._revisar_respuesta("pendientes", RESP, "")) is None


def test_ajuste_visible(entorno):
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    assert c.get("/lecciones", headers=h).json()["revisar"] is True
    assert c.put("/lecciones/ajustes", json={"revisar": False}, headers=h).json()["revisar"] is False

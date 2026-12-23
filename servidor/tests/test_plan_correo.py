"""Un correo que deja algo pendiente: que hay que hacer y como resolver el asunto mas importante. Datos inventados."""
import asyncio
import json
from types import SimpleNamespace

from cerebro import proactivo as P


def _p(respuesta):
    async def nube(prompt, *a):
        assert "Lo que sabes de el" in prompt and "tramite I-999" in prompt
        return json.dumps(respuesta)

    async def buscar(q, k=6):
        return [{"texto": "El usuario tiene pendiente el tramite I-999 con su abogada Ana."}], []
    p = P.Proactivo.__new__(P.Proactivo)
    p.e = SimpleNamespace(asistente=SimpleNamespace(_completar_nube=nube), mem=SimpleNamespace(buscar_hibrido=buscar))
    return p


def test_plan_con_pasos_y_sin_inventos():
    cuerpo = "Necesitamos su firma en el formulario antes del 15 de enero de 2027 para el tramite I-999."
    p = _p({"pendiente": "Firmar el formulario antes del 15 de enero de 2027.",
            "problema": "Es para su tramite I-999.",
            "pasos": ["Firmar y enviar el formulario a su abogada Ana.", "Llamar al 305-555-0199 para confirmar."]})
    t = asyncio.run(p._plan("Ana <ana@x.example>", "Firma pendiente", "hoy", cuerpo, "", cuerpo))
    assert "📌 Pendiente: Firmar" in t and "🎯" in t and "1. Firmar" in t
    assert "305-555-0199" not in t  # un paso con un telefono que no esta en el correo no se sugiere


def test_sin_pendiente_no_agrega_nada():
    p = _p({"pendiente": "", "pasos": []})
    assert asyncio.run(p._plan("x", "Boletin", "hoy", "Noticias del tramite I-999", "", "Noticias")) == ""
    p2 = _p({"pendiente": "Pagar 900 dolares el 3 de marzo.", "pasos": []})  # inventado
    assert asyncio.run(p2._plan("x", "Aviso", "hoy", "Su cuenta del tramite I-999", "", "Su cuenta")) == ""

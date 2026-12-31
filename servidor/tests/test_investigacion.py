import asyncio
import json
from types import SimpleNamespace

from cerebro import investigacion as inv


def test_mejores_paginas_oficiales_primero_sin_redes():
    urls = ["https://www.youtube.com/watch?v=1", "https://blog.ejemplo.com/a", "https://www.uscis.gov/i-485",
            "https://blog.ejemplo.com/b", "https://otro.com/c"]
    assert inv.mejores(urls) == ["https://www.uscis.gov/i-485", "https://blog.ejemplo.com/a"]


class H:
    def __init__(self):
        self.busquedas = []
        self._http = None

    async def _buscar_web(self, q, **_):
        self.busquedas.append(q)
        return f"1. x\n   y\n   https://www.uscis.gov/{len(self.busquedas)}"


def test_investiga_sin_repetir_y_devuelve_datos_con_fuente(monkeypatch):
    async def pagina(h, url):
        return "Texto oficial con el costo y los requisitos."
    monkeypatch.setattr(inv, "_texto_pagina", pagina)

    async def rapido(prompt, max_tokens=0, espera=0, sin_claude=False):
        assert sin_claude
        if "Parte la investigacion" in prompt:
            return json.dumps({"preguntas": [{"pregunta": "costo", "busqueda": "fee form"},
                                             {"pregunta": "costo otra vez", "busqueda": "form fee"},
                                             {"pregunta": "requisitos", "busqueda": "requirements form"}]})
        if "costo" in prompt.split("Paginas")[0]:
            return json.dumps({"datos": [{"dato": "Cuesta 100 dolares", "fuente": "https://www.uscis.gov/1"}],
                               "completa": True})
        return json.dumps({"datos": [], "completa": False, "falta": "lista de documentos",
                           "otra_busqueda": "documents list form"})
    e = SimpleNamespace(asistente=SimpleNamespace(completar_rapido=rapido))
    h = H()
    r = asyncio.run(inv.investigar(e, h, "cuanto cuesta y que piden"))
    assert "Cuesta 100 dolares [https://www.uscis.gov/1]" in r
    assert r.count("Cuesta 100 dolares") == 1  # el mismo dato no se repite
    assert "No puedo confirmar: lista de documentos" in r
    assert len(h.busquedas) == len({" ".join(sorted(q.split())) for q in h.busquedas})  # nada repetido
    assert "documents list form" in h.busquedas  # una busqueda mas, dirigida a lo que faltaba


def test_sin_relleno_quita_el_avance_dicho_en_voz_alta():
    from cerebro.charla.filtros import SinRelleno, _con_respaldo_propio
    r = SinRelleno()
    assert r.pasar("Ya tengo el costo y los documentos; me falta confirmar el tiempo de espera.") \
        + r.antes_de_herramienta() == ""
    r = SinRelleno()
    assert (r.pasar("Ya tienes cita el lunes. ") + r.fin()).strip() == "Ya tienes cita el lunes."
    resp = "- Copia de tu I-94.\n| En línea | $470 |\nCuota de $105 según [x](https://a.b/c).\nCristina dijo 180 días."
    assert _con_respaldo_propio("Copia", resp) and _con_respaldo_propio("$105", resp)
    assert not _con_respaldo_propio("180", resp)

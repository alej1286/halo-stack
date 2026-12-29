import asyncio
import json
from types import SimpleNamespace

from cerebro import grupos_utiles as gu


class Mem:
    async def buscar_hibrido(self, q, k=6):
        return [{"texto": "El usuario tiene abierto un tramite de licencia de pesca comercial"}], []


class Asis:
    def __init__(self, juzga=True):
        self.juzga = juzga
        self.prompts = []

    async def completar(self, prompt, max_tokens=400, formato=None, solo_local=False):
        assert solo_local  # datos suyos: nunca a la nube
        self.prompts.append(prompt)
        if "Saca SUS asuntos" in prompt:
            return json.dumps({"temas": [{"tema": "licencia de pesca comercial",
                                          "claves": ["licencia de pesca", "permiso de pesca", "FWC", "fishing license"]}]})
        if not self.juzga:
            raise RuntimeError("sin modelo local")
        return json.dumps({"utiles": [2]})


def _e(tmp_path, juzga=True):
    return SimpleNamespace(cfg=SimpleNamespace(carpeta=tmp_path), mem=Mem(), asistente=Asis(juzga))


LARGO = ("A mi me aprobaron la licencia de pesca en 3 semanas, pidieron el registro del bote, el seguro y una foto. "
         "Fui a la oficina de la FWC sin cita a las 8 de la manana y me atendieron rapido. ") * 8

GRUPOS = [{"chat": "Pescadores", "mensajes": [
    {"cuando": "09:00", "texto": "Buenos dias a todos, bendiciones", "tipo": "texto"},
    {"cuando": "09:05", "texto": LARGO, "tipo": "nota de voz"},
    {"cuando": "09:10", "texto": "Alguien vende una nevera usada en buen estado? escribanme", "tipo": "texto"},
]}]


def test_temas_salen_de_la_memoria_y_se_guardan(tmp_path):
    e = _e(tmp_path)
    t = asyncio.run(gu.temas(e))
    assert t[0]["tema"] == "licencia de pesca comercial"
    assert (tmp_path / gu.ARCHIVO).exists()
    asyncio.run(gu.temas(e))  # el segundo dia no: se usa lo guardado
    assert sum("Saca SUS asuntos" in p for p in e.asistente.prompts) == 1


def test_lo_util_sale_completo_y_lo_demas_no(tmp_path):
    e = _e(tmp_path)
    ut = asyncio.run(gu.utiles(e, GRUPOS))
    assert len(ut) == 1 and ut[0]["texto"] == LARGO.strip()  # entero, sin cortar
    txt = gu.formatear(ut)
    assert LARGO.strip() in txt and "nevera" not in txt and "Pescadores" in txt


def test_sin_modelo_local_filtra_por_palabras(tmp_path):
    e = _e(tmp_path, juzga=False)
    ut = asyncio.run(gu.utiles(e, GRUPOS))
    assert [m["cuando"] for m in ut] == ["09:05"]


def test_fijos_del_usuario_se_suman(tmp_path):
    (tmp_path / gu.ARCHIVO).write_text(json.dumps({"temas": [], "cuando": 9e12,
                                                   "fijos": [{"tema": "nevera", "claves": ["nevera"]}]}))
    t = asyncio.run(gu.temas(_e(tmp_path)))
    assert [x["tema"] for x in t] == ["nevera"]


def test_coincidencias_palabra_completa():
    assert gu.coincidencias("Fui a la FWC hoy", ["fwc"]) == 1
    assert gu.coincidencias("fwcx", ["fwc"]) == 0


def test_repetidos_una_sola_vez(tmp_path):
    e = _e(tmp_path, juzga=False)
    ut = asyncio.run(gu.utiles(e, GRUPOS + GRUPOS))
    assert len(ut) == 1


def test_lo_leido_de_fondo_espera_al_resumen(tmp_path):
    from cerebro.whatsapp import GruposDelDia
    dia = GruposDelDia(SimpleNamespace(), tmp_path / "grupos_hoy.json")
    dia._agregar([{"chat": "A", "mensajes": [{"cuando": "06:50", "texto": LARGO, "tipo": "texto"}]}])
    dia._agregar([{"chat": "A", "mensajes": [{"cuando": "06:50", "texto": LARGO, "tipo": "texto"},
                                            {"cuando": "07:00", "texto": "otro", "tipo": "texto"}]}])
    p = dia.pendientes()
    assert [m["cuando"] for m in p[0]["mensajes"]] == ["06:50", "07:00"]
    assert p[0]["mensajes"][0]["texto"] == LARGO  # entero
    dia.limpiar_pendientes()
    assert dia.pendientes() == []

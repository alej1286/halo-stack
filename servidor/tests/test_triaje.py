"""Criterio de los avisos: aprende de lo que el usuario abre y responde, sin que tenga que decir nada."""
import asyncio
import json
import time
from types import SimpleNamespace

from cerebro.triaje import Triaje, asunto_base, decidir, direccion, dominio


def _con_datos(tmp_path):
    t = Triaje(tmp_path)
    t.datos["remitentes"] = {
        "alertas@noticias.example.com": {"n": 148, "leidos": 9, "masivo": 148, "resp": 0, "nombre": "Alertas"},
        "oficina@abogada.example": {"n": 2, "leidos": 2, "masivo": 0, "resp": 21, "nombre": "Abogada"},
        "digest@correo.example.com": {"n": 10, "leidos": 8, "masivo": 10, "resp": 0, "nombre": "Correo Postal"},
        "empleos@red.example.com": {"n": 11, "leidos": 0, "masivo": 11, "resp": 0, "nombre": "Ofertas de empleo"},
    }
    return t


def test_direcciones_y_asuntos():
    assert direccion('"Banco" <No-Reply@Alerts.Banco.com>') == "no-reply@alerts.banco.com"
    assert dominio("x@mail.creditos.com") == "creditos.com" and dominio("a@b.gov.uk") == "b.gov.uk"
    assert asunto_base("Re: Your Daily Digest for Mon, 12/21") == asunto_base("Your Daily Digest for Mon, 12/28")


def test_aprende_de_lo_que_abres(tmp_path):
    t = _con_datos(tmp_path)
    assert t.senal("alertas@noticias.example.com")["tipo"] == "ignorado"
    assert t.senal("oficina@abogada.example")["tipo"] == "persona"
    assert t.senal("digest@correo.example.com")["tipo"] == "lees"
    assert t.senal("nadie@nuevo.example")["tipo"] == "nuevo"
    # un remitente nuevo de un dominio conocido hereda como lo tratas
    assert t.senal("otra@red.example.com")["tipo"] == "ignorado"
    assert "abrio 9" in t.describir("alertas@noticias.example.com")


def test_decision_con_sentido_comun(tmp_path):
    t = _con_datos(tmp_path)
    ign, per = t.senal("alertas@noticias.example.com"), t.senal("oficina@abogada.example")
    # una alerta de noticias que casi nunca abres no te interrumpe aunque el modelo diga "ahora"
    assert decidir("ahora", False, True, ign, None) == "resumen"
    # pero algo grave (dinero, seguridad, un plazo tuyo) si
    assert decidir("ahora", True, True, ign, None) == "ahora"
    assert decidir("ahora", False, False, per, None) == "ahora"
    # masivo de alguien con quien no tratas: al resumen
    assert decidir("ahora", False, True, t.senal("nadie@nuevo.example"), None) == "resumen"
    # quien te escribe y con quien tratas (tu abogada) no espera al resumen
    assert decidir("resumen", False, False, per, None) == "ahora"
    assert decidir("resumen", False, True, per, None) == "resumen"  # su boletin masivo si espera
    # una palabra que no es nivel: lo grave no se pierde
    assert decidir("critico", True, False, ign, None) == "ahora"
    assert decidir("cualquiera", False, False, ign, None) == "resumen"
    # lo que el usuario pida manda
    assert decidir("ahora", False, False, per, "silenciar") == "nada"
    assert decidir("nada", False, True, ign, "importante") == "ahora"


def test_aprende_solo_si_no_abres_lo_que_te_avisa(tmp_path):
    t = _con_datos(tmp_path)
    addr = "digest@correo.example.com"
    assert t.senal(addr)["tipo"] == "lees"
    hace = time.time() - 25 * 3600
    t.datos["avisados"] = {"a1": {"addr": addr, "t": hace}, "a2": {"addr": addr, "t": hace},
                           "nuevo": {"addr": addr, "t": time.time()}}

    async def api(metodo, url, **kw):
        return SimpleNamespace(json=lambda: {"labelIds": ["UNREAD", "INBOX"]})

    assert asyncio.run(t.revisar_reacciones(SimpleNamespace(api=api))) == 2
    assert t.senal(addr)["tipo"] == "ignorado"  # te aviso dos veces y no abriste ninguno
    assert list(t.datos["avisados"]) == ["nuevo"]  # el de hoy espera su dia
    assert "abrio 0 de 2" in t.describir(addr)


def test_opinar_por_nombre_y_no_repetir(tmp_path):
    t = _con_datos(tmp_path)
    assert t.opinar("las ofertas de empleo", "silenciar") == ["addr:empleos@red.example.com"]
    assert t.regla("empleos@red.example.com") == "silenciar"
    assert Triaje(tmp_path).regla("empleos@red.example.com") == "silenciar"  # queda guardado
    t.opinar("empleos@red.example.com", "normal")
    assert t.regla("empleos@red.example.com") is None
    assert not t.repetido("digest@correo.example.com", "Your Daily Digest for Mon, 12/21")
    assert t.repetido("digest@correo.example.com", "Your Daily Digest for Mon, 12/21")


def test_resumen_del_dia_junto_y_silencioso(tmp_path):
    from cerebro.config import Config
    from cerebro.proactivo import Proactivo
    cfg = Config(tmp_path / "config.toml")
    entregas = []

    class Mem:
        def guardar_intercambio(self, *a):
            pass

    async def avisar(que, **k):
        if que == "aviso":
            entregas.append(k)

    class Asis:
        async def completar(self, prompt, max_tokens=400, formato=None):
            assert "tema X" in prompt
            return "- Dos alertas de noticias sobre el tema X, nada que tengas que hacer."

        async def _aprender_de_fuentes(self, *a):
            pass

    p = Proactivo(SimpleNamespace(cfg=cfg, mem=Mem(), avisar=avisar, asistente=Asis()))
    p.triaje.al_resumen("correo", "Alertas: tema X", "noticia 1")
    p.triaje.al_resumen("correo", "Alertas: tema X", "noticia 2")
    texto = asyncio.run(p.resumen_avisos())
    assert "tema X" in texto and entregas[0]["silencioso"] is True and "(2)" in entregas[0]["titulo"]
    assert asyncio.run(p.resumen_avisos()) == ""  # ya entregado
    assert json.loads((tmp_path / "triaje.json").read_text("utf-8"))["resumen"] == []

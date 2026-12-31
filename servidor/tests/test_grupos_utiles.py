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


def test_filtra_lo_util(tmp_path):
    ut = asyncio.run(gu.utiles(_e(tmp_path), GRUPOS))
    assert len(ut) == 1 and ut[0]["texto"] == LARGO.strip()


BUENO = {"tema": "Licencia de pesca", "idea": "A una persona se la aprobaron en 3 semanas; llevo el registro del bote, seguro "
         "y foto, y en la FWC la atendieron sin cita.", "sirve": "Puedes ir preparando esos papeles"}


def _resume(tmp_path, *respuestas, **k):
    e, dadas = _e(tmp_path), []

    async def completar(prompt, max_tokens=400, formato=None, solo_local=False):
        assert solo_local
        dadas.append(prompt)
        r = respuestas[min(len(dadas), len(respuestas)) - 1]
        if isinstance(r, Exception):
            raise r
        return json.dumps({"puntos": r})
    e.asistente.completar = completar
    ut = [{"chat": "Pescadores", "cuando": "09:05", "texto": LARGO.strip(), "tipo": "texto"}]
    return gu.resumir(e, ut, [{"tema": "licencia de pesca", "claves": []}], **k), dadas


def test_resume_por_ideas_y_no_pega_el_mensaje(tmp_path):
    copia = {"tema": "Pesca", "idea": LARGO[:180], "sirve": ""}
    tarea, dadas = _resume(tmp_path, [copia], [BUENO])
    puntos = asyncio.run(tarea)
    assert puntos == [BUENO] and len(dadas) == 2 and "copiado de un mensaje" in dadas[1]
    txt = gu.formatear(puntos)
    assert txt.startswith("• Licencia de pesca: A una persona") and "→ Puedes ir preparando esos papeles." in txt
    tarea, _ = _resume(tmp_path, [copia])  # si insiste en copiar, no se entrega
    assert asyncio.run(tarea) == []


def test_no_inventa_y_si_no_hay_nada_calla(tmp_path):
    inventa = {**BUENO, "idea": "A una persona se la aprobaron en 11 meses despues de pagar 940 dolares en la oficina."}
    tarea, _ = _resume(tmp_path, [inventa, BUENO])
    assert asyncio.run(tarea) == [BUENO]
    tarea, dadas = _resume(tmp_path, [], dicho=["Pesca: ya lo sabes"])
    assert asyncio.run(tarea) == [] and "ya lo sabes" in dadas[0]


def test_aviso_resumido_una_vez_y_sin_modelo_se_reintenta(tmp_path, monkeypatch):
    from cerebro.proactivo import Proactivo
    p = Proactivo.__new__(Proactivo)
    dichos, falla = [], [True]
    p.datos = {"version_ideas": 1}
    p._guardar = lambda: None
    p.e = SimpleNamespace(whatsapp=SimpleNamespace(conf={"activo": True}, dia=SimpleNamespace(pendientes=lambda: GRUPOS, _hoy=lambda: {})))

    async def avisar(texto, titulo, **k):
        dichos.append(texto)
        return True

    async def utiles(e, g, t=None):
        return [{"chat": "Pescadores", "cuando": "09:05", "texto": LARGO.strip()}]

    async def resumir(e, m, t=None, comprobado="", dicho=None):
        if falla[0]:
            raise RuntimeError("sin modelo local")
        return [BUENO]
    async def temas(e, forzar=False):
        return []

    async def lo_demas(*a):
        return [{"tema": "Feria", "idea": "El sabado hay feria en el parque.", "sirve": ""}]
    p.avisar = avisar
    monkeypatch.setattr(gu, "temas", temas)
    monkeypatch.setattr(gu, "lo_demas", lo_demas)
    monkeypatch.setattr(gu, "utiles", utiles)
    monkeypatch.setattr(gu, "resumir", resumir)
    with __import__("pytest").raises(RuntimeError):
        asyncio.run(p.avisar_grupos_tuyos())
    assert not dichos and not p.datos.get("grupos_juzgados")
    falla[0] = False
    assert asyncio.run(p.avisar_grupos_tuyos()) == 1
    assert LARGO[:60] not in dichos[0] and p.datos["grupos_ideas"]
    assert "Feria" not in dichos[0]  # no es de sus temas: sale solo si pregunta
    assert asyncio.run(p.avisar_grupos_tuyos()) == 0 and len(dichos) == 1
    assert "Feria" in asyncio.run(p.ideas_de_grupos(False))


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


def test_no_junta_un_mes_con_el_ano_de_otro():
    f = ("PT aprobado, aplique agosto 2024\nsoy del dia 12 de junio del 2025\nIOE de dic 23 del 2024\nesperando desde marzo del 25\n"
         "Tuviste actualizaciones / El 11 de julio")
    assert not gu.fechas_mal("Aprobaron casos de agosto y diciembre de 2024 y de junio de 2025; otro espera desde marzo de 2025", f)
    assert len(gu.fechas_mal("Aprobaron casos de junio y agosto de 2024", f)) == 1  # junio era de 2025
    assert "diciembre de 2024" in gu.fechas_mal("un caso de diciembre de 2023", f)[0]
    assert gu.fechas_mal("hubo un movimiento en julio", f) == [] and gu.fechas_mal("en enero cambia la regla", f)
    assert gu.fechas_mal("respondieron de octubre hasta diciembre de 2024", f + "\nyo lo hice el 21 de octubre")
    assert not gu.fechas_mal("mayor tiempo, abrir la cuenta y marcar; septimo dia", f)


def test_lo_demas_no_repite_tus_temas(tmp_path):
    e, vistos = _e(tmp_path), []

    async def completar(prompt, **k):
        vistos.append(prompt)
        return json.dumps({"puntos": [{"tema": "Feria", "idea": "El sabado hay una feria gratis de salud en el parque.", "sirve": ""}]})
    e.asistente.completar = completar
    tuyo = {"chat": "P", "cuando": "", "texto": "Me aprobaron la licencia de pesca en tres semanas"}
    g = [{"chat": "P", "mensajes": [tuyo, {"texto": "Me aprobaron la licencia de pesca en tres semanas\nFelicidades amigo"},
                                    {"texto": "Este sabado hay feria de salud gratis en el parque grande"}]}]
    r = asyncio.run(gu.lo_demas(e, g, [tuyo], [], [BUENO]))
    assert r[0]["tema"] == "Feria" and "Felicidades" not in vistos[0] and "feria de salud" in vistos[0]


def test_preguntar_por_los_grupos_no_trae_los_mensajes(tmp_path):
    from cerebro.charla.patrones import pide_resumen_grupos as P
    from cerebro.whatsapp import GruposDelDia
    assert P("¿Qué se habló en mis grupos de WhatsApp?") and P("resumen de los grupos de hoy")
    assert not P("que dijeron en los grupos sobre la reunion del lunes")

    async def nada():
        return []
    dia = GruposDelDia(SimpleNamespace(chats_de_grupos=nada), tmp_path / "grupos_hoy.json")
    dia.guardar_resumen("⭐ Para ti:\n• Pesca: sirve.")
    dia._agregar([{"chat": "A", "mensajes": [{"cuando": "09:00", "texto": LARGO, "tipo": "texto"}]}])

    async def ideas(esperar=True):
        return "• Bote: hay que registrarlo."
    assert LARGO[:40] in asyncio.run(dia.al_dia())  # sin resumidor: como antes
    dia.ideas = ideas
    t = asyncio.run(dia.al_dia())
    assert "registrarlo" in t and LARGO[:40] not in t
    assert LARGO[:40] in asyncio.run(dia.al_dia(crudo=True))  # pregunta concreta: con los mensajes
    t = asyncio.run(dia.para_leer())
    assert t.startswith("⭐ Para ti") and "Después de las" in t and LARGO[:40] not in t

    async def falla(esperar=True):
        return None
    dia.ideas = falla
    assert asyncio.run(dia.para_leer()) is None

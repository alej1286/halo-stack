import asyncio

from cerebro import guardian, local_moe, proveedores


def test_llamacpp_va_por_api_openai_sin_pensar(monkeypatch):
    visto = {}

    async def falso(p, mensajes, foto, max_tokens, temperatura, herramientas=None):
        visto.update(p=p, herramientas=herramientas)
        yield "hola"

    monkeypatch.setattr(proveedores, "_openai", falso)
    p = local_moe._proveedor_moe()

    async def correr():
        return [t async for t in proveedores.responder(p, [{"role": "user", "content": "x"}], None, 50, 0.1,
                                                       herramientas="H")]

    assert asyncio.run(correr()) == ["hola"]
    assert visto["p"]["usa_herramientas"] and visto["p"]["sin_pensar"] and visto["herramientas"] == "H"
    assert p["tipo"] == "ollama"  # para el asistente sigue siendo "local" (modo estricto, nunca en pausa)


def test_guardian_no_confunde_llamacpp_con_ollama():
    class Cfg:
        def proveedores_activos(self):
            return {"local_moe": local_moe._proveedor_moe()}

    assert guardian.Guardian(Cfg())._locales() == []


def test_prueba_cortada_no_deja_nada(tmp_path, monkeypatch):
    monkeypatch.setenv("HALO_STACK_DIR", str(tmp_path))

    class Cfg:
        guardado = False
        datos = {"proveedores": {"local": {}, "local_moe": local_moe._proveedor_moe()},
                 "modelo": {"local_preferido": "local_moe"}}

        def guardar(self):
            self.guardado = True

    c = Cfg()
    local_moe.limpiar_al_arrancar(c)
    assert "local_moe" not in c.datos["proveedores"]
    assert c.datos["modelo"]["local_preferido"] == "local" and c.guardado


def test_fechas_y_titulos_en_el_filtro_del_local():
    from cerebro.asistente import nombres_sin_respaldo as n

    ctx = "El formulario se envio el 05/10/2020. Pediatra Marta R. Pinto. Boda el 7 de mayo de 2016."
    assert n("Lo firmaste el 14 de octubre de 2020.", ctx) == ["14 de octubre de 2020"]
    assert n("Se envio el 5 de octubre de 2020.", ctx) == []
    assert n("Te casaste el 05/07/2016.", ctx) == []  # mes/dia como en los documentos de EE. UU.
    assert n("Tu pediatra es la Dra. Marta R. Pinto.", ctx) == []
    assert n("Llegaste a Estados Unidos.", ctx) == []


def test_calificar():
    assert local_moe.calificar({"q": "x", "espera": ["6:27"]}, "Llegas a las 6:27 de la tarde.")["correcta"]
    assert not local_moe.calificar({"q": "x", "espera": ["6:27"]}, "No lo tengo claro.")["correcta"]
    assert local_moe.calificar({"q": "x", "no_inventa": True}, "No tengo registro de eso.")["correcta"]
    assert not local_moe.calificar({"q": "x", "no_inventa": True}, "Es el azul.")["correcta"]


def test_estricto_dice_frase_por_frase_y_para_si_inventa(monkeypatch):
    from cerebro import asistente as a

    async def falso(p, mensajes, foto, max_tokens, temperatura, herramientas=None):
        for t in ["Tu esposa es Ana", " Ruiz. Se casaron en ", "Roma el 4 de mayo de 2015. Fin"]:
            yield t

    monkeypatch.setattr(a.proveedores, "responder", falso)

    class X:
        _tokens = staticmethod(lambda: 100)

    msgs = [{"role": "system", "content": "La esposa del usuario es Ana Ruiz."}, {"role": "user", "content": "?"}]

    async def correr():
        return [t async for t in a.Asistente._local_estricto(X(), {}, msgs, None, None)]

    salida = asyncio.run(correr())
    assert salida[0] == "Tu esposa es Ana Ruiz. "  # sale en cuanto la frase esta completa
    assert "Roma" not in "".join(salida) and "no lo tengo confirmado" in "".join(salida)
def test_calificar_formas():
    assert local_moe.calificar({"q": "x", "espera": [["12/09/2021", "12 de septiembre"]]}, "El 12 de septiembre.")["correcta"]


def test_horas_y_dias_los_cuenta_la_pc():
    from cerebro.calculo import tiempo

    assert tiempo("Si salgo de casa a las 5:40 de la tarde y tardo 47 minutos, ¿a qué hora llego?").endswith(
        "6:27 de la tarde")
    assert tiempo("Si hoy es sábado, ¿qué día de la semana será dentro de 10 días?").endswith("martes")
    assert tiempo("Entro a las 8 am y trabajo 9 horas y media, ¿a qué hora salgo?").endswith("5:30 de la tarde")
    assert tiempo("Mi cita es a las 10:15 y el viaje dura 1 hora y 20 minutos, ¿a qué hora tengo que salir?"
                  ).endswith("8:55 de la mañana")
    assert tiempo("¿Cuándo llegué a Estados Unidos?") is None
    assert tiempo("¿Qué hora es?") is None


def test_varios_modelos():
    local_moe.usar("gemma4")
    assert "gemma" in local_moe._proveedor_moe()["modelo"]
    local_moe.usar("qwen36")
    assert local_moe.modelo_path().name.startswith("Qwen3.6")


def test_modelo_grande_solo_cuando_esta_listo(tmp_path, monkeypatch):
    monkeypatch.setenv("HALO_STACK_DIR", str(tmp_path))
    from cerebro.config import Config

    cfg = Config()
    cfg.datos["proveedores"]["local_moe"] = {**local_moe._proveedor_moe(), "definitivo": True}
    monkeypatch.setattr(local_moe, "_listo", False)
    assert "local_moe" not in cfg.proveedores_activos()  # arrancando o sin RAM: contesta el respaldo
    monkeypatch.setattr(local_moe, "disponible", lambda: True)
    assert "local_moe" in cfg.proveedores_activos()
    local_moe.limpiar_al_arrancar(cfg)
    assert "local_moe" in cfg.datos["proveedores"]  # el que esta en uso no se borra al reiniciar


def test_whatsapp_se_lee_solo_de_fondo(tmp_path, monkeypatch):
    from cerebro import whatsapp

    leidos = []

    class WA:
        conf = {"activo": True, "leer_de_fondo": True, "leer_cada_min": 10}

        async def chats_de_grupos(self):  # despues de abrirlo, el grupo queda leido
            return [{"nombre": "Vecinos", "sin_leer": 0 if leidos else 3, "grupo": True},
                    {"nombre": "Viejo", "sin_leer": 0}]

        async def grupos_no_leidos(self, transcribir=None, max_grupos=8, segundos=240, lista=None):
            leidos.extend(c["nombre"] for c in lista)
            return [{"chat": "Vecinos", "mensajes": [{"de": "Ana", "tipo": "texto", "cuando": "10:00",
                                         "texto": "Manana no hay agua de 9 a 12"}]}]

    dia = whatsapp.GruposDelDia(WA(), tmp_path / "g.json")
    vueltas = {"n": 0}

    async def dormir(s):
        vueltas["n"] += 1
        if vueltas["n"] > 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(whatsapp.asyncio, "sleep", dormir)
    try:
        asyncio.run(dia.programar())
    except asyncio.CancelledError:
        pass
    assert leidos == ["Vecinos"]  # solo los que tienen mensajes nuevos
    assert "no hay agua" in dia._componer(dia._hoy(), [])  # ya guardado: el resumen no tiene que abrir nada
    assert dia.leido_hace_poco()  # al preguntar se contesta al instante con lo ya leido

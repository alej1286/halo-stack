"""Discord y grupos con el mismo criterio que el correo, y la accion lista para el "si" del usuario."""
import asyncio
import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

from cerebro.proactivo import Proactivo, decidir_chat
from cerebro.telefono import Telefono
from cerebro.triaje import Triaje


def test_decidir_chat():
    # un grupo solo interrumpe si te hablan a ti o es grave
    assert decidir_chat("ahora", False, False, "sigues", False, True) == "resumen"
    assert decidir_chat("ahora", False, True, "sigues", False, True) == "ahora"
    assert decidir_chat("ahora", True, False, "ignorado", False, True) == "ahora"
    # lo que nunca abres, o lo que la app ya te notifico, no se repite
    assert decidir_chat("ahora", False, True, "ignorado", False, False) == "resumen"
    assert decidir_chat("ahora", False, True, "nuevo", True, False) == "resumen"
    assert decidir_chat("nada", False, False, "nuevo", False, False) == "nada"
    assert decidir_chat("critico", True, False, "nuevo", False, False) == "ahora"


def test_aprende_de_lo_que_haces_con_las_notificaciones(tmp_path):
    t = Triaje(tmp_path)
    tel = Telefono()
    tel.al_quitar = t.reaccion_chat
    for _ in range(3):
        tel.notificacion({"app": "whatsapp", "chat": "Grupo de memes", "quitada": "descarto", "grupo": True})
    for _ in range(2):
        tel.notificacion({"app": "whatsapp", "chat": "Familia", "quitada": "abrio", "grupo": True})
    assert t.senal_chat("whatsapp", "Grupo de memes")["tipo"] == "ignorado"
    assert t.senal_chat("whatsapp", "Familia")["tipo"] == "sigues"
    assert "abrio 2" in t.describir_chat("whatsapp", "Familia")
    assert not tel.mensajes  # quitar una notificacion no es un mensaje
    tel.notificacion({"app": "discord", "chat": "Servidor", "texto": "hola @yo"})
    assert tel.ultimo_por_app.get("discord") and tel.mensajes[-1]["app"] == "discord"


def _proactivo(tmp_path, respuesta, discord=None):
    from cerebro.config import Config
    cfg = Config(tmp_path / "config.toml")
    cfg.datos["asistente"] = {"horas_tranquilas": "", "max_avisos_hora": 10}
    entregas, prompts = [], []

    class Mem:
        def guardar_intercambio(self, *a):
            pass

        async def buscar_hibrido(self, q, k=6):
            return [], []

        def recientes(self, minutos, maximo=8):
            return []

    async def avisar(que, **k):
        if que == "aviso":
            entregas.append(k)

    class Asis:
        _ultima = 0

        async def completar(self, prompt, max_tokens=400, formato=None):
            prompts.append(prompt)
            return json.dumps(respuesta)

        async def _aprender_de_fuentes(self, *a):
            pass

    hechos = []

    class Herr:
        pendiente = None

        async def _recordatorio_crear(self, texto, cuando):
            hechos.append(("recordatorio", texto, cuando))
            return "Recordatorio creado"

        async def _calendario_ver(self, dias=1):
            return "Sin eventos"

    e = SimpleNamespace(cfg=cfg, mem=Mem(), avisar=avisar, asistente=Asis(), herramientas=Herr(),
                        discord=discord, telefono=Telefono(), whatsapp=None)
    return Proactivo(e), entregas, prompts, hechos


def test_grupo_te_hablan_a_ti_con_accion_lista(tmp_path):
    manana = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0)
    resp = {"decisiones": [
        {"n": 1, "nivel": "ahora", "para_el": True, "aviso": "En Familia te preguntan si llevas el pan manana.",
         "propuesta": {"tipo": "recordatorio", "texto": "Llevar el pan", "cuando": manana.strftime("%Y-%m-%dT%H:%M")}},
        {"n": 2, "nivel": "ahora", "para_el": False, "aviso": "En Vecinos hablan de la basura."}]}
    p, entregas, prompts, hechos = _proactivo(tmp_path, resp)
    p.triaje.datos["yo"] = "Juan"
    p.grupos_leidos([{"chat": "Familia", "mensajes": [{"cuando": "10:00", "de": "Tia", "texto": "Juan llevas el pan?",
                                                      "tipo": "texto"}]},
                     {"chat": "Vecinos", "mensajes": [{"cuando": "10:01", "de": "X", "texto": "la basura",
                                                      "tipo": "texto"}]}])
    salida = asyncio.run(p.revisar_grupos())
    assert [s["nivel"] for s in salida] == ["ahora", "resumen"]  # el de vecinos no te habla a ti
    assert "Juan" in prompts[0] and "Tia: Juan llevas el pan?" in prompts[0]
    assert len(entregas) == 1 and "pan" in entregas[0]["texto"] and "¿Lo hago?" in entregas[0]["texto"]
    assert p.triaje.datos["resumen"][0]["texto"].startswith("En Vecinos")
    # queda esperando tu "si": se hace solo entonces
    pend = p.e.herramientas.pendiente
    assert pend and pend["hasta"] > time.time() + 1700
    assert asyncio.run(pend["hacer"]()) == "Recordatorio creado" and hechos[0][1] == "Llevar el pan"
    assert p.datos["grupos_por_juzgar"] == []


def test_propuesta_sin_fecha_real_no_se_hace(tmp_path):
    p, *_ = _proactivo(tmp_path, {})
    ayer = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    assert p.preparar_propuesta({"tipo": "recordatorio", "texto": "x", "cuando": ayer}) is None
    assert p.preparar_propuesta({"tipo": "evento", "texto": "x", "cuando": "pronto"}) is None
    assert p.preparar_propuesta({"tipo": "borrador", "texto": "hola"}) is None  # en chats no hay borrador
    assert p.preparar_propuesta({"tipo": "ninguna"}) is None


def test_discord_lee_las_menciones_y_no_repite_lo_que_la_app_ya_aviso(tmp_path):
    lotes = [[{"id": "5", "servidor_id": "g1", "servidor": "Lentes", "canal_id": "c", "autor": "Ana",
               "texto": "viejo", "cuando": "09:00"}],
             [{"id": "6", "servidor_id": "g1", "servidor": "Lentes", "canal_id": "c", "autor": "Ana",
               "texto": "@yo ¿puedes probar el firmware hoy?", "cuando": "10:00"}]]
    pedidos = []

    class DC:
        configurado = True

        async def menciones(self, desde="0", cantidad=25):
            pedidos.append(desde)
            return lotes.pop(0) if lotes else []

        async def servidores(self):
            return [{"id": "g1", "nombre": "Lentes", "menciones": 1}]

    resp = {"decisiones": [{"n": 1, "nivel": "ahora", "para_el": True, "aviso": "Ana te pide probar el firmware hoy."}]}
    p, entregas, prompts, _ = _proactivo(tmp_path, resp, DC())
    assert asyncio.run(p.revisar_discord()) == []  # la primera vez solo marca
    salida = asyncio.run(p.revisar_discord())
    assert pedidos == ["0", "5"] and salida[0]["nivel"] == "ahora" and "firmware" in prompts[-1]
    assert len(entregas) == 1 and p.datos["dc_alertas"]["g1"]["menciones"] == 1
    # al dia siguiente el contador bajo: lo leiste -> aprende
    p.e.discord.servidores = lambda: _cero()
    asyncio.run(p._reacciones_discord(p.e.discord))
    assert p.triaje.senal("dc:g1")["avisos_abiertos"] == 1
    # si la app de Discord ya te lo notifico en el telefono, va al resumen
    p.e.telefono.ultimo_por_app["discord"] = time.time()
    lotes.append([{"id": "7", "servidor_id": "g1", "servidor": "Lentes", "canal_id": "c", "autor": "Ana",
                   "texto": "@yo otra", "cuando": "11:00"}])
    assert asyncio.run(p.revisar_discord())[0]["nivel"] == "resumen" and len(entregas) == 1


async def _cero():
    return [{"id": "g1", "nombre": "Lentes", "menciones": 0}]


def test_borrador_sin_adjuntos_ni_hechos_inventados():
    from cerebro.proactivo import _BORRADOR_FALSO
    for malo in ["Hola, adjunto la pagina firmada.", "Aqui tienes la copia del documento.",
                 "He firmado la pagina 3 como indicaste.", "Here is the form.", "I have signed it."]:
        assert _BORRADOR_FALSO.search(malo), malo
    assert not _BORRADOR_FALSO.search("Gracias, quedo atento al formulario para firmarlo.")
    assert not _BORRADOR_FALSO.search("Si, mi direccion postal es la misma que mi domicilio.")

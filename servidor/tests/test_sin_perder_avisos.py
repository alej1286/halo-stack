"""Si el modelo no contesta (una llamada, poca RAM, sin internet), lo importante no se da por visto: se juzga despues."""
import asyncio
import base64
import json
from types import SimpleNamespace

import pytest
from test_criterio_chats import _proactivo

from cerebro import seguimiento
from cerebro.proveedores import ErrorProveedor

AVISO = {"nivel": "ahora", "critico": False, "aviso": "Factura de Acme por $250.", "accion": "", "motivo": "x"}


class Cerebro:
    """Contesta lo que toque de la lista; un error de la lista se lanza."""
    _ultima = 0

    def __init__(self, *respuestas):
        self.respuestas, self.veces = list(respuestas), 0

    async def completar(self, *_, **__):
        self.veces += 1
        r = self.respuestas.pop(0) if len(self.respuestas) > 1 else self.respuestas[0]
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)

    async def _aprender_de_fuentes(self, *_):
        pass


CAIDO = ErrorProveedor("sin conexion")


def _correo(p, ids):
    subidas = []

    class R:
        def __init__(self, d):
            self.d = d

        def json(self):
            return self.d

    async def api(_, url, params=None):
        if url.endswith("/messages"):
            return R({"messages": [{"id": i} for i in ids]})
        i = url.rsplit("/", 1)[1]
        return R({"id": i, "payload": {"headers": [{"name": "From", "value": f"Acme <{i}@acme.test>"}, {"name": "Subject", "value": "Factura"}],
                                       "body": {"data": base64.urlsafe_b64encode(b"Factura de Acme por $250").decode()}}})

    async def bajar(id_, maximo=3):
        subidas.append(id_)
        return [{"nombre": "f.pdf", "texto": "$250"}]

    async def ejecutar(*_):
        return ""
    h = p.e.herramientas
    h.GMAIL, h.google = "g", SimpleNamespace(api=api, conectada=True)
    h.partes_adjuntas, h.bajar_adjuntos, h.ejecutar = lambda _: True, bajar, ejecutar
    h._texto_correo = lambda _: "Factura de Acme por $250"
    p.datos.update(iniciado=True, vistos=[])
    return subidas


def test_correo_se_juzga_cuando_vuelve_el_modelo(tmp_path):
    p, entregas, *_ = _proactivo(tmp_path, {})
    subidas = _correo(p, ["m1"])
    p.e.asistente = Cerebro(CAIDO, AVISO)
    assert asyncio.run(p.revisar_correo()) == [] and p.datos["vistos"] == []
    assert len(asyncio.run(p.revisar_correo())) == 1 and len(entregas) == 1
    assert p.datos["vistos"] == ["m1"] and p.datos["sin_juzgar"] == {}
    assert subidas == ["m1"]  # el adjunto no se guarda dos veces en su Drive


def test_sin_modelo_no_se_prueba_correo_por_correo(tmp_path):
    p, *_ = _proactivo(tmp_path, {})
    _correo(p, ["m1", "m2", "m3"])
    p.e.asistente = Cerebro(CAIDO)
    asyncio.run(p.revisar_correo())
    assert p.e.asistente.veces == 1 and p.datos["vistos"] == []


def test_un_correo_imposible_no_se_intenta_para_siempre(tmp_path):
    p, *_ = _proactivo(tmp_path, {})
    _correo(p, ["m1"])
    p.e.asistente = Cerebro("esto no es json")
    for _ in range(3):
        asyncio.run(p.revisar_correo())
    assert p.datos["vistos"] == ["m1"]
    p.datos["vistos"], p.triaje.datos["hechos"], p.e.asistente = [], {}, Cerebro(CAIDO)
    asyncio.run(p.revisar_correo())
    p.datos["sin_juzgar"]["correo|m1"]["t"] -= p.REINTENTO + 1
    asyncio.run(p.revisar_correo())
    assert p.datos["vistos"] == ["m1"]


def test_mensaje_de_whatsapp_sigue_pendiente(tmp_path):
    p, entregas, *_ = _proactivo(tmp_path, {})

    async def chats(**_):
        return [{"nombre": "Mama", "vista": "¿Vienes el domingo?", "sin_leer": 1}]
    p.e.whatsapp = SimpleNamespace(conf={"activo": True}, chats=chats)
    p.e.cfg.datos["asistente"]["avisar_whatsapp"] = True
    p.datos["wa_iniciado"] = True
    p.e.asistente = Cerebro(CAIDO, {"avisos": [{"n": 1, "aviso": "Tu mama pregunta si vas el domingo."}]})
    assert asyncio.run(p.revisar_mensajes()) == []
    assert len(asyncio.run(p.revisar_mensajes())) == 1 and len(entregas) == 1
    veces = p.e.asistente.veces
    assert asyncio.run(p.revisar_mensajes()) == [] and p.e.asistente.veces == veces  # ya juzgado: no se repite


def test_un_fallo_viejo_no_le_quita_el_plazo_a_un_mensaje_nuevo(tmp_path):
    p, entregas, *_ = _proactivo(tmp_path, {})
    lista = [{"nombre": "Ana", "vista": "hola", "sin_leer": 1}]

    async def chats(**_):
        return lista
    p.e.whatsapp = SimpleNamespace(conf={"activo": True}, chats=chats)
    p.e.cfg.datos["asistente"]["avisar_whatsapp"] = True
    p.datos["wa_iniciado"] = True
    p.e.asistente = Cerebro(CAIDO, CAIDO, {"avisos": [{"n": 1, "aviso": "Tu mama pregunta si vas."}]})
    asyncio.run(p.revisar_mensajes())
    for x in p.datos["sin_juzgar"].values():  # paso mas de un dia y el primero ya lo leyo en el telefono
        x["t"] -= p.REINTENTO + 1
    lista[:] = [{"nombre": "Mama", "vista": "¿Vienes?", "sin_leer": 1}]
    assert asyncio.run(p.revisar_mensajes()) == []
    assert len(asyncio.run(p.revisar_mensajes())) == 1 and len(entregas) == 1 and p.datos["sin_juzgar"] == {}


def test_un_correo_que_hace_fallar_al_modelo_no_frena_a_los_demas(tmp_path):
    p, *_ = _proactivo(tmp_path, {})
    _correo(p, ["m3", "m2", "malo"])  # del mas nuevo al mas viejo

    async def evaluar(i, _):
        if i == "malo":
            raise CAIDO
    p._evaluar = evaluar
    asyncio.run(p.revisar_correo())
    asyncio.run(p.revisar_correo())
    assert p.datos["vistos"] == ["m2", "m3"]


def test_grupos_vuelven_a_la_cola(tmp_path):
    p, *_ = _proactivo(tmp_path, {})
    g = {"chat": "Familia", "mensajes": [{"cuando": "10:00", "de": "Tia", "texto": "¿llevas el pan?", "tipo": "texto"}]}
    p.grupos_leidos([g])
    p.e.asistente = Cerebro(CAIDO, {"decisiones": [{"n": 1, "nivel": "ahora", "para_el": True, "aviso": "Te preguntan por el pan."}]})
    with pytest.raises(ErrorProveedor):
        asyncio.run(p.revisar_grupos())
    assert p.datos["grupos_por_juzgar"] == [g]
    assert asyncio.run(p.revisar_grupos())[0]["nivel"] == "ahora" and p.datos["grupos_por_juzgar"] == []


def test_mencion_de_discord_no_se_pierde(tmp_path):
    pedidos = []

    class DC:
        configurado = True

        async def menciones(self, desde="0", cantidad=25):
            pedidos.append(desde)
            return [{"id": "6", "servidor_id": "g", "servidor": "Lentes", "canal_id": "c", "autor": "Ana", "texto": "@yo ¿puedes?", "cuando": "10:00"}]

        async def servidores(self):
            return []
    p, *_ = _proactivo(tmp_path, {}, DC())
    p.datos["dc_ultima_mencion"] = "5"
    p.e.asistente = Cerebro(CAIDO, {"decisiones": [{"n": 1, "nivel": "ahora", "para_el": True, "aviso": "Ana te pregunta."}]})
    assert asyncio.run(p.revisar_discord()) == []
    assert asyncio.run(p.revisar_discord())[0]["aviso"] == "Ana te pregunta."
    assert pedidos == ["5", "5"] and p.datos["dc_ultima_mencion"] == "6"


def _seguimiento(tmp_path, monkeypatch, completar):
    async def correos(*_):
        return [c for c in [{"id": "c1", "hilo": "h1", "de": "Seguros Faro", "asunto": "Firma", "fecha": "2031-03-01 09:00",
                             "texto": "Please sign the form"}] if c["id"] not in _[3]]
    monkeypatch.setattr(seguimiento, "_correos", correos)
    return SimpleNamespace(e=SimpleNamespace(cfg=SimpleNamespace(carpeta=tmp_path), asistente=SimpleNamespace(completar=completar),
                                             herramientas=SimpleNamespace(google=SimpleNamespace(conectada=True))))


def test_seguimiento_sin_modelo_lee_despues(tmp_path, monkeypatch):
    listo = []

    async def completar(*_, **__):
        if not listo:
            raise CAIDO
        return json.dumps({"asuntos": [{"n": 1, "tipo": "tarea", "que": "Firmar el formulario"}]})
    pro = _seguimiento(tmp_path, monkeypatch, completar)
    asyncio.run(seguimiento.revisar(pro))
    d = seguimiento.leer(tmp_path)
    assert d["vistos"] == [] and not d.get("iniciado")
    listo.append(1)
    assert asyncio.run(seguimiento.revisar(pro))["nuevos"] == 1 and seguimiento.leer(tmp_path)["iniciado"]


def test_cerrar_un_asunto_mientras_el_modelo_piensa(tmp_path, monkeypatch):
    seguimiento.guardar(tmp_path, {"asuntos": [{"id": "a", "tipo": "tarea", "que": "x", "fecha": "", "hilo": "otro", "estado": "abierto",
                                                "creado": 9e9}], "vistos": [], "iniciado": True})

    async def completar(*_, **__):
        assert seguimiento.cerrar(tmp_path, "a")
        return '{"asuntos": []}'
    asyncio.run(seguimiento.revisar(_seguimiento(tmp_path, monkeypatch, completar)))
    assert seguimiento.leer(tmp_path)["asuntos"][0]["estado"] == "cerrado"

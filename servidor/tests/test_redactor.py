"""Escribir un correo con el contexto y la voz del usuario. Datos inventados."""
import asyncio
import base64
import email

from cerebro import redactor


class _R:
    def __init__(self, d):
        self._d = d

    def json(self):
        return self._d


class _Google:
    def __init__(self):
        self.creados = []

    async def api(self, metodo, url, params=None, json=None):
        params = params or {}
        if metodo == "POST":
            self.creados.append(json)
            return _R({"id": "d1"})
        if "searchContacts" in url:
            q = params.get("query", "")
            gente = {"Lucia": ("Lucia Prado", "lucia@ejemplo.test"), "Marco": ("Marco Rey", "marco@ejemplo.test")}
            if q in gente:
                n, c = gente[q]
                return _R({"results": [{"person": {"names": [{"displayName": n}], "emailAddresses": [{"value": c}]}}]})
            return _R({"results": []})
        if url.endswith("/messages"):
            if "in:sent" in params.get("q", ""):
                return _R({"messages": [{"id": "s1"}]})
            return _R({"messages": [{"id": "m1", "threadId": "t1"}]})
        if "/threads/" in url:
            return _R({"messages": [{"id": "m1"}]})
        if "/messages/" in url:
            mid = url.rsplit("/", 1)[-1]
            texto = {"m1": "Hi Juan, please send us the signed form by Friday.", "s1": "Hi Lucia, thanks! Best, Juan"}
            return _R({"internalDate": "1900000000000", "threadId": "t1",
                       "payload": {"headers": [{"name": "From", "value": "Lucia Prado <lucia@ejemplo.test>"},
                                               {"name": "Subject", "value": "Signed form"}],
                                   "mimeType": "text/plain",
                                   "body": {"data": base64.urlsafe_b64encode(texto.get(mid, "").encode()).decode()}}})
        return _R({})


class _Mem:
    async def buscar_hibrido(self, q, k=10):
        return [{"texto": "Lucia Prado es la abogada del usuario y Marco Rey es su paralegal."}], []

    def recientes(self, minutos, maximo=8):
        return [{"pregunta": "Ya firme el formulario, hay que mandarselo a Lucia", "respuesta": "Entendido."}]


class _Boveda:
    def destapar(self, t):
        return t.replace("‹B9›", "A000111222")

    def tapar(self, t):
        return t


def _h(respuesta):
    from cerebro.herramientas import Herramientas
    h = Herramientas.__new__(Herramientas)
    h.google = _Google()
    h.mem = _Mem()
    h.boveda = _Boveda()
    h.triaje = type("T", (), {"yo": "Juan Ruiz"})()
    h.cfg = type("C", (), {"carpeta": "/tmp"})()
    vio = []

    async def escribir(prompt, n):
        vio.append(prompt)
        return respuesta
    h.escribir = escribir
    return h, vio


def test_separar():
    assert redactor.separar("Lucia y Marco") == ["Lucia", "Marco"]
    assert redactor.separar("a@b.test, Marco") == ["a@b.test", "Marco"]


def test_redacta_con_contexto_y_deja_borrador():
    h, vio = _h('{"asunto": "Signed form", "cuerpo": "Hi Lucia and Marco,\\n\\nAttached... my A-number is ‹B9›.'
                '\\n\\nBest,\\nJuan", "idioma": "en", "faltan": [], "resumen": "A Lucia y Marco: el formulario."}')
    r = asyncio.run(redactor.redactar(h, "Lucia", "mandarle el formulario firmado", cc="Marco"))
    p = vio[0]
    assert "hay que mandarselo a Lucia" in p  # de que venian hablando
    assert "abogada del usuario" in p  # quienes son
    assert "signed form by Friday" in p  # la ultima conversacion por correo
    assert "Best, Juan" in p  # como les escribe el
    raw = h.google.creados[0]["message"]
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw["raw"]))
    assert msg["To"] == "lucia@ejemplo.test" and msg["Cc"] == "marco@ejemplo.test" and "threadId" not in raw
    assert "A000111222" in msg.get_payload() and "‹B9›" not in msg.get_payload()  # el dato real solo en el borrador
    assert "NO enviado" in r and "‹B9›" in r  # el modelo sigue viendo el marcador


def test_sin_correo_pregunta():
    h, _ = _h("{}")
    r = asyncio.run(redactor.redactar(h, "Fulano Desconocido", "saludarlo"))
    assert "No encontre el correo" in r and not h.google.creados


def test_nunca_a_direcciones_automaticas():
    assert not redactor.es_persona("no-reply@mail.portal.test")
    assert not redactor.es_persona("notifications@portal.test")
    assert redactor.es_persona("marco@bufete.test")
    h, _ = _h("{}")
    assert asyncio.run(redactor.correo_de(h, "no-reply@mail.portal.test")) == ("", "")


def test_no_responde_a_un_aviso_automatico():
    h, _ = _h('{"asunto": "x", "cuerpo": "Hola Lucia", "faltan": []}')

    async def api(metodo, url, params=None, json=None, _o=h.google.api):
        if metodo == "GET" and url.endswith("/messages/aviso1"):
            from test_redactor import _R
            return _R({"payload": {"headers": [{"name": "From", "value": "Portal <no-reply@mail.portal.test>"}]}})
        return await _o(metodo, url, params=params, json=json)
    h.google.api = api
    asyncio.run(redactor.redactar(h, "Lucia", "seguimiento", responder_a="aviso1"))
    raw = h.google.creados[0]["message"]
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw["raw"]))
    assert msg["To"] == "lucia@ejemplo.test" and not msg["In-Reply-To"] and "threadId" not in raw

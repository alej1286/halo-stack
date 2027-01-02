"""El correo que se encuentra se abre en la misma ronda, sin volver a planear solo para decir "abre ese"."""
import asyncio
import types

import pytest
from test_evidencia import NOTA, Falso, paso

from cerebro import agente
from cerebro.herramientas import Herramientas

LISTA = ("[correo]\n- id aaa111aaa (sin leer): de Ofertas <x@promo.example> | 50% en zapatos | Fri, 1 Jan 2027 10:00\n  Solo hoy\n"
         "- id bbb222bbb: de Tienda Azul <p@azul.example> | Your order | of chairs shipped | Thu, 31 Dec 2026 09:00\n  Llega el martes\n"
         "- id ccc333ccc (LO ENVIO EL): de Yo <yo@correo.example> | Re: pedido | Wed, 30 Dec 2026 08:00\n  Gracias")


class Correo(Falso):
    """Gmail inventado: lo que trae la busqueda y lo que dice cada correo por dentro."""
    def __init__(self, planes, lista, cuerpos, **modelo):
        super().__init__(planes, {"gmail_buscar": lista}, **modelo)
        self.cuerpos = cuerpos

    def esquemas(self):
        return [*super().esquemas(), {"function": {"name": "gmail_leer", "description": "abre", "parameters": {}}}]

    async def ejecutar(self, nombre, args):
        if nombre != "gmail_leer":
            return await super().ejecutar(nombre, args)
        self.pedidos.append((nombre, args))
        r = self.cuerpos.get(args["id"], NOTA)
        if isinstance(r, Exception):
            raise r
        return r


def lista(*correos):
    return "\n".join(f"- id {i}{m}: de {de} <a@a.example> | {asunto} | Fri, 1 Jan 2027\n  {ini}" for i, m, de, asunto, ini in correos)


def correr(a, pregunta="¿Cuándo llega mi pedido de sillas?", origen="telefono"):
    async def todo():
        return [e async for e in agente.Agente(a).investigar(pregunta, origen, "")]
    eventos = asyncio.run(todo())
    return eventos, eventos[-1]


def abiertos(a):
    return [x["id"] for n, x in a.pedidos if n == "gmail_leer"]


BUSCA = {"pasos": [paso("gmail_buscar", "order shipped chairs", "llegada de las sillas")]}
LISTO = {"listo": True, "hechos": ["Llega el martes"]}


def test_abre_el_que_encaja_con_un_plan_menos():
    a = Correo([BUSCA, LISTO], LISTA, {"bbb222bbb": "Entrega: martes 5 de enero, antes de las 9 PM"})
    eventos, fin = correr(a)
    assert abiertos(a) == ["bbb222bbb"] and "antes de las 9 PM" in fin["texto"]
    assert fin["hizo"]["planes"] == 2 and fin["hizo"]["abiertos"] == 1
    assert [e["nombre"] for e in eventos if e["t"] == "herramienta"] == ["gmail_buscar", "gmail_leer"]
    assert agente.ABIERTO in a.leido[0] and "antes de las 9 PM" in a.leido[1]  # el plan siguiente ya lo ve
    # apagado, como antes: hace falta un plan solo para pedir que se abra
    b = Correo([BUSCA, {"pasos": [{"herramienta": "gmail_leer", "args": {"id": "bbb222bbb"}}]}, LISTO], LISTA,
               {"bbb222bbb": "antes de las 9 PM"}, agente_abrir=False)
    _, fin = correr(b)
    assert fin["hizo"]["planes"] == 3 and fin["hizo"]["abiertos"] == 0 and agente.ABIERTO not in b.leido[0]


def test_en_llamada_tambien_lo_abre():
    """Ahi solo hay una ronda: antes se contestaba con las primeras palabras del correo."""
    a = Correo([BUSCA], LISTA, {"bbb222bbb": "antes de las 9 PM"})
    assert "antes de las 9 PM" in correr(a, origen="llamada")[1]["texto"] and len(a.leido) == 1


@pytest.mark.parametrize("consulta, pregunta", [
    ("is:unread newer_than:1d", "¿Qué me llegó hoy de azul?"), ("filename:pdf newer_than:7d", "¿Qué me mandó azul?"),
    ("order", "¿Cuáles pedidos tengo en camino?"), ("order azul", "¿Tengo correos de la tienda azul?")])
def test_una_lista_no_se_abre(consulta, pregunta):
    a = Correo([{"pasos": [paso("gmail_buscar", consulta, "azul")]}, LISTO], LISTA, {"bbb222bbb": "x"})
    correr(a, pregunta)
    assert not abiertos(a)


@pytest.mark.parametrize("origen, cuantas", [("llamada", 2), ("llamada", 3), ("telefono", 4)])
@pytest.mark.parametrize("modelo", [{}, {"agente_evidencia": False}])
def test_abrir_no_quita_nada_de_lo_que_llegaba(origen, cuantas, modelo):
    def una(k):
        return lista(*[(f"malo{k}{i}", "", "Tienda", f"chairs{k} " * (i == 0) + "aviso", "relleno " * 18) for i in range(4)],
                     (f"bueno{k}", "", "Correo", "Aviso", f"DATO-{k} entrega el martes"))

    def llega(**m):
        listas = iter([una(k) for k in range(cuantas)])
        a = Correo([{"pasos": [paso("gmail_buscar", f"chairs{k}", f"busca{k}") for k in range(cuantas)]}], "",
                   {f"malo{k}0": "cuerpo " * 400 for k in range(cuantas)}, **modelo, **m)
        a.fuentes = types.SimpleNamespace(get=lambda *_: next(listas))
        texto = correr(a, origen=origen)[1]["texto"]
        return {k for k in range(cuantas) if f"DATO-{k}" in texto}, len(abiertos(a)), texto
    antes, _, _ = llega(agente_abrir=False)
    ahora, n, texto = llega()
    assert n == agente.ABRIR_MAXIMO and ahora >= antes and "cuerpo cuerpo" in texto
    assert len(texto) < agente.CRUDOS + agente.ABRIR_TEXTO + 400


@pytest.mark.parametrize("donde", [300, 1000, 1800])
def test_lo_abierto_llega_tan_entero_como_si_lo_pidiera_el_plan(donde):
    """Con las listas llenando su sitio, el dato dentro del cuerpo llega igual, tambien con dos correos abiertos."""
    def una(k):
        return lista((f"correo{k}", "", "Azul", f"chairs{k}", "x"), *[(f"otros{k}{i}", "", "B", "aviso", "relleno " * 50) for i in range(4)])
    listas = iter([una(k) for k in range(4)])
    a = Correo([{"pasos": [paso("gmail_buscar", f"chairs{k}", "sillas") for k in range(4)]}, {"listo": True}], "",
               {f"correo{k}": "x" * donde + f" DATO-{k} " + "y" * 3000 for k in range(4)})
    a.fuentes = types.SimpleNamespace(get=lambda *_: next(listas))
    texto = correr(a)[1]["texto"]
    assert "DATO-0" in texto and "DATO-1" in texto and len(texto) < 12000


def test_dos_por_pregunta_aunque_haya_varias_rondas():
    planes = [{"pasos": [paso("gmail_buscar", f"chairs{k}", "sillas")]} for k in range(4)]
    listas = iter([lista((f"correo{k}", "", "Azul", f"chairs{k}", "x")) for k in range(4)])
    a = Correo(planes, "", {f"correo{k}": "x" * 1500 + f" DATO-{k} " + "y" * 3000 for k in range(4)})
    a.fuentes = types.SimpleNamespace(get=lambda *_: next(listas))
    texto = correr(a)[1]["texto"]
    assert abiertos(a) == ["correo0", "correo1"] and "DATO-0" in texto and "DATO-1" in texto


def test_un_dato_del_correo_abierto_vale_como_confirmado():
    a = Correo([BUSCA, {"listo": True, "hechos": ["Cuesta 912 dolares"]}], LISTA, {"bbb222bbb": "Total: 912 dolares"})
    assert "- Cuesta 912 dolares" in correr(a)[1]["texto"]


def test_abrir_respeta_el_tiempo_que_queda(monkeypatch):
    reloj, real = [0.0], agente.time.monotonic
    monkeypatch.setattr(agente.time, "monotonic", lambda: real() + reloj[0])
    a = Correo([BUSCA], LISTA, {"bbb222bbb": "martes"})
    usar = a.ejecutar

    async def tarde(nombre, args):
        r = await usar(nombre, args)
        reloj[0] = 17.5  # la busqueda se llevo casi los 18 s de la llamada
        return r
    a.ejecutar = tarde
    correr(a, origen="llamada")
    assert not abiertos(a)


@pytest.mark.parametrize("origen, tope", [("llamada", 3), ("telefono", 6)])
def test_un_correo_que_no_abre_no_retrasa_ni_se_reintenta(origen, tope, monkeypatch):
    topes, real = [], asyncio.wait_for

    async def espera(cosa, t):
        topes.append(t)
        return await real(cosa, .05 if t <= 6 else t)
    monkeypatch.setattr(agente.asyncio, "wait_for", espera)
    a = Correo([{"pasos": [paso("gmail_buscar", f"order chairs {w}", w)]} for w in ("uno", "dos", "tres")], LISTA, {})
    usar = a.ejecutar

    async def lento(nombre, args):
        if nombre == "gmail_leer":
            a.pedidos.append((nombre, args))
            await asyncio.sleep(30)
        return await usar(nombre, args)
    a.ejecutar = lento
    _, fin = correr(a, origen=origen)
    assert len(abiertos(a)) == 1 and fin["hizo"]["fallidas"] == 1 and max(t for t in topes if t <= 6) == tope
    assert origen == "llamada" or "no se pudo abrir solo" in a.leido[1]


def test_sin_permiso_para_abrir_no_lo_intenta():
    a = Correo([BUSCA, LISTO], LISTA, {"bbb222bbb": "x"})
    a.esquemas = super(Correo, a).esquemas
    correr(a)
    assert not abiertos(a) and agente.ABIERTO not in a.leido[0]


def test_elige_bien():
    def cual(consulta, lista=LISTA, pregunta="", para=""):
        return agente.correo_que_encaja(lista, paso("gmail_buscar", consulta, para), pregunta)
    assert cual("from:azul older_than:1y") == "bbb222bbb"
    assert cual("sillas", pregunta="mi pedido a la tienda azul") is None  # la pregunta sola no basta
    assert cual("hipoteca banco") is None  # Gmail los trajo, pero ninguno se parece
    solo = "- id zzz999zzz: de Banco <b@b.example> | (sin asunto) | Fri, 1 Jan 2027\n  Hola"
    assert cual("hipoteca", solo) == "zzz999zzz"  # si vino uno solo, es ese
    assert cual("is:unread newer_than:1d", solo) is None  # solo filtros: se pidio una lista, aunque traiga uno
    ups = "- id ups111: de UPS <b@b.example> | Entrega | Fri, 1 Jan 2027\n  Hola"
    assert cual("from:ups", ups) == "ups111" and cual("from:ups -zapatos", ups) == "ups111"
    dos = lista(("nuevo1", "", "Azul", "order", "x"), ("viejo1", "", "Azul", "order", "x"))
    assert cual("order azul", dos) is None  # no esta claro cual: se ve la lista
    # manda lo que se busca; la pregunta solo desempata
    cita = lista(("encuesta", "", "Foro", "Necesito saber tu opinion", "saber"), ("cita11", "", "Dentist Office", "Confirmed", "x"))
    assert cual("dentist", cita, "¿Necesito saber cuándo es mi cita del dentista?") == "cita11"
    assert cual("azul", lista(("nada11", "", "Azul", "hola", "x"), ("sillas1", "", "Azul", "sillas", "x")), "mis sillas") == "sillas1"
    assert cual("order azul", lista(("promo1", " (promocion)", "Azul", "order", "x"), ("otro11", "", "Ana", "Almuerzo", "x"))) is None
    assert cual("order azul", pregunta="¿Ya está lista mi orden?") == "bbb222bbb" and cual("order azul", pregunta="hazme una lista") is None
    # una promocion no es la respuesta, y lo que se excluye no cuenta
    promo = lista(("promo1", " (promocion)", "Azul", "Order now: order", "order"), ("envio1", "", "Azul", "Your order shipped", "x"))
    assert cual("azul order", promo) == "envio1"
    assert cual("order -zapatos", lista(("malo11", "", "A", "order zapatos", "x"), ("otro11", "", "B", "order", "x"))) is None
    # el asunto pesa mas que las primeras palabras
    assert cual("sillas", lista(("dentro1", "", "A", "hola", "sillas"), ("asunto1", "", "B", "sillas", "x"))) == "asunto1"
    assert cual("order", "No hay correos que coincidan.") is None


def test_no_abre_dos_veces_ni_mas_de_dos():
    plan2 = {"pasos": [{"herramienta": "gmail_leer", "args": {"id": "bbb222bbb"}}, paso("gmail_buscar", "chairs azul", "sillas otra vez")]}
    a = Correo([BUSCA, plan2, LISTO], LISTA, {"bbb222bbb": "martes"})
    correr(a)
    assert abiertos(a) == ["bbb222bbb"]
    listas = iter([lista((f"correo{i}", "", "Azul", "order", "x")) for i in range(4)])
    b = Correo([{"pasos": [paso("gmail_buscar", f"order {w}", w) for w in ("uno1", "dos2", "tres3", "cuatro4")]}, LISTO], "", {})
    b.fuentes = types.SimpleNamespace(get=lambda *_: next(listas))
    correr(b)
    assert len(abiertos(b)) == agente.ABRIR_MAXIMO


@pytest.mark.parametrize("malo", [NOTA, ConnectionError("sin red")])
def test_si_no_se_puede_abrir_sigue_con_la_lista_y_el_plan_puede_pedirlo(malo):
    a = Correo([BUSCA, {"pasos": [{"herramienta": "gmail_leer", "args": {"id": "bbb222bbb"}}]}, LISTO], LISTA, {"bbb222bbb": malo})
    _, fin = correr(a)
    assert abiertos(a) == ["bbb222bbb", "bbb222bbb"] and "Llega el martes" in fin["texto"] and fin["hizo"]["abiertos"] == 0


def test_con_la_evidencia_apagada_tampoco_lo_repite():
    a = Correo([BUSCA, {"pasos": [{"herramienta": "gmail_leer", "args": {"id": "bbb222bbb"}}]}, LISTO], LISTA,
               {"bbb222bbb": "martes"}, agente_evidencia=False)
    correr(a)
    assert abiertos(a) == ["bbb222bbb"]


def test_entiende_la_lista_de_verdad():
    """Con lo que escribe de verdad gmail_buscar: si cambia su forma, esto avisa."""
    def correo(i, de, asunto, etiquetas):
        return {"id": i, "labelIds": etiquetas, "snippet": "hola", "payload": {"headers": [
            {"name": "From", "value": de}, {"name": "Subject", "value": asunto}, {"name": "Date", "value": "Fri, 1 Jan 2027 10:00:00 -0500"}]}}
    todos = {"18fa0b": correo("18fa0b", "Promo <p@p.example>", "Order: order shipped", ["UNREAD", "CATEGORY_PROMOTIONS"]),
             "18fa0c": correo("18fa0c", "Azul <a@a.example>", "Your order: shipped", ["UNREAD", "SENT"])}

    async def api(_, url, params=None):
        i = url.rsplit("/", 1)[-1]
        return types.SimpleNamespace(json=lambda: todos.get(i) or {"messages": [{"id": k} for k in todos]})
    h = Herramientas.__new__(Herramientas)
    h.google = types.SimpleNamespace(api=api)
    lista = asyncio.run(h._gmail_buscar("order"))
    assert agente.correo_que_encaja(lista, paso("gmail_buscar", "order shipped"), "") == "18fa0c"

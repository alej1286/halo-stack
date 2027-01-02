"""Lo que el agente encuentra llega entero a quien contesta, no se busca dos veces y lo que no se pudo revisar se dice."""
import asyncio
import json

import pytest
from test_cerebro import entorno  # noqa: F401

from cerebro import agente

FUENTES = ("gmail_buscar", "calendario_ver", "drive_buscar", "whatsapp_leer")


class Falso:
    """Un asistente inventado: `planes` en orden y lo que contesta cada fuente (texto, error o segundos que tarda)."""
    def __init__(self, planes, fuentes, **modelo):
        self.planes, self.fuentes, self.pedidos, self.leido = list(planes), fuentes, [], []
        self.cfg, self.herramientas = {"modelo": modelo}, self

    def esquemas(self):
        return [{"function": {"name": n, "description": n, "parameters": {}}} for n in FUENTES]

    async def ejecutar(self, nombre, args):
        self.pedidos.append((nombre, args))
        r = self.fuentes.get(nombre, "Nada.")
        if isinstance(r, Exception):
            raise r
        if isinstance(r, (int, float)):
            await asyncio.sleep(r)
        return str(r)

    async def completar(self, prompt, **_):
        self.leido.append(prompt)
        return json.dumps(self.planes.pop(0) if self.planes else {"listo": True})


def paso(nombre, consulta="seguro auto", para=""):
    return {"herramienta": nombre, "args": {"consulta": consulta}, "para": para}


def informe(a, pregunta="¿Cuándo vence el seguro de mi carro?", origen="telefono"):
    async def todo():
        return [e async for e in agente.Agente(a).investigar(pregunta, origen, "- Tiene un carro")][-1]
    return asyncio.run(todo())


LARGAS = {n: f"INICIO-{n} " + "relleno " * 500 for n in FUENTES}


@pytest.mark.parametrize("origen, cuantas", [("telefono", 4), ("llamada", 3)])
def test_llega_algo_de_cada_fuente(origen, cuantas):
    a = Falso([{"pasos": [paso(n) for n in FUENTES]}], LARGAS)
    texto = informe(a, origen=origen)["texto"]
    assert [n for n in FUENTES if f"INICIO-{n}" in texto] == list(FUENTES[:cuantas])
    assert len(texto) < agente.CRUDOS + 400  # no pesa mas que antes: los modelos gratis tienen tope


def test_con_muchas_rondas_lo_primero_no_se_pierde_ni_al_planear():
    planes = [{"pasos": [paso(n, f"busqueda {k}") for n in FUENTES]} for k in range(4)]
    a = Falso(planes, {n: f"INICIO-{n} " + "x" * 3000 for n in FUENTES})
    texto = informe(a)["texto"]
    assert len(a.pedidos) == 16 and "busqueda 0" in texto and "busqueda 3" in texto
    assert "busqueda 0" in a.leido[-1].split("Herramientas (solo leen")[0].split("Lo que ya averiguaste")[1]


def test_lo_corto_entra_entero():
    assert agente.repartir(["corto", "y" * 500], 400) == ["corto", "y" * 389 + " (...)"]
    assert agente.repartir([], 100) == [] and agente.repartir(["a", "b"], 100) == ["a", "b"]
    for largos in ([900, 20, 900], [50] * 9, [1, 5000]):
        assert sum(map(len, agente.repartir(["z" * n for n in largos], 600))) <= 600


def test_la_misma_busqueda_se_hace_una_vez():
    a = Falso([{"pasos": [paso("gmail_buscar")]},
               {"pasos": [paso("gmail_buscar", "Seguro  Auto"), paso("gmail_buscar", "auto seguro")]}], {})
    hizo = informe(a)["hizo"]
    assert hizo["consultas"] == len(a.pedidos) == 1 and hizo["repetidas"] == 2


def test_una_repetida_no_le_quita_el_sitio_a_una_nueva():
    a = Falso([{"pasos": [paso("gmail_buscar")]},
               {"pasos": [paso("gmail_buscar", "auto seguro")] * 4 + [paso("drive_buscar")]}], {})
    informe(a)
    assert [n for n, _ in a.pedidos] == ["gmail_buscar", "drive_buscar"]


NOTA = "[NOTA INTERNA, no la repitas] La herramienta drive_buscar no funciono ahora (sin conexion)."


@pytest.mark.parametrize("malo", [NOTA, TimeoutError(), ConnectionError("sin red")])
def test_dice_que_no_pudo_revisar(malo):
    a = Falso([{"pasos": [paso("gmail_buscar"), paso("drive_buscar", para="la poliza")]}],
              {"gmail_buscar": "Vence el 05/03/2027", "drive_buscar": malo})
    texto = informe(a)["texto"]
    assert "05/03/2027" in texto and "No se pudo revisar ahora: Drive (la poliza)" in texto
    assert "NOTA INTERNA" not in texto and "sin conexion" not in texto


def test_no_hallar_nada_no_es_no_poder_revisar():
    a = Falso([{"pasos": [paso("gmail_buscar")]}], {"gmail_buscar": "No hay correos que coincidan."})
    texto = informe(a)["texto"]
    assert "No se pudo revisar" not in texto and "No hay correos" in texto


def test_una_fuente_colgada_no_se_lleva_lo_demas(monkeypatch):
    reloj, real = [0.0], agente.time.monotonic
    monkeypatch.setattr(agente.time, "monotonic", lambda: real() + reloj[0])
    a = Falso([{"pasos": [paso("gmail_buscar"), paso("drive_buscar")]}], {"gmail_buscar": "Vence el 05/03/2027", "drive_buscar": 60})
    plan = a.completar

    async def tarde(prompt, **k):  # el plan se lleva casi todo el tiempo: a las fuentes les quedan 3 s
        r = await plan(prompt, **k)
        reloj[0] = 70.9
        return r
    a.completar = tarde
    t = real()
    texto = informe(a)["texto"]
    assert real() - t < 8 and "05/03/2027" in texto and "No se pudo revisar ahora: Drive" in texto


def test_sin_internet_no_inventa_ni_calla():
    a = Falso([{"pasos": [paso(n) for n in FUENTES]}], {n: ConnectionError("sin red") for n in FUENTES})
    r = informe(a)
    assert r["hizo"]["fallidas"] == 4 and "Hechos confirmados" not in r["texto"]
    assert "el correo, el calendario, Drive, WhatsApp" in r["texto"]


def test_respuesta_incompleta_dice_lo_que_falta():
    a = Falso([{"pasos": [paso("gmail_buscar")]}, {"listo": True, "hechos": ["Vence el 05/03/2027 (correo)", "Cuesta 912 dolares"],
                                                   "falta": "el monto"}], {"gmail_buscar": "Su seguro vence el 05/03/2027"})
    texto = informe(a)["texto"]
    assert "- Vence el 05/03/2027" in texto and "No se pudo confirmar: el monto" in texto and "912" not in texto


def nota(detalle, n="whatsapp_leer"):
    return f"[NOTA INTERNA, no la repitas] La herramienta {n} no funciono ahora ({detalle}). Si hay otra forma razonable"


def test_un_nombre_ambiguo_se_puede_corregir():
    """La fuente funciona y el motivo dice como seguir: lo ve quien planea, y no se dice que no se pudo revisar."""
    motivo = "hay varios chats con «Ana»: Ana Trabajo, Ana Prima. Di cual, con su nombre completo"
    a = Falso([{"pasos": [paso("whatsapp_leer", "Ana")]}], {"whatsapp_leer": nota(motivo)})
    r = informe(a)
    assert "Ana Prima" in a.leido[1] and "Ana Prima" in r["texto"]
    assert "No se pudo revisar" not in r["texto"] and "NOTA INTERNA" not in r["texto"] and r["hizo"]["fallidas"] == 0


def test_el_plan_ve_por_que_fallo_y_el_usuario_no():
    a = Falso([{"pasos": [paso("drive_buscar")]}], {"drive_buscar": nota("tardo demasiado en responder", "drive_buscar")})
    texto = informe(a)["texto"]
    assert "tardo demasiado" in a.leido[1] and "tardo demasiado" not in texto


def test_si_al_segundo_intento_contesta_ya_no_falta():
    a = Falso([{"pasos": [paso("gmail_buscar", "uno", "vencimiento")]}, {"pasos": [paso("gmail_buscar", "dos", "vencimiento")]}], {})
    veces = []

    async def ejecutar(nombre, args):
        veces.append(1)
        return nota("sin conexion", nombre) if len(veces) == 1 else "Vence el 05/03/2027"
    a.ejecutar = ejecutar
    texto = informe(a)["texto"]
    assert "05/03/2027" in texto and "No se pudo revisar ahora" not in texto.split("Lo que encontraste")[0]


def test_si_contesta_otra_cosa_lo_primero_sigue_faltando():
    a = Falso([{"pasos": [paso("gmail_buscar", "uno", "llegada del pedido")]},
               {"pasos": [paso("gmail_buscar", "dos", "póliza del carro")]}], {})
    veces = []

    async def ejecutar(nombre, args):
        veces.append(1)
        return nota("sin conexion", nombre) if len(veces) == 1 else "Póliza 5"
    a.ejecutar = ejecutar
    assert "No se pudo revisar ahora: el correo (llegada del pedido)" in informe(a)["texto"]


@pytest.mark.parametrize("detalle", ["faltan datos: Herramientas._gmail_leer() missing 1 required argument: 'id'",
                                     'Google 404: {"error": "notFound"}'])
def test_un_error_de_programa_no_llega_a_la_respuesta(detalle):
    a = Falso([{"pasos": [paso("gmail_buscar")]}], {"gmail_buscar": nota(detalle, "gmail_buscar")})
    texto = informe(a)["texto"]
    assert detalle[:12] in a.leido[1] and "missing" not in texto and "404" not in texto and "no salio bien" in texto


def test_una_pagina_caida_es_no_poder_revisar():
    assert agente.no_sirvio("La pagina respondio 503.") and not agente.no_sirvio("No hay correos que coincidan.")


def test_el_documento_abierto_conserva_el_detalle():
    """Ocho listas largas y luego el correo abierto, con la fecha a mitad: antes de repartir por igual se perdia."""
    agente_, lee = Falso([{"pasos": [paso("gmail_buscar", f"b{k}{j}") for j in range(4)]} for k in range(2)], {}), "gmail_leer"
    agente_.planes.append({"pasos": [{"herramienta": lee, "args": {"id": "a1"}}]})
    base = agente_.esquemas()
    agente_.esquemas = lambda: [*base, {"function": {"name": lee, "description": lee, "parameters": {}}}]

    async def ejecutar(nombre, args):
        return "z" * 1200 + " vence el 05/03/2027 " + "z" * 900 if nombre == lee else "x" * 3000
    agente_.ejecutar = ejecutar
    texto = informe(agente_)["texto"]
    assert "05/03/2027" in texto and "b00" in texto and "b13" in texto


def test_sin_conexion_internet_no_dice_que_no_hay(entorno, monkeypatch):  # noqa: F811
    h = entorno[1].herramientas
    h.__dict__.pop("_buscar_web", None)
    import ddgs

    async def nada(*_a, **_k):
        return []
    monkeypatch.setattr(h, "_wikipedia", nada)
    for error, esperado, falla in ((ConnectionError("sin red"), "No pude buscar en internet ahora.", True),
                                   (RuntimeError("No results found."), "No encontre resultados.", False)):
        class D:
            def __init__(self, **_):
                pass

            def text(self, *_a, _e=error, **_k):
                raise _e
        monkeypatch.setattr(ddgs, "DDGS", D)
        r = asyncio.run(h._buscar_web(f"cosa {falla}"))
        assert r == esperado and agente.no_sirvio(r) is falla


def test_apagada_se_comporta_como_antes():
    a = Falso([{"pasos": [paso(n) for n in FUENTES]}], LARGAS, agente_evidencia=False)
    texto = informe(a)["texto"]
    assert "INICIO-gmail_buscar" not in texto and "INICIO-whatsapp_leer" in texto
    a = Falso([{"pasos": [paso("gmail_buscar")]}, {"pasos": [paso("gmail_buscar", "auto seguro")]}],
              {"gmail_buscar": nota("sin conexion", "gmail_buscar")}, agente_evidencia=False)
    r = informe(a)
    assert len(a.pedidos) == 2 and r["hizo"]["repetidas"] == 1  # se repite, como antes, pero queda contado
    assert "NOTA INTERNA" in r["texto"] and "No se pudo revisar ahora" not in r["texto"]


def test_el_interruptor_cambia_el_informe(entorno):  # noqa: F811
    cfg, _, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}

    def llega():
        a = Falso([{"pasos": [paso(n) for n in FUENTES]}], LARGAS)
        a.cfg = cfg
        return "INICIO-gmail_buscar" in informe(a)["texto"]
    assert llega()
    assert c.put("/funciones/agente/evidencia", json={"activo": False}, headers=h).json()["activo"] is False
    assert not llega() and c.get("/uso-modelos", headers=h).json()["agente_partes"] == {"evidencia": False, "abrir": True}
    assert c.put("/funciones/agente/evidencia", json={"activo": "no"}, headers=h).status_code == 400
    assert c.put("/funciones/agente/otra", json={"activo": True}, headers=h).status_code == 404
    assert c.put("/funciones/agente/evidencia", json={"activo": False}).status_code == 401

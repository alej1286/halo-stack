"""Fichas: completar datos de contactos solo con lo que se comprueba en la fuente. Datos inventados."""
import asyncio
import json

from cerebro import fichas as F
from test_cerebro import entorno  # noqa: F401

PAGINA = ("Barberia Sol - Miami. Nuestros barberos: Pedro (cortes y barba). Citas: (305) 555-0100. "
          "Barberia Sol queda en 100 SW 1st St, Miami, FL 33100. Abierto de martes a sabado, 9 am a 7 pm.")
OTRA = "Pedro Gomez, barbero en Peluqueria Luna, Orlando. Tel 407-555-0199."


def test_telefonos_y_ancla():
    assert F.telefonos_en("+1 (305) 555-0100 y 305.555.0100") == {"3055550100"}
    assert F.ancla_en(PAGINA, {"3055550100"}, set(), "Pedro").startswith("teléfono")
    assert F.ancla_en(OTRA, {"3055550100"}, set(), "Pedro") == ""  # otro Pedro: nada lo identifica
    assert F.ancla_en("Contacto: Pedro Gomez Ruiz, abogado", set(), set(), "Pedro Gomez Ruiz").startswith("nombre")


def test_verificar_dato():
    tel = {"3055550100"}
    bueno = {"campo": "trabajo", "valor": "Barberia Sol", "cita": "Barberia Sol - Miami", "fuente": "F1"}
    assert F.verificar(bueno, PAGINA, tel, set(), "Pedro")
    inventada = {**bueno, "cita": "Pedro trabaja en Barberia Sol desde 2019"}
    assert not F.verificar(inventada, PAGINA, tel, set(), "Pedro")
    otro_valor = {**bueno, "valor": "Barberia Luna"}
    assert not F.verificar(otro_valor, PAGINA, tel, set(), "Pedro")
    assert not F.verificar(bueno, PAGINA.replace("(305) 555-0100", "(305) 555-0177"), tel, set(), "Pedro")


class Herr:
    def __init__(self):
        self.llamadas = []

    async def ejecutar(self, nombre, args):
        self.llamadas.append((nombre, args))
        if nombre == "contactos_buscar":
            return "- Pedro (Barber): +1 305-555-0100; sin correo"
        if nombre == "gmail_buscar":
            return "No hay correos que coincidan."
        if nombre == "buscar_web":
            return ("Resultados:\n1. Barberia Sol\n   Citas (305) 555-0100\n   https://barberiasol.example/equipo\n"
                    "2. Peluqueria Luna\n   Pedro Gomez\n   https://luna.example/")
        if nombre == "leer_pagina":
            return "Texto: " + (PAGINA if "sol" in args["url"] else OTRA)
        return ""


def test_completar_propone_solo_lo_comprobado(entorno):
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    m = est.mem

    async def modelo(prompt):
        assert "Peluqueria Luna, Orlando" not in prompt  # la pagina del otro Pedro no se le da al modelo
        i = next(n for n in range(1, 9) if f"[F{n}] https://barberiasol" in prompt)
        return json.dumps({"datos": [
            {"campo": "trabajo", "valor": "Barberia Sol", "fuente": f"F{i}", "cita": "Barberia Sol - Miami",
             "ancla": "telefono"},
            {"campo": "direccion", "valor": "100 SW 1st St, Miami, FL 33100", "fuente": f"F{i}",
             "cita": "Barberia Sol queda en 100 SW 1st St, Miami, FL 33100.", "ancla": "telefono"},
            {"campo": "horario", "valor": "lunes a domingo 24 horas", "fuente": f"F{i}",
             "cita": "Abierto lunes a domingo 24 horas", "ancla": "telefono"},  # inventado: no esta en la pagina
        ]})

    asyncio.run(m.agregar("El barbero del usuario se llama Pedro; en sus contactos esta como Pedro (Barber).",
                          "usuario"))
    fic = F.Fichas(m, Herr(), cfg, modelo)
    r = asyncio.run(fic.completar("Pedro (Barber)"))[0]
    assert len(r["propuestos"]) == 2 and r["descartados"] == 1
    lista = fic.lista()
    assert {x["campo"] for x in lista} == {"trabajo", "direccion"} and all("teléfono" in x["ancla"] for x in lista)
    # coincide su telefono: Halo lo da por bueno y lo usa enseguida, pero en el celular no escribe nada (pide aprobacion)
    assert all(x["estado"] == "aceptada" for x in lista) and len(r["por_aprobar"]) == 2
    assert "Barberia Sol" in fic.para_el_modelo("donde trabaja Pedro")
    # de la familia no se busca nada
    assert "familia" in asyncio.run(fic.completar("mi hermana Ana"))[0]["motivo"]
    # en la app y la web: lista, ajuste y decision
    est.fichas = fic
    assert c.get("/fichas", headers=h).json()["auto"] is True
    assert c.put("/fichas/ajustes", json={"auto": False}, headers=h).json()["auto"] is False
    assert c.post(f"/fichas/{lista[1]['id']}", json={"decision": "rechazar"}, headers=h).json()["ok"]
    assert c.get("/fichas", headers=h).json()["aplicar_solo"] is True


def test_candidatos_solo_profesionales(entorno):
    cfg, est, _, _ = entorno
    m, g = est.mem, est.mem.grafo

    async def flujo():
        r1 = await m.agregar("El barbero del usuario se llama Pedro y lo atiende los sabados.", "usuario")
        r2 = await m.agregar("La hermana del usuario se llama Rosa y vive en Tampa.", "usuario")
        return r1, r2
    r1, r2 = asyncio.run(flujo())
    g.guardar(r1, {"entidades": [["Pedro", "persona"]], "relaciones": []})
    g.guardar(r2, {"entidades": [["Rosa", "persona"]], "relaciones": []})
    fic = F.Fichas(m, Herr(), cfg)
    assert fic.candidatos(5) == ["Pedro"]


class HerrCita:
    def __init__(self, correo):
        self.correo = correo

    async def ejecutar(self, nombre, args):
        if nombre == "gmail_buscar":
            return "- id abcdef0123456789: de citas@clinicasol.example | Confirmacion | Mon\n  ..."
        if nombre == "gmail_leer":
            return self.correo
        return "No encontre resultados."


def test_cita_solo_con_correo_que_la_identifica(entorno):
    cfg, est, _, _ = entorno
    cita = {"id": "ev1", "titulo": "Cita Clinica Sol", "lugar": "", "descripcion": "",
            "inicio": "2027-01-12T09:30:00-05:00"}
    bueno = ("Su cita en Clinica Sol esta confirmada para el 01/12/2027 a las 9:30 am. "
             "Direccion: 200 NW 2nd Ave, Miami, FL 33100. Telefono: (305) 555-0142.")

    async def modelo(prompt):
        return json.dumps({"datos": [
            {"campo": "direccion", "valor": "200 NW 2nd Ave, Miami, FL 33100", "fuente": "F1",
             "cita": "Direccion: 200 NW 2nd Ave, Miami, FL 33100.", "ancla": "fecha"},
            {"campo": "telefono", "valor": "(305) 555-0142", "fuente": "F1", "cita": "Telefono: (305) 555-0142.",
             "ancla": "fecha"}]})
    fic = F.Fichas(est.mem, HerrCita(bueno), cfg, modelo)
    r = asyncio.run(fic.completar_cita(cita))
    assert len(r["propuestos"]) == 2 and all(x["evento"] == "ev1" for x in fic.lista())
    # un correo de Clinica Sol de OTRO dia no identifica esta cita: no se propone nada
    fic2 = F.Fichas(est.mem, HerrCita(bueno.replace("01/12/2027", "03/04/2027")), cfg, modelo)
    r2 = asyncio.run(fic2.completar_cita({**cita, "id": "ev2"}))
    assert r2["propuestos"] == [] and "ninguna fuente" in r2["motivo"]
    # la fecha en numeros sin la hora de la cita tampoco basta (01/12 puede ser 1 de diciembre)
    fic3 = F.Fichas(est.mem, HerrCita(bueno.replace(" a las 9:30 am", "")), cfg, modelo)
    assert asyncio.run(fic3.completar_cita({**cita, "id": "ev3"}))["propuestos"] == []


def test_solo_por_nombre_queda_propuesto(entorno):
    cfg, est, _, _ = entorno
    fic = F.Fichas(est.mem, Herr(), cfg)
    rep = {}
    asyncio.run(fic._aplicar_si_sin_duda("nombre completo Pedro Gomez Ruiz", rep))
    assert rep == {}  # sin telefono ni correo no se da por bueno solo

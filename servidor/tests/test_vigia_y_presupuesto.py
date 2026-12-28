"""Vigia (atar cabos), presupuesto semanal y respuestas sugeridas. Datos inventados."""
import asyncio
import time
from datetime import date, timedelta

from cerebro import presupuesto, vigia
from cerebro.proactivo import sugerencia

HOY = date(2031, 3, 10)  # lunes


def _mov(dias_atras, nombre, monto, cat="OTHER", pendiente=False):
    return {"fecha": (HOY - timedelta(days=dias_atras)).isoformat(), "nombre": nombre, "monto": monto,
            "categoria": cat, "pendiente": pendiente}


def _historia():
    movs = []
    # sueldo cada 14 dias: ultimo hace 4 dias -> proximo en 10
    for d in (4, 18, 32, 46, 60):
        movs.append(_mov(d, "ACME BAKERY PAYROLL", -1500.0, "INCOME"))
    # renta el dia 15 de cada mes y seguro del carro el dia 12
    for mes in (1, 2):
        movs.append({"fecha": date(2031, mes, 15).isoformat(), "nombre": "Casa Luna Rentals", "monto": 1200.0,
                     "categoria": "RENT_AND_UTILITIES", "pendiente": False})
        movs.append({"fecha": date(2031, mes, 12).isoformat(), "nombre": "Seguro Faro", "monto": 150.0,
                     "categoria": "GENERAL_SERVICES", "pendiente": False})
    return movs


CUENTAS = [{"tipo": "depository", "subtipo": "checking", "disponible": 900.0, "saldo": 950.0},
           {"tipo": "depository", "subtipo": "savings", "disponible": 5000.0, "saldo": 5000.0},
           {"tipo": "credit", "saldo": 300.0}]


def test_ingreso_con_ritmo():
    ing = presupuesto.ingresos_que_se_repiten(_historia(), HOY)
    assert len(ing) == 1 and ing[0]["cada"] == 14 and ing[0]["monto"] == 1500.0
    assert ing[0]["proxima"] == (HOY + timedelta(days=10)).isoformat()


def test_presupuesto_semanal_sin_tocar_los_pagos():
    r = presupuesto.calcular(CUENTAS, _historia(), HOY)
    assert r["tiene"] == 900.0  # los ahorros no cuentan como gastables
    assert [p["nombre"] for p in r["pagos_antes_del_ingreso"]] == ["Seguro Faro", "Casa Luna Rentals"]
    # antes del sueldo pagas 1350 y tienes 900 menos 300 que debes en la tarjeta: no hay margen
    assert r["libre_semana"] < 0 and r["peor_saldo"] == -750.0
    assert "no te queda margen" in presupuesto.texto(r)
    con_mas = [{**CUENTAS[0], "disponible": 2400.0}] + CUENTAS[1:]
    r2 = presupuesto.calcular(con_mas, _historia(), HOY)
    # semana 1-2: 2400-1350 = 1050 en dos semanas (dia 15 cae en la semana 1) -> el tope sale de alguna semana
    assert 0 < r2["libre_semana"] <= 1050
    assert "por semana" in presupuesto.texto(r2) and "Casa Luna Rentals" in presupuesto.texto(r2)
    # gastar ese monto cada semana nunca deja el saldo bajo cero en los 35 dias
    saldo, d, w = 2400.0 - 300.0, HOY, r2["libre_semana"]
    eventos = {}
    for p in r2["pagos"]:
        eventos[p["fecha"]] = eventos.get(p["fecha"], 0) - p["monto"]
    for i in presupuesto.ingresos_que_se_repiten(_historia(), HOY):
        x = date.fromisoformat(i["proxima"])
        while x <= HOY + timedelta(days=35):
            eventos[x.isoformat()] = eventos.get(x.isoformat(), 0) + i["monto"]
            x += timedelta(days=i["cada"])
    while d <= HOY + timedelta(days=35):
        if (d - HOY).days % 7 == 0:
            saldo -= w
        saldo += eventos.get(d.isoformat(), 0)
        assert saldo >= -0.01
        d += timedelta(days=1)


def test_pago_pendiente_no_se_cuenta_dos_veces():
    movs = _historia() + [{"fecha": "2031-03-12", "nombre": "Seguro Faro", "monto": 150.0,
                           "categoria": "GENERAL_SERVICES", "pendiente": True}]
    nombres = [p["nombre"] for p in presupuesto.pagos_proximos(movs, date(2031, 3, 11))]
    assert "Seguro Faro" not in nombres[:1]


def test_sin_cuenta_corriente():
    r = presupuesto.calcular([{"tipo": "credit", "saldo": 10}], [], HOY)
    assert r["sin_datos"] and "No tengo" in presupuesto.texto(r)


def test_fuera_de_lo_normal():
    movs = _historia() + [_mov(1, "Cafe Nube", 4.5), _mov(1, "Cafe Nube", 4.5), _mov(9, "Libreria Sol", 20),
                          _mov(20, "Libreria Sol", 22), _mov(30, "Libreria Sol", 18), _mov(1, "Libreria Sol", 95)]
    textos = [x["texto"] for x in presupuesto.fuera_de_lo_normal(movs, HOY)]
    assert any("dos veces" in t and "Cafe Nube" in t for t in textos)
    assert any("Libreria Sol" in t and "normalmente" in t for t in textos)


# ---------------------------------------------------------------- vigia
LINEAS = ["[aviso 08/03 10:00] Correo: La clinica Alba confirma tu cita del 12/03 a las 9:00.",
          "[agenda] 12/03 09:00 Reunion con Panaderia Luna",
          "[dinero] Puedes gastar unos 200 dólares por semana sin tocar tus pagos fijos.",
          "[mensaje 09/03 18:00] Tomas: ¿me mandas el contrato antes del jueves?"]


def test_validar_hallazgos():
    d = {"hallazgos": [
        {"que": "El 12/03 a las 9:00 tienes la cita en la clinica Alba y la reunion con Panaderia Luna a la vez.",
         "hacer": "Mueve una de las dos.", "urgencia": "ahora", "lineas": [1, 2], "tema": "choque de citas"},
        {"que": "Pagaste 999 a Banco Lejano.", "hacer": "", "urgencia": "ahora", "lineas": [3], "tema": "x"},
        {"que": "Algo sin lineas.", "lineas": [], "tema": "y"},
        {"que": "Linea que no existe.", "lineas": [40], "tema": "z"}]}
    out = vigia.validar(d, LINEAS, "", {})
    assert len(out) == 1 and out[0]["urgente"] and out[0]["lineas"] == [1, 2]
    # el mismo tema no vuelve en 7 dias
    vistos = {f"t:{out[0]['tema']}": time.time()}
    assert vigia.validar(d, LINEAS, "", vistos) == []


def test_ronda_avisa_lo_urgente_y_lo_demas_al_resumen(monkeypatch):
    avisos, resumen = [], []

    class T:
        datos = {"resumen": []}

        def al_resumen(self, origen, titulo, texto, quien=""):
            resumen.append(titulo)

    class P:
        datos = {}
        triaje = T()

        async def avisar(self, texto, titulo, clave=None, **k):
            avisos.append(texto)
            return True

        def _guardar(self):
            pass

    async def pensar(pro, lineas=None):
        return [{"que": "Tomas espera el contrato antes del jueves.", "hacer": "Envíaselo hoy.", "urgente": True,
                 "tema": "contrato", "huella": "a1", "lineas": [4]},
                {"que": "Esta semana tienes 200 libres.", "hacer": "", "urgente": False, "tema": "presupuesto",
                 "huella": "b2", "lineas": [3]}]
    monkeypatch.setattr(vigia, "pensar", pensar)
    p = P()
    asyncio.run(vigia.ronda(p))
    assert avisos == ["Tomas espera el contrato antes del jueves.\n👉 Envíaselo hoy."]
    assert resumen == ["Esta semana tienes 200 libres."]
    assert "t:contrato" in p.datos["vigia_vistos"]


def test_ronda_no_usa_la_cuenta_personal(monkeypatch):
    from cerebro.memoria import SIN_PERSONAL
    vio = []

    class A:
        async def _completar_nube(self, prompt, t, e, claude_primero=False):
            vio.append(SIN_PERSONAL.get())
            return '{"hallazgos": []}'

    class M:
        async def buscar_hibrido(self, q, k=10):
            return [], []

    class E:
        asistente = A()
        mem = M()

    class P:
        e = E()
        datos = {}
    assert asyncio.run(vigia.pensar(P(), LINEAS)) == [] and vio == [True]
    assert SIN_PERSONAL.get() is False  # se devuelve como estaba


# ---------------------------------------------------------------- respuestas sugeridas (solo se muestran)
def test_sugerencia_valida():
    fuente = "Tomas: ¿me mandas el contrato antes del jueves?"
    assert sugerencia("Claro Tomas, lo reviso y te aviso hoy.", fuente) == "Claro Tomas, lo reviso y te aviso hoy."
    assert sugerencia("Te adjunto el contrato.", fuente) == ""  # promete un adjunto
    assert sugerencia("Ya lo firmé y se lo mandé a Ricardo Paz el 14/03.", fuente) == ""  # datos inventados
    assert sugerencia("", fuente) == ""


def test_pago_de_tarjeta_y_lo_que_entra_a_la_tarjeta_no_cuentan():
    cuentas = [{"id": "cc", "tipo": "depository", "subtipo": "checking", "disponible": 2000.0},
               {"id": "tj", "tipo": "credit", "saldo": 0.0}]
    movs = []
    for m in _historia():
        movs.append({**m, "cuenta": "cc"})
    for d in (3, 10, 17, 24, 31):  # pagas la tarjeta cada semana desde la corriente: entra a la tarjeta
        movs.append({**_mov(d, "TARJETA ESTRELLA PMT", 250.0, "LOAN_PAYMENTS"), "cuenta": "cc"})
        movs.append({**_mov(d, "Payment Thank You", -250.0, "LOAN_PAYMENTS"), "cuenta": "tj"})
    r = presupuesto.calcular(cuentas, movs, HOY)
    assert [i["nombre"] for i in r["ingresos"]] == ["Acme Bakery Payroll"]  # el abono a la tarjeta no es ingreso
    assert not any("Estrella" in p["nombre"] for p in r["pagos"])  # pagar la tarjeta no es un pago fijo


def test_mensual_cae_el_mismo_dia():
    pagos = presupuesto.pagos_proximos(_historia(), HOY)
    assert ("Casa Luna Rentals", "2031-03-15") in [(p["nombre"], p["fecha"]) for p in pagos]


def test_nota_de_hoy_quita_solo_la_frase_inventada():
    base = "\n".join(LINEAS)
    nota = ("Hoy a las 9:00 tienes la cita en la clinica Alba. Tambien te escribio Ricardo Paz al 555-0199. "
            "Tomas espera el contrato antes del jueves.\n\n¿Quieres que te prepare un mensaje corto para Tomas?")
    limpia = vigia.limpiar_nota(nota, base)
    assert "Ricardo" not in limpia and "clinica Alba" in limpia and "Tomas espera" in limpia
    assert limpia.endswith("¿Quieres que te prepare un mensaje corto para Tomas?")


def test_otras_fuentes_como_los_lentes():
    class P:
        datos = {}

        def _guardar(self):
            pass
    p = P()
    vigia.anotar(p, "lentes", "Viste un aviso de corte de agua para el 14/03 en el edificio.")
    vigia.anotar(p, "lentes", "")
    obs = vigia.observaciones(p)
    assert len(obs) == 1 and obs[0]["origen"] == "lentes"


def test_muchos_avisos_no_tapan_agenda_ni_plazos():
    lineas = [f"[aviso 27/12 0{i % 10}:00] Aviso viejo numero {i} " + "x" * 300 for i in range(40)]
    lineas += ["[agenda] 28/12 11:00 Cita del carro", "[plazo 28/12/2026, hoy] Firma pendiente",
               "[dinero] Puedes gastar unos 300 dólares por semana."]
    out = vigia.repartir(lineas)
    assert any(x.startswith("[agenda]") for x in out) and any(x.startswith("[plazo") for x in out)
    assert any(x.startswith("[dinero]") for x in out)
    assert sum(x.startswith("[aviso") for x in out) <= vigia.CUPO["aviso"]


def test_whatsapp_directo_no_abre_lo_que_no_has_leido():
    abiertos = []

    class WA:
        conf = {"activo": True}

        async def chats(self, cantidad=25):
            return [{"nombre": "Tomas", "hora": "08:12", "sin_leer": 2, "vista": "¿Vienes hoy?", "grupo": False},
                    {"nombre": "Lucia", "hora": "Ayer", "sin_leer": 0, "vista": "ok", "grupo": False},
                    {"nombre": "Vecinos", "hora": "07:00", "sin_leer": 0, "vista": "x", "grupo": True},
                    {"nombre": "Viejo", "hora": "12/20/2026", "sin_leer": 0, "vista": "x", "grupo": False}]

        async def leer(self, chat, cantidad=12):
            abiertos.append(chat)
            return {"mensajes": [{"de": "Lucia", "texto": "¿Me llevas al niño hoy?"},
                                 {"de": "Tu", "texto": "Sí, a las 3"}]}

    class E:
        whatsapp = WA()

    class P:
        e = E()
        conf = {}
    out = asyncio.run(vigia.whatsapp_directo(P()))
    assert abiertos == ["Lucia"]  # el no leido no se abre; ni grupos ni chats viejos
    assert any("sin leer" in x and "Tomas" in x for x in out)
    assert any("Lucia" in x and "Tú: Sí, a las 3" in x for x in out)
    assert vigia.reciente("8:12 AM") and vigia.reciente("Ayer") and not vigia.reciente("12/20/2026")

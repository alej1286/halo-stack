"""El dinero: el cambio de mes y de anio, y un banco que falla no deja a los demas con datos viejos. Datos inventados."""
import asyncio
import json
import re
from datetime import date

import httpx
import pytest

from cerebro import presupuesto
from cerebro.finanzas import ErrorPlaid, Finanzas


def _m(fecha, monto, nombre, cat):
    return {"fecha": fecha, "monto": monto, "nombre": nombre, "categoria": cat, "cuenta": "c"}


@pytest.mark.parametrize("fechas,hoy,proxima", [
    (["2030-10-01", "2030-11-01", "2030-12-01", "2030-12-31"], date(2030, 12, 31), "2031-02-01"),  # el del 1 entro el 31 por el feriado
    (["2030-09-30", "2030-10-30", "2030-12-01"], date(2030, 12, 26), "2030-12-30"),                # el del 30 entro el 1
    (["2030-10-15", "2030-11-15", "2030-12-15"], date(2030, 12, 31), "2031-01-15"),                # normal, con cambio de anio
    (["2030-11-30", "2030-12-31", "2031-01-31"], date(2031, 2, 1), "2031-02-28"),                  # fin de mes
])
def test_lo_mensual_que_se_adelanta_o_se_atrasa(fechas, hoy, proxima):
    entra = presupuesto.con_ritmo([_m(f, -3000, "Acme Payroll", "INCOME") for f in fechas], True, hoy)
    sale = presupuesto.con_ritmo([_m(f, 1500, "Renta Luna", "RENT_AND_UTILITIES") for f in fechas], False, hoy)
    assert entra[0]["proxima"] == sale[0]["proxima"] == proxima


def _plaid(tmp_path, caidos):
    pedidos = []

    def responde(req):
        t = json.loads(req.content)["access_token"]
        pedidos.append(t)
        if t in caidos:
            return httpx.Response(400, json={"error_code": "ITEM_LOGIN_REQUIRED"})
        if req.url.path == "/accounts/get":
            return httpx.Response(200, json={"accounts": [{"account_id": t, "name": "corriente", "balances": {"current": 10, "available": 10}}]})
        return httpx.Response(200, json={"added": [], "next_cursor": "1", "has_more": False})
    f = Finanzas(None, tmp_path / "plaid.json", httpx.AsyncClient(transport=httpx.MockTransport(responde)))
    f.datos.update(client_id="a", secret="b", bancos={k: {"access_token": k, "banco": f"Banco {k}", "cuentas": [], "movimientos": {}} for k in "AB"})
    return f, pedidos


def test_un_banco_caido_no_detiene_a_los_demas(tmp_path):
    caidos = {"A"}
    f, pedidos = _plaid(tmp_path, caidos)
    asyncio.run(f.actualizar())
    b = json.loads((tmp_path / "plaid.json").read_text())["bancos"]["B"]
    assert b["actualizado"] and b["cuentas"][0]["saldo"] == 10
    assert "Banco A no se pudo actualizar" in f.texto_saldos() and "Banco B no se pudo" not in f.texto_saldos()
    from cerebro.vigilante import REMEDIOS
    linea = f"[finanzas] un banco no se pudo actualizar: {f.datos['bancos']['A']['fallo']}"
    assert next(que for patron, que, _ in REMEDIOS if re.search(patron, linea, re.I)) == "avisar"  # y se le avisa
    antes = len(pedidos)
    asyncio.run(f.actualizar(si_mas_viejo_que=600))
    assert len(pedidos) == antes  # recien fallo: no se prueba en cada pregunta
    caidos.clear()
    asyncio.run(f.actualizar())
    assert "OJO" not in f.texto_saldos()


def test_si_fallan_todos_se_sabe(tmp_path):
    f, _ = _plaid(tmp_path, {"A", "B"})
    with pytest.raises(ErrorPlaid):
        asyncio.run(f.actualizar())


def test_la_hora_de_los_saldos_con_cambio_de_anio(tmp_path):
    f, _ = _plaid(tmp_path, set())
    f.datos["bancos"]["A"].update(actualizado="31/12 09:00", actualizado_ts=1, cuentas=[{"id": "a", "nombre": "x", "saldo": 1}])
    f.datos["bancos"]["B"].update(actualizado="02/01 08:00", actualizado_ts=2)
    assert "actualizados 02/01 08:00" in f.texto_saldos()

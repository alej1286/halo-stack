"""Cuanto puedes gastar esta semana sin tocar lo que tienes que pagar (solo movimientos reales del banco, Plaid).

- Lo que tienes: el disponible de tus cuentas corrientes (checking). Los ahorros no se cuentan como gastables.
- Lo que va a entrar: los ingresos que se repiten (sueldo y parecidos): mismo origen, cada 7, 14, 15 o ~30 dias, por
  un monto parecido. Se espera el siguiente segun su ritmo.
- Lo que hay que pagar: los pagos fijos de cada mes (prestamo, renta, seguro, suscripciones) que salen del banco.
- La cuenta: se recorre dia a dia lo que viene (35 dias). El "libre por semana" es lo maximo que puedes gastar cada
  semana para que ningun dia el saldo baje del colchon, contando que tambien gastas lo mismo las semanas que siguen.
Nada se adivina: si no hay datos, lo dice. Tambien marca movimientos fuera de lo normal (cobro repetido, un cargo
mucho mas alto de lo que ese comercio te suele cobrar, un pago fijo que subio)."""
from __future__ import annotations

import re
import statistics
from collections import defaultdict
from datetime import date, timedelta

from .finanzas import NO_GASTO, _comercio, nombre_humano, pagos_que_se_repiten

HORIZONTE = 35
MIN_INGRESO = 50.0
NO_FIJO_SALIDA = {"FOOD_AND_DRINK", "GENERAL_MERCHANDISE", "ENTERTAINMENT", "TRAVEL", "PERSONAL_CARE",
                  "TRANSPORTATION", "TRANSFER_IN", "INCOME", "LOAN_DISBURSEMENTS"}
RITMOS = (7, 14, 15, 30)


def _f(s: str) -> date:
    return date.fromisoformat(s[:10])


def _siguiente(d: date, cada: int, dia: int | None = None) -> date:
    """La proxima vez: cada mes es el mismo dia del mes (no +30 dias, que se corre); lo demas, +N dias."""
    if cada < 30:
        return d + timedelta(days=cada)
    anio, mes = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return _dia_en_mes(anio, mes, dia or d.day)


def _vencimiento(d: date, dia: int) -> date:
    """A que mes corresponde un pago mensual: al dia fijo mas cercano. El sueldo del 1 que entra el 31 (feriado) es el del 1, y
    la renta del 30 que se cobra el 1 es la del mes anterior."""
    meses = [((d.year * 12 + d.month - 1) + n) for n in (-1, 0, 1)]
    return min((_dia_en_mes(m // 12, m % 12 + 1, dia) for m in meses), key=lambda x: abs((x - d).days))


def con_ritmo(movs: list[dict], entradas: bool, hoy: date | None = None, dias: int = 100) -> list[dict]:
    """Movimientos del mismo origen que se repiten con ritmo (cada 7, 14, 15 o ~30 dias) por un monto parecido.
    entradas=True: lo que entra (sueldo...); False: lo que sale fijo (prestamo, renta, seguro, envio de dinero).
    {nombre, cada, monto, ultima, proxima, fechas, sueldo}."""
    hoy = hoy or date.today()
    desde = (hoy - timedelta(days=dias)).isoformat()
    grupos: dict[str, list[dict]] = defaultdict(list)
    for m in movs:
        monto = float(m.get("monto") or 0)
        if m.get("pendiente") or (m.get("fecha") or "") < desde or (monto < 0) != entradas or monto == 0:
            continue
        cat = m.get("categoria")
        if entradas:
            if cat in ("TRANSFER_IN", "LOAN_DISBURSEMENTS") and "payroll" not in (m.get("nombre") or "").lower():
                continue  # pasar dinero entre tus cuentas o un prestamo no es un ingreso que se repite
            if -monto < MIN_INGRESO or cat == "BANK_FEES":
                continue  # devoluciones de cargos del banco, intereses y centavos: no son un ingreso con que contar
        elif cat in NO_FIJO_SALIDA:
            continue  # comida, compras, viajes: es gasto del dia a dia (lo que cubre el presupuesto), no un pago fijo
        if (k := _comercio(m.get("nombre") or "")) and len(k) >= 3:
            grupos[k].append(m)
    out = []
    for k, lista in grupos.items():
        lista = sorted(lista, key=lambda x: x["fecha"])
        fechas = sorted({x["fecha"][:10] for x in lista})
        if len(fechas) < 2:
            continue
        saltos = [(_f(b) - _f(a)).days for a, b in zip(fechas, fechas[1:])]
        cada = statistics.median(saltos)
        ritmo = min(RITMOS, key=lambda r: abs(r - cada))
        if abs(ritmo - cada) > (2 if ritmo < 30 else 4):
            continue  # sin ritmo claro: movimientos sueltos
        montos = [abs(float(x["monto"])) for x in lista]
        if max(montos) > min(montos) * 1.4 and len(montos) < 4:
            continue
        monto = statistics.median(montos[-4:])
        ultima = _f(fechas[-1])
        if (hoy - ultima).days > ritmo * 2 + 3:
            continue  # ya no pasa
        dia = sorted(int(f[8:10]) for f in fechas)[len(fechas) // 2]
        proxima = _siguiente(_vencimiento(ultima, dia) if ritmo == 30 else ultima, ritmo, dia)
        while proxima < hoy:
            proxima = _siguiente(proxima, ritmo, dia)
        out.append({"nombre": nombre_humano(lista[-1].get("nombre") or k), "cada": ritmo, "monto": round(monto, 2),
                    "ultima": ultima.isoformat(), "proxima": proxima.isoformat(), "fechas": fechas[-4:],
                    "sueldo": lista[-1].get("categoria") == "INCOME", "clave": k, "dia": dia})
    return sorted(out, key=lambda x: -x["monto"])


def ingresos_que_se_repiten(movs: list[dict], hoy: date | None = None, dias: int = 100) -> list[dict]:
    return con_ritmo(movs, True, hoy, dias)


def _dia_en_mes(anio: int, mes: int, dia: int) -> date:
    import calendar
    return date(anio, mes, min(dia, calendar.monthrange(anio, mes)[1]))


def pagos_proximos(movs: list[dict], hoy: date | None = None, dias: int = HORIZONTE,
                   excluir: set[str] | None = None) -> list[dict]:
    """Los pagos fijos (con ritmo) que caen entre hoy y `dias`. Lo que ya esta pendiente en el banco no se cuenta
    otra vez. excluir: comercios que no son pago fijo (por ejemplo el pago de tus tarjetas)."""
    hoy = hoy or date.today()
    fin = hoy + timedelta(days=dias)
    pendientes = [(_comercio(m.get("nombre") or ""), _f(m["fecha"])) for m in movs
                  if m.get("pendiente") and float(m.get("monto") or 0) > 0 and m.get("fecha")]
    out = []
    for p in con_ritmo(movs, False, hoy):
        if p["clave"] in (excluir or set()):
            continue
        d = _f(p["proxima"])
        while d <= fin:
            if not any(c == p["clave"] and abs((f - d).days) <= 4 for c, f in pendientes):
                out.append({"nombre": p["nombre"], "fecha": d.isoformat(), "monto": p["monto"]})
            d = _siguiente(d, p["cada"], p["dia"])
    return sorted(out, key=lambda x: x["fecha"])


def calcular(cuentas: list[dict], movs: list[dict], hoy: date | None = None, colchon: float = 0.0) -> dict:
    hoy = hoy or date.today()
    corrientes = [c for c in cuentas if c.get("tipo") == "depository" and (c.get("subtipo") or "") == "checking"] or \
        [c for c in cuentas if c.get("tipo") == "depository" and (c.get("subtipo") or "") not in ("savings", "cd")]
    tiene = sum(float(c.get("disponible") if c.get("disponible") is not None else c.get("saldo") or 0)
                for c in corrientes)
    tarjetas = sum(float(c.get("saldo") or 0) for c in cuentas if c.get("tipo") == "credit")
    # solo lo que entra y sale de tus cuentas corrientes: lo que entra a una tarjeta es tu propio pago, no un ingreso
    ids = {c.get("id") for c in corrientes if c.get("id")}
    propios = [m for m in movs if m.get("cuenta") in ids] if ids and any(m.get("cuenta") for m in movs) else movs
    # el pago de una tarjeta (sale de la corriente y entra a la tarjeta el mismo monto) no es un pago fijo: es lo que
    # gastaste con ella; lo que debes hoy en tarjetas se descuenta aparte
    de_tarjeta = {c.get("id") for c in cuentas if c.get("tipo") == "credit"}
    abonos = [(round(-float(m["monto"]), 2), _f(m["fecha"])) for m in movs
              if m.get("cuenta") in de_tarjeta and float(m.get("monto") or 0) < 0 and m.get("fecha")]
    a_tarjeta = {_comercio(m.get("nombre") or "") for m in propios if float(m.get("monto") or 0) > 0 and m.get("fecha")
                 and any(abs(round(float(m["monto"]), 2) - x) < 0.01 and abs((_f(m["fecha"]) - f).days) <= 4
                         for x, f in abonos)}
    ingresos = ingresos_que_se_repiten(propios, hoy)
    pagos = pagos_proximos(propios, hoy, excluir=a_tarjeta)
    tiene -= max(tarjetas, 0.0)  # lo que debes en tarjetas ya esta gastado
    fin = hoy + timedelta(days=HORIZONTE)
    entradas: list[dict] = []
    for i in ingresos:
        d = _f(i["proxima"])
        while d <= fin:
            entradas.append({"nombre": i["nombre"], "fecha": d.isoformat(), "monto": i["monto"]})
            d = _siguiente(d, i["cada"], i["dia"])
    por_dia: dict[str, float] = defaultdict(float)
    for e in entradas:
        por_dia[e["fecha"]] += e["monto"]
    for p in pagos:
        por_dia[p["fecha"]] -= p["monto"]
    saldo, peor, peor_dia = tiene, tiene, hoy.isoformat()
    libre_semana = None
    d = hoy
    while d <= fin:
        saldo += por_dia.get(d.isoformat(), 0.0)
        if saldo < peor:
            peor, peor_dia = saldo, d.isoformat()
        semanas = (d - hoy).days // 7 + 1  # gastando lo mismo cada semana, hasta ese dia ya gastaste `semanas` veces
        tope = (saldo - colchon) / semanas
        libre_semana = tope if libre_semana is None else min(libre_semana, tope)
        d += timedelta(days=1)
    grande = max((e["monto"] for e in entradas), default=0)
    principales = [e for e in entradas if e["monto"] >= grande * 0.2]  # el sueldo, no una entrada chica
    proximo_ingreso = min(principales, key=lambda x: x["fecha"]) if principales else None
    hasta = proximo_ingreso["fecha"] if proximo_ingreso else fin.isoformat()
    antes = [p for p in pagos if p["fecha"] < hasta]
    return {"tiene": round(tiene + max(tarjetas, 0.0), 2), "tarjetas": round(tarjetas, 2), "ingresos": ingresos, "pagos": pagos,
            "proximo_ingreso": proximo_ingreso, "pagos_antes_del_ingreso": antes,
            "libre_semana": round(libre_semana or 0.0, 2), "peor_saldo": round(peor, 2), "peor_dia": peor_dia,
            "colchon": colchon, "sin_datos": not corrientes, "con_ritmo": bool(ingresos)}


def _ddmm(s: str) -> str:
    return f"{s[8:10]}/{s[5:7]}"


def texto(r: dict) -> str:
    if r.get("sin_datos"):
        return "No tengo una cuenta corriente conectada para calcular tu presupuesto."
    partes = []
    libre = r["libre_semana"]
    if libre > 0:
        partes.append(f"Puedes gastar unos {libre:,.0f} dólares por semana sin tocar tus pagos fijos.")
    else:
        partes.append(f"Ojo: con lo que tienes y lo que va a entrar, el saldo bajaría a {r['peor_saldo']:,.2f} el "
                      f"{_ddmm(r['peor_dia'])}; no te queda margen para gastos esta semana.")
    partes.append(f"Ahora tienes {r['tiene']:,.2f} disponibles en tu cuenta corriente.")
    if r["proximo_ingreso"]:
        pi = r["proximo_ingreso"]
        partes.append(f"Próximo ingreso: {pi['nombre']}, unos {pi['monto']:,.2f} el {_ddmm(pi['fecha'])}.")
    else:
        partes.append("No veo un ingreso que llegue con ritmo fijo, así que no cuento con entradas.")
    if any(re.search(r"(?i)hysa|saving|ahorro|fidelity|invest|brokerage|robinhood|vanguard|schwab", p["nombre"])
           for p in r["pagos"]):
        partes.append("Ya cuento tus ahorros e inversiones automáticos como pagos (no se tocan).")
    importantes = [p for p in r["pagos_antes_del_ingreso"] if p["monto"] >= 10]  # los centavos cuentan, no se nombran
    if importantes:
        partes.append("Antes de eso pagas: " + "; ".join(
            f"{p['nombre']} {p['monto']:,.2f} el {_ddmm(p['fecha'])}" for p in importantes[:6]) + ".")
    if r["tarjetas"] > 0:
        partes.append(f"Ya descontado lo que debes en tarjetas ({r['tarjetas']:,.2f}).")
    return " ".join(partes) + " (Según tus movimientos del banco.)"


# ------------------------------------------------------------------ lo que se sale de lo normal
def fuera_de_lo_normal(movs: list[dict], hoy: date | None = None, dias: int = 4) -> list[dict]:
    """Cobro repetido (mismo comercio y monto en 3 dias), un cargo 3 veces mas alto de lo que ese comercio suele
    cobrar (y de mas de 50) y un pago fijo que subio mas de 15 %. {clave, texto}."""
    hoy = hoy or date.today()
    desde = (hoy - timedelta(days=dias)).isoformat()
    gastos = [m for m in movs if float(m.get("monto") or 0) > 0 and m.get("categoria") not in NO_GASTO]
    por_comercio: dict[str, list[dict]] = defaultdict(list)
    for m in gastos:
        por_comercio[_comercio(m.get("nombre") or "")].append(m)
    out = []
    for k, lista in por_comercio.items():
        if not k:
            continue
        lista = sorted(lista, key=lambda x: x.get("fecha") or "")
        recientes = [m for m in lista if (m.get("fecha") or "") >= desde]
        for a, b in zip(recientes, recientes[1:]):
            if (abs(float(a["monto"]) - float(b["monto"])) < 0.01 and (_f(b["fecha"]) - _f(a["fecha"])).days <= 3
                    and not a.get("pendiente") and not b.get("pendiente")):
                out.append({"clave": f"doble:{k}:{a['fecha']}:{b['fecha']}:{a['monto']}",
                            "texto": f"{nombre_humano(a['nombre'])} te cobró {float(a['monto']):,.2f} dos veces "
                                     f"({_ddmm(a['fecha'])} y {_ddmm(b['fecha'])}). Puede ser un cobro repetido."})
        viejos = [float(m["monto"]) for m in lista if (m.get("fecha") or "") < desde]
        if len(viejos) >= 3:
            normal = statistics.median(viejos)
            for m in recientes:
                if float(m["monto"]) >= max(50.0, normal * 3):
                    out.append({"clave": f"alto:{k}:{m['fecha']}:{m['monto']}",
                                "texto": f"{nombre_humano(m['nombre'])} te cobró {float(m['monto']):,.2f} el "
                                         f"{_ddmm(m['fecha'])}; normalmente son unos {normal:,.2f}."})
    for p in pagos_que_se_repiten(movs, hoy):
        k = _comercio(p["nombre"])
        montos = [float(m["monto"]) for m in sorted(por_comercio.get(k, []), key=lambda x: x["fecha"])]
        if len(montos) >= 2 and montos[-1] > montos[-2] * 1.15 and (hoy - _f(p["fechas"][-1])).days <= dias:
            out.append({"clave": f"subio:{k}:{p['fechas'][-1]}",
                        "texto": f"{nombre_humano(p['nombre'])} subió de {montos[-2]:,.2f} a {montos[-1]:,.2f}."})
    return out

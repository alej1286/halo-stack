"""Tus cuentas de banco por Plaid (solo lectura): saldos, movimientos y en que se va el dinero.

- Las llaves de Plaid (client_id y secret) y el acceso a cada banco se guardan SOLO en esta PC (plaid.json),
  nunca en el repositorio ni en la app.
- Los bancos se conectan en la ventana de Plaid (http://127.0.0.1:8765/plaid, en esta PC): la contrasena del
  banco la escribes tu ahi; Halo nunca la ve.
- Solo lee. No mueve dinero, no paga, no transfiere.
- Los movimientos se guardan en esta PC (para no pedirle todo a Plaid cada vez y poder sumar por mes).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

log = logging.getLogger("cerebro")
REINTENTO_BANCO = 600  # s sin volver a probar un banco que acaba de fallar
URLS = {"production": "https://production.plaid.com", "sandbox": "https://sandbox.plaid.com"}

# categorias de Plaid (personal_finance_category.primary) dichas como persona
CATEGORIAS = {
    "INCOME": "ingresos", "TRANSFER_IN": "transferencias recibidas", "TRANSFER_OUT": "transferencias enviadas",
    "LOAN_PAYMENTS": "pagos de prestamos y tarjetas", "LOAN_DISBURSEMENTS": "prestamos recibidos", "BANK_FEES": "cargos del banco", "ENTERTAINMENT": "entretenimiento",
    "FOOD_AND_DRINK": "comida y restaurantes", "GENERAL_MERCHANDISE": "compras", "HOME_IMPROVEMENT": "casa",
    "MEDICAL": "salud", "PERSONAL_CARE": "cuidado personal", "GENERAL_SERVICES": "servicios",
    "GOVERNMENT_AND_NON_PROFIT": "gobierno y donaciones", "TRANSPORTATION": "transporte", "TRAVEL": "viajes",
    "RENT_AND_UTILITIES": "renta y servicios de la casa", "OTHER": "otros",
}
# lo que no es gasto de verdad (mover dinero entre tus cuentas o recibirlo)
NO_GASTO = {"INCOME", "TRANSFER_IN", "TRANSFER_OUT", "LOAN_PAYMENTS", "LOAN_DISBURSEMENTS"}


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


class ErrorPlaid(Exception):
    pass


class Finanzas:
    def __init__(self, cfg, ruta: Path | None = None, http: httpx.AsyncClient | None = None):
        self.cfg = cfg
        self.ruta = ruta or Path(cfg.carpeta) / "plaid.json"
        self._http = http or httpx.AsyncClient(timeout=30)
        self._lock = asyncio.Lock()
        self.datos = self._leer()

    # ------------------------------------------------------------------ guardado (solo en esta PC)
    def _leer(self) -> dict:
        try:
            d = json.loads(self.ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d.setdefault("client_id", "")
        d.setdefault("secret", "")
        d.setdefault("entorno", "production")
        d.setdefault("bancos", {})  # item_id -> {access_token, banco, cursor, movimientos{id: ...}, cuentas[...]}
        return d

    def _guardar(self):
        tmp = self.ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.datos, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.ruta)

    @property
    def configurado(self) -> bool:
        return bool(self.datos["client_id"] and self.datos["secret"])

    @property
    def conectado(self) -> bool:
        return self.configurado and bool(self.datos["bancos"])

    def poner_llaves(self, client_id: str, secret: str, entorno: str = "production"):
        client_id, secret = (client_id or "").strip(), (secret or "").strip()
        if not re.fullmatch(r"[0-9a-f]{24}", client_id):
            raise ErrorPlaid("El Client ID de Plaid son 24 letras y numeros (lo ves en el panel de Plaid).")
        if not re.fullmatch(r"[0-9a-f]{30}", secret):
            raise ErrorPlaid("El secret de Plaid son 30 letras y numeros (Developers > Keys).")
        if entorno not in URLS:
            raise ErrorPlaid("Entorno invalido.")
        self.datos.update(client_id=client_id, secret=secret, entorno=entorno)
        self._guardar()

    def estado(self) -> dict:
        """Lo que se puede mostrar (sin llaves ni tokens)."""
        return {"configurado": self.configurado, "entorno": self.datos["entorno"],
                "bancos": [{"id": k, "banco": b.get("banco", "?"),
                            "cuentas": [f"{c.get('nombre')} ...{c.get('mask') or ''}" for c in b.get("cuentas", [])],
                            "movimientos": len(b.get("movimientos", {})),
                            "actualizado": b.get("actualizado"), "fallo": b.get("fallo") or ""} for k, b in self.datos["bancos"].items()]}

    # ------------------------------------------------------------------ Plaid
    async def _post(self, ruta: str, cuerpo: dict) -> dict:
        if not self.configurado:
            raise ErrorPlaid("Plaid no esta configurado (abre http://127.0.0.1:8765/plaid en la PC).")
        r = await self._http.post(URLS[self.datos["entorno"]] + ruta, json={
            "client_id": self.datos["client_id"], "secret": self.datos["secret"], **cuerpo})
        d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code >= 400:
            codigo = d.get("error_code", r.status_code)
            if codigo in ("ITEM_LOGIN_REQUIRED", "PENDING_EXPIRATION"):
                raise ErrorPlaid("El banco pide volver a iniciar sesion en Plaid (abre /plaid en la PC y "
                                 "vuelve a conectarlo).")
            raise ErrorPlaid(f"Plaid {codigo}: {d.get('display_message') or d.get('error_message') or r.text[:200]}")
        return d

    async def link_token(self, actualizar_item: str = "") -> str:
        cuerpo = {"client_name": "Halo", "language": "es", "country_codes": ["US"],
                  "user": {"client_user_id": "halo-usuario"}}
        if actualizar_item:  # volver a iniciar sesion en un banco ya conectado
            cuerpo["access_token"] = self.datos["bancos"][actualizar_item]["access_token"]
        else:
            cuerpo["products"] = ["transactions"]
            cuerpo["transactions"] = {"days_requested": 730}
        return (await self._post("/link/token/create", cuerpo))["link_token"]

    async def conectar(self, public_token: str, banco: str = "") -> dict:
        d = await self._post("/item/public_token/exchange", {"public_token": public_token})
        self.datos["bancos"][d["item_id"]] = {"access_token": d["access_token"], "banco": banco or "Banco",
                                              "cursor": "", "movimientos": {}, "cuentas": []}
        self._guardar()
        log.info("[finanzas] banco conectado: %s", banco)
        try:
            await self.actualizar()
        except Exception as e:  # los movimientos pueden tardar unos minutos en estar listos la primera vez
            log.info("[finanzas] primera lectura: %s", e)
        return self.estado()

    async def quitar(self, item_id: str):
        b = self.datos["bancos"].get(item_id)
        if not b:
            return
        try:
            await self._post("/item/remove", {"access_token": b["access_token"]})
        finally:
            self.datos["bancos"].pop(item_id, None)
            self._guardar()

    async def actualizar(self, si_mas_viejo_que: float = 0) -> None:
        """Trae saldos y movimientos nuevos de cada banco (transactions/sync: solo lo que cambio). Si uno falla (pide volver a
        iniciar sesion), los demas se actualizan igual y de ese se dice de cuando son sus datos."""
        fallos, bien = [], 0
        async with self._lock:
            for b in list(self.datos["bancos"].values()):
                if si_mas_viejo_que and time.time() - float(b.get("actualizado_ts", 0)) < si_mas_viejo_que:
                    continue
                if si_mas_viejo_que and time.time() - float(b.get("fallo_ts", 0)) < REINTENTO_BANCO:
                    continue  # acaba de fallar: no se hace esperar cada pregunta por el
                try:
                    await self._actualizar_banco(b)
                    b.pop("fallo", None)
                    b.pop("fallo_ts", None)
                    bien += 1
                except (ErrorPlaid, httpx.HTTPError, KeyError, ValueError) as e:
                    b["fallo"], b["fallo_ts"] = str(e)[:200] or e.__class__.__name__, time.time()
                    log.warning("[finanzas] un banco no se pudo actualizar: %s", b["fallo"])
                    fallos.append(e)
                self._guardar()
        if fallos and not bien:
            raise fallos[0]

    async def _actualizar_banco(self, b: dict):
        cuentas = (await self._post("/accounts/get", {"access_token": b["access_token"]}))["accounts"]
        b["cuentas"] = [{"id": c["account_id"], "nombre": c.get("official_name") or c.get("name"),
                         "mask": c.get("mask"), "tipo": c.get("type"), "subtipo": c.get("subtype"),
                         "saldo": (c.get("balances") or {}).get("current"),
                         "disponible": (c.get("balances") or {}).get("available"),
                         "limite": (c.get("balances") or {}).get("limit"),
                         "moneda": (c.get("balances") or {}).get("iso_currency_code") or "USD"}
                        for c in cuentas]
        cursor = b.get("cursor", "")
        for _ in range(40):
            d = await self._post("/transactions/sync", {"access_token": b["access_token"],
                                                        "cursor": cursor, "count": 500})
            for t in d.get("added", []) + d.get("modified", []):
                b["movimientos"][t["transaction_id"]] = {
                    "cuenta": t.get("account_id"), "fecha": t.get("date"), "monto": t.get("amount"),
                    "nombre": t.get("merchant_name") or t.get("name"),
                    "categoria": ((t.get("personal_finance_category") or {}).get("primary") or "OTHER"),
                    "pendiente": bool(t.get("pending"))}
            for t in d.get("removed", []):
                b["movimientos"].pop(t.get("transaction_id"), None)
            cursor = d.get("next_cursor", cursor)
            if not d.get("has_more"):
                break
        b["cursor"] = cursor
        b["actualizado_ts"] = time.time()
        b["actualizado"] = datetime.now().strftime("%d/%m %H:%M")

    # ------------------------------------------------------------------ lo que se le cuenta al usuario
    def _cuentas(self) -> list[dict]:
        return [{**c, "banco": b.get("banco", "")} for b in self.datos["bancos"].values() for c in b.get("cuentas", [])]

    def _movs(self) -> list[dict]:
        nombres = {c["id"]: f"{c['banco']} {c['nombre']} ...{c.get('mask') or ''}" for c in self._cuentas()}
        out = []
        for b in self.datos["bancos"].values():
            for m in b.get("movimientos", {}).values():
                out.append({**m, "cuenta_nombre": nombres.get(m.get("cuenta"), "")})
        return sorted(out, key=lambda m: m.get("fecha") or "", reverse=True)

    def texto_saldos(self) -> str:
        cs = self._cuentas()
        if not cs:
            return "Todavia no hay bancos conectados."
        lineas = []
        for c in cs:
            saldo = c.get("saldo")
            extra = ""
            if c.get("tipo") == "credit" and c.get("limite"):
                extra = f" (debes {saldo:,.2f} de un limite de {c['limite']:,.2f})" if saldo is not None else ""
            elif c.get("tipo") == "loan":
                extra = " (lo que falta por pagar del prestamo)"
            elif c.get("disponible") is not None and abs((c.get("disponible") or 0) - (saldo or 0)) >= 1:
                extra = f" (disponible {c['disponible']:,.2f})"
            lineas.append(f"- {c['banco']} {c['nombre']} ...{c.get('mask') or ''} [{c.get('subtipo') or c.get('tipo')}]: "
                          + (f"{saldo:,.2f} {c.get('moneda')}" if saldo is not None else "sin saldo") + extra)
        hora = max(self.datos["bancos"].values(), key=lambda b: b.get("actualizado_ts") or 0).get("actualizado") or ""
        for b in self.datos["bancos"].values():
            if b.get("fallo"):
                lineas.append(f"OJO: {b.get('banco', 'un banco')} no se pudo actualizar; lo suyo es de "
                              f"{b.get('actualizado') or 'antes'}: dilo. Motivo: {b['fallo']}")
        return f"Saldos (actualizados {hora}):\n" + "\n".join(lineas)

    def texto_movimientos(self, desde: str = "", hasta: str = "", buscar: str = "", categoria: str = "",
                          cantidad: int = 40) -> str:
        movs = self._movs()
        if desde:
            movs = [m for m in movs if (m.get("fecha") or "") >= desde]
        if hasta:
            movs = [m for m in movs if (m.get("fecha") or "") <= hasta]
        if buscar:
            q = plano(buscar)
            movs = [m for m in movs if q in plano(m.get("nombre") or "")]
        if categoria:
            q = plano(categoria)
            claves = [k for k, v in CATEGORIAS.items() if q in plano(v) or q in k.lower()]
            movs = [m for m in movs if m.get("categoria") in claves]
        if not movs:
            return "No encontre movimientos con eso."
        lineas = [f"- {m['fecha']} {(m.get('nombre') or '?')[:60]}: "
                  + (f"gasto {m['monto']:,.2f}" if (m.get("monto") or 0) > 0 else f"entrada {-m['monto']:,.2f}")
                  + f" [{CATEGORIAS.get(m.get('categoria'), 'otros')}] {m['cuenta_nombre']}"
                  + (" (pendiente)" if m.get("pendiente") else "") for m in movs[:max(1, min(cantidad, 200))]]
        return f"Movimientos ({len(movs)} en total; del mas nuevo al mas viejo):\n" + "\n".join(lineas)

    def texto_resumen(self, mes: str = "") -> str:
        """Gastos del mes por categoria y donde mas se fue el dinero, mas ingresos y cargos que se repiten."""
        mes = mes or date.today().strftime("%Y-%m")
        movs = [m for m in self._movs() if (m.get("fecha") or "").startswith(mes) and not m.get("pendiente")]
        if not movs:
            return f"No hay movimientos de {mes} todavia."
        por_cat: dict[str, float] = defaultdict(float)
        por_lugar: dict[str, float] = defaultdict(float)
        ingresos = prestamos = 0.0
        for m in movs:
            monto = float(m.get("monto") or 0)  # Plaid: positivo = sale dinero, negativo = entra
            cat = m.get("categoria")
            if cat == "INCOME":  # sueldo, intereses...
                ingresos += -monto
                continue
            if cat == "LOAN_DISBURSEMENTS":  # un prestamo que te depositaron no es ingreso
                prestamos += -monto
                continue
            if cat in NO_GASTO:  # pagar la tarjeta o pasar dinero entre tus cuentas no es gasto ni ingreso
                continue
            # un reembolso (monto negativo) descuenta de su categoria y de su comercio
            por_cat[CATEGORIAS.get(m.get("categoria"), "otros")] += monto
            por_lugar[m.get("nombre") or "?"] += monto
        por_cat = {k: v for k, v in por_cat.items() if v > 0.005}
        por_lugar = {k: v for k, v in por_lugar.items() if v > 0.005}
        gasto = sum(por_cat.values())
        cats = sorted(por_cat.items(), key=lambda x: -x[1])
        lugares = sorted(por_lugar.items(), key=lambda x: -x[1])[:8]
        # cargos que se repiten: el mismo comercio en 3 meses distintos de los ultimos 4
        hace4 = (date.today().replace(day=1) - timedelta(days=95)).strftime("%Y-%m")
        meses_por: dict[str, set] = defaultdict(set)
        montos_por: dict[str, list] = defaultdict(list)
        for m in self._movs():
            if (m.get("fecha") or "") >= hace4 and (m.get("monto") or 0) > 0 and m.get("categoria") not in NO_GASTO:
                meses_por[m.get("nombre") or "?"].add(m["fecha"][:7])
                montos_por[m.get("nombre") or "?"].append(float(m["monto"]))
        fijos = sorted(((n, sum(v) / len(v)) for n, v in montos_por.items() if len(meses_por[n]) >= 3),
                       key=lambda x: -x[1])[:10]
        partes = [f"Mes {mes}: gastos {gasto:,.2f}, ingresos {ingresos:,.2f} (sin contar pagos de tarjetas ni "
                  "transferencias entre tus cuentas)."
                  + (f" Ademas te depositaron {prestamos:,.2f} de un prestamo." if prestamos else ""),
                  "Por categoria: " + "; ".join(f"{c} {v:,.2f}" for c, v in cats),
                  "Donde mas: " + "; ".join(f"{n} {v:,.2f}" for n, v in lugares)]
        if fijos:
            partes.append("Cargos que se repiten cada mes (promedio): " + "; ".join(f"{n} {v:,.2f}" for n, v in fijos))
        return "\n".join(partes)


# ------------------------------------------------------------------ pagos que se repiten cada mes
NO_FIJO = {"INCOME", "TRANSFER_IN", "LOAN_DISBURSEMENTS", "FOOD_AND_DRINK", "GENERAL_MERCHANDISE", "ENTERTAINMENT",
           "TRAVEL", "PERSONAL_CARE"}


def _comercio(nombre: str) -> str:
    """'SPRINGFIELD LENDING ACH 8823' y 'Springfield Lending' son el mismo: sin numeros ni palabras de banco."""
    t = re.sub(r"\d+", " ", plano(nombre or ""))
    t = re.sub(r"\b(ach|debit|payment|pymt|pmt|autopay|online|web|ppd|id|des|co|inc|llc|transfer|pago|recurring)\b",
               " ", t)
    return " ".join(t.split()[:3])


def pagos_que_se_repiten(movs: list[dict], hoy: date | None = None, meses: int = 4) -> list[dict]:
    """Cargos al mismo comercio en meses distintos, cerca del mismo dia del mes y por un monto parecido: un pago
    fijo (prestamo, seguro, renta, suscripcion). Solo de movimientos reales del banco: nada se adivina.
    Devuelve {nombre, dia, monto, fechas, categoria}."""
    hoy = hoy or date.today()
    desde = (hoy - timedelta(days=31 * meses)).isoformat()
    grupos: dict[str, list[dict]] = defaultdict(list)
    for m in movs:
        if (m.get("pendiente") or (m.get("monto") or 0) <= 0 or (m.get("fecha") or "") < desde
                or m.get("categoria") in NO_FIJO):
            continue
        if (k := _comercio(m.get("nombre") or "")) and len(k) >= 3:
            grupos[k].append(m)
    out = []
    for k, lista in grupos.items():
        por_mes = {}
        for m in sorted(lista, key=lambda x: x["fecha"]):
            por_mes.setdefault(m["fecha"][:7], m)  # uno por mes (el primero)
        if len(por_mes) < 2:
            continue
        ms = list(por_mes.values())
        dias = [int(m["fecha"][8:10]) for m in ms]
        montos = [float(m["monto"]) for m in ms]
        if max(dias) - min(dias) > 4:  # no cae cerca del mismo dia: no es un pago fijo
            continue
        if max(montos) > min(montos) * 1.3:  # montos muy distintos: compras sueltas, no una cuota
            continue
        ultimo = ms[-1]
        if (hoy - date.fromisoformat(ultimo["fecha"])).days > 45:  # ya no se cobra
            continue
        out.append({"nombre": ultimo.get("nombre") or k, "dia": sorted(dias)[len(dias) // 2],
                    "monto": round(montos[-1], 2), "fechas": [m["fecha"] for m in ms],
                    "categoria": ultimo.get("categoria")})
    return sorted(out, key=lambda x: x["dia"])


def nombre_humano(nombre: str) -> str:
    """Como lo diria una persona: 'Online Payment 3145 To SPRINGFIELD CREDIT UNION LOAN 12/02' -> 'Springfield Credit
    Union (préstamo)'; una transferencia internacional con referencias -> 'transferencia internacional a Banco de Ramiro'.
    Sin numeros de referencia, telefonos ni ids."""
    t = " ".join((nombre or "").split())
    up = t.upper()
    if "WIRE" in up and "FEE" in up:
        return "cargo del banco por transferencia internacional"
    if "PAPER STATEMENT" in up:
        return "cargo del banco por estado de cuenta en papel"
    if re.search(r"\b(MONTHLY|MAINTENANCE|SERVICE) (FEE|CHARGE)\b", up):
        return "cargo mensual del banco"
    if "WIRE" in up:
        m = re.search(r"A/C:\s*([A-Z][A-Z .&]*)", up)
        palabras = (m.group(1).split() if m else [])[:3]  # "BANCO DE X": el nombre del banco, sin ciudad ni pais
        while palabras and palabras[-1] in ("DE", "LA", "DEL", "EL", "Y"):
            palabras.pop()
        banco = " ".join(palabras).title().replace(" De ", " de ").replace(" La ", " la ")
        return f"transferencia internacional{' a ' + banco.strip() if banco else ''}"
    t = re.sub(r"(?i)^(?:online|recurring|ach|debit|card)?\s*(?:payment|pmt|pymt)\s*\d*\s*to\s+", "", t)
    t = re.sub(r"(?i)\b(?:ref|taxid|tel|trn|id|conf)[:#]?\s*\S+", " ", t)
    t = re.sub(r"\b\d{1,2}/\d{1,2}\b|\b\d{4,}\b", " ", t)  # fechas "12/02" y numeros largos
    t = re.sub(r"(?i)\b(ach|ppd|web|sd|des|co id|indn|online)\b", " ", t)
    prestamo = bool(re.search(r"(?i)\bloan\b", t))
    t = re.sub(r"(?i)\bloan\b", " ", t)
    t = " ".join(t.split()[:5]).strip(" -:/")
    if t.isupper():
        t = t.title()
    return f"{t} (préstamo)" if prestamo and t else (t or "un pago")


def _texto_pago_fijo(p: dict) -> str:
    fechas = ", ".join(f"{f[8:10]}/{f[5:7]}" for f in p["fechas"][-3:])
    n = nombre_humano(p["nombre"])
    que = (f"paga un {n} de unos {p['monto']:,.2f} dólares" if n.startswith("cargo") else
           f"paga una {n} de unos {p['monto']:,.2f} dólares" if n.startswith("transferencia") else
           f"paga a {n} unos {p['monto']:,.2f} dólares")
    return f"El usuario {que} cerca del día {p['dia']} de cada mes (movimientos del banco: {fechas})."


async def aprender_pagos_fijos(mem, fin: "Finanzas") -> list[str]:
    """Guarda en la memoria los pagos fijos que salen de tus movimientos del banco (dato comprobado, con su fuente),
    para saber con seguridad cuando toca cada uno. Cada pago se guarda una vez; si cambia el dia o el monto, se
    actualiza."""
    if not fin.conectado:
        return []
    try:
        hechos = json.loads(mem.meta("pagos_fijos") or "{}")
    except ValueError:
        hechos = {}
    nuevos = []
    for p in pagos_que_se_repiten(fin._movs()):
        clave = _comercio(p["nombre"])
        texto = _texto_pago_fijo(p)
        firma = f"{p['dia']}|{round(p['monto'])}|{nombre_humano(p['nombre'])}"
        if hechos.get(clave, {}).get("firma") == firma:
            continue
        viejo = hechos.get(clave, {}).get("id")
        if viejo:
            with contextlib.suppress(Exception):
                mem.retirar(int(viejo), motivo="pago fijo actualizado con los movimientos del banco")
        # el texto se arma solo con los movimientos (no lo escribe un modelo): la fuente son esos mismos datos
        fuente = texto + "\n" + "\n".join(f"{f} {nombre_humano(p['nombre'])} {p['monto']}" for f in p["fechas"])
        rid = await mem.agregar(texto, "fuente", fijo=False, fuente=fuente, ref="movimientos del banco (Plaid)")
        if rid:
            hechos[clave] = {"firma": firma, "id": rid}
            nuevos.append(texto)
    mem.meta("pagos_fijos", json.dumps(hechos))
    return nuevos


# ------------------------------------------------------------------ cargos que se pueden evitar
def cargos_evitables(movs: list[dict], hoy: date | None = None) -> list[dict]:
    """Cargos del banco que se repiten cada mes (estado en papel, mantenimiento, cargo por transferencia): cuanto
    cuestan al mes y al año. Si el cargo acompaña a una transferencia que se repite el mismo dia, dice que parte es
    de la transferencia (25 de 300 = 8.3 %). Solo cifras de tus movimientos."""
    fijos = pagos_que_se_repiten(movs, hoy)
    out = []
    for p in fijos:
        n = nombre_humano(p["nombre"])
        if not (p.get("categoria") == "BANK_FEES" or n.startswith("cargo")):
            continue
        c = {"clave": _comercio(p["nombre"]), "que": n, "monto": p["monto"], "al_anio": round(p["monto"] * 12, 2)}
        junto = [q for q in fijos if q is not p and abs(q["dia"] - p["dia"]) <= 1 and q["monto"] > p["monto"]
                 and nombre_humano(q["nombre"]).startswith("transferencia")]
        if junto:
            c["sobre"] = junto[0]["monto"]
            c["porcentaje"] = round(p["monto"] * 100 / junto[0]["monto"], 1)
        out.append(c)
    return out


def texto_cargo(c: dict) -> str:
    t = f"Pagas {c['monto']:,.2f} dólares cada mes de {c['que']}: unos {c['al_anio']:,.2f} al año."
    if c.get("porcentaje"):
        t = (f"Cada transferencia internacional de {c['sobre']:,.2f} dólares te cuesta {c['monto']:,.2f} de cargo "
             f"({c['porcentaje']:g} %): unos {c['al_anio']:,.2f} al año.")
    if "papel" in c["que"]:
        t += " Normalmente se quita pidiendo los estados de cuenta electrónicos en tu banco."
    return t + " (Según tus movimientos del banco.)"


async def avisar_cargos_evitables(mem, fin: "Finanzas", avisar) -> list[str]:
    """Una vez por cargo: te dice cuanto te cuesta al año. Si el monto cambia mucho, vuelve a avisar."""
    if not fin.conectado or avisar is None:
        return []
    try:
        vistos = json.loads(mem.meta("cargos_avisados") or "{}")
    except ValueError:
        vistos = {}
    dichos = []
    for c in cargos_evitables(fin._movs()):
        if vistos.get(c["clave"]) == round(c["monto"]):
            continue
        texto = texto_cargo(c)
        await avisar(texto, "💸 Un cargo que se repite cada mes")
        vistos[c["clave"]] = round(c["monto"])
        dichos.append(texto)
    mem.meta("cargos_avisados", json.dumps(vistos))
    return dichos

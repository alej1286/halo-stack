import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from cerebro import composio as cp


class Cfg:
    def __init__(self):
        self.datos = {}
        self.guardadas = 0

    def guardar(self):
        self.guardadas += 1


def _con_respuestas(monkeypatch, respuestas, vistas):
    real = httpx.AsyncClient

    def transporte(req):
        vistas.append((req.method, req.url.path, json.loads(req.content or b"{}"), dict(req.headers)))
        for (m, ruta), r in respuestas.items():
            if req.method == m and req.url.path.endswith(ruta):
                return httpx.Response(200, json=r)
        return httpx.Response(404, json={"message": "no"})

    monkeypatch.setattr(cp.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(transporte), **k))


def test_solo_lee():
    assert cp.solo_lee("ZOHO_INVENTORY_LIST_PURCHASE_ORDERS")
    assert cp.solo_lee("GOOGLE_MAPS_GET_ROUTE")
    assert not cp.solo_lee("ZOHO_INVENTORY_CREATE_PURCHASE_RECEIVE")
    assert not cp.solo_lee("ZOHO_INVENTORY_BULK_MARK_PURCHASE_RECEIVES_RECEIVED")
    assert not cp.solo_lee("GMAIL_SEND_EMAIL")
    assert not cp.solo_lee("SOMETHING_WEIRD")  # en duda: pide el si


def test_sin_apps_los_modelos_no_ven_nada():
    c = cp.Composio(Cfg())
    assert not c.activo
    c.guardar_clave("ak_1234567890abcdef")
    assert not c.activo  # clave sola no basta
    c.agregar("Zoho_Inventory")
    assert c.activo and c.apps == ["zoho_inventory"]
    assert c.publico()["api_key_final"] == "cdef" and "api_key" not in c.publico()
    c.quitar("zoho_inventory")
    assert not c.activo


def test_clave_rara_se_rechaza():
    with pytest.raises(cp.ErrorComposio):
        cp.Composio(Cfg()).guardar_clave("con espacio")


def test_sesion_solo_con_tus_apps_y_ejecutar(monkeypatch):
    vistas = []
    _con_respuestas(monkeypatch, {
        ("POST", "/tool_router/session"): {"session_id": "s1"},
        ("POST", "/tool_router/session/s1/execute"): {"data": {"ok": 1}},
        ("POST", "/tool_router/session/s1/link"): {"redirect_url": "https://x/y", "connected_account_id": "ca"},
    }, vistas)
    c = cp.Composio(Cfg())
    c.guardar_clave("ak_1234567890abcdef")
    c.agregar("zoho_inventory")
    r = asyncio.run(c.ejecutar("zoho_inventory_list_purchase_orders", {}))
    assert json.loads(r) == {"ok": 1}
    m, ruta, cuerpo, cab = vistas[0]
    assert cuerpo["toolkits"] == {"enable": ["zoho_inventory"]} and cab["x-api-key"] == "ak_1234567890abcdef"
    assert vistas[1][2]["tool_slug"] == "ZOHO_INVENTORY_LIST_PURCHASE_ORDERS"
    assert asyncio.run(c.conectar("zoho_inventory"))["url"] == "https://x/y"
    assert sum(1 for v in vistas if v[1].endswith("/tool_router/session")) == 1  # la sesion se reusa
    c.agregar("google_maps")
    asyncio.run(c.ejecutar("GOOGLE_MAPS_GET_ROUTE", {}))
    assert sum(1 for v in vistas if v[1].endswith("/tool_router/session")) == 2  # otra app: sesion nueva


def test_explorar(monkeypatch):
    _con_respuestas(monkeypatch, {("GET", "/toolkits"): {"items": [
        {"slug": "zoho_inventory", "name": "Zoho Inventory", "meta": {"description": "stock", "tools_count": 80}}],
        "next_cursor": "c2"}}, [])
    c = cp.Composio(Cfg())
    c.guardar_clave("ak_1234567890abcdef")
    c.agregar("zoho_inventory")
    d = asyncio.run(c.explorar("zoho"))
    assert d["siguiente"] == "c2" and d["apps"][0]["agregada"] and d["apps"][0]["herramientas"] == 80


def test_herramienta_que_cambia_pide_si(monkeypatch):
    from cerebro.herramientas import Herramientas
    h = Herramientas.__new__(Herramientas)
    h.pendiente = None
    llamadas = []

    async def ejecutar(slug, datos):
        llamadas.append(slug)
        return "{}"

    h.composio = SimpleNamespace(ejecutar=ejecutar)
    r = asyncio.run(h._composio_usar("ZOHO_INVENTORY_CREATE_PURCHASE_RECEIVE", {"qty": 2}))
    assert "TODAVIA NO SE HIZO" in r and not llamadas and h.pendiente["plazo"] == 95
    r = asyncio.run(h._composio_usar("ZOHO_INVENTORY_LIST_PURCHASE_ORDERS", {}))
    assert llamadas == ["ZOHO_INVENTORY_LIST_PURCHASE_ORDERS"]


def test_clave_equivocada_dice_cual_hace_falta():
    for mala, palabra in (("uak_abcdefghijk123", "usuario"),):
        with pytest.raises(cp.ErrorComposio) as e:
            cp.Composio(Cfg()).guardar_clave(mala)
        assert palabra in str(e.value) and "ak_" in str(e.value) and mala not in str(e.value)
    c = cp.Composio(Cfg())
    c.guardar_clave('"ak_abcdefghijk123"')  # con comillas pegadas: se limpian
    assert c.conf["api_key"] == "ak_abcdefghijk123"


def test_modo_connect_con_clave_personal(monkeypatch):
    vistas = []
    real = httpx.AsyncClient

    def transporte(req):
        cuerpo = json.loads(req.content or b"{}")
        vistas.append((cuerpo.get("method"), cuerpo.get("params") or {}, dict(req.headers)))
        if cuerpo.get("method") == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": cuerpo["id"], "result": {}},
                                  headers={"mcp-session-id": "S1"})
        if "id" not in cuerpo:
            return httpx.Response(202)
        nombre = (cuerpo.get("params") or {}).get("name")
        if cuerpo["method"] == "tools/list":
            res = {"tools": [{"name": "COMPOSIO_SEARCH_TOOLS"}]}
        elif nombre == "COMPOSIO_SEARCH_TOOLS":
            datos = {"successful": True, "data": {"results": [{"toolkits": ["google_maps"],
                     "primary_tool_slugs": ["GOOGLE_MAPS_GET_ROUTE", "GMAIL_SEND_EMAIL"]}],
                     "toolkit_connection_statuses": [{"toolkit": "google_maps", "has_active_connection": True,
                                                      "instant_account": {"allowed_tool_slugs": []},
                                                      "description": "Mapas"}],
                     "tool_schemas": {}, "session": {"id": "busq1"}}}
            res = {"content": [{"type": "text", "text": json.dumps(datos)}]}
        elif nombre == "COMPOSIO_MULTI_EXECUTE_TOOL":
            res = {"content": [{"type": "text", "text": json.dumps({"data": {"ok": 1}})}]}
        else:
            res = {"content": [{"type": "text", "text": "{}"}]}
        texto = "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": cuerpo["id"], "result": res}) + "\n\n"
        return httpx.Response(200, text=texto, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(cp.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(transporte), **k))
    c = cp.Composio(Cfg())
    c.guardar_clave("ck_personal_1234567")
    assert c.modo == "connect"
    assert asyncio.run(c.probar())["ok"]
    assert vistas[0][2]["x-consumer-api-key"] == "ck_personal_1234567"
    assert any(v[2].get("mcp-session-id") == "S1" for v in vistas[1:])
    d = asyncio.run(c.explorar("mapas"))
    assert d["apps"][0]["slug"] == "google_maps" and d["apps"][0]["sin_cuenta"]
    c.agregar("google_maps")
    txt = asyncio.run(c.buscar_herramientas("ruta al trabajo"))
    assert "GOOGLE_MAPS_GET_ROUTE" in txt and "GMAIL_SEND_EMAIL" not in txt  # solo tus apps
    assert json.loads(asyncio.run(c.ejecutar("GOOGLE_MAPS_GET_ROUTE", {}))) == {"ok": 1}
    assert vistas[-1][1]["arguments"]["session_id"] == "busq1"
    assert "no agregó" in asyncio.run(c.ejecutar("GMAIL_SEND_EMAIL", {}))
    assert asyncio.run(c.conectar("google_maps"))["url"] == ""  # no necesita cuenta

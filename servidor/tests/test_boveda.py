import asyncio
import json
import sqlite3

from cerebro import boveda as bv
from test_cerebro import PEDIDOS, entorno, recibir_hasta_fin  # noqa: F401


def _b(entorno):
    _, est, c, _ = entorno
    assert est.boveda is not None
    return est, est.boveda, c


def _h(cfg):
    return {"Authorization": f"Bearer {cfg['servidor']['token']}"}


def test_detecta_secretos():
    t = ("Banco Caribe cuenta: 004512345678\nTarjeta 4111 1111 1111 1111\nSSN 123-45-6789\n"
         "clave: Gato#2024\nA-Number: 123-456-789\nLista: leche, pan 2 libras")
    hallados = {t[a:b] for a, b, *_ in bv.detectar(t)}
    assert {"004512345678", "4111 1111 1111 1111", "123-45-6789", "Gato#2024", "123-456-789"} <= hallados
    assert not any("leche" in x or x.strip() == "2" for x in hallados)
    assert not bv.detectar("Llamar al 305 555 1234 manana")  # un telefono no es una tarjeta (Luhn)


def test_cifrado_en_la_base_y_marcadores(entorno):
    est, b, _ = _b(entorno)
    rid = b.guardar("004512345678", "cuenta Banco Caribe", "cuenta")
    assert b.guardar("004512345678", "otro titulo") == rid  # no se repite
    con = sqlite3.connect(est.mem.carpeta / "memoria.db")
    crudo = b"".join(bytes(f[0]) for f in con.execute("SELECT cifrado FROM boveda"))
    assert b"004512345678" not in crudo  # cifrado de verdad
    assert b.destapar(f"es {b.marcador(rid)}.") == "es 004512345678."
    assert b.tapar("Su cuenta 004512345678 esta activa") == f"Su cuenta {b.marcador(rid)} esta activa"
    d = bv.Destapador(b)
    m = b.marcador(rid)
    assert d("Tu cuenta es " + m[:2]) == "Tu cuenta es " and d(m[2:] + ".") == "004512345678." and d.final() == ""


def test_el_modelo_nunca_ve_el_valor(entorno):
    cfg, est, c, _ = entorno
    b = est.boveda
    b.guardar("004512345678", "cuenta de Banco Caribe", "cuenta")
    tok = cfg["servidor"]["token"]
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "¿Cuál es mi número de cuenta de Banco Caribe?"}))
        ev = recibir_hasta_fin(ws)
    vista = "".join(e["texto"] for e in ev if e["t"] == "delta")
    assert "004512345678" in vista and ev[-1]["texto"].endswith("004512345678.")  # tu lo ves
    assert not any("004512345678" in json.dumps(p) for p in PEDIDOS)  # ningun modelo lo vio
    guardado = json.dumps(est.mem.historial(5), ensure_ascii=False)
    assert "004512345678" not in guardado and "‹B" in guardado  # el historial guarda el marcador
    # lo que tu dices que es secreto tampoco llega al modelo
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "2", "texto": "la clave del wifi: Perro#7781 guardala"}))
        recibir_hasta_fin(ws)
    assert not any("Perro#7781" in json.dumps(p) for p in PEDIDOS)
    assert "Perro#7781" not in json.dumps(est.mem.historial(5), ensure_ascii=False)
    assert any(x["categoria"] == "contrasena" for x in b.lista())


def test_herramientas_destapan_solo_al_escribir_en_la_pagina(entorno):
    _, est, _, _ = entorno
    b, h = est.boveda, est.herramientas
    rid = b.guardar("123456789", "A-Number del usuario", "identidad")
    visto = {}

    class Nav:
        pendiente = None

        async def navegar(self, url, acciones=None, permitidos=None):
            visto["acciones"] = acciones
            return "EXTERNO Pagina: tu numero 123456789 no tiene caso"

        async def google_conectado(self):
            return True
    h.navegador = Nav()
    r = asyncio.run(h.ejecutar("navegar_web", {"acciones": [{"escribir": [1, b.marcador(rid)]}]}))
    assert visto["acciones"] == [{"escribir": [1, "123456789"]}]  # la pagina recibe el valor
    assert "123456789" not in r and b.marcador(rid) in r  # el modelo no


def test_importar_keep_solo_local_y_sin_inventos(entorno):
    from cerebro import importar_keep
    _, est, _, _ = entorno
    nota = "Banco Caribe\ncuenta: 004599991111\nabrir el lunes"

    async def notas(maximo=300):
        return [{"titulo": "Banco Caribe", "texto": nota}, {"titulo": "pan", "texto": "pan"}]

    class Nav:
        keep_notas = staticmethod(notas)
    est.navegador = Nav()
    r = asyncio.run(importar_keep.importar(est))
    assert r["estado"] == "listo" and r["nuevas"] == 2 and r["secretos"] == 1
    textos = [m["texto"] for m in est.mem.listar()]
    assert any("Banco Caribe" in t for t in textos)
    assert not any("Marte" in t for t in textos)  # lo que no esta en la nota no se guarda
    assert not any("004599991111" in t for t in textos)
    assert not any("004599991111" in json.dumps(p) for p in PEDIDOS)
    assert est.boveda.tiene(nota)
    assert asyncio.run(importar_keep.importar(est))["nuevas"] == 0  # la segunda vez no repite


def test_api_boveda(entorno):
    cfg, est, c, _ = entorno
    h = _h(cfg)
    assert c.post("/boveda", json={"valor": "X-99", "titulo": "codigo X-99"}, headers=h).status_code == 400
    rid = c.post("/boveda", json={"valor": "Pin4455", "titulo": "PIN del banco", "categoria": "contrasena"},
                 headers=h).json()["id"]
    lista = c.get("/boveda", headers=h).json()
    assert lista["disponible"] and "Pin4455" not in json.dumps(lista)
    assert c.get(f"/boveda/{rid}/valor", headers=h).json()["valor"] == "Pin4455"
    assert c.get(f"/boveda/{rid}/valor").status_code == 401
    assert c.put(f"/boveda/{rid}", json={"titulo": "PIN de la tarjeta"}, headers=h).json()["ok"]
    assert c.get(f"/boveda/{rid}/valor", headers=h).json()["valor"] == "Pin4455"
    assert c.delete(f"/boveda/{rid}", headers=h).json()["ok"]
    assert c.get(f"/boveda/{rid}/valor", headers=h).status_code == 404


def test_protege_lo_que_ya_estaba(entorno):
    _, est, _, _ = entorno
    rid = asyncio.run(est.mem.agregar("El A-Number del usuario es A-Number: 123-456-789", origen="usuario"))
    est.mem.guardar_intercambio("mi pasaporte: K1234567", "ok", "telefono", "local")
    # se guardaron antes de que existiera la boveda (simulado): se quitan los marcadores
    with est.mem._lock:
        est.mem.db.execute("UPDATE recuerdos SET texto=? WHERE id=?",
                           ("El A-Number del usuario es A-Number: 123-456-789", rid))
        est.mem.db.execute("UPDATE conversaciones SET pregunta='mi pasaporte: K1234567'")
    assert asyncio.run(est.boveda.proteger_existentes()) >= 2
    todo = json.dumps([m["texto"] for m in est.mem.listar()] + est.mem.historial(5), ensure_ascii=False)
    assert "123-456-789" not in todo and "K1234567" not in todo and "‹B" in todo
    assert est.boveda.destapar(todo).count("123-456-789") >= 1

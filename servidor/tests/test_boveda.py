import asyncio
import base64
import json
import sqlite3

from cerebro import boveda as bv
import pytest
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
    # el navegador recibe el marcador y pone el valor al escribirlo, si el sitio es de confianza (test_paginas_y_datos)
    assert visto["acciones"] == [{"escribir": [1, b.marcador(rid)]}] and h.navegador.revelar(b.marcador(rid)) == "123456789"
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
    # ordenadas por tipo, con los secretos tapados, y a mano para las preguntas
    notas = importar_keep.lista(est.mem)
    assert len(notas) == 2 and all(n["tipo"] in importar_keep.TIPOS for n in notas)
    assert not any("004599991111" in n["texto"] for n in notas)
    assert any(n["tipo"] == "acceso" or "Banco" in n["titulo"] for n in notas)
    assert "Banco Caribe" in importar_keep.para_el_modelo(est.mem, "que nota tengo del Banco Caribe para abrir")


def test_api_boveda(entorno):
    cfg, est, c, _ = entorno
    h = _h(cfg)
    assert c.post("/boveda", json={"valor": "X-99", "titulo": "codigo X-99"}, headers=h).status_code == 400
    rid = c.post("/boveda", json={"valor": "Pin4455", "titulo": "PIN del banco", "categoria": "contrasena"},
                 headers=h).json()["id"]
    lista = c.get("/boveda", headers=h).json()
    assert lista["disponible"] and "Pin4455" not in json.dumps(lista)
    assert c.get(f"/boveda/{rid}/valor", headers=h).status_code == 403  # sin huella no se ve
    assert c.post(f"/boveda/{rid}/valor", json={"reto": "x", "firma": "y"}, headers=h).status_code == 403
    assert _ver(c, h, est, rid) == "Pin4455"
    reto = c.post("/boveda/reto", headers=h).json()["reto"]
    firma = bv.prueba(est.boveda._clave, f"mostrar|{reto}")
    assert c.post(f"/boveda/{rid}/valor", json={"reto": reto, "firma": firma}, headers=h).status_code == 200
    assert c.post(f"/boveda/{rid}/valor", json={"reto": reto, "firma": firma}, headers=h).status_code == 403  # 1 vez
    assert c.put(f"/boveda/{rid}", json={"titulo": "PIN de la tarjeta"}, headers=h).json()["ok"]
    assert _ver(c, h, est, rid) == "Pin4455"
    assert c.delete(f"/boveda/{rid}", headers=h).json()["ok"]
    reto = c.post("/boveda/reto", headers=h).json()["reto"]
    assert c.post(f"/boveda/{rid}/valor", json={"reto": reto, "firma": bv.prueba(est.boveda._clave, f"mostrar|{reto}")},
                  headers=h).status_code == 404


def _ver(c, h, est, rid):
    """Lo que hace el celular: pide un reto, tu huella abre la llave y firma; la PC devuelve el valor."""
    reto = c.post("/boveda/reto", headers=h).json()["reto"]
    return c.post(f"/boveda/{rid}/valor", json={"reto": reto, "firma": bv.prueba(est.boveda._clave, f"mostrar|{reto}")},
                  headers=h).json()["valor"]


def test_contrasena_huella_y_pedido_de_la_web(entorno):
    cfg, est, c, _ = entorno
    h = _h(cfg)
    b = est.boveda
    rid = b.guardar("Secreto-991", "codigo del portón", "otro")
    assert c.post("/boveda/celular", json={"contrasena": "lo-que-sea-1"}, headers=h).status_code == 403  # sin contrasena
    assert c.post("/boveda/contrasena", json={"nueva": "corta"}, headers=h).status_code == 400
    assert c.post("/boveda/contrasena", json={"nueva": "mi contraseña larga 1"}, headers=h).json()["ok"]
    assert c.post("/boveda/contrasena", json={"nueva": "otra contraseña 22"}, headers=h).status_code == 403  # falta actual
    assert c.post("/boveda/celular", json={"contrasena": "mala mala mala"}, headers=h).status_code == 403
    llave = base64.b64decode(c.post("/boveda/celular", json={"contrasena": "mi contraseña larga 1", "nombre": "S23"},
                                    headers=h).json()["llave"])
    assert llave == b._clave and c.get("/boveda", headers=h).json()["celular"]["nombre"] == "S23"
    # la web pide ver el dato; el celular lo aprueba con la huella (firma con la llave)
    pid = c.post(f"/boveda/{rid}/pedir", headers=h).json()["pedido"]
    assert c.get(f"/boveda/pedido/{pid}", headers=h).json() == {"estado": "esperando"}
    p = c.get("/boveda/pedidos", headers=h).json()["pedidos"][0]
    assert c.post(f"/boveda/pedido/{pid}", json={"aprobar": True, "firma": "falsa"}, headers=h).status_code == 403
    assert c.post(f"/boveda/pedido/{pid}", json={"aprobar": True, "firma": bv.prueba(llave, f"aprobar|{p['reto']}")},
                  headers=h).json()["ok"]
    assert c.get(f"/boveda/pedido/{pid}", headers=h).json()["valor"] == "Secreto-991"
    assert c.get(f"/boveda/pedido/{pid}", headers=h).json()["estado"] == "vencido"  # se entrega una sola vez


def test_llave_en_la_base_bloqueo_y_desbloqueo(entorno, tmp_path):
    _, est, _, _ = entorno
    b = est.boveda
    rid = b.guardar("Clave-Vieja-77", "clave vieja", "contrasena")
    b.poner_contrasena("contraseña de prueba 1")
    assert not (est.cfg.carpeta / "boveda.clave").exists()  # un solo lugar: la base
    # la base llega a otra PC: Windows no abre su llave -> bloqueada
    with est.mem._lock:
        est.mem.db.execute("UPDATE boveda_llaves SET datos=? WHERE tipo='windows'", (b"otra-pc",))
    b.cargar()
    assert b.bloqueada and b.destapar(b.marcador(rid)) == b.marcador(rid)
    assert "‹oculto" in b.tapar_nuevos("clave: Nueva-123", "x")[0]  # nada en claro aunque este bloqueada
    assert not b.desbloquear(contrasena="mala")
    assert b.desbloquear(contrasena="contraseña de prueba 1") and b.valor(rid) == "Clave-Vieja-77"
    b.cargar()
    assert not b.bloqueada  # ya quedo protegida por "Windows" de esta PC


def test_migra_la_llave_del_archivo(tmp_path):
    import sqlite3 as _s
    import threading

    class M:
        _lock = threading.RLock()
        db = _s.connect(":memory:", check_same_thread=False)
    M.db.row_factory = _s.Row
    viejo = bv.Boveda(M, tmp_path, clave=b"k" * 32)
    rid = viejo.guardar("Dato-123", "dato")
    with M._lock:
        M.db.execute("DELETE FROM boveda_llaves")
    (tmp_path / "boveda.clave").write_bytes(base64.b64encode(b"k" * 32))
    nueva = bv.Boveda(M, tmp_path)
    assert nueva.valor(rid) == "Dato-123" and not (tmp_path / "boveda.clave").exists()


def test_copia_completa_cifrada_y_restaurar_en_otra_pc(entorno, tmp_path):
    from cerebro import copias
    cfg, est, c, _ = entorno
    h = _h(cfg)
    b = est.boveda
    rid = b.guardar("004512345678", "cuenta de Banco Caribe", "cuenta")
    asyncio.run(est.mem.agregar("El perro del usuario se llama Rex", origen="usuario"))
    (cfg.carpeta / "adjuntos").mkdir(exist_ok=True)
    (cfg.carpeta / "adjuntos" / "carta.txt").write_text("hola carta")
    cfg.datos.setdefault("discord", {})["token"] = "token-discord-secreto"
    cfg.datos["copias"] = {"google_drive": False}
    assert c.post("/copias/hacer", headers=h).status_code == 409  # sin contrasena no: no se podria recuperar
    b.poner_contrasena("contraseña de prueba 1")
    r = c.post("/copias/hacer", headers=h).json()
    archivo = cfg.carpeta / "respaldos" / "copias" / r["nombre"]
    crudo = archivo.read_bytes()
    for claro in (b"Rex", b"004512345678", b"hola carta", b"token-discord", b"SQLite format"):
        assert claro not in crudo  # todo cifrado
    lista = c.get("/copias", headers=h).json()["lista"]
    assert lista and lista[0]["nombre"] == r["nombre"]
    # archivo cortado o cambiado: no se abre
    roto = tmp_path / "roto.halo"
    roto.write_bytes(crudo[:-40])
    import pytest
    with pytest.raises(copias.ErrorCopia):
        asyncio.run(copias.restaurar(est, roto))
    # "otra PC": se pierde todo y la boveda tiene otra llave
    copia = tmp_path / "copia.halo"
    copia.write_bytes(crudo)
    with est.mem._lock:
        est.mem.db.execute("DELETE FROM recuerdos")
        est.mem.db.execute("DELETE FROM boveda")
        est.mem.db.execute("DELETE FROM boveda_llaves")
    (cfg.carpeta / "adjuntos" / "carta.txt").unlink()
    b.cargar(b"z" * 32)
    with pytest.raises(copias.ErrorCopia):
        asyncio.run(copias.restaurar(est, copia))  # sin contrasena ni huella no abre
    with pytest.raises(copias.ErrorCopia):
        asyncio.run(copias.restaurar(est, copia, contrasena="mala"))
    asyncio.run(copias.restaurar(est, copia, contrasena="contraseña de prueba 1"))
    assert any("Rex" in m["texto"] for m in est.mem.listar())
    assert (cfg.carpeta / "adjuntos" / "carta.txt").read_text() == "hola carta"
    assert b.valor(rid) == "004512345678" and not b.bloqueada
    # con la llave del celular (huella) tambien abre
    llave = b._clave
    b.cargar(b"y" * 32)
    asyncio.run(copias.restaurar(est, copia, llave=llave))
    assert b.valor(rid) == "004512345678"


def test_exportar_es_la_copia_cifrada(entorno):
    cfg, est, c, _ = entorno
    h = _h(cfg)
    cfg.datos["copias"] = {"google_drive": False}
    est.boveda.poner_contrasena("contraseña de prueba 1")
    r = c.get("/memoria/exportar", headers=h)
    assert r.status_code == 200 and r.content.startswith(b"HALOSTACK-COPIA")
    rep = c.post("/memoria/importar?modo=combinar", content=r.content,
                 headers={**h, "X-Clave-Boveda-B64": base64.b64encode("contraseña de prueba 1".encode()).decode()}).json()
    assert rep.get("restaurado")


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


@pytest.mark.parametrize("hecho", ["Listo, pulse «I ACCEPT». Ahora la pagina dice: Enter your A-Number",
                                   "Listo, escribí «A-Number» en ajeno.example. Ahora la página dice: Enter your A-Number"])
def test_con_el_si_termina_la_consulta_de_la_pagina(entorno, hecho):
    import time as _t
    cfg, est, c, _ = entorno
    h = est.herramientas

    async def pulsar():
        return hecho
    h.pendiente = {"resumen": "Pulso «I ACCEPT» en acis.eoir.justice.gov", "hacer": pulsar, "hasta": _t.time() + 900,
                   "seguir": "¿me pusieron en corte hoy?"}
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "sí"}))
        ev = recibir_hasta_fin(ws)
    assert ev[0]["texto"].startswith("Listo, sigo con la consulta")
    ultimo = PEDIDOS[-1]["messages"][-1]["content"]
    assert "me pusieron en corte hoy" in ultimo and "PAGINA ABIERTA" in ultimo and "Enter your A-Number" in ultimo
    assert ev[-1]["t"] == "fin" and ev[-1]["confirmar"] is None


def test_tapa_un_numero_escrito_de_otra_forma(entorno):
    _, est, _, _ = entorno
    b = est.boveda
    rid = b.guardar("123-456-789", "A-Number", "identidad")
    m = b.marcador(rid)
    for t in ("tu numero A 123 456 789 (Notice to Appear)", "A123456789", "A# 123456789", "123.456.789"):
        assert "456" not in b.tapar(t) and m in b.tapar(t), t
    assert b.tapar("factura 9123456789 0") == "factura 9123456789 0"  # dentro de otro numero no


def test_consulta_asistida_en_el_celular(entorno):
    cfg, est, c, _ = entorno
    h = _h(cfg)
    b = est.boveda
    b.guardar("123-456-789", "A-Number (de tu memoria)", "identidad")
    b.guardar("A# 987654321", "A# (de tu memoria)", "identidad")
    llave = b._clave
    assert c.get("/consultas", headers=h).json()["recetas"][0]["id"] == "acis"
    c.put("/consultas/ajustes", json={"sin_huella": False}, headers=h)
    assert c.post("/consultas/acis/datos", json={"reto": "x", "firma": "y"}, headers=h).status_code == 403  # sin huella
    reto = c.post("/boveda/reto", headers=h).json()["reto"]
    d = c.post("/consultas/acis/datos", json={"reto": reto, "firma": bv.prueba(llave, f"consulta|{reto}")},
               headers=h).json()
    assert d["valores"]["a_number"] is None and {x["valor"] for x in d["candidatos"]} == {"123456789", "987654321"}
    assert "return (async (V)" in d["llenar"] and d["url"].startswith("https://acis.eoir.justice.gov")
    rid = next(x["id"] for x in d["candidatos"] if x["valor"] == "123456789")
    c.put("/consultas/ajustes", json={"a_number_id": rid, "nacionalidad": "cuba"}, headers=h)
    reto = c.post("/boveda/reto", headers=h).json()["reto"]
    d = c.post("/consultas/acis/datos", json={"reto": reto, "firma": bv.prueba(llave, f"consulta|{reto}")},
               headers=h).json()
    assert d["valores"] == {"a_number": "123456789", "nacionalidad": "CUBA"} and d["candidatos"] == []


def test_si_la_pagina_pide_robot_ofrece_la_consulta_asistida(entorno):
    _, est, _, _ = entorno
    h = est.herramientas

    class Nav:
        pendiente = None
        siempre: set = set()

        async def navegar(self, url="", acciones=None, permitidos=None):
            return ("Pagina: Automated Case Information (https://acis.eoir.justice.gov/en/)\nAVISO: hay una "
                    "verificacion de no soy un robot (CAPTCHA).")
    h.navegador = Nav()
    h.asistida = []
    r = asyncio.run(h.ejecutar("navegar_web", {"acciones": [{"clic": 17}]}))
    assert h.asistida == ["acis"] and "celular" in r
    assert "acis.eoir.justice.gov" in est.cfg.datos["navegador"]["con_robot"]
    h.asistida = []
    h.navegador = None  # la segunda vez ni siquiera abre el navegador: va directo al celular
    r = asyncio.run(h._navegar_web("https://acis.eoir.justice.gov/en/"))
    assert h.asistida == ["acis"] and "automaticamente" in r


def test_consulta_automatica_y_su_pregunta(entorno):
    cfg, est, c, _ = entorno
    h = _h(cfg)
    est.boveda.guardar("123-456-789", "A-Number (de tu memoria)", "identidad")
    c.put("/consultas/ajustes", json={"nacionalidad": "CUBA"}, headers=h)
    d = c.post("/consultas/acis/datos", json={}, headers=h).json()  # lo autorizo: sin huella cada vez
    assert d["valores"] == {"a_number": "123456789", "nacionalidad": "CUBA"} and "No case found" in d["listo_si"]
    pagina = "Court Closures Today\nWelcome to ACIS\nCUBA (CU)\nNo case found for this A-Number.\nPrivacy Policy"
    p = c.post("/consultas/acis/pregunta", json={"texto": pagina}, headers=h).json()["pregunta"]
    assert p.startswith("Resultado de la consulta") and p.endswith("CUBA (CU)\nNo case found for this A-Number.")
    assert "no hay audiencia programada" in p and "Privacy" not in p


def test_consulta_oficial_corte_y_uscis(entorno):
    cfg, est, c, _ = entorno
    hh = _h(cfg)
    h = est.herramientas
    h.asistida, h.pregunta = [], "como van mis casos y si tengo corte"
    r = asyncio.run(h._consulta_oficial(["corte", "uscis"]))
    assert h.asistida == ["acis", "uscis"] and "siguiente mensaje" in r
    asyncio.run(est.mem.agregar("El I-485 del usuario tiene el recibo MSC1234567890 y la FOIA NRC1234567890",
                                origen="usuario"))
    asyncio.run(est.mem.agregar("El Notice to Appear del usuario tiene el numero DRS1234567890", origen="usuario"))
    d = c.post("/consultas/uscis/datos", json={}, headers=hh).json()
    assert [p["valores"]["recibo"] for p in d["pasos"]] == ["MSC1234567890"]  # la FOIA no sale en Case Status
    assert "I-485" in d["pasos"][0]["etiqueta"]
    p = c.post("/consultas/pregunta", json={"resultados": [
        {"id": "acis", "etiqueta": "Corte", "texto": "Welcome\nCUBA (CU)\nNo case found for this A-Number."},
        {"id": "uscis", "etiqueta": "I-485 MSC1234567890",
         "texto": "Case Status Online\nCase Was Transferred\nOn December 1, 2026, we transferred your case.\nX"}]},
        headers=hh).json()["pregunta"]
    assert p.startswith("Resultado de la consulta") and "No case found" in p and "Case Was Transferred" in p
    assert "sin mezclar tramites" in p and "Guia de USCIS" in p


def test_revision_automatica_diaria(entorno):
    import time as _t
    cfg, est, c, _ = entorno
    h = _h(cfg)
    assert c.get("/consultas/pendiente", headers=h).json()["recetas"] == []  # apagada: solo cuando el lo pide
    cfg.datos.setdefault("consultas", {})["vigilar"] = ["acis", "uscis"]
    assert c.get("/consultas/pendiente", headers=h).json()["recetas"] == ["acis", "uscis"]  # encendida: toca
    assert c.get("/consultas/pendiente", headers=h).json()["recetas"] == []  # ya se pidio: no se repite enseguida
    avisos = []

    async def avisar(texto, titulo=""):
        avisos.append(texto)
    est.proactivo.avisar = avisar
    preguntas = []

    async def responder(pregunta, *a, **k):
        preguntas.append(pregunta)
        yield {"t": "fin", "texto": "No tienes caso en la corte todavia."}
    est.asistente.responder = responder
    res = [{"id": "acis", "etiqueta": "Corte", "texto": "CUBA (CU)\nNo case found for this A-Number."}]
    r = c.post("/consultas/automatica", json={"resultados": res, "problemas": []}, headers=h).json()
    assert r == {"ok": True, "cambios": 1, "primera": True}
    for _ in range(50):
        if avisos:
            break
        c.get("/consultas", headers=h)  # deja correr la tarea de fondo
        _t.sleep(0.1)
    assert avisos == ["No tienes caso en la corte todavia."]  # la primera vez te resume el estado
    assert "es la primera" in preguntas[0] and "No case found" in preguntas[0]
    r = c.post("/consultas/automatica", json={"resultados": res, "problemas": []}, headers=h).json()
    assert r["cambios"] == 0  # igual que antes: no te molesta
    res2 = [{"id": "acis", "etiqueta": "Corte", "texto": "Next hearing date: January 5, 2027\nJudge X"}]
    assert c.post("/consultas/automatica", json={"resultados": res2, "problemas": []}, headers=h).json()["cambios"] == 1
    assert c.get("/consultas/pendiente", headers=h).json()["recetas"] == []  # ya se hizo hoy


def test_aprende_de_sus_errores(entorno):
    import time as _t
    from test_cerebro import PEDIDOS
    cfg, est, c, _ = entorno
    h = _h(cfg)
    a = est.asistente
    est.mem.guardar_intercambio("como va mi parole?", "Tu I-131 sigue en revision.", "telefono", "claude")

    async def nube(prompt, max_tokens=500, espera=90):
        assert "Tu I-131 sigue en revision" in prompt and "no es la I-131" in prompt
        return '{"problema": "Mezclo el parole con la I-131", "regla": "No asocies un tramite con un formulario si la fuente no lo dice."}'
    a._completar_nube = nube
    tok = cfg["servidor"]["token"]
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "eso no es la I-131, el parole es otra cosa"}))
        recibir_hasta_fin(ws)
    for _ in range(50):
        if est.lecciones.lista():
            break
        c.get("/lecciones", headers=h)
        _t.sleep(0.1)
    lec = c.get("/lecciones", headers=h).json()["lecciones"]
    assert len(lec) == 1 and "formulario" in lec[0]["regla"]
    assert est.lecciones.agregar("No asocies un tramite con un formulario si la fuente no lo dice!") is None  # igual
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "2", "texto": "que tramites tengo?"}))
        recibir_hasta_fin(ws)
    assert any("Lecciones de errores anteriores" in json.dumps(p, ensure_ascii=False) for p in PEDIDOS[-3:])
    rid = c.post("/lecciones", json={"regla": "Contesta primero lo que te pregunto y despues lo demas."},
                 headers=h).json()["id"]
    assert c.delete(f"/lecciones/{rid}", headers=h).json()["ok"]


def test_api_notas_keep(entorno):
    cfg, est, c, _ = entorno
    r = c.get("/keep/notas", headers=_h(cfg)).json()
    assert r["notas"] == [] and "contacto" in r["tipos"]


def test_keep_notas_de_accesos_no_van_a_ningun_modelo(entorno):
    from cerebro import importar_keep
    _, est, _, _ = entorno
    semilla = "Billetera X\nwords crane pilot amber river music lemon sugar tiger planet ocean candle frost"
    ssn = "Datos\nSSN: 123 45 6789\nbanco"

    async def notas(maximo=300):
        return [{"titulo": "Billetera X", "texto": semilla}, {"titulo": "Datos", "texto": ssn}]

    class Nav:
        keep_notas = staticmethod(notas)
    est.navegador = Nav()
    antes = len(PEDIDOS)
    r = asyncio.run(importar_keep.importar(est))
    assert r["estado"] == "listo"
    enviado = json.dumps(PEDIDOS[antes:])
    assert "crane pilot" not in enviado and "6789" not in enviado  # ni la frase ni el SSN salieron de la PC
    notas_ok = importar_keep.lista(est.mem)
    assert all(n["tipo"] == "acceso" and n["texto"] == "" for n in notas_ok)
    titulos = " ".join(x["titulo"] for x in est.boveda.lista())
    assert "crane" not in titulos and "6789" not in titulos  # el titulo de la boveda no revela nada
    assert any("SSN" in x["titulo"] for x in est.boveda.lista())  # el Seguro Social quedo guardado como tal


def test_ssn_sin_etiqueta_se_reconoce_por_lo_que_ya_se_sabe(entorno):
    from cerebro import importar_keep
    _, est, _, _ = entorno
    asyncio.run(est.mem.agregar("En el I-485 el usuario declaro un numero de Seguro Social terminado en 6789.",
                                "archivo"))
    est.boveda.guardar("Importante\n123456789\notro 555443333", "Nota de Keep: Importante", "nota", "keep")
    assert importar_keep.numeros_reconocidos(est) == ["Seguro Social (SSN)"]
    assert any("Seguro Social" in x["titulo"] for x in est.boveda.lista())
    assert importar_keep.numeros_reconocidos(est) == []  # no se repite
    assert importar_keep.titulo_seguro("Billetera uno dos tres", True) == "Accesos: Billetera"


def test_titulos_claros_y_marcadores_ajenos(entorno):
    _, est, _, _ = entorno
    b, m = est.boveda, est.mem
    t, ids = b.tapar_nuevos("A-Number: 111-222-333", "de tu memoria", "memoria")
    asyncio.run(m.agregar(f"El A-Number de la esposa Ana es {b.marcador(ids[0])}.", "usuario"))
    asyncio.run(m.agregar(f"La esposa del usuario tiene el A-Number {b.marcador(ids[0])} segun su parole.", "usuario"))
    assert b.titular() >= 1 and any(x["titulo"] == "A-Number (tu esposa)" for x in b.lista())
    # un modelo no puede usar un dato protegido que no esta en su fuente
    assert asyncio.run(m.agregar(f"El numero para ponchar es {b.marcador(ids[0])}.", "fuente",
                                 fuente="Numero para ponchar 1536")) is None
    # editar escribiendo el numero real: vuelve a quedar el marcador
    rid = asyncio.run(m.agregar("El usuario guarda su numero de prueba aqui para la cita.", "usuario"))
    asyncio.run(m.editar(rid, "El usuario guarda su numero 111-222-333 aqui para la cita."))
    assert "111-222-333" not in m.db.execute("SELECT texto FROM recuerdos WHERE id=?", (rid,)).fetchone()[0]


def test_ssn_de_los_documentos_a_la_boveda_y_con_su_nombre(entorno):
    import gzip
    _, est, _, _ = entorno
    a, b = est.asistente, est.boveda
    asyncio.run(est.mem.agregar("En el I-485 el usuario declaro un numero de Seguro Social terminado en 6789.",
                                "archivo"))
    a._guardar_en_biblioteca(["I-485.pdf"], "Part 1. U.S. Social Security Number: 123-45-6789. Firma del usuario.")
    t = gzip.decompress((a.cfg.carpeta / "biblioteca" / "I-485.txt.gz").read_bytes()).decode()
    assert "123-45-6789" not in t and "‹B" in t  # el SSN no queda en claro en tus documentos
    assert b.titular() >= 1 and any(x["titulo"] == "Seguro Social (SSN) (tú)" for x in b.lista())
    # lo que ya estaba guardado antes tambien se protege
    (a.cfg.carpeta / "biblioteca" / "viejo.txt.gz").write_bytes(gzip.compress(b"SSN: 487 65 4321 en un formulario"))
    assert a.proteger_biblioteca() == 1


def test_titulos_no_confunden_al_hijo_con_el_usuario(entorno):
    _, est, _, _ = entorno
    b, m = est.boveda, est.mem
    asyncio.run(m.agregar("El usuario se llama Pedro Luis Gomez Diaz y le dicen Pedro.", "usuario", fijo=True))
    asyncio.run(m.agregar("El hijo del usuario se llama Pedro Gomez Ruiz.", "usuario", fijo=True))
    _, ids = b.tapar_nuevos("pasaporte numero J123456", "de tu memoria", "memoria")
    asyncio.run(m.agregar(f"Pedro Luis Gomez Diaz tiene el pasaporte cubano numero {b.marcador(ids[0])}.", "usuario"))
    b.titular()
    assert any(x["titulo"] == "Pasaporte (tú)" for x in b.lista())


def test_ssn_mal_nombrado_se_corrige_y_etiqueta_mas_cercana(entorno):
    _, est, _, _ = entorno
    b, m = est.boveda, est.mem
    asyncio.run(m.agregar("En el I-485 el usuario declaro un numero de Seguro Social terminado en 6789.", "archivo"))
    i = b.guardar("123456789", "A-Number (tú)", "identidad", "documento")  # mal nombrado antes
    _, ids = b.tapar_nuevos("pasaporte numero J765432", "de tu memoria", "memoria")
    asyncio.run(m.agregar(f"En el formulario: A-Number pendiente, Pasaporte {b.marcador(ids[0])} del usuario.",
                          "archivo"))
    b.titular()
    t = {x["id"]: x["titulo"] for x in b.lista()}
    assert t[i] == "Seguro Social (SSN) (tú)" and t[ids[0]] == "Pasaporte (tú)"


def test_boveda_valida_formas_y_limpia_lo_que_no_es_secreto(entorno):
    cfg, est, c, _ = entorno
    b, m = est.boveda, est.mem
    assert not bv.detectar("A-Number: 000-000-000") and not bv.detectar("SSN: 000-00-0000")
    i = b.guardar("A000000000", "A-Number (de tus documentos)", "identidad", "documento")
    asyncio.run(m.agregar(f"El formulario en blanco decia A-Number {b.marcador(i)} en la casilla.", "archivo"))
    assert b.limpiar_invalidos() == 1
    assert "A000000000" in m.db.execute("SELECT texto FROM recuerdos WHERE texto LIKE '%formulario en blanco%'"
                                        ).fetchone()[0]
    j = b.guardar("MSC1234567890", "A-Number (tú)", "identidad", "documento")  # nombre que no cuadra con la forma
    r = {x["id"]: x for x in c.get("/interno/boveda/revision", headers=_h(cfg)).json()["datos"]}
    assert r[j]["cuadra"] is False and "MSC1234567890" not in json.dumps(r)


def test_boveda_reconoce_anumber_y_ssn_por_su_forma():
    t = "Formulario: A123456789 y tambien A-234-567-891. Numero 123-45-6789. Telefono 305-555-1234. Ref 666-12-3456."
    vals = {t[a:b] for a, b, *_ in bv.detectar(t)}
    assert {"A123456789", "A-234-567-891", "123-45-6789"} <= vals
    assert "305-555-1234" not in vals and "666-12-3456" not in vals  # telefono y SSN imposible
    assert bv.Boveda.forma_anumber("A 123 456 789") and not bv.Boveda.forma_anumber("123456789")
    assert bv.Boveda.forma_ssn("123-45-6789") and not bv.Boveda.forma_ssn("000-45-6789")


def test_boveda_dueno_por_cercania():
    fam = [({"carla"}, "tu esposa"), ({"hijo"}, "tu hijo")]
    textos = ["Datos de Carla: pasaporte ‹B7›. Mis datos: pasaporte ‹B8›, y el de mi hijo ‹B9›."]
    assert bv.Boveda._duenio("‹B7›", textos, fam) == "tu esposa"
    assert bv.Boveda._duenio("‹B9›", textos, fam) == "tu hijo"
    assert bv.Boveda._duenio("‹B8›", textos, fam) == "tú"
    assert bv.Boveda._duenio("‹B5›", ["Mi numero ‹B5›."], fam) == "tú"


def test_boveda_dueno_en_formularios_y_sin_pistas():
    fam = [({"carla"}, "tu esposa")]
    t = ["Totales PEDRO A RUIZ SOLER ‹B66› CARLA PEREZ ‹B87› PO BOX"]
    assert bv.Boveda._duenio("‹B87›", t, fam, {"pedro", "soler"}, 0) == "tu esposa"
    assert bv.Boveda._duenio("‹B66›", t, fam, {"pedro", "soler"}, 0) == "tú"
    assert bv.Boveda._duenio("‹B9›", ["SOLER,JOHN ‹B9› XXX"], fam, {"pedro", "soler"}, 0) == "sin confirmar"
    assert bv.Boveda._duenio("‹B5›", ["Lista: ‹B5› XXX"], fam, set(), 0) == "sin confirmar"
    assert bv.Boveda._duenio("‹B3›", ["Cárla Pérez tiene A-Number ‹B3›."], [({"cárla"}, "tu esposa")]) == "tu esposa"
    assert not bv.detectar("8 CFR sections 003.38.1003.39(d)") and not bv.Boveda.forma_ssn("123.45.6789")


def test_registros_sin_secretos():
    import logging
    from cerebro.__main__ import _FormatoSinSecretos
    r = logging.LogRecord("cerebro", 20, "", 0, "[habla] tu Seguro Social es 123-45-6789 y el A-Number A123456789", None, None)
    t = _FormatoSinSecretos("%(message)s").format(r)
    assert "6789" not in t and "A123456789" not in t and "‹dato›" in t


def test_boveda_titulo_largo_se_puede_abrir_y_la_copia_rota_se_reemplaza(entorno):
    _, est, _, _ = entorno
    b = est.boveda
    largo = "Nota de Keep: " + "palabra " * 30
    i = b.guardar("contenido de la nota 1", largo, "nota", "keep")
    assert b.valor(i) == "contenido de la nota 1" and not b.danados()
    with b.mem._lock:  # una copia vieja rota (cifrada con otro titulo)
        b.mem.db.execute("UPDATE boveda SET titulo='otro titulo' WHERE id=?", (i,))
    assert b.danados() == [i] and not b.tiene("contenido de la nota 1")
    j = b.guardar("contenido de la nota 1", "Nota de Keep: nueva", "nota", "keep")
    assert b.valor(j) == "contenido de la nota 1" and not b.danados()
    assert bv.detectar("Social de Pedro: 123 45 6789")


def test_boveda_apellido_compartido_no_decide(entorno, monkeypatch):
    _, est, _, _ = entorno
    b = est.boveda

    class G:
        def identidades(self):
            return {"usuario": {"tokens": ["pedro", "ruiz"]},
                    "familia": {"esposa": {"clave": "carla perez gomez"}, "hijo": {"clave": "pedro ruiz perez"}}}
    monkeypatch.setattr(b.mem, "grafo", G(), raising=False)
    fam = dict((e, p) for p, e in b._familia() if e in ("tu esposa", "tu hijo") and p - {"esposa", "hijo"})
    assert "perez" not in fam.get("tu esposa", set()) and "carla" in fam["tu esposa"]
    assert bv.Boveda._duenio("‹B3›", ["Carla Perez Gomez (A# ‹B3›)"], b._familia()) == "tu esposa"


def test_boveda_esposa_por_lo_que_dicen_los_recuerdos(entorno, monkeypatch):
    import asyncio
    _, est, _, _ = entorno
    b = est.boveda

    class G:
        def identidades(self):
            return {"usuario": {"tokens": ["pedro", "ruiz"]}, "familia": {"hijo": {"clave": "pedro ruiz perez"}}}
    monkeypatch.setattr(b.mem, "grafo", G(), raising=False)
    asyncio.run(b.mem.agregar("El usuario se casó con Carla Perez Gomez el 1 de marzo en Cuba.", "fuente"))
    assert bv.Boveda._duenio("‹B3›", ["Carla Perez Gomez (A# ‹B3›)"], b._familia()) == "tu esposa"


def test_keep_ssn_debajo_del_nombre(entorno):
    _, est, _, _ = entorno
    from cerebro import importar_keep
    b = est.boveda
    b.guardar("Pedro Ruiz\nSSN:123-45-6789\n\nCarla Gomez\nSSN:234-56-7890\n\nLuis Ruiz Gomez\n345678901\n",
              "Nota de Keep: M", "nota", "keep")
    b.guardar("123-45-6789", "Seguro Social (SSN) (tú)", "identidad", "keep")
    assert importar_keep.ssn_bajo_nombres(est)
    assert any(b.valor(x["id"]) == "345678901" for x in b.lista())


def test_keep_es_recorte():
    from cerebro.importar_keep import es_recorte
    assert es_recorte("M\nPedro Ruiz\nSSN …", "M\n\nPedro Ruiz\n\nSSN 123\n\nLuis\n\n345678901")
    assert not es_recorte("Otra nota", "M\nPedro")


def test_dato_dicho_en_el_chat_queda_con_nombre_y_dueno(entorno):
    import time as _t
    _, est, _, _ = entorno
    b, m = est.boveda, est.mem
    p, _ = b.tapar_nuevos("el ssn de mi hijo es 345-67-8901", "dicho en el chat", "chat")
    m.guardar_intercambio(p, "Listo, lo guardé.", "telefono", "prueba")
    for _ in range(50):
        if any(x["titulo"] == "Seguro Social (SSN) (tu hijo)" for x in b.lista()):
            break
        _t.sleep(0.1)
    assert any(x["titulo"] == "Seguro Social (SSN) (tu hijo)" for x in b.lista())


def test_nombre_compartido_con_el_hijo_no_lo_hace_tuyo(entorno, monkeypatch):
    _, est, _, _ = entorno
    b = est.boveda

    class G:
        def identidades(self):
            return {"usuario": {"tokens": ["pedro", "luis", "ruiz", "soler"]},
                    "familia": {"hijo": {"clave": "luis ruiz perez"}}}
    monkeypatch.setattr(b.mem, "grafo", G(), raising=False)
    fam = b._familia()
    yo = b._tus_palabras(fam)
    assert yo == {"pedro", "soler"}
    assert bv.Boveda._duenio("‹B9›", ["el ssn de mi hijo Luis Ruiz Perez es ‹B9›"], fam, yo) == "tu hijo"


def test_tu_nombre_completo_aunque_un_apellido_sea_de_tu_hermana():
    fam = [({"hijo"}, "tu hijo"), ({"gomez"}, "tu hermana")]
    t = ["Form X PEDRO A RUIZ SOLER ‹B87› CARLA"]
    assert bv.Boveda._duenio("‹B87›", t, fam, {"pedro"}, 0, {"pedro", "luis", "ruiz", "soler"}) == "tú"
    t2 = ["el ssn de mi hijo Luis Ruiz Perez es ‹B9›"]
    assert bv.Boveda._duenio("‹B9›", t2, fam, {"pedro"}, 0, {"pedro", "luis", "ruiz", "soler"}) == "tu hijo"


def test_boveda_hijo_del_usuario_es_del_hijo():
    # "hijo del usuario" nombra al hijo: la palabra "usuario" no lo hace tuyo por estar mas cerca del dato
    fam = [({"hijo"}, "tu hijo"), ({"esposa"}, "tu esposa")]
    t = ["El SSN de Pedro Ruiz Gil, hijo del usuario, es ‹B184› (dato dado por el usuario).",
         "el ssn de mi hijo Pedro Ruiz Gil es ‹B184›"]
    assert bv.Boveda._duenio("‹B184›", t, fam, {"juan"}, 2) == "tu hijo"
    assert bv.Boveda._duenio("‹B3›", ["La esposa del usuario tiene el A-Number ‹B3›."], fam) == "tu esposa"
    assert bv.Boveda._duenio("‹B4›", ["El usuario dio su A-Number ‹B4›."], fam) == "tú"


def test_mala_lectura_de_un_escaneo_usa_el_dato_bueno(entorno):
    _, est, _, _ = entorno
    b = est.boveda
    bueno = b.guardar("123456789", "A-Number (tú)", "identidad", "documento")
    assert b.guardar("A123856709", "A-Number (de tus documentos)", "identidad", "documento") == bueno  # 2 cifras mal
    # dos numeros seguidos (una familia tramitada junta) no son la misma cosa
    assert b.guardar("123456790", "A-Number (de tus documentos)", "identidad", "documento") != bueno
    assert b.guardar("987654321", "A-Number (de tus documentos)", "identidad", "documento") != bueno


def test_descartar_datos_mal_guardados(entorno):
    import gzip
    _, est, _, _ = entorno
    b, m = est.boveda, est.mem
    bueno = b.guardar("123456789", "A-Number (tú)", "identidad", "documento")
    malo = b.guardar("A555000111", "A-Number (sin confirmar)", "identidad", "documento")
    otro = b.guardar("A777000222", "A-Number (sin confirmar)", "identidad", "documento")
    r1 = asyncio.run(m.agregar(f"El escaneo dice File No {b.marcador(malo)} en la orden del 2021.", "archivo"))
    r2 = asyncio.run(m.agregar(f"El A-Number del usuario es {b.marcador(otro)} segun el formulario.", "archivo"))
    carpeta = b.carpeta / "biblioteca"
    carpeta.mkdir(exist_ok=True)
    (carpeta / "doc.txt.gz").write_bytes(gzip.compress(f"File No: {b.marcador(malo)} y {b.marcador(otro)}".encode()))
    h = b.descartar({malo: b.marcador(bueno), otro: "[número ilegible]"})
    assert set(h["descartados"]) == {malo, otro} and h["recuerdos_borrados"] == 1
    t1 = m.db.execute("SELECT texto FROM recuerdos WHERE id=?", (r1,)).fetchone()[0]
    assert b.marcador(bueno) in t1 and m.db.execute("SELECT 1 FROM recuerdos WHERE id=?", (r2,)).fetchone() is None
    doc = gzip.decompress((carpeta / "doc.txt.gz").read_bytes()).decode()
    assert doc == f"File No: {b.marcador(bueno)} y [número ilegible]" and "A777000222" not in doc


def test_titulo_a_number_necesita_su_etiqueta_y_no_de_otra_persona(entorno):
    _, est, _, _ = entorno
    b, m = est.boveda, est.mem
    i = b.guardar("A111222333", "Dato protegido (de tus documentos)", "identidad", "documento")
    asyncio.run(m.agregar(f"En la hoja del escaneo salen numeros sueltos {b.marcador(i)} 42 sin etiqueta.", "archivo"))
    j = b.guardar("A444555666", "Dato protegido (de tus documentos)", "identidad", "documento")
    asyncio.run(m.agregar(f"Coincidencias: PEREZ,RAMIRO {b.marcador(j)} XXX-XX-1234 GOMEZ,LUIS otra persona.",
                          "archivo"))
    k = b.guardar("A777888999", "Dato protegido (de tus documentos)", "identidad", "documento")
    asyncio.run(m.agregar(f"La orden dice A-Number {b.marcador(k)} del usuario.", "archivo"))
    b.titular()
    t = {x["id"]: x["titulo"] for x in b.lista()}
    assert not t[i].startswith("A-Number") and t[j] == "Número de otra persona (documento)"
    assert t[k].startswith("A-Number")


def test_una_fecha_no_es_un_numero_de_cuenta(entorno):
    _, est, _, _ = entorno
    b, m = est.boveda, est.mem
    assert not bv.detectar("806 W-2 or 1099 withholding 766 Credit to your account 03-17-2025 -$1,000.00")
    assert bv.detectar("Credit to your account 4417-2025-8812")  # un numero de verdad si
    i = b.guardar("04-15-2025", "account (de tus documentos)", "cuenta", "documento")  # guardado antes del arreglo
    r = asyncio.run(m.agregar(f"El estado de impuestos dice received date {b.marcador(i)} para la declaracion.",
                              "archivo"))
    assert b.limpiar_invalidos() == 1
    assert "04-15-2025" in m.db.execute("SELECT texto FROM recuerdos WHERE id=?", (r,)).fetchone()[0]


def test_duenio_solo_en_la_misma_oracion():
    fam = [({"esposa"}, "tu esposa")]
    t = "El fue con su esposa al banco el lunes. Datos: numero de cliente ‹B9›, sucursal 123."
    assert bv.Boveda._duenio("‹B9›", [t], fam) != "tu esposa"
    assert bv.Boveda._duenio("‹B9›", ["El numero de cliente de su esposa es ‹B9›."], fam) == "tu esposa"


def test_ssn_de_la_esposa_no_queda_como_tuyo(entorno):
    _, est, _, _ = entorno
    b, m = est.boveda, est.mem
    asyncio.run(m.agregar("La esposa del usuario se llama Marta Ruiz Pino y trabaja como maestra.", "usuario", fijo=True))
    asyncio.run(m.agregar("En la declaracion conjunta, el Schedule C de Marta (SSN terminado en 4321) muestra ingresos.",
                          "archivo"))
    asyncio.run(m.agregar("El SSN del usuario termina en 6789 segun sus transcripciones del IRS.", "archivo"))
    assert b._finales_ssn() == {"6789"}
    i = b.guardar("487654321", "identidad (de tus documentos)", "identidad", "documento")
    asyncio.run(m.agregar(f"El SSN de Marta Ruiz Pino, esposa del usuario, es {b.marcador(i)}.", "archivo"))
    b.titular()
    t = {x["id"]: x["titulo"] for x in b.lista()}
    assert t[i] != "Seguro Social (SSN) (tú)"
    assert all(not x["mismo_titulo"] for x in b.revision())


def test_un_marcador_nunca_se_guarda_como_clave_nueva(entorno):
    est, b, _ = _b(entorno)
    rid = b.guardar("Gato#2024", "clave del wifi", "contrasena")
    m = b.marcador(rid)
    assert not bv.detectar(f"Tu clave es {m}") and not bv.detectar(f"clave: {m}")
    assert b.guardar(m, "clave (de tu historial)", "contrasena") == rid  # se usa el dato al que apunta
    antes = len(b.lista())
    texto, ids = b.tapar_nuevos(f"Tu clave es {m}. pin: {m}", "de tu historial", "memoria")
    assert ids == [] and len(b.lista()) == antes and texto == f"Tu clave es {m}. pin: {m}"
    # los que ya estaban mal guardados se ven en la revision (sin mostrar ningun valor)
    with est.mem._lock:
        import os
        t = "clave (de tu historial)"
        nonce = os.urandom(12)
        cif = b._abierta().encrypt(nonce, m.encode("utf-8"), t.encode("utf-8"))
        malo = est.mem.db.execute("INSERT INTO boveda (titulo, categoria, nonce, cifrado, huella, origen, creado) "
                                  "VALUES (?,?,?,?,?,?,1)", (t, "contrasena", nonce, cif, "h-mala", "memoria")).lastrowid
    b._cache = None
    rep = {x["id"]: x for x in b.revisar_contenido()}
    assert rep[malo]["forma"] == "solo un marcador" and rep[malo]["apunta_a"] == rid
    assert "Gato" not in json.dumps(rep)  # nunca aparece un valor


def test_arreglar_marcadores_pasa_los_textos_al_dato_real(entorno):
    import os
    est, b, _ = _b(entorno)
    real = b.guardar("Perro#7788", "clave del router", "contrasena")
    with est.mem._lock:
        t = "clave (de tu historial)"
        nonce = os.urandom(12)
        cif = b._abierta().encrypt(nonce, b.marcador(real).encode("utf-8"), t.encode("utf-8"))
        malo = est.mem.db.execute("INSERT INTO boveda (titulo, categoria, nonce, cifrado, huella, origen, creado) "
                                  "VALUES (?,?,?,?,?,?,1)", (t, "contrasena", nonce, cif, "h-mala2", "memoria")).lastrowid
        est.mem.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen) VALUES (1,1,?, 'usuario')",
                           (f"La clave del router de Ramiro es {b.marcador(malo)}.",))
    b._cache = None
    assert b.arreglar_marcadores()["a_quitar"] == 1
    r = b.arreglar_marcadores(aplicar=True)
    assert r["hecho"]["descartados"] == [malo]
    txt = est.mem.db.execute("SELECT texto FROM recuerdos WHERE texto LIKE '%router de Ramiro%'").fetchone()[0]
    assert b.marcador(real) in txt and b.marcador(malo) not in txt
    assert not any(x["id"] == malo for x in b.lista())


def test_reglas_nuevas_de_deteccion():
    assert not bv.detectar("Transaction ID: 4815162342  Customer ID: 2239")
    assert not bv.detectar("Acme Sign Session Id: 0a1b2c3d4e")
    assert bv.detectar("Passport ID: X1234567")  # un documento tuyo si
    # 1 de cada 10 numeros largos pasa Luhn: sin forma ni nombre de tarjeta no es una tarjeta
    assert not bv.detectar("Miami, FL 33173 Date: 4000 0012 3456 788")
    assert bv.detectar("Tarjeta 4111 1111 1111 1111")
    assert bv.detectar("4111 1111 1111 1111")
    prosa = "pick your payment date and enjoy automatic reviews when your account stays current every single month"
    assert not bv.detectar(prosa)
    semilla = "abandon ability able about above absent absorb abstract absurd abuse access accident"
    assert bv.detectar(semilla)


def test_lo_que_no_era_secreto_vuelve_a_su_texto(entorno):
    import os
    est, b, _ = _b(entorno)
    with est.mem._lock:
        t = "clave (de tu historial)"
        nonce = os.urandom(12)
        cif = b._abierta().encrypt(nonce, "presentacion".encode("utf-8"), t.encode("utf-8"))
        rid = est.mem.db.execute("INSERT INTO boveda (titulo, categoria, nonce, cifrado, huella, origen, creado) "
                                 "VALUES (?,?,?,?,?,?,1)", (t, "contrasena", nonce, cif, "h-palabra", "memoria")).lastrowid
        est.mem.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen) VALUES (1,1,?, 'usuario')",
                           (f"El juzgado de Springfield acepto la {b.marcador(rid)} de Ramiro.",))
    b._cache = None
    falsos = [x["id"] for x in b.falsos_positivos()]
    assert rid in falsos
    real = b.guardar("Gato#2024", "clave del wifi", "contrasena")
    with est.mem._lock:
        est.mem.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen) VALUES (1,1,?, 'usuario')",
                           (f"La clave del wifi es {b.marcador(real)}.",))
    assert real not in [x["id"] for x in b.falsos_positivos()]  # un secreto de verdad no se toca
    assert b.devolver([rid, real])["devueltos"] == [rid]
    txt = est.mem.db.execute("SELECT texto FROM recuerdos WHERE texto LIKE '%Springfield acepto%'").fetchone()[0]
    assert "presentacion de Ramiro" in txt


def test_clave_como_importante_no_es_contrasena():
    assert not bv.detectar("Fechas clave del proyecto: entrega del informe el 12/10/2030")
    assert not bv.detectar("Puntos clave: renovacion antes de marzo")
    assert bv.detectar("La clave del wifi: Perro#7788")
    assert bv.detectar("clave: Gato#2024")


def test_tarjeta_con_el_banco_despues():
    assert bv.detectar("RAMIRO PEREZ 4111111 11111 1111 x.07/30 bancomoe.com")
    assert not bv.detectar("Miami 33173 Date: 4111111 11111 1111")  # sin nombre de tarjeta ni forma, no


def test_valores_que_no_son_el_dato():
    from cerebro.boveda import motivo_dudoso
    assert motivo_dudoso("CardNumber3", "identidad", "ID (de tus documentos)")
    assert motivo_dudoso("A-Number", "identidad", "A-Number (tú)")
    assert motivo_dudoso("N/A", "cuenta", "Número de cuenta")
    assert motivo_dudoso("aparec", "identidad", "Pasaporte (sin confirmar)")
    assert motivo_dudoso("4111111111111112", "tarjeta", "tarjeta")
    assert motivo_dudoso("12345678", "identidad", "Seguro Social (SSN) (tú)")
    assert motivo_dudoso("021000022", "cuenta", "Número de ruta del banco")
    for v, c, t in [("K123456", "identidad", "Pasaporte (tú)"), ("123-45-6789", "identidad", "Seguro Social (SSN)"),
                    ("A123456789", "identidad", "A-Number (tú)"), ("4111111111111111", "tarjeta", "tarjeta"),
                    ("021000021", "cuenta", "Número de ruta del banco"), ("XYZ1234567890", "identidad", "ID")]:
        assert motivo_dudoso(v, c, t) == "", v


def test_quitar_mal_leidos_no_borra_recuerdos(entorno):
    est, b, _ = _b(entorno)
    malo = b.guardar("CardNumber3", "ID (de tus documentos)", "identidad", origen="documento")
    bueno = b.guardar("K7654321", "Pasaporte (tú)", "identidad")
    with est.mem._lock:
        rid = est.mem.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen) VALUES (1,1,?, 'archivo')",
                                 (f"En el formulario figura el pasaporte {b.marcador(malo)}.",)).lastrowid
    assert [x["id"] for x in b.auditar()] == [malo]
    assert b.quitar_mal_leidos([malo, bueno]) == {"quitados": [malo]}  # el bueno no se toca
    texto = est.mem.db.execute("SELECT texto FROM recuerdos WHERE id=?", (rid,)).fetchone()[0]
    assert "mal leído" in texto and b.valor(bueno) == "K7654321"


def test_no_guarda_el_nombre_de_un_campo():
    t = "1.Alien Registration Number(A-Number) 2.Passport/ID CardNumber3 .Marital Status"
    assert not any(t[a:b] == "CardNumber3" for a, b, *_ in bv.detectar(t))


def test_devolver_la_palabra_al_texto(entorno):
    est, b, _ = _b(entorno)
    malo = b.guardar("Passport", "Pasaporte (sin confirmar)", "identidad", origen="documento")
    with est.mem._lock:
        rid = est.mem.db.execute("INSERT INTO recuerdos (creado, usado, texto, origen) VALUES (1,1,?, 'archivo')",
                                 (f"ESTE PASAPORTE {b.marcador(malo)} DE 32 PAGINAS",)).lastrowid
    assert b.quitar_mal_leidos([malo], devolver_texto=True) == {"quitados": [malo]}
    assert est.mem.db.execute("SELECT texto FROM recuerdos WHERE id=?", (rid,)).fetchone()[0] == \
        "ESTE PASAPORTE Passport DE 32 PAGINAS"

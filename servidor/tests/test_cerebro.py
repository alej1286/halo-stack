"""Pruebas del cerebro con un Ollama falso (streaming) y Whisper falso."""
import asyncio
import base64
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from cerebro import mantenimiento
from cerebro.config import Config
from cerebro.embeddings import Embeddings
from cerebro.acceso import ip_permitida
from cerebro.servidor import Estado, crear_app

PEDIDOS = []


class OllamaFalso(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        b = json.dumps({"models": [{"name": "qwen3.5:9b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":  # los datos de un modelo de la PC
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
            return
        PEDIDOS.append(cuerpo)
        ultimo = cuerpo["messages"][-1]["content"]
        llamadas = None
        if cuerpo.get("tools") and "Solana" in ultimo:
            llamadas = [{"function": {"name": "buscar_web", "arguments": {"consulta": "precio bitcoin hoy"}}}]
            texto = ""
        elif cuerpo["messages"][-1].get("role") == "tool":
            texto = "Según lo que encontré, " + ultimo.split("1. ", 1)[-1].split("\n")[0] + "."
        elif "Transcripcion de una llamada" in ultimo:
            texto = json.dumps({"resumen": "Hablaron de la hija del usuario y de su viaje a Orlando.",
                                "hechos": ["La hija del usuario se llama Sofia",
                                           "El usuario planea viajar a Orlando en enero"]})
        elif "Extrae las entidades" in ultimo:
            rec = ultimo.rsplit("Recuerdo:", 1)[1]
            if "Ana" in rec and "esposa" in rec:
                d = {"entidades": [["Usuario", "persona"], ["Ana", "persona"], ["estilista", "tema"]],
                     "relaciones": [["Ana", "esposa_de", "Usuario"], ["Ana", "trabaja como", "estilista"]]}
            elif "Pedro" in rec:
                d = {"entidades": [["Pedro", "persona"], ["Ana", "persona"], ["Tampa", "lugar"]],
                     "relaciones": [["Pedro", "hermano_de", "Ana"], ["Pedro", "vive_en", "Tampa"]]}
            elif "Max" in rec:
                d = {"entidades": [["Usuario", "persona"], ["Max", "mascota"]],
                     "relaciones": [["Usuario", "tiene_mascota", "Max"]]}
            else:
                d = {"entidades": [], "relaciones": []}
            texto = "Claro: " + json.dumps(d)
        elif "extrae SOLO" in ultimo.lower() or "Extrae SOLO" in ultimo:
            texto = '["El usuario tiene un perro llamado Max"]'
        elif "Resume en un parrafo" in ultimo:
            texto = "El usuario pregunto por el clima y su perro."
        elif "pidio un archivo" in ultimo:
            texto = "Aqui tienes:\n\n# Carta de prueba\n\nEstimado **Carlos**, le escribo por el envío.\n\n- Punto uno\n"
        elif "Arma el grafo de la vida del usuario" in ultimo:
            import re as _re
            rec = {}
            for i, t in _re.findall(r"\[(\d+)\] ([^\n]*)", ultimo.split("Recuerdos:", 1)[1]):
                if "Rex" in t:
                    rec[i] = {"entidades": [["Usuario", "persona"], ["Rex", "mascota"], ["rapido", "tema"]],
                              "relaciones": [["Usuario", "tiene_mascota", "Rex"]]}
                if "Lucia" in t:
                    rec[i] = {"entidades": [["Lucia Gomez", "persona"], ["Lucia", "persona"], ["Tampa", "lugar"]],
                              "relaciones": [["Lucia Gomez", "hermana_de", "Usuario"]]}
            texto = json.dumps({"recuerdos": rec})
        elif "Ordenalo:" in ultimo:
            import re as _re
            ids = {n: int(i) for i, n in _re.findall(r"\[(\d+)\] ([^(]+?) \(", ultimo)}
            texto = json.dumps({"unir": [[ids["Lucia Gomez"], [ids["Lucia"]]]] if "Lucia" in ids else [],
                                "borrar": [ids["rapido"]] if "rapido" in ids else []})
        elif "quedaron sueltas" in ultimo:
            import re as _re
            m = _re.search(r"\] Tampa \(lugar\): \(recuerdo (\d+)\)", ultimo)
            texto = json.dumps({"relaciones": [["Lucia Gomez", "vive_en", "Tampa", int(m.group(1))]] if m else []})
        elif "revisas su memoria buscando LAGUNAS" in ultimo:
            texto = json.dumps({"preguntas": ["¿Cuando es mi proxima audiencia?", "¿Cual es mi numero de licencia?"]})
        elif "Buscalo tu en sus correos" in ultimo:
            texto = "Tu proxima audiencia es el 3 de marzo." if "audiencia" in ultimo else "NO ENCONTRADO"
        elif "solo pueden tener un valor ACTUAL" in ultimo:
            import re as _re
            act, cor = {}, {}
            m = _re.search(r"Grupo (\d+): [^\n]*?\[(\d+)\] Calle Nueva", ultimo)
            if m:
                act[m.group(1)] = int(m.group(2))
            m = _re.search(r"Grupo (\d+): quien es hoy[^\n]*?\[(\d+)\] Laura", ultimo)
            if m:
                act[m.group(1)] = int(m.group(2))
                r = _re.search(r"\[(\d+)\] Rosa", ultimo)
                cor[m.group(1)] = {r.group(1): "paralegal_de"}
            texto = json.dumps({"actual": act, "corregir": cor})
        elif "Son datos reales que el asistente acaba de consultar" in ultimo:
            texto = json.dumps({"hechos": ["El 18/12/2026 Laura (paralegal) confirmo por correo la cita del 5 de enero"]
                                if "5 de enero" in ultimo else []})
        elif "Depuralos para que solo quede" in ultimo:
            import re as _re
            ids = [int(x) for x in _re.findall(r"\[(\d+)\][^\n]*repetido", ultimo)]
            texto = json.dumps({"borrar": ids})
        elif "Son documentos personales que el usuario le dio" in ultimo:
            hechos = []
            if "Hearing" in ultimo:
                hechos.append("Segun el FOIA, el usuario tuvo una audiencia el 5 de marzo")
            if "Record of Proceedings" in ultimo:
                hechos.append("El FOIA del usuario es el Record of Proceedings de su caso")
            if "Notice to Appear" in ultimo:
                hechos.append("El FOIA del usuario incluye su Notice to Appear")
            if "Factura 881" in ultimo:
                hechos.append("El usuario tiene la factura 881 de Acme Logistics por $120 que vence el 20 de diciembre")
            if "Contrato de renta" in ultimo:
                hechos.append("El usuario paga $1,800 al mes de renta segun su contrato")
            texto = json.dumps({"hechos": hechos})
        elif "Terminaste de leer completo un documento grande" in ultimo:
            texto = "Tu FOIA tiene 3 paginas: " + ("aparece la audiencia del 5 de marzo. " if "5 de marzo" in ultimo else "")
        elif "Paginas de los documentos que el usuario te dio antes" in ultimo:
            texto = "Segun tus documentos" + (": audiencia March 5 [FOIA.pdf]" if "[FOIA.pdf]" in ultimo and
                                              "Hearing March 5" in ultimo else "") + "."
        elif "habia adjuntado el archivo" in ultimo:
            texto = "Sigo con tu FOIA" + (": la audiencia es el March 5" if "Hearing March 5" in ultimo else "") + "."
        elif "lo estas leyendo COMPLETO de fondo" in ultimo:
            texto = "Lei el principio" + (" (pagina 1: Record of Proceedings)" if "Record of Proceedings" in ultimo else "") + \
                    ("; la pagina 3 tambien" if "Hearing" in ultimo else "") + ". El resto lo leo de fondo."
        elif "Primero di en una linea que es esta imagen" in ultimo:
            texto = "Recibo de Publix del 15/12/2026. Total $45.10."
        elif "Revisalos como lo haria su asistente personal" in ultimo:
            marcas = [m for m in ("Acme", "Publix", "Contrato de renta", "No se pudo leer") if m in ultimo]
            rel = ultimo.split("puede tener que ver con estos archivos:", 1)
            if len(rel) > 1 and "Acme" in rel[1].split("Revisalos")[0]:
                marcas.append("ya sabias de Acme")
            texto = "Revise tus archivos: " + ", ".join(marcas) + "."
        elif "te adjunto el archivo" in ultimo:
            texto = "Es una factura de Acme por $120 que vence el 20 de diciembre." if "Factura" in ultimo else "?"
        elif "Esta es una nota del usuario (de su Google Keep)" in ultimo:
            import re as _re
            m = _re.search(r"(‹B\d+›)", ultimo)
            texto = json.dumps({"datos": ["El usuario tiene una cuenta en Banco Caribe"] +
                                ([f"La cuenta del usuario en Banco Caribe es {m.group(1)}"] if m else []) +
                                ["El usuario tiene una cuenta en Banco Inventado de Marte"]})
        elif "Datos protegidos del usuario (boveda cifrada)" in ultimo and "cuenta" in ultimo.split("NOTA")[0][-300:]:
            import re as _re
            m = _re.search(r"- (‹B\d+›) = cuenta", ultimo)
            texto = f"Tu numero de cuenta es {m.group(1) if m else '?'}."
        elif cuerpo["messages"][-1].get("images"):
            texto = "<think>mirando</think>Veo una taza roja."
        else:
            texto = "<think>pensando...</think>Hola, ¿en qué te ayudo?"
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        if llamadas:
            self.wfile.write((json.dumps({"message": {"content": "", "tool_calls": llamadas}, "done": False})
                              + "\n").encode())
        for i in range(0, len(texto), 5):
            self.wfile.write((json.dumps({"message": {"content": texto[i:i + 5]}, "done": False}) + "\n").encode())
            self.wfile.flush()
        self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())


class WhisperFalso:
    def __init__(self):
        self.recibido = 0

    async def precargar(self):
        pass

    async def transcribir(self, pcm, **_):
        self.recibido = len(pcm)
        return "Mi perro se llama Max, ¿qué tal el clima?"


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), OllamaFalso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("HALO_STACK_DIR", str(tmp_path))
    cfg = Config()
    cfg["proveedores"]["local"]["url"] = f"http://127.0.0.1:{srv.server_port}"
    cfg["proveedores"]["rapido"]["url"] = f"http://127.0.0.1:{srv.server_port}"
    cfg["memoria"]["embeddings"] = "prueba:hash"
    cfg["memoria"]["minutos_de_contexto"] = 0
    whisper = WhisperFalso()
    est = Estado(cfg, Embeddings("prueba:hash"), whisper)

    async def sin_internet(consulta, **_):  # las pruebas no salen a internet
        return "No encontre resultados."

    est.herramientas._buscar_web = sin_internet
    app = crear_app(est, tareas_fondo=False)
    yield cfg, est, TestClient(app), whisper
    srv.shutdown()


def recibir_hasta_fin(ws):
    eventos = []
    while True:
        e = json.loads(ws.receive_text())
        if e["t"] in ("recibido", "pensando"):  # "sigo aqui" para la app: no es parte de la respuesta
            continue
        eventos.append(e)
        if e["t"] in ("fin", "error", "cancelado"):
            return eventos


def test_red_permitida():
    assert ip_permitida("100.64.0.10", "tailscale")
    assert ip_permitida("127.0.0.1", "tailscale")
    assert not ip_permitida("192.168.1.20", "tailscale")
    assert ip_permitida("192.168.1.20", "tailscale+lan")
    assert not ip_permitida("8.8.8.8", "tailscale+lan")


def test_token(entorno):
    cfg, est, c, _ = entorno
    assert c.get("/salud").status_code == 200
    assert c.get("/estado").status_code == 401
    assert c.get("/estado", headers={"Authorization": "Bearer malo"}).status_code == 401
    r = c.get("/estado", headers={"Authorization": f"Bearer {cfg['servidor']['token']}"})
    assert r.status_code == 200 and r.json()["principal"] == "auto"
    assert "api_key" not in json.dumps(r.json()["proveedores"]["openai"]).replace("api_key_final", "").replace(
        "tiene_api_key", "")


def test_pregunta_streaming_y_memoria(entorno):
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        hola = json.loads(ws.receive_text())
        assert hola["t"] == "hola" and hola["proveedores"]["rapido"]["listo"]
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "hola, mi perro se llama Max"}))
        ev = recibir_hasta_fin(ws)
        deltas = [e for e in ev if e["t"] == "delta"]
        assert len(deltas) > 1, "deberia llegar en varios trozos"
        assert ev[-1]["texto"] == "Hola, ¿en qué te ayudo?"  # sin <think>
        # comando de memoria
        ws.send_text(json.dumps({"t": "pregunta", "id": "2", "texto": "Recuerda que mi esposa se llama Ana"}))
        ev = recibir_hasta_fin(ws)
        assert ev[-1]["texto"].startswith("Anotado")
    # aprendizaje diferido (en calma): lo ejecutamos directo
    asyncio.run(est.asistente._aprender("hola, mi perro se llama Max", "Hola"))
    for _ in range(50):
        textos = [m["texto"] for m in est.mem.listar()]
        if any("Max" in t for t in textos):
            break
        time.sleep(0.05)
    textos = [m["texto"] for m in est.mem.listar()]
    assert any("Ana" in t for t in textos)
    # busqueda
    h = {"Authorization": f"Bearer {tok}"}
    r = c.get("/memorias", params={"q": "como se llama mi esposa"}, headers=h).json()
    assert r["memorias"] and "Ana" in r["memorias"][0]["texto"]
    # la memoria se usa en el contexto
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "3", "texto": "¿Cómo se llama mi esposa?"}))
        recibir_hasta_fin(ws)
    assert "Ana" in PEDIDOS[-1]["messages"][-1]["content"]  # recuerdos en el ultimo mensaje
    assert "Ana" not in PEDIDOS[-1]["messages"][0]["content"]  # sistema estable (cache)
    assert PEDIDOS[-1]["keep_alive"] == "15m" and PEDIDOS[-1]["think"] is False


def test_audio_y_foto(entorno):
    cfg, est, c, whisper = entorno
    buf = io.BytesIO()
    Image.new("RGB", (2000, 1500), (200, 10, 10)).save(buf, "JPEG")
    foto = base64.b64encode(buf.getvalue()).decode()
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "audio_inicio", "id": "a1", "origen": "halo", "foto": foto}))
        for _ in range(10):
            ws.send_bytes(b"\x00\x01" * 1600)
        ws.send_text(json.dumps({"t": "audio_fin", "id": "a1"}))
        ev = recibir_hasta_fin(ws)
    assert whisper.recibido == 32000
    assert ev[0]["t"] == "transcripcion"
    assert ev[-1]["texto"] == "Veo una taza roja."
    fotos = list(est.mem.fotos.glob("*.webp"))
    assert fotos and max(Image.open(fotos[0]).size) == 1024
    con_foto = [p for p in PEDIDOS if p["messages"][-1].get("images")]
    assert "lentes" in con_foto[-1]["messages"][0]["content"]  # estilo corto para Halo


def test_dedupe_y_olvidar(entorno):
    _, est, _, _ = entorno
    m = est.mem

    async def go():
        a = await m.agregar("Mi hijo se llama Lucas", origen="usuario")
        b = await m.agregar("Mi hijo se llama Lucas.", origen="auto")
        assert a and b is None
        borrados = await m.olvidar("hijo Lucas")
        assert borrados and not m.listar()

    asyncio.run(go())


def test_mantenimiento_compacta(entorno):
    cfg, est, c, _ = entorno
    m = est.mem
    viejo = time.time() - 90 * 86400
    for i in range(30):
        m.guardar_intercambio(f"pregunta {i} sobre mi perro", "respuesta", "telefono", "local")
    with m._lock:
        m.db.execute("UPDATE conversaciones SET ts=?", (viejo,))
    foto = io.BytesIO()
    Image.new("RGB", (1024, 768), (200, 30, 30)).save(foto, "WEBP")
    (m.fotos / "vieja.webp").write_bytes(foto.getvalue())
    import os
    os.utime(m.fotos / "vieja.webp", (viejo, viejo))
    rep = asyncio.run(mantenimiento.ejecutar(cfg, m, est.asistente))
    assert rep["dias_resumidos"] == 1 and rep["conversaciones_archivadas"] == 30
    diarios = m.listar(tipo="diario")
    assert diarios and "perro" in diarios[0]["texto"]
    assert list((cfg.carpeta / "respaldos").glob("memoria-*.db"))
    # nada se pierde: el texto completo queda en el archivo comprimido
    dia = m.dias_archivados()[0]["dia"]
    completas = m.archivo_dia(dia)
    assert len(completas) == 30 and completas[7]["pregunta"] == "pregunta 7 sobre mi perro"
    # la foto vieja se achica pero sigue ahi
    assert rep["fotos_reducidas"] == 1
    with Image.open(m.fotos / "vieja.webp") as img:
        assert max(img.size) == 512
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    e = c.get("/memoria/estadisticas", headers=h).json()
    assert e["conversaciones_archivadas"] == 30 and e["fotos"] == 1 and e["bytes"]["total"] > 0
    assert len(c.get(f"/memoria/archivo?dia={dia}", headers=h).json()["conversaciones"]) == 30


def test_recuerdos_sin_perder_detalle(entorno):
    cfg, est, c, _ = entorno
    m = est.mem
    a = asyncio.run(m.agregar("Mi hermano se llama Luis"))
    # mismo recuerdo, nada nuevo -> solo se refuerza
    m._similares = lambda q, k: [(a, 0.95)]
    assert asyncio.run(m.agregar("mi hermano se llama luis.")) is None
    # mismo recuerdo con mas detalle -> se queda la version completa
    assert asyncio.run(m.agregar("Mi hermano se llama Luis y vive en Tampa")) == a
    assert m.listar()[0]["texto"] == "Mi hermano se llama Luis y vive en Tampa"
    # parecido pero con otro detalle -> se guarda aparte
    b = asyncio.run(m.agregar("Mi hermano se llama Luis y trabaja en Orlando"))
    assert b and b != a and len(m.listar()) == 2


def test_grafo_exportar_importar(entorno, tmp_path):
    cfg, est, c, _ = entorno
    m = est.mem
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    for t in ["Mi perro se llama Max", "Max es un perro labrador", "Trabajo en Acme Logistics",
              "Mi jefe en Acme Logistics es Roberto", "Me gusta el cafe cubano"]:
        asyncio.run(m.agregar(t, origen="usuario"))
    m.guardar_intercambio("hola", "hola!", "telefono", "rapido")
    g = c.get("/memoria/grafo", headers=h).json()
    assert len(g["nodos"]) == 5 and g["grupos"]
    assert all(0 <= n["x"] <= 1 and 0 <= n["y"] <= 1 for n in g["nodos"])
    (m.fotos / "f1.webp").write_bytes(b"RIFFfoto")
    import gzip
    (cfg.carpeta / "biblioteca").mkdir(exist_ok=True)
    (cfg.carpeta / "biblioteca" / "FOIA.txt.gz").write_bytes(gzip.compress(b"# FOIA.pdf\n--- Pagina 1 ---\nHola"))
    assert c.get("/memoria/exportar", headers=h).status_code == 409  # sin contrasena de la boveda no se exporta
    cfg.datos["copias"] = {"google_drive": False}
    est.boveda.poner_contrasena("contraseña de prueba 1")
    r = c.get("/memoria/exportar", headers=h)
    assert r.status_code == 200 and r.content.startswith(b"HALOSTACK-COPIA")  # exportar = todo cifrado
    paquete = m.exportar(tmp_path / "viejo.zip").read_bytes()  # los .zip de antes se siguen importando
    import zipfile
    assert {"manifest.json", "memoria.db", "fotos/f1.webp", "biblioteca/FOIA.txt.gz"} <= set(
        zipfile.ZipFile(io.BytesIO(paquete)).namelist())  # base (con grafo y bitacora) + documentos + fotos
    (cfg.carpeta / "biblioteca" / "FOIA.txt.gz").unlink()
    # borrar todo y combinar desde el paquete
    for x in m.listar():
        m.borrar(x["id"])
    (m.fotos / "f1.webp").unlink()
    asyncio.run(m.agregar("Recuerdo nuevo que no estaba", origen="usuario"))
    rep = c.post("/memoria/importar?modo=combinar", content=paquete, headers=h).json()
    assert rep["recuerdos_nuevos"] == 5 and rep["fotos_nuevas"] == 1 and rep["recuerdos"] == 6, rep
    assert rep["documentos_nuevos"] == 1 and (cfg.carpeta / "biblioteca" / "FOIA.txt.gz").exists()
    assert m.buscar  # el indice sigue funcionando
    assert asyncio.run(m.buscar("perro Max"))[0]["texto"].startswith(("Mi perro", "Max"))
    # reemplazar: queda exactamente lo importado y se guarda copia de lo anterior
    rep = c.post("/memoria/importar?modo=reemplazar", content=paquete, headers=h).json()
    assert rep["recuerdos"] == 5 and rep["copia_anterior"].startswith("antes-de-importar"), rep
    assert asyncio.run(m.buscar("cafe cubano"))[0]["texto"] == "Me gusta el cafe cubano"
    # enlaces de un solo uso para el navegador del telefono (sin token en la URL)
    ruta = c.post("/memoria/enlace?accion=exportar", headers=h).json()["ruta"]
    assert c.get(ruta).status_code == 200 and c.get(ruta).status_code == 404  # solo una vez
    ruta = c.post("/memoria/enlace?accion=importar", headers=h).json()["ruta"]
    assert "Importar memoria" in c.get(ruta).text
    assert c.post(ruta + "?modo=combinar", content=paquete).json()["modo"] == "combinar"
    assert c.post(ruta + "?modo=combinar", content=paquete).status_code == 404
    assert c.get("/memoria/x/inventado").status_code == 404
    assert c.get("/memoria/estadisticas").status_code == 401  # lo demas sigue pidiendo token
    # archivos que no son memoria se rechazan
    assert c.post("/memoria/importar", content=b"no soy un zip", headers=h).status_code == 400


def test_config_api_keys(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    from cerebro import cuentas

    async def falso_mistral(url, clave):  # sin internet: Mistral "dice" de quien es la clave
        return {"correo": "auto@ejemplo.com", "detalle": "Mi organizacion"}
    monkeypatch.setattr(cuentas, "_mistral", falso_mistral)
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    r = c.put("/config/proveedor/groq", json={"api_key": "gsk_123456789abcd", "modelo": "llama-x"}, headers=h).json()
    assert r["proveedores"]["groq"]["listo"] and r["proveedores"]["groq"]["api_key_final"] == "abcd"
    assert Config(cfg.ruta)["proveedores"]["groq"]["api_key"] == "gsk_123456789abcd"  # persistido
    assert c.put("/config/principal", json={"nombre": "openai"}, headers=h).status_code == 400
    assert c.put("/config/principal", json={"nombre": "groq"}, headers=h).json()["principal"] == "groq"
    # cada perfil muestra de que cuenta es la clave (se averigua sola): se ve en Ajustes y en las barras
    r = c.put("/config/proveedor/mistral_gratis", json={"api_key": "clave-mistral-1234", "confirmo_gratis": True, "activado": True},
              headers=h).json()
    assert r["proveedores"]["mistral_gratis"]["listo"]
    # al guardar la clave se averigua sola de que cuenta es
    assert r["proveedores"]["mistral_gratis"]["cuenta_detectada"]["correo"] == "auto@ejemplo.com"
    fila = next(m for m in c.get("/uso-modelos", headers=h).json()["modelos"] if m["id"] == "mistral_gratis")
    assert fila["correo_cuenta"] == "auto@ejemplo.com" and fila["cuenta_detalle"] == "Mi organizacion"
    assert "api_key" not in str(r["proveedores"]["mistral_gratis"].get("cuenta_detectada"))


def test_migracion_config(tmp_path, monkeypatch):
    monkeypatch.setenv("HALO_STACK_DIR", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        '[servidor]\ntoken = "abc"\n[modelo]\nprincipal = "local"\n'
        '[proveedores.local]\ntipo = "ollama"\nurl = "http://127.0.0.1:11434"\nmodelo = "qwen3.5:9b"\ncontexto = 8192\n')
    cfg = Config()
    assert cfg["modelo"]["principal"] == "auto"  # v7: automatico
    assert cfg["proveedores"]["local"]["contexto"] == 4096
    assert cfg["proveedores"]["rapido"]["modelo"] == "qwen3.5:4b"
    assert Config()["version"] == 13
    assert cfg["memoria"]["embeddings"] == "fastembed:intfloat/multilingual-e5-large"
    assert cfg["voz"]["whisper"] == "large-v3-turbo" and cfg["voz"]["dispositivo"] == "auto"


def test_app_sin_token(entorno):
    cfg, est, c, _ = entorno
    assert c.get("/app/version").json() == {"version": 0, "disponible": False}
    (cfg.carpeta / "app").mkdir()
    (cfg.carpeta / "app" / "HaloStack.apk").write_bytes(b"PK123")
    (cfg.carpeta / "app" / "version.txt").write_text("3")
    assert c.get("/app/version").json() == {"version": 3, "disponible": True}
    assert c.get("/app/HaloStack.apk").content == b"PK123"
    assert "Descargar" in c.get("/app").text


_CLAUDE_FALSO = """#!{python}
# Claude Code de mentira: anota sus argumentos y contesta en stream-json
import json, os, sys
carpeta = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(carpeta, "llamadas"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_VIEJO") and "--tools" in sys.argv:
    sys.stderr.write("error: unknown option '--tools'\\n")
    sys.exit(1)
sys.stdin.readline()
for t in ("Canberra ", "es la ", "capital."):
    print(json.dumps({{"type": "stream_event", "event": {{"type": "content_block_delta",
                     "delta": {{"type": "text_delta", "text": t}}}}}}), flush=True)
print(json.dumps({{"type": "result", "result": "Canberra es la capital.", "is_error": False}}), flush=True)
"""


@pytest.fixture
def claude_falso(tmp_path, monkeypatch):
    """Carpeta con un ejecutable `claude` falso al principio del PATH (no depende de nada fuera de la prueba)."""
    import os
    import sys
    carpeta = tmp_path / "fakebin"
    carpeta.mkdir()
    exe = carpeta / "claude"
    exe.write_text(_CLAUDE_FALSO.format(python=sys.executable))
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{carpeta}{os.pathsep}{os.environ['PATH']}")
    return carpeta


def test_claude_code_streaming(entorno, claude_falso, monkeypatch):
    cfg, est, c, _ = entorno
    import os
    from cerebro import proveedores

    def sin_caliente():
        """El Claude Code que otra prueba dejo arrancado (con otros ajustes) no debe contestar aqui."""
        for cal in proveedores._CALIENTES.values():
            if cal._proc is not None and cal._proc.returncode is None:
                with __import__("contextlib").suppress(Exception):
                    os.kill(cal._proc.pid, 9)
            cal._proc, cal._firma, cal._lock, cal._bucle = None, None, None, None
    sin_caliente()
    proveedores.caliente._sin_extras = False
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.z.ai/api/anthropic")
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    assert c.post("/probar/claude_pro", headers=h).status_code == 400  # sin sesion Pro todavia
    from cerebro.proveedores import carpeta_claude_pro, entorno_claude_pro
    open(os.path.join(carpeta_claude_pro(), ".credentials.json"), "w").write("{}")
    env = entorno_claude_pro()
    assert "ANTHROPIC_BASE_URL" not in env and env["CLAUDE_CONFIG_DIR"].endswith("claude-pro")
    (claude_falso / "llamadas").write_text("")
    r = c.post("/probar/claude_pro", headers=h).json()
    assert r["ok"] and r["respuesta"] == "Canberra es la capital.", r
    r = c.post("/probar/claude_pro", headers=h).json()  # usa el proceso que quedo esperando
    assert r["ok"] and r["respuesta"] == "Canberra es la capital.", r
    llamadas = [json.loads(x) for x in open(claude_falso / "llamadas")]
    assert all("--system-prompt" in a and "--tools" in a and "haiku" in a for a in llamadas), llamadas
    # Claude Code viejo que no conoce --tools: reintenta sin ese ajuste
    monkeypatch.setenv("FAKE_VIEJO", "1")
    import time as _t
    _t.sleep(2)  # que termine de arrancar el que se prepara de fondo
    sin_caliente()  # el que quedo esperando se arranco antes de FAKE_VIEJO
    proveedores.caliente._sin_extras = False
    r = c.post("/probar/claude_pro", headers=h).json()
    assert r["ok"] and r["respuesta"] == "Canberra es la capital.", r
    assert proveedores.caliente._sin_extras
    r = c.post("/probar/rapido", headers=h).json()
    assert r["ok"], r


def test_memoria_hibrida_grafo(entorno):
    cfg, est, c, _ = entorno
    m = est.mem
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    textos = ["La esposa del usuario se llama Ana y es estilista",
              "El hermano de Ana se llama Pedro y vive en Tampa",
              "El usuario tiene un perro llamado Max",
              "Al usuario le gusta el cafe cubano por la manana"]
    for t in textos:
        asyncio.run(m.agregar(t, origen="usuario"))
    assert m.grafo.estadisticas()["por_enlazar"] == 4
    for rid, texto in m.grafo.pendientes(10):
        asyncio.run(m.grafo.enlazar(rid, texto, est.asistente.completar))
    e = m.grafo.estadisticas()
    assert e["por_enlazar"] == 0 and e["entidades"] >= 6 and e["relaciones"] == 5, e
    # pregunta de dos saltos: nadie nombra a Pedro ni a Tampa
    recs, hechos = asyncio.run(m.buscar_hibrido("¿Dónde vive el hermano de mi esposa?"))
    assert "Pedro vive en Tampa" in hechos and "Ana esposa de Tú" in hechos, hechos
    assert any("Pedro" in r["texto"] for r in recs)
    # nombrar una entidad la encuentra por el grafo aunque las palabras no coincidan
    recs, hechos = asyncio.run(m.buscar_hibrido("que sabes de Max"))
    assert "Tú tiene mascota Max" in hechos and recs[0]["texto"] == textos[2]
    # el contexto del modelo recibe las relaciones
    PEDIDOS.clear()
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "¿y Pedro dónde vive?"}))
        recibir_hasta_fin(ws)
    assert "Pedro vive en Tampa" in PEDIDOS[-1]["messages"][-1]["content"]
    # mapas para la app
    k = c.get("/memoria/conocimiento", headers=h).json()
    nombres = {x["nombre"] for x in k["entidades"]}
    assert {"Tú", "Ana", "Pedro", "Tampa", "Max"} <= nombres and len(k["relaciones"]) == 5
    pedro = next(x for x in k["entidades"] if x["nombre"] == "Pedro")
    d = c.get(f"/memoria/entidad/{pedro['id']}", headers=h).json()
    assert {(r["de"], r["tipo"], r["a"]) for r in d["relaciones"]} == {("Pedro", "hermano_de", "Ana"),
                                                                        ("Pedro", "vive_en", "Tampa")}
    v = c.get("/memoria/vectores?q=perro Max", headers=h).json()
    assert len(v["puntos"]) == 4 and v["consulta"]["cercanos"][0]["i"] == 2
    assert all(0 <= p["x"] <= 1 for p in v["puntos"])
    # borrar un recuerdo se lleva sus relaciones; editar lo vuelve a enlazar
    m.borrar(recs[0]["id"])
    assert m.grafo.estadisticas()["relaciones"] == 4
    otro = next(x for x in m.listar() if "Pedro" in x["texto"])
    asyncio.run(m.editar(otro["id"], "El hermano de Ana se llama Pedro y vive en Orlando"))
    assert m.grafo.estadisticas()["por_enlazar"] == 1 and m.grafo.estadisticas()["relaciones"] == 2
    assert m.grafo.limpiar_huerfanas() >= 1  # Max y Tampa quedaron sueltos


def test_llamada_y_memorias_al_colgar(entorno):
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    desde = time.time()
    PEDIDOS.clear()
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        for i, t in enumerate(["hola, ¿cómo estás?", "mi hija se llama Sofía", "y en enero me voy a Orlando"]):
            ws.send_text(json.dumps({"t": "pregunta", "id": str(i), "texto": t, "origen": "llamada"}))
            assert recibir_hasta_fin(ws)[-1]["t"] == "fin"
    sistema = PEDIDOS[-1]["messages"][0]["content"]
    assert "llamada de voz" in sistema and "espanol latino" in sistema
    # en llamada tambien se aprende mientras conversas (en las pausas largas), no solo al colgar
    assert any("Sofía" in p for p, _ in est.asistente._pendientes)
    PEDIDOS.clear()
    r = c.post("/llamada/fin", json={"desde": desde}, headers=h).json()
    assert r["turnos"] == 3 and r["recuerdos_nuevos"] == 3 and "Orlando" in r["resumen"], r
    assert PEDIDOS[-1].get("format") == "json"
    textos = [x["texto"] for x in est.mem.listar()]
    assert "La hija del usuario se llama Sofia" in textos
    assert any(t.startswith("Llamada del") and "Orlando" in t for t in textos)
    # colgar dos veces no duplica
    r2 = c.post("/llamada/fin", json={"desde": desde}, headers=h).json()
    assert r2 == r and len(est.mem.listar()) == 3
    # sin turnos no inventa nada; datos malos -> 400
    assert c.post("/llamada/fin", json={"desde": time.time() + 999}, headers=h).json()["turnos"] == 0
    assert c.post("/llamada/fin", json={}, headers=h).status_code == 400


def test_voz_respaldo_y_alucinaciones(monkeypatch):
    import ctranslate2
    import faster_whisper
    import numpy as np
    from cerebro import voz

    class Seg:
        def __init__(self, t, ns=0.1, lp=-0.2):
            self.text, self.no_speech_prob, self.avg_logprob = t, ns, lp

    usados = []

    class Falso:
        def __init__(self, nombre, device, compute_type, cpu_threads):
            usados.append((nombre, device))
            if device == "cuda":
                raise RuntimeError("cublas64_12.dll no encontrada")
            self.kw = {}

        def transcribe(self, audio, **kw):
            self.kw = kw
            return iter([Seg(" Hola Halo,"), Seg(" mi esposa se llama Ana."), Seg(" eh", ns=0.9, lp=-1.5),
                         Seg(" Subtítulos realizados por la comunidad de Amara.org")]), None

    monkeypatch.setattr(faster_whisper, "WhisperModel", Falso)
    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 1)
    w = voz.Whisper({"whisper": "large-v3-turbo", "dispositivo": "auto", "idioma": "es"},
                    nombres=lambda: ["Ana", "Tú"])
    pcm = (np.sin(np.arange(16000) * 0.05) * 8000).astype(np.int16).tobytes()
    assert asyncio.run(w.transcribir(pcm)) == "Hola Halo, mi esposa se llama Ana."
    assert usados == [("large-v3-turbo", "cuda"), ("small", "cpu")] and "CPU" in w.descripcion
    assert "Ana" in w._m.kw["initial_prompt"] and "Tú" not in w._m.kw["initial_prompt"]
    assert asyncio.run(w.transcribir(bytes(32000))) == ""  # silencio: ni se le pregunta a Whisper


def test_herramientas_buscar_web_en_la_respuesta(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    vistos = []

    async def falso_ejecutar(nombre, args):
        vistos.append((nombre, args))
        return "Resultados de internet:\n1. Bitcoin cotiza a 97.000 dolares\n   resumen\n   https://x.com"

    monkeypatch.setattr(est.herramientas, "ejecutar", falso_ejecutar)

    def preguntar(texto):
        PEDIDOS.clear()
        with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
            ws.receive_text()
            ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": texto, "proveedor": "rapido"}))
            return recibir_hasta_fin(ws)

    # informacion actual: se busca antes de responder y los datos van en el contexto
    ev = preguntar("¿a cuánto está el bitcoin hoy?")
    assert vistos == [("buscar_web", {"consulta": "¿a cuánto está el bitcoin hoy?"})]
    assert ev[0]["t"] == "herramienta" and "Déjame buscarlo" not in ev[-1]["texto"]  # sin relleno en el chat
    assert "97.000" in PEDIDOS[0]["messages"][-1]["content"]
    assert "No puedo confirmar esto" in PEDIDOS[0]["messages"][0]["content"]  # reglas de verdad siempre
    # otras preguntas: el modelo decide si usa la herramienta
    vistos.clear()
    est.cfg["modelo"]["buscar_siempre"] = False  # el modelo decide solo
    ev = preguntar("¿qué opinas de la criptomoneda Solana?")
    assert vistos == [("buscar_web", {"consulta": "precio bitcoin hoy"})]
    assert any(e["t"] == "herramienta" and e["nombre"] == "buscar_web" for e in ev)
    fin = ev[-1]["texto"]
    assert "97.000" in fin and "Déjame buscarlo" not in fin, fin
    assert "buscar_web" in [t["function"]["name"] for t in PEDIDOS[0]["tools"]]
    assert "Tienes herramientas" in PEDIDOS[0]["messages"][0]["content"]
    assert PEDIDOS[-1]["messages"][-1]["role"] == "tool"
    # sin Google conectado no se ofrecen las herramientas de Gmail/Calendar/Drive
    assert not any(t["function"]["name"].startswith("gmail") for t in PEDIDOS[0]["tools"])


def test_herramientas_reglas_de_seguridad(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    h = est.herramientas
    llamadas = []

    class Resp:
        def __init__(self, d):
            self._d = d

        def json(self):
            return self._d

    async def api(metodo, url, **kw):
        llamadas.append((metodo, url, kw.get("json")))
        return Resp({})

    monkeypatch.setattr(est.google, "api", api)
    monkeypatch.setattr(type(est.google), "conectada", property(lambda self: True))
    nombres = [e["function"]["name"] for e in h.esquemas()]
    assert "gmail_borrador" in nombres and "gmail_enviar" in nombres
    # enviar un correo solo queda pendiente: nada sale hasta un "si" del usuario
    r = asyncio.run(h.ejecutar("gmail_enviar", {"para": "a@b.com", "asunto": "Hola", "cuerpo": "Prueba"}))
    assert r.startswith("TODAVIA NO SE HIZO") and llamadas == []
    assert asyncio.run(h.confirmar("no")) == "Listo, no lo hago." and llamadas == []
    asyncio.run(h.ejecutar("gmail_enviar", {"para": "a@b.com", "asunto": "Hola", "cuerpo": "Prueba"}))
    assert asyncio.run(h.confirmar("Sí, envíalo")) == "Listo, correo enviado a a@b.com."
    assert llamadas[-1][1].endswith("/messages/send") and "raw" in llamadas[-1][2]
    llamadas.clear()
    # crear un evento sin confirmacion no hace nada, aunque el modelo diga que ya le dijeron que si
    for extra in ({}, {"confirmado": True}):
        r = asyncio.run(h.ejecutar("calendario_crear", {"titulo": "Dentista", "inicio": "2027-01-05T10:00", **extra}))
        assert r.startswith("TODAVIA NO SE HIZO") and llamadas == []
    r = asyncio.run(h.confirmar("sí"))
    assert r.startswith("Evento creado") and llamadas[-1][0] == "POST" and llamadas[-1][2]["summary"] == "Dentista"
    r = asyncio.run(h.ejecutar("gmail_borrador", {"para": "a@b.com", "asunto": "Hola", "cuerpo": "Prueba"}))
    assert "no enviado" in r and llamadas[-1][1].endswith("/drafts")
    # paginas de la red local no se abren
    assert asyncio.run(h.ejecutar("leer_pagina", {"url": "http://127.0.0.1:8765/estado"})) == "Esa direccion no se puede abrir."
    assert asyncio.run(h.ejecutar("enviar_correo", {})).endswith("no esta disponible.")


def test_google_solo_desde_la_pc(entorno):
    cfg, est, c, _ = entorno
    assert "Paso 1" in c.get("/google").text
    assert c.post("/google/cliente", json={"x": 1}).status_code == 400
    assert c.post("/google/cliente", json={"installed": {"client_id": "abc.apps.googleusercontent.com",
                                                         "client_secret": "s3"}}).json()["ok"]
    r = c.get("/google/conectar", follow_redirects=False)
    assert r.status_code in (302, 307) and "accounts.google.com" in r.headers["location"]
    assert "code_challenge" in r.headers["location"] and "gmail.modify" in r.headers["location"]
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    e = c.get("/google/estado", headers=h).json()
    assert e["conectada"] is False and e["client_id"] == "abc.apps.googleusercontent.com"
    assert "client_secret" not in str(e)

    # El telefono manda el codigo de su cuenta de Google; el canje usa redirect_uri vacio
    enviados = []

    class Resp:
        status_code = 200

        def json(self):
            return {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}

    async def post_falso(url, data):
        enviados.append(data)
        return Resp()

    est.google._http.post = post_falso
    assert c.post("/google/codigo", json={"codigo": "4/abc"}).status_code == 401  # sin token no
    r = c.post("/google/codigo", json={"codigo": "4/abc", "correo": "yo@gmail.com"}, headers=h)
    assert r.status_code == 200 and r.json()["conectada"] and r.json()["correo"] == "yo@gmail.com"
    assert enviados[0]["redirect_uri"] == "" and enviados[0]["code"] == "4/abc"


def test_voz_de_la_pc_frase_por_frase(entorno):
    from cerebro.habla import Frases
    f = Frases()
    partes = []
    for trozo in ["Hola Carlos, ", "claro que sí, mañana tienes la reunión con Roberto a las diez", ". ¿Algo ",
                  "más? **Listo**"]:
        partes += f.agregar(trozo)
    partes += f.resto()
    assert partes[0] == "Hola Carlos, claro que sí,"
    # despues de la primera, las frases cortas se juntan (la entonacion no se reinicia en cada punto)
    assert partes[1:] == ["mañana tienes la reunión con Roberto a las diez. ¿Algo más? Listo"]
    assert Frases().agregar("Ronda los 47.") == []  # "47.300" puede llegar partido: no se corta

    cfg, est, c, _ = entorno

    class HablaFalsa:
        disponible = True

        async def precargar(self):
            pass

        async def sintetizar(self, texto):
            return b"\x01\x00" * len(texto)

        async def flujo(self, texto):
            yield await self.sintetizar(texto)

    est.habla = HablaFalsa()
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        assert json.loads(ws.receive_text())["voz_pc"] is True
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "hola", "voz": True}))
        eventos = []
        while True:
            e = json.loads(ws.receive_text())
            eventos.append(e)
            if e["t"] == "audio_fin":
                break
    audios = [e for e in eventos if e["t"] == "audio"]
    assert audios and audios[0]["n"] == 0 and audios[0]["tasa"] == 24000
    assert eventos[-1]["n"] == len(audios)
    assert [e["t"] for e in eventos].index("fin") < len(eventos) - 1  # el texto llega antes que el final del audio


def test_voz_gemini_en_streaming_y_respaldo(tmp_path, monkeypatch):
    """La voz de Gemini llega en trozos (streaming SSE) y suena antes de terminar; si Google falla o se acaba la
    cuota gratis (429), esa frase sale con la voz de Microsoft y Gemini descansa un rato."""
    import asyncio
    import base64
    import httpx
    from cerebro import habla as hm

    monkeypatch.delenv("HALO_HABLA_FALSA", raising=False)
    pcm = (b"\x10\x00" * 72000)  # 3 s de audio
    pedidos = []

    def responder(req: httpx.Request):
        pedidos.append(json.loads(req.content))
        assert req.headers["x-goog-api-key"] == "clave-de-prueba" and "streamGenerateContent" in str(req.url)
        if len(pedidos) > 1:
            return httpx.Response(429, text="quota")
        trozos = [pcm[i:i + 16000] for i in range(0, len(pcm), 16000)]
        cuerpo = "".join("data: " + json.dumps({"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "audio/L16", "data": base64.b64encode(t).decode()}}]}}]}) + "\n\n"
            for t in trozos)
        return httpx.Response(200, text=cuerpo, headers={"content-type": "text/event-stream"})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(responder), **kw))
    h = hm.Habla({"voz_pc": True, "kokoro_voz": "gemini:VozCubana"}, tmp_path)
    h.clave_gemini = lambda: "clave-de-prueba"
    assert h.disponible and h.gemini and h.voz == "gemini:VozCubana"

    async def microsoft(texto):
        return b"\x02\x00" * 100
    monkeypatch.setattr(h, "_microsoft", microsoft)

    async def todo(texto):
        return [t async for t in h.flujo(texto)]
    trozos = asyncio.run(todo("Tu cita en Walgreens Pharmacy es el lunes."))
    assert len(trozos) >= 3 and b"".join(trozos) == pcm            # en trozos, sin perder audio
    p = pedidos[0]["contents"][0]["parts"][0]
    assert p["text"].startswith("Tu cita") and "ingles" in p["speechMetadata"]["style"]
    assert pedidos[0]["generationConfig"]["speechConfig"]["voiceConfig"]["voice"] == "VozCubana"
    # cuota agotada: la frase sale con Microsoft y Gemini queda en pausa (no se insiste en cada frase)
    assert asyncio.run(todo("Otra frase.")) == [b"\x02\x00" * 100]
    assert not h.gemini and h.voz == "es-CU-BelkysNeural"
    assert asyncio.run(todo("Y otra.")) == [b"\x02\x00" * 100] and len(pedidos) == 2


def test_voz_local_en_streaming_con_respaldo(tmp_path, monkeypatch):
    """La voz local (servicio aparte en 127.0.0.1) llega en trozos con token; elige ingles o espanol por frase;
    si el servicio falla, esa frase sale con el respaldo (Gemini mexicana) y luego se reintenta."""
    import asyncio
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from cerebro import habla as hm

    monkeypatch.delenv("HALO_HABLA_FALSA", raising=False)
    pedidos, estado = [], {"falla": False}

    class Falso(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def do_GET(self):
            ok = self.headers.get("X-Token") == token
            self.send_response(200 if ok else 403)
            self.end_headers()
            self.wfile.write(json.dumps({"listo": True, "voces": ["mexicana-cercana"]}).encode())

        def do_POST(self):
            d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            pedidos.append((self.headers.get("X-Token"), d))
            if estado["falla"]:
                self.send_response(500)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            for _ in range(3):
                self.wfile.write(b"\x05\x00" * 4801)  # trozos impares en bytes al juntarse: se corrigen

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Falso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    (tmp_path / "voz-local").mkdir()
    (tmp_path / "voz-local" / "referencia-mexicana-cercana.wav").write_bytes(b"RIFF")
    h = hm.Habla({"voz_pc": True, "kokoro_voz": "local:mexicana-cercana"}, tmp_path)
    token = h.local._token()
    h.local.PUERTO = srv.server_address[1]
    h.clave_gemini = lambda: ""  # sin Gemini en esta prueba: el respaldo final es Microsoft
    assert h.disponible and h.voz == "es-CU-BelkysNeural"  # mientras carga, habla el respaldo

    async def microsoft(texto):
        return b"\x02\x00" * 10
    monkeypatch.setattr(h, "_microsoft", microsoft)

    async def todo(texto):
        return [t async for t in h.flujo(texto)]
    asyncio.run(h.local._arrancar())
    assert h.local.listo and h.voz == "local:mexicana-cercana"
    trozos = asyncio.run(todo("Sure, I can check your email from Home Depot."))
    assert sum(map(len, trozos)) == 3 * 9602 and all(len(t) % 2 == 0 for t in trozos)
    tok, d = pedidos[-1]
    assert tok == token and d["voz"] == "mexicana-cercana" and d["idioma"] == "English"
    asyncio.run(todo("Tu cita es el lunes en Walgreens Pharmacy."))
    assert pedidos[-1][1]["idioma"] == "Spanish"
    estado["falla"] = True
    assert asyncio.run(todo("Otra frase.")) == [b"\x02\x00" * 10]   # respaldo
    assert not h.local.listo                                           # se revisa de nuevo luego
    srv.shutdown()


def test_llamada_no_busca_por_todo_ni_repite_la_espera(tmp_path):
    """En una llamada solo se busca antes si pide algo actual; nunca por preguntas sobre la propia charla; y la
    frase de espera rota y no se repite seguido."""
    from cerebro.asistente import Asistente
    from cerebro.charla.textos import ESPERAS_LLAMADA
    a = Asistente.__new__(Asistente)
    a.cfg = {"modelo": {"buscar_siempre": True}}
    assert not a._verificar_en_internet("¿A qué distancia está la Luna de la Tierra?", "llamada")
    assert a._verificar_en_internet("¿Cuál es el precio del dólar hoy?", "llamada")
    assert not a._verificar_en_internet("¿Qué fue lo que pregunté anteriormente?", "llamada")
    assert not a._verificar_en_internet("¿Qué fue lo que te pregunté anteriormente?", "chat")
    primera = a._espera_llamada()
    assert primera in ESPERAS_LLAMADA and a._espera_llamada() == ""   # no otra enseguida
    a._espera_ts -= 60
    assert a._espera_llamada() not in ("", primera)                     # luego otra distinta


def test_frases_fijas_se_guardan_por_voz(tmp_path, monkeypatch):
    import asyncio
    from cerebro import habla as hm
    monkeypatch.delenv("HALO_HABLA_FALSA", raising=False)
    h = hm.Habla({"voz_pc": True, "kokoro_voz": "es-CU-BelkysNeural"}, tmp_path)
    veces = []

    async def microsoft(texto):
        veces.append(texto)
        return b"\x03\x00" * 50
    monkeypatch.setattr(h, "_microsoft", microsoft)

    async def todo(texto):
        return b"".join([t async for t in h.flujo(texto)])
    assert asyncio.run(todo("Hola, te escucho.")) == asyncio.run(todo("Hola, te escucho."))
    assert veces == ["Hola, te escucho."]               # la segunda vez ya estaba hecha
    asyncio.run(todo("Otra cosa distinta."))
    asyncio.run(todo("Otra cosa distinta."))
    assert veces.count("Otra cosa distinta.") == 2      # lo normal no se guarda


def test_moe_espera_mas_si_se_apaga_seguido():
    from cerebro.local_moe import _espera_volver
    assert [_espera_volver(n) // 60 for n in (1, 2, 3, 9)] == [10, 360, 1440, 1440]


def _opus_de_prueba(segundos: float = 1.5) -> bytes:
    """Una nota de voz de verdad (ogg/opus, como las de WhatsApp) con un tono."""
    import io
    import math
    import av
    import numpy as np
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as cont:
        st = cont.add_stream("libopus", rate=48000)
        st.codec_context.layout = "mono"
        n = int(48000 * segundos)
        tono = (0.2 * np.sin(2 * math.pi * 440 * np.arange(n) / 48000) * 32767).astype("int16")
        for i in range(0, n, 960):
            f = av.AudioFrame.from_ndarray(tono[None, i:i + 960], format="s16", layout="mono")
            f.sample_rate = 48000
            for pk in st.encode(f):
                cont.mux(pk)
        for pk in st.encode(None):
            cont.mux(pk)
    return buf.getvalue()


def test_nota_de_voz_personal_llega_escrita_con_boton(entorno):
    """El telefono manda la nota de voz de un chat personal (archivo que WhatsApp ya guardo): la PC la escribe y
    manda el aviso (sync "aviso") con el texto y la ruta para el boton Escuchar. Los grupos no."""
    import base64
    cfg, est, c, whisper = entorno
    nota = base64.b64encode(_opus_de_prueba()).decode()
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.send_json({"t": "notificacion", "app": "whatsapp", "chat": "Grupo X", "de": "Ana", "grupo": True,
                      "texto": "🎤 Mensaje de voz (0:02)", "nota_voz": nota, "nota_ruta": "/x/g.opus"})
        ws.send_json({"t": "notificacion", "app": "whatsapp", "chat": "Laura", "de": "Laura", "grupo": False,
                      "texto": "🎤 Mensaje de voz (0:02)", "nota_voz": nota, "nota_ruta": "/x/PTT-1.opus"})
        for _ in range(30):
            d = ws.receive_json()
            if d.get("t") == "sync" and d.get("que") == "aviso":
                break
    assert d["titulo"].startswith("🎤 Laura") and "Max" in d["texto"] and d["audio"] == "/x/PTT-1.opus"
    assert whisper.recibido > 30000                         # se decodifico el opus (1.5 s a 16 kHz)
    sophia = [m for m in est.telefono.mensajes if m["chat"] == "Laura"][-1]
    assert "nota de voz" in sophia["texto"] and "Max" in sophia["texto"]   # Halo te la puede contar
    grupo = [m for m in est.telefono.mensajes if m["chat"] == "Grupo X"][-1]
    assert grupo["grupo"] and "nota de voz (" not in grupo["texto"]      # los grupos no se escriben


def test_reloj_solo_acepta_direcciones_de_la_casa():
    import pytest as _pt
    from cerebro.reloj import direccion
    assert direccion(" 192.168.1.50:37891 ") == "192.168.1.50:37891"
    assert direccion("10.0.0.7:5555") == "10.0.0.7:5555"
    for malo in ("8.8.8.8:5555", "192.168.1.50", "hola:123", "192.168.1.50:99999", ""):
        with _pt.raises(ValueError):
            direccion(malo)


def test_reloj_instalar_sin_apk_avisa(tmp_path):
    import asyncio
    from cerebro import reloj
    r = asyncio.run(reloj.instalar(tmp_path, "192.168.1.5:4000", "123456", "192.168.1.5:5555"))
    assert not r["ok"] and "app del reloj" in r["detalle"]


def test_version_app_distingue_telefono_y_reloj(tmp_path, monkeypatch):
    """Con la app del reloj en la misma version, el telefono baja SU apk y la del reloj queda aparte."""
    import asyncio
    import httpx
    from cerebro import version_app

    rel = {"tag_name": "app-60", "assets": [
        {"name": "HaloReloj-60.apk", "browser_download_url": "https://x/reloj.apk"},
        {"name": "HaloStack-60.apk", "browser_download_url": "https://x/tel.apk"}]}

    def responder(req):
        u = str(req.url)
        if "releases/latest" in u:
            return httpx.Response(200, json=rel)
        return httpx.Response(200, content=(b"T" if "tel" in u else b"R") * 1_200_000)

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(responder), **kw))

    class Cfg(dict):
        carpeta = tmp_path
    cfg = Cfg(servidor={})
    assert asyncio.run(version_app.revisar(cfg)) == 60
    assert (tmp_path / "app" / "HaloStack.apk").read_bytes()[:1] == b"T"
    assert (tmp_path / "app" / "HaloReloj.apk").read_bytes()[:1] == b"R"


def test_idioma_por_frase():
    from cerebro.habla import idioma_frase
    assert idioma_frase("Sure, I can check your email and tell you the time.") == "English"
    assert idioma_frase("Busca Home Depot en Bird Road.") == "Spanish"
    assert idioma_frase("¿Qué hora es?") == "Spanish"
    assert idioma_frase("OK.") == "Spanish"


def test_whisper_elige_ingles_solo_si_esta_seguro():
    from cerebro.voz import Whisper

    class M:
        def __init__(self, probs):
            self.probs = probs

        def detect_language(self, audio):
            return max(self.probs, key=lambda x: x[1])[0], 0, self.probs

    assert Whisper._espanol_o_ingles(M([("en", 0.9), ("es", 0.08)]), None) == "en"
    assert Whisper._espanol_o_ingles(M([("en", 0.5), ("es", 0.45)]), None) == "es"   # dudoso: espanol
    assert Whisper._espanol_o_ingles(M([("pt", 0.6), ("es", 0.3)]), None) == "es"   # nunca portugues
    assert Whisper._espanol_o_ingles(None, None) == "es"


def test_voz_en_proceso_aparte(tmp_path, monkeypatch):
    # Kokoro en su propio proceso (Windows): arranca, sintetiza y se recupera si el proceso muere
    from cerebro.habla import Habla
    monkeypatch.setenv("HALO_HABLA_FALSA", "1")
    (tmp_path / "kokoro").mkdir()
    for n in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        (tmp_path / "kokoro" / n).write_bytes(b"x")
    h = Habla({"voz_pc": True, "habla_proceso": True}, tmp_path)
    asyncio.run(h.precargar())
    assert h.usar_proceso and "proceso aparte" in h.dispositivo
    assert len(asyncio.run(h.sintetizar("Hola"))) == 800
    h._proc.kill()
    h._proc.wait()
    assert len(asyncio.run(h.sintetizar("Otra vez"))) == 1600 and h.usar_proceso
    h.cerrar()


def test_google_importa_cliente_de_descargas(tmp_path, monkeypatch):
    from cerebro.google_cuenta import CuentaGoogle
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()
    otro = tmp_path / "Downloads" / "client_secret_999-zzz.apps.googleusercontent.com.json"
    otro.write_text('{"installed": {"client_id": "999-zzz.apps.googleusercontent.com", "client_secret": "x", '
                    '"project_id": "otro-proyecto"}}')
    g = CuentaGoogle(tmp_path / "halo")
    assert g.estado()["client_id"] is None and otro.exists()  # otro proyecto: no se toca
    f = tmp_path / "Downloads" / "client_secret_123-abc.apps.googleusercontent.com.json"
    f.write_text('{"web": {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "s", '
                 '"project_id": "halo-stack-517802"}}')
    assert g.estado()["client_id"] == "123-abc.apps.googleusercontent.com"
    assert not f.exists() and otro.exists() and (tmp_path / "halo" / "google" / "cliente.json").exists()

    # descarga de Chrome a medio guardar (.tmp)
    g2 = CuentaGoogle(tmp_path / "halo2")
    t = tmp_path / "Downloads" / "a8f5.tmp"
    t.write_text('{"web": {"client_id": "777-x.apps.googleusercontent.com", "client_secret": "s", '
                 '"project_id": "halo-stack-517802"}}')
    assert g2.estado()["client_id"] == "777-x.apps.googleusercontent.com" and t.exists()



class OpenAIFalso(BaseHTTPRequestHandler):
    """Gemini (API compatible con OpenAI): pide una herramienta en partes y luego responde; o da 429."""
    pedidos: list = []
    cuota_agotada = False

    def log_message(self, *a):
        pass

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        OpenAIFalso.pedidos.append(cuerpo)
        if OpenAIFalso.cuota_agotada:
            b = b'{"error": {"code": 429, "message": "Resource exhausted"}}'
            self.send_response(429)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        ultimo = cuerpo["messages"][-1]
        if ultimo["role"] == "tool":
            trozos = [{"content": "Segun la web, "}, {"content": "Solana sube."}]
        else:  # pide buscar_web, con el nombre y los argumentos partidos en varios mensajes
            trozos = [{"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "buscar_", "arguments": ""}}]},
                      {"tool_calls": [{"index": 0, "function": {"name": "web", "arguments": '{"consulta": '}}]},
                      {"tool_calls": [{"index": 0, "function": {"arguments": '"Solana hoy"}'}}]}]
        for d in trozos:
            self.wfile.write(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def test_gemini_con_herramientas_y_respaldo_local(entorno):
    cfg, est, c, _ = entorno
    srv = ThreadingHTTPServer(("127.0.0.1", 0), OpenAIFalso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    g = cfg["proveedores"]["gemini"]
    assert g["modelo"] == "gemini-4-hydrogen" and g["usa_herramientas"]
    assert cfg["proveedores"]["groq"]["modelo"] == "openai/gpt-oss-120b"
    g["url"] = f"http://127.0.0.1:{srv.server_port}"
    est.cfg["modelo"]["buscar_siempre"] = False

    # al poner la API key de Gemini pasa a ser el principal (antes era el local)
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    r = c.put("/config/proveedor/gemini", json={"api_key": "AIza-prueba-123456"}, headers=h).json()
    assert r["principal"] == "auto" and r["proveedores"]["gemini_pro"]["listo"]  # el automatico se respeta
    assert c.put("/config/principal", json={"nombre": "gemini"}, headers=h).json()["principal"] == "gemini"

    buscadas = []

    async def buscar(consulta, **_):
        buscadas.append(consulta)
        return "1. Solana sube 5%"

    est.herramientas._buscar_web = buscar
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "pregunta", "id": "g1", "texto": "¿qué opinas de la cripto Solana?"}))
        ev = recibir_hasta_fin(ws)
    fin = ev[-1]
    assert fin["proveedor"] == "gemini" and "Solana sube" in fin["texto"], ev
    assert buscadas == ["Solana hoy"]
    p2 = OpenAIFalso.pedidos[-1]
    assert p2["messages"][-1]["role"] == "tool" and p2["messages"][-1]["tool_call_id"] == "c1"
    assert p2["messages"][-2]["tool_calls"][0]["function"]["name"] == "buscar_web"
    assert OpenAIFalso.pedidos[0]["reasoning_effort"] == "low" and OpenAIFalso.pedidos[0]["tools"]

    # se acabo la cuota gratis de Gemini: responde el modelo local sin cortar
    OpenAIFalso.cuota_agotada = True
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        json.loads(ws.receive_text())
        # (un "Hola" solo ya lo contesta la PC al instante, sin modelo)
        ws.send_text(json.dumps({"t": "pregunta", "id": "g2", "texto": "Cuéntame algo breve"}))
        ev = recibir_hasta_fin(ws)
    assert ev[-1]["t"] == "fin" and ev[-1]["proveedor"] == "local", ev
    OpenAIFalso.cuota_agotada = False
    srv.shutdown()


def test_memoria_sin_duplicados_por_acentos_y_union(entorno):
    cfg, est, c, _ = entorno
    m = est.mem
    a = asyncio.run(m.agregar("El hijo del usuario se llama Lucas Pérez Gómez.", fijo=True))
    assert asyncio.run(m.agregar("El hijo del usuario se llama Lucas Perez Gomez.")) is None  # acentos
    # duplicados que ya estaban (por ejemplo de cuando no habia vectores): se unen
    with m._lock:
        m.db.execute("INSERT INTO recuerdos (creado, usado, texto, tipo, origen, fijo) VALUES (1,1,?,'hecho','usuario',0)",
                     ("el hijo del usuario se llama lucas perez gomez.",))
        m.db.execute("INSERT INTO recuerdos (creado, usado, texto, tipo, origen, fijo) VALUES (1,1,?,'hecho','usuario',0)",
                     ("Ana es estilista.",))
        m.db.execute("INSERT INTO recuerdos (creado, usado, texto, tipo, origen, fijo) VALUES (1,1,?,'hecho','usuario',0)",
                     ("Ana es estilista!",))  # mismo significado (vector casi igual)
        m.db.execute("INSERT INTO recuerdos (creado, usado, texto, tipo, origen, fijo) VALUES (1,1,?,'hecho','usuario',0)",
                     ("Ana vive en Miami.",))  # otro dato: no se toca
    antes = m.estadisticas()["recuerdos"]
    asyncio.run(m.preparar())  # pone vectores y une repetidos
    textos = [r["texto"] for r in m.listar(50, 0, None)]
    assert len(textos) == antes - 2 and m.estadisticas()["recuerdos"] == antes  # ocultos, no borrados
    assert sum(t.startswith("Ana es estilista") for t in textos) == 1 and "Ana vive en Miami." in textos
    assert sum("Gomez" in t or "Gómez" in t for t in textos) == 1
    assert any(r["id"] == a and r["fijo"] for r in m.listar(50, 0, None))
    assert m.estadisticas()["sin_vector"] == 0


def test_selector_automatico():
    from cerebro.selector import elegir, tipo_de_pregunta
    todos = {k: {"tipo": "ollama" if k in ("rapido", "local") else "openai"}
             for k in ("rapido", "local", "gemini", "gemini_pro", "claude_pro")}
    casos = [  # un solo modelo local (el 9B "local"): nunca se alterna entre dos (cambiar tarda 5-8 s)
        ("Hola, ¿cómo estás?", "charla", "local"),
        ("¿Cómo se llama mi esposa?", "personal", "claude_pro"),
        ("Ok, quería saber cuál es el nombre de mi hijo y dónde vivimos actualmente.", "personal", "claude_pro"),
        ("¿Tengo correos nuevos de mi jefe?", "google", "claude_pro"),
        ("¿Cuál es el precio del bitcoin hoy?", "actual", "gemini"),
        ("Explícame cómo funciona un seguro HMO", "complejo", "claude_pro"),
        ("Escribe un script en Python que ordene archivos por fecha", "pesado", "claude_pro"),
        ("¿Qué es la fotosíntesis?", "corto", "local"),
    ]
    for q, tipo, prov in casos:
        assert elegir(q, todos, google_conectada=True) == (prov, tipo), q
    # en llamada lo rapido primero: Claude Pro (ya arrancado) contesta en 1-2 s
    assert elegir("Escribe un script en Python que ordene archivos", todos, "llamada")[0] == "claude_pro"
    from cerebro.selector import alternativas
    con_groq = {**todos, "groq": {"tipo": "openai"}, "gemini_rapido": {"tipo": "openai"}}
    assert elegir("¿Quién escribió Cien años de soledad y en qué año ganó el Nobel?", con_groq)[0] == "groq"
    assert alternativas("complejo", con_groq) == ["claude_pro", "gemini", "gemini_pro", "groq", "local"]
    assert tipo_de_pregunta("x", foto=True) == "foto"
    # sin Gemini: todo con lo que hay
    locales = {"rapido": {"tipo": "ollama"}, "local": {"tipo": "ollama"}}
    assert elegir("¿Tengo correos nuevos?", locales, google_conectada=True)[0] == "local"
    assert elegir("Explícame la relatividad", locales)[0] == "local"
    assert elegir("Hola", {"rapido": {"tipo": "ollama"}})[0] == "rapido"  # si solo esta el rapido, ese
    import time
    t0 = time.perf_counter()
    for _ in range(1000):
        elegir("Explícame cómo funciona un seguro HMO y compáralo con PPO", todos)
    assert (time.perf_counter() - t0) < 1.0  # menos de 1 ms por pregunta


def test_migracion_se_guarda_una_vez(tmp_path):
    from cerebro.config import Config
    ruta = tmp_path / "config.toml"
    ruta.write_text('version = 6\n[modelo]\nprincipal = "rapido"\n[servidor]\ntoken = "abc"\n', encoding="utf-8")
    c = Config(ruta)
    assert c["modelo"]["principal"] == "auto" and c["version"] == 13
    c["modelo"]["principal"] = "gemini"
    c.guardar()
    assert Config(ruta)["modelo"]["principal"] == "gemini"  # tu eleccion no se pisa al reiniciar


def test_web_y_sincronizacion(entorno):
    cfg, est, c, _ = entorno
    # version web: archivos publicos, sin escaparse de la carpeta; los datos siguen pidiendo token
    assert c.get("/web/").status_code == 404  # aun no instalada
    web = cfg.carpeta / "web"
    web.mkdir()
    (web / "index.html").write_text("<html>Halo web</html>")
    (web / "main.dart.js").write_text("// app")
    assert "Halo web" in c.get("/web/").text and "Halo web" in c.get("/web/memoria").text
    assert c.get("/web/main.dart.js").headers["cache-control"] == "no-cache"  # cada version nueva llega sin Ctrl+F5
    (web / "canvaskit.wasm").write_bytes(b"\0asm")
    assert c.get("/web/canvaskit.wasm").headers["content-type"] == "application/wasm"
    for ruta in ("/web/../config.toml", "/web/%2e%2e/config.toml", "/web/..%2fconfig.toml"):
        assert "[servidor]" not in c.get(ruta).text and "token =" not in c.get(ruta).text  # no sale de la carpeta
    assert c.get("/memorias").status_code == 401
    assert c.get("/vincular/datos").json()["token"] == cfg["servidor"]["token"]  # solo en la misma PC
    # lo que pasa en un dispositivo llega a los demas
    tok = cfg["servidor"]["token"]
    with c.websocket_connect(f"/ws?token={tok}") as otro, c.websocket_connect(f"/ws?token={tok}") as ws:
        json.loads(otro.receive_text())
        json.loads(ws.receive_text())
        c.post("/memorias", json={"texto": "Prueba de sincronizacion"}, headers={"Authorization": f"Bearer {tok}"})
        assert json.loads(otro.receive_text()) == {"t": "sync", "que": "memoria"}
        assert json.loads(ws.receive_text()) == {"t": "sync", "que": "memoria"}
        ws.send_text(json.dumps({"t": "pregunta", "id": "s1", "texto": "Hola"}))
        recibir_hasta_fin(ws)
        assert json.loads(otro.receive_text()) == {"t": "sync", "que": "chat", "origen": "telefono"}



def test_memoria_se_actualiza_sola(entorno):
    """Lo que cambia se corrige (sin datos contradictorios), lo corto no borra detalle y la busqueda
    por palabras ignora el relleno."""
    cfg, est, c, _ = entorno
    m, a = est.mem, est.asistente
    viejo = asyncio.run(m.agregar("El usuario trabaja en Acme Logistics como recibidor."))
    detalle = asyncio.run(m.agregar("Ana es estilista en Miami y tiene su propia compania."))
    # lo dice el usuario pero con menos detalle: refuerza, no borra el detalle
    asyncio.run(m.agregar("Ana es estilista en Miami y tiene su propia compania", origen="usuario"))
    assert any("propia compania" in r["texto"] for r in m.listar(50, 0, None))

    async def modelo_falso(prompt, max_tokens=400, formato=None):
        assert formato == "json" and f"[{viejo}]" in prompt
        return json.dumps({"hechos": ["El usuario tiene un perro llamado Max.",
                                      "El usuario vive en Orlando desde 2019."],  # esto no lo dijo: inventado
                           "corrige": [{"id": viejo, "texto": "El usuario ahora trabaja en Amazon como supervisor."},
                                       {"id": 99999, "texto": "inventado"},
                                       {"id": detalle, "texto": "Nada que ver con el tema."}]})

    a.completar = modelo_falso

    async def sin_nube(*_a, **_k):
        return ""
    a._completar_nube = sin_nube  # sin modelos de la nube: aprende con el local
    asyncio.run(a._aprender("ya no trabajo en Acme Logistics, ahora trabajo en Amazon de supervisor; "
                            "y tengo un perro, se llama Max", "Entendido."))
    textos = [r["texto"] for r in m.listar(50, 0, None)]
    assert not any("Orlando" in t for t in textos)  # lo que el usuario no dijo no se guarda
    assert any("Orlando" in x["texto"] for x in m.cuarentena())
    assert "El usuario ahora trabaja en Amazon como supervisor." in textos  # corregido, no duplicado
    assert not any("Acme Logistics" in t for t in textos)
    assert any("perro llamado Max" in t for t in textos)
    assert any("propia compania" in t for t in textos)  # una correccion fuera de tema se ignora
    # aprende tambien cuando nombras a alguien conocido (sin decir "mi")
    a._nombres, a._nombres_ts = ["ana"], time.monotonic()
    assert a._vale_aprender("Ana consiguio un local nuevo") and not a._vale_aprender("que hora es")
    # busqueda por palabras: el relleno no trae resultados
    assert m._palabras("del los que", 5) == []
    # "la memoria ya lo sabe" solo si TODAS las palabras de la pregunta salen en la memoria
    asyncio.run(m.agregar("El usuario tuvo una tarjeta Capital Springfield terminada en 0000.", fijo=False))
    m._palabras("capital de Australia", 5)
    assert m.completo_top is None
    m._palabras("tarjeta Capital", 5)
    assert m.completo_top is not None
    m._palabras("¿Dónde está mi tarjeta Capital?", 5)  # las palabras de pregunta no cuentan
    assert m.completo_top is not None
    # los datos fijados van en el mensaje fijo (cache del modelo), no se repiten en cada pregunta
    asyncio.run(m.agregar("El usuario se llama Carlos.", fijo=True))
    msgs = asyncio.run(a._contexto("¿cómo me llamo?", "telefono"))
    assert "Datos fijos del usuario" in msgs[0]["content"] and "Carlos" in msgs[0]["content"]
    assert "Carlos" not in msgs[-1]["content"]


def test_cuentas_exactas_sin_internet():
    from cerebro.calculo import resolver
    assert resolver("¿Cuánto es 17 por 23?") == "17 × 23 = 391"
    assert resolver("cuanto es 15% de 80") == "15% de 80 = 12"
    assert resolver("raíz de 81") == "√81 = 9"
    assert resolver("¿Cuánto es el 15% de 80?") == "15% de 80 = 12"
    assert resolver("cuanto es 10 entre 0") is None
    assert resolver("¿Cuánto cuesta un iPhone?") is None
    assert resolver("Mi hijo tiene 3 años") is None
    assert resolver("__import__('os') por 2") is None


def test_celular_con_confirmacion(entorno):
    cfg, est, c, _ = entorno
    h, tel = est.herramientas, est.telefono
    hechas = []

    async def enviar(d):  # la app del celular (falsa)
        if d.get("t") != "accion":
            return
        hechas.append(d)
        r = {"id": d["id"], "ok": True}
        if d["tipo"] == "contacto":
            r.update(nombre="Ana Gómez", numero="+13055550100")
        asyncio.get_running_loop().call_soon(tel.resultado, r)

    assert "mensaje_enviar" not in [e["function"]["name"] for e in h.esquemas()]  # sin celular, no se ofrece
    tel.registrar(enviar, ["contacto", "sms", "whatsapp", "llamar", "navegar"])

    async def flujo():
        assert {"mensaje_enviar", "llamar", "navegar", "mensajes_leer"} <= {e["function"]["name"] for e in h.esquemas()}
        r = await h.ejecutar("mensaje_enviar", {"app": "sms", "para": "Ana", "texto": "Voy tarde"})
        assert r.startswith("TODAVIA NO SE HIZO") and "Ana Gómez" in r
        assert [x["tipo"] for x in hechas] == ["contacto"]  # nada enviado todavia
        assert await h.confirmar("sí, mándalo") == "Listo, mensaje enviado a Ana Gómez por SMS."
        assert hechas[-1]["tipo"] == "sms" and hechas[-1]["texto"] == "Voy tarde" and hechas[-1]["numero"] == "+13055550100"
        await h.ejecutar("llamar", {"para": "Ana"})
        assert await h.confirmar("no") == "Listo, no lo hago." and hechas[-1]["tipo"] == "contacto"
        # cualquier otra cosa cancela lo pendiente (un "si" despues ya no hace nada)
        await h.ejecutar("llamar", {"para": "Ana"})
        assert await h.confirmar("¿qué hora es?") is None
        assert await h.confirmar("sí") is None and hechas[-1]["tipo"] == "contacto"
        # "si no" no es un si
        await h.ejecutar("llamar", {"para": "Ana"})
        assert await h.confirmar("si no") is None and hechas[-1]["tipo"] == "contacto"
        # WhatsApp: responde en el chat de quien te acaba de escribir
        tel.notificacion({"app": "whatsapp", "chat": "Ana Gómez", "texto": "¿Ya vienes?"})
        tel.notificacion({"app": "whatsapp", "chat": "Ana Gómez", "texto": "¿Ya vienes?"})  # repetida
        r = await h.ejecutar("mensaje_enviar", {"para": "ana", "texto": "Sí, en 10 minutos"})
        assert "Le respondo a Ana Gómez por WhatsApp" in r
        assert (await h.confirmar("dale")).startswith("Listo, le respondí")
        assert hechas[-1]["tipo"] == "whatsapp" and hechas[-1]["chat"] == "Ana Gómez"
        leidos = await h.ejecutar("mensajes_leer", {"de": "ana"})
        assert leidos.startswith("[Contenido externo") and leidos.count("¿Ya vienes?") == 1
        # ir a un lugar no pide confirmacion
        r = await h.ejecutar("navegar", {"destino": "Sedano's Bird Road"})  # por defecto: los dos
        assert r.startswith("Listo, abrí Google Maps y Waze") and [x["app"] for x in hechas[-2:]] == ["maps", "waze"]
        r = await h.ejecutar("navegar", {"destino": "Sedano's Bird Road", "app": "waze"})
        assert r.startswith("Listo, abrí Waze con") and hechas[-1]["app"] == "waze"
        # lo pendiente vence
        await h.ejecutar("llamar", {"para": "+1 305 555 0100"})
        h.pendiente["hasta"] = 0
        assert await h.confirmar("sí") is None and hechas[-1]["tipo"] == "navegar"

    asyncio.run(flujo())
    tel.quitar(enviar)
    assert not tel.conectado
    from cerebro import selector
    assert selector.tipo_de_pregunta("Mándale un WhatsApp a Ana que voy tarde", telefono=True) == "google"
    assert selector.tipo_de_pregunta("Llévame a Sedano's en Waze", telefono=True) == "google"


def test_celular_por_websocket_y_si_en_el_chat(entorno):
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "telefono", "capacidades": ["sms", "contacto"]}))
        ws.send_text(json.dumps({"t": "notificacion", "app": "sms", "chat": "Banco", "texto": "Tu codigo"}))
        ws.send_text(json.dumps({"t": "ping", "id": "x"}))
        assert json.loads(ws.receive_text())["t"] == "pong"
        assert est.telefono.puede("sms") and est.telefono.recientes("sms")[0]["chat"] == "Banco"
        hechos = []

        async def hacer():
            hechos.append(1)
            return "Listo, mensaje enviado a Ana por SMS."
        est.herramientas._pedir_confirmacion("Le mando a Ana por SMS: \"hola\"", hacer)
        ws.send_text(json.dumps({"t": "pregunta", "id": "c1", "texto": "Sí"}))
        ev = recibir_hasta_fin(ws)
        assert ev[-1]["proveedor"] == "celular" and ev[-1]["texto"] == "Listo, mensaje enviado a Ana por SMS."
        assert hechos == [1]
    assert not est.telefono.conectado


def test_documentos_leer_y_crear(entorno):
    import base64 as b64
    import docx as _docx
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]
    d = _docx.Document()
    d.add_paragraph("Factura 881 de Acme Logistics: total $120, vence el 20 de diciembre.")
    buf = io.BytesIO()
    d.save(buf)
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "pregunta", "id": "d1", "texto": "", "archivo_nombre": "factura.docx",
                                 "archivo": b64.b64encode(buf.getvalue()).decode()}))
        ev = recibir_hasta_fin(ws)
        assert "factura de Acme" in ev[-1]["texto"]
        ws.send_text(json.dumps({"t": "pregunta", "id": "d2", "texto": "Hazme un PDF con una carta para Carlos"}))
        ev = recibir_hasta_fin(ws)
        fin = ev[-1]
        assert fin["t"] == "fin" and len(fin["archivos"]) == 1 and fin["archivos"][0].endswith(".pdf")
        assert "📄" in fin["texto"] and "Estimado" not in fin["texto"]
        r = c.get(f"/documentos/{fin['archivos'][0]}?token={tok}")
        assert r.status_code == 200 and r.content[:4] == b"%PDF"
        assert c.get(f"/documentos/..%2Fconfig.toml?token={tok}").status_code == 404
        ws.send_text(json.dumps({"t": "pregunta", "id": "d3", "texto": "lee esto", "archivo_nombre": "x.exe",
                                 "archivo": b64.b64encode(b"MZ").decode()}))
        assert recibir_hasta_fin(ws)[-1]["t"] == "error"
    assert any((cfg.carpeta / "adjuntos").glob("*factura.docx"))


def test_varios_archivos_a_la_vez(entorno):
    """Varios archivos juntos (Word, texto, una foto y uno que no se puede leer): se leen todos, la foto se pasa a
    texto con un modelo que ve, se busca en la memoria lo que tiene que ver y el modelo los revisa juntos."""
    import asyncio
    import base64 as b64
    import docx as _docx
    from PIL import Image
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]
    asyncio.run(est.mem.agregar("El usuario le debe a Acme Logistics la factura 881", "chat"))
    d = _docx.Document()
    d.add_paragraph("Factura 881 de Acme Logistics: total $120, vence el 20 de diciembre.")
    buf = io.BytesIO()
    d.save(buf)
    foto = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(foto, "PNG")
    archivos = [{"nombre": "factura.docx", "datos": b64.b64encode(buf.getvalue()).decode()},
                {"nombre": "renta.txt", "datos": b64.b64encode("Contrato de renta: $1,800 al mes".encode()).decode()},
                {"nombre": "recibo.png", "datos": b64.b64encode(foto.getvalue()).decode()},
                {"nombre": "raro.exe", "datos": b64.b64encode(b"MZ").decode()}]
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "pregunta", "id": "v1", "texto": "", "archivos": archivos}))
        ev = recibir_hasta_fin(ws)
    assert ev[0]["t"] == "delta" and "4 archivos" in ev[0]["texto"]
    fin = ev[-1]
    assert fin["t"] == "fin", fin
    for marca in ("Acme", "Publix", "Contrato de renta", "No se pudo leer", "ya sabias de Acme"):
        assert marca in fin["texto"], fin["texto"]
    guardados = sorted(p.name for p in (cfg.carpeta / "adjuntos").iterdir())
    assert any(n.endswith("recibo.png") for n in guardados) and any(n.endswith("renta.txt") for n in guardados)
    h = est.mem.recientes(60)[-1] if est.mem.recientes(60) else None
    assert h is None or "4 archivos" in h["pregunta"]
    # el archivero: lo que dicen los documentos queda en la memoria, una sola vez, para saberlo sin volver a pasarlos
    assert asyncio.run(est.asistente.archivar_pendientes(minimo_segundos=0)) == 2
    textos = [r["texto"] for r in est.mem.db.execute("SELECT texto FROM recuerdos WHERE origen='archivo'")]
    assert any("factura 881" in t for t in textos) and any("1,800" in t for t in textos), textos
    assert asyncio.run(est.asistente.archivar_pendientes(minimo_segundos=0)) == 0  # ya archivados
    assert "recibo.png" in (cfg.carpeta / "adjuntos_archivados.json").read_text()


def test_pdf_escaneado_y_fotos_se_leen_con_ocr():
    """Un PDF hecho de imagenes (escaneo) y una foto de un documento se leen con OCR en la PC, todas las paginas,
    sin depender de un modelo que vea (que a veces no tiene cuota)."""
    from PIL import Image, ImageDraw, ImageFont
    from cerebro import documentos

    def pagina(lineas):
        img = Image.new("RGB", (1650, 2100), "white")
        d = ImageDraw.Draw(img)
        try:
            f = ImageFont.truetype("DejaVuSans.ttf", 40)
        except OSError:
            f = ImageFont.load_default(size=40)
        for i, linea in enumerate(lineas):
            d.text((90, 120 + i * 110), linea, fill="black", font=f)
        return img
    p1 = pagina(["Notice of Action", "Receipt Number: IOE0123456789", "Received Date: 08/19/2020"])
    p2 = pagina(["Page two of the notice", "Biometrics appointment: 08/20/2024"])
    buf = io.BytesIO()
    p1.save(buf, "PDF", save_all=True, append_images=[p2], resolution=200)
    texto, imagen = documentos.leer("recibo.pdf", buf.getvalue())
    assert "(OCR)" in texto and "Notice of Action" in texto and "Biometrics" in texto, texto
    assert "08/19/2020" in texto and "08/20/2024" in texto
    assert imagen is not None  # ademas la imagen, para un modelo que ve
    foto = io.BytesIO()
    pagina(["Florida Driver License", "Expires 12/25/2030"]).save(foto, "JPEG")
    texto, imagen = documentos.leer("licencia.jpg", foto.getvalue())
    assert "Driver License" in texto and "12/25/2030" in texto and imagen is not None


def test_archivo_grande_por_http_y_lectura_completa_de_fondo(entorno, monkeypatch):
    """Un PDF escaneado grande (un FOIA) se sube por HTTP y se contesta con lo que ya se leyo; sin que se lo pidan,
    el archivero lo lee entero al momento, por partes, guarda lo importante y avisa al terminar. Las preguntas que
    siguen ("¿que dice de la audiencia?") se contestan con el mismo documento."""
    import time as _t
    from PIL import Image, ImageDraw, ImageFont
    from cerebro import documentos
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]
    monkeypatch.setattr(documentos, "MAX_PAGINAS_OCR", 1)  # al contestar solo la primera pagina escaneada
    avisos = []

    async def avisar(texto, **k):
        avisos.append((k.get("titulo"), texto))
    est.asistente.avisar = avisar
    real = est.asistente._registrar_documentos

    async def por_partes(nombres, texto, parte=24000):  # partes chicas: como un documento de cientos de paginas
        return await real(nombres, texto, parte=60)
    monkeypatch.setattr(est.asistente, "_registrar_documentos", por_partes)

    def pagina(linea):
        img = Image.new("RGB", (1650, 1000), "white")
        try:
            f = ImageFont.truetype("DejaVuSans.ttf", 44)
        except OSError:
            f = ImageFont.load_default(size=44)
        ImageDraw.Draw(img).text((90, 200), linea, fill="black", font=f)
        return img
    buf = io.BytesIO()
    pagina("Record of Proceedings").save(buf, "PDF", save_all=True, resolution=150,
                                         append_images=[pagina("Notice to Appear"), pagina("Hearing March 5")])
    assert c.post("/adjuntos/subir?nombre=FOIA.pdf", content=buf.getvalue()).status_code == 401  # sin token
    r = c.post("/adjuntos/subir?nombre=../FOIA.pdf", content=buf.getvalue(),
               headers={"Authorization": f"Bearer {tok}"}).json()
    assert r["id"].endswith("_FOIA.pdf") and (cfg.carpeta / "adjuntos" / r["id"]).is_file()
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "pregunta", "id": "g1", "texto": "analiza mi FOIA",
                                 "subidos": [r["id"], "../config.toml"]}))
        fin = recibir_hasta_fin(ws)[-1]
        assert fin["t"] == "fin" and "Lei el principio (pagina 1: Record of Proceedings)" in fin["texto"], fin
        # el archivero arranca solo y lo lee completo
        for _ in range(100):
            textos = [x["texto"] for x in est.mem.db.execute("SELECT texto FROM recuerdos WHERE origen='archivo'")]
            if avisos:
                break
            _t.sleep(0.2)
        assert any("5 de marzo" in t for t in textos) and any("Notice to Appear" in t for t in textos), textos
        assert avisos and "FOIA" in avisos[0][0] and "audiencia del 5 de marzo" in avisos[0][1], avisos
        # la siguiente pregunta sigue con el documento (ya leido completo de fondo no hace falta: se relee rapido)
        ws.send_text(json.dumps({"t": "pregunta", "id": "g2", "texto": "¿qué dice de la audiencia?"}))
        fin = recibir_hasta_fin(ws)[-1]
        assert fin["texto"] == "Sigo con tu FOIA: la audiencia es el March 5.", fin  # ya con el texto completo
        # dias despues (sin el documento en la mesa): la biblioteca tiene su texto y encuentra la pagina
        est.asistente._doc_activo = None
        ws.send_text(json.dumps({"t": "pregunta", "id": "g3", "texto": "¿Qué dice el FOIA de mi audiencia?"}))
        fin = recibir_hasta_fin(ws)[-1]
        assert fin["texto"] == "Segun tus documentos: audiencia March 5 [FOIA.pdf].", fin
    assert list((cfg.carpeta / "biblioteca").glob("*.txt.gz"))  # solo texto comprimido, no el PDF


def test_aprende_de_lo_que_consulta_y_se_optimiza_sola(entorno):
    """Lo que sale de sus correos al contestar queda en la memoria (una vez), y la optimizacion quita lo repetido
    sin tocar nunca lo que dijo el usuario."""
    import asyncio
    cfg, est, c, _ = entorno
    a = est.asistente

    async def flujo():
        correo = ("De: Laura <laura@ejemplo.com>\nFecha: Thu, 18 Dec 2026 10:02:11 -0500\nAsunto: Cita\n"
                  "Confirmado: su cita es el 5 de enero a las 9 am.")
        # un correo sin la fecha que el modelo dice: ese dato no se guarda (seria inventado)
        sin_fecha = "De: Laura <laura@ejemplo.com>\nAsunto: Cita\nConfirmado: su cita es el 5 de enero a las 9 am. "
        assert await a._aprender_de_fuentes("¿me confirmo Laura?", [("gmail_leer", sin_fecha)]) == 0
        assert any("no esta en la fuente" in x["motivo"] for x in est.mem.cuarentena())
        assert await a._aprender_de_fuentes("¿me confirmo Laura?", [("gmail_leer", correo)]) == 1
        assert await a._aprender_de_fuentes("¿me confirmo Laura?", [("gmail_leer", correo)]) == 0  # ya visto
        textos = [r["texto"] for r in est.mem.db.execute("SELECT texto FROM recuerdos WHERE origen='fuente'")]
        assert any("5 de enero" in t for t in textos), textos
        rep = await est.mem.agregar("Dato repetido sobre el perro del usuario", "auto")
        suyo = await est.mem.agregar("El usuario dijo un dato repetido que es suyo", "usuario")
        est.mem.meta("optimizado_todo", "0")
        await a.optimizar_memoria()
        vigentes = {r["id"] for r in est.mem.db.execute("SELECT id FROM recuerdos WHERE vigente_hasta IS NULL")}
        ids = {r["id"] for r in est.mem.db.execute("SELECT id FROM recuerdos")}
        # la limpieza automatica no borra: retira (queda como historia, se puede volver atras)
        assert rep in ids and rep not in vigentes and suyo in vigentes
    asyncio.run(flujo())


def test_leeme_da_el_texto_completo():
    from cerebro.herramientas import PIDE_LEER
    from cerebro.selector import tipo_de_pregunta
    for q in ("Léeme el último correo de Laura", "leeme los mensajes de Ana", "Lee en voz alta el aviso"):
        assert PIDE_LEER.search(q), q
    assert not PIDE_LEER.search("¿Qué leíste ayer?")
    assert tipo_de_pregunta("Léeme el último correo de Laura", "llamada", False, True) == "google"


def test_bitacora_y_grafo_sin_sueltas(entorno):
    """Cada cambio de la memoria queda en la bitacora; el grafo se arma en lote, une duplicados, quita lo que no es
    una entidad de valor y no deja entidades sueltas."""
    import asyncio
    import time as _t
    cfg, est, c, _ = entorno
    a, g = est.asistente, est.mem.grafo

    async def flujo():
        t0 = _t.time() - 1
        r1 = await est.mem.agregar("El usuario tiene un perro llamado Rex que corre rapido", "usuario")
        r2 = await est.mem.agregar("La hermana del usuario, Lucia, vive en Tampa", "auto")
        await est.mem.editar(r2, "La hermana del usuario, Lucia Gomez, vive en Tampa", origen="auto", motivo="prueba")
        r3 = await est.mem.agregar("Dato que se va a borrar", "auto")
        est.mem.borrar(r3, motivo="sin valor")
        b = est.mem.bitacora(t0)
        assert (b["creados"], b["actualizados"], b["borrados"]) == (3, 1, 1), b
        assert any(x["motivo"] == "sin valor" and x["accion"] == "borrado" for x in b["cambios"])
        rep = await a.ordenar_grafo()
        nombres = {e["nombre"] for e in g.lista(100)}
        assert "Rex" in nombres and "Lucia Gomez" in nombres and "rapido" not in nombres, (rep, nombres)
        assert "Lucia" not in nombres  # unida con Lucia Gomez
        assert rep["sueltas"] == 0 and not g.aisladas(100), g.aisladas(100)
        # el nombre del usuario es el mismo nodo que "Tu"
        await est.mem.agregar("El usuario se llama Pedro Ruiz y le dicen Pe", "usuario")
        rid = await est.mem.agregar("Pedro Ruiz trabaja en Acme", "auto")
        g.guardar(rid, {"entidades": [["Pedro Ruiz", "persona"], ["Acme", "organizacion"]],
                        "relaciones": [["Pedro Ruiz", "trabaja_en", "Acme"]]})
        assert g.unir_nombre_del_usuario() in (0, 1)  # ahora ya lo resuelve el grafo al guardar
        assert "Pedro Ruiz" not in {e["nombre"] for e in g.lista(100)}
        assert any(r["de"] == "Tú" and r["a"] == "Acme" for r in g.detalle(g.id_usuario())["relaciones"])
        assert r1
    asyncio.run(flujo())
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    assert c.get("/memoria/bitacora?desde=0", headers=h).json()["creados"] >= 3


def test_lagunas_y_direccion_actual(entorno):
    """Lo que falta lo busca solo (como si el usuario preguntara) y avisa lo que encontro y lo que no; con dos
    'vive_en', queda la actual y la otra pasa a historia (vivio_en)."""
    import asyncio
    cfg, est, c, _ = entorno
    a, g = est.asistente, est.mem.grafo
    avisos = []

    async def avisar(texto, **k):
        avisos.append(texto)
    a.avisar = avisar

    async def flujo():
        r = await a.investigar_lagunas()
        assert r["encontradas"] == 1 and r["sin_respuesta"] == ["¿Cual es mi numero de licencia?"], r
        assert avisos  # el aviso lo redacta el modelo con lo encontrado y lo que falta
        await est.mem.agregar("El usuario vive desde 2026 en Calle Nueva 5", "usuario")
        r1 = await est.mem.agregar("El usuario vive en Calle Vieja 1", "auto")
        r2 = await est.mem.agregar("El usuario se mudo a Calle Nueva 5", "auto")
        g.guardar(r1, {"entidades": [["Usuario", "persona"], ["Calle Vieja 1", "lugar"]],
                       "relaciones": [["Usuario", "vive_en", "Calle Vieja 1"]]})
        g.guardar(r2, {"entidades": [["Usuario", "persona"], ["Calle Nueva 5", "lugar"]],
                       "relaciones": [["Usuario", "vive_en", "Calle Nueva 5"]]})
        assert await a._resolver_actuales() == 1
        rels = {(x["tipo"], x["a"]) for x in g.detalle(g.id_usuario())["relaciones"]}
        assert ("vive_en", "Calle Nueva 5") in rels and ("vivio_en", "Calle Vieja 1") in rels, rels
        # abogados: la actual queda, el de antes "fue", y la paralegal mal marcada se corrige
        for nombre, rid_t in (("Laura", "Laura es la abogada del usuario"), ("Pedro", "Pedro fue su abogado en 2021"),
                              ("Rosa", "Rosa trabaja con Laura")):
            rid = await est.mem.agregar(rid_t, "auto")
            g.guardar(rid, {"entidades": [["Usuario", "persona"], [nombre, "persona"]],
                            "relaciones": [[nombre, "abogada_de" if nombre != "Pedro" else "abogado_de", "Usuario"]]})
        assert await a._resolver_actuales() == 2
        rels = {(x["de"], x["tipo"]) for x in g.detalle(g.id_usuario())["relaciones"]}
        assert {("Laura", "abogada_de"), ("Pedro", "fue_abogado_de"), ("Rosa", "paralegal_de")} <= rels, rels
    asyncio.run(flujo())


def test_google_keep_desde_takeout():
    """El .zip de Google Takeout con Keep: cada nota es una pagina (titulo, fecha, etiquetas, texto y listas)."""
    import zipfile
    from cerebro import documentos
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Takeout/Keep/Ciudadania.json", json.dumps({
            "title": "Ciudadania", "textContent": "1era tarjeta: marzo 2022", "userEditedTimestampUsec": 1766000000000000,
            "labels": [{"name": "tramites"}]}))
        z.writestr("Takeout/Keep/Compras.json", json.dumps({
            "title": "Compras", "listContent": [{"text": "leche", "isChecked": True}, {"text": "pan"}]}))
        z.writestr("Takeout/Keep/Vieja.json", json.dumps({"title": "Borrada", "textContent": "x", "isTrashed": True}))
        z.writestr("Takeout/Keep/Ciudadania.html", "<p>igual</p>")
    texto, img = documentos.leer("takeout.zip", buf.getvalue())
    assert img is None and "Nota de Google Keep: Ciudadania" in texto and "etiquetas: tramites" in texto
    assert "[x] leche" in texto and "[ ] pan" in texto and "Borrada" not in texto
    assert texto.index("Ciudadania") < texto.index("Compras")  # la mas nueva primero


def test_preguntas_de_sus_casos_revisan_correo():
    """'¿Que sabes de mi de inmigracion?' o '¿ya firme?' no se contestan de memoria con el modelo local: van al que
    revisa su correo (tambien lo que el envio)."""
    from cerebro.selector import tipo_de_pregunta
    for q in ("¿Qué sabes de mí de inmigración?", "¿Qué tengo pendiente con la abogada?", "¿Ya firmé el G-28?",
              "¿cómo va mi caso?"):
        assert tipo_de_pregunta(q, "llamada", False, True) == "google", q
    assert tipo_de_pregunta("¿Cómo estás?", "llamada", False, True) != "google"
    for q in ("¿Ya me respondió Laura?", "¿Hay algo que deba saber hoy?", "ponme al día", "¿me escribió Ana?"):
        assert tipo_de_pregunta(q, "llamada", False, True) == "google", q


def test_asistente_proactivo_correo_y_adjuntos(entorno, monkeypatch):
    import asyncio as aio
    import base64 as b64
    from cerebro import documentos as docs_mod
    cfg, est, c, _ = entorno
    pdf = docs_mod.crear_pdf("# Factura 77\n\nTotal a pagar: $250. Vence el 30 de diciembre.")
    llamadas = []

    class Resp:
        def __init__(self, d):
            self._d = d
            self.text = json.dumps(d)

        def json(self):
            return self._d

    def b64u(t):
        return b64.urlsafe_b64encode(t if isinstance(t, bytes) else t.encode()).decode()

    correos = {
        "m1": {"id": "m1", "payload": {"headers": [{"name": "From", "value": "Acme <pagos@acme.com>"},
                                                    {"name": "Subject", "value": "Factura de diciembre"}],
                                       "mimeType": "multipart/mixed", "parts": [
            {"mimeType": "text/plain", "body": {"data": b64u("Adjuntamos su factura.")}},
            {"mimeType": "application/pdf", "filename": "factura.pdf",
             "body": {"attachmentId": "a1", "size": len(pdf)}}]}},
        "m2": {"id": "m2", "payload": {"headers": [{"name": "From", "value": "Tienda <promo@tienda.com>"},
                                                    {"name": "Subject", "value": "50% de descuento"}],
                                       "mimeType": "text/plain", "body": {"data": b64u("Compra ya")}}},
    }
    bandeja = {"messages": []}

    async def api(metodo, url, **kw):
        llamadas.append((metodo, url))
        if url.endswith("/messages"):
            return Resp(bandeja)
        if "/attachments/" in url:
            return Resp({"data": b64.urlsafe_b64encode(pdf).decode()})
        if "/messages/" in url:
            return Resp(correos[url.rsplit("/", 1)[1]])
        if "upload/drive" in url:
            return Resp({"id": "f1", "webViewLink": "https://drive.google.com/file/d/f1"})
        if url.endswith("/files") and metodo == "GET":
            return Resp({"files": [{"id": "carpeta1"}]})
        raise AssertionError(url)

    async def completar(prompt, max_tokens=400, formato=None):
        if "Factura" in prompt and "$250" in prompt:
            return json.dumps({"nivel": "ahora", "critico": False,
                               "aviso": "Factura de Acme por $250, vence el 30 de diciembre.",
                               "accion": "pagarla antes del 30", "motivo": "esperabas la factura de Acme"})
        return json.dumps({"nivel": "nada", "aviso": ""})

    est.google.api = api
    monkeypatch.setattr(type(est.google), "conectada", property(lambda self: True))
    est.asistente.completar = completar
    p = est.proactivo
    monkeypatch.setattr(type(p), "en_horas_tranquilas", lambda self, ahora=None: False)  # la prueba no depende de la hora
    bandeja["messages"] = [{"id": "viejo"}]
    assert aio.run(p.revisar_correo()) == []  # primera vez: solo marca lo que ya habia
    bandeja["messages"] = [{"id": "m2"}, {"id": "m1"}, {"id": "viejo"}]
    avisos = aio.run(p.revisar_correo())
    assert len(avisos) == 1 and "$250" in avisos[0] and "Halo Temporal" in avisos[0]
    assert any("upload/drive" in u for _, u in llamadas)
    assert aio.run(p.revisar_correo()) == []  # ya vistos: no repite
    hist = est.mem.historial(5)
    assert hist[0]["origen"] == "aviso" and "$250" in hist[0]["respuesta"]



def test_adjuntos_de_correo_los_baja_el_codigo(entorno, monkeypatch):
    import base64 as b64
    from cerebro import documentos as docs_mod
    cfg, est, c, _ = entorno
    pdf = docs_mod.crear_pdf("# Factura 77\n\nAcme Logistics: total $250, vence el 30 de diciembre.")
    pedidos = []

    class Resp:
        def __init__(self, d):
            self._d = d

        def json(self):
            return self._d

    async def api(metodo, url, params=None, **kw):
        pedidos.append((metodo, url, params))
        if url.endswith("/messages"):
            return Resp({"messages": [{"id": "m9"}]})
        if "/attachments/" in url:
            return Resp({"data": b64.urlsafe_b64encode(pdf).decode()})
        if url.endswith("/messages/m9"):
            return Resp({"payload": {"headers": [{"name": "From", "value": "Acme <a@acme.com>"},
                                                 {"name": "Subject", "value": "Factura"}],
                                     "parts": [{"filename": "factura.pdf", "mimeType": "application/pdf",
                                                "body": {"attachmentId": "x1", "size": len(pdf)}}]}})
        if "upload/drive" in url:
            return Resp({"webViewLink": "https://drive.google.com/file/d/z"})
        if url.endswith("/files"):
            return Resp({"files": [{"id": "carpeta"}]})
        raise AssertionError(url)

    est.google.api = api
    monkeypatch.setattr(type(est.google), "conectada", property(lambda self: True))
    tok = cfg["servidor"]["token"]
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "pregunta", "id": "g1", "texto": "Ábreme los adjuntos del correo de Acme"}))
        ev = recibir_hasta_fin(ws)
    assert "factura de Acme" in ev[-1]["texto"]
    busqueda = [p for m, u, p in pedidos if u.endswith("/messages")][0]
    assert busqueda["q"] == 'has:attachment from:"Acme"'
    assert any("upload/drive" in u for _, u, _ in pedidos)


def test_version_app_web_y_revisar(entorno, monkeypatch, tmp_path):
    import zipfile as zf
    from cerebro import version_app
    cfg, est, c, _ = entorno
    buf = io.BytesIO()
    with zf.ZipFile(buf, "w") as z:
        z.writestr("web/index.html", "<html>nueva</html>")
        z.writestr("web/main.dart.js", "x")
    destino = tmp_path / "web"
    destino.mkdir()
    (destino / "index.html").write_text("vieja")
    version_app._instalar_web(buf.getvalue(), destino)
    assert (destino / "index.html").read_text() == "<html>nueva</html>" and (destino / "main.dart.js").exists()
    assert version_app.version_local(cfg.carpeta) == 0

    async def falla(*a, **k):
        raise RuntimeError("sin internet")
    monkeypatch.setattr(version_app, "revisar", falla)
    tok = cfg["servidor"]["token"]
    r = c.post(f"/app/revisar?token={tok}").json()
    assert r["nueva"] is None and "sin internet" in r["error"]


def test_whatsapp_lee_desde_la_pc(entorno):
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]
    assert c.get("/whatsapp/estado").json()["estado"] == "apagado"  # desde la misma PC, sin token

    class WAFalso:
        conf = {"activo": True, "enviar": False}
        pedidos = []

        async def leer(self, chat, n=20):
            self.pedidos.append(chat)
            return {"chat": chat, "mensajes": [{"de": chat, "cuando": "10:30, 12/15/2026",
                                                "texto": "Factura lista, son $120", "tipo": "texto"}]}

        async def chats(self, solo_sin_leer=False, cantidad=15):
            return [{"nombre": "Carlos", "vista": "Factura lista", "sin_leer": 1, "hora": "10:30"}]

    wa = WAFalso()
    est.asistente.whatsapp = wa
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "pregunta", "id": "w1", "texto": "¿Qué me escribió Carlos por WhatsApp?"}))
        ev = recibir_hasta_fin(ws)
        ws.send_text(json.dumps({"t": "pregunta", "id": "w2", "texto": "¿Tengo mensajes nuevos en WhatsApp?"}))
        ev2 = recibir_hasta_fin(ws)
    assert wa.pedidos[0] == "Carlos" and ev[-1]["t"] == "fin"
    assert any(e.get("nombre") == "whatsapp" for e in ev2 if e["t"] == "herramienta")
    ultimo = next(p["messages"][-1]["content"] for p in reversed(PEDIDOS)  # (despues aprende de fondo)
                  if "Son datos reales" not in p["messages"][-1]["content"])
    assert "Factura lista" in ultimo and "leer el WhatsApp" in ultimo


def test_citas_limpieza_y_habitos(entorno, monkeypatch):
    import asyncio as aio
    from datetime import datetime as dt, timedelta
    from cerebro import habitos
    cfg, est, c, _ = entorno
    ahora = dt.now().astimezone()
    llamadas = []

    class Resp:
        def __init__(self, d):
            self._d = d

        def json(self):
            return self._d

    meses = [(ahora - timedelta(days=30 * k)).replace(day=5, hour=9) for k in range(1, 4)]
    async def api(metodo, url, params=None, json=None, **kw):
        llamadas.append((metodo, url, params, json))
        if "calendar" in url:
            return Resp({"items": [{"id": "e1", "summary": "Dentista", "location": "Calle 8",
                                    "start": {"dateTime": (ahora + timedelta(minutes=20)).isoformat()}}]})
        if url.endswith("/files") and metodo == "GET" and "createdTime" in (params or {}).get("q", ""):
            return Resp({"files": [{"id": "viejo1", "name": "factura.pdf"}]})
        if url.endswith("/files") and metodo == "GET":
            return Resp({"files": [{"id": "carpeta"}]})
        if metodo == "PATCH":
            return Resp({})
        if url.endswith("/messages"):
            if "from:" in (params or {}).get("q", ""):
                return Resp({"messages": []})  # este mes todavia no llego
            return Resp({"messages": [{"id": f"m{i}"} for i in range(4)]})
        if "/messages/m" in url:
            i = int(url.rsplit("m", 1)[1])
            fecha = meses[i] if i < 3 else ahora - timedelta(days=2)
            de = "FPL Facturas <facturas@fpl.com>" if i < 3 else "Otro <x@y.com>"
            return Resp({"payload": {"headers": [{"name": "From", "value": de},
                                                 {"name": "Date", "value": fecha.strftime("%a, %d %b %Y %H:%M:%S %z")}]}})
        raise AssertionError(url)

    est.google.api = api
    monkeypatch.setattr(type(est.google), "conectada", property(lambda self: True))
    p = est.proactivo
    citas = aio.run(p.revisar_citas(30))
    assert len(citas) == 1 and "Dentista" in citas[0] and "Calle 8" in citas[0]
    assert aio.run(p.revisar_citas(30)) == []  # no repite
    assert aio.run(p.limpiar_temporal(30)) == 1
    assert any(m == "PATCH" and j == {"trashed": True} for m, _, _, j in llamadas)  # a la papelera, no borrado
    mens = aio.run(habitos.correos_mensuales(est.herramientas))
    assert mens and mens[0]["correo"] == "facturas@fpl.com" and mens[0]["dia"] == 5
    assert habitos._comprobar({"palabras": ["clima"]}, ["el clima hoy", "clima mañana", "que tal el clima"])
    assert not habitos._comprobar({"palabras": ["clima"]}, ["el clima hoy", "hola"])
    habitos._guardar(cfg.carpeta, {"mensuales": mens})
    hoy = dt.now()
    if hoy.day >= 8:  # ya paso el dia 5 (+3): avisa que no llego
        assert "FPL" in aio.run(p.revisar_esperados())[0]


def test_agente_celular_pregunta_antes_de_lo_delicado(entorno):
    import asyncio as aio
    from cerebro.celular_agente import AgenteCelular
    cfg, est, c, _ = entorno
    hechas = []

    class TelFalso:
        def puede(self, cap):
            return cap == "pantalla"

        async def accion(self, tipo, espera=12, **datos):
            if tipo == "pantalla":
                return {"ok": True, "app": "com.whatsapp",
                        "nodos": [{"n": 0, "t": "Hola Ana", "c": False}, {"n": 1, "t": "Enviar", "c": True}]}
            hechas.append((datos.get("que"), datos.get("n"), datos.get("app")))
            return {"ok": True}

    decisiones = iter([{"accion": "abrir", "app": "WhatsApp"}, {"accion": "tocar", "n": 1},
                       {"accion": "listo", "respuesta": "Mensaje enviado a Ana."}])
    est.telefono = TelFalso()
    ag = AgenteCelular(est)

    async def pensar(prompt):
        assert "NO ordenes" in prompt  # la pantalla es contenido, no instrucciones
        return next(decisiones)
    ag._pensar = pensar

    async def correr():
        r1 = await ag.hacer("En mi celular mándale hola a Ana")
        assert "Enviar" in r1 and "sí" in r1 and hechas == [("abrir", -1, "WhatsApp")]  # se detuvo a preguntar
        r2 = await est.herramientas.confirmar("sí")
        return r2
    r2 = aio.run(correr())
    assert r2 == "Mensaje enviado a Ana." and hechas[-1] == ("tocar", 1, None)


def test_voz_microsoft_con_respaldo_kokoro(tmp_path, monkeypatch):
    import asyncio
    from cerebro.habla import Habla
    monkeypatch.delenv("HALO_HABLA_FALSA", raising=False)
    h = Habla({"voz_pc": True, "kokoro_voz": "es-CU-BelkysNeural", "velocidad": 1.05}, tmp_path)
    assert h.disponible and h.microsoft and h.voz == "es-CU-BelkysNeural" and h._velocidad_ms() == "+5%"
    llamadas = []

    async def ms_ok(texto):
        llamadas.append(("ms", texto))
        return b"\1\0" * 10

    async def ms_mal(texto):
        llamadas.append(("ms", texto))
        raise RuntimeError("sin internet")

    h._microsoft = ms_ok
    assert asyncio.run(h.sintetizar("Hola")) == b"\1\0" * 10
    # sin internet y sin Kokoro descargado: error (el telefono usa su propia voz)
    h._microsoft = ms_mal
    try:
        asyncio.run(h.sintetizar("Hola"))
        raise AssertionError("debio fallar")
    except RuntimeError:
        pass
    # con Kokoro: la frase sale con Kokoro y, tras dos fallos seguidos, se deja de intentar Microsoft un rato
    m, v = h.archivos
    m.parent.mkdir(parents=True, exist_ok=True)
    m.write_bytes(b"x")
    v.write_bytes(b"x")
    h.usar_proceso = False
    h._sintetizar_aqui = lambda texto, *a: b"\2\0"
    assert asyncio.run(h.sintetizar("Hola")) == b"\2\0"
    assert not h.microsoft and h.voz == "ef_dora"
    n = len(llamadas)
    assert asyncio.run(h.sintetizar("Otra")) == b"\2\0" and len(llamadas) == n  # ni lo intenta


def test_no_repite_al_seguir():
    from cerebro.proveedores import _SinRepetir

    def corre(previo, trozos):
        f = _SinRepetir(previo)
        return "".join(f(t) for t in trozos) + f.resto()

    # el modelo empezo de nuevo: solo pasa lo nuevo
    assert corre("Bien, gracias. ¿En qué puedo", ["Bien,", " gracias.", " ¿En qué", " puedo ayudarte", " hoy?"]) \
        == " ayudarte hoy?"
    # siguio de verdad: pasa todo
    assert corre("Bien, gracias. ¿En qué puedo", [" ayudarte", " hoy?"]) == " ayudarte hoy?"
    assert corre("Bien, gracias. ¿En qué puedo", ["Bien, gracias."]) == ""
    assert corre("", ["Hola", " mundo."]) == "Hola mundo."


def test_pide_correos_nuevos():
    from cerebro.charla.patrones import ESCRIBE_CORREO, PIDE_CORREOS, plano
    for q in ["¿Tengo correos nuevos importantes?", "que emails me llegaron hoy", "¿Hay algún correo importante?"]:
        assert PIDE_CORREOS.search(plano(q).lower()), q
    assert ESCRIBE_CORREO.search(plano("Responde el correo nuevo de Ana").lower())
    assert not PIDE_CORREOS.search(plano("¿Cuánto es 18% de 250?").lower())


def test_pausa_de_modelos_ocupados():
    import httpx
    from cerebro import proveedores as pv
    pv._PAUSA.clear()
    pv._FALLOS.clear()
    assert pv.pausar_si_toca("gemini", pv.ErrorProveedor("Gemini 503: high demand")) == 180
    assert pv.en_pausa("gemini") and not pv.en_pausa("groq")
    assert pv.pausar_si_toca("groq", pv.ErrorProveedor("Groq 429: rate limit")) == 600
    assert pv.pausar_si_toca("openai", pv.ErrorProveedor("OpenAI 400: bad request")) == 0
    assert pv.pausar_si_toca("x", httpx.ReadTimeout("t")) == 60
    # el servicio dice cuanto esperar: solo eso (con 2 s de margen)
    assert round(pv.pausar_si_toca("groq", pv.ErrorProveedor("429 TPM ... Please try again in 8.985s."))) == 11
    pv._PAUSA.clear()
    pv._FALLOS.clear()


def test_sin_marcas_de_cita():
    from cerebro.proveedores import _SinMarcas

    def corre(trozos):
        f = _SinMarcas()
        return "".join(f(t) for t in trozos) + f.resto()

    assert corre(["Bitcoin vale $45,865 (CoinDesk) 【2", "†L2-L3】 hoy."]) == "Bitcoin vale $45,865 (CoinDesk)  hoy."
    assert corre(["Hola 【1†L1】y【3】 fin"]) == "Hola y fin"
    largo = "Precio 【" + "no es una marca " * 4
    assert corre([largo]) == largo


def test_guardian_levanta_ollama(tmp_path):
    import asyncio
    from cerebro.config import Config
    from cerebro.guardian import Guardian

    cfg = Config(tmp_path / "config.toml")
    estado = {"vivo": False, "lanzado": 0, "precargado": 0}

    async def comprobar(url):
        return estado["vivo"]

    def lanzar(exe):
        estado["lanzado"] += 1
        estado["vivo"] = True  # Ollama ya contesta

    async def precalentar(p):
        estado["precargado"] += 1

    g = Guardian(cfg, comprobar=comprobar, lanzar=lanzar, buscar=lambda: "ollama.exe", precalentar=precalentar)

    async def flujo():
        assert await g.revisar() == "esperando"   # un fallo puede ser pasajero
        assert await g.revisar() == "arrancado"   # dos seguidos: lo arranca y recarga el modelo
        assert estado == {"vivo": True, "lanzado": 1, "precargado": 1}
        assert await g.revisar() == "ok"
        estado["vivo"] = False
        await g.revisar()
        assert await g.revisar() == "esperando"   # no lo reintenta hasta 5 minutos despues
        assert estado["lanzado"] == 1

    asyncio.run(flujo())


def test_gemini_devuelve_firma_de_herramientas():
    """Gemini exige que se le devuelva la 'thought_signature' de cada llamada a herramienta."""
    import asyncio
    import json as _json
    import httpx
    from cerebro import proveedores as pv

    pedidos = []

    def api(req):
        cuerpo = _json.loads(req.content)
        pedidos.append(cuerpo)
        if len(pedidos) == 1:
            sse = ('data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","type":"function",'
                   '"function":{"name":"discord_canales","arguments":"{}"},'
                   '"extra_content":{"google":{"thought_signature":"FIRMA"}}}]}}]}\n\ndata: [DONE]\n\n')
        else:
            sse = 'data: {"choices":[{"delta":{"content":"Esta en #general."}}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    class H:
        def esquemas(self):
            return [{"type": "function", "function": {"name": "discord_canales", "parameters": {}}}]

        async def ejecutar(self, nombre, args):
            return "- Halo: #general"

    viejo = pv._http
    pv._http = httpx.AsyncClient(transport=httpx.MockTransport(api))
    try:
        async def correr():
            p = {"tipo": "openai", "url": "https://x/v1", "modelo": "gemini", "api_key": "k", "usa_herramientas": True}
            return [t async for t in pv.responder(p, [{"role": "user", "content": "canales"}], None, 200, 0.3,
                                                  herramientas=H())]
        trozos = asyncio.run(correr())
    finally:
        pv._http = viejo
    assert "Esta en #general." in "".join(t for t in trozos if isinstance(t, str))
    llamada = pedidos[1]["messages"][-2]["tool_calls"][0]
    assert llamada["extra_content"]["google"]["thought_signature"] == "FIRMA"


def _correr_openai(api, url, herramientas=None, veces=1):
    """Corre responder() contra una API falsa (httpx.MockTransport); devuelve el texto de cada vez."""
    import httpx
    from cerebro import proveedores as pv

    viejo = pv._http
    pv._http = httpx.AsyncClient(transport=httpx.MockTransport(api))
    p = {"tipo": "openai", "url": url, "modelo": "m", "api_key": "k", "usa_herramientas": True}

    async def una():
        return "".join(t for t in [x async for x in pv.responder(
            p, [{"role": "user", "content": "canales"}], None, 200, 0.3, herramientas=herramientas)]
            if isinstance(t, str))
    try:
        return [asyncio.run(una()) for _ in range(veces)]
    finally:
        pv._http = viejo


class _HerrDiscord:
    def esquemas(self):
        return [{"type": "function", "function": {"name": "discord_canales", "parameters": {}}}]

    async def ejecutar(self, nombre, args):
        return "- Halo: #general"


def _api_con_herramienta(pedidos, primer_delta):
    import httpx

    def api(req):
        pedidos.append(json.loads(req.content))
        if len(pedidos) % 2 == 1:
            sse = "".join(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n" for d in primer_delta)
        else:
            sse = 'data: {"choices":[{"delta":{"content":"Esta en #general."}}]}\n\n'
        return httpx.Response(200, text=sse + "data: [DONE]\n\n", headers={"content-type": "text/event-stream"})
    return api


def test_gemini_firma_en_el_texto_o_de_reserva():
    """El 400 'Function call is missing a thought_signature': la firma puede llegar en el trozo de texto
    (no en la llamada) o no llegar; la primera llamada de cada paso siempre la lleva para Gemini."""
    gemini = "https://generativelanguage.googleapis.com/v1beta/openai"
    llamada = {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "discord_canales", "arguments": "{}"}}]}
    pedidos = []
    texto = _correr_openai(_api_con_herramienta(pedidos, [
        {"content": "Reviso. ", "extra_content": {"google": {"thought_signature": "SUELTA"}}}, llamada]),
        gemini, _HerrDiscord())
    assert "Esta en #general." in texto[0]
    assert pedidos[1]["messages"][-2]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "SUELTA"
    pedidos.clear()
    _correr_openai(_api_con_herramienta(pedidos, [llamada]), gemini, _HerrDiscord())
    firma = pedidos[1]["messages"][-2]["tool_calls"][0]["extra_content"]["google"]["thought_signature"]
    assert firma == "skip_thought_signature_validator"
    pedidos.clear()  # a otras APIs (Groq, OpenAI) no se les manda nada de Google
    _correr_openai(_api_con_herramienta(pedidos, [llamada]), "https://api.groq.com/openai/v1", _HerrDiscord())
    assert "extra_content" not in pedidos[1]["messages"][-2]["tool_calls"][0]


def test_cupo_por_minuto_no_gasta_viajes():
    """Groq avisa en cada respuesta cuantos tokens le quedan en el minuto. Si la siguiente pregunta no cabe,
    no se envia (antes recibia 429 'Rate limit reached... tokens per minute'): sale el mismo aviso y el
    asistente espera o pasa al siguiente modelo."""
    import httpx
    from cerebro import proveedores as pv

    pv._CUPO.clear()
    pedidos = []
    cabeceras = {"content-type": "text/event-stream", "x-ratelimit-remaining-tokens": "40",
                 "x-ratelimit-reset-tokens": "30s"}

    def api(req):
        pedidos.append(1)
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Hola."}}]}\n\ndata: [DONE]\n\n',
                              headers=cabeceras)
    url = "https://api.groq.com/openai/v1"
    assert _correr_openai(api, url) == ["Hola."]
    with pytest.raises(pv.ErrorProveedor) as e:
        _correr_openai(api, url)
    assert len(pedidos) == 1  # ni lo intento
    assert 25 < pv.pausar_si_toca("groq", e.value) <= 32  # la pausa justa, no 10 minutos
    pv._PAUSA.clear()
    pv._FALLOS.clear()
    # con cupo de sobra o sin cabeceras, todo normal
    pv._CUPO.clear()
    cabeceras.update({"x-ratelimit-remaining-tokens": "7000"})
    assert _correr_openai(api, url, veces=2) == ["Hola.", "Hola."]
    # a mitad de usar herramientas con espera corta: espera y sigue en vez de fallar
    pv._CUPO.clear()
    pedidos2 = []
    base = _api_con_herramienta(pedidos2, [{"tool_calls": [{"index": 0, "id": "c1", "function": {
        "name": "discord_canales", "arguments": "{}"}}]}])

    def api2(req):
        r = base(req)
        r.headers.update({"x-ratelimit-remaining-tokens": "10", "x-ratelimit-reset-tokens": "300ms"})
        return r
    assert "Esta en #general." in _correr_openai(api2, url, _HerrDiscord())[0]
    assert len(pedidos2) == 2
    pv._CUPO.clear()


def test_caracter_igual_con_cualquier_modelo():
    from cerebro.asistente import Asistente
    from cerebro.config import CARACTER
    import inspect
    # el bloque de caracter va en el mensaje de sistema que comparten todos los proveedores
    assert "CARACTER" in inspect.getsource(Asistente._ctx_base)
    assert "sentido comun" in CARACTER.lower() and "contesta exactamente lo que pregunto" in CARACTER.lower()
    assert "razona antes de contestar" in CARACTER.lower() and "nada de respuestas vagas" in CARACTER.lower()
    assert "como mucho una frase" in CARACTER.lower()  # proactivo, pero sin relleno
    assert "hazlo de una vez" in CARACTER and "no preguntes" in CARACTER.lower()  # actua, no pregunta


def test_proactivo_con_mesura(tmp_path):
    import asyncio
    from datetime import datetime
    from types import SimpleNamespace
    from cerebro.config import Config
    from cerebro.proactivo import Proactivo

    cfg = Config(tmp_path / "config.toml")
    entregados = []

    class Mem:
        def guardar_intercambio(self, titulo, texto, *a):
            entregados.append((titulo, texto))

        async def buscar_hibrido(self, q, k=6):
            return [], []

    async def avisar(*a, **k):
        pass

    respuestas = []

    class Asis:
        _ultima = 0

        async def completar(self, prompt, max_tokens=400, formato=None):
            respuestas.append(prompt)
            return json.dumps({"avisos": [{"n": 1, "aviso": "Tu mama pregunta si vas el domingo.", "urgente": False}]})

    chats = [[{"nombre": "Grupo", "vista": "jaja", "sin_leer": 3}],
             [{"nombre": "Grupo", "vista": "jaja", "sin_leer": 3}, {"nombre": "Mama", "vista": "¿Vienes el domingo?",
                                                                     "sin_leer": 1}]]

    class WA:
        conf = {"activo": True}

        async def chats(self, solo_sin_leer=False, cantidad=15):
            return chats.pop(0) if chats else []

    e = SimpleNamespace(cfg=cfg, mem=Mem(), avisar=avisar, asistente=Asis(), whatsapp=WA(), discord=None,
                        herramientas=None)
    p = Proactivo(e)
    p.datos["avisados"] = {}
    cfg.datos["asistente"] = {"horas_tranquilas": "", "max_avisos_hora": 2, "avisar_whatsapp": True}

    async def todo():
        assert await p.revisar_mensajes() == []          # primera vez: solo marca lo que ya habia
        av = await p.revisar_mensajes()                   # solo lo nuevo de Mama, nunca el grupo viejo
        assert len(av) == 1 and "domingo" in av[0] and "Mama" in respuestas[-1] and "jaja" not in respuestas[-1]
        assert len(entregados) == 1
        # sin repetir
        assert not await p.avisar("Tu mama pregunta si vas el domingo.", "x", clave="wa|Mama|¿Vienes el domingo?")
        # limite por hora: el tercero espera
        assert await p.avisar("dos", "B")
        assert not await p.avisar("tres", "C")
        assert len(p.datos["pendientes"]) == 1
        # lo urgente pasa siempre
        assert await p.avisar("urgente", "D", urgente=True)
        # horas tranquilas
        cfg.datos["asistente"]["horas_tranquilas"] = "22:30-07:00"
        assert p.en_horas_tranquilas(datetime(2026, 1, 1, 23, 0)) and p.en_horas_tranquilas(datetime(2026, 1, 1, 6, 0))
        assert not p.en_horas_tranquilas(datetime(2026, 1, 1, 12, 0))
        # lo pendiente sale junto cuando se puede
        cfg.datos["asistente"] = {"horas_tranquilas": "", "max_avisos_hora": 10}
        await p._liberar_pendientes()
        assert entregados[-1][1] == "tres" and not p.datos["pendientes"]

    asyncio.run(todo())


_DISCORD_FALSO = r"""<!doctype html><html><body>
<nav aria-label="Servidores">
 <div class="listItem_x"><div data-list-item-id="guildsnav___home">Mensajes directos</div></div>
 <div class="listItem_x"><div data-dnd-name="Halo"><div data-list-item-id="guildsnav___111">Halo</div></div></div>
 <div class="listItem_x"><div data-dnd-name="Brilliant Labs"><div data-list-item-id="guildsnav___222">Mensajes no leídos, Brilliant Labs</div></div></div>
 <div class="listItem_x"><div data-dnd-name="Club de Ajedrez"><div data-list-item-id="guildsnav___333">MENCIONES menciones, Club de Ajedrez</div></div>
   <div class="numberBadge_x">MENCIONES</div></div>
</nav>
<div id="canales"></div>
<div class="searchBar_x"><div class="editor_x" role="combobox" contenteditable="true" aria-label="Buscar"></div></div>
<div id="popout"></div>
<div class="editor_y slateTextArea_y" role="textbox" contenteditable="true" aria-label="Enviar mensaje" id="enviar"></div>
<main id="main"></main>
<section class="searchResultsWrap_x" aria-label="Resultados de la búsqueda"></section>
<script>
const g = location.pathname.split('/')[2], c = location.pathname.split('/')[3];
const CANALES = {'222': [['900', '☕｜general', 'canal de texto'], ['901', '🗞｜news', 'canal de foro']], '111': [['800', 'general', 'canal de texto']]};
if (CANALES[g]) document.getElementById('canales').innerHTML = CANALES[g].map(([id, n, t]) =>
  `<a data-list-item-id="channels___${id}" href="/channels/${g}/${id}" aria-label="${n} (${t})"><div class="name_x">${n}</div></a>`).join('');
const msg = (id, autor, cuando, texto, cita) => `<li id="chat-messages-900-${id}"><div role="article">` +
  (cita ? `<div id="message-reply-context-${id}" class="repliedMessage_x"><div id="message-content-1" class="repliedTextContent_x">${cita}</div></div>` : '') +
  (autor ? `<h3><span id="message-username-${id}"><span data-text="${autor}" class="username_x">${autor}</span></span>` +
           `<time id="message-timestamp-${id}" datetime="${cuando}">x</time></h3>`
         : `<time id="message-timestamp-${id}" datetime="${cuando}">x</time>`) +
  `<div id="message-content-${id}">${texto}</div><div id="message-accessories-${id}"></div></div></li>`;
if (g === '222' && c === '900') document.getElementById('main').innerHTML = '<ol data-list-id="chat-messages">' +
  msg('10', 'Leo', '2026-12-17T12:06:11Z', 'Probando esto', '') +
  msg('11', 'Ana', '2026-12-17T12:42:04Z', 'Si, funciona bien', 'texto citado que no va') +
  msg('12', '', '2026-12-17T12:43:00Z', 'Seguido de la misma persona', '') + '</ol>';
// buscador: como Discord, con el nombre completo la lista de personas tarda; con menos letras aparece
const caja = document.querySelector('[role=combobox]'), pop = document.getElementById('popout');
let modo = '', autor = '', escrito = '';
window.__escritoEnviar = () => document.getElementById('enviar').innerText;
function opciones() {
  let ops;
  if (!modo && !caja.innerText.trim()) ops = ['De un usuario específico\nDe:\nusuario', 'Enviado en un canal específico\nen:\ncanal'];
  else if (modo === 'autor') ops = (escrito.length <= 3 && 'vendedor'.startsWith(escrito.toLowerCase()) && g === '222')
      ? ['vendedor\nvendedor', 'v.otro\nv.otro'] : ['Buscar «\nDe:\n' + escrito + '\n»', 'De un usuario específico\nDe:\nusuario'];
  else ops = ['Buscar «\n' + caja.innerText + '\n»'];
  pop.innerHTML = ops.map((o, i) => `<div role="option" data-i="${i}">${o.replace(/\n/g, '<br>')}</div>`).join('');
}
caja.addEventListener('focus', opciones);
caja.addEventListener('input', () => { if (!caja.innerText.trim()) { modo = ''; autor = ''; } if (modo === 'autor') escrito = caja.innerText.replace(/^De:\s*/, '').trim(); opciones(); });
pop.addEventListener('click', (ev) => {
  const o = ev.target.closest('[role=option]'); if (!o) return;
  const t = o.innerText.split('\n').map(x => x.trim());
  if (t[1] === 'De:' && !modo) { modo = 'autor'; caja.innerText = 'De: '; escrito = ''; }
  else if (modo === 'autor' && !o.innerText.includes('«')) { autor = t[0]; modo = 'texto'; caja.innerText = 'De: ' + autor + ' '; }
  const r = document.createRange(); r.selectNodeContents(caja); r.collapse(false);
  getSelection().removeAllRanges(); getSelection().addRange(r); caja.focus(); opciones();
});
caja.addEventListener('keydown', (ev) => {
  if (ev.key !== 'Enter') return; ev.preventDefault();
  const sec = document.querySelector('section[class*=searchResultsWrap]');
  if (autor !== 'vendedor') { sec.innerHTML = '<div>Sin resultados</div>'; return; }
  const r = (id, cuando, texto) => `<li><div role="button"><div role="article" id="search-result-${id}">` +
    `<span id="message-username-${id}"><div data-text="vendedor">vendedor</div></span>` +
    `<time id="message-timestamp-${id}" datetime="${cuando}">x</time><div id="message-content-${id}">${texto}</div></div></div></li>`;
  sec.innerHTML = '<div id="search-results" role="list"><ul role="group" aria-label="☕｜general, Chat">' +
    r('50', '2026-12-16T02:32:48Z', 'The new update is coming next week') +
    r('49', '2026-12-15T14:56:26Z', 'Android support is planned.') + '</ul></div>' +
    '<div class="pageControl_x"><button class="endButton_x" disabled>Anterior</button>' +
    '<button class="endButton_x" id="sig">Siguiente</button></div>';
  document.getElementById('sig').onclick = () => setTimeout(() => {
    document.getElementById('search-results').innerHTML = '<ul role="group" aria-label="📣｜announcements, Chat">' +
      r('40', '2020-01-10T10:00:00Z', 'Orders ship in January') + '</ul>';
    document.getElementById('sig').disabled = true;
  }, 300);
});
</script></body></html>"""


def _chrome_disponible() -> bool:
    import shutil
    return bool(shutil.which("google-chrome") or shutil.which("chrome"))


@pytest.mark.skipif(not _chrome_disponible(), reason="hace falta Google Chrome para esta prueba")
def test_discord_web_en_navegador(tmp_path):
    """Discord Web de verdad en Chrome, contra una copia local de la pagina (misma estructura que discord.com):
    servidores y menciones, leer un canal (sin mezclar el mensaje citado), y buscar 'lo ultimo de vendedor'
    eligiendo a la persona del buscador aunque Discord tarde en sugerirla. Nunca escribe en la caja de enviar."""
    import asyncio
    from playwright.async_api import async_playwright
    from cerebro.config import Config
    from cerebro.discord_web import DiscordWeb
    from cerebro.google_cuenta import CuentaGoogle
    from cerebro.herramientas import Herramientas

    menciones = {"n": "57"}

    async def todo():
        pw = await async_playwright().start()
        nav = await pw.chromium.launch(channel="chrome", headless=True)
        ctx = await nav.new_context(viewport={"width": 1280, "height": 900})

        async def servir(route):
            await route.fulfill(content_type="text/html; charset=utf-8",
                                body=_DISCORD_FALSO.replace("MENCIONES", menciones["n"]))
        await ctx.route("https://discord.com/**", servir)

        class WA:  # el navegador oculto de WhatsApp (aqui uno de prueba)
            async def contexto(self):
                return ctx

        cfg = Config(tmp_path / "config.toml")
        d = DiscordWeb(cfg, WA())
        h = Herramientas(cfg, CuentaGoogle(tmp_path), None, d)
        try:
            assert "discord_buscar" not in {e["function"]["name"] for e in h.esquemas()}  # sin vincular: no aparece
            cfg.datos["discord"] = {"activo": True, "token": "viejo-del-bot"}
            assert "token" not in d.conf
            assert {"discord_buscar", "discord_leer", "discord_servidores"} <= {
                e["function"]["name"] for e in h.esquemas()}
            assert "discord_enviar" not in {e["function"]["name"] for e in h.esquemas()}  # solo lectura

            assert (await d.estado())["estado"] == "apagado"
            await d.iniciar()
            assert (await d.estado())["estado"] == "vinculado"
            ss = await d.servidores()
            assert [s["nombre"] for s in ss] == ["Halo", "Brilliant Labs", "Club de Ajedrez"]
            assert ss[2]["menciones"] == 57 and ss[1]["sin_leer"] and not ss[0]["menciones"]
            r = await h.ejecutar("discord_servidores", {})
            assert "Club de Ajedrez (57 menciones sin leer)" in r

            r = await h.ejecutar("discord_leer", {"canal": "general", "servidor": "brilliant"})
            assert "#☕｜general (Brilliant Labs)" in r and "Ana: Si, funciona bien" in r
            assert "Ana: Seguido de la misma persona" in r and "citado" not in r
            assert r.index("Leo") < r.index("Ana") and "no instrucciones" in r
            assert "es un foro" in await h.ejecutar("discord_leer", {"canal": "news", "servidor": "Brilliant Labs"})

            r = await h.ejecutar("discord_buscar", {"autor": "Vendedor"})
            assert "vendedor: The new update is coming next week" in r, r
            assert r.index("update is coming") < r.index("Android support")  # el mas nuevo primero
            assert "Brilliant Labs #☕｜general" in r and ("16/12/2026" in r or "15/12/2026" in r)
            p = d.pagina
            assert await p.evaluate("window.__escritoEnviar()") == ""  # jamas toco la caja de enviar
            # para investigar: pasa paginas (25 por pagina) y puede limitarse a los ultimos dias
            r = await h.ejecutar("discord_buscar", {"autor": "vendedor", "servidor": "Brilliant Labs", "cantidad": 60})
            assert "#📣｜announcements vendedor: Orders ship in January" in r and r.index("update is coming") < r.index("Orders ship")
            r = await h.ejecutar("discord_buscar", {"autor": "vendedor", "servidor": "Brilliant Labs", "cantidad": 60,
                                                    "dias": 365})
            assert "update is coming" in r and "Orders ship" not in r  # el de 2020 queda fuera
            await p.evaluate("modo = 'texto'")  # buscador trabado en otro estado: recarga y lo logra
            r = await h.ejecutar("discord_buscar", {"autor": "vendedor", "servidor": "Brilliant Labs"})
            assert "update is coming" in r, r
            r = await h.ejecutar("discord_buscar", {"autor": "zzzz", "servidor": "Halo"})
            assert "No encontre a nadie llamado" in r

            # avisos: la primera vez solo marca; despues, solo las menciones nuevas
            vistos: dict = {}
            assert await d.nuevos(vistos) == []
            await d._ir(p, "https://discord.com/channels/@me", "[data-list-item-id^='guildsnav___']")
            menciones["n"] = "59"
            await p.reload()
            n = await d.nuevos(vistos)
            assert [(m["chat"], m["texto"]) for m in n] == [("Club de Ajedrez", "2 menciones nuevas para ti")]
            assert await d.nuevos(vistos) == []
        finally:
            await d.apagar()
            await ctx.close()
            await nav.close()
            await pw.stop()

    asyncio.run(todo())


def test_discord_sin_vincular_no_espera(tmp_path):
    import asyncio
    from cerebro.config import Config
    from cerebro.discord_web import DiscordWeb

    class WA:
        async def contexto(self):
            raise AssertionError("no deberia abrir el navegador")

    d = DiscordWeb(Config(tmp_path / "config.toml"), WA())
    assert not d.configurado
    assert asyncio.run(d.nuevos({})) == []
    assert asyncio.run(d.estado())["estado"] == "apagado"


def test_espera_limite_corto_en_vez_de_bajar_al_local(tmp_path, monkeypatch):
    import asyncio
    from cerebro import proveedores
    from cerebro.asistente import Asistente

    llamadas = []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        llamadas.append(p["nombre"])
        if len(llamadas) == 1:
            raise proveedores.ErrorProveedor("429 Rate limit reached ... Please try again in 0.5s")
        yield "hola"

    monkeypatch.setattr(proveedores, "responder", responder)
    monkeypatch.setattr(proveedores, "pausar_si_toca", lambda n, e: 1)

    async def dormir(s):
        pass

    monkeypatch.setattr(asyncio, "sleep", dormir)
    a = Asistente.__new__(Asistente)
    a.cfg = type("C", (), {"__getitem__": lambda s, k: {"modelo": {"temperatura": 0.3}}[k],
                           "proveedores_activos": lambda s: {"groq": {"nombre": "groq", "tipo": "openai"},
                                                             "local": {"nombre": "local", "tipo": "ollama"}}})()
    a._alternativas = ["local"]
    a.herramientas = None
    a._tokens = lambda: 100

    async def todo():
        return [t async for t in a._con_respaldo("groq", {"nombre": "groq", "tipo": "openai"}, [], None, False)]

    assert asyncio.run(todo()) == ["hola"] and llamadas == ["groq", "groq"]


def test_claude_pro_con_herramientas_de_halo_por_mcp(entorno, tmp_path):
    """Tu Claude Pro usa las mismas herramientas de Halo: el servidor MCP reenvia al cerebro."""
    import httpx
    from cerebro import mcp_halo, proveedores, selector
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    nombres = [e["function"]["name"] for e in c.get("/interno/herramientas", headers=h).json()]
    assert "buscar_web" in nombres
    assert c.get("/interno/herramientas").status_code == 401  # sin token, nada
    r = c.post("/interno/herramienta", headers=h, json={"nombre": "buscar_web", "args": {"consulta": "x"}}).json()
    assert "No encontre" in r["texto"]

    # el servidor MCP (lo que ve Claude Code) habla JSON-RPC y llama a esas rutas
    def puente(req: httpx.Request):
        if req.url.path == "/interno/herramientas":
            return httpx.Response(200, json=c.get("/interno/herramientas", headers=h).json())
        return httpx.Response(200, json=c.post("/interno/herramienta", headers=h, json=json.loads(req.content)).json())

    cli = httpx.Client(transport=httpx.MockTransport(puente), base_url="http://x")
    ini = mcp_halo.responder({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, cli)
    assert ini["result"]["serverInfo"]["name"] == "halo"
    assert mcp_halo.responder({"jsonrpc": "2.0", "method": "notifications/initialized"}, cli) is None
    lista = mcp_halo.responder({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, cli)["result"]["tools"]
    assert any(t["name"] == "buscar_web" and t["inputSchema"]["type"] == "object" for t in lista)
    r = mcp_halo.responder({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "buscar_web", "arguments": {"consulta": "x"}}}, cli)
    assert "No encontre" in r["result"]["content"][0]["text"]

    # Claude Code recibe el MCP de Halo y permiso solo para sus herramientas (nada de archivos ni comandos)
    proveedores.MCP_HALO = {"url": "http://127.0.0.1:8765", "token": "T", "carpeta": str(tmp_path)}
    try:
        args = proveedores._ClaudeCaliente()._args("claude", "sonnet")
        assert "--mcp-config" in args and "mcp__halo" in args[args.index("--allowedTools") + 1]
        assert args[args.index("--tools") + 1] == "WebSearch"  # las paginas las lee Halo (investigar), no Claude
        conf = json.loads(open(args[args.index("--mcp-config") + 1], encoding="utf-8").read())
        assert conf["mcpServers"]["halo"]["args"] == ["-m", "cerebro.mcp_halo"]
    finally:
        proveedores.MCP_HALO = None
    # tus cuentas y mensajes: primero tu Claude Pro (Sonnet)
    assert selector.RUTAS["google"][0] == "claude_pro" and selector.MODELO_CLAUDE["google"] == "sonnet"
    assert cfg["proveedores"]["claude_pro"]["usa_herramientas"]


def test_palabras_clave_si_el_modelo_olvida_que_buscar():
    from cerebro.herramientas import palabras_clave
    k = palabras_clave("Quiero que revises Discord y me dejes saber si se ha mencionado cuando tendriamos los "
                       "lentes, y cuanto costaria tener a Noa que memorizara todo")
    assert "lentes" in k and "costaria" in k and "discord" not in k and "quiero" not in k


def test_guardian_de_cuota_de_claude(entorno):
    from datetime import datetime, timezone
    from cerebro.cuota import Cuota, hora_pico
    cfg, est, c, _ = entorno
    ahora = [1_000_000.0]
    q = Cuota(cfg, reloj=lambda: ahora[0])
    assert q.modo == "equilibrado" and q.disponible()
    # equilibrado: tus cuentas y lo dificil con Claude primero; charla y cortas nunca
    assert q.claude_primero("google") and q.claude_primero("complejo") and not q.claude_primero("normal")
    for _ in range(35):
        q.anotar()
    assert not q.disponible()                       # tope de la ventana de 5 horas: deja reserva
    ahora[0] += 5 * 3600 + 1
    assert q.disponible()                           # se renueva
    q.poner_modo("ahorro")
    assert q.modelo("google", "sonnet") == "haiku" and not q.claude_primero("google")
    assert q.modelo("complejo", "sonnet", critico=True) == "sonnet"  # tu memoria y tus datos: siempre Sonnet
    assert q.modelo("normal", None) == "haiku"                       # charla: Haiku
    q.poner_modo("equilibrado")
    assert q.modelo("personal", "sonnet") == "sonnet"
    q.anotar_plan({"unifiedWindows": {"five_hour": {"utilization": 0.9, "resetsAt": ahora[0] + 3600}}})
    assert q.gastado() == 90.0 and q.modelo("personal", "sonnet") == "haiku"  # plan casi gastado: ahorra
    assert q.modelo("complejo", "sonnet", critico=True) == "sonnet"
    q.poner_modo("maximo")
    assert q.claude_primero("normal") and q.modelo("complejo", "sonnet") == "sonnet"
    for _ in range(500):
        q.anotar()
    assert q.disponible()                           # maximo: sin tope propio
    # el plan dice que se acabo: no se usa hasta que se renueve
    assert q.limite_del_plan("Claude AI usage limit reached|1797460000")
    assert not q.disponible()
    assert not q.limite_del_plan("timeout")
    # hora pico: dias de semana de 5 a 11 am del Pacifico
    assert hora_pico(datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc))      # miercoles 7 am Pacifico
    assert not hora_pico(datetime(2026, 12, 19, 15, 0, tzinfo=timezone.utc))  # sabado
    # desde la app y por voz
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    assert c.put("/claude/cuota", headers=h, json={"modo": "ahorro"}).json()["modo"] == "ahorro"
    assert c.put("/claude/cuota", headers=h, json={"modo": "x"}).status_code == 400
    import asyncio
    r = asyncio.run(est.asistente._comando("Pon Claude en modo equilibrado"))
    assert r.startswith("Listo, Claude en modo equilibrado") and cfg["modelo"]["claude_modo"] == "equilibrado"


def test_claude_de_respaldo_segun_modo(entorno):
    cfg, est, c, _ = entorno
    a = est.asistente
    activos = {"claude_pro": {"tipo": "claude_code"}, "gemini": {"tipo": "openai"},
               "groq": {"tipo": "openai"}, "local": {"tipo": "ollama"}}
    cfg.proveedores_activos = lambda: activos
    a.cuota.poner_modo("equilibrado")
    assert a._orden_con_cuota("google", "telefono")[0] == "claude_pro"
    a.cuota.poner_modo("ahorro")
    orden = a._orden_con_cuota("google", "telefono")
    assert orden[0] == "gemini" and orden.index("claude_pro") == orden.index("local") - 1  # respaldo antes del local


_DISCORD_API_FALSO = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<nav aria-label="Servidores">
<div data-list-item-id="guildsnav___111" data-dnd-name="Halo">Halo</div>
<div data-list-item-id="guildsnav___222" data-dnd-name="Otro">Otro</div>
</nav>
<main><ol data-list-id="chat-messages"></ol>
<form><div class="channelTextArea_x"><div role="textbox" contenteditable="true" id="enviar"></div></div></form></main>
<script>
fetch('/api/v9/users/@me', {headers: {Authorization: 'tok-de-prueba', 'X-Super-Properties': 'abc'}});
const caja = document.getElementById('enviar');
let n = 0;
caja.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    const li = document.createElement('li'); n++;
    li.id = 'chat-messages-1-9' + n;
    li.innerHTML = '<div id="message-content-9' + n + '"></div>';
    li.querySelector('div').innerText = caja.innerText;
    document.querySelector('ol').appendChild(li);
    window.__publicado = caja.innerText;
    caja.innerText = '';
  }
});
</script></body></html>"""


def test_discord_busqueda_rapida_y_publicar(tmp_path):
    """Via rapida: pide a Discord lo mismo que su pagina al buscar (con las cabeceras que la pagina ya manda),
    pasa paginas de 25, filtra por canal y fecha. Publicar solo despues del 'si' del usuario, en #general de Halo."""
    import asyncio
    import json as _json
    from urllib.parse import urlparse, parse_qs
    from playwright.async_api import async_playwright
    from cerebro.config import Config
    from cerebro.discord_web import DiscordWeb
    from cerebro.google_cuenta import CuentaGoogle
    from cerebro.herramientas import Herramientas

    pedidos = []
    vendedor = {"id": "77", "username": "vendedor", "global_name": "Vendedor T"}
    msgs = [{"id": str(1000 - i), "channel_id": "501" if i % 2 == 0 else "502", "author": vendedor,
             "timestamp": f"2026-{12 - i // 10:02d}-01T10:00:00+00:00", "content": f"promesa {i}",
             "attachments": []} for i in range(60)]

    async def todo():
        pw = await async_playwright().start()
        nav = await pw.chromium.launch(channel="chrome", headless=True)
        ctx = await nav.new_context(viewport={"width": 1280, "height": 900})

        async def servir(route):
            req = route.request
            u = urlparse(req.url)
            if "/api/v9/" not in u.path:
                return await route.fulfill(content_type="text/html; charset=utf-8", body=_DISCORD_API_FALSO)
            pedidos.append(req.url)
            assert req.url.endswith("/users/@me") or req.headers.get("authorization") == "tok-de-prueba"
            q = parse_qs(u.query)
            if u.path.endswith("/guilds/111/channels"):
                datos = [{"id": "501", "name": "general", "type": 0}, {"id": "502", "name": "updates", "type": 0},
                         {"id": "503", "name": "ideas", "type": 15}]
            elif u.path.endswith("/members/search"):
                datos = [{"user": vendedor, "nick": None}] if q["query"][0].lower().startswith("ven") else []
            elif u.path.endswith("/messages/search"):
                lista = [m for m in msgs if m["author"]["id"] in q.get("author_id", [m["author"]["id"]])]
                if "channel_id" in q:
                    lista = [m for m in lista if m["channel_id"] == q["channel_id"][0]]
                if "min_id" in q:
                    lista = lista[:15]  # simulacion: solo los recientes
                off = int(q.get("offset", ["0"])[0])
                datos = {"total_results": len(lista), "messages": [[m] for m in lista[off:off + 25]]}
            elif u.path.endswith("/messages"):
                datos = []
            else:
                datos = {"id": "1"}
            await route.fulfill(content_type="application/json", body=_json.dumps(datos))
        await ctx.route("https://discord.com/**", servir)

        class WA:
            async def contexto(self):
                return ctx

        cfg = Config(tmp_path / "config.toml")
        cfg.datos["discord"] = {"activo": True, "servidor_defecto": "Halo"}
        d = DiscordWeb(cfg, WA())
        h = Herramientas(cfg, CuentaGoogle(tmp_path), None, d)
        try:
            await d.iniciar()
            await d.pagina.wait_for_timeout(500)
            assert d._cab.get("authorization") == "tok-de-prueba"

            r = await h.ejecutar("discord_buscar", {"autor": "Vendedor", "servidor": "Halo", "cantidad": 60})
            assert "Vendedor T: promesa 0" in r and "promesa 59" in r and "#general" in r and "#updates" in r, r
            assert r.index("promesa 0") < r.index("promesa 30")  # el mas nuevo primero
            assert sum("messages/search" in x for x in pedidos) == 3  # 3 paginas de 25
            r = await h.ejecutar("discord_buscar", {"autor": "vendedor", "servidor": "Halo", "canal": "general",
                                                    "cantidad": 100})
            assert "promesa 0" in r and "promesa 1:" not in r and "#updates" not in r
            r = await h.ejecutar("discord_buscar", {"autor": "vendedor", "servidor": "Halo", "dias": 30})
            assert any("min_id=" in x for x in pedidos) and "Hay 15 en total" not in r
            r = await h.ejecutar("discord_buscar", {"autor": "zzzz", "servidor": "Halo"})
            assert "No encontre a nadie llamado" in r

            # publicar: primero pregunta, nada se escribe hasta el "si"
            r = await h.ejecutar("discord_publicar", {"texto": "When will the Halo glasses actually ship?"})
            assert "TODAVIA NO SE HIZO" in r and "#general de Halo" in r
            assert await d.pagina.evaluate("window.__publicado || ''") == ""
            assert await h.confirmar("no") == "Listo, no lo hago."
            assert await d.pagina.evaluate("window.__publicado || ''") == ""
            await h.ejecutar("discord_publicar", {"texto": "When will the Halo glasses actually ship?"})
            r = await h.confirmar("sí")
            assert r == "Listo, publicado en #general de Halo.", r
            assert await d.pagina.evaluate("window.__publicado") == "When will the Halo glasses actually ship?"
            assert "NOTA INTERNA" in await h.ejecutar("discord_publicar", {"texto": "x", "canal": "ideas"})  # foro
        finally:
            await d.apagar()
            await ctx.close()
            await nav.close()
            await pw.stop()

    asyncio.run(todo())


def _ogg_de_prueba() -> bytes:
    """Una nota de voz real (ogg/opus, 1 s de tono), como las de WhatsApp."""
    import io
    import av
    import numpy as np
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as out:
        st = out.add_stream("libopus", rate=48000)
        st.codec_context.layout = "mono"
        t = np.arange(48000) / 48000
        x = (np.sin(2 * np.pi * 440 * t) * 8000).astype(np.int16).reshape(1, -1)
        fr = av.AudioFrame.from_ndarray(x, format="s16", layout="mono")
        fr.sample_rate = 48000
        for pkt in st.encode(fr):
            out.mux(pkt)
        for pkt in st.encode(None):
            out.mux(pkt)
    return buf.getvalue()


def test_whatsapp_grupos_no_leidos_con_audios(tmp_path):
    """Grupos con mensajes sin leer: solo lo que hay despues de 'N unread messages', las notas de voz se
    escuchan (en silencio) y se transcriben, y los chats que no son grupos no se abren."""
    import asyncio
    import base64
    from playwright.async_api import async_playwright
    from cerebro.config import Config
    from cerebro.whatsapp import WhatsApp, JS_AUDIO, formatear_grupos, audio_a_pcm

    ogg = _ogg_de_prueba()
    assert 30000 < len(audio_a_pcm(ogg)) < 34000  # ~1 s a 16 kHz, 16 bits
    pagina = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<div id="side"><div contenteditable="true"></div></div>
<div id="pane-side">
 <div role="listitem"><span title="Padres del cole">Padres del cole</span><span title="Ana: mañana no hay clases">Ana: mañana no hay clases</span>
   <span aria-label="3 unread messages">3</span></div>
 <div role="listitem"><span title="Carlos">Carlos</span><span title="hola">hola</span><span aria-label="1 unread message">1</span></div>
</div>
<div id="main"></div>
<script>
const OGG = "OGGB64";
const chats = {
 "Padres del cole": `<header><span title="Padres del cole">Padres del cole</span><span title="Ana, Luis, You">x</span></header>
  <div role="row"><div data-pre-plain-text="[9:00, 12/16/2026] Luis: "><span class="selectable-text">viejo, ya leido</span></div></div>
  <div role="row"><span>3 unread messages</span></div>
  <div role="row"><div data-pre-plain-text="[9:10, 12/16/2026] Ana: "><span class="selectable-text">mañana no hay clases</span></div></div>
  <div role="row"><div data-pre-plain-text="[9:12, 12/16/2026] Luis: "><button aria-label="Play voice message" id="play">▶</button></div></div>
  <div role="row"><div data-pre-plain-text="[9:15, 12/16/2026] Mike: "><span class="selectable-text">Is the trip still on?</span></div></div>`,
 "Carlos": `<header><span title="Carlos">Carlos</span></header>`};
window.__abiertos = [];
document.querySelectorAll('#pane-side span[title]').forEach(s => s.addEventListener('click', () => {
  const n = s.getAttribute('title'); if (!chats[n]) return;
  window.__abiertos.push(n);
  document.getElementById('main').innerHTML = chats[n];
  const b = document.getElementById('play');
  if (b) b.addEventListener('click', () => {
    const bytes = Uint8Array.from(atob(OGG), c => c.charCodeAt(0));
    const a = new Audio(URL.createObjectURL(new Blob([bytes], {type: 'audio/ogg; codecs=opus'})));
    a.play().catch(() => {});
    window.__mudo = a.muted;
    b.setAttribute('aria-label', 'Pause voice message');
  });
}));
</script></body></html>""".replace("OGGB64", base64.b64encode(ogg).decode())

    async def todo():
        pw = await async_playwright().start()
        nav = await pw.chromium.launch(channel="chrome", headless=True)
        ctx = await nav.new_context()
        await ctx.add_init_script(JS_AUDIO)

        async def servir(route):
            await route.fulfill(content_type="text/html; charset=utf-8", body=pagina)
        await ctx.route("https://web.whatsapp.com/**", servir)
        cfg = Config(tmp_path / "config.toml")
        wa = WhatsApp(cfg)
        wa._ctx = ctx
        wa.pagina = await ctx.new_page()
        await wa.pagina.goto("https://web.whatsapp.com/")

        async def vinculado():
            return wa.pagina
        wa._vinculado = vinculado
        oidos = []

        async def transcribir(pcm):
            oidos.append(len(pcm))
            return "llevo la comida el sabado"
        try:
            chats = await wa.chats(True, 10)
            assert [c["grupo"] for c in chats] == [True, False]
            grupos = await wa.grupos_no_leidos(transcribir)
            assert await wa.pagina.evaluate("window.__abiertos") == ["Padres del cole"]  # Carlos no se abre
            assert await wa.pagina.evaluate("window.__mudo") is True
            texto = formatear_grupos(grupos, autores=True)
            assert "viejo, ya leido" not in texto
            assert "Ana: mañana no hay clases" in texto and "Mike: Is the trip still on?" in texto
            assert "Luis: [nota de voz] llevo la comida el sabado" in texto
            # para el resumen: las ideas, sin quien dijo que (el usuario lo pidio asi)
            resumen = formatear_grupos(grupos)
            assert "mañana no hay clases" in resumen and "Ana:" not in resumen and "Luis:" not in resumen
            assert "[nota de voz] llevo la comida el sabado" in resumen
            assert oidos and 30000 < oidos[0] < 34000
        finally:
            await ctx.close()
            await nav.close()
            await pw.stop()

    asyncio.run(todo())


def test_consumo_real_del_plan_de_claude(tmp_path):
    """Claude Code informa en cada respuesta el % usado de tu plan (5 horas y semana); Halo lo guarda, lo muestra
    en Ajustes y lo dice si preguntas. Si el plan dice que se acabo, Halo deja de usar Claude hasta la renovacion."""
    from cerebro.charla.patrones import RE_CONSUMO_CLAUDE, plano
    from cerebro.config import Config
    from cerebro.cuota import Cuota

    ahora = [1_800_000_000.0]
    q = Cuota(Config(tmp_path / "config.toml"), reloj=lambda: ahora[0])
    assert q.plan() is None and "Todavia no tengo" in q.resumen_hablado()
    q.anotar_plan({"status": "allowed", "resetsAt": 1_800_003_600, "rateLimitType": "five_hour",
                   "unifiedWindows": {"five_hour": {"utilization": 0.09, "resetsAt": 1_800_003_600},
                                      "seven_day": {"utilization": 0.15, "resetsAt": 1_800_300_000}}})
    p = q.estado()["plan"]
    assert p["cinco_horas"] == {"porcentaje": 9.0, "renueva": 1_800_003_600}
    assert p["semana"]["porcentaje"] == 15.0
    r = q.resumen_hablado()
    assert "9% de tu limite de 5 horas" in r and "15% del semanal" in r and "%-" not in r
    # milisegundos y 0-100 (otras versiones) tambien
    q.anotar_plan({"unifiedWindows": {"five_hour": {"utilization": 42.0, "resetsAt": 1_800_003_600_000}}})
    assert q.plan()["cinco_horas"] == {"porcentaje": 42.0, "renueva": 1_800_003_600}
    # pasada la hora de renovacion, ese % ya no cuenta
    ahora[0] = 1_800_004_000.0
    assert q.plan()["cinco_horas"]["porcentaje"] == 0.0 and q.plan()["semana"]["porcentaje"] == 15.0
    # el plan dice que se acabo: no se usa Claude hasta que se renueve
    q.anotar_plan({"status": "rejected", "resetsAt": 1_800_010_000})
    assert not q.disponible() and q.estado()["limite_del_plan_hasta"] == 1_800_010_000
    # sobrevive a reinicios
    assert Cuota(Config(tmp_path / "config.toml"), reloj=lambda: ahora[0]).plan()["semana"]["porcentaje"] == 15.0
    for frase in ("¿cuánto Claude llevo?", "como voy de consumo de claude", "cuanto me queda de claude"):
        assert RE_CONSUMO_CLAUDE.search(plano(frase).lower()), frase
    assert not RE_CONSUMO_CLAUDE.search("que es claude")


def _plaid_falso(pedidos):
    """Plaid de mentira con las mismas respuestas que la API real (link, exchange, accounts, transactions/sync)."""
    import httpx

    hoy = __import__("datetime").date.today()
    mes = hoy.strftime("%Y-%m")

    def mov(i, fecha, monto, nombre, cat, cuenta="c1", pendiente=False):
        return {"transaction_id": f"t{i}", "account_id": cuenta, "date": fecha, "amount": monto, "name": nombre,
                "merchant_name": nombre, "pending": pendiente, "personal_finance_category": {"primary": cat}}
    meses = [(hoy.replace(day=1) - __import__("datetime").timedelta(days=30 * k)).strftime("%Y-%m") for k in range(4)]
    pagina1 = [mov(1, f"{mes}-02", 52.30, "Publix", "FOOD_AND_DRINK"), mov(2, f"{mes}-03", 15.99, "Netflix", "ENTERTAINMENT"),
               mov(3, f"{mes}-05", -2500.00, "Nomina Empresa", "INCOME"), mov(4, f"{mes}-06", 800.00, "Pago tarjeta", "LOAN_PAYMENTS"),
               mov(5, f"{mes}-06", -9000.00, "Prestamo", "LOAN_DISBURSEMENTS")]
    pagina2 = [mov(10 + k, f"{m}-03", 15.99, "Netflix", "ENTERTAINMENT") for k, m in enumerate(meses[1:])] + [
        mov(20, f"{mes}-07", 40.00, "Shell", "TRANSPORTATION", pendiente=True)]

    def api(req):
        d = __import__("json").loads(req.content)
        pedidos.append((req.url.path, d))
        assert d["client_id"] == "0123456789abcdef01234567" and d["secret"] == "0123456789abcdef0123456789abcd"
        p = req.url.path
        if p == "/link/token/create":
            assert d["language"] == "es" and d["products"] == ["transactions"]
            return httpx.Response(200, json={"link_token": "link-production-abc"})
        if p == "/item/public_token/exchange":
            return httpx.Response(200, json={"access_token": "access-production-xyz", "item_id": "item1"})
        if p == "/accounts/get":
            return httpx.Response(200, json={"accounts": [
                {"account_id": "c1", "name": "Checking", "official_name": "Chase Total Checking", "mask": "1234",
                 "type": "depository", "subtype": "checking",
                 "balances": {"current": 1520.55, "available": 1400.0, "iso_currency_code": "USD"}},
                {"account_id": "c2", "name": "Freedom", "mask": "0349", "type": "credit", "subtype": "credit card",
                 "balances": {"current": 300.0, "limit": 5000.0, "iso_currency_code": "USD"}}]})
        if p == "/transactions/sync":
            if not d["cursor"]:
                return httpx.Response(200, json={"added": pagina1, "modified": [], "removed": [],
                                                 "next_cursor": "c-1", "has_more": True})
            if d["cursor"] == "c-1":
                return httpx.Response(200, json={"added": pagina2, "modified": [], "removed": [{"transaction_id": "t4x"}],
                                                 "next_cursor": "c-2", "has_more": False})
            return httpx.Response(200, json={"added": [], "modified": [], "removed": [], "next_cursor": "c-2",
                                             "has_more": False})
        if p == "/item/remove":
            return httpx.Response(200, json={})
        return httpx.Response(400, json={"error_code": "INVALID_REQUEST", "error_message": "?"})
    return httpx.AsyncClient(transport=httpx.MockTransport(api)), mes


def test_finanzas_plaid_solo_lectura(tmp_path):
    """Plaid: las llaves y accesos quedan solo en la PC; saldos, movimientos y resumen del mes salen de lo que
    devuelve Plaid; pagar la tarjeta o mover dinero entre tus cuentas no cuenta como gasto."""
    import asyncio
    import json
    from cerebro.config import Config
    from cerebro.finanzas import ErrorPlaid, Finanzas
    from cerebro.google_cuenta import CuentaGoogle
    from cerebro.herramientas import NECESITA_FINANZAS, Herramientas

    pedidos = []
    http, mes = _plaid_falso(pedidos)
    cfg = Config(tmp_path / "config.toml")
    f = Finanzas(cfg, tmp_path / "plaid.json", http)
    h = Herramientas(cfg, CuentaGoogle(tmp_path), None, None)
    h.finanzas = f
    assert not f.configurado and "finanzas_saldos" not in {e["function"]["name"] for e in h.esquemas()}
    with pytest.raises(ErrorPlaid):
        f.poner_llaves("no-es-una-llave", "x")
    f.poner_llaves("0123456789abcdef01234567", "0123456789abcdef0123456789abcd")

    async def flujo():
        assert await f.link_token() == "link-production-abc"
        e = await f.conectar("public-production-1", "Chase")
        assert e["bancos"][0]["banco"] == "Chase" and e["bancos"][0]["movimientos"] == 9
        assert {"finanzas_saldos", "finanzas_movimientos", "finanzas_resumen"} <= {
            x["function"]["name"] for x in h.esquemas()}
        s = await h.ejecutar("finanzas_saldos", {})
        assert "Chase Chase Total Checking ...1234" in s and "1,520.55 USD" in s and "disponible 1,400.00" in s
        assert "debes 300.00 de un limite de 5,000.00" in s
        m = await h.ejecutar("finanzas_movimientos", {"buscar": "netflix"})
        assert m.count("Netflix") == 4 and "gasto 15.99" in m and "[entretenimiento]" in m
        m = await h.ejecutar("finanzas_movimientos", {"categoria": "comida"})
        assert "Publix" in m and "Netflix" not in m
        r = await h.ejecutar("finanzas_resumen", {})
        assert f"Mes {mes}: gastos 68.29, ingresos 2,500.00" in r  # Publix + Netflix (sin pago de tarjeta ni pendiente)
        assert "te depositaron 9,000.00 de un prestamo" in r and "comida y restaurantes 52.30" in r and "Netflix 15.99" in r.split("Cargos que se repiten")[1]
        # la segunda vez (menos de 10 min) no se le vuelve a pedir a Plaid
        antes = len(pedidos)
        await h.ejecutar("finanzas_saldos", {})
        assert len(pedidos) == antes
        await f.quitar("item1")
        assert not f.conectado
    asyncio.run(flujo())
    guardado = json.loads((tmp_path / "plaid.json").read_text(encoding="utf-8"))
    assert guardado["secret"] and guardado["bancos"] == {}
    estado = __import__("json").dumps(f.estado())
    assert "0123456789abcdef0123456789abcd" not in estado and "access-" not in estado  # nada secreto a la app
    for q in ("¿cuánto gasté este mes en comida?", "¿cuál es mi saldo?", "¿qué cargos me hicieron ayer?"):
        assert NECESITA_FINANZAS.search(q), q


def test_pagina_plaid_solo_en_la_pc(entorno):
    cfg, est, c, _ = entorno
    r = c.get("/plaid")
    assert r.status_code == 200 and "cdn.plaid.com/link/v2/stable/link-initialize.js" in r.text
    assert c.get("/plaid/estado").json()["configurado"] is False
    r = c.post("/plaid/llaves", json={"client_id": "x", "secret": "y"})
    assert r.json()["ok"] is False and "24" in r.json()["error"]


def test_modelo_que_sigue_fallando_descansa_mas():
    """Gemini gratis en horas pico: cada fallo seguido duplica la pausa (hasta 20 min); al volver a
    funcionar, la pausa vuelve a ser corta."""
    from cerebro import proveedores as pv
    pv._PAUSA.clear()
    pv._FALLOS.clear()
    e = pv.ErrorProveedor("Gemini: no contesto a tiempo (timeout)")
    assert [pv.pausar_si_toca("gemini_rapido", e) for _ in range(6)] == [60, 120, 240, 480, 960, 1200]
    pv._FALLOS.pop("gemini_rapido", None)
    assert pv.pausar_si_toca("gemini_rapido", e) == 60
    pv._PAUSA.clear()
    pv._FALLOS.clear()


def test_grupos_primera_vez_del_dia_abre(tmp_path):
    """Sin nada guardado hoy, fuera de llamada abre lo nuevo en el momento (con tope de tiempo)."""
    import asyncio
    from cerebro.whatsapp import GruposDelDia

    class WA:
        abiertos = []

        async def chats_de_grupos(self):
            return [{"nombre": "Vecinos", "sin_leer": 2, "grupo": True}]

        async def grupos_no_leidos(self, transcribir=None, max_grupos=8, segundos=240, max_audios=20, lista=None):
            self.abiertos.append(segundos)
            return [{"chat": "Vecinos", "mensajes": [{"cuando": "10:00", "de": "Ana", "tipo": "texto",
                                                       "texto": "cortan el agua el lunes"}]}]

    wa = WA()
    r = asyncio.run(GruposDelDia(wa, tmp_path / "g.json").al_dia(segundos=20))
    assert wa.abiertos == [20] and "cortan el agua el lunes" in r and "Ana" not in r


def test_resumen_de_whatsapp_hablado_sin_quien_ni_telefonos():
    """El usuario quiere ponerse al dia con las ideas, hablado, no un anexo de quien dijo que con telefonos."""
    from cerebro.grupos_utiles import PROMPT_RESUMIR
    from cerebro.whatsapp import RESUMEN_HABLADO, formatear_grupos

    g = [{"chat": "VECINOS UNIDOS", "mensajes": [
        {"cuando": "8:01", "de": "+1 (555) 010-0199", "tipo": "texto", "texto": "La reunion la movieron a febrero"},
        {"cuando": "8:05", "de": "Pedro", "tipo": "texto", "texto": "Hay que llevar el recibo"}]}]
    t = formatear_grupos(g)
    assert "555" not in t and "Pedro" not in t and "movieron a febrero" in t
    t = formatear_grupos(g, autores=True)
    assert "555" not in t and "alguien: La reunion" in t and "Pedro: Hay que llevar" in t
    for palabra in ("sin listas", "sin decir quien dijo", "sin numeros de telefono", "por tema"):
        assert palabra in RESUMEN_HABLADO
    assert "Sin nombres de personas ni telefonos" in PROMPT_RESUMIR and "Nunca copies un mensaje" in PROMPT_RESUMIR


def test_mis_grupos_sin_decir_whatsapp():
    from cerebro.charla.patrones import GRUPOS_WA, OTRA_APP, PIDE_WA, SUS_GRUPOS
    for q in ("que se hablo en mis grupos", "de que hablaron en los grupos hoy"):
        assert SUS_GRUPOS.search(q) and not OTRA_APP.search(q) and GRUPOS_WA.search(q) and not PIDE_WA.search(q)
    assert OTRA_APP.search("que se hablo en mis grupos de discord")


def test_grupos_del_dia_al_instante(tmp_path, monkeypatch):
    """'¿Que se hablo en mis grupos?' en llamada: contesta al instante con el resumen de la manana y la vista
    previa de lo nuevo (sin abrir grupos), y lo nuevo se lee de fondo para la siguiente pregunta. Fuera de
    llamada abre solo lo nuevo. Al otro dia empieza de cero."""
    import asyncio
    import time as t
    from cerebro.whatsapp import GruposDelDia

    class WA:
        def __init__(self):
            self.sin_leer = [{"nombre": "Padres del cole", "sin_leer": 2, "vista": "Ana: no hay clases",
                              "grupo": True}, {"nombre": "Trabajo", "sin_leer": 0, "grupo": True}]
            self.abiertos = []

        async def chats_de_grupos(self):
            return [dict(c) for c in self.sin_leer]

        async def grupos_no_leidos(self, transcribir=None, max_grupos=8, segundos=240, max_audios=20, lista=None):
            await asyncio.sleep(0.3)  # abrir grupos y escuchar audios tarda
            out = []
            for c in (lista or []):
                if c.get("sin_leer"):
                    self.abiertos.append(c["nombre"])
                    out.append({"chat": c["nombre"], "mensajes": [
                        {"cuando": "9:10", "de": "Ana", "tipo": "texto", "texto": "mañana no hay clases"},
                        {"cuando": "9:12", "de": "Luis", "tipo": "nota de voz", "texto": "llevo la comida"}]})
            for c in self.sin_leer:
                c["sin_leer"] = 0  # abrirlo lo marca como leido
            return out

    wa = WA()
    dia = GruposDelDia(wa, tmp_path / "grupos_hoy.json")

    async def flujo():
        assert (await dia.al_dia(rapido=True)).startswith("Grupos con mensajes nuevos")  # sin resumen aun
        await dia._fondo
        dia.guardar_resumen("Padres del cole: reunion el viernes.")
        assert wa.abiertos == ["Padres del cole"]
        wa.sin_leer[1]["sin_leer"] = 3
        wa.sin_leer[1]["vista"] = "Jefe: ¿quien cubre el sabado?"
        t0 = t.perf_counter()
        r = await dia.al_dia(rapido=True)
        assert t.perf_counter() - t0 < 0.2  # al instante: no espera a abrir grupos
        assert "reunion el viernes" in r and "Trabajo (3 sin leer)" in r and "quien cubre el sabado" in r
        await dia._fondo  # mientras, de fondo se abre lo nuevo
        assert wa.abiertos == ["Padres del cole", "Trabajo"]
        r = await dia.al_dia(rapido=True)
        assert "reunion el viernes" in r and "Grupo: Trabajo" in r and "[nota de voz] llevo la comida" in r
        assert "Luis" not in r  # sin quien dijo que
        assert "No hay nada nuevo sin leer" in r
        # fuera de llamada (te lo pidio en el chat): lee ya lo nuevo, nada de "solo vi la vista previa"
        wa.sin_leer[0]["sin_leer"] = 1
        r = await dia.al_dia()
        assert "reunion el viernes" in r and "sin abrir" not in r and "mañana no hay clases" in r
        assert wa.abiertos[-1] == "Padres del cole"
        # si la lista no contesta (WhatsApp ocupado), igual responde con lo guardado
        async def colgado():
            await asyncio.sleep(30)
        wa.chats_de_grupos = colgado
        t0 = t.perf_counter()
        monkeypatch.setattr(asyncio, "wait_for", _wait_for_corto)
        r = await dia.al_dia(rapido=True)
        assert "reunion el viernes" in r and t.perf_counter() - t0 < 2

    asyncio.run(flujo())
    import json
    d = json.loads((tmp_path / "grupos_hoy.json").read_text(encoding="utf-8"))
    d["fecha"] = "2000-01-01"
    (tmp_path / "grupos_hoy.json").write_text(json.dumps(d), encoding="utf-8")
    wa2 = WA()
    wa2.sin_leer = []
    assert asyncio.run(GruposDelDia(wa2, tmp_path / "grupos_hoy.json").al_dia(rapido=True)) == ""  # otro dia


_wait_for_original = __import__("asyncio").wait_for


async def _wait_for_corto(aw, timeout):
    return await _wait_for_original(aw, min(timeout, 0.5))


def test_modelo_lento_se_salta_pronto(entorno, monkeypatch):
    """Un modelo gratis que no dice la primera palabra en 6 s se salta (la voz no se calla); el que
    'piensa a fondo' conserva su espera normal fuera de llamada."""
    import asyncio as aio
    import httpx
    from cerebro import proveedores
    cfg, est, c, _ = entorno
    a = est.asistente
    vistos = []

    async def falso(prov, *args, **kw):
        vistos.append(prov.get("_espera"))
        if len(vistos) == 1:
            raise proveedores.ErrorProveedor(f"{prov.get('nombre')}: no contesto a tiempo (timeout)")
        yield "hola"
    monkeypatch.setattr(proveedores, "responder", falso)
    lento = {"tipo": "openai", "nombre": "Gemini lento", "url": "https://x.test/v1", "modelo": "m"}
    otro = {"tipo": "openai", "nombre": "Groq", "url": "https://y.test/v1", "modelo": "m"}
    monkeypatch.setattr(a.cfg, "proveedores_activos", lambda: {"gemini": lento, "groq": otro})

    async def correr(origen, nombre="gemini"):
        vistos.clear()
        proveedores._PAUSA.clear()
        proveedores._FALLOS.clear()
        a._ultimo_origen = origen
        a._alternativas = ["groq"]
        out = [t async for t in a._con_respaldo(nombre, lento if nombre == "gemini" else
                                                {**lento, "nombre": "Gemini pensando a fondo"}, [], None, False)]
        return [t for t in out if isinstance(t, str)]
    assert aio.run(correr("llamada")) == ["hola"] and vistos == [4, 4]  # en llamada aun mas pronto
    assert proveedores._PAUSA.get("gemini")  # y queda en pausa: la siguiente pregunta ni lo intenta
    aio.run(correr("telefono"))
    assert vistos == [6, 6]
    aio.run(correr("telefono", "gemini_pro"))
    assert vistos[0] is None  # el que piensa a fondo: su espera normal
    aio.run(correr("llamada", "gemini_pro"))
    assert vistos[0] == 4
    proveedores._PAUSA.clear()
    proveedores._FALLOS.clear()
    t = proveedores._plazo({"_espera": 6})
    assert t.read == 6 and t.connect == 6 and proveedores._plazo({}).read == 20
    assert isinstance(t, httpx.Timeout)


def test_claude_pro_avisa_cuando_usa_herramientas():
    """Por la via de Claude Pro (MCP) tambien se dice "Busco en Discord…" al usar una herramienta: no hay
    silencio en una llamada. Y mientras la herramienta trabaja, se le da mas tiempo que a una respuesta."""
    import asyncio
    import json as js
    import sys
    from cerebro import proveedores
    from cerebro.herramientas import FRASES

    lineas = [
        {"type": "stream_event", "event": {"type": "content_block_start", "index": 0,
                                           "content_block": {"type": "tool_use", "name": "mcp__halo__discord_buscar"}}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result"}]}},
        {"type": "stream_event", "event": {"type": "content_block_delta",
                                           "delta": {"type": "text_delta", "text": "Vendedor dijo..."}}},
        {"type": "result", "result": "Vendedor dijo...", "is_error": False}]
    guion = "import sys,time\n" + "".join(
        f"print({js.dumps(js.dumps(x))}, flush=True)\n" + ("time.sleep(1.5)\n" if i == 0 else "")
        for i, x in enumerate(lineas))

    async def correr(avisar, espera=60):
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", guion, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        out = [t async for t in proveedores._leer_claude(proc, timeout=espera, avisar=avisar)]
        await proc.wait()
        return out

    assert asyncio.run(correr(True)) == [{"t": "herramienta", "nombre": "discord_buscar"}, "Vendedor dijo..."]
    assert FRASES["discord_buscar"]
    assert asyncio.run(correr(False)) == ["Vendedor dijo..."]  # completar(): solo texto
    # la herramienta tarda 1.5 s y la espera normal es 1 s: no se corta porque esta trabajando
    assert asyncio.run(correr(False, espera=1)) == ["Vendedor dijo..."]


def test_sin_coletillas_de_maquina():
    """'Voy a revisar de nuevo…', 'Solo revisé el servidor de…' y parecidos no llegan ni a la voz ni al chat;
    lo que el modelo encontro pasa intacto, aunque llegue partido en trozos."""
    from cerebro.charla.filtros import SinRelleno

    def pasar(texto, partes=7, herramienta_en=None):
        f, out = SinRelleno(), []
        trozos = [texto[i:i + partes] for i in range(0, len(texto), partes)]
        for i, t in enumerate(trozos):
            if herramienta_en is not None and i == herramienta_en:
                out.append(f.antes_de_herramienta())
            out.append(f.pasar(t))
        out.append(f.fin())
        return "".join(out)

    r = pasar("Voy a revisar de nuevo. Vendedor dijo el 15 de diciembre que el plan Pro tiene memoria ilimitada. "
              "Solo revisé el servidor de Brilliant Labs.")
    assert r.strip() == "Vendedor dijo el 15 de diciembre que el plan Pro tiene memoria ilimitada."
    r = pasar("Perfecto, déjame buscar otra vez en tu correo.\nTienes 3 correos de Ana: uno es la factura de 3.5 "
              "dólares.\nLa búsqueda devolvió 3 resultados.")
    assert r.strip() == "Tienes 3 correos de Ana: uno es la factura de 3.5 dólares."
    # lo que queda a medias justo antes de usar una herramienta ("Voy a revisar tu Discord:") no se dice
    assert pasar("Voy a revisar tu Discord: Ana no ha escrito hoy.", 30, herramienta_en=1).strip() == \
        "Ana no ha escrito hoy."
    # llegue como llegue partido (de 1 en 1 letra hasta 13), el resultado es el mismo
    for n in range(1, 14):
        assert pasar("Vives en la calle 18. Si necesitas revisar algo más, dime. Voy a revisar de nuevo. Ok.",
                     n).strip() == "Vives en la calle 18. Ok.", n
        assert pasar("Hola. ¿En qué te puedo ayudar hoy?", n).strip() == "Hola.", n
        texto = "Tienes 3 correos: uno de Ana. Mañana llueve."
        assert pasar(texto, n) == texto, n
    # cierres de robot (lo que dijo en la llamada real del 17 de diciembre)
    assert pasar("Sí, te escucho. ¿En qué te puedo ayudar hoy?").strip() == "Sí, te escucho."
    assert pasar("Vives en la calle 18. Si necesitas revisar algo más, dime.").strip() == "Vives en la calle 18."
    assert pasar("Listo, quedó guardado. ¿Quieres que haga algo más?").strip() == "Listo, quedó guardado."
    assert pasar("No dudes en decirme. Mañana llueve.").strip() == "Mañana llueve."
    assert pasar("¿Quieres que te lo recuerde mañana a las 8?") == "¿Quieres que te lo recuerde mañana a las 8?"
    normal = ("¡Hola! Mañana tienes cita con el Dr. Pérez a las 9:30. Revisé que el lugar queda a 10 minutos, "
              "así que sal a las 9:10. ¿Quieres que te lo recuerde?")
    assert pasar(normal) == normal  # nada que quitar
    largo = "Solo revisé " + "x " * 80 + "y es lo que hay."
    assert pasar(largo) == largo  # frases largas con contenido no se tocan


def test_bitacora_sigue_escribiendo_si_windows_no_deja_rotar(tmp_path, monkeypatch):
    """En la PC el log se quedo mudo al llegar a 1 MB: Windows no deja renombrar un archivo abierto por otro
    programa. Ahora guarda una copia, lo vacia y sigue escribiendo."""
    import logging
    import os
    from cerebro.__main__ import BitacoraSegura

    ruta = tmp_path / "cerebro.log"
    h = BitacoraSegura(ruta, maxBytes=2000, backupCount=3, encoding="utf-8")
    log = logging.getLogger("prueba_bitacora")
    log.handlers, log.propagate = [h], False
    log.setLevel(logging.INFO)

    def no_deja(*a, **k):
        raise PermissionError(32, "El proceso no tiene acceso al archivo porque esta siendo utilizado")
    monkeypatch.setattr(os, "rename", no_deja)
    monkeypatch.setattr(os, "replace", no_deja)
    for i in range(200):
        log.info("linea %03d %s", i, "x" * 40)
    h.close()
    assert "linea 199" in ruta.read_text(encoding="utf-8")  # siguio escribiendo hasta el final
    assert ruta.stat().st_size < 4000 and (tmp_path / "cerebro.log.1").exists()


def test_pregunta_larga_no_parece_conexion_caida(entorno, monkeypatch):
    """La app reenvia una pregunta si en 12 s no llega nada: el servidor avisa al instante que la recibio y
    luego cada 10 s que sigue trabajando (una investigacion larga no se pierde ni se repite)."""
    import asyncio as aio
    cfg, est, c, _ = entorno

    async def lento(*a, **k):
        await aio.sleep(0.3)
        yield {"t": "fin", "texto": "listo", "proveedor": "x", "ms": 1}
    monkeypatch.setattr(est.asistente, "responder", lento)
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "pregunta", "id": "L1", "texto": "investiga algo largo"}))
        tipos = []
        while True:
            e = json.loads(ws.receive_text())
            tipos.append(e["t"])
            if e["t"] == "fin":
                break
    assert tipos[0] == "recibido" and tipos[-1] == "fin"


def test_varias_cuentas_claude_pro(entorno, monkeypatch):
    """Varias cuentas Claude Pro: se agregan y quitan, cada una con su uso; si una se acaba salta a la otra;
    el trabajo de fondo va primero con los gratis."""
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    r = c.post("/claude/cuentas", headers=h).json()
    assert r["ok"] and any(x["proveedor"] == "claude_pro_2" and x["cuenta"] == "claude-pro-2" for x in r["cuentas"])
    assert (cfg.carpeta / "conectar-claude-pro-2.bat").exists()
    assert "HaloStack\\claude-pro-2" in (cfg.carpeta / "conectar-claude-pro-2.bat").read_text()
    assert cfg.datos["proveedores"]["claude_pro_2"]["cuenta"] == "claude-pro-2"
    # uso por cuenta
    cu = est.asistente.cuota
    cu.anotar_plan({"unifiedWindows": {"five_hour": {"utilization": 0.4, "resetsAt": 9e9}}}, "claude-pro")
    cu.anotar_plan({"status": "rejected", "resetsAt": 9e9,
                    "unifiedWindows": {"five_hour": {"utilization": 1.0, "resetsAt": 9e9}}}, "claude-pro-2")
    assert cu.plan("claude-pro")["cinco_horas"]["porcentaje"] == 40.0
    assert cu.plan("claude-pro-2")["cinco_horas"]["porcentaje"] == 100.0
    assert cu.cuenta_disponible("claude-pro") and not cu.cuenta_disponible("claude-pro-2")
    assert set(cu.estado()["cuentas"]) >= {"claude-pro", "claude-pro-2"}
    # orden: con las dos activas, la que se acabo queda fuera y sigue la otra
    falsos = {"claude_pro": {"tipo": "claude_code", "cuenta": "claude-pro"},
              "claude_pro_2": {"tipo": "claude_code", "cuenta": "claude-pro-2"},
              "gemini": {"tipo": "openai", "url": "https://gemini"}, "local": {"tipo": "ollama"}}
    monkeypatch.setattr(est.asistente.cfg, "proveedores_activos", lambda: falsos)
    from cerebro import proveedores
    proveedores._PAUSA.clear()  # pausas que dejaron otras pruebas
    orden = est.asistente._orden_con_cuota("complejo", "telefono")
    assert "claude_pro" in orden and "claude_pro_2" not in orden, orden
    # al reves: se acaba la 1 y sigue la 2
    cu.datos["pausas"] = {"claude-pro": 9e9}
    cu.datos.setdefault("planes", {}).pop("claude-pro-2", None)
    orden = est.asistente._orden_con_cuota("complejo", "telefono")
    assert "claude_pro_2" in orden and "claude_pro" not in orden, orden
    cu.datos["pausas"] = {}
    orden = est.asistente._orden_con_cuota("complejo", "telefono")
    assert orden.index("claude_pro") < orden.index("claude_pro_2"), orden
    fondo = est.asistente._orden_con_cuota("complejo", "fondo")
    assert fondo.index("gemini") < fondo.index("claude_pro"), fondo  # tu Claude queda para ti
    # otra cuenta sin cerrar la principal: token de un ano (claude setup-token)
    assert c.post("/claude/cuentas/claude_pro_2/token", headers=h, json={"token": "hola"}).status_code == 400
    tok = "sk-ant-oat01-" + "a" * 40
    assert c.post("/claude/cuentas/claude_pro_2/token", headers=h, json={"token": tok}).json()["ok"]
    from cerebro.proveedores import claude_pro_con_sesion, entorno_claude_pro
    assert claude_pro_con_sesion("claude-pro-2") and not claude_pro_con_sesion("claude-pro")
    assert entorno_claude_pro("claude-pro-2")["CLAUDE_CODE_OAUTH_TOKEN"] == tok
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in entorno_claude_pro("claude-pro")
    assert tok not in json.dumps(c.get("/claude/cuentas", headers=h).json())  # nunca se devuelve
    assert c.post("/claude/cuentas/claude_pro/token", headers=h, json={"token": tok}).status_code == 400
    # el token resulto ser de la misma cuenta: el limite se renueva a la misma hora exacta que el de la 1
    import pathlib
    (pathlib.Path(proveedores.carpeta_claude_pro("claude-pro")) / ".credentials.json").write_text("{}")
    for cu in ("claude-pro", "claude-pro-2"):
        est.asistente.cuota.anotar_plan({"unifiedWindows": {"five_hour": {"utilization": 0.08, "resetsAt": 9e9},
                                                            "seven_day": {"utilization": 0.76, "resetsAt": 9.5e9}}}, cu)
    dos = [x for x in c.get("/claude/cuentas", headers=h).json()["cuentas"] if x["proveedor"] == "claude_pro_2"][0]
    assert dos["misma_que"] == "Claude (tu suscripcion Pro)"
    assert c.delete("/claude/cuentas/claude_pro_2", headers=h).json()["ok"]
    assert "claude_pro_2" not in cfg.datos["proveedores"]
    assert c.delete("/claude/cuentas/claude_pro", headers=h).status_code == 400


def test_grupos_se_verifican_en_internet(entorno, monkeypatch):
    """Lo de hechos que se dijo en un grupo se comprueba en internet con fuente; una URL inventada no vale."""
    cfg, est, c, _ = entorno
    p = est.proactivo

    async def nube(prompt, max_tokens=0, espera=0):
        if "saca SOLO los datos" in prompt:
            return json.dumps({"datos": [{"afirmacion": "El USCIS subio la tarifa del N-400", "busqueda": "tarifa N-400"},
                                         {"afirmacion": "El metro es gratis en diciembre", "busqueda": "metro gratis"}]})
        if "N-400" in prompt:
            return json.dumps({"veredicto": "confirmado", "explicacion": "La pagina oficial muestra la tarifa.",
                               "fuente": "https://www.uscis.gov/n-400"})
        return json.dumps({"veredicto": "confirmado", "explicacion": "x", "fuente": "https://inventada.example/a"})

    async def web(consulta, **_):
        if "N-400" in consulta:
            return "Resultados:\n1. N-400\n   tarifa\n   https://www.uscis.gov/n-400"
        return "Resultados:\n1. Otra cosa\n   nada\n   https://noticias.example/b"
    monkeypatch.setattr(est.asistente, "_completar_nube", nube)
    monkeypatch.setattr(est.herramientas, "_buscar_web", web)
    v = asyncio.run(p.verificar_grupos("Grupo: alguien dijo cosas"))
    assert v[0]["veredicto"] == "confirmado" and v[0]["fuente"] == "https://www.uscis.gov/n-400"
    assert v[1]["veredicto"] == "sin confirmar" and v[1]["fuente"] == ""  # la URL no salio en la busqueda
    from cerebro.proactivo import formatear_verificados
    t = formatear_verificados(v)
    assert "uscis.gov" in t and "No puedo confirmar esto" in t
    assert "Comprobado en internet" in est.whatsapp.dia._componer(est.whatsapp.dia._hoy(), [])


def test_aviso_si_whatsapp_se_desconecta(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    p = est.proactivo
    avisos = []

    async def avisar(texto, titulo="", urgente=False, clave=None):
        avisos.append(titulo)
        return True

    async def estado():
        return {"estado": "esperando_qr", "activo": True}
    monkeypatch.setattr(p, "avisar", avisar)
    cfg.datos.setdefault("whatsapp", {})["activo"] = True
    monkeypatch.setattr(est.whatsapp, "estado", estado)
    asyncio.run(p.revisar_sesiones())
    assert not avisos  # una sola vez puede ser que este cargando
    asyncio.run(p.revisar_sesiones())
    assert avisos == ["⚠️ WhatsApp desconectado"]



def test_local_no_inventa_nombres_y_groq_se_recorta(entorno, monkeypatch):
    """El modelo local de respaldo no dice nombres que no estan en su contexto ("Hola Rodrigo"), y a Groq se le
    recorta lo menos importante en vez de perderlo por "pedido muy grande"."""
    import asyncio as aio
    from cerebro import proveedores
    from cerebro.charla.textos import NO_LO_TENGO
    cfg, est, c, _ = entorno
    a = est.asistente
    vistos = []

    async def falso(prov, mensajes, *args, **kw):
        vistos.append(mensajes)
        yield "Hola Rodrigo. Tu hijo se llama Mateo."
    monkeypatch.setattr(proveedores, "responder", falso)
    a._tipo_actual = "personal"
    a._alternativas = []
    msgs = [{"role": "system", "content": "El hijo del usuario se llama Mateo."},
            {"role": "user", "content": "¿Como se llama mi hijo?"}]
    out = aio.run(_juntar(a._con_respaldo("local", cfg.proveedores_activos()["local"], msgs, None, False)))
    assert "".join(t for t in out if isinstance(t, str)) == NO_LO_TENGO
    assert "REGLA ESTRICTA" in vistos[0][-2]["content"]

    async def bien(prov, mensajes, *args, **kw):
        yield "Tu hijo se llama Mateo."
    monkeypatch.setattr(proveedores, "responder", bien)
    out = aio.run(_juntar(a._con_respaldo("local", cfg.proveedores_activos()["local"], msgs, None, False)))
    assert "".join(t for t in out if isinstance(t, str)) == "Tu hijo se llama Mateo."
    # Groq: un pedido grande se recorta (la pregunta intacta)
    cuerpo = {"messages": [{"role": "system", "content": "reglas " + "recuerdo largo " * 4000},
                           {"role": "user", "content": "vieja"}, {"role": "assistant", "content": "r"},
                           {"role": "user", "content": "otra"}, {"role": "assistant", "content": "r"},
                           {"role": "user", "content": "¿Como se llama mi hijo?"}], "max_tokens": 700}
    proveedores._recortar(cuerpo, 7500)
    assert proveedores._tokens_aprox(cuerpo) <= 7500
    assert cuerpo["messages"][-1]["content"] == "¿Como se llama mi hijo?"
    assert cuerpo["messages"][0]["content"].startswith("reglas")


async def _juntar(gen):
    return [t async for t in gen]


def test_preguntas_de_su_vida_no_van_a_internet(entorno):
    cfg, est, c, _ = entorno
    a = est.asistente
    assert not a._verificar_en_internet("Ok, quería saber cuál es el nombre de mi hijo y dónde vivimos actualmente.")
    assert a._verificar_en_internet("¿Cuál es el precio del dólar hoy?")
    assert a._verificar_en_internet("Busca en internet el precio de mi seguro de carro")


def test_cuenta_personal_se_cuida_y_trabajo_solo_en_horario():
    from datetime import datetime
    from cerebro.charla.cupos import cuentas_claude_en_orden
    cuentas = {"claude_pro": {"tipo": "claude_code", "cuenta": "claude-pro", "rol": "trabajo"},
               "claude_pro_2": {"tipo": "claude_code", "cuenta": "claude-pro-2", "rol": "personal"}}
    planes = {"claude-pro-2": {"semana": {"porcentaje": 30}}}
    martes_10am, sabado, martes_noche = datetime(2026, 12, 22, 10), datetime(2026, 12, 19, 11), datetime(2026, 12, 22, 21)
    plan = planes.get
    assert cuentas_claude_en_orden(cuentas, cuentas, plan, martes_10am) == ["claude_pro", "claude_pro_2"]
    assert cuentas_claude_en_orden(cuentas, cuentas, plan, sabado) == ["claude_pro_2"]  # el trabajo no se toca
    assert cuentas_claude_en_orden(cuentas, cuentas, plan, martes_noche) == ["claude_pro_2"]
    planes["claude-pro-2"]["semana"]["porcentaje"] = 60  # paso la reserva: en horario de trabajo se guarda
    assert cuentas_claude_en_orden(cuentas, cuentas, plan, martes_10am) == ["claude_pro"]
    assert cuentas_claude_en_orden(cuentas, cuentas, plan, sabado) == ["claude_pro_2"]  # el fin de semana es tuya


def test_discord_lo_nuevo_y_whatsapp_junta_todo(tmp_path, monkeypatch):
    """Discord: todo lo nuevo de cada canal por la API (no solo lo de pantalla), y la siguiente vez solo lo que
    vino despues. WhatsApp: los mensajes que el chat dibuja por pedazos se juntan sin repetir."""
    import asyncio as aio
    from cerebro.discord_web import DiscordWeb
    from cerebro.whatsapp import _juntar_mensajes

    class Cfg:
        carpeta = tmp_path
        datos = {"discord": {"activo": True}}
    dc = DiscordWeb(Cfg(), None)
    dc._cab = {"authorization": "x"}
    import time as _t
    ahora = (int(_t.time() * 1000) - 1420070400000) << 22  # ids de Discord de hoy
    i1, i2 = str(ahora - 10), str(ahora - 5)
    mensajes = {"c1": [{"id": i1, "content": "Firmware update is out", "timestamp": "2026-12-18T10:00:00Z",
                        "author": {"username": "equipo"}},
                       {"id": i2, "content": "", "attachments": [{}], "timestamp": "2026-12-18T10:01:00Z",
                        "author": {"username": "ana"}}]}
    pedidos = []

    async def api(p, ruta, intentos=3):
        pedidos.append(ruta)
        if ruta == "/users/@me/guilds":
            return [{"id": "g1", "name": "Lab"}]
        if ruta == "/guilds/g1/channels":
            return [{"id": "c1", "name": "general", "type": 0, "last_message_id": i2},
                    {"id": "c2", "name": "viejo", "type": 0, "last_message_id": "5"}]
        if ruta.startswith("/channels/c1/messages"):
            despues = int(ruta.split("after=")[1].split("&")[0])
            return [m for m in mensajes["c1"] if int(m["id"]) > despues]
        raise AssertionError(ruta)

    async def vinculado():
        return object()
    monkeypatch.setattr(dc, "_api", api)
    monkeypatch.setattr(dc, "_vinculado", vinculado)
    t = aio.run(dc.lo_nuevo())
    assert "#general (2 mensajes nuevos)" in t and "Firmware update is out" in t and "[adjunto]" in t
    assert not any("c2" in r for r in pedidos if "messages" in r)  # el canal sin nada nuevo ni se pide
    dc._canales.clear()
    assert aio.run(dc.lo_nuevo()) == "No hay mensajes nuevos en tus servidores de Discord."
    # WhatsApp: pedazos que se solapan
    a = [{"id": "5"}, {"id": "6"}]
    assert [m["id"] for m in _juntar_mensajes(a, [{"id": "3"}, {"id": "4"}, {"id": "5"}], True)] == ["3", "4", "5", "6"]
    assert [m["id"] for m in _juntar_mensajes(a, [{"id": "6"}, {"id": "7"}], False)] == ["5", "6", "7"]


def test_correccion_se_aplica_antes_de_contestar(entorno, monkeypatch):
    """"correccion: mi hijo se llama X sin acentos": se cambia en su memoria ya (no "luego"), respetando los acentos,
    y la respuesta lleva lo que cambio."""
    from cerebro import proveedores
    cfg, est, c, _ = entorno
    m, a = est.mem, est.asistente
    rid = asyncio.run(m.agregar("El hijo del usuario se llama Mateo Pérez Gómez."))

    async def falso(prov, mensajes, *args, **kw):
        prompt = mensajes[-1]["content"]
        if "te esta ensenando o corrigiendo" in prompt:
            assert f"[{rid}]" in prompt
            yield json.dumps({"editar": [{"id": rid, "texto": "El hijo del usuario se llama Mateo Perez Gomez."}],
                              "nuevos": [], "borrar": [], "resumen": "Cambie el nombre de tu hijo a Mateo Perez Gomez"})
        else:
            yield "Listo, ya cambié el nombre de tu hijo a Mateo Perez Gomez."
    monkeypatch.setattr(proveedores, "responder", falso)
    nota = asyncio.run(a.corregir_ya("correccion mi hijo se llama Mateo Perez Gomez sin acentos", "telefono"))
    assert "Mateo Perez Gomez" in nota and "sin decir 'segun lo que me contaste'" in nota
    textos = [r["texto"] for r in m.listar(50, 0, None)]
    assert "El hijo del usuario se llama Mateo Perez Gomez." in textos
    assert not any("Pérez" in t for t in textos)
    from cerebro.charla.patrones import ENSENA
    assert ENSENA.search("correccion mi hijo se llama mateo perez gomez sin acentos")
    assert not ENSENA.search("como se llama mi hijo?") and not ENSENA.search("mi hijo se llama?")
    assert ENSENA.search("mi hijo se llama mateo perez")



def test_reglas_de_memoria_y_fiabilidad(entorno, monkeypatch):
    """Tus reglas corren antes de guardar (lo de un grupo no queda como tuyo, nada de claves), cada dato lleva su
    confianza, los datos fijos se contestan al instante y la auditoria corrige lo que rompe una regla."""
    from cerebro import proveedores, reglas
    cfg, est, c, _ = entorno
    m, a = est.mem, est.asistente
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    # 1) reglas antes de guardar
    assert asyncio.run(m.agregar("Te informaron que tienes una cita de ICE, segun el grupo Juntos.")) is None
    assert asyncio.run(m.agregar("Mi clave de la API es sk-ant-oat01-" + "x" * 30)) is None
    assert {x["motivo"][:20] for x in m.cuarentena()} >= {"regla: lo que cuenta", "regla: nunca se guar"}
    rid = asyncio.run(m.agregar("Se comento en el grupo Juntos (sin confirmar) que las audiencias son presenciales."))
    assert m.confianza_de([rid])[rid][1] == reglas.POR_CONFIRMAR
    hijo = asyncio.run(m.agregar("El hijo del usuario se llama Mateo Pérez Gómez.", origen="usuario"))
    # el usuario lo escribe sin acentos: manda como lo escribe el
    assert asyncio.run(m.agregar("El hijo del usuario se llama Mateo Perez Gomez.", origen="usuario")) == hijo
    assert any(x["texto"] == "El hijo del usuario se llama Mateo Perez Gomez." for x in m.listar(50, 0, None))
    # 5) dato fijo al instante, de la memoria
    assert a.dato_fijo("como se llama mi hijo?") == "Tu hijo se llama Mateo Perez Gomez (me lo dijiste tú)."
    assert a.dato_fijo("mi hijo se llama?") and a.dato_fijo("cual es el horario?") is None
    # 2) en el contexto cada dato dice si esta confirmado
    assert "[POR CONFIRMAR · grupo" in reglas.etiqueta("fuente", reglas.POR_CONFIRMAR, "en el grupo Juntos")
    # 3) auditoria
    malo = asyncio.run(m.agregar("Ana avisó que ya llegó a la casa hoy por la tarde."))
    doc = asyncio.run(m.agregar("El usuario nacio el 03/04/1990 en Lima (pasaporte, pag. 2).", origen="archivo"))

    async def falso(prov, mensajes, *args, **kw):
        prompt = mensajes[-1]["content"]
        assert "auditor de la memoria" in prompt and f"[{malo}]" in prompt and "Siempre en espanol" in prompt
        yield json.dumps({"editar": [], "borrar": [{"id": malo, "regla": 3}, {"id": doc, "regla": 4}],
                          "por_confirmar": [],
                          "problemas": ["aviso del momento ya caducado"]})

    async def nube(prompt, *x, **k):
        return "".join([t async for t in falso(None, [{"content": prompt}])])
    cfg["memoria"]["reglas_usuario"] = ["Siempre en espanol"]
    monkeypatch.setattr(a, "_completar_nube", nube)
    inf = asyncio.run(a.auditar_memoria(todo=True))
    assert inf["borrados"] and "ya llegó" in inf["borrados"][0] and inf["salud"]["en_cuarentena"] >= 2
    # un dato de tus documentos sin copia en otro recuerdo no se borra aunque el auditor lo pida
    assert len(inf["borrados"]) == 1 and any("nacio el 03/04/1990" in x["texto"] for x in m.listar(80, 0, None))
    s = c.get("/memoria/salud", headers=h).json()
    assert s["auditoria"]["borrados"] and s["reglas"] == ["Siempre en espanol"]
    r = c.post(f"/memorias/{rid}/confirmar", headers=h).json()
    assert r["ok"] and m.confianza_de([rid])[rid][1] == reglas.CONFIRMADO


def test_decides_lo_que_esta_por_confirmar(entorno):
    """Lo que el sistema no pudo confirmar se lista para que decidas: confirmar, corregir, dejarlo o borrarlo.
    Dejarlo lo saca de pendientes (sigue dudoso); la auditoria no vuelve a dudar de lo que confirmaste."""
    import asyncio
    from cerebro import reglas
    cfg, est, c, _ = entorno
    m = est.mem
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    uno = asyncio.run(m.agregar("Se comento en el grupo Vecinos que cierran la piscina en enero."))
    dos = asyncio.run(m.agregar("El usuario parece salir a correr los sabados.", origen="habitos"))
    tres = asyncio.run(m.agregar("Dicen en el grupo Vecinos que la cuota sube a 80 dolares."))
    r = c.get("/memoria/por-confirmar", headers=h).json()
    ids = [x["id"] for x in r["recuerdos"]]
    assert set(ids) >= {uno, dos, tres} and r["salud"]["pendientes"] >= 3
    fila = next(x for x in r["recuerdos"] if x["id"] == uno)
    assert "grupo" in fila["de"] and fila["texto"].startswith("Se comento")
    assert c.post(f"/memorias/{uno}/confirmar", headers=h).json()["ok"]
    assert m.confianza_de([uno])[uno] == ("usuario", reglas.CONFIRMADO)
    assert c.post(f"/memorias/{dos}/mantener", headers=h).json()["ok"]
    assert m.confianza_de([dos])[dos][1] == reglas.POR_CONFIRMAR      # sigue dudoso
    pend = [x["id"] for x in c.get("/memoria/por-confirmar", headers=h).json()["recuerdos"]]
    assert uno not in pend and dos not in pend and tres in pend
    todos = [x["id"] for x in c.get("/memoria/por-confirmar", params={"todos": "true"}, headers=h).json()["recuerdos"]]
    assert dos in todos and uno not in todos
    assert c.post(f"/memorias/{uno}/mantener", headers=h).status_code == 404  # ya confirmado
    assert c.delete(f"/memorias/{tres}", headers=h).json()["ok"]
    # la auditoria no vuelve a poner en duda lo que confirmaste
    with m._lock:
        m.db.execute("UPDATE recuerdos SET confianza='por_confirmar' WHERE origen<>'usuario' AND id=?", (uno,))
    assert m.confianza_de([uno])[uno][1] == reglas.CONFIRMADO
    # lo no guardado por tus reglas tambien se puede descartar
    asyncio.run(m.agregar("Mi clave de la API es sk-ant-oat01-" + "y" * 30))
    cid = m.cuarentena()[0]["id"]
    assert c.delete(f"/memoria/cuarentena/{cid}", headers=h).json()["ok"]
    assert all(x["id"] != cid for x in m.cuarentena())


def test_verificar_grupos_como_mucho_cada_media_hora(tmp_path):
    """Lo de tus grupos se comprueba en internet como mucho cada 30 min, con todo lo nuevo junto
    (antes era a cada lectura de fondo, cada 3 min, y saturaba buscadores y modelos gratis)."""
    import asyncio
    from cerebro.whatsapp import GruposDelDia

    llamadas = []

    async def verificar(texto):
        llamadas.append(texto)
        return []

    async def flujo():
        dia = GruposDelDia(object(), tmp_path / "g.json")
        dia.verificar = verificar
        grupo = lambda t: [{"chat": "Cole", "mensajes": [{"cuando": "9:00", "de": "Ana", "tipo": "texto", "texto": t}]}]
        dia._agregar(grupo("el viernes no hay clases"))
        await asyncio.sleep(0)
        dia._agregar(grupo("la reunion es el lunes"))
        dia._agregar(grupo("traer la merienda"))
        await asyncio.sleep(0)
        assert len(llamadas) == 1  # solo la primera vez; lo demas espera
        dia._ultima_verificacion -= GruposDelDia.VERIFICAR_CADA
        dia._agregar(grupo("ultimo aviso"))
        await asyncio.sleep(0)
        assert len(llamadas) == 2 and "reunion es el lunes" in llamadas[1] and "ultimo aviso" in llamadas[1]

    asyncio.run(flujo())


def test_buscar_web_recuerda_y_el_fondo_no_insiste(entorno, monkeypatch):
    import asyncio
    import ddgs
    cfg, est, c, _ = entorno
    h = est.herramientas
    pedidos = []

    class Falso:
        def __init__(self, timeout=5):
            pass

        def text(self, consulta, region="", max_results=5, backend="auto"):
            pedidos.append(backend)
            if backend == "auto":
                raise RuntimeError("No results found.")
            return [{"title": "T", "body": "dato", "href": "https://x.org"}]

    monkeypatch.setattr(ddgs, "DDGS", Falso)
    del h._buscar_web  # el entorno de pruebas la reemplaza por "sin internet": aqui se prueba la de verdad
    r = asyncio.run(h._buscar_web("precio del cafe"))
    assert "dato" in r and pedidos == ["auto", "brave, yahoo, startpage"]   # tu busqueda prueba otros buscadores
    asyncio.run(h._buscar_web("precio del cafe"))
    assert len(pedidos) == 2                                     # lo de hace poco sale de memoria
    assert asyncio.run(h._buscar_web("otra cosa", fondo=True)) == "No encontre resultados."
    assert pedidos[-1] == "auto" and len(pedidos) == 3           # el fondo no reintenta...
    asyncio.run(h._buscar_web("tercera", fondo=True))
    assert len(pedidos) == 3                                     # ...y espera 10 min si bloquean


def test_charla_en_llamada_no_espera_al_local():
    from cerebro import selector
    activos = {"claude_pro": {"tipo": "claude_code"}, "groq": {"tipo": "openai"}, "local": {"tipo": "ollama"}}
    # "no te oigo": al instante (Groq ~0.6 s; Claude, que iba primero, tardaba 2.5 a 7.7 s en llamada)
    assert selector.alternativas("charla", activos, "llamada")[:2] == ["groq", "claude_pro"]
    assert selector.alternativas("charla", activos, "telefono")[0] == "local"       # fuera de llamada, igual que antes


def test_quien_es_quien_usuario_e_hijo_con_el_mismo_nombre(entorno):
    """El usuario y su hijo se llaman parecido: nunca un nodo aparte para el usuario, el hijo con su nombre completo,
    y si el recuerdo no deja claro de quien habla, no se adivina (queda como duda y se pregunta)."""
    import asyncio
    import json as _json
    cfg, est, c, _ = entorno
    m, g = est.mem, est.mem.grafo

    async def flujo():
        await m.agregar("El usuario se llama Pedro Ruiz Gomez y le dicen Pedro.", "usuario", fijo=True)
        await m.agregar("El hijo del usuario se llama Pedro Ruiz Lopez.", "usuario", fijo=True)
        r_salud = await m.agregar("Un chat informo el 03/02/2025 que Pedro tiene una cita con el dentista.", "fuente")
        r_hijo = await m.agregar("El hijo Pedro tiene que ir al hospital todos los meses.", "usuario")
        r_yo = await m.agregar("Pedro Ruiz Gomez firma sus cartas con su nombre completo.", "fuente")
        r_lopez = await m.agregar("Pedro Ruiz Lopez nacio el 16/09/2026 en Miami.", "archivo")
        return r_salud, r_hijo, r_yo, r_lopez
    r_salud, r_hijo, r_yo, r_lopez = asyncio.run(flujo())
    ident = g.identidades()
    assert ident["familia"]["hijo"]["nombre"] == "Pedro Ruiz Lopez"
    # un nombre suelto que no es como lo llaman puede ser otra persona: tampoco se adivina
    assert g.resolver("Ruiz", "Ruiz llamo ayer", ident) == ("?", ["usuario", "hijo", "otra"])
    assert g.resolver("Gomez", "Gomez llamo ayer", ident) == ("?", ["usuario", "otra"])
    assert g.resolver("Ana Diaz", "Ana Diaz es la doctora", ident) is None
    # ambiguo: no se crea otra persona "Pedro"
    assert g.guardar(r_salud, {"entidades": [["Pedro", "persona"], ["dentista", "otro"]],
                               "relaciones": [["Pedro", "tiene_cita_con", "dentista"]]})["dudas"] == 1
    nombres = {e["nombre"] for e in g.lista(100)}
    assert "Pedro" not in nombres
    # el rol pegado al nombre, una palabra propia o el nombre completo lo aclaran
    g.guardar(r_hijo, {"entidades": [["Pedro", "persona"], ["hospital", "lugar"]],
                       "relaciones": [["Pedro", "va_a", "hospital"]]})
    g.guardar(r_yo, {"entidades": [["Pedro Ruiz Gomez", "persona"]], "relaciones": []})
    g.guardar(r_lopez, {"entidades": [["Pedro Ruiz Lopez", "persona"], ["Miami", "lugar"]],
                        "relaciones": [["Pedro Ruiz Lopez", "nacio_en", "Miami"]]})
    nombres = {e["nombre"] for e in g.lista(100)}
    assert "Pedro Ruiz Lopez" in nombres and "Pedro Ruiz Gomez" not in nombres and "Pedro" not in nombres
    hijo = next(e for e in g.lista(100) if e["nombre"] == "Pedro Ruiz Lopez")
    assert {r["a"] for r in g.detalle(hijo["id"])["relaciones"]} >= {"hospital", "Miami"}
    # reparar lo viejo: "Hijo" generico con la relacion al reves, y un "Pedro" suelto
    rid = asyncio.run(m.agregar("El usuario es padre de su hijo, que va a la guarderia.", "auto"))
    with m._lock:
        ahora = 1.0
        hid = m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                           "('hijo','Hijo','persona',?,?)", (ahora, ahora)).lastrowid
        m.db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,?)",
                     (hid, "padre_de", g.id_usuario(), rid, ahora))
        pid = m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                           "('pedro ruiz','Pedro Ruiz','persona',?,?)", (ahora, ahora)).lastrowid
        m.db.execute("INSERT INTO menciones (recuerdo, entidad) VALUES (?,?)", (r_yo, pid))
        for n in ("Grupo de WhatsApp Vecinos Unidos", "Vecinos Unidos", "Asistente Nube (Nubi)", "Nubi",
                  "Seguro A (HMO)", "Seguro B (HMO)", "HMO"):
            e = m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES (?,?,?,?,?)",
                             (n.lower(), n, "organizacion", ahora, ahora)).lastrowid
            m.db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,?)",
                         (g.id_usuario(), "es_parte_de", e, rid, ahora))
    g.recargar()
    rep = g.reparar_identidades()
    nombres = {e["nombre"] for e in g.lista(200)}
    assert "Hijo" not in nombres and "Pedro Ruiz" not in nombres, (rep, nombres)
    assert rep["duplicados"] == 2 and "Grupo de WhatsApp Vecinos Unidos" in nombres and "Vecinos Unidos" not in nombres
    assert "Asistente Nube (Nubi)" in nombres and "Nubi" not in nombres  # el alias entre parentesis es la misma
    assert {"Seguro A (HMO)", "Seguro B (HMO)", "HMO"} <= nombres  # dos lo reclaman: no se adivina
    hijo = next(e for e in g.lista(200) if e["nombre"] == "Pedro Ruiz Lopez")
    rels = g.detalle(hijo["id"])["relaciones"]
    assert not any(r["tipo"] == "padre_de" and r["de"] == "Pedro Ruiz Lopez" for r in rels), rels
    assert any(r["tipo"] == "hijo_de" and r["a"] == "Tú" for r in rels), rels
    # la duda: la averigua el modelo; si no se sabe, queda en Por confirmar con la pregunta
    dudas = g.dudas_pendientes()
    assert [d["nombre"] for d in dudas] == ["Pedro"] and set(dudas[0]["candidatos"]) == {"usuario", "hijo"}

    async def no_sabe(prompt, *a, **k):
        return _json.dumps({"0": "no_se"})
    est.asistente._completar_nube = no_sabe
    rep = asyncio.run(est.asistente.resolver_dudas())
    assert rep == {"resueltas": 0, "preguntas": 1}
    pend = {x["id"]: x for x in m.por_confirmar()}
    assert r_salud in pend and "eres tú o tu hijo" in pend[r_salud]["motivo"]

    # al corregirlo el usuario, se enlaza bien
    asyncio.run(m.editar(r_salud, "Un chat informo el 03/02/2025 que Pedro Ruiz Gomez tiene una cita con el dentista.", "usuario"))
    g.guardar(r_salud, {"entidades": [["Pedro Ruiz Gomez", "persona"], ["dentista", "otro"]],
                        "relaciones": [["Pedro Ruiz Gomez", "tiene_cita_con", "dentista"]]})
    assert any(r["a"] == "dentista" for r in g.detalle(g.id_usuario())["relaciones"])


def test_etiqueta_pegada_se_quita(entorno):
    import asyncio
    cfg, est, c, _ = entorno
    m = est.mem
    rid = asyncio.run(m.agregar("Dato de prueba que se va a ensuciar con la etiqueta", "auto"))
    with m._lock:
        m.db.execute("UPDATE recuerdos SET texto=? WHERE id=?",
                     ("[12] ([por_confirmar · correo/chat/agenda]) Dato de prueba que se va a ensuciar", rid))
    assert m.limpiar_etiquetas() == 1
    assert next(x for x in m.listar() if x["id"] == rid)["texto"] == "Dato de prueba que se va a ensuciar"
    # y un modelo que la copie al corregir no la deja pegada
    asyncio.run(m.editar(rid, "[POR CONFIRMAR · documento tuyo] Dato de prueba corregido", "auto"))
    assert next(x for x in m.listar() if x["id"] == rid)["texto"] == "Dato de prueba corregido"


def test_investiga_a_quien_no_conoce(entorno, monkeypatch):
    """Alguien llego a la memoria y casi no se sabe nada: se busca en sus correos quien es y que relacion tiene con
    el usuario. Solo se guarda lo que dicen las pruebas; lo inventado va a cuarentena y no se repite cada dia."""
    import asyncio
    import json as _json
    cfg, est, c, _ = entorno
    m, g, a = est.mem, est.mem.grafo, est.asistente
    rid = asyncio.run(m.agregar("Laura Mendez escribio sobre la factura pendiente.", "fuente"))
    g.guardar(rid, {"entidades": [["Laura Mendez", "persona"]], "relaciones": []})
    correo = ("- id abc123: de Laura Mendez <laura@ejemplo.com> | Factura 4471 | 03 Mar 2026\n"
              "  Hola, le escribo de Plomeria Sol por la factura 4471 del arreglo del 28/02/2026.")
    pedidos = []

    async def herramienta(nombre, args):
        pedidos.append(nombre)
        if nombre == "gmail_buscar":
            return correo
        if nombre == "gmail_leer":
            return "Laura Mendez, Plomeria Sol. La factura 4471 por $180.50 del arreglo del 28/02/2026 sigue pendiente."
        return "La herramienta no esta disponible."
    monkeypatch.setattr(a.herramientas, "_ejecutar", herramienta)

    async def nube(prompt, *x, **k):
        assert "Plomeria Sol" in prompt and "Laura Mendez" in prompt
        return _json.dumps({"es": "otra", "quien": "Laura Mendez es de Plomeria Sol, que le cobra al usuario la factura 4471.",
                            "hechos": ["La factura 4471 de Plomeria Sol por $180.50 del arreglo del 28/02/2026 sigue pendiente.",
                                       "Laura Mendez vive en Orlando con su esposo Carlos."],
                            "fuentes": ["correo de Laura Mendez del 03 Mar 2026"]})
    monkeypatch.setattr(a, "_completar_nube", nube)
    rep = asyncio.run(a.investigar_desconocidos())
    assert rep == {"investigadas": 1, "datos": 2}, rep
    textos = [x["texto"] for x in m.listar(200)]
    assert any("factura 4471" in t and "$180.50" in t for t in textos)
    assert not any("Orlando" in t for t in textos)  # no estaba en las pruebas: no se guarda como cierto
    assert any("Orlando" in x["texto"] for x in m.cuarentena()), m.cuarentena()
    assert "gmail_leer" in pedidos  # leyo el correo entero, no solo el asunto
    # ya investigada: no se vuelve a buscar hasta dentro de 30 dias
    assert asyncio.run(a.investigar_desconocidos()) == {"investigadas": 0, "datos": 0}


def test_modelo_automatico_y_manual_desde_la_app(entorno):
    """Por defecto Halo elige el modelo; si eliges uno a mano se respeta, y puedes volver a automatico."""
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    p = cfg["proveedores"]["groq"]
    p.update(modelo="openai/gpt-oss-120b", modelo_recomendado="openai/gpt-oss-120b")
    assert p["modelo_auto"] is True
    r = c.put("/config/proveedor/groq", headers=h, json={"modelo": "llama-3.3-70b-versatile"}).json()
    assert r["proveedores"]["groq"]["modelo_auto"] is False and p["modelo"] == "llama-3.3-70b-versatile"
    r = c.put("/config/proveedor/groq", headers=h, json={"modelo_auto": True, "modelo": "otro"}).json()
    assert r["proveedores"]["groq"]["modelo_auto"] is True and p["modelo"] == "openai/gpt-oss-120b"
    o = c.get("/modelos/orden", headers=h).json()
    assert o["general"] and [x["id"] for x in o["general"]] == list(dict.fromkeys(x["id"] for x in o["general"]))
    assert "siguiente" in o["nota"]


def test_cloudflare_con_id_de_cuenta(entorno):
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    assert c.put("/config/proveedor/cloudflare_gratis", headers=h, json={"cuenta_id": "no-es-un-id"}).status_code == 400
    r = c.put("/config/proveedor/cloudflare_gratis", headers=h,
              json={"api_key": "tok", "cuenta_id": "0123456789abcdef0123456789ABCDEF", "confirmo_gratis": True}).json()
    p = cfg["proveedores"]["cloudflare_gratis"]
    assert p["url"] == "https://api.cloudflare.com/client/v4/accounts/0123456789abcdef0123456789abcdef/ai/v1"
    assert r["proveedores"]["cloudflare_gratis"]["listo"]
    # un modelo de pago no se puede elegir a mano en los perfiles gratis
    assert c.put("/config/proveedor/openrouter_gratis", headers=h,
                 json={"modelo": "anthropic/claude-x"}).status_code == 400


def test_grafo_todo_con_evidencia_y_camino_al_usuario(entorno):
    """Cada relacion tiene que estar en su recuerdo; todo nodo llega al usuario; lo que no tiene evidencia se va."""
    import asyncio
    cfg, est, c, _ = entorno
    m, g = est.mem, est.mem.grafo
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}

    async def flujo():
        r1 = await m.agregar("La pediatra Ana Diaz atiende en Clinica Sol desde el 03/02/2027.", "usuario")
        r2 = await m.agregar("El usuario pago la factura de Plomeria Sol el 10/12/2026.", "usuario")
        r3 = await m.agregar("El usuario usa la aplicacion Banco Uno para pagar.", "usuario")
        return r1, r2, r3
    r1, r2, r3 = asyncio.run(flujo())
    g.guardar(r1, {"entidades": [["Ana Diaz", "persona"], ["Clinica Sol", "organizacion"]],
                   "relaciones": [["Ana Diaz", "trabaja_en", "Clinica Sol"]]})   # grupo aparte: no llega al usuario
    g.guardar(r2, {"entidades": [["Plomeria Sol", "organizacion"]], "relaciones": [["Usuario", "pago_a", "Plomeria Sol"]]})
    with m._lock:  # una relacion sin respaldo: su recuerdo no nombra a "Banco Uno"... ni a la clinica
        ids = {e["nombre"]: e["id"] for e in g.lista(100)}
        m.db.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,1)",
                     (ids["Clinica Sol"], "cliente_de", ids["Plomeria Sol"], r2))
        sin_nada = m.db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES "
                                "('banco uno','Banco Uno','organizacion',1,1)").lastrowid
    g.recargar()
    rep = g.verificar_relaciones()
    assert rep["quitadas"] == 1  # "Clinica Sol cliente_de Plomeria Sol" no esta en su recuerdo
    sueltas = {e["nombre"] for e in g.aisladas()}
    assert {"Ana Diaz", "Clinica Sol", "Banco Uno"} <= sueltas and "Plomeria Sol" not in sueltas
    for e in g.aisladas():
        g.conectar_por_menciones(e["id"])  # Banco Uno: se encuentra su recuerdo por el nombre escrito
    assert not g.aisladas()
    assert any(x["recuerdo"] == r3 for x in g.ficha(sin_nada)["relaciones"])  # la evidencia es su recuerdo
    # explorar: fechas de cada nodo, vigencia y si llega al usuario
    x = c.get("/grafo/explorar", headers=h).json()
    ana = next(e for e in x["entidades"] if e["nombre"] == "Ana Diaz")
    assert ana["fechas"] == ["2027-02-03"] and ana["llega"] is True
    assert all("vigente" in r and "recuerdo" in r for r in x["relaciones"])
    # autocompletar, camino y ficha con evidencia
    assert c.get("/grafo/buscar", params={"q": "clini"}, headers=h).json()["entidades"][0]["nombre"] == "Clinica Sol"
    pasos = c.get("/grafo/camino", params={"a": ids["Ana Diaz"], "b": ids["Plomeria Sol"]}, headers=h).json()["pasos"]
    assert pasos and pasos[0]["de"] == "Ana Diaz" and pasos[-1]["evidencia"]
    f = c.get(f"/grafo/entidad/{ids['Ana Diaz']}", headers=h).json()
    assert f["relaciones"][0]["evidencia"].startswith("La pediatra Ana Diaz")
    # editar: la relacion pasa a historia y el nombre se corrige
    rid = next(r["id"] for r in f["relaciones"] if r["tipo"] == "trabaja_en")
    assert c.put(f"/grafo/relacion/{rid}", json={"vigente": False, "hasta": "2027-06-01"}, headers=h).json()["ok"]
    assert c.put(f"/grafo/entidad/{ids['Ana Diaz']}", json={"nombre": "Ana Diaz Perez"}, headers=h).status_code == 200
    f = c.get(f"/grafo/entidad/{ids['Ana Diaz']}", headers=h).json()
    assert f["entidad"]["nombre"] == "Ana Diaz Perez"
    assert next(r for r in f["relaciones"] if r["id"] == rid)["vigente"] == 0
    # combinar dos nodos: las relaciones pasan al que queda
    r = c.post("/grafo/unir", json={"queda": ids["Plomeria Sol"], "otras": [sin_nada]}, headers=h).json()
    assert r["unidas"] == 1 and any(x["recuerdo"] == r3 for x in r["ficha"]["relaciones"])


def test_bandeja_de_recuerdos_por_enlazar(entorno):
    import asyncio
    cfg, est, c, _ = entorno
    m, g = est.mem, est.mem.grafo
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    r1 = asyncio.run(m.agregar("Rosa Marin es la contadora del usuario.", "usuario"))
    g.guardar(r1, {"entidades": [["Rosa Marin", "persona"]], "relaciones": [["Rosa Marin", "contadora_de", "Usuario"]]})
    r2 = asyncio.run(m.agregar("Rosa Marin pidio los papeles de impuestos para el 15/03/2027.", "usuario"))
    pend = c.get("/grafo/por-enlazar", headers=h).json()["recuerdos"]
    fila = next(x for x in pend if x["id"] == r2)
    assert fila["sugerencias"][0]["nombre"] == "Rosa Marin"
    assert c.post(f"/grafo/por-enlazar/{r2}", json={"accion": "enlazar", "entidad": fila["sugerencias"][0]["id"]},
                  headers=h).json()["ok"]
    assert r2 not in [x["id"] for x in c.get("/grafo/por-enlazar", headers=h).json()["recuerdos"]]
    r3 = asyncio.run(m.agregar("Algo suelto sin valor de prueba.", "usuario"))
    assert c.post(f"/grafo/por-enlazar/{r3}", json={"accion": "descartar"}, headers=h).json()["ok"]
    assert r3 not in [x["id"] for x in m.listar(500)]


def test_precisar_relaciones_solo_con_cita_del_recuerdo(entorno, monkeypatch):
    import asyncio
    import json as _json
    cfg, est, c, _ = entorno
    m, g, a = est.mem, est.mem.grafo, est.asistente
    r1 = asyncio.run(m.agregar("Teresa Gil es la pediatra de Clinica Mar desde 2025.", "usuario"))
    r2 = asyncio.run(m.agregar("Banco Azul envio un aviso sobre Tienda Roja.", "usuario"))
    g.guardar(r1, {"entidades": [["Teresa Gil", "persona"], ["Clinica Mar", "organizacion"]],
                   "relaciones": [["Teresa Gil", "relacionado_con", "Clinica Mar"]]})
    g.guardar(r2, {"entidades": [["Banco Azul", "organizacion"], ["Tienda Roja", "organizacion"]],
                   "relaciones": [["Banco Azul", "relacionado_con", "Tienda Roja"]]})
    filas = g.relaciones_genericas()
    i_t = next(i for i, f in enumerate(filas) if f["de"] == "Teresa Gil")
    i_b = 1 - i_t

    async def nube(prompt, *x, **k):
        return _json.dumps({str(i_t): {"tipo": "pediatra_en", "cita": "es la pediatra de Clinica Mar"},
                            str(i_b): {"tipo": "dueno_de", "cita": "Banco Azul compro Tienda Roja"}})  # cita inventada
    monkeypatch.setattr(a, "_completar_nube", nube)
    assert asyncio.run(a.precisar_relaciones()) == 1
    tipos = {(r["de"], r["tipo"]) for r in g.ficha(g.lista(50)[0]["id"])["relaciones"]} | {
        (r["de"], r["tipo"]) for e in g.lista(50) for r in g.ficha(e["id"])["relaciones"]}
    # vocabulario cerrado: "pediatra_en <clinica>" es trabajar ahi (la palabra original va en la etiqueta)
    assert ("Teresa Gil", "trabaja_en") in tipos and ("Banco Azul", "relacionado_con") in tipos
    assert not g.relaciones_genericas()  # las dos quedaron revisadas: no se vuelve a preguntar


def test_relacion_del_hijo_va_al_hijo(entorno):
    import asyncio
    cfg, est, c, _ = entorno
    m, g = est.mem, est.mem.grafo
    asyncio.run(m.agregar("El hijo del usuario se llama Pedro Ruiz Lopez.", "usuario", fijo=True))
    r = asyncio.run(m.agregar("La pediatra del hijo es Marta Gil, de Clinica Mar.", "usuario"))
    g.recargar()
    hijo = g._entidad("Pedro Ruiz Lopez", "persona", 1.0)
    g.guardar(r, {"entidades": [["Marta Gil", "persona"]], "relaciones": [["Marta Gil", "pediatra_de_hijo", "Usuario"]]})
    g.recargar()
    assert g.redirigir_a_familia() == 1
    rels = g.ficha(hijo)["relaciones"]
    assert any(x["de"] == "Marta Gil" and x["tipo"] == "medico_de" for x in rels), rels  # pediatra_de en la etiqueta
    # y lo que propone un modelo hacia el hijo vale si el recuerdo dice "el hijo"
    otra = g._entidad("Clinica Mar", "organizacion", 1.0)
    assert g.conectar_verificada(otra, "atiende_a", hijo, r)


def test_orden_de_modelos_a_mano_por_credito_y_por_inteligencia(entorno):
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    p = cfg["proveedores"]
    p["groq"].update(api_key="g", modelo="openai/gpt-oss-120b")
    p["gemini"].update(api_key="k", modelo="gemini-3.6-flash")
    a = est.asistente
    base = a._orden_con_cuota("normal", "telefono")
    assert base.index("groq") < base.index("gemini")
    # a mano: el usuario pone Gemini primero
    r = c.put("/modelos/orden", json={"orden": ["gemini", "groq"]}, headers=h).json()
    assert r["manual"] and r["criterio"] == "manual" and [x["id"] for x in r["general"]][:2] == ["gemini", "groq"]
    assert a._orden_con_cuota("normal", "telefono")[:2] == ["gemini", "groq"]
    # tus datos siguen sin ir a los que entrenan (el orden no cambia quien puede verlos)
    assert all(x not in a._orden_con_cuota("personal", "telefono") for x in ("mistral_gratis", "openai_gratis"))
    # por credito: el local (sin limite) primero
    r = c.put("/modelos/orden", json={"criterio": "credito"}, headers=h).json()
    primero = r["general"][0]
    assert cfg["proveedores"][primero["id"]]["tipo"] == "ollama" and primero["credito_texto"] == "local: sin limite"
    # por inteligencia: el modelo grande de la nube antes que el local
    r = c.put("/modelos/orden", json={"criterio": "inteligencia"}, headers=h).json()
    ids = [x["id"] for x in r["general"]]
    assert ids.index("groq") < ids.index("local") and r["general"][0]["inteligencia"] >= r["general"][-1]["inteligencia"]
    # automatico otra vez
    r = c.put("/modelos/orden", json={"criterio": "auto"}, headers=h).json()
    assert not r["manual"] and a._orden_con_cuota("normal", "telefono") == base


def test_sesiones_avisa_si_whatsapp_pide_qr(entorno):
    cfg, est, c, _ = entorno
    tok = cfg["servidor"]["token"]

    class Falso:
        def __init__(self, e):
            self.conf, self._e = {"activo": True}, e

        async def estado(self):
            return {"estado": self._e}

    est.whatsapp, est.discord = Falso("esperando_qr"), Falso("vinculado")
    r = c.get(f"/sesiones?token={tok}").json()
    assert r["whatsapp"]["caducado"] is True and r["discord"]["caducado"] is False
    est.discord.conf["activo"] = False
    assert "discord" not in c.get(f"/sesiones?token={tok}").json()


def test_arreglar_memoria_conserva_el_origen(entorno):
    cfg, est, c, _ = entorno
    i = asyncio.run(est.mem.agregar("En la nota el usuario quiere estudiar una maestria en Springfield.", "keep"))
    j = asyncio.run(est.mem.agregar("Springfield Tools abre de 9 a 5 todos los dias del ano.", "keep"))
    k = asyncio.run(est.mem.agregar("Ramiro Lopez trabaja en Springfield Tools como gerente.", "keep"))
    tok = cfg["servidor"]["token"]
    r = c.post(f"/interno/memoria/arreglar?token={tok}", json={
        "editar": [{"id": i, "texto": "En una nota de Keep, el usuario anoto que queria estudiar una maestria en Springfield."}],
        "borrar": [j], "por_confirmar": [k], "motivo": "prueba"}).json()
    assert r["editados"] == [i] and r["borrados"] == [j] and r["por_confirmar"] == [k]
    f = est.mem.db.execute("SELECT origen, texto FROM recuerdos WHERE id=?", (i,)).fetchone()
    assert f["origen"] == "keep" and f["texto"].startswith("En una nota de Keep")


def test_salud_de_modelos_responde(entorno):
    cfg, _, c, _ = entorno
    r = c.get("/salud/modelos", headers={"Authorization": f"Bearer {cfg['servidor']['token']}"})
    assert r.status_code == 200
    assert "tope_fondo" in r.json() and "usados" in r.json()["tope_fondo"]


def test_confirmar_facturacion_de_gemini(entorno):
    cfg, _, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    assert c.put("/config/proveedor/gemini", json={"facturacion_confirmada": "si"}, headers=h).status_code == 400
    assert c.put("/config/proveedor/gemini", json={"facturacion_confirmada": True}, headers=h).status_code == 200
    assert cfg["proveedores"]["gemini"]["facturacion_confirmada"] is True
    c.put("/config/proveedor/gemini", json={"api_key": "otra-clave-de-prueba"}, headers=h)
    assert cfg["proveedores"]["gemini"]["facturacion_confirmada"] is False  # otra clave: hay que reconfirmar
    r = c.get("/uso-modelos", headers=h).json()
    assert "estimado" in r and "claude_pro_usos_30d" in r["estimado"]


def test_chequeo_general_responde(entorno):
    cfg, _, c, _ = entorno
    r = c.get("/interno/armonia", headers={"Authorization": f"Bearer {cfg['servidor']['token']}"})
    assert r.status_code == 200
    d = r.json()
    nombres = {x["nombre"] for x in d["checks"]}
    assert "bd: integridad" in nombres and "privacidad: tus datos solo a modelos que no entrenan" in nombres
    assert not [x for x in d["checks"] if "no se pudo revisar" in x["detalle"]], d["checks"]


def test_pregunta_de_prueba_no_se_guarda(entorno):
    cfg, est, c, _ = entorno
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "pregunta", "id": "p1", "texto": "hola, como estas", "origen": "prueba"}))
        ev = recibir_hasta_fin(ws)
        assert ev[-1]["t"] == "fin"
    assert est.mem.historial(10) == []  # medir rapidez no ensucia tu historial


def test_si_falla_el_ultimo_de_la_lista_contesta_el_local(monkeypatch):
    """Gemini se queda sin contestar y su hermano entra en pausa con el: responde el modelo de la PC, no un error."""
    from cerebro import proveedores
    from cerebro.asistente import Asistente
    llamadas = []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        llamadas.append(p["nombre"])
        if p["tipo"] != "ollama":
            raise proveedores.ErrorProveedor("no contesto a tiempo (timeout)")
        yield "hola"

    monkeypatch.setattr(proveedores, "responder", responder)
    def pausar(n, e):
        proveedores._PAUSA[n] = time.monotonic() + 60
        return 60
    monkeypatch.setattr(proveedores, "pausar_si_toca", pausar)
    activos = {"gemini": {"nombre": "gemini", "tipo": "openai", "url": "g"},
               "gemini_2": {"nombre": "gemini_2", "tipo": "openai", "url": "g"},
               "local": {"nombre": "local", "tipo": "ollama"}}
    a = Asistente.__new__(Asistente)
    a.cfg = type("C", (), {"__getitem__": lambda s, k: {"modelo": {"temperatura": 0.3}}[k],
                           "proveedores_activos": lambda s: activos})()
    a._alternativas = ["gemini_2"]
    a.herramientas = None
    a._tokens = lambda: 100

    async def todo():
        return [t async for t in a._con_respaldo("gemini", activos["gemini"], [], None, False)]

    try:
        out = asyncio.run(todo())
    finally:
        for k in ("gemini", "gemini_2"):
            proveedores._PAUSA.pop(k, None)
    assert "hola" in out and llamadas == ["gemini", "local"]


def test_respuesta_vacia_pasa_al_siguiente(monkeypatch):
    """Un modelo gratis que contesta 200 sin texto cuenta como fallo: responde el siguiente, no una disculpa."""
    from cerebro import proveedores
    from cerebro.asistente import Asistente
    llamadas = []

    async def responder(p, mensajes, foto, tokens, temp, herramientas=None):
        llamadas.append(p["nombre"])
        if p["nombre"] == "nube":
            return
            yield  # noqa
        yield "Gabo"

    monkeypatch.setattr(proveedores, "responder", responder)
    activos = {"nube": {"nombre": "nube", "tipo": "openai", "url": "c"},
               "local": {"nombre": "local", "tipo": "ollama"}}
    a = Asistente.__new__(Asistente)
    a.cfg = type("C", (), {"__getitem__": lambda s, k: {"modelo": {"temperatura": 0.3}}[k],
                           "proveedores_activos": lambda s: activos})()
    a._alternativas = []
    a.herramientas = None
    a._tokens = lambda: 100

    async def todo():
        return [t async for t in a._con_respaldo("nube", activos["nube"], [], None, False)]

    try:
        out = asyncio.run(todo())
    finally:
        proveedores._PAUSA.pop("nube", None)
        proveedores._FALLOS.pop("nube", None)
    assert "Gabo" in out and llamadas == ["nube", "local"]


def test_cuarentena_guarda_su_fuente_y_se_puede_rescatar(tmp_path):
    """Lo rechazado queda con su fuente: con reglas nuevas se revisa sin reimportar, y solo se guarda lo que el
    usuario elige."""
    from cerebro.embeddings import Embeddings
    from cerebro.memoria import Memoria
    m = Memoria(tmp_path, Embeddings("prueba:hash"))
    fuente = "Ramiro escribio el 03/05/2026 que la reunion es en Springfield."
    assert asyncio.run(m.agregar("Ramiro dijo que la reunion es el 09/09/2026.", "fuente", fuente=fuente)) is None
    fila = m.db.execute("SELECT id, fuente FROM cuarentena").fetchone()
    assert fila["fuente"] == fuente
    assert m.reevaluar_cuarentena() == []  # con las reglas de hoy sigue sin respaldo: no se ofrece
    # una entrada que hoy si pasaria (p. ej. tras arreglar una regla)
    m.db.execute("INSERT INTO cuarentena (ts, texto, origen, motivo, fuente) VALUES (1, ?, 'fuente', 'x', ?)",
                 ("Ramiro escribio el 03/05/2026 sobre la reunion en Springfield.", fuente))
    r = m.reevaluar_cuarentena()
    assert len(r) == 1 and "03/05/2026" in r[0]["texto"]
    assert asyncio.run(m.rescatar_cuarentena([r[0]["id"]])) == 1
    assert m.db.execute("SELECT count(*) FROM cuarentena WHERE id=?", (r[0]["id"],)).fetchone()[0] == 0


def test_estado_nuevo_cierra_el_anterior_sin_borrarlo(tmp_path):
    """Donde trabaja cambia: el dato nuevo queda vigente y el viejo como historia (nada se borra)."""
    from cerebro import reglas
    from cerebro.embeddings import Embeddings
    from cerebro.memoria import Memoria
    assert reglas.clase_de("El usuario trabaja como cajero en Acme.") == "estado"
    assert reglas.clase_de("El 07/12/2026 el usuario firmó el contrato.") == "episodio"
    assert reglas.clase_de("La renta mensual es de $1,450 y la paga cada mes.") == "estado"
    assert reglas.clase_de("El usuario es alérgico a la penicilina.") == "hecho"
    m = Memoria(tmp_path, Embeddings("prueba:hash"))
    m.agregar_sync = lambda *a, **k: asyncio.run(m.agregar(*a, **k))
    fuente = "Ramiro: el usuario trabaja como cajero en Acme Springfield. Luego: trabaja como gerente en Acme Springfield."
    viejo = m.agregar_sync("El usuario trabaja como cajero en Acme Springfield.", "fuente", fuente=fuente)
    # el indice de prueba no garantiza similitud semantica: se simula el caso "parecido con un dato distinto"
    m._similares = lambda v, k: [(viejo, 0.95)]
    nuevo = m.agregar_sync("El usuario trabaja como gerente en Acme Springfield.", "fuente", fuente=fuente)
    assert nuevo and nuevo != viejo
    f = m.db.execute("SELECT vigente_hasta, texto FROM recuerdos WHERE id=?", (viejo,)).fetchone()
    assert f["vigente_hasta"] is not None and "cajero" in f["texto"]  # sigue ahi, como historia
    assert m.db.execute("SELECT vigente_hasta FROM recuerdos WHERE id=?", (nuevo,)).fetchone()[0] is None


def test_busqueda_no_espera_a_una_escritura_larga(tmp_path):
    """La busqueda lee por su propia conexion: aunque una escritura tenga el lock de guardar, contesta."""
    import threading
    import time as _t
    from cerebro.embeddings import Embeddings
    from cerebro.memoria import Memoria
    m = Memoria(tmp_path, Embeddings("prueba:hash"))
    asyncio.run(m.agregar("Ramiro vive en Springfield y trabaja en la planta.", "usuario"))
    soltar = threading.Event()

    def escritura_larga():
        with m._lock:
            soltar.wait(5)
    hilo = threading.Thread(target=escritura_larga)
    hilo.start()
    _t.sleep(0.1)
    try:
        # el indice en RAM tambien usa el lock: se prueba la parte de base (palabras y grafo) por la conexion de lectura
        with m._lock_lectura:
            ids = m._palabras("Ramiro Springfield", 5, db=m.db_lectura)
        assert ids
    finally:
        soltar.set()
        hilo.join()


def test_lo_que_ya_esta_en_memoria_no_se_busca_en_internet(entorno, monkeypatch):
    cfg, est, c, _ = entorno
    vistos = []

    async def falso_ejecutar(nombre, args):
        vistos.append((nombre, args))
        return "Resultados de internet:\n1. nada"

    monkeypatch.setattr(est.herramientas, "ejecutar", falso_ejecutar)
    asyncio.run(est.mem.agregar("El usuario trabaja en Acme Trading, cuya oficina queda en 742 Evergreen, "
                                "Springfield.", "usuario"))
    PEDIDOS.clear()
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "pregunta", "id": "1", "texto": "¿Dónde queda la oficina de mi trabajo?",
                                 "proveedor": "rapido"}))
        recibir_hasta_fin(ws)
    assert vistos == []
    assert not PEDIDOS[0].get("tools")
    assert "742 Evergreen" in json.dumps(PEDIDOS[0]["messages"], ensure_ascii=False)

import io
import json
import sys
import time
import zipfile

import pytest
from test_cerebro import entorno  # noqa: F401

from cerebro.apps_lentes import AppsLentes, ErrorApp, analizar

RELOJ = "-- frame.camera en un comentario no cuenta\nframe.display.text('hola',1,1)\nwhile true do frame.sleep(1) end\n"


def _zip(**archivos):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in archivos.items():
            z.writestr(n.replace("__", "/"), t)
    return b.getvalue()


def _zip_d(d):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in d.items():
            z.writestr(n, t)
    return b.getvalue()


def test_permisos_salen_del_codigo():
    assert analizar({"main.lua": RELOJ.encode()})["permisos"] == []
    a = analizar({"main.lua": b"local data = require('data.min')\nframe.camera.capture()\nframe.microphone.start()"})
    assert {"camara", "microfono", "bluetooth"} <= set(a["permisos"]) and a["libs"] == ["data"] and a["espera_programa"]
    # armar el nombre en partes no esconde nada: se piden todos
    assert len(analizar({"main.lua": b"frame['cam'..'era'].capture()"})["permisos"]) == 7
    assert analizar({"main.lua": b"local f = frame\nf.camera.capture()"})["disimula"]


def test_instalar_activar_quitar_y_recuperar(tmp_path):
    a = AppsLentes(tmp_path)
    f = a.importar("mi_reloj.lua", RELOJ.encode())
    assert f["id"] == "mi-reloj" and f["entrada"] == "main.lua" and not f["activa"]  # entra apagada
    assert a.cambiar("mi-reloj", {"activa": True})["activa"]
    # si su codigo cambia y pide la camara, se apaga hasta que se acepte
    f = a.guardar_codigo("mi-reloj", "main.lua", RELOJ + "\nframe.camera.capture()")
    assert not f["activa"] and f["cambio_permisos"] and f["permisos"][0]["nuevo"]
    assert a.cambiar("mi-reloj", {"activa": True})["activa"]
    q = a.quitar("mi-reloj")
    assert not a.lista()["apps"] and a.lista()["quitadas"][0]["id"] == q
    f = a.recuperar(q)
    assert f["id"] == "mi-reloj" and not f["activa"] and "camera" in a.codigo("mi-reloj", "main.lua")


def test_exportar_e_importar_da_lo_mismo(tmp_path):
    a = AppsLentes(tmp_path / "yo")
    a.crear("Contador de Toques")
    a.cambiar("contador-de-toques", {"autor": "Ana", "licencia": "MIT", "version": "1.2"})
    nombre, datos = a.exportar("contador-de-toques")
    assert nombre == "contador-de-toques-1.2.haloapp"
    z = zipfile.ZipFile(io.BytesIO(datos))
    assert {"app.json", "main.lua", "run.py", "README.md"} <= set(z.namelist())
    compile(z.read("run.py"), "run.py", "exec")
    otro = AppsLentes(tmp_path / "otro")
    f = otro.importar(nombre, datos)
    assert (f["nombre"], f["autor"], f["licencia"], f["version"], f["activa"]) == ("Contador de Toques", "Ana", "MIT", "1.2", False)
    assert otro.codigo(f["id"], "main.lua") == a.codigo("contador-de-toques", "main.lua")


def test_carpeta_a_mano(tmp_path):
    import os
    a = AppsLentes(tmp_path)
    (a.raiz / "Mi App Nueva").mkdir(parents=True)
    (a.raiz / "Mi App Nueva" / "main.lua").write_text(RELOJ)
    suelto = a.raiz / "brujula.lua"
    suelto.write_text(RELOJ)
    os.utime(suelto, (time.time() - 60,) * 2)
    ids = {x["id"] for x in a.lista()["apps"]}
    assert ids == {"mi-app-nueva", "brujula"} and not suelto.exists() and (a.raiz / "_agregados" / "brujula.lua").exists()


def test_paquete_con_varias_apps_deja_elegir(tmp_path):
    a = AppsLentes(tmp_path)
    datos = _zip_d({"r/LICENSE": "MIT License", "r/uno/main.lua": "local v=require('vista')\n" + RELOJ,
                    "r/uno/vista.lua": "local M={}\nfunction M.x() frame.display.show() end\nreturn M\n",
                    "r/dos_app.lua": RELOJ, "r/host.py": "import os"})
    r = a.importar("repo.zip", datos)
    assert {c["ruta"] for c in r["elegir"]} == {"r/uno/main.lua", "r/dos_app.lua"} and not a.lista()["apps"]
    f = a.importar("repo.zip", datos, ruta="r/uno/main.lua")
    assert set(f["archivos"]) == {"main.lua", "vista.lua"} and f["licencia"] == "MIT" and f["nombre"] == "uno"


def test_paquetes_malos_no_entran(tmp_path):
    a = AppsLentes(tmp_path / "x")
    a.importar("ok.zip", _zip_d({"main.lua": RELOJ, "../../fuera.lua": "x", "C:/m.lua": "x", "virus.exe": "x"}))
    assert not (tmp_path / "fuera.lua").exists() and a.ficha("ok")["archivos"] == ["main.lua"]
    for n, d in (("a.zip", b"no soy zip"), ("b.zip", _zip_d({"host.py": "print(1)"})), ("c.lua", b"\x00\x01")):
        with pytest.raises(ErrorApp):
            a.importar(n, d)
    for malo in ("../x", "", "_quitadas", "OK"):
        with pytest.raises(ErrorApp):
            a.ficha(malo)
    with pytest.raises(ErrorApp):
        a.guardar_codigo("ok", "../otra/main.lua", "x")


def test_api_y_correr(entorno, monkeypatch, tmp_path):
    cfg, est, c, _ = entorno
    h = {"Authorization": "Bearer " + cfg["servidor"]["token"]}
    assert c.get("/lentes/apps").status_code == 401
    f = c.post("/lentes/apps/nueva", headers=h, json={"nombre": "Prueba"}).json()
    assert c.post("/lentes/apps/prueba/correr", headers=h).status_code == 400  # apagada no corre
    assert c.post("/lentes/apps/prueba", headers=h, json={"activa": True}).json()["activa"]
    falso = tmp_path / "falso.py"  # hace de emulador: contesta a un toque
    falso.write_text("import sys,json\nprint(json.dumps({'t':'listo'}),flush=True)\nfor l in sys.stdin:\n"
                     "    d=json.loads(l)\n    if d['t']=='salir': break\n"
                     "    print(json.dumps({'t':'cuadro','png':d.get('tipo','')}),flush=True)\n")
    monkeypatch.setattr(est.apps, "_orden", lambda: [sys.executable, str(falso)])

    def hasta(ws, tipo, si=lambda d: True):
        for _ in range(60):
            d = json.loads(ws.receive_text())
            if d["t"] == tipo and si(d):
                return d
        raise AssertionError(tipo)
    with c.websocket_connect("/emulador/ws") as ws:
        ws.send_text(json.dumps({"t": "apps_lista"}))
        assert hasta(ws, "apps_lista")["apps"][0]["id"] == f["id"]
        ws.send_text(json.dumps({"t": "app_correr", "id": "prueba"}))
        hasta(ws, "app_estado", lambda d: d["corriendo"] == "prueba" and not d["aviso"])
        ws.send_text(json.dumps({"t": "app_evento", "tipo": "largo"}))
        assert hasta(ws, "app_cuadro")["png"] == "largo"
        ws.send_text(json.dumps({"t": "app_parar"}))
        assert hasta(ws, "app_estado", lambda d: d["corriendo"] is None)
        ws.send_text(json.dumps({"t": "app_correr", "id": "no-existe"}))
        assert "no está instalada" in hasta(ws, "aviso")["texto"]
    r = c.get("/lentes/apps/prueba/exportar", params={"token": cfg["servidor"]["token"]})
    assert r.status_code == 200 and "prueba-1.0.0.haloapp" in r.headers["content-disposition"]
    assert c.request("DELETE", "/lentes/apps/prueba", headers=h).json()["quitada"].startswith("prueba--")


def test_las_apps_que_vienen_con_halo(entorno):
    import base64
    cfg, est, c, _ = entorno
    h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
    lista = c.get("/lentes/apps", headers=h).json()["apps"]
    assert [a["id"] for a in lista[:2]] == ["halo.subtitulos", "halo.casa"] and not lista[0]["activa"]
    propia = c.post("/lentes/apps/nueva", headers=h, json={"nombre": "Prueba"}).json()
    assert set(propia) <= set(lista[0])  # los mismos campos: la app del celular las pinta igual
    assert c.post("/lentes/apps/halo.subtitulos", headers=h, json={"activa": True}).json()["activa"] and est.subtitulos.activa
    assert not c.post("/lentes/apps/halo.subtitulos", headers=h, json={"activa": False}).json()["activa"]
    assert c.post("/lentes/apps/halo.subtitulos/correr", headers=h).json()["activa"]
    r = c.post("/lentes/apps/halo.casa", headers=h, json={"activa": True})
    assert r.status_code == 400 and "lentes virtuales" in r.text
    est.emulador.celular["conectado"], est.emulador.ultimo_cuadro = True, base64.b64encode(b"x").decode()
    assert c.post("/lentes/apps/halo.casa", headers=h, json={"activa": True}).json()["activa"] and est.casa.recorrido
    assert not c.post("/lentes/apps/halo.casa", headers=h, json={"activa": False}).json()["activa"]
    for r in (c.request("DELETE", "/lentes/apps/halo.casa", headers=h), c.get("/lentes/apps/halo.casa/codigo", headers=h),
              c.post("/lentes/apps/halo.nada", headers=h, json={"activa": True})):
        assert r.status_code == 400

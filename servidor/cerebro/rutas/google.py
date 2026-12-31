"""La cuenta de Google."""
from __future__ import annotations

from html import escape
from urllib.parse import urlencode

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from ..google_cuenta import ErrorGoogle


def montar(estado) -> APIRouter:
    r = APIRouter()

    @r.get("/google", response_class=HTMLResponse)
    async def google_pagina(ok: str = "", error: str = ""):
        e = estado.google.estado()
        if e["conectada"]:
            cuerpo = (f"<p class=ok>Conectada: <b>{escape(e['correo'] or 'tu cuenta')}</b>. Halo ya puede revisar tu correo, "
                      "crear borradores, ver y agendar en tu calendario y leer tu Drive.</p>"
                      "<form method=post action=/google/desconectar><button>Desconectar</button></form>")
        elif e["cliente"]:
            cuerpo = ("<p>Paso 2: entra con tu Gmail personal y acepta los permisos.</p>"
                      "<p><a class=boton href=/google/conectar>Conectar mi cuenta de Google</a></p>"
                      "<p>O desde el telefono: app Halo &gt; Ajustes &gt; Cuentas de Google &gt; "
                      "Conectar con la cuenta de este telefono.</p>"
                      "<p class=nota>Google puede mostrar \"Google no verifico esta app\": es tu propia app. "
                      "Toca <i>Configuracion avanzada</i> y luego <i>Ir a Halo Stack</i>.</p>")
        else:
            cuerpo = ("<p>Paso 1: pega aqui el contenido del archivo JSON del cliente OAuth "
                      "(tipo <i>App de escritorio</i>) de tu proyecto de Google Cloud.</p>"
                      "<textarea id=j rows=8 style='width:100%'></textarea><br>"
                      "<button onclick=\"fetch('/google/cliente',{method:'POST',headers:{'Content-Type':"
                      "'application/json'},body:document.getElementById('j').value}).then(r=>r.ok?location.reload():"
                      "r.json().then(d=>alert(d.detail)))\">Guardar</button>")
        # llegan en la direccion y cualquiera puede armarla: sin escapar, un enlace corria codigo aqui y se llevaba el token
        aviso = f"<p class=ok>{escape(ok)}</p>" if ok else (f"<p class=err>{escape(error)}</p>" if error else "")
        return HTMLResponse(f"""<!doctype html><meta charset=utf-8><title>Google - Halo Stack</title>
<style>body{{font-family:system-ui;max-width:640px;margin:40px auto;padding:0 16px;background:#111;color:#eee}}
.ok{{color:#7ee787}}.err{{color:#ff7b72}}.nota{{color:#aaa;font-size:14px}}
.boton,button{{display:inline-block;background:#2f81f7;color:#fff;padding:10px 18px;border-radius:8px;
border:0;text-decoration:none;font-size:16px;cursor:pointer}}</style>
<h2>Halo Stack + Google</h2>{aviso}{cuerpo}""")

    @r.post("/google/cliente")
    async def google_cliente(datos: dict = Body(...)):
        try:
            estado.google.guardar_cliente(datos)
        except ErrorGoogle as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @r.get("/google/conectar")
    async def google_conectar():
        try:
            return RedirectResponse(estado.google.url_autorizacion())
        except ErrorGoogle as e:
            return RedirectResponse("/google?" + urlencode({"error": str(e)}))

    @r.get("/google/callback")
    async def google_callback(code: str = "", state: str = "", error: str = ""):
        if error or not code:
            return RedirectResponse("/google?" + urlencode({"error": f"Google: {error or 'sin codigo'}"}))
        try:
            await estado.google.completar(code, state)
        except ErrorGoogle as e:
            return RedirectResponse("/google?" + urlencode({"error": str(e)}))
        return RedirectResponse("/google?" + urlencode({"ok": "Listo, cuenta conectada."}))

    @r.post("/google/desconectar")
    async def google_desconectar():
        estado.google.desconectar()
        return RedirectResponse("/google", status_code=303)

    @r.post("/google/codigo")
    async def google_codigo(datos: dict = Body(...)):
        # El telefono (ya vinculado, con token) manda el codigo de la cuenta de Google que tiene iniciada
        try:
            await estado.google.completar_desde_telefono(str(datos.get("codigo", "")), datos.get("correo"))
        except ErrorGoogle as e:
            raise HTTPException(400, str(e))
        return estado.google.estado()

    @r.post("/google/desconectar_app")
    async def google_desconectar_app():
        estado.google.desconectar()
        return estado.google.estado()

    @r.get("/google/estado")
    async def google_estado():
        return {**estado.google.estado(),
                "herramientas": [e["function"]["name"] for e in estado.herramientas.esquemas()]}

    return r

"""WhatsApp vinculado por QR (solo lectura desde aqui)."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import HTMLResponse, Response

from ..whatsapp import ErrorWhatsApp


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ WhatsApp (navegador propio en la PC)
    @r.get("/whatsapp", response_class=HTMLResponse)
    async def whatsapp_pagina():
        return HTMLResponse("""<!doctype html><html><head><meta charset="utf-8"><title>Halo Stack - WhatsApp</title>
<style>body{font-family:system-ui;background:#111;color:#eee;text-align:center;padding:24px}
img{background:#fff;padding:12px;border-radius:12px;max-width:320px}button,input{font-size:18px;padding:10px;margin:6px}
.ok{color:#5f5}</style></head><body><h2>WhatsApp para Halo Stack</h2>
<p id="e">Abriendo el navegador propio del asistente...</p><div id="q"></div>
<p>En tu telefono: <b>WhatsApp &gt; Dispositivos vinculados &gt; Vincular un dispositivo</b> y escanea el codigo.</p>
<p>O sin escanear: tu numero (con codigo de pais) <input id="n" placeholder="13055551234">
<button onclick="cod()">Darme un codigo</button></p><p id="c"></p>
<script>
async function cod(){document.getElementById('c').textContent='Pidiendo codigo...';
 const r=await fetch('/whatsapp/codigo',{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify({numero:document.getElementById('n').value})}).then(r=>r.json());
 document.getElementById('c').textContent=r.codigo?('Escribe este codigo en WhatsApp > Dispositivos vinculados > Vincular con numero: '+r.codigo):(r.error||'error');}
async function ver(){try{const r=await fetch('/whatsapp/estado').then(r=>r.json());const e=document.getElementById('e');
 if(r.estado==='vinculado'){e.innerHTML='<b class=ok>Listo: tu WhatsApp quedo vinculado al asistente.</b>';document.getElementById('q').innerHTML='';return;}
 if(r.estado==='esperando_qr'){e.textContent='Escanea este codigo:';document.getElementById('q').innerHTML='<img src="/whatsapp/qr.png?'+Date.now()+'">';}
 else{e.textContent='Estado: '+r.estado+(r.error?(' - '+r.error):'');}}catch(x){}
 setTimeout(ver,4000);}
fetch('/whatsapp/iniciar',{method:'POST'}).then(()=>ver());
</script></body></html>""")

    @r.post("/whatsapp/iniciar")
    async def whatsapp_iniciar():
        try:
            await estado.whatsapp.iniciar()
        except Exception as e:
            estado.whatsapp.ultimo_error = str(e)
            return {"ok": False, "error": str(e)[:300]}
        cfg.datos.setdefault("whatsapp", {})["activo"] = True  # desde ahora arranca solo con la PC
        cfg.guardar()
        return {"ok": True}

    @r.get("/whatsapp/estado")
    async def whatsapp_estado():
        return await estado.whatsapp.estado()

    @r.get("/whatsapp/qr.png")
    async def whatsapp_qr():
        img = await estado.whatsapp.qr()
        if not img:
            raise HTTPException(404, "no hay codigo QR (ya vinculado o cargando)")
        return Response(img, media_type="image/png", headers={"Cache-Control": "no-store"})

    @r.post("/whatsapp/codigo")
    async def whatsapp_codigo(datos: dict = Body(...)):
        try:
            return {"codigo": await estado.whatsapp.codigo_con_numero(str(datos.get("numero", "")))}
        except Exception as e:
            return {"error": str(e)[:200]}

    @r.get("/whatsapp/pantalla.jpg")
    async def whatsapp_pantalla():
        return Response(await estado.whatsapp.pantalla(), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})

    @r.get("/whatsapp/diagnostico")
    async def whatsapp_diagnostico():
        return await estado.whatsapp.diagnostico()

    @r.get("/whatsapp/chats")
    async def whatsapp_chats(sin_leer: bool = False):
        try:
            return {"chats": await estado.whatsapp.chats(sin_leer)}
        except ErrorWhatsApp as e:
            raise HTTPException(409, str(e))

    @r.get("/whatsapp/chat")
    async def whatsapp_chat(nombre: str, n: int = 20):
        try:
            return await estado.whatsapp.leer(nombre, min(n, 60))
        except ErrorWhatsApp as e:
            raise HTTPException(409, str(e))

    return r

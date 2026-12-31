"""Discord vinculado por QR (solo lectura)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, Response


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ Discord (tu cuenta, en el navegador oculto)
    @r.get("/discord", response_class=HTMLResponse)
    async def discord_pagina():
        return HTMLResponse("""<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Halo Stack - Discord</title>
<style>body{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:640px;margin:40px auto;padding:0 16px}
img{background:#fff;padding:12px;border-radius:8px}.ok{color:#5f5}</style></head><body><h2>Discord para Halo Stack</h2>
<p>Tu Discord se abre en el navegador oculto del asistente (el mismo de WhatsApp), solo para leer.</p>
<p>En tu telefono: <b>Discord &gt; tu perfil &gt; Ajustes &gt; Escanear codigo QR</b> y escanea este codigo.</p>
<div id="e">Abriendo Discord...</div><div id="q"></div>
<script>
async function ver(){try{const r=await fetch('/discord/estado').then(r=>r.json());const e=document.getElementById('e');
 if(r.estado==='vinculado'){e.innerHTML='<b class=ok>Listo: tu Discord quedo vinculado al asistente.</b>';document.getElementById('q').innerHTML='';return;}
 if(r.estado==='esperando_qr'){e.textContent='Escanea este codigo (se renueva solo):';document.getElementById('q').innerHTML='<img src="/discord/qr.png?'+Date.now()+'">';}
 else{e.textContent='Cargando... '+(r.detalle||r.error||'');}}catch(x){}
 setTimeout(ver,4000);}
fetch('/discord/iniciar',{method:'POST'}).then(()=>ver());
</script></body></html>""")

    @r.post("/discord/iniciar")
    async def discord_iniciar():
        try:
            await estado.discord.iniciar()
        except Exception as e:
            estado.discord.ultimo_error = str(e)
            return {"ok": False, "error": str(e)[:300]}
        d = cfg.datos.setdefault("discord", {})
        d.pop("token", None)  # el bot de antes ya no se usa
        d["activo"] = True  # desde ahora arranca solo con la PC
        cfg.guardar()
        return {"ok": True}

    @r.get("/discord/estado")
    async def discord_estado():
        return await estado.discord.estado()

    @r.get("/discord/qr.png")
    async def discord_qr():
        img = await estado.discord.qr()
        if not img:
            raise HTTPException(404, "no hay codigo QR (ya vinculado o cargando)")
        return Response(img, media_type="image/png", headers={"Cache-Control": "no-store"})

    @r.get("/discord/pantalla.jpg")
    async def discord_pantalla():
        return Response(await estado.discord.pantalla(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @r.get("/discord/diagnostico")
    async def discord_diagnostico():
        return await estado.discord.diagnostico()

    @r.get("/discord/probar")
    async def discord_probar(autor: str = "", texto: str = "", servidor: str = "", canal: str = ""):
        """Solo para probar desde esta PC lo mismo que usa el asistente."""
        try:
            if canal:
                return {"texto": await estado.discord.leer(canal, servidor)}
            if autor or texto:
                return {"texto": await estado.discord.buscar(texto, autor, servidor)}
            return {"texto": await estado.discord.resumen()}
        except Exception as e:
            return {"error": f"{e.__class__.__name__}: {e}"}

    return r

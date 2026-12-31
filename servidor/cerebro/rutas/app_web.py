"""La app Android, la version web y como se vincula un telefono."""
from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from .. import version_app


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ app Android
    def _apk():
        ruta = cfg.carpeta / "app" / "HaloStack.apk"
        return ruta if ruta.is_file() else None

    def _version_apk() -> int:
        try:
            return int((cfg.carpeta / "app" / "version.txt").read_text().strip())
        except Exception:
            return 0

    @r.get("/app/version")
    async def app_version():
        return {"version": _version_apk(), "disponible": _apk() is not None}

    @r.post("/app/revisar")
    async def app_revisar():
        """Busca ya en GitHub si hay una app nueva (lo hace solo cada 3 horas)."""
        try:
            nueva = await version_app.revisar(cfg, estado.avisar)
        except Exception as e:
            return {"version": _version_apk(), "nueva": None, "error": str(e)[:200]}
        return {"version": _version_apk(), "nueva": nueva}

    @r.get("/app/HaloStack.apk")
    async def app_apk():
        ruta = _apk()
        if not ruta:
            raise HTTPException(404, "todavia no hay APK en la PC")
        return FileResponse(ruta, media_type="application/vnd.android.package-archive",
                            filename=f"HaloStack-{_version_apk()}.apk")

    @r.get("/app", response_class=HTMLResponse)
    async def app_pagina():
        v = _version_apk()
        boton = ('<a href="/app/HaloStack.apk" style="display:inline-block;padding:18px 28px;background:#2E7D6B;'
                 'color:#fff;border-radius:14px;font-size:20px;text-decoration:none">Descargar Halo Stack '
                 f'(version {v})</a>') if _apk() else "<p>Todavia no hay APK en la PC.</p>"
        return f"""<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Halo Stack</title>
<body style="font-family:system-ui;text-align:center;padding:40px 16px;background:#111;color:#eee">
<h2>Halo Stack para Android</h2>{boton}
<p style="color:#aaa;margin-top:24px">Al abrir el archivo, Android pedira permiso para instalar apps de esta fuente.</p>
</body></html>"""

    @r.get("/vincular", response_class=HTMLResponse)
    async def vincular():
        from ..red import direcciones, qr_svg

        dirs = direcciones(cfg["servidor"]["puerto"])
        datos = "halostack://vincular?" + urlencode({"u": dirs[0] if dirs else "", "t": cfg["servidor"]["token"]})
        lista = "".join(f"<li><code>{d}</code></li>" for d in dirs) or "<li>Tailscale no esta conectado</li>"
        return f"""<!doctype html><html lang="es"><meta charset="utf-8"><title>Vincular Halo Stack</title>
<body style="font-family:system-ui;max-width:560px;margin:40px auto;text-align:center">
<h2>Vincular tu telefono</h2><p>Con la app <b>Halo Stack</b> ya instalada, apunta la <b>camara normal</b>
del telefono a este codigo y toca el enlace que aparece: la app se abre ya vinculada.<br>
<span style="color:#888">(Tambien sirve: app Halo Stack &rarr; Ajustes &rarr; Escanear codigo.)</span></p>{qr_svg(datos)}<p>Direcciones de esta PC:</p><ul style="list-style:none;padding:0">{lista}</ul>
<p style="color:#888">Token: <code>{cfg["servidor"]["token"]}</code></p></body></html>"""

    @r.get("/vincular/datos")
    async def vincular_datos():
        # solo en la misma PC (el guardia ya lo limita a 127.0.0.1): la web se conecta sola ahi
        return {"token": cfg["servidor"]["token"]}

    # ------------------------------------------------------------------ version web de la app
    carpeta_web = cfg.carpeta / "web"

    @r.get("/web")
    async def web_raiz():
        return RedirectResponse("/web/")

    @r.get("/web/{ruta:path}")
    async def web_archivo(ruta: str):
        base = carpeta_web.resolve()
        destino = (base / (ruta or "index.html")).resolve()
        if not destino.is_relative_to(base) or not destino.is_file():
            destino = base / "index.html"  # rutas internas de la app
        if not destino.is_file():
            return HTMLResponse("<p>La version web todavia no esta instalada. Corre el actualizador.</p>", 404)
        # Flutter no pone huella en los nombres (main.dart.js es igual en cada version): si el navegador lo guarda
        # una semana, sigue con la app vieja. no-cache = siempre pregunta si cambio (si no, no lo vuelve a bajar).
        cache = "no-cache"
        tipos = {".wasm": "application/wasm", ".js": "text/javascript", ".mjs": "text/javascript",
                 ".json": "application/json", ".html": "text/html; charset=utf-8", ".png": "image/png",
                 ".otf": "font/otf", ".ttf": "font/ttf"}  # Windows a veces no sabe el tipo de .wasm
        return FileResponse(destino, media_type=tipos.get(destino.suffix.lower()), headers={"Cache-Control": cache})

    return r

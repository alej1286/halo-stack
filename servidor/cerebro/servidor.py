"""Servidor del cerebro: junta las rutas (carpeta rutas/) y decide quien entra. Solo acepta esta PC y tus dispositivos de
Tailscale, y siempre pide el token de vinculacion."""
from __future__ import annotations

import time
from functools import partial

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .acceso import ip_permitida, pagina_ajena
from .arranque import ciclo_de
from .estado import Estado
from .limites import VERSION
from .rutas import AREAS
from .rutas.comun import token_de
from .tareas import lanzar

__all__ = ["Estado", "crear_app"]


def crear_app(estado: Estado, tareas_fondo: bool = True) -> FastAPI:
    cfg = estado.cfg
    token_ok = partial(token_de, cfg)
    app = FastAPI(title="Halo Stack", version=VERSION, docs_url=None, redoc_url=None, lifespan=ciclo_de(estado, tareas_fondo))

    @app.middleware("http")
    async def _guardia(request: Request, call_next):
        t_inicio = time.perf_counter()
        ip = request.client.host if request.client else ""
        if not ip_permitida(ip, cfg["servidor"].get("acceso", "tailscale")):
            return JSONResponse({"error": "red no permitida"}, status_code=403)
        if pagina_ajena(request.headers):
            return JSONResponse({"error": "pedido de otra pagina"}, status_code=403)
        # /app: descarga de la app Android (solo desde tus dispositivos de Tailscale)
        abiertas = request.url.path in ("/salud", "/app", "/app/version", "/app/HaloStack.apk") or (
            request.url.path in ("/vincular", "/vincular/datos", "/google", "/google/cliente", "/google/conectar", "/google/callback",
                                 "/google/desconectar", "/whatsapp", "/whatsapp/qr.png", "/whatsapp/estado",
                                 "/whatsapp/iniciar", "/whatsapp/codigo", "/whatsapp/pantalla.jpg",
                                 "/whatsapp/diagnostico", "/discord", "/discord/iniciar", "/discord/estado",
                                 "/discord/qr.png", "/discord/pantalla.jpg", "/discord/diagnostico",
                                 "/discord/probar", "/plaid", "/plaid/llaves", "/plaid/estado",
                                 "/plaid/link_token", "/plaid/conectar", "/plaid/quitar", "/emulador")
                             and ip in ("127.0.0.1", "::1", "testclient")) or (
            # enlaces de un solo uso (10 min) para bajar/subir la memoria desde el navegador del telefono
            request.url.path.startswith("/memoria/x/")) or (
            # la version web de la app (archivos publicos; los datos siguen pidiendo token)
            request.url.path == "/web" or request.url.path.startswith("/web/"))
        if not abiertas:
            auth = request.headers.get("authorization", "")
            if not token_ok(auth.removeprefix("Bearer ").strip() or request.query_params.get("token")):
                return JSONResponse({"error": "token invalido"}, status_code=401)
        respuesta = await call_next(request)
        respuesta.headers["x-ms"] = f"{(time.perf_counter() - t_inicio) * 1000:.1f}"  # tiempo en el servidor
        respuesta.headers["x-content-type-options"] = "nosniff"
        respuesta.headers["x-frame-options"] = "SAMEORIGIN"  # otra web no puede esconder una pagina de Halo dentro de la suya
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and respuesta.status_code < 400:
            ruta = request.url.path
            que = ("memoria" if ruta.startswith(("/memorias", "/memoria", "/grafo")) else
                   "config" if ruta.startswith(("/config", "/google")) else
                   "chat" if ruta.startswith(("/llamada", "/historial")) else None)
            if que:  # con la config va la parte publica (sin claves) para refrescar los modelos al instante
                lanzar(estado.avisar(que, **(cfg.publico() if que == "config" else {})))
        return respuesta

    for area in AREAS:
        app.include_router(area.montar(estado))
    return app

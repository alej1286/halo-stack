"""De que cuenta es cada clave o sesion de modelo, averiguado solo.

- Claude Pro: la sesion de Claude Code de cada carpeta (claude-pro, claude-pro-2...) guarda el correo de la cuenta.
- OpenAI: GET /v1/me con la clave devuelve el usuario (correo) y sus organizaciones.
  https://help.openai.com/en/articles/9132009
- Mistral: GET /v1/users/me con la clave devuelve la identidad (correo si lo da, espacio de trabajo, organizacion,
  nombre de la clave). https://docs.mistral.ai/api/endpoint/beta/users
- Google (Gemini) y Groq no dicen de que cuenta es una clave: ahi se avisa que el servicio no lo dice.

Solo lee. El resultado se guarda en config.toml de la PC (campo "cuenta_detectada") y nunca sale de ahi.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import httpx

log = logging.getLogger("cerebro")

SIN_IDENTIDAD = "el servicio no informa de qué cuenta es la clave"


def _claude(carpeta: Path) -> dict:
    if (carpeta / "oauth_token.txt").exists() and (carpeta / "oauth_token.txt").read_text(errors="ignore").strip():
        # conectada con token (claude setup-token): el .claude.json de la carpeta puede ser de una sesion vieja de
        # OTRA cuenta, y el token no puede leer el perfil. Mejor no decir un correo que puede estar mal
        return {"correo": "", "detalle": "conectada con token: Claude no informa el correo de un token"}
    if not (carpeta / ".credentials.json").exists():
        return {"correo": "", "detalle": "sin sesión de Claude iniciada"}
    try:
        datos = json.loads((carpeta / ".claude.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"correo": "", "detalle": "sin sesión de Claude en esta carpeta"}
    o = datos.get("oauthAccount") or {}
    if not o.get("emailAddress"):
        return {"correo": "", "detalle": "sin sesión de Claude iniciada"}
    org = o.get("organizationName") or ""
    return {"correo": o["emailAddress"], "detalle": org}


async def _openai(url: str, clave: str) -> dict:
    async with httpx.AsyncClient(timeout=8) as c:
        r = await c.get(url.rstrip("/") + "/me", headers={"Authorization": f"Bearer {clave}"})
    if r.status_code != 200:
        return {"correo": "", "detalle": f"OpenAI no dijo de quién es la clave ({r.status_code})"}
    d = r.json()
    orgs = [o.get("title") or o.get("name") or "" for o in ((d.get("orgs") or {}).get("data") or [])]
    return {"correo": d.get("email") or "", "detalle": ", ".join(o for o in orgs if o)[:120]}


async def _mistral(url: str, clave: str) -> dict:
    async with httpx.AsyncClient(timeout=8) as c:
        r = await c.get(url.rstrip("/") + "/users/me", headers={"Authorization": f"Bearer {clave}"})
    if r.status_code != 200:
        return {"correo": "", "detalle": f"Mistral no dijo de quién es la clave ({r.status_code})"}
    d = r.json()
    partes = [(d.get(k) or {}).get("name") or "" for k in ("organization", "workspace")]
    if (d.get("api_key") or {}).get("name"):
        partes.append("clave " + d["api_key"]["name"])
    nombre = " ".join(x for x in (d.get("first_name"), d.get("last_name")) if x)
    return {"correo": d.get("email") or nombre, "detalle": " · ".join(x for x in partes if x)[:120]}


async def identificar(p: dict, clave: str, carpeta_claude: Path | None = None) -> dict | None:
    """{"correo", "detalle", "cuando"} o None si este tipo de modelo no tiene cuenta (los locales)."""
    url = (p.get("url") or "").lower()
    try:
        if p.get("tipo") == "claude_code" and carpeta_claude is not None:
            res = _claude(carpeta_claude)
        elif p.get("tipo") == "ollama" or "127.0.0.1" in url or "localhost" in url:
            return None
        elif not clave:
            return None
        elif "api.openai.com" in url:
            res = await _openai(p["url"], clave)
        elif "api.mistral.ai" in url:
            res = await _mistral(p["url"], clave)
        else:
            res = {"correo": "", "detalle": SIN_IDENTIDAD}
    except (httpx.HTTPError, ValueError) as e:
        res = {"correo": "", "detalle": f"No pude preguntar de quién es la clave: {e.__class__.__name__}"}
    return {**res, "cuando": int(time.time())}


async def identificar_todos(cfg) -> int:
    """Revisa todas las claves y sesiones configuradas (al arrancar y al guardar una clave). Devuelve cuantas
    cambiaron."""
    from .proveedores import carpeta_claude_pro

    provs = cfg["proveedores"]
    cambios = 0
    vistas: dict[tuple, dict] = {}
    for nombre, p in provs.items():
        clave = p.get("api_key") or (provs.get(p["clave_de"], {}).get("api_key", "") if p.get("clave_de") else "")
        carpeta = Path(carpeta_claude_pro(p.get("cuenta") or "claude-pro")) if p.get("tipo") == "claude_code" else None
        llave = (p.get("tipo"), p.get("url"), clave, str(carpeta))
        if llave in vistas:  # la misma clave en varios perfiles (gemini, gemini_rapido...): se pregunta una vez
            res = vistas[llave]
        else:
            res = vistas[llave] = await identificar(p, clave, carpeta)
        antes = p.get("cuenta_detectada") or {}
        if res is None:
            if antes:
                p.pop("cuenta_detectada", None)
                cambios += 1
            continue
        if (antes.get("correo"), antes.get("detalle")) != (res["correo"], res["detalle"]):
            p["cuenta_detectada"] = res
            cambios += 1
            log.info("[cuentas] %s: %s", nombre, res["correo"] or res["detalle"])
    if cambios:
        cfg.guardar()
    return cambios


def nombre_cuenta(p: dict) -> str:
    """El correo (o usuario) detectado de la cuenta; vacio si el servicio no lo dice."""
    return (p.get("cuenta_detectada") or {}).get("correo") or ""

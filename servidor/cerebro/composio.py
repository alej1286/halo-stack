"""Composio: mas herramientas para Halo (mil y pico de apps) con tu propia cuenta de composio.dev.

Como funciona:
- Tu API key de Composio se guarda solo en la PC (config.toml, seccion [composio]); nunca va al telefono ni a GitHub.
- Tu exploras el catalogo de apps desde Ajustes y AGREGAS las que quieres. Solo esas existen para los modelos:
  la sesion de Composio se crea con esa lista cerrada (sin apps agregadas, los modelos no ven nada de Composio).
- Cada app se conecta con tu cuenta de esa app (inicias sesion tu, en el enlace que da Composio).
- Los modelos tienen dos herramientas: buscar la herramienta de una app y usarla. Leer va directo; todo lo demas
  (enviar, crear, cambiar, borrar, pagar...) espera tu "si", como siempre.
Lo que pasa por Composio sale por sus servidores: por eso Google y Discord siguen con las conexiones propias de Halo.
"""
from __future__ import annotations

import contextlib
import json
import logging
import re

import httpx

log = logging.getLogger("cerebro")

BASE = "https://backend.composio.dev/api/v3.1"
USUARIO = "halo"  # un solo usuario (tu) dentro de tu proyecto de Composio

# Partes del nombre de una herramienta que dicen que solo lee (lo demas pide tu "si")
_LEE = re.compile(r"(?<=_)(LIST|GET|SEARCH|FIND|FETCH|RETRIEVE|READ|LOOKUP|QUERY|DETECT|DESCRIBE|COUNT|CHECK|VIEW|"
                  r"GEOCODE|AUTOCOMPLETE|COMPUTE|EXPORT|DOWNLOAD)(_|$)")
_ESCRIBE = re.compile(r"(?<=_)(CREATE|SEND|DELETE|REMOVE|UPDATE|EDIT|PATCH|PUT|POST|MARK|MOVE|SHARE|INVITE|PAY|"
                      r"CHARGE|REFUND|TRANSFER|CANCEL|ARCHIVE|UPLOAD|PUBLISH|APPROVE|SUBMIT|BULK|SET|ADD|"
                      r"RUN|EXECUTE|TRIGGER|REPLY|FORWARD|SCHEDULE|BOOK|ORDER|PURCHASE|BUY)(_|$)")


def solo_lee(slug: str) -> bool:
    """Manda el primer verbo del nombre (LIST_PURCHASE_ORDERS lee; CREATE_PURCHASE_RECEIVE cambia). En duda: cambia."""
    s = "_" + str(slug or "").upper()
    lee, escribe = _LEE.search(s), _ESCRIBE.search(s)
    if not lee:
        return False
    return not escribe or lee.start() < escribe.start()


class ErrorComposio(Exception):
    pass


DONDE = ("Halo necesita la API key del PROYECTO (empieza con ak_): en dashboard.composio.dev elige Platform, tu "
         "proyecto, Settings y la pestaña API Keys (o Settings > Project Settings > API Keys). Si no la ves, crea una "
         "con Create API Key; Composio la muestra completa una sola vez.")


def tipo_de_clave(clave: str) -> str:
    """Las otras claves de Composio no sirven aqui: se dice cual se pego y cual hace falta (sin repetir la clave)."""
    if clave.startswith("uak_"):
        return ("Esa es tu clave de usuario de Composio (empieza con uak_), no la del proyecto. " + DONDE)
    if clave.startswith(("oak_", "org_")):
        return ("Esa parece la clave de la organización, no la del proyecto. " + DONDE)
    return ""


class Composio:
    def __init__(self, cfg):
        self.cfg = cfg
        self._sesion: tuple[str, tuple] | None = None  # (id, apps con que se creo)
        self._apps_info: dict[str, dict] = {}
        self._mcp_sesion: str | None = None  # modo Connect: la sesion MCP con Composio
        self._mcp_id = 0
        self._c_sesion: str | None = None  # modo Connect: la sesion de busqueda (se pasa al ejecutar)

    # ------------------------------------------------------------------ configuracion
    @property
    def conf(self) -> dict:
        return self.cfg.datos.setdefault("composio", {})

    @property
    def configurado(self) -> bool:
        return bool(self.conf.get("api_key"))

    @property
    def modo(self) -> str:
        """connect: tu clave personal de Composio Connect (ck_, la de "For You"); proyecto: la de desarrollador (ak_)."""
        return "connect" if str(self.conf.get("api_key") or "").startswith("ck_") else "proyecto"

    @property
    def apps(self) -> list[str]:
        return [str(a) for a in self.conf.get("apps") or []]

    @property
    def activo(self) -> bool:
        """Los modelos solo ven Composio si hay clave y al menos una app agregada."""
        return self.configurado and bool(self.apps)

    def publico(self) -> dict:
        clave = str(self.conf.get("api_key") or "")
        return {"configurado": bool(clave), "api_key_final": clave[-4:] if len(clave) > 8 else "", "modo": self.modo,
                "apps": self.apps, "conectadas": self.conf.get("conectadas") or []}

    def guardar_clave(self, clave: str):
        clave = (clave or "").strip().strip('"').strip("'")
        if clave and (len(clave) < 10 or re.search(r"\s", clave)):
            raise ErrorComposio("Esa no parece una API key de Composio")
        if clave and (aviso := tipo_de_clave(clave)):
            raise ErrorComposio(aviso)
        self.conf["api_key"] = clave
        self._mcp_sesion = None
        if not clave:
            self.conf["conectadas"] = []
        self._sesion = None
        self.cfg.guardar()

    def agregar(self, slug: str):
        slug = _slug(slug)
        if slug not in self.apps:
            self.conf["apps"] = self.apps + [slug]
            self._sesion = None
            self.cfg.guardar()

    def quitar(self, slug: str):
        slug = _slug(slug)
        self.conf["apps"] = [a for a in self.apps if a != slug]
        self._sesion = None
        self.cfg.guardar()

    # ------------------------------------------------------------------ API
    async def _pedir(self, metodo: str, ruta: str, cuerpo: dict | None = None, params: dict | None = None,
                     espera: float = 30) -> dict:
        if not self.configurado:
            raise ErrorComposio("Falta tu API key de Composio (Ajustes > Más herramientas)")
        async with httpx.AsyncClient(timeout=espera) as c:
            r = await c.request(metodo, BASE + ruta, json=cuerpo, params=params,
                                headers={"x-api-key": str(self.conf["api_key"])})
        if r.status_code in (401, 403):
            detalle = ""
            try:
                d = r.json()
                detalle = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("message")
            except Exception:  # noqa: BLE001
                pass
            raise ErrorComposio("Composio no aceptó la API key. " + DONDE + (f" (Composio dice: {str(detalle)[:160]})"
                                                                             if detalle else ""))
        if r.status_code >= 400:
            try:
                d = r.json()
                msg = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("message")
            except Exception:  # noqa: BLE001
                msg = r.text
            raise ErrorComposio(f"Composio respondió {r.status_code}: {str(msg or '')[:200]}")
        return r.json() if r.content else {}

    async def probar(self) -> dict:
        if self.modo == "connect":
            return await self._c_probar()
        d = await self._pedir("GET", "/toolkits", params={"limit": 1})
        return {"ok": True, "hay_apps": bool(d.get("items"))}

    async def explorar(self, buscar: str = "", cursor: str = "", limite: int = 30) -> dict:
        """Catalogo de apps de Composio (para que elijas cuales agregar)."""
        if self.modo == "connect":
            return await self._c_explorar(buscar)
        params = {"limit": max(1, min(int(limite), 50)), "sort_by": "usage"}
        if buscar.strip():
            params["search"] = buscar.strip()[:80]
        if cursor:
            params["cursor"] = cursor
        d = await self._pedir("GET", "/toolkits", params=params)
        items = []
        for t in d.get("items") or []:
            meta = t.get("meta") or {}
            slug = _slug(t.get("slug"))
            info = {"slug": slug, "nombre": t.get("name") or slug,
                    "descripcion": str(meta.get("description") or "")[:300], "logo": meta.get("logo") or "",
                    "categorias": [c.get("name") for c in meta.get("categories") or [] if isinstance(c, dict)][:3],
                    "herramientas": meta.get("tools_count"), "sin_cuenta": bool(t.get("no_auth")),
                    "agregada": slug in self.apps}
            self._apps_info[slug] = info
            items.append(info)
        return {"apps": items, "siguiente": d.get("next_cursor") or ""}

    async def _id_sesion(self) -> str:
        """Sesion de Composio con SOLO tus apps agregadas (se rehace al agregar o quitar una)."""
        apps = tuple(self.apps)
        if not apps:
            raise ErrorComposio("Todavía no agregaste ninguna app de Composio")
        if self._sesion and self._sesion[1] == apps:
            return self._sesion[0]
        d = await self._pedir("POST", "/tool_router/session",
                              {"user_id": USUARIO, "toolkits": {"enable": list(apps)}})
        sid = d.get("session_id") or d.get("id")
        if not sid:
            raise ErrorComposio("Composio no devolvió la sesión")
        self._sesion = (sid, apps)
        return sid

    async def conectar(self, slug: str) -> dict:
        """Enlace para que inicies sesion en esa app (lo abres tu; Composio guarda la conexion)."""
        slug = _slug(slug)
        if slug not in self.apps:
            self.agregar(slug)
        if self.modo == "connect":
            return await self._c_conectar(slug)
        sid = await self._id_sesion()
        d = await self._pedir("POST", f"/tool_router/session/{sid}/link", {"toolkit": slug})
        return {"url": d.get("redirect_url") or "", "cuenta": d.get("connected_account_id") or ""}

    async def estado_apps(self) -> list[dict]:
        """Tus apps agregadas y si cada una ya tiene tu cuenta conectada."""
        if not self.apps:
            return []
        if self.modo == "connect":
            return await self._c_estado_apps()
        sid = await self._id_sesion()
        d = await self._pedir("GET", f"/tool_router/session/{sid}/toolkits", params={"limit": 50})
        vistos = {}
        for t in d.get("items") or []:
            slug = _slug(t.get("slug"))
            con = t.get("connected_account") or t.get("connection") or {}
            conectada = bool(t.get("is_connected") or (isinstance(con, dict) and (con.get("is_active") or con.get(
                "status") in ("ACTIVE", "active"))) or t.get("no_auth"))
            vistos[slug] = {"slug": slug, "nombre": t.get("name") or slug, "conectada": conectada,
                            "logo": (t.get("meta") or {}).get("logo") or t.get("logo") or "",
                            "sin_cuenta": bool(t.get("no_auth"))}
        out = [vistos.get(a) or {"slug": a, "nombre": (self._apps_info.get(a) or {}).get("nombre", a),
                                 "conectada": False, "logo": "", "sin_cuenta": False} for a in self.apps]
        conectadas = [x["slug"] for x in out if x["conectada"]]
        if conectadas != (self.conf.get("conectadas") or []):
            self.conf["conectadas"] = conectadas
            self.cfg.guardar()
        return out

    async def buscar_herramientas(self, tarea: str) -> str:
        if self.modo == "connect":
            return await self._c_buscar(tarea)
        sid = await self._id_sesion()
        d = await self._pedir("POST", f"/tool_router/session/{sid}/search",
                              {"queries": [{"use_case": tarea[:900]}]}, espera=45)
        partes = []
        esquemas = d.get("tool_schemas") or {}
        for r in d.get("results") or []:
            slugs = list(r.get("primary_tool_slugs") or []) + list(r.get("related_tool_slugs") or [])
            pasos = r.get("recommended_plan_steps") or []
            if pasos:
                partes.append("Plan sugerido: " + " | ".join(str(p)[:200] for p in pasos[:4]))
            for s in slugs[:6]:
                e = esquemas.get(s) or {}
                props = ((e.get("input_schema") or {}).get("properties") or {})
                req = (e.get("input_schema") or {}).get("required") or []
                campos = ", ".join(f"{k}{'*' if k in req else ''} ({str(v.get('description', ''))[:80]})"
                                   for k, v in list(props.items())[:12])
                partes.append(f"- {s}{'' if solo_lee(s) else ' [cambia algo: pide su si]'}: "
                              f"{str(e.get('description') or '')[:200]}" + (f"\n  Datos: {campos}" if campos else ""))
        for t in d.get("toolkit_connection_statuses") or []:
            if not t.get("has_active_connection"):
                partes.append(f"La app {t.get('toolkit')} no tiene su cuenta conectada: dile que la conecte en "
                              "Ajustes > Más herramientas.")
        return "\n".join(partes) or "No encontré herramientas para eso en sus apps de Composio."

    async def ejecutar(self, slug: str, argumentos: dict) -> str:
        if self.modo == "connect":
            return await self._c_ejecutar(slug, argumentos)
        sid = await self._id_sesion()
        d = await self._pedir("POST", f"/tool_router/session/{sid}/execute",
                              {"tool_slug": str(slug).upper(), "arguments": argumentos or {}}, espera=90)
        if d.get("error"):
            return f"Composio: {str(d['error'])[:400]}"
        datos = d.get("data", d)
        return json.dumps(datos, ensure_ascii=False)[:12000]


    # ------------------------------------------------------------------ modo Connect (tu clave personal ck_)
    # Halo habla con Composio por MCP (https://connect.composio.dev/mcp), como lo hace Claude: las apps se conectan
    # con tus cuentas en "For You" y aqui solo existen las que agregaste.
    URL_CONNECT = "https://connect.composio.dev/mcp"

    async def _mcp(self, metodo: str, params: dict | None = None, espera: float = 60, _otra: bool = True):
        sid = getattr(self, "_mcp_sesion", None)
        if sid is None and metodo != "initialize":
            await self._mcp_iniciar()
            sid = self._mcp_sesion
        cab = {"x-consumer-api-key": str(self.conf.get("api_key") or ""), "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
        if sid:
            cab["Mcp-Session-Id"] = sid
        self._mcp_id = getattr(self, "_mcp_id", 0) + 1
        cuerpo = {"jsonrpc": "2.0", "id": self._mcp_id, "method": metodo}
        if params is not None:
            cuerpo["params"] = params
        async with httpx.AsyncClient(timeout=espera) as c:
            r = await c.post(self.URL_CONNECT, json=cuerpo, headers=cab)
        if r.status_code in (401, 403):
            raise ErrorComposio("Composio no aceptó tu clave de Composio Connect (ck_). Cópiala otra vez en "
                                "dashboard.composio.dev > Settings > Sessions & API Key.")
        if r.status_code in (400, 404) and sid and _otra:  # la sesion MCP vencio: una nueva y otra vez
            self._mcp_sesion = None
            return await self._mcp(metodo, params, espera, _otra=False)
        if r.status_code >= 400:
            raise ErrorComposio(f"Composio respondió {r.status_code}: {r.text[:200]}")
        if metodo == "initialize":
            self._mcp_sesion = r.headers.get("mcp-session-id") or ""
        d = _respuesta_mcp(r.text, r.headers.get("content-type", ""), self._mcp_id)
        if d.get("error"):
            raise ErrorComposio(f"Composio: {str((d['error'] or {}).get('message') or d['error'])[:200]}")
        return d.get("result") or {}

    async def _mcp_iniciar(self):
        await self._mcp("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "halo", "version": "1.0"}})
        cab = {"x-consumer-api-key": str(self.conf.get("api_key") or ""), "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
        if self._mcp_sesion:
            cab["Mcp-Session-Id"] = self._mcp_sesion
        with contextlib.suppress(Exception):
            async with httpx.AsyncClient(timeout=15) as c:
                await c.post(self.URL_CONNECT, json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                             headers=cab)

    async def _herramienta(self, nombre: str, args: dict, espera: float = 60) -> dict:
        res = await self._mcp("tools/call", {"name": nombre, "arguments": args}, espera)
        texto = "".join(x.get("text", "") for x in res.get("content") or [] if isinstance(x, dict))
        try:
            d = json.loads(texto)
        except Exception:  # noqa: BLE001
            d = {"texto": texto}
        if res.get("isError") or (isinstance(d, dict) and d.get("successful") is False):
            msg = d.get("error") if isinstance(d, dict) else texto
            raise ErrorComposio(f"Composio no pudo hacerlo: {str(msg or texto)[:240]}")
        return d if isinstance(d, dict) else {"datos": d}

    async def _c_probar(self) -> dict:
        res = await self._mcp("tools/list", {})
        nombres = {t.get("name") for t in res.get("tools") or []}
        if "COMPOSIO_SEARCH_TOOLS" not in nombres:
            raise ErrorComposio("Composio Connect respondió, pero sin sus herramientas de búsqueda.")
        return {"ok": True}

    async def _c_buscar_crudo(self, casos: list[str]) -> dict:
        d = await self._herramienta("COMPOSIO_SEARCH_TOOLS", {  # Composio acepta hasta 7 a la vez
            "queries": [{"use_case": c[:900]} for c in casos[:7]], "session": {"generate_id": True}}, 60)
        datos = d.get("data") or d
        with contextlib.suppress(Exception):
            self._c_sesion = (datos.get("session") or {}).get("id") or self._c_sesion
        return datos

    INICIO = ["get driving directions with traffic", "search the web for current information",
              "read the full text of a web page that blocks bots", "track a package shipment",
              "get weather forecast", "search for flights or hotels", "find a business phone and hours"]

    async def _c_explorar(self, buscar: str) -> dict:
        datos = await self._c_buscar_crudo([buscar] if buscar.strip() else self.INICIO)
        estados = {_slug(t.get("toolkit")): t for t in datos.get("toolkit_connection_statuses") or []}
        orden = []
        for r in datos.get("results") or []:
            for t in r.get("toolkits") or []:
                if _slug(t) not in orden:
                    orden.append(_slug(t))
        for t in estados:
            if t not in orden:
                orden.append(t)
        sin_cuenta = set(self.conf.get("sin_cuenta") or [])
        apps = []
        for slug in orden:
            e = estados.get(slug) or {}
            instant = bool(e.get("instant_account"))
            if instant:
                sin_cuenta.add(slug)
            apps.append({"slug": slug, "nombre": slug.replace("_", " ").title(),
                         "descripcion": str(e.get("description") or "")[:300], "logo": "", "categorias": [],
                         "herramientas": None, "sin_cuenta": instant,
                         "conectada": bool(e.get("has_active_connection")), "agregada": slug in self.apps})
        if sin_cuenta != set(self.conf.get("sin_cuenta") or []):
            self.conf["sin_cuenta"] = sorted(sin_cuenta)
            self.cfg.guardar()
        return {"apps": apps, "siguiente": ""}

    async def _c_conectar(self, slug: str) -> dict:
        if slug in (self.conf.get("sin_cuenta") or []):
            return {"url": "", "cuenta": ""}
        d = await self._herramienta("COMPOSIO_MANAGE_CONNECTIONS", {"toolkits": [{"name": slug, "action": "add"}]})
        return {"url": _buscar_clave(d, "redirect_url") or _buscar_clave(d, "url") or "", "cuenta": ""}

    async def _c_estado_apps(self) -> list[dict]:
        out = []
        sin_cuenta = set(self.conf.get("sin_cuenta") or [])
        for a in self.apps:
            conectada = a in sin_cuenta
            if not conectada:
                with contextlib.suppress(Exception):
                    d = await self._herramienta("COMPOSIO_MANAGE_CONNECTIONS",
                                                {"toolkits": [{"name": a, "action": "list"}]}, 30)
                    conectada = "active" in json.dumps(d).lower()
            out.append({"slug": a, "nombre": a.replace("_", " ").title(), "conectada": conectada, "logo": "",
                        "sin_cuenta": a in sin_cuenta})
        conectadas = [x["slug"] for x in out if x["conectada"]]
        if conectadas != (self.conf.get("conectadas") or []):
            self.conf["conectadas"] = conectadas
            self.cfg.guardar()
        return out

    def _de_tus_apps(self, slug: str) -> bool:
        s = str(slug or "").upper()
        return any(s.startswith(a.upper() + "_") for a in self.apps)

    async def _c_buscar(self, tarea: str) -> str:
        datos = await self._c_buscar_crudo([tarea])
        esquemas = datos.get("tool_schemas") or {}
        partes = []
        for r in datos.get("results") or []:
            slugs = [x for x in list(r.get("primary_tool_slugs") or []) + list(r.get("related_tool_slugs") or [])
                     if self._de_tus_apps(x)]
            for x in slugs[:6]:
                e = esquemas.get(x) or {}
                props = ((e.get("input_schema") or {}).get("properties") or {})
                req = (e.get("input_schema") or {}).get("required") or []
                campos = ", ".join(f"{k}{'*' if k in req else ''} ({str(v.get('description', ''))[:80]})"
                                   for k, v in list(props.items())[:12])
                partes.append(f"- {x}{'' if solo_lee(x) else ' [cambia algo: pide su si]'}: "
                              f"{str(e.get('description') or '')[:200]}" + (f"\n  Datos: {campos}" if campos else ""))
        for t in datos.get("toolkit_connection_statuses") or []:
            slug = _slug(t.get("toolkit"))
            if slug in self.apps and not t.get("has_active_connection") and not t.get("instant_account"):
                partes.append(f"La app {slug} no tiene su cuenta conectada: dile que la conecte en Ajustes > Más "
                              "herramientas.")
        return "\n".join(partes) or "No encontré herramientas para eso en las apps que agregó en Composio."

    async def _c_ejecutar(self, slug: str, argumentos: dict) -> str:
        if not self._de_tus_apps(slug):
            return ("Esa herramienta es de una app que el usuario no agregó en Halo (Ajustes > Más herramientas). "
                    "No se usó.")
        args = {"tools": [{"tool_slug": str(slug).upper(), "arguments": argumentos or {}}],
                "sync_response_to_workbench": False, "thought": "Halo usa una herramienta que pidio el usuario"}
        if getattr(self, "_c_sesion", None):
            args["session_id"] = self._c_sesion
        d = await self._herramienta("COMPOSIO_MULTI_EXECUTE_TOOL", args, 90)
        return json.dumps(d.get("data", d), ensure_ascii=False)[:12000]


def _respuesta_mcp(texto: str, tipo: str, id_: int) -> dict:
    """La respuesta JSON-RPC, venga como JSON o como eventos (text/event-stream)."""
    if "event-stream" not in tipo:
        with contextlib.suppress(Exception):
            return json.loads(texto)
        return {}
    ultimo = {}
    for linea in texto.splitlines():
        if linea.startswith("data:"):
            with contextlib.suppress(Exception):
                d = json.loads(linea[5:].strip())
                if d.get("id") == id_:
                    return d
                ultimo = d
    return ultimo


def _buscar_clave(d, clave: str):
    if isinstance(d, dict):
        if isinstance(d.get(clave), str) and d[clave]:
            return d[clave]
        for v in d.values():
            if (x := _buscar_clave(v, clave)):
                return x
    elif isinstance(d, list):
        for v in d:
            if (x := _buscar_clave(v, clave)):
                return x
    return None


def _slug(s) -> str:
    return re.sub(r"[^a-z0-9_\-]", "", str(s or "").strip().lower())[:60]


ESQUEMAS = [
    {"type": "function", "function": {
        "name": "composio_buscar",
        "description": "Busca, entre las apps que el usuario agrego en Composio, la herramienta que sirve para una "
                       "tarea (por ejemplo ver ordenes de compra, listar archivos). Devuelve los nombres de las "
                       "herramientas y los datos que piden. Usala antes de composio_usar.",
        "parameters": {"type": "object", "properties": {
            "tarea": {"type": "string", "description": "La tarea en palabras simples, en ingles si puedes"}},
            "required": ["tarea"]}}},
    {"type": "function", "function": {
        "name": "composio_usar",
        "description": "Usa una herramienta de Composio que encontraste con composio_buscar. Leer se hace al "
                       "momento; lo que cambia algo (crear, enviar, borrar, pagar) espera el si del usuario.",
        "parameters": {"type": "object", "properties": {
            "herramienta": {"type": "string", "description": "El nombre exacto, como ZOHO_INVENTORY_LIST_..."},
            "datos": {"type": "object", "description": "Los datos que pide la herramienta"}},
            "required": ["herramienta"]}}},
]


def resumen_accion(slug: str, argumentos: dict) -> str:
    """Lo que se le pregunta al usuario antes de algo que cambia: en palabras, sin el JSON entero."""
    nombre = str(slug).upper().replace("_", " ").lower()
    datos = ", ".join(f"{k}: {str(v)[:60]}" for k, v in list((argumentos or {}).items())[:5])
    return f"Uso {nombre}" + (f" con {datos}" if datos else "")

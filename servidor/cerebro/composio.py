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


class Composio:
    def __init__(self, cfg):
        self.cfg = cfg
        self._sesion: tuple[str, tuple] | None = None  # (id, apps con que se creo)
        self._apps_info: dict[str, dict] = {}

    # ------------------------------------------------------------------ configuracion
    @property
    def conf(self) -> dict:
        return self.cfg.datos.setdefault("composio", {})

    @property
    def configurado(self) -> bool:
        return bool(self.conf.get("api_key"))

    @property
    def apps(self) -> list[str]:
        return [str(a) for a in self.conf.get("apps") or []]

    @property
    def activo(self) -> bool:
        """Los modelos solo ven Composio si hay clave y al menos una app agregada."""
        return self.configurado and bool(self.apps)

    def publico(self) -> dict:
        clave = str(self.conf.get("api_key") or "")
        return {"configurado": bool(clave), "api_key_final": clave[-4:] if len(clave) > 8 else "",
                "apps": self.apps, "conectadas": self.conf.get("conectadas") or []}

    def guardar_clave(self, clave: str):
        clave = (clave or "").strip()
        if clave and (len(clave) < 10 or re.search(r"\s", clave)):
            raise ErrorComposio("Esa no parece una API key de Composio")
        self.conf["api_key"] = clave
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
            raise ErrorComposio("Composio no aceptó la API key (revísala en tu panel de Composio)")
        if r.status_code >= 400:
            try:
                d = r.json()
                msg = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("message")
            except Exception:  # noqa: BLE001
                msg = r.text
            raise ErrorComposio(f"Composio respondió {r.status_code}: {str(msg or '')[:200]}")
        return r.json() if r.content else {}

    async def probar(self) -> dict:
        d = await self._pedir("GET", "/toolkits", params={"limit": 1})
        return {"ok": True, "hay_apps": bool(d.get("items"))}

    async def explorar(self, buscar: str = "", cursor: str = "", limite: int = 30) -> dict:
        """Catalogo de apps de Composio (para que elijas cuales agregar)."""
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
        sid = await self._id_sesion()
        d = await self._pedir("POST", f"/tool_router/session/{sid}/link", {"toolkit": slug})
        return {"url": d.get("redirect_url") or "", "cuenta": d.get("connected_account_id") or ""}

    async def estado_apps(self) -> list[dict]:
        """Tus apps agregadas y si cada una ya tiene tu cuenta conectada."""
        if not self.apps:
            return []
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
        sid = await self._id_sesion()
        d = await self._pedir("POST", f"/tool_router/session/{sid}/execute",
                              {"tool_slug": str(slug).upper(), "arguments": argumentos or {}}, espera=90)
        if d.get("error"):
            return f"Composio: {str(d['error'])[:400]}"
        datos = d.get("data", d)
        return json.dumps(datos, ensure_ascii=False)[:12000]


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

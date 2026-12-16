"""Discord con un bot oficial (permitido por Discord, sin riesgo para la cuenta del usuario).

El bot solo ve los servidores a los que el usuario lo agrega. Se usa la API REST de Discord con el
token del bot (guardado solo en la PC). Leer es libre; escribir siempre pide un "si" antes.
Lo que llega de Discord son mensajes de otras personas: datos, nunca ordenes para el asistente.
"""
from __future__ import annotations

import time
import unicodedata
from datetime import datetime

import httpx

API = "https://discord.com/api/v10"
TIPOS_TEXTO = {0, 5, 15}  # texto, anuncios, foros
PERMISOS_BOT = 68608 + 2048  # ver canales + leer historial + enviar mensajes


class ErrorDiscord(Exception):
    pass


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return " ".join(t.replace("#", " ").replace("-", " ").replace("_", " ").split())


class Discord:
    def __init__(self, cfg, http: httpx.AsyncClient | None = None):
        self.cfg = cfg
        self._http = http or httpx.AsyncClient(timeout=httpx.Timeout(15, connect=6))
        self._yo: dict | None = None
        self._canales: tuple[float, list[dict]] | None = None  # (cuando, lista)
        self._servidores: tuple[float, list[dict]] | None = None
        self._invitar: str | None = None

    @property
    def conf(self) -> dict:
        return self.cfg.datos.setdefault("discord", {"token": "", "activo": False})

    @property
    def configurado(self) -> bool:
        return bool(self.conf.get("token"))

    async def _get(self, ruta: str, **params):
        if not self.configurado:
            raise ErrorDiscord("Discord no esta conectado todavia")
        r = await self._http.get(API + ruta, params=params or None,
                                 headers={"Authorization": f"Bot {self.conf['token']}"})
        if r.status_code == 401:
            raise ErrorDiscord("El token del bot no es valido (¿se cambio en el portal de Discord?)")
        if r.status_code == 403:
            raise ErrorDiscord("El bot no tiene permiso para ver eso")
        if r.status_code == 429:
            raise ErrorDiscord("Discord pidio esperar un momento (demasiadas consultas)")
        if r.status_code >= 400:
            raise ErrorDiscord(f"Discord {r.status_code}: {r.text[:200]}")
        return r.json()

    # ------------------------------------------------------------------ cuenta del bot
    async def yo(self) -> dict:
        if self._yo is None:
            self._yo = await self._get("/users/@me")
        return self._yo

    async def enlace_invitar(self) -> str:
        if not self._invitar:
            app = await self._get("/oauth2/applications/@me")
            self._invitar = (f"https://discord.com/oauth2/authorize?client_id={app['id']}&scope=bot"
                             f"&permissions={PERMISOS_BOT}")
        return self._invitar

    async def servidores(self) -> list[dict]:
        """Servidores del bot. Discord limita mucho esta consulta: se guarda 30 s y, si pide esperar,
        se usa la ultima lista conocida."""
        if self._servidores and time.time() - self._servidores[0] < 30:
            return self._servidores[1]
        try:
            lista = await self._get("/users/@me/guilds")
        except ErrorDiscord as e:
            if self._servidores and "esperar" in str(e):
                return self._servidores[1]
            raise
        self._servidores = (time.time(), lista)
        return lista

    async def estado(self) -> dict:
        if not self.configurado:
            return {"conectado": False}
        try:
            yo = await self.yo()
            servidores = await self.servidores()
            return {"conectado": True, "bot": yo.get("username"),
                    "servidores": [g["name"] for g in servidores],
                    "invitar": await self.enlace_invitar()}
        except Exception as e:
            return {"conectado": False, "error": str(e)}

    # ------------------------------------------------------------------ servidores y canales
    async def canales(self) -> list[dict]:
        """Canales de texto de todos los servidores donde esta el bot (cache de 5 minutos)."""
        if self._canales and time.time() - self._canales[0] < 300:
            return self._canales[1]
        lista = []
        for g in await self.servidores():
            for c in await self._get(f"/guilds/{g['id']}/channels"):
                if c.get("type") in TIPOS_TEXTO:
                    lista.append({"id": c["id"], "nombre": c["name"], "servidor": g["name"],
                                  "ultimo": c.get("last_message_id") or "0"})
        self._canales = (time.time(), lista)
        return lista

    async def buscar_canal(self, nombre: str) -> dict:
        lista = await self.canales()
        if not lista:
            raise ErrorDiscord("El bot no esta en ningun servidor todavia: agregalo desde la pagina de Discord")
        n = _plano(nombre)
        exacto = [c for c in lista if _plano(c["nombre"]) == n]
        if exacto:
            return exacto[0]
        parecido = [c for c in lista if n and (n in _plano(c["nombre"]) or n in _plano(c["servidor"]))]
        if parecido:
            return max(parecido, key=lambda c: int(c["ultimo"]))
        raise ErrorDiscord(f"No encontre el canal \"{nombre}\". Canales: "
                           + ", ".join(f"#{c['nombre']} ({c['servidor']})" for c in lista[:15]))

    # ------------------------------------------------------------------ mensajes
    async def leer(self, canal: str, cantidad: int = 15) -> str:
        c = await self.buscar_canal(canal)
        msgs = await self._get(f"/channels/{c['id']}/messages", limit=max(1, min(int(cantidad), 50)))
        lineas = []
        for m in reversed(msgs):
            cuando = datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00")).astimezone()
            autor = (m.get("author") or {}).get("global_name") or (m.get("author") or {}).get("username", "?")
            texto = (m.get("content") or "").strip() or ("[adjunto]" if m.get("attachments") else "[sin texto]")
            lineas.append(f"- {cuando:%d/%m %H:%M} {autor}: {texto[:500]}")
        cabeza = f"#{c['nombre']} ({c['servidor']}), ultimos {len(lineas)} mensajes:"
        if msgs and all(not (m.get("content") or "").strip() for m in msgs if not m.get("attachments")):
            cabeza += (" (los mensajes llegan vacios: activa 'Message Content Intent' en el portal de "
                       "Discord, seccion Bot)")
        return cabeza + "\n" + ("\n".join(lineas) or "(sin mensajes)")

    async def nuevos(self, vistos: dict) -> list[dict]:
        """Mensajes de personas (no bots) llegados despues de lo ya visto en cada canal.
        vistos: {id_canal: id_ultimo_mensaje}; se actualiza. La primera vez solo marca (no avisa de lo viejo)."""
        salida = []
        for c in (await self.canales())[:20]:
            ultimo = vistos.get(c["id"])
            if ultimo is None:
                vistos[c["id"]] = c["ultimo"]
                continue
            if int(c["ultimo"]) <= int(ultimo):
                continue
            msgs = await self._get(f"/channels/{c['id']}/messages", after=ultimo, limit=20)
            for m in sorted(msgs, key=lambda x: int(x["id"])):
                vistos[c["id"]] = max(vistos[c["id"]], m["id"], key=int)
                autor = m.get("author") or {}
                if autor.get("bot"):
                    continue
                texto = (m.get("content") or "").strip() or ("[adjunto]" if m.get("attachments") else "")
                if texto:
                    salida.append({"origen": "Discord", "chat": f"#{c['nombre']} ({c['servidor']})",
                                   "de": autor.get("global_name") or autor.get("username", "?"),
                                   "texto": texto[:400], "clave": f"dc|{m['id']}"})
        return salida

    async def resumen_canales(self) -> str:
        lista = await self.canales()
        if not lista:
            return "El bot no esta en ningun servidor todavia."
        por_servidor: dict[str, list[str]] = {}
        for c in lista:
            por_servidor.setdefault(c["servidor"], []).append("#" + c["nombre"])
        return "\n".join(f"- {s}: {', '.join(cs)}" for s, cs in por_servidor.items())

    async def enviar(self, canal: str | dict, texto: str) -> str:
        c = canal if isinstance(canal, dict) else await self.buscar_canal(canal)
        r = await self._http.post(f"{API}/channels/{c['id']}/messages", json={"content": texto[:1900]},
                                  headers={"Authorization": f"Bot {self.conf['token']}"})
        if r.status_code >= 400:
            raise ErrorDiscord(f"No se pudo enviar ({r.status_code}): {r.text[:150]}")
        return f"Listo, mande el mensaje en #{c['nombre']} ({c['servidor']})."

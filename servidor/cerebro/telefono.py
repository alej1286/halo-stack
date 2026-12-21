"""Puente con el celular: la PC decide, el telefono ejecuta (SMS, WhatsApp, llamadas, Waze/Maps).

- La app Android se anuncia por el WebSocket con sus capacidades ({"t":"telefono", ...}).
- La PC le manda {"t":"accion", "id", "tipo", ...} y espera {"t":"accion_resultado", "id", "ok", ...}.
- Los mensajes que llegan al celular (WhatsApp, SMS) se reenvian como {"t":"notificacion", ...} y se
  guardan solo en memoria RAM (los ultimos 100), nunca en disco.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import time
import unicodedata
from collections import deque

APPS_MENSAJES = {"whatsapp": "WhatsApp", "sms": "SMS", "discord": "Discord"}


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c)).strip()


class Telefono:
    def __init__(self):
        self._telefonos: dict = {}  # funcion enviar -> {"capacidades": set, "desde": t}
        self._esperas: dict[str, asyncio.Future] = {}
        self._n = itertools.count(1)
        self.mensajes: deque = deque(maxlen=100)
        # notas de voz de chats personales (el telefono manda el archivo que WhatsApp ya guardo): el servidor pone
        # aqui la funcion que la transcribe y te avisa. La transcripcion queda solo en RAM, como los mensajes.
        self.al_nota_voz = None
        # que haces con las notificaciones (las abres o las descartas): asi Halo aprende que chats y grupos sigues
        self.al_quitar = None  # fn(app, chat, como, grupo)
        self.ultimo_por_app: dict[str, float] = {}  # cuando te notifico cada app (Discord ya te avisa? no repetir)

    # ------------------------------------------------------------------ registro
    def registrar(self, enviar, capacidades) -> None:
        self._telefonos[enviar] = {"capacidades": set(capacidades or []), "desde": time.time()}

    def quitar(self, enviar) -> None:
        self._telefonos.pop(enviar, None)

    @property
    def conectado(self) -> bool:
        return bool(self._telefonos)

    def puede(self, capacidad: str) -> bool:
        return any(capacidad in t["capacidades"] for t in self._telefonos.values())

    def _elegir(self, capacidad: str):
        candidatos = [(t["desde"], f) for f, t in self._telefonos.items() if capacidad in t["capacidades"]]
        return max(candidatos, key=lambda x: x[0])[1] if candidatos else None  # el que se conecto ultimo

    # ------------------------------------------------------------------ acciones
    async def accion(self, tipo: str, espera: float = 12, **datos) -> dict:
        enviar = self._elegir(tipo)
        if enviar is None:
            return {"ok": False, "detalle": "La app del celular no esta conectada a la PC."}
        id_ = f"a{next(self._n)}"
        fut = asyncio.get_running_loop().create_future()
        self._esperas[id_] = fut
        try:
            await enviar({"t": "accion", "id": id_, "tipo": tipo, **datos})
            return await asyncio.wait_for(fut, espera)
        except asyncio.TimeoutError:
            return {"ok": False, "detalle": "El celular no respondio a tiempo."}
        except Exception as e:
            return {"ok": False, "detalle": f"No se pudo hablar con el celular: {e}"}
        finally:
            self._esperas.pop(id_, None)

    def resultado(self, d: dict) -> None:
        fut = self._esperas.get(str(d.get("id", "")))
        if fut is not None and not fut.done():
            fut.set_result({k: v for k, v in d.items() if k not in ("t", "id")})

    # ------------------------------------------------------------------ mensajes entrantes
    def notificacion(self, d: dict) -> None:
        app = str(d.get("app", ""))
        if app not in APPS_MENSAJES:
            return
        texto = str(d.get("texto", ""))[:1000]
        chat = str(d.get("chat", ""))[:120]
        if d.get("quitada"):  # la abriste ("abrio") o la deslizaste sin abrir ("descarto")
            if self.al_quitar and chat:
                with contextlib.suppress(Exception):
                    self.al_quitar(app, chat, str(d["quitada"]), bool(d.get("grupo")))
            return
        self.ultimo_por_app[app] = time.time()
        if not texto or not chat:
            return
        ultimo = self.mensajes[-1] if self.mensajes else None
        if ultimo and ultimo["app"] == app and ultimo["chat"] == chat and ultimo["texto"] == texto:
            return  # Android repite la notificacion al actualizarla
        m = {"app": app, "chat": chat, "de": str(d.get("de", ""))[:120] or chat,
             "texto": texto, "cuando": float(d.get("cuando") or time.time()), "grupo": bool(d.get("grupo"))}
        self.mensajes.append(m)
        if d.get("wa_clave"):  # la notificacion de WhatsApp que la de Halo reemplaza (solo notas de voz)
            m["wa_clave"] = str(d["wa_clave"])[:300]
        if d.get("nota_voz") and not m["grupo"] and self.al_nota_voz:
            with contextlib.suppress(RuntimeError):  # sin bucle de eventos (pruebas): no se transcribe
                asyncio.get_running_loop().create_task(
                    self.al_nota_voz(m, str(d["nota_voz"]), str(d.get("nota_ruta") or "")))

    def recientes(self, app: str = "", chat: str = "", cantidad: int = 10) -> list[dict]:
        c = plano(chat)
        lista = [m for m in self.mensajes
                 if (not app or m["app"] == app) and (not c or c in plano(m["chat"]) or c in plano(m["de"]))]
        return lista[-max(1, min(int(cantidad), 30)):]

    def chat_reciente(self, app: str, nombre: str) -> str | None:
        """Nombre exacto del chat si hay un mensaje reciente de esa persona (para responder en el mismo chat)."""
        c = plano(nombre)
        for m in reversed(self.mensajes):
            if m["app"] == app and c and (c in plano(m["chat"]) or plano(m["chat"]) in c):
                return m["chat"]
        return None

    async def cerrar(self):
        for f in self._esperas.values():
            with contextlib.suppress(Exception):
                f.cancel()

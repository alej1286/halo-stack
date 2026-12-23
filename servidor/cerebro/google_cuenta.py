"""Tu cuenta de Google (Gmail, Calendar, Drive) conectada con OAuth, sin librerias pesadas.

- Las credenciales del "cliente OAuth" (de tu propio proyecto de Google Cloud) y tu token
  se guardan solo en tu PC: ~/HaloStack/google/.
- Permisos: leer correo y crear BORRADORES (nunca enviar), ver y crear eventos del
  calendario, y leer Drive.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
import urllib.parse
from pathlib import Path

import httpx

ALCANCES = [
    "openid", "email",
    "https://www.googleapis.com/auth/gmail.modify",       # leer, ordenar, archivar y borradores
    "https://www.googleapis.com/auth/calendar",           # todos tus calendarios
    "https://www.googleapis.com/auth/drive",              # todo Drive (incluye Docs, Hojas y Presentaciones)
    "https://www.googleapis.com/auth/tasks",              # Google Tasks
    "https://www.googleapis.com/auth/contacts",           # contactos (leer y agregar lo que aceptes de las fichas)
]
REDIRECCION = "http://127.0.0.1:8765/google/callback"


class ErrorGoogle(Exception):
    pass


class CuentaGoogle:
    def __init__(self, carpeta: Path):
        self.carpeta = Path(carpeta) / "google"
        self.carpeta.mkdir(parents=True, exist_ok=True)
        self._http = httpx.AsyncClient(timeout=20)
        self._pendiente: dict[str, str] = {}  # state -> code_verifier

    # ------------------------------------------------------------------ archivos
    def _leer(self, nombre: str) -> dict:
        try:
            return json.loads((self.carpeta / nombre).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _guardar(self, nombre: str, datos: dict):
        tmp = self.carpeta / (nombre + ".tmp")
        tmp.write_text(json.dumps(datos, indent=1), encoding="utf-8")
        os.replace(tmp, self.carpeta / nombre)

    def cliente(self) -> dict:
        d = self._leer("cliente.json")
        if not d:
            d = self._importar_descarga()
        return d.get("installed") or d.get("web") or d

    def _importar_descarga(self) -> dict:
        """Si descargaste el archivo del cliente OAuth de Google Cloud (client_secret_....json) en Descargas,
        se importa solo y se mueve a la carpeta de Halo: el secreto no queda suelto en Descargas."""
        for carpeta in (Path.home() / "Downloads", Path.home() / "Descargas"):
            try:
                # tambien el archivo temporal de Chrome (.tmp) si quedo esperando la ventana de "Guardar como"
                archivos = [*carpeta.glob("client_secret_*.apps.googleusercontent.com*.json"),
                            *(f for f in carpeta.glob("*.tmp") if f.stat().st_size < 8192)]
                archivos.sort(key=lambda f: f.stat().st_mtime, reverse=True)
            except OSError:
                continue
            for f in archivos:
                try:
                    datos = json.loads(f.read_text(encoding="utf-8"))
                    c = datos.get("web") or datos.get("installed") or {}
                    # solo el cliente del proyecto de Halo; los de otros proyectos no se tocan
                    if not str(c.get("project_id", "")).startswith("halo-stack"):
                        continue
                    self.guardar_cliente(datos)
                    if f.suffix == ".json":  # el .tmp es de Chrome: lo maneja Chrome
                        f.unlink(missing_ok=True)
                    return self._leer("cliente.json")
                except Exception:
                    continue
        return {}

    def guardar_cliente(self, datos: dict):
        c = datos.get("installed") or datos.get("web") or datos
        if not c.get("client_id") or not c.get("client_secret"):
            raise ErrorGoogle("ese archivo no tiene client_id y client_secret")
        self._guardar("cliente.json", {"installed": {"client_id": c["client_id"],
                                                     "client_secret": c["client_secret"]}})

    @property
    def conectada(self) -> bool:
        return bool(self._leer("token.json").get("refresh_token"))

    def estado(self) -> dict:
        t = self._leer("token.json")
        c = self.cliente()
        # client_id es publico (no es secreto): el telefono lo necesita para pedir permiso con su cuenta
        alcances = [a for a in ALCANCES if a.startswith("https://")]
        dados = set((t.get("permisos") or "").split())
        faltan = [a for a in alcances if a not in dados] if t.get("permisos") else []
        return {"cliente": bool(c.get("client_id")), "client_id": c.get("client_id"),
                "conectada": bool(t.get("refresh_token")), "correo": t.get("correo"),
                "alcances": alcances, "faltan_permisos": faltan}

    def desconectar(self):
        (self.carpeta / "token.json").unlink(missing_ok=True)

    # ------------------------------------------------------------------ OAuth
    def url_autorizacion(self) -> str:
        c = self.cliente()
        if not c.get("client_id"):
            raise ErrorGoogle("primero carga el archivo del cliente OAuth")
        verificador = secrets.token_urlsafe(48)
        reto = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
        estado = secrets.token_urlsafe(16)
        self._pendiente = {estado: verificador}
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
            "client_id": c["client_id"], "redirect_uri": REDIRECCION, "response_type": "code",
            "scope": " ".join(ALCANCES), "access_type": "offline", "prompt": "consent",
            "state": estado, "code_challenge": reto, "code_challenge_method": "S256",
        })

    async def completar(self, codigo: str, estado: str):
        verificador = self._pendiente.pop(estado, None)
        if not verificador:
            raise ErrorGoogle("la autorizacion vencio; vuelve a intentar")
        await self._canjear({"code": codigo, "redirect_uri": REDIRECCION, "code_verifier": verificador})

    async def completar_desde_telefono(self, codigo: str, correo: str | None = None):
        """Codigo de la cuenta de Google del telefono (Google Sign-In en Android, serverAuthCode).
        Ese codigo se canjea sin redireccion; el refresh token queda solo en esta PC."""
        if not self.cliente().get("client_id"):
            raise ErrorGoogle("primero carga el cliente OAuth en la PC (http://127.0.0.1:8765/google)")
        if not codigo or len(codigo) > 2048:
            raise ErrorGoogle("codigo invalido")
        try:
            await self._canjear({"code": codigo, "redirect_uri": ""}, correo)
        except ErrorGoogle as e:
            if "redirect_uri" not in str(e):
                raise
            await self._canjear({"code": codigo, "redirect_uri": "postmessage"}, correo)

    async def _canjear(self, datos: dict, correo: str | None = None):
        c = self.cliente()
        r = await self._http.post("https://oauth2.googleapis.com/token", data={
            **datos, "client_id": c["client_id"], "client_secret": c["client_secret"],
            "grant_type": "authorization_code"})
        if r.status_code != 200:
            raise ErrorGoogle(f"Google no acepto el codigo: {r.text[:200]}")
        t = r.json()
        if not t.get("refresh_token"):
            viejo = self._leer("token.json").get("refresh_token")
            if not viejo:
                raise ErrorGoogle("Google no entrego permiso permanente; desconecta Halo en "
                                  "myaccount.google.com/permissions y vuelve a conectar")
            t["refresh_token"] = viejo
        if t.get("id_token"):
            try:
                carga = t["id_token"].split(".")[1]
                correo = json.loads(base64.urlsafe_b64decode(carga + "=" * (-len(carga) % 4))).get("email")
            except Exception:
                pass
        self._guardar("token.json", {"refresh_token": t.get("refresh_token"), "access_token": t["access_token"],
                                     "vence": time.time() + int(t.get("expires_in", 3600)) - 60,
                                     "correo": correo or self._leer("token.json").get("correo"),
                                     "permisos": t.get("scope", "")})

    async def _token(self) -> str:
        t = self._leer("token.json")
        if not t.get("refresh_token"):
            raise ErrorGoogle("tu cuenta de Google no esta conectada (en la PC abre http://127.0.0.1:8765/google)")
        if t.get("access_token") and t.get("vence", 0) > time.time():
            return t["access_token"]
        c = self.cliente()
        r = await self._http.post("https://oauth2.googleapis.com/token", data={
            "refresh_token": t["refresh_token"], "client_id": c["client_id"], "client_secret": c["client_secret"],
            "grant_type": "refresh_token"})
        if r.status_code != 200:
            raise ErrorGoogle("Google pidio volver a conectar la cuenta (http://127.0.0.1:8765/google)")
        n = r.json()
        t.update(access_token=n["access_token"], vence=time.time() + int(n.get("expires_in", 3600)) - 60)
        if n.get("scope"):  # los permisos que Google de verdad dio (para avisar si falta alguno)
            t["permisos"] = n["scope"]
        self._guardar("token.json", t)
        return t["access_token"]

    async def api(self, metodo: str, url: str, headers_extra: dict | None = None, **kw) -> httpx.Response:
        for intento in (1, 2):
            h = {"Authorization": f"Bearer {await self._token()}", **(headers_extra or {})}
            r = await self._http.request(metodo, url, headers=h, **kw)
            if r.status_code == 401 and intento == 1:
                t = self._leer("token.json")
                t["vence"] = 0
                self._guardar("token.json", t)
                continue
            if r.status_code == 403:
                logging.getLogger("cerebro").warning("[google] %s %s -> 403 %s", metodo, url.split("?")[0],
                                                     r.text[:400].replace("\n", " "))
            if r.status_code == 403 and "insufficient" in r.text.lower():
                raise ErrorGoogle("falta un permiso de Google: en la app toca Ajustes > Cuentas de Google > "
                                  "Dar permisos nuevos")
            if r.status_code == 403 and ("has not been used" in r.text or "is disabled" in r.text):
                raise ErrorGoogle("esa API de Google no esta activada en el proyecto Halo Stack")
            if r.status_code >= 400:
                logging.getLogger("cerebro").warning("[google] %s %s -> %s %s", metodo, url.split("?")[0],
                                                     r.status_code, r.text[:400].replace("\n", " "))
                raise ErrorGoogle(f"Google {r.status_code}: {r.text[:200]}")
            return r
        raise ErrorGoogle("Google no acepto el acceso")

"""Copias de seguridad de TODO el sistema, cifradas, en un solo archivo (.halo).

Que lleva: la base completa (memoria, grafo, historial, boveda con sus llaves envueltas), tus adjuntos, documentos,
biblioteca, fotos, ajustes y lo aprendido (habitos, avisos, triaje). Que NO lleva (acuerdo: quedan solo en la PC):
las sesiones de Google, Discord y WhatsApp, el acceso a tus bancos (Plaid) y los inicios de sesion de Claude. Al
restaurar en otra PC se vuelven a conectar.

Todo el archivo va cifrado con la llave maestra de la boveda (AES-256-GCM por trozos, con el ultimo trozo marcado:
si alguien corta o cambia el archivo, no se abre). Se abre con:
- tu contrasena de la boveda (va envuelta en la cabecera con scrypt), o
- la huella de tu celular (el celular guarda la llave en su chip seguro).

Donde se guardan: en tu Google Drive (carpeta "Halo Stack - Copias") y/o en una carpeta que elijas (por ejemplo una
carpeta sincronizada con la nube). Se guardan las ultimas N y se borran las mas viejas de esa carpeta.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import struct
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

from . import base
from .base import copiar

log = logging.getLogger("cerebro")

MAGIA = b"HALOSTACK-COPIA\x01"
TROZO = 4 * 1024 * 1024
EXT = ".halo"
CARPETA_DRIVE = "Halo Stack - Copias"

# lo que viaja (relativo a la carpeta de Halo); carpetas completas o archivos sueltos
INCLUIR_CARPETAS = ("adjuntos", "biblioteca", "documentos", "fotos", "auditorias", "apps", "vistas", "vision/mias", "vision/aprender", "vision/casa")
INCLUIR_ARCHIVOS = ("adjuntos_archivados.json", "habitos.json", "proactivo.json", "triaje.json", "seguimiento.json", "intereses_grupos.json", "grupos_hoy.json",
                    "catalogo_modelos.json", "uso_modelos.json", "cuota_claude.json", "discord_visto.json", "objetos.json", "objetos.db", "papeles.json", "papeles.db")
# nunca viajan: sesiones y accesos (google/, whatsapp/, plaid.json, claude-pro*, mcp-halo.json)
NO_CONFIG = (("discord", "token"), ("composio", "api_key"))

ESTADO: dict = {"estado": "sin copias"}


class ErrorCopia(Exception):
    pass


# ------------------------------------------------------------------ formato cifrado
def cifrar(origen: Path, destino: Path, llave: bytes, cabecera: dict):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    aes = AESGCM(llave)
    base = os.urandom(8)
    cab = {**cabecera, "formato": 1, "trozo": TROZO, "nonce": base64.b64encode(base).decode()}
    cab_b = json.dumps(cab, ensure_ascii=False).encode("utf-8")
    ad = hashlib.sha256(cab_b).digest()
    tam = origen.stat().st_size
    with open(origen, "rb") as fi, open(destino, "wb") as fo:
        fo.write(MAGIA + struct.pack(">I", len(cab_b)) + cab_b)
        i, leidos = 0, 0
        while True:
            trozo = fi.read(TROZO)
            leidos += len(trozo)
            final = leidos >= tam
            ct = aes.encrypt(base + struct.pack(">I", i), trozo, ad + struct.pack(">IB", i, final))
            fo.write(struct.pack(">I", len(ct)) + ct)
            i += 1
            if final:
                break


def leer_cabecera(ruta: Path) -> dict:
    with open(ruta, "rb") as f:
        if f.read(len(MAGIA)) != MAGIA:
            raise ErrorCopia("no es una copia de Halo Stack (.halo)")
        n = struct.unpack(">I", f.read(4))[0]
        if not 0 < n < 1_000_000:
            raise ErrorCopia("cabecera dañada")
        return json.loads(f.read(n).decode("utf-8"))


def descifrar(origen: Path, destino: Path, llave: bytes):
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    aes = AESGCM(llave)
    with open(origen, "rb") as fi, open(destino, "wb") as fo:
        fi.read(len(MAGIA))
        n = struct.unpack(">I", fi.read(4))[0]
        cab_b = fi.read(n)
        cab = json.loads(cab_b.decode("utf-8"))
        ad, base = hashlib.sha256(cab_b).digest(), base64.b64decode(cab["nonce"])
        i, final = 0, False
        while not final:
            largo = fi.read(4)
            if len(largo) < 4:
                raise ErrorCopia("la copia está incompleta (cortada)")
            ct = fi.read(struct.unpack(">I", largo)[0])
            for marca in (0, 1):
                try:
                    fo.write(aes.decrypt(base + struct.pack(">I", i), ct, ad + struct.pack(">IB", i, marca)))
                    final = bool(marca)
                    break
                except InvalidTag:
                    continue
            else:
                raise ErrorCopia("la llave no es la de esta copia, o el archivo fue cambiado")
            i += 1


def llave_de(cab: dict, boveda=None, contrasena: str | None = None, llave: bytes | None = None) -> bytes:
    """La llave para abrir una copia: la que trae el celular, la de esta PC si es la misma, o la contrasena."""
    from .boveda import abrir_con_clave, verificador
    candidatas = []
    if llave:
        candidatas.append(llave)
    if boveda is not None and not boveda.bloqueada:
        candidatas.append(boveda._clave)
    if contrasena and cab.get("contrasena"):
        k = abrir_con_clave(cab["contrasena"], contrasena)
        if k is None:
            raise ErrorCopia("La contraseña no es correcta para esta copia")
        candidatas.append(k)
    for k in candidatas:
        if k and verificador(k) == cab.get("verificador"):
            return k
    if contrasena or llave:
        raise ErrorCopia("Esa llave no abre esta copia (es de otra bóveda)")
    raise ErrorCopia("Esta copia es de otra bóveda: ábrela con tu contraseña o con la huella del celular")


# ------------------------------------------------------------------ armar y abrir el paquete
def _config_sin_accesos(cfg) -> dict:
    datos = copy.deepcopy(cfg.datos)
    for seccion, clave in NO_CONFIG:
        if isinstance(datos.get(seccion), dict):
            datos[seccion].pop(clave, None)
    return datos


def _quieta(f: Path, tmp: str) -> Path:
    """Una base en uso se copia por SQLite: el archivo solo no trae lo ultimo que se guardo."""
    if f.suffix != ".db":
        return f
    copia = Path(tmp) / f"copia-{f.name}"
    try:
        copiar(f, copia)
    except sqlite3.OperationalError:
        raise
    except sqlite3.DatabaseError as e:  # dañada: se guarda tal cual y lo demas sigue (es cuando mas falta hace una copia)
        log.warning("[copias] %s esta dañada; va en la copia como esta: %s", f.name, e)
        return f
    return copia


def armar_paquete(estado, destino_zip: Path):
    cfg, mem = estado.cfg, estado.mem
    raiz = Path(cfg.carpeta)
    with tempfile.TemporaryDirectory() as tmp:
        copia_db = Path(tmp) / "memoria.db"
        with mem._lock:
            mem.db.execute("VACUUM INTO ?", (str(copia_db),))
            cuenta = mem.estadisticas()  # de ese mismo momento: un recuerdo que llegue ahora no esta en la copia
        import tomli_w
        with zipfile.ZipFile(destino_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.write(copia_db, "memoria.db")
            z.writestr("config.toml", tomli_w.dumps(_config_sin_accesos(cfg)))
            for nombre in INCLUIR_ARCHIVOS:
                f = raiz / nombre
                if f.is_file():
                    z.write(_quieta(f, tmp), nombre)
            docs = getattr(estado.asistente, "carpeta_documentos", None)
            for carpeta in INCLUIR_CARPETAS:
                base = Path(docs) if carpeta == "documentos" and docs else raiz / carpeta
                if not base.is_dir():
                    continue
                for f in sorted(base.rglob("*")):
                    if f.is_file() and not f.is_symlink() and not f.name.endswith(("-wal", "-shm")) and f.name != "antes_de_organizar.db":
                        rel = f.relative_to(base).as_posix()
                        z.write(_quieta(f, tmp), f"{carpeta}/{rel}", compress_type=zipfile.ZIP_STORED
                                if f.suffix.lower() in (".gz", ".webp", ".jpg", ".png", ".pdf", ".zip", ".mp3")
                                else zipfile.ZIP_DEFLATED)
            z.writestr("manifest.json", json.dumps({
                "creado": datetime.now().isoformat(timespec="seconds"),
                **{k: v for k, v in cuenta.items() if k in ("recuerdos", "conversaciones", "fotos")},
                "boveda": len(estado.boveda.lista()) if estado.boveda else 0}, ensure_ascii=False))


def _ruta_segura(nombre: str) -> bool:
    p = Path(nombre)
    return not p.is_absolute() and ".." not in p.parts and not nombre.startswith(("/", "\\"))


def _poner(f: Path, destino: Path):
    if f.suffix == ".db":
        if not base.sana(f):  # se guardo ya dañada: se queda la de ahora
            log.warning("[copias] %s esta dañada en la copia; no se cambia", f.name)
            return
        return base.restaurar(f, destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".tmp")
    shutil.copyfile(f, tmp)
    os.replace(tmp, destino)


async def restaurar_paquete(estado, zip_ruta: Path) -> dict:
    """Deja el sistema como estaba en la copia (antes guarda una copia de lo actual en 'respaldos')."""
    cfg, mem = estado.cfg, estado.mem
    raiz = Path(cfg.carpeta)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        with zipfile.ZipFile(zip_ruta) as z:
            nombres = [n for n in z.namelist() if _ruta_segura(n)]
            if "memoria.db" not in nombres:
                raise ErrorCopia("la copia no tiene la base de datos")
            for n in nombres:
                z.extract(n, t)
        con = sqlite3.connect(t / "memoria.db")
        try:
            if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ErrorCopia("la base de la copia está dañada")
        finally:
            con.close()
        # todo lo que se va a cambiar, no solo la memoria: lo aprendido por la camara, los papeles, los habitos...
        (raiz / "respaldos").mkdir(parents=True, exist_ok=True)
        antes = raiz / "respaldos" / f"antes-de-restaurar-{datetime.now():%Y%m%d-%H%M%S}.zip"
        try:
            await asyncio.to_thread(armar_paquete, estado, antes)
        except BaseException:
            antes.unlink(missing_ok=True)  # a medias no sirve y parece una copia buena
            raise
        rep = await mem.importar(t / "memoria.db", "reemplazar")
        rep["todo_lo_anterior"] = antes.name
        for quien in ("aprender", "objetos", "papeles", "casa"):
            if getattr(estado, quien, None) is not None:
                getattr(estado, quien).cerrar()  # su base se reemplaza; se abre sola la proxima vez
        docs = getattr(estado.asistente, "carpeta_documentos", None)
        for carpeta in INCLUIR_CARPETAS:
            src = t / carpeta
            if not src.is_dir():
                continue
            dst = Path(docs) if carpeta == "documentos" and docs else raiz / carpeta
            for f in src.rglob("*"):
                if f.is_file():
                    _poner(f, dst / f.relative_to(src))
        for nombre in INCLUIR_ARCHIVOS:
            if (t / nombre).is_file():
                _poner(t / nombre, raiz / nombre)
        if (t / "config.toml").is_file():  # ajustes: se respetan las sesiones y accesos de esta PC
            import tomllib
            with open(t / "config.toml", "rb") as f:
                viejo = tomllib.load(f)
            for seccion, clave in NO_CONFIG:
                if isinstance(viejo.get(seccion), dict):
                    viejo[seccion].pop(clave, None)
            # «Solo costo cero»: una copia de antes no puede apagarlo
            costo_actual = bool(cfg["modelo"].get("solo_costo_cero", False))
            servidor_actual = copy.deepcopy(cfg.datos.get("servidor", {}))
            for k, v in viejo.items():
                if isinstance(v, dict) and isinstance(cfg.datos.get(k), dict):
                    cfg.datos[k].update(v)
                else:
                    cfg.datos[k] = v
            cfg.datos["servidor"] = {**cfg.datos.get("servidor", {}), **{k: servidor_actual[k] for k in
                                                                         ("puerto", "acceso") if k in servidor_actual}}
            cfg.datos["modelo"]["solo_costo_cero"] = costo_actual
            cfg.guardar()
        rep["restaurado"] = True
        return rep


# ------------------------------------------------------------------ destinos
def _carpeta_local(cfg) -> Path | None:
    c = (cfg.datos.get("copias") or {}).get("carpeta") or ""
    return Path(os.path.expandvars(os.path.expanduser(c))) if c else None


def carpetas_sugeridas() -> list[dict]:
    """Carpetas de Google Drive (y otras nubes personales) que tu PC ya sincroniza, si existen. La nube principal es
    tu Google Drive por su API; WorkDrive no se usa (es la cuenta del trabajo)."""
    casa, salida = Path.home(), []
    candidatas = [("OneDrive", os.environ.get("OneDrive") or str(casa / "OneDrive")),
                  ("Google Drive", "G:\\My Drive"), ("Google Drive", "G:\\Mi unidad"),
                  ("Google Drive", str(casa / "Google Drive")), ("Dropbox", str(casa / "Dropbox"))]
    for nombre, ruta in candidatas:
        if ruta and Path(ruta).is_dir():
            salida.append({"nombre": nombre, "ruta": str(Path(ruta) / "Halo Stack - Copias")})
    return salida


class Drive:
    def __init__(self, google):
        self.g = google
        self._carpeta: str | None = None

    async def carpeta(self) -> str:
        if self._carpeta:
            return self._carpeta
        api = "https://www.googleapis.com/drive/v3/files"
        q = f"name='{CARPETA_DRIVE}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
        r = (await self.g.api("GET", api, params={"q": q, "fields": "files(id)", "spaces": "drive"})).json()
        if r.get("files"):
            self._carpeta = r["files"][0]["id"]
        else:
            r = (await self.g.api("POST", api, json={"name": CARPETA_DRIVE,
                                                     "mimeType": "application/vnd.google-apps.folder"})).json()
            self._carpeta = r["id"]
        return self._carpeta

    async def subir(self, ruta: Path) -> dict:
        r = await self.g.api("POST", "https://www.googleapis.com/upload/drive/v3/files",
                             params={"uploadType": "resumable"},
                             json={"name": ruta.name, "parents": [await self.carpeta()]},
                             headers_extra={"X-Upload-Content-Type": "application/octet-stream",
                                            "X-Upload-Content-Length": str(ruta.stat().st_size)})
        sesion = r.headers.get("location")
        if not sesion:
            raise ErrorCopia("Google Drive no abrió la subida")
        datos = await asyncio.to_thread(ruta.read_bytes)
        r = await self.g.api("PUT", sesion, content=datos, timeout=900,
                             headers_extra={"Content-Type": "application/octet-stream"})
        return r.json()

    async def lista(self) -> list[dict]:
        q = f"'{await self.carpeta()}' in parents and trashed=false and name contains '{EXT}'"
        r = (await self.g.api("GET", "https://www.googleapis.com/drive/v3/files",
                              params={"q": q, "fields": "files(id,name,size,createdTime)", "orderBy": "createdTime desc",
                                      "pageSize": 100})).json()
        return [{"nombre": f["name"], "id": f["id"], "tam": int(f.get("size") or 0), "donde": "drive",
                 "fecha": f.get("createdTime", "")} for f in r.get("files", [])]

    async def bajar(self, id_: str, destino: Path):
        r = await self.g.api("GET", f"https://www.googleapis.com/drive/v3/files/{id_}", params={"alt": "media"},
                             timeout=900)
        await asyncio.to_thread(destino.write_bytes, r.content)

    async def borrar(self, id_: str):
        await self.g.api("DELETE", f"https://www.googleapis.com/drive/v3/files/{id_}")


# ------------------------------------------------------------------ hacer, listar, restaurar
def ajustes(cfg) -> dict:
    c = {"automatica": True, "cada_horas": 24, "guardar": 10, "google_drive": True, "carpeta": "",
         **(cfg.datos.get("copias") or {})}
    return c


async def hacer(estado, motivo: str = "a mano") -> dict:
    cfg, b = estado.cfg, estado.boveda
    if b is None or b.bloqueada:
        raise ErrorCopia("La bóveda está bloqueada: ábrela antes de hacer copias")
    sobre = b.sobre_contrasena()
    if sobre is None:
        raise ErrorCopia("Primero pon tu contraseña de la bóveda (con ella se abre la copia si pierdes el celular)")
    if ESTADO.get("estado") == "haciendo":
        raise ErrorCopia("Ya se está haciendo una copia")
    a = ajustes(cfg)
    ESTADO.clear()
    ESTADO.update({"estado": "haciendo", "inicio": time.time(), "motivo": motivo})
    from .boveda import verificador
    nombre = f"HaloStack-copia-{datetime.now():%Y%m%d-%H%M%S}{EXT}"
    locales = Path(cfg.carpeta) / "respaldos" / "copias"
    locales.mkdir(parents=True, exist_ok=True)
    destino = locales / nombre
    donde, errores = ["esta PC"], []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            z = Path(tmp) / "sistema.zip"
            await asyncio.to_thread(armar_paquete, estado, z)
            await asyncio.to_thread(cifrar, z, destino, b._clave, {
                "creado": datetime.now().isoformat(timespec="seconds"), "verificador": verificador(b._clave),
                "contrasena": sobre})
        _podar_local(locales, 3)
        carpeta = _carpeta_local(cfg)
        if carpeta:
            try:
                carpeta.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(shutil.copyfile, destino, carpeta / nombre)
                _podar_local(carpeta, int(a["guardar"]))
                donde.append(str(carpeta))
            except Exception as e:
                errores.append(f"carpeta: {e}")
        if a.get("google_drive") and estado.google.conectada:
            try:
                d = Drive(estado.google)
                await d.subir(destino)
                for viejo in (await d.lista())[int(a["guardar"]):]:
                    await d.borrar(viejo["id"])
                donde.append("Google Drive")
            except Exception as e:
                errores.append(f"Google Drive: {str(e)[:160]}")
        ESTADO.update({"estado": "lista", "fin": time.time(), "nombre": nombre, "tam": destino.stat().st_size,
                       "donde": donde, "errores": errores})
        cfg.datos.setdefault("copias", {})["ultima"] = time.time()
        cfg.guardar()
        log.info("[copias] %s (%d KB) en: %s%s", nombre, destino.stat().st_size // 1024, ", ".join(donde),
                 f"; fallos: {errores}" if errores else "")
        return dict(ESTADO)
    except Exception as e:
        destino.unlink(missing_ok=True)
        ESTADO.update({"estado": "error", "error": str(e)[:200]})
        raise


def _podar_local(carpeta: Path, guardar: int):
    archivos = sorted(carpeta.glob(f"HaloStack-copia-*{EXT}"), reverse=True)
    for viejo in archivos[max(1, guardar):]:
        viejo.unlink(missing_ok=True)


async def lista(estado) -> list[dict]:
    salida = []
    vistos = set()
    for donde, carpeta in (("esta PC", Path(estado.cfg.carpeta) / "respaldos" / "copias"),
                           ("carpeta", _carpeta_local(estado.cfg))):
        if carpeta and carpeta.is_dir():
            for f in sorted(carpeta.glob(f"*{EXT}"), reverse=True):
                salida.append({"nombre": f.name, "donde": donde, "tam": f.stat().st_size,
                               "fecha": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds")})
                vistos.add(f.name)
    if estado.google.conectada and ajustes(estado.cfg).get("google_drive"):
        try:
            salida += await Drive(estado.google).lista()
        except Exception as e:
            log.info("[copias] no pude ver las copias de Drive: %s", e)
    return sorted(salida, key=lambda x: x["nombre"], reverse=True)


async def traer(estado, nombre: str, donde: str, destino: Path) -> Path:
    if Path(nombre).name != nombre or not nombre.endswith(EXT):
        raise ErrorCopia("nombre de copia inválido")
    if donde == "drive":
        d = Drive(estado.google)
        f = next((x for x in await d.lista() if x["nombre"] == nombre), None)
        if f is None:
            raise ErrorCopia("No encontré esa copia en Google Drive")
        await d.bajar(f["id"], destino)
        return destino
    carpeta = Path(estado.cfg.carpeta) / "respaldos" / "copias" if donde == "esta PC" else _carpeta_local(estado.cfg)
    if not carpeta or not (carpeta / nombre).is_file():
        raise ErrorCopia("No encontré esa copia")
    shutil.copyfile(carpeta / nombre, destino)
    return destino


async def restaurar(estado, archivo: Path, contrasena: str | None = None, llave: bytes | None = None) -> dict:
    cab = leer_cabecera(archivo)
    k = llave_de(cab, estado.boveda, contrasena, llave)
    ESTADO.update({"estado": "restaurando", "inicio": time.time()})
    try:
        with tempfile.TemporaryDirectory() as tmp:
            z = Path(tmp) / "sistema.zip"
            await asyncio.to_thread(descifrar, archivo, z, k)
            rep = await restaurar_paquete(estado, z)
        if estado.boveda is not None:
            estado.boveda.cargar(k)  # la base nueva queda abierta en esta PC (y su llave protegida por Windows)
        ESTADO.update({"estado": "restaurada", "fin": time.time()})
        log.info("[copias] restaurada %s", archivo.name)
        return rep
    except Exception as e:
        ESTADO.update({"estado": "error", "error": str(e)[:200]})
        raise


def _probar(archivo: Path, llave: bytes) -> dict:
    """Abre una copia en una carpeta aparte, sin tocar nada del sistema: descifra, desempaca y revisa la base."""
    out = {"nombre": archivo.name, "problemas": []}
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / "sistema.zip"
        descifrar(archivo, z, llave)
        with zipfile.ZipFile(z) as zf:
            malos = zf.testzip()
            if malos:
                out["problemas"].append(f"archivo dañado dentro de la copia: {malos}")
            nombres = zf.namelist()
            out["archivos"] = len(nombres)
            manifest = json.loads(zf.read("manifest.json")) if "manifest.json" in nombres else {}
            if "memoria.db" not in nombres:
                out["problemas"].append("la copia no tiene la base de datos")
                return out
            zf.extract("memoria.db", tmp)
        con = sqlite3.connect(Path(tmp) / "memoria.db")
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                out["problemas"].append("la base de la copia está dañada")
            out["recuerdos"] = con.execute("SELECT count(*) FROM recuerdos").fetchone()[0]
            out["boveda"] = con.execute("SELECT count(*) FROM boveda").fetchone()[0]
        finally:
            con.close()
        if manifest.get("recuerdos") is not None and manifest["recuerdos"] != out["recuerdos"]:
            out["problemas"].append(f"faltan recuerdos: el resumen dice {manifest['recuerdos']}, "
                                    f"la base tiene {out['recuerdos']}")
        out["creada"] = manifest.get("creado")
    return out


async def probar(estado) -> dict:
    """Prueba de restauracion: abre la copia mas nueva de esta PC (como si fuera a restaurarla) y revisa que este
    completa, sin cambiar nada. Se guarda el resultado en los ajustes de copias."""
    carpeta = Path(estado.cfg.carpeta) / "respaldos" / "copias"
    archivos = sorted(carpeta.glob(f"HaloStack-copia-*{EXT}"), reverse=True) if carpeta.is_dir() else []
    r = {"cuando": time.time(), "ok": False}
    try:
        if not archivos:
            raise ErrorCopia("no hay ninguna copia en esta PC para probar")
        cab = leer_cabecera(archivos[0])
        k = llave_de(cab, estado.boveda)
        r.update(await asyncio.to_thread(_probar, archivos[0], k))
        r["ok"] = not r["problemas"]
    except Exception as e:  # noqa: BLE001
        r["problemas"] = [str(e)[:200]]
    estado.cfg.datos.setdefault("copias", {})["prueba"] = r
    estado.cfg.guardar()
    log.info("[copias] prueba de restauracion: %s", "bien" if r["ok"] else r.get("problemas"))
    return r


async def programar(estado):
    """Copia automatica (por defecto una vez al dia), solo si la boveda tiene contrasena. Y una vez al mes la
    prueba de restauracion (si falla, te avisa: una copia que no abre no sirve de nada)."""
    await asyncio.sleep(300)
    while True:
        try:
            a = ajustes(estado.cfg)
            vence = float(a.get("ultima") or 0) + float(a.get("cada_horas", 24)) * 3600
            if (a.get("automatica") and time.time() >= vence and estado.boveda is not None
                    and not estado.boveda.bloqueada and estado.boveda.sobre_contrasena() is not None):
                await hacer(estado, "automática")
            prueba = estado.cfg.datos.get("copias", {}).get("prueba") or {}
            if (time.time() - float(prueba.get("cuando") or 0) > 30 * 86400 and estado.boveda is not None
                    and not estado.boveda.bloqueada):
                r = await probar(estado)
                if not r["ok"] and getattr(estado, "proactivo", None) is not None:
                    await estado.proactivo.avisar(
                        "La copia de seguridad más nueva no se pudo abrir completa: " + "; ".join(r["problemas"]),
                        "🛠️ Copias de seguridad: la prueba falló")
        except Exception as e:
            log.warning("[copias] la copia automatica fallo: %s", str(e)[:200])
        await asyncio.sleep(1800)

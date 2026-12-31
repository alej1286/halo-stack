"""Apps para los lentes Halo: instalarlas, gestionarlas, probarlas en el emulador y compartirlas.

Cada app es un modulo independiente: una carpeta en HaloStack/apps/<id>/ con su programa Lua (lo que corre en los
lentes) y app.json (nombre, version, autor, licencia, permisos). El Lua es el del SDK oficial de Brilliant Labs
(frame.*), sin nada propio de Halo Stack: por eso lo de otros entra tal cual y lo tuyo le sirve a cualquiera.

Se agregan de cuatro formas: un archivo (.haloapp, .zip o .lua), un enlace de GitHub, "Nueva app" para programarla
ahi mismo, o a mano: se deja la carpeta o el archivo en HaloStack/apps y aparece sola en la lista.

Seguridad: una app nueva entra apagada y con los permisos que su codigo de verdad usa a la vista. Corre en un proceso
aparte, sin acceso a tu memoria, cuentas ni archivos. Si su codigo cambia y pide mas, se vuelve a apagar.
Quitar no borra: la app pasa a apps/_quitadas y se puede recuperar.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath

log = logging.getLogger("cerebro")

FORMATO = "halo-app/1"
MAX_APP = 4_000_000          # descomprimida (los lentes guardan unos 120 KB; el resto son textos y capturas)
MAX_ZIP = 60_000_000         # un repositorio entero de GitHub
TOPE_LENTES = 120_000        # lo que cabe de Lua en los lentes, segun la documentacion oficial
EXTENSIONES = {".lua", ".json", ".md", ".txt", ".png", ".jpg", ".jpeg", ".bin", ".py", ""}
PERMISOS = {
    "camara": (r"\bframe\s*\.\s*camera\b", "Usar la cámara"),
    "microfono": (r"\bframe\s*\.\s*microphone\b", "Oír por el micrófono"),
    "notificaciones": (r"\bframe\s*\.\s*ancs\b", "Leer las notificaciones del celular"),
    "bluetooth": (r"\bframe\s*\.\s*bluetooth\b|['\"]data\.min['\"]|['\"]data['\"]", "Hablar con su programa por Bluetooth"),
    "parlante": (r"\bframe\s*\.\s*(?:speaker|sound)\b", "Sonar por el parlante"),
    "movimiento": (r"\bframe\s*\.\s*imu\b", "Sentir movimiento y golpecitos"),
    "archivos": (r"\bframe\s*\.\s*file\b", "Guardar datos propios en los lentes"),
}
# acceso a frame.* con el nombre armado en partes: no se puede saber que usa, asi que se piden todos
DISIMULADO = re.compile(r"\bframe\s*\[|=\s*frame\s*(?:$|[\n;,)])|\b(?:load|loadstring)\s*\(|_G\s*\[|_ENV", re.M)
DE_HALO = "halo."  # las apps que vienen con Halo Stack: corren en la PC, no son un paquete Lua (el punto no cabe en un id instalado)


def ficha_de_halo(id_: str, nombre: str, descripcion: str, permisos: list[tuple[str, str]], activa: bool) -> dict:
    """Una app de Halo con los mismos campos que una instalada, para que salga en la misma lista."""
    return {"id": DE_HALO + id_, "nombre": nombre, "version": "1.0", "autor": "Halo Stack", "descripcion": descripcion, "licencia": "",
            "origen": "", "entrada": "", "archivos": [], "permisos": [{"id": i, "texto": t, "nuevo": False} for i, t in permisos],
            "activa": activa, "cambio_permisos": False, "error": "", "libs": [], "faltan": [], "disimula": False, "espera_programa": False,
            "bytes_lua": 0, "cabe": True, "corriendo": False, "agregada": 0, "de_halo": True}


REQUIERE = re.compile(r"require\s*\(?\s*['\"]([\w./-]+)['\"]")
# librerias del SDK oficial: las pone quien corre la app, no hace falta que vengan en el paquete
LIBS_SDK = {"audio", "battery", "camera", "code", "data", "image_sprite_block", "imu", "plain_text", "sprite",
            "sprite_coords", "tap", "text_page", "text_sprite_block"}

PLANTILLA = '''-- {nombre}
-- Corre en los lentes Halo (Lua 5.4, pantalla redonda de 256 x 256).
-- API: https://docs.brilliant.xyz/halo/halo-sdk-lua

local cuenta = 0

local function pintar()
    frame.display.clear(0)
    frame.display.text('Hola, Halo', 84, 100, 0x00B4DC)
    frame.display.text('Toques: ' .. cuenta, 84, 130, 0xFFFFFF)
    frame.display.show()
end

frame.button.single(function()
    cuenta = cuenta + 1
    pintar()
end)

frame.button.long(function()
    cuenta = 0
    pintar()
end)

pintar()
while true do
    frame.sleep(0.05)
end
'''

LANZADOR = '''"""Runs this app on your Brilliant Labs Halo glasses, or in the official emulator.

    pip install brilliant-msg halo-emulator
    python run.py               # real Halo glasses, over Bluetooth
    python run.py --emulator    # no hardware: saves the screen to screen.png
"""
import argparse
import asyncio
from pathlib import Path

HERE = Path(__file__).parent
ENTRY = {entrada!r}
FILES = {archivos!r}
SDK_LIBS = {libs!r}


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--emulator", action="store_true")
    p.add_argument("--seconds", type=float, default=0, help="stop by itself after this time")
    a = p.parse_args()
    if a.emulator:
        from halo_emulator import EmulatorBrilliantMsg, HaloEmulator
        halo = EmulatorBrilliantMsg(HaloEmulator())
    else:
        from brilliant_msg import BrilliantMsg
        halo = BrilliantMsg()
    await halo.connect()
    try:
        if SDK_LIBS:
            await halo.upload_stdlua_libs(lib_names=SDK_LIBS)
        for f in FILES:
            await halo.upload_frame_app(local_filename=str(HERE / f), frame_filename=f)
        await halo.start_frame_app(frame_app_name=ENTRY[:-4], await_print=False)
        print("Running. Ctrl+C to stop.")
        await asyncio.sleep(a.seconds or (3 if a.emulator else 10**8))
        if a.emulator:
            halo.get_framebuffer().save("screen.png")
            print("Saved screen.png")
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await halo.stop_frame_app()
        await halo.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
'''


class ErrorApp(Exception):
    pass


def _id(nombre: str) -> str:
    t = unicodedata.normalize("NFKD", nombre or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40] or "app"


def _sin_comentarios(lua: str) -> str:
    lua = re.sub(r"--\[(=*)\[.*?\]\1\]", " ", lua, flags=re.S)
    return re.sub(r"--[^\n]*", " ", lua)


def _ruta_ok(nombre: str) -> bool:
    p = PurePosixPath(nombre)
    return (bool(nombre) and not p.is_absolute() and ".." not in p.parts and "\\" not in nombre and ":" not in nombre
            and not any(x.startswith(".") for x in p.parts) and len(nombre) < 200)


def analizar(archivos: dict[str, bytes]) -> dict:
    """Que usa de verdad el codigo (no lo que dice app.json)."""
    codigo = {n: _sin_comentarios(b.decode("utf-8", "replace")) for n, b in archivos.items() if n.endswith(".lua")}
    junto = "\n".join(codigo.values())
    disimula = bool(DISIMULADO.search(junto))
    permisos = sorted(p for p, (rx, _) in PERMISOS.items() if disimula or re.search(rx, junto))
    pide = {m for t in codigo.values() for m in REQUIERE.findall(t)}
    libs = sorted({m.split(".")[0] for m in pide if f"{m}.lua" not in archivos and m.split(".")[0] in LIBS_SDK})
    faltan = sorted(m for m in pide if f"{m}.lua" not in archivos and m.split(".")[0] not in LIBS_SDK)
    return {"permisos": permisos, "libs": libs, "faltan": faltan, "disimula": disimula,
            "bytes_lua": sum(len(b) for n, b in archivos.items() if n.endswith(".lua")),
            # espera ordenes de un programa en el celular o la PC: sola puede no mostrar nada
            "espera_programa": "receive_callback" in junto or "data" in libs}


class AppsLentes:
    def __init__(self, carpeta: Path, emulador=None):
        self.raiz = Path(carpeta) / "apps"
        self.quitadas = self.raiz / "_quitadas"
        self.archivo_estado = self.raiz / "_estado.json"
        self.emulador = emulador
        self._candado = threading.RLock()
        self.corriendo: str | None = None
        self._proc: subprocess.Popen | None = None
        self._turno = 0
        self.aviso = ""  # "preparando", error...
        self.ultimo_png: str | None = None
        self._tareas: set = set()
        self._bucle: asyncio.AbstractEventLoop | None = None

    # ------------------------------------------------------------------ guardar y leer
    def _estado(self) -> dict:
        try:
            return json.loads(self.archivo_estado.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _poner_estado(self, id_: str, **k):
        with self._candado:
            e = self._estado()
            e[id_] = {**e.get(id_, {}), **k}
            self.raiz.mkdir(parents=True, exist_ok=True)
            tmp = self.archivo_estado.with_suffix(".tmp")
            tmp.write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.archivo_estado)

    def _dir(self, id_: str) -> Path:
        if str(id_ or "").startswith(DE_HALO):
            raise ErrorApp("esta app viene con Halo: se enciende y se apaga con su interruptor, no se edita ni se quita")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,48}", id_ or "") or not (self.raiz / id_).is_dir():
            raise ErrorApp("esa app no está instalada")
        return self.raiz / id_

    @staticmethod
    def _archivos(d: Path) -> dict[str, bytes]:
        salida, total = {}, 0
        for f in sorted(d.rglob("*")):
            if f.is_symlink() or not f.is_file() or f.suffix.lower() not in EXTENSIONES:
                continue
            n = f.relative_to(d).as_posix()
            total += f.stat().st_size
            if total > MAX_APP:
                raise ErrorApp("la app pesa más de 4 MB")
            if _ruta_ok(n):
                salida[n] = f.read_bytes()
        return salida

    @staticmethod
    def _entrada(archivos: dict[str, bytes], pedida: str = "") -> str:
        if pedida in archivos and pedida.endswith(".lua"):
            return pedida
        if "main.lua" in archivos:
            return "main.lua"
        sueltos = [n for n in archivos if n.endswith(".lua") and not n.endswith(".min.lua")]
        if len(sueltos) == 1:
            return sueltos[0]
        requeridos = {f"{m}.lua" for n in sueltos for m in REQUIERE.findall(archivos[n].decode("utf-8", "replace"))}
        quedan = [n for n in sueltos if n not in requeridos]
        if len(quedan) == 1:
            return quedan[0]
        raise ErrorApp("no encuentro cuál es el programa principal (falta main.lua)")

    def ficha(self, id_: str) -> dict:
        d = self._dir(id_)
        archivos = self._archivos(d)
        try:
            m = json.loads(archivos.get("app.json") or b"{}")
            m = m if isinstance(m, dict) else {}
        except ValueError:
            m = {}
        error = ""
        try:
            entrada = self._entrada(archivos, str(m.get("entry") or ""))
        except ErrorApp as e:
            entrada, error = "", str(e)
        a = analizar(archivos)
        e = self._estado().get(id_, {})
        nuevos = sorted(set(a["permisos"]) - set(e.get("permisos_ok") or []))
        activa = bool(e.get("activa")) and not nuevos and not error
        return {"id": id_, "nombre": str(m.get("name") or id_)[:60], "version": str(m.get("version") or "1.0.0")[:20],
                "autor": str(m.get("author") or "")[:80], "descripcion": str(m.get("description") or "")[:400],
                "licencia": str(m.get("license") or "")[:60], "origen": str(m.get("source") or "")[:300],
                "entrada": entrada, "archivos": [n for n in archivos if n.endswith(".lua")],
                "permisos": [{"id": p, "texto": PERMISOS[p][1], "nuevo": p in nuevos} for p in a["permisos"]],
                "activa": activa, "cambio_permisos": bool(e.get("activa")) and bool(nuevos), "error": error,
                "libs": a["libs"], "faltan": a["faltan"], "disimula": a["disimula"],
                "espera_programa": a["espera_programa"], "bytes_lua": a["bytes_lua"],
                "cabe": a["bytes_lua"] <= TOPE_LENTES, "corriendo": self.corriendo == id_,
                "agregada": e.get("agregada") or d.stat().st_mtime}

    def lista(self) -> dict:
        with self._candado:
            self.raiz.mkdir(parents=True, exist_ok=True)
            avisos = self._recoger_sueltos()
            apps = []
            for d in sorted(self.raiz.iterdir()):
                if not d.is_dir() or d.name.startswith(("_", ".")):
                    continue
                if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,48}", d.name):  # carpeta dejada a mano con otro nombre
                    try:
                        libre = self._libre(_id(d.name))
                        d = d.rename(self.raiz / libre)
                    except OSError as e:
                        avisos.append(f"{d.name}: {e}")
                        continue
                try:
                    apps.append(self.ficha(d.name))
                except (ErrorApp, OSError) as e:
                    avisos.append(f"{d.name}: {e}")
            quitadas = []
            if self.quitadas.is_dir():
                for d in sorted(self.quitadas.iterdir(), reverse=True):
                    if d.is_dir():
                        nombre = d.name.rsplit("--", 1)[0]
                        try:
                            nombre = json.loads((d / "app.json").read_text(encoding="utf-8")).get("name") or nombre
                        except (OSError, ValueError, AttributeError):
                            pass
                        quitadas.append({"id": d.name, "nombre": nombre})
            apps.sort(key=lambda a: a["nombre"].lower())
            return {"apps": apps, "quitadas": quitadas[:50], "avisos": avisos, "carpeta": str(self.raiz),
                    "corriendo": self.corriendo, "aviso": self.aviso}

    def _recoger_sueltos(self) -> list[str]:
        """Archivos dejados a mano en la carpeta: se instalan (apagados) y el original pasa a _agregados."""
        avisos = []
        for f in list(self.raiz.iterdir()):
            if not f.is_file() or f.suffix.lower() not in (".haloapp", ".zip", ".lua") or f.name.startswith("_"):
                continue
            if time.time() - f.stat().st_mtime < 2:
                continue  # todavia se esta copiando
            try:
                self.importar(f.name, f.read_bytes(), "carpeta apps")
                destino = self.raiz / "_agregados"
                destino.mkdir(exist_ok=True)
                f.replace(destino / f.name)
            except (ErrorApp, OSError) as e:
                avisos.append(f"{f.name}: {e}")
        return avisos

    def _libre(self, id_: str) -> str:
        n, base = 2, id_
        while (self.raiz / id_).exists():
            id_, n = f"{base[:36]}-{n}", n + 1
        return id_

    # ------------------------------------------------------------------ agregar
    def _instalar(self, archivos: dict[str, bytes], nombre: str, origen: str, pedida: str = "") -> dict:
        try:
            m = json.loads(archivos.get("app.json") or b"{}")
            m = m if isinstance(m, dict) else {}
        except ValueError:
            raise ErrorApp("su app.json está dañado") from None
        entrada = self._entrada(archivos, pedida or str(m.get("entry") or ""))
        nombre = str(m.get("name") or nombre).strip()[:60] or "App"
        a = analizar(archivos)
        ficha = {**m, "format": FORMATO, "name": nombre, "version": str(m.get("version") or "1.0.0"),
                 "author": str(m.get("author") or ""), "description": str(m.get("description") or ""),
                 "license": str(m.get("license") or ""), "entry": entrada, "permissions": a["permisos"],
                 "source": str(m.get("source") or origen)}
        with self._candado:
            self.raiz.mkdir(parents=True, exist_ok=True)
            id_ = self._libre(_id(nombre))
            tmp = self.raiz / f"_nueva-{id_}"
            shutil.rmtree(tmp, ignore_errors=True)
            for n, b in archivos.items():
                d = tmp / n
                d.parent.mkdir(parents=True, exist_ok=True)
                d.write_bytes(b)
            (tmp / "app.json").write_text(json.dumps(ficha, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.rename(self.raiz / id_)
            self._poner_estado(id_, activa=False, permisos_ok=[], agregada=time.time())
        log.info("[apps] agregada %s (%s)", id_, origen[:120])
        return self.ficha(id_)

    @staticmethod
    def _abrir_zip(datos: bytes) -> dict[str, bytes]:
        try:
            z = zipfile.ZipFile(io.BytesIO(datos))
        except zipfile.BadZipFile:
            raise ErrorApp("no es un archivo de app (.haloapp o .zip)") from None
        salida, total = {}, 0
        with z:
            for i in z.infolist():
                n = i.filename
                if i.is_dir() or not _ruta_ok(n) or PurePosixPath(n).suffix.lower() not in EXTENSIONES:
                    continue
                if (i.external_attr >> 16) & 0o170000 == 0o120000:
                    continue  # enlace simbolico
                if i.file_size > MAX_APP:
                    continue
                total += i.file_size
                if total > MAX_ZIP * 2 or len(salida) > 6000:
                    raise ErrorApp("el paquete es demasiado grande")
                salida[n] = z.read(i)
        return salida

    @staticmethod
    def _candidatas(archivos: dict[str, bytes]) -> list[dict]:
        """Programas que hay dentro de un paquete o repositorio: los app.json, o cada Lua que es un programa."""
        fichas = [n for n in archivos if PurePosixPath(n).name == "app.json" and b"halo-app" in archivos[n]]
        if fichas:
            return [{"ruta": str(PurePosixPath(n).parent), "nombre": PurePosixPath(n).parent.name or "app"} for n in fichas]
        luas = {n: _sin_comentarios(b.decode("utf-8", "replace")) for n, b in archivos.items()
                if n.endswith(".lua") and not n.endswith(".min.lua")}
        requeridos = {(PurePosixPath(n).parent / f"{m}.lua").as_posix() for n, t in luas.items() for m in REQUIERE.findall(t)}
        prog = [n for n, t in luas.items() if n not in requeridos and "frame." in t and not re.search(r"(^|/)(tests?|spec)/", n)
                and re.search(r"\bwhile\s+true\b|\.(?:single|double|long|tap_callback|receive_callback)\s*\(|display\.", t)]
        # una libreria (devuelve una tabla y no corre nada) no es un programa
        prog = [n for n in prog if not (re.search(r"\n\s*return\s+[\w_]+\s*$", luas[n].rstrip()) and "while true" not in luas[n])]
        # el mismo programa copiado en varias carpetas sale una vez, y las librerias del SDK no son apps
        unicos = {}
        for n in sorted(prog, key=lambda n: (len(n), n)):
            if PurePosixPath(n).stem not in LIBS_SDK:
                unicos.setdefault(" ".join(luas[n].split()), n)
        prog = list(unicos.values())
        def nombre(n: str) -> str:
            partes = [PurePosixPath(n).stem, *reversed(PurePosixPath(n).parent.parts)]
            t = next((x for x in partes if x.lower() not in ("main", "app", "frame_app", "assets", "lua", "src", "lib")), "app")
            return re.sub(r"(?:[\s_-]*(?:frame|lua)?[\s_-]*app|[\s_-]+main)$", "", t, flags=re.I).replace("_", " ").strip() or t
        return [{"ruta": n, "nombre": nombre(n)} for n in sorted(prog)]

    def _separar(self, archivos: dict[str, bytes], ruta: str) -> tuple[dict[str, bytes], str]:
        """Lo que necesita UNA app de un paquete con muchas cosas: su carpeta (app.json) o su Lua y lo que pide."""
        licencia = next((archivos[n] for n in sorted(archivos, key=len)
                         if re.fullmatch(r"(?:[^/]+/)?LICEN[SC]E(?:\.(?:md|txt))?", n, re.I)), None)
        if ruta.endswith(".lua"):
            base = PurePosixPath(ruta).parent
            salida, cola = {}, [ruta]
            while cola:
                n = cola.pop()
                if n not in archivos:
                    continue
                corto = PurePosixPath(n).relative_to(base).as_posix()
                if corto in salida:
                    continue
                salida[corto] = archivos[n]
                cola += [(base / f"{m}.lua").as_posix() for m in REQUIERE.findall(archivos[n].decode("utf-8", "replace"))]
            entrada = PurePosixPath(ruta).name
        else:
            pre = "" if ruta in ("", ".") else ruta.rstrip("/") + "/"
            salida = {n[len(pre):]: b for n, b in archivos.items() if n.startswith(pre)}
            entrada = ""
        if licencia and "LICENSE" not in salida:
            salida["LICENSE"] = licencia
        if sum(map(len, salida.values())) > MAX_APP:
            raise ErrorApp("la app pesa más de 4 MB")
        return salida, entrada

    def importar(self, nombre: str, datos: bytes, origen: str = "archivo", ruta: str = "") -> dict:
        """Devuelve la app instalada, o {"elegir": [...]} si el paquete trae varias."""
        if len(datos) > MAX_ZIP:
            raise ErrorApp("el archivo pasa de 60 MB")
        base = Path(nombre).stem
        if nombre.lower().endswith(".lua"):
            if len(datos) > MAX_APP or b"\x00" in datos[:4000]:
                raise ErrorApp("ese .lua no es un programa de texto")
            return self._instalar({"main.lua": datos}, base.replace("_", " "), origen)
        archivos = self._abrir_zip(datos)
        cand = self._candidatas(archivos)
        if ruta:
            cand = [c for c in cand if c["ruta"] == ruta] or [c for c in cand if ruta != "." and (c["ruta"] + "/").startswith(ruta.rstrip("/") + "/")]
        if not cand:
            raise ErrorApp("ahí no hay ningún programa Lua para los lentes. Si es una app de celular o de Python, solo "
                           "se puede traer su parte Lua")
        if len(cand) > 1:
            return {"elegir": cand[:200]}
        solo, entrada = self._separar(archivos, cand[0]["ruta"])
        r = self._instalar(solo, cand[0]["nombre"] if len(archivos) > 1 and cand[0]["nombre"] != "app" else base, origen, entrada)
        if lic := self._licencia(solo):
            r = self._poner_ficha(r["id"], license=r["licencia"] or lic)
        return r

    @staticmethod
    def _licencia(archivos: dict[str, bytes]) -> str:
        t = " ".join(archivos.get("LICENSE", b"").decode("utf-8", "replace")[:1500].split()).lower()
        for clave, n in (("apache license", "Apache-2.0"), ("mit license", "MIT"), ("bsd 3-clause", "BSD-3-Clause"),
                         ("isc license", "ISC"), ("affero general public", "AGPL-3.0"), ("gnu general public", "GPL")):
            if clave in t:
                return n
        return "ver LICENSE" if t else ""

    def _poner_ficha(self, id_: str, **k) -> dict:
        d = self._dir(id_) / "app.json"
        try:
            m = json.loads(d.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            m = {"format": FORMATO, "name": id_, "version": "1.0.0", "entry": "main.lua"}
        d.write_text(json.dumps({**m, **k}, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.ficha(id_)

    async def importar_github(self, url: str, ruta: str = "") -> dict:
        m = re.match(r"^(?:https?://)?(?:www\.)?(?:github\.com|raw\.githubusercontent\.com)/([\w.-]+)/([\w.-]+?)(?:\.git)?"
                     r"(?:/(?:(?:tree|blob|raw)/)?([^?#]*))?(?:[?#].*)?$", (url or "").strip())
        if not m:
            raise ErrorApp("pega un enlace de GitHub (https://github.com/autor/proyecto)")
        import httpx
        autor, repo, resto = m.group(1), m.group(2), (m.group(3) or "").strip("/")
        rama, _, sub = resto.partition("/") if resto else ("", "", "")
        zip_url = f"https://codeload.github.com/{autor}/{repo}/zip/{rama or 'HEAD'}"
        datos = bytearray()
        async with httpx.AsyncClient(timeout=60, follow_redirects=False, headers={"User-Agent": "halo-stack"}) as c:
            async with c.stream("GET", zip_url) as r:
                if r.status_code == 404:
                    raise ErrorApp("no encuentro ese proyecto en GitHub (¿es privado?)")
                if r.status_code != 200:
                    raise ErrorApp(f"GitHub contestó {r.status_code}")
                async for t in r.aiter_bytes():
                    datos += t
                    if len(datos) > MAX_ZIP:
                        raise ErrorApp("ese proyecto pasa de 60 MB: baja solo la carpeta de la app y agrégala como .zip")

        def hacer():
            # GitHub mete todo en una carpeta "repo-rama": se quita para que las rutas sean las del proyecto
            dentro = {n.split("/", 1)[1]: b for n, b in self._abrir_zip(bytes(datos)).items() if "/" in n}
            cand = self._candidatas(dentro)
            quiere = ruta or sub
            if quiere:
                exacta = [x for x in cand if x["ruta"] == quiere]
                cand = exacta or [x for x in cand if (x["ruta"] + "/").startswith(quiere.rstrip("/") + "/")]
            if not cand:
                raise ErrorApp("ese proyecto no tiene ningún programa Lua para los lentes. Si es una app de celular o de "
                               "Python, solo se puede traer su parte Lua")
            if len(cand) > 1:
                return {"elegir": cand[:200]}
            solo, entrada = self._separar(dentro, cand[0]["ruta"])
            nombre = repo.replace("-", " ") if cand[0]["nombre"] == "app" else cand[0]["nombre"]
            f = self._instalar(solo, nombre, f"https://github.com/{autor}/{repo}", entrada)
            return self._poner_ficha(f["id"], author=f["autor"] or autor, license=f["licencia"] or self._licencia(solo))
        return await asyncio.to_thread(hacer)

    def crear(self, nombre: str) -> dict:
        nombre = " ".join((nombre or "").split())[:60] or "Mi app"
        return self._instalar({"main.lua": PLANTILLA.format(nombre=nombre).encode()}, nombre, "hecha aquí")

    # ------------------------------------------------------------------ programar y gestionar
    def codigo(self, id_: str, archivo: str) -> str:
        f = self._archivos(self._dir(id_)).get(archivo)
        if f is None or not archivo.endswith(".lua"):
            raise ErrorApp("ese archivo no existe")
        return f.decode("utf-8", "replace")

    def guardar_codigo(self, id_: str, archivo: str, texto: str) -> dict:
        d = self._dir(id_)
        if not _ruta_ok(archivo) or not archivo.endswith(".lua") or len(texto) > 400_000:
            raise ErrorApp("ese nombre de archivo no sirve (tiene que terminar en .lua)")
        f = d / archivo
        f.parent.mkdir(parents=True, exist_ok=True)
        if f.is_file():  # la version anterior queda al lado, por si acaso
            antes = d.parent / "_antes" / id_
            antes.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, antes / f"{time.strftime('%Y%m%d-%H%M%S')}-{Path(archivo).name}")
            for viejo in sorted(antes.iterdir())[:-20]:
                viejo.unlink(missing_ok=True)
        f.write_text(texto, encoding="utf-8", newline="\n")
        return self.ficha(id_)

    def cambiar(self, id_: str, d: dict) -> dict:
        campos = {"nombre": "name", "version": "version", "autor": "author", "descripcion": "description",
                  "licencia": "license"}
        k = {campos[c]: str(v).strip()[:400] for c, v in d.items() if c in campos}
        if k:
            self._poner_ficha(id_, **k)
        if "activa" in d:
            f = self.ficha(id_)
            if d["activa"] and f["error"]:
                raise ErrorApp(f["error"])
            # activarla es aceptar los permisos que su codigo usa ahora
            self._poner_estado(id_, activa=bool(d["activa"]),
                               **({"permisos_ok": [p["id"] for p in f["permisos"]]} if d["activa"] else {}))
        return self.ficha(id_)

    def quitar(self, id_: str) -> str:
        d = self._dir(id_)
        with self._candado:
            self.quitadas.mkdir(parents=True, exist_ok=True)
            destino = self.quitadas / f"{id_}--{time.strftime('%Y%m%d%H%M%S')}"
            d.rename(destino)
            self._poner_estado(id_, activa=False, permisos_ok=[])
        log.info("[apps] quitada %s (se puede recuperar)", id_)
        return destino.name

    def recuperar(self, nombre: str) -> dict:
        if not re.fullmatch(r"[a-z0-9-]+", nombre or "") or not (self.quitadas / nombre).is_dir():
            raise ErrorApp("esa app ya no está")
        with self._candado:
            id_ = self._libre(nombre.rsplit("--", 1)[0])
            (self.quitadas / nombre).rename(self.raiz / id_)
            self._poner_estado(id_, activa=False, permisos_ok=[], agregada=time.time())
        return self.ficha(id_)

    def exportar(self, id_: str) -> tuple[str, bytes]:
        """Paquete .haloapp (un .zip) que sirve sin Halo Stack: trae run.py, que usa solo el SDK oficial."""
        f = self.ficha(id_)
        if f["error"]:
            raise ErrorApp(f["error"])
        archivos = self._archivos(self._dir(id_))
        m = json.loads(archivos["app.json"]) if "app.json" in archivos else {}
        m = {"format": FORMATO, "name": f["nombre"], "version": f["version"], **m, "entry": f["entrada"],
             "permissions": [p["id"] for p in f["permisos"]], "sdk_libs": f["libs"]}
        archivos["app.json"] = json.dumps(m, ensure_ascii=False, indent=2).encode()
        luas = [n for n in archivos if n.endswith(".lua")]
        archivos["run.py"] = LANZADOR.format(entrada=f["entrada"], archivos=luas, libs=f["libs"]).encode()
        if "README.md" not in archivos:
            archivos["README.md"] = (
                f"# {f['nombre']}\n\n{f['descripcion'] or 'App for Brilliant Labs Halo glasses.'}\n\n"
                f"- Version: {f['version']}\n- Author: {f['autor'] or 'not stated'}\n- License: {f['licencia'] or 'not stated'}\n"
                f"- Uses: {', '.join(m['permissions']) or 'display and button only'}\n\n## Run it\n\n"
                "```\npip install brilliant-msg halo-emulator\npython run.py              # Halo glasses, over Bluetooth\n"
                "python run.py --emulator   # no hardware\n```\n\nIn Halo Stack: Ajustes > Lentes Halo > Apps > Agregar.\n"
                "It is plain Lua for the official SDK, so any other host app can upload it too.\n").encode()
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            for n, datos in sorted(archivos.items()):
                z.writestr(n, datos)
        return f"{id_}-{re.sub(r'[^0-9A-Za-z.]+', '-', f['version'])}.haloapp", b.getvalue()

    # ------------------------------------------------------------------ correrla en el emulador
    def _orden(self) -> list[str]:
        uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
        return [uv, "run", "--no-project", "--python", "3.12", "--with", "halo-emulator==3.1.0", "--with",
                "brilliant-msg", "python", str(Path(__file__).with_name("apps_corredor.py"))]

    async def correr(self, id_: str, probar: bool = False) -> dict:
        f = await asyncio.to_thread(self.ficha, id_)
        if f["error"]:
            raise ErrorApp(f["error"])
        if f["faltan"]:
            raise ErrorApp("le faltan archivos: " + ", ".join(f["faltan"][:5]))
        if not f["activa"]:
            raise ErrorApp("actívala primero (así ves y aceptas sus permisos)")
        await self.parar()
        self._turno += 1
        turno = self._turno
        self._bucle = asyncio.get_running_loop()
        # sin las claves ni los datos del entorno del cerebro: solo lo que uv y Python necesitan para arrancar
        deja = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG",
                "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "PROGRAMDATA", "SSL_CERT_FILE", "HTTPS_PROXY", "UV_CACHE_DIR")
        entorno = {k: v for k, v in os.environ.items() if k.upper() in deja}
        entorno["PYTHONIOENCODING"] = "utf-8"
        extra = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
        self.corriendo, self.ultimo_png = id_, None
        self.aviso = "Preparando el emulador (la primera vez tarda un poco)"
        await self._decir({"t": "app_estado", **self.estado()})
        try:
            self._proc = await asyncio.to_thread(
                lambda: subprocess.Popen([*self._orden(), str(self._dir(id_)), f["entrada"], ",".join(p["id"] for p in f["permisos"])],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         env=entorno, cwd=str(self.raiz), **extra))
        except OSError as e:
            self.corriendo, self.aviso = None, ""
            raise ErrorApp(f"no pude abrir el emulador: {e}") from None
        threading.Thread(target=self._leer, args=(self._proc, turno), daemon=True).start()
        log.info("[apps] corre %s en el emulador", id_)
        return self.estado()

    def estado(self) -> dict:
        nombre = ""
        if self.corriendo:
            try:
                nombre = json.loads((self.raiz / self.corriendo / "app.json").read_text(encoding="utf-8")).get("name") or ""
            except (OSError, ValueError, AttributeError):
                pass
        return {"corriendo": self.corriendo, "nombre": nombre or self.corriendo or "", "aviso": self.aviso}

    def _leer(self, proc, turno: int):
        """Hilo: lo que dice la app va a las paginas del emulador."""
        def mandar(d):
            if self._bucle and turno == self._turno:
                asyncio.run_coroutine_threadsafe(self._decir(d), self._bucle)
        for linea in proc.stdout:
            if turno != self._turno:
                break
            try:
                d = json.loads(linea)
            except ValueError:
                continue
            t = d.get("t")
            if t == "cuadro":
                self.ultimo_png = d.get("png")
                mandar({"t": "app_cuadro", "png": self.ultimo_png})
            elif t == "listo":
                self.aviso = ""
                mandar({"t": "app_estado", **self.estado()})
            elif t == "texto":
                mandar({"t": "app_texto", "texto": str(d.get("texto"))[:400]})
            elif t == "datos":
                mandar({"t": "app_texto", "texto": f"envía {d.get('n')} bytes a su programa: {d.get('hex')}"})
            elif t == "fin":
                self.aviso = f"Se detuvo por un error: {d['error']}" if d.get("error") else "La app terminó"
                mandar({"t": "app_estado", **self.estado()})
        proc.wait()
        if turno == self._turno:  # se cerro sola (no con Cerrar)
            if not self.aviso or self.aviso.startswith("Preparando"):
                self.aviso = "El emulador no arrancó" if self.aviso else "La app se cerró"
            self.corriendo = None
            mandar({"t": "app_estado", **self.estado()})

    def _escribir(self, d: dict):
        p = self._proc
        if p is None or p.poll() is not None or p.stdin is None:
            return
        try:
            p.stdin.write((json.dumps(d) + "\n").encode())
            p.stdin.flush()
        except (OSError, ValueError):
            pass

    async def evento(self, d: dict):
        """Un toque de la pagina, o el sonido y la imagen del celular: a la app que corre."""
        if self.corriendo and not self.aviso.startswith("Preparando"):
            await asyncio.to_thread(self._escribir, d)

    async def parar(self):
        p, self._proc = self._proc, None
        self._turno += 1
        self.corriendo, self.aviso, self.ultimo_png = None, "", None
        if p is not None:
            def cerrar():
                try:
                    p.stdin.write(b'{"t":"salir"}\n')
                    p.stdin.close()
                except (OSError, ValueError):
                    pass
                try:
                    p.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    _matar(p)
            await asyncio.to_thread(cerrar)
            await self._decir({"t": "app_estado", **self.estado()})

    async def _decir(self, d: dict):
        if self.emulador is not None:
            await self.emulador.difundir(d)


def _matar(p):
    """Cierra el proceso y sus hijos (uv abre a Python como hijo)."""
    try:
        import psutil
        yo = psutil.Process(p.pid)
        for h in [*yo.children(recursive=True), yo]:
            h.kill()
    except Exception:  # noqa: BLE001
        p.kill()

"""La PC siempre tiene la ultima app: cada pocas horas mira la ultima version publicada en GitHub
y, si es nueva, baja el APK (para el telefono) y la version web. Luego avisa a los telefonos
conectados, que se actualizan solos.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import shutil
import zipfile
from pathlib import Path

import httpx

log = logging.getLogger("cerebro")
API = "https://api.github.com/repos/{repo}/releases/latest"


def version_local(carpeta: Path) -> int:
    try:
        return int((carpeta / "app" / "version.txt").read_text().strip() or 0)
    except (OSError, ValueError):
        return 0


async def revisar(cfg, avisar=None) -> int | None:
    """Devuelve la version nueva instalada en la PC, o None si no habia nada nuevo."""
    repo = cfg["servidor"].get("repo_app", "alej1286/halo-stack")
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers={"User-Agent": "HaloStack", "Accept": "application/vnd.github+json"}) as h:
        r = await h.get(API.format(repo=repo))
        r.raise_for_status()
        rel = r.json()
        nueva = int(re.sub(r"\D", "", rel.get("tag_name", "")) or 0)
        if nueva <= version_local(cfg.carpeta):
            return None
        apk = next((a for a in rel.get("assets", []) if a["name"].startswith("HaloStack-")
                    and a["name"].endswith(".apk")), None)
        reloj = next((a for a in rel.get("assets", []) if a["name"].startswith("HaloReloj-")
                      and a["name"].endswith(".apk")), None)
        web = next((a for a in rel.get("assets", []) if a["name"].startswith("HaloStack-web-")
                    and a["name"].endswith(".zip")), None)
        if not apk:
            return None
        carpeta_app = cfg.carpeta / "app"
        carpeta_app.mkdir(parents=True, exist_ok=True)
        tmp = carpeta_app / "HaloStack.apk.tmp"
        async with h.stream("GET", apk["browser_download_url"], timeout=300) as d:
            d.raise_for_status()
            with tmp.open("wb") as f:
                async for trozo in d.aiter_bytes(1 << 16):
                    f.write(trozo)
        if tmp.stat().st_size < 1_000_000:
            tmp.unlink(missing_ok=True)
            raise RuntimeError("el APK descargado es demasiado chico")
        tmp.replace(carpeta_app / "HaloStack.apk")
        if reloj:  # la app del reloj (se instala desde Ajustes > Reloj)
            try:
                rr = await h.get(reloj["browser_download_url"], timeout=300)
                rr.raise_for_status()
                (carpeta_app / "HaloReloj.apk").write_bytes(rr.content)
            except Exception as e:
                log.warning("[app] no pude bajar la app del reloj: %s", e)
        if web:
            z = await h.get(web["browser_download_url"], timeout=300)
            z.raise_for_status()
            await asyncio.to_thread(_instalar_web, z.content, cfg.carpeta / "web")
        (carpeta_app / "version.txt").write_text(str(nueva))  # al final: el telefono la ve completa
    log.info("[app] la PC ya tiene la version %s de la app", nueva)
    if avisar:
        try:
            await avisar("app", version=nueva)
        except Exception:
            pass
    return nueva


def _instalar_web(datos: bytes, destino: Path):
    tmp = destino.with_name("web.nueva")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        z.extractall(tmp)
    indice = next(tmp.rglob("index.html"), None)
    if indice is None:
        shutil.rmtree(tmp, ignore_errors=True)
        return
    vieja = destino.with_name("web.vieja")
    shutil.rmtree(vieja, ignore_errors=True)
    if destino.exists():
        destino.rename(vieja)
    shutil.move(str(indice.parent), str(destino))
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(vieja, ignore_errors=True)


async def programar(cfg, avisar=None):
    await asyncio.sleep(120)
    while True:
        try:
            await revisar(cfg, avisar)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("[app] no pude revisar la version nueva: %s", e)
        await asyncio.sleep(3 * 3600)

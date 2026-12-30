"""Internet mas rapido y sin bloqueos, sin pagar nada:
- Jina Reader (r.jina.ai): convierte una pagina (tambien las armadas con JavaScript) en texto limpio. Gratis y sin
  cuenta, hasta 20 lecturas por minuto: Halo se queda en 18 para no tocar el limite.
- Tavily (plan gratis Researcher): 1,000 creditos al mes sin tarjeta; una busqueda basica gasta 1. Halo lleva la cuenta
  y se detiene en 950: el plan gratis no cobra, pero asi nunca se queda sin cupo a mitad de una investigacion.
Si alguno falla o se acaba el cupo, Halo sigue con lo de siempre (buscadores gratis y su navegador)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger("cerebro")

JINA = "https://r.jina.ai/"
JINA_POR_MINUTO = 18
TAVILY = "https://api.tavily.com/search"
TAVILY_TOPE_MES = 950

_jina_usos: list[float] = []
_jina_lock = asyncio.Lock()


async def jina_leer(http, url: str, espera: float = 20) -> str:
    """El texto de la pagina por Jina Reader ("" si no se pudo o si ya se uso el cupo del minuto)."""
    async with _jina_lock:
        ahora = time.monotonic()
        while _jina_usos and ahora - _jina_usos[0] > 60:
            _jina_usos.pop(0)
        if len(_jina_usos) >= JINA_POR_MINUTO:
            return ""
        _jina_usos.append(ahora)
    try:
        # sin menus, encabezados ni pies de pagina: solo el contenido (antes el menu se comia el recorte)
        r = await asyncio.wait_for(http.get(JINA + url, headers={
            "X-Return-Format": "markdown", "X-Retain-Images": "none",
            "X-Remove-Selector": "header, nav, footer, aside, .usa-banner, .usa-nav, #menu, .menu, .breadcrumb"}),
            espera)
        if r.status_code >= 400:
            log.info("[web] Jina no pudo leer %s (%s)", url[:80], r.status_code)
            return ""
        texto = r.text.strip()
        # una pagina de verificacion de robot (o la que el sitio nego) no es contenido
        cabeza = texto[:1500].lower()
        if (len(texto) < 300 or ("captcha" in cabeza and len(texto) < 3000)
                or "title: just a moment" in cabeza or "target url returned error 403" in cabeza
                or "target url returned error 429" in cabeza):
            log.info("[web] Jina: %s esta bloqueada (verificacion de robot)", url[:80])
            return ""
        return texto
    except Exception as e:  # noqa: BLE001
        log.info("[web] Jina fallo con %s: %s", url[:80], str(e)[:120])
        return ""


def _ruta_uso(carpeta) -> Path:
    return Path(carpeta) / "tavily_uso.json"


def tavily_usados(carpeta) -> int:
    with contextlib.suppress(Exception):
        d = json.loads(_ruta_uso(carpeta).read_text(encoding="utf-8"))
        if d.get("mes") == datetime.now().strftime("%Y-%m"):
            return int(d.get("usados") or 0)
    return 0


def _anotar_tavily(carpeta, n: int = 1, agotado: bool = False):
    mes = datetime.now().strftime("%Y-%m")
    usados = TAVILY_TOPE_MES if agotado else tavily_usados(carpeta) + n
    with contextlib.suppress(Exception):
        _ruta_uso(carpeta).write_text(json.dumps({"mes": mes, "usados": usados}), encoding="utf-8")


async def tavily_buscar(http, clave: str, consulta: str, carpeta, espera: float = 8) -> list[tuple[str, str, str]]:
    """[(titulo, resumen, url)] por Tavily; [] si no hay clave, se acabo el cupo gratis del mes o fallo."""
    if not clave or tavily_usados(carpeta) >= TAVILY_TOPE_MES:
        return []
    try:
        r = await asyncio.wait_for(http.post(TAVILY, json={"query": consulta[:400], "max_results": 6,
                                                          "search_depth": "basic"},
                                             headers={"Authorization": f"Bearer {clave}"}), espera)
    except Exception as e:  # noqa: BLE001
        log.info("[web] Tavily no respondio: %s", str(e)[:120])
        return []
    if r.status_code in (429, 432, 433):  # cupo del plan agotado: hasta el mes que viene
        log.info("[web] Tavily: cupo gratis del mes agotado")
        _anotar_tavily(carpeta, agotado=True)
        return []
    if r.status_code >= 400:
        log.info("[web] Tavily respondio %s", r.status_code)
        return []
    _anotar_tavily(carpeta)
    with contextlib.suppress(Exception):
        return [(x.get("title", ""), x.get("content", ""), x.get("url", "")) for x in r.json().get("results") or []
                if x.get("url")]
    return []


async def tavily_probar(http, clave: str) -> bool:
    r = await http.post(TAVILY, json={"query": "weather Miami", "max_results": 1},
                        headers={"Authorization": f"Bearer {clave}"}, timeout=15)
    if r.status_code in (401, 403):
        return False
    r.raise_for_status()
    return True


def anotar_prueba(carpeta):
    _anotar_tavily(carpeta)

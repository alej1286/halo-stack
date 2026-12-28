"""Lo que se esta cargando en la PC (el modelo local en la tarjeta de video, Whisper, la voz) y cuanto le falta,
para que la app muestre una barra de progreso en vez de quedarse esperando sin saber.

Cada carga guarda cuanto tardo (las ultimas 10, en cargas.json): la siguiente vez el progreso y el "faltan ~N s"
salen de la mediana de esas veces. La barra nunca llega al 100 % antes de que de verdad termine."""
from __future__ import annotations

import json
import statistics
import threading
import time
from pathlib import Path

_activas: dict[str, dict] = {}
_lock = threading.Lock()
_carpeta: Path | None = None
NOMBRES = {"local_moe": "el modelo local (Gemma) en la tarjeta de video", "whisper": "el oído (Whisper)",
           "voz": "la voz", "ollama": "el modelo de respaldo"}
POR_DEFECTO = {"local_moe": 60.0, "whisper": 15.0, "voz": 10.0, "ollama": 20.0}


def configurar(carpeta) -> None:
    global _carpeta
    _carpeta = Path(carpeta)


def _historial() -> dict:
    if _carpeta is None:
        return {}
    try:
        return json.loads((_carpeta / "cargas.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def esperado(nombre: str) -> float:
    veces = _historial().get(nombre) or []
    return float(statistics.median(veces)) if veces else POR_DEFECTO.get(nombre, 30.0)


def empezar(nombre: str) -> None:
    with _lock:
        _activas.setdefault(nombre, {"desde": time.time(), "esperado": esperado(nombre)})


def terminar(nombre: str, ok: bool = True) -> None:
    with _lock:
        a = _activas.pop(nombre, None)
    if a is None or not ok or _carpeta is None:
        return
    dur = round(time.time() - a["desde"], 1)
    h = _historial()
    h[nombre] = (h.get(nombre, []) + [dur])[-10:]
    try:
        tmp = _carpeta / "cargas.json.tmp"
        tmp.write_text(json.dumps(h), encoding="utf-8")
        tmp.replace(_carpeta / "cargas.json")
    except OSError:
        pass


def estado(ahora: float | None = None) -> list[dict]:
    """[{que, nombre, progreso 0-0.95, faltan_s, lleva_s}] de lo que se esta cargando ahora."""
    ahora = ahora or time.time()
    out = []
    with _lock:
        activas = dict(_activas)
    for k, a in activas.items():
        lleva = max(0.0, ahora - a["desde"])
        esp = max(a["esperado"], 1.0)
        if lleva > esp:  # tarda mas que otras veces: se alarga la cuenta en vez de quedarse en 100 %
            esp = lleva * 1.25
        out.append({"que": k, "nombre": NOMBRES.get(k, k), "progreso": round(min(lleva / esp, 0.95), 2),
                    "faltan_s": int(round(max(esp - lleva, 1))), "lleva_s": int(lleva)})
    return out

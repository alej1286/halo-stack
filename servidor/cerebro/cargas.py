"""Lo que se esta cargando en la PC (el modelo local en la tarjeta de video, Whisper, la voz de la llamada) y cuanto le
falta, para que la app muestre una barra que se cumpla.

Como se mide:
- Avance real cuando se puede: mientras carga, cada modulo informa cuanta memoria lleva ocupada (el modelo local, su
  proceso; la voz, la RAM de su servicio) y se compara con la que ocupaba las otras veces al quedar listo. Con eso
  "faltan N s" sale de la velocidad a la que de verdad esta cargando ahora, no de un promedio.
- Lo que no se puede medir asi (calentar el modelo, Whisper) va por el tiempo: la mediana de las ultimas 10 veces.
- Al terminar se guarda cuanto tardo y cuanta memoria ocupo (cargas.json): la proxima estimacion aprende de esta.
- La primera vez, sin historial, se leen los tiempos reales del registro del cerebro (la voz de la llamada llego a
  tardar 2 minutos; antes se suponian 10 s).
- La barra nunca llega al 100 % antes de que de verdad este listo; si tarda mas que lo normal, la cuenta se alarga."""
from __future__ import annotations

import json
import re
import statistics
import threading
import time
from datetime import datetime
from pathlib import Path

_activas: dict[str, dict] = {}
_lock = threading.Lock()
_carpeta: Path | None = None
NOMBRES = {"local_moe": "el modelo local (Gemma) en la tarjeta de video", "whisper": "el oído (Whisper)",
           "voz": "la voz de la llamada", "ollama": "el modelo de respaldo"}
POR_DEFECTO = {"local_moe": 35.0, "whisper": 18.0, "voz": 120.0, "ollama": 20.0}
# despues de cargar en memoria, lo que tarda en quedar listo de verdad (calentar el modelo): va aparte
CALENTAR_DEFECTO = {"local_moe": 11.0}


def configurar(carpeta) -> None:
    global _carpeta
    _carpeta = Path(carpeta)
    _sembrar_del_registro()


def _historial() -> dict:
    if _carpeta is None:
        return {}
    try:
        h = json.loads((_carpeta / "cargas.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    # formato viejo: {"local_moe": [segundos, ...]}
    return {k: (v if isinstance(v, dict) else {"dur": v}) for k, v in h.items()}


def _guardar(h: dict) -> None:
    if _carpeta is None:
        return
    try:
        tmp = _carpeta / "cargas.json.tmp"
        tmp.write_text(json.dumps(h), encoding="utf-8")
        tmp.replace(_carpeta / "cargas.json")
    except OSError:
        pass


def _mediana(lista, defecto: float) -> float:
    vals = [float(x) for x in (lista or []) if x]
    return float(statistics.median(vals[-10:])) if vals else defecto


def esperado(nombre: str) -> float:
    return _mediana(_historial().get(nombre, {}).get("dur"), POR_DEFECTO.get(nombre, 30.0))


def _sembrar_del_registro() -> None:
    """Sin historial de un modulo: sus tiempos reales salen del registro del cerebro."""
    if _carpeta is None:
        return
    h = _historial()
    if h.get("voz", {}).get("dur"):
        return
    log = _carpeta / "logs" / "cerebro.log"
    try:
        with open(log, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 8_000_000))
            texto = f.read().decode("utf-8", "replace")
    except OSError:
        return
    durs, inicio = [], None
    for linea in texto.splitlines():
        m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", linea)
        if not m:
            continue
        if "voz local: arrancando" in linea:
            inicio = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        elif "voz local lista" in linea and inicio is not None:
            d = (datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") - inicio).total_seconds()
            if 0 < d < 900:
                durs.append(round(d, 1))
            inicio = None
    if durs:
        h.setdefault("voz", {})["dur"] = durs[-10:]
        _guardar(h)


def empezar(nombre: str) -> None:
    with _lock:
        if nombre not in _activas:
            _activas[nombre] = {"desde": time.time(), "esperado": esperado(nombre), "cantidad": None,
                                "etapa": "cargando", "etapa_desde": time.time()}


def avance(nombre: str, cantidad_mb: float | None = None, etapa: str | None = None) -> None:
    """Lo que el modulo lleva cargado (MB de memoria) o que paso a otra etapa ("calentando")."""
    with _lock:
        a = _activas.get(nombre)
        if a is None:
            return
        if cantidad_mb is not None and cantidad_mb > 0:
            a["cantidad"] = float(cantidad_mb)
        if etapa and etapa != a["etapa"]:
            a["etapa"], a["etapa_desde"] = etapa, time.time()
            if etapa == "calentando":
                a["cargado_en"] = time.time() - a["desde"]


def terminar(nombre: str, ok: bool = True) -> None:
    with _lock:
        a = _activas.pop(nombre, None)
    if a is None or not ok:
        return
    dur = round(time.time() - a["desde"], 1)
    h = _historial()
    d = h.setdefault(nombre, {})
    d["dur"] = (d.get("dur", []) + [dur])[-10:]
    previos = d.get("final_mb", [])
    # Windows a veces recorta la RAM del proceso al cargar (la medida sale muy baja): ese dato no se guarda
    if a.get("cantidad") and (len(previos) < 2 or a["cantidad"] >= 0.5 * _mediana(previos, 0.0)):
        d["final_mb"] = (previos + [round(a["cantidad"])])[-10:]
    if a.get("cargado_en") is not None:
        d["calentar"] = (d.get("calentar", []) + [round(dur - a["cargado_en"], 1)])[-10:]
    _guardar(h)


def calcular(a: dict, hist: dict, nombre: str, ahora: float) -> tuple[float, float]:
    """(progreso 0-0.95, segundos que faltan) de una carga en curso."""
    lleva = max(0.0, ahora - a["desde"])
    calentar = _mediana(hist.get("calentar"), CALENTAR_DEFECTO.get(nombre, 0.0))
    total_hist = max(a["esperado"], 1.0)
    if a["etapa"] == "calentando":
        en_etapa = ahora - a["etapa_desde"]
        faltan = max(calentar - en_etapa, 1.0) if en_etapa < calentar else max(en_etapa * 0.25, 1.0)
        return min(lleva / (lleva + faltan), 0.95), faltan
    final = _mediana(hist.get("final_mb"), 0.0)
    cant = a.get("cantidad")
    if final > 0 and cant:
        f = min(cant / final, 0.99)
        if f >= 0.05 and lleva >= 2:
            # la velocidad real de esta carga: lo que falta de memoria al ritmo que va
            faltan_carga = lleva * (1 - f) / f
            faltan = faltan_carga + calentar
            return min(lleva / (lleva + faltan), 0.95), max(faltan, 1.0)
    # sin medida de memoria: el tiempo de las otras veces (si ya se paso, se alarga)
    faltan = total_hist - lleva if lleva < total_hist else max(lleva * 0.25, 1.0)
    return min(lleva / (lleva + faltan), 0.95), max(faltan, 1.0)


def estado(ahora: float | None = None) -> list[dict]:
    """[{que, nombre, progreso 0-0.95, faltan_s, lleva_s, etapa}] de lo que se esta cargando ahora."""
    ahora = ahora or time.time()
    h = _historial()
    out = []
    with _lock:
        activas = {k: dict(v) for k, v in _activas.items()}
    for k, a in activas.items():
        progreso, faltan = calcular(a, h.get(k, {}), k, ahora)
        out.append({"que": k, "nombre": NOMBRES.get(k, k), "progreso": round(progreso, 2),
                    "faltan_s": int(round(faltan)), "lleva_s": int(ahora - a["desde"]), "etapa": a["etapa"]})
    return out


def faltan_para(nombres: list[str], ahora: float | None = None) -> float:
    """Cuanto falta para que esten listos todos esos modulos: los que estan cargando, por su medida; los que aun no
    empiezan, por su tiempo normal (para la barra de "Preparando la llamada")."""
    activos = {x["que"]: x for x in estado(ahora)}
    return sum(activos[n]["faltan_s"] if n in activos else esperado(n) for n in nombres)

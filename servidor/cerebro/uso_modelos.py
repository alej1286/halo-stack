"""Contador local de solicitudes de modelos en la nube. No representa la factura del proveedor."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from threading import RLock
import json
import logging
import time
from urllib.parse import urlparse

log = logging.getLogger(__name__)
_lock = RLock()
_ruta = None
_datos = {"dias": {}, "limites": {}, "tokens": {}}
_cabeceras = {}


class LimiteLocal(Exception):
    pass


def configurar(carpeta):
    global _ruta, _datos
    with _lock:
        _ruta = Path(carpeta) / "uso_modelos.json"
        try:
            _datos = json.loads(_ruta.read_text(encoding="utf-8"))
        except FileNotFoundError:
            _datos = {"dias": {}, "limites": {}, "tokens": {}}
        except (ValueError, OSError):
            log.warning("No se pudo leer el contador local de modelos")
            _datos = {"dias": {}, "limites": {}, "tokens": {}}
        _datos.setdefault("dias", {})
        _datos.setdefault("limites", {})
        _datos.setdefault("tokens", {})
        _datos.setdefault("historial", {})
        _cabeceras.clear()


def nube(url):
    host = (urlparse(url or "").hostname or "").lower()
    return bool(host) and host not in ("localhost", "127.0.0.1", "::1")


def clave(url, modelo):
    return sha256((url.rstrip("/") + "|" + modelo).encode("utf-8")).hexdigest()


def _dia():
    return datetime.now(timezone.utc).date().isoformat()


def _guardar():
    if _ruta is None:
        return
    tmp = _ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(_datos), encoding="utf-8")
    tmp.replace(_ruta)


def _reservado(dia, k):
    return int(_datos.setdefault("reservas", {}).get(dia, {}).get(k, 0))


def _soltar(reserva):
    """Deja de contar lo apartado para un pedido (ya se sabe lo que gasto, o no lo atendieron)."""
    if not reserva:
        return
    dia, k, n = reserva
    dias = _datos.setdefault("reservas", {})
    if k in dias.get(dia, {}):
        dias[dia][k] = max(0, int(dias[dia][k]) - n)


def devolver(reserva):
    """El servicio rechazo el pedido sin atenderlo: lo apartado no se gasto."""
    if reserva:
        with _lock:
            _soltar(reserva)
            try:
                _guardar()
            except OSError:
                log.warning("No se pudo guardar el contador local")


def comprometidos(url, modelo):
    """Tokens de hoy: los que dijo el servicio mas los apartados para pedidos de los que no se sabe cuanto gastaron."""
    k = clave(url, modelo)
    with _lock:
        return int(_datos["tokens"].get(_dia(), {}).get(k, 0)) + _reservado(_dia(), k)


def intentar(url, modelo, tope_tokens=None, estimados=0):
    """Cuenta intentos antes de enviarlos, incluso si luego fallan.
    tope_tokens: tokens por dia (UTC) que no se pasan nunca; se cuenta lo ya usado mas lo que este pedido puede
    gastar (`estimados`: lo que se manda + el maximo de respuesta), asi el ultimo pedido tampoco se pasa.
    Con tope, eso queda apartado desde antes de mandar (varios a la vez no se pasan juntos) y devuelve la reserva para
    `sumar_tokens` o `devolver`. Si nunca se sabe cuanto gasto (respuesta cortada), lo apartado se queda contado."""
    if _ruta is None or not nube(url):
        return None
    k = clave(url, modelo)
    with _lock:
        dia = _dia()
        dias = _datos["dias"]
        usados = dias.setdefault(dia, {})
        n = int(usados.get(k, 0))
        limite = _datos["limites"].get(k)
        if limite is not None and n >= limite:
            raise LimiteLocal("Se alcanzó el límite diario local")
        if tope_tokens:
            hoy = comprometidos(url, modelo)
            if hoy + int(estimados) > int(tope_tokens):
                raise LimiteLocal(f"tope diario de tokens gratis alcanzado ({hoy} de {tope_tokens})")
        usados[k] = n + 1
        reserva = (dia, k, int(estimados)) if tope_tokens else None
        if reserva:
            _datos.setdefault("reservas", {}).setdefault(dia, {})[k] = _reservado(dia, k) + int(estimados)
        for grupo in (dias, _datos["tokens"], _datos.setdefault("reservas", {})):
            for viejo in list(grupo):
                if viejo < dia:
                    del grupo[viejo]
        try:
            _guardar()
        except OSError:
            if limite is not None or reserva:
                usados[k] = n
                _soltar(reserva)
                raise LimiteLocal("No se pudo guardar el contador local")
            log.warning("No se pudo guardar el contador local")
        return reserva


def sumar_tokens(url, modelo, n, salida=0, reserva=None):
    """Tokens que el proveedor dijo haber usado en un pedido (entrada + salida; `salida`: los de la respuesta).
    Tambien suma al historial de 31 dias (todos los modelos de nube juntos) para estimar lo que costaria pagar."""
    if _ruta is None or not nube(url) or not n:
        return
    k = clave(url, modelo)
    with _lock:
        _soltar(reserva)
        hoy = _datos["tokens"].setdefault(_dia(), {})
        hoy[k] = int(hoy.get(k, 0)) + int(n)
        hist = _datos.setdefault("historial", {})
        d = hist.setdefault(_dia(), {"entrada": 0, "salida": 0})
        sal = max(0, min(int(salida or 0), int(n)))
        d["entrada"] = int(d.get("entrada", 0)) + int(n) - sal
        d["salida"] = int(d.get("salida", 0)) + sal
        for viejo in sorted(hist)[:-31]:
            del hist[viejo]
        try:
            _guardar()
        except OSError:
            log.warning("No se pudo guardar el contador local")


def observar(url, modelo, headers):
    """Solo presenta límites de tokens si el proveedor envió ambos valores."""
    try:
        total = int(headers.get("x-ratelimit-limit-tokens"))
        quedan = int(headers.get("x-ratelimit-remaining-tokens"))
        if total <= 0 or not 0 <= quedan <= total:
            return
    except (TypeError, ValueError):
        return
    with _lock:
        _cabeceras[clave(url, modelo)] = {
            "total": total, "restantes": quedan, "visto": time.time()}


def limite(url, modelo, valor):
    if valor is not None and (type(valor) is not int or not 1 <= valor <= 1000000):
        raise ValueError("El límite debe ser un entero entre 1 y 1000000")
    k = clave(url, modelo)
    with _lock:
        anterior = _datos["limites"].get(k)
        if valor is None:
            _datos["limites"].pop(k, None)
        else:
            _datos["limites"][k] = valor
        try:
            _guardar()
        except OSError:
            if anterior is None:
                _datos["limites"].pop(k, None)
            else:
                _datos["limites"][k] = anterior
            raise


def estado(url, modelo):
    k = clave(url, modelo)
    with _lock:
        h = _cabeceras.get(k)
        # Una lectura vieja de cuota por minuto deja de ser útil.
        if h and time.time() - h["visto"] > 60:
            h = None
        return {"solicitudes": _datos["dias"].get(_dia(), {}).get(k, 0),
                "tokens_hoy": _datos["tokens"].get(_dia(), {}).get(k, 0),
                "limite_local": _datos["limites"].get(k), "tokens_proveedor": h}


def estimado(precio_entrada: float, precio_salida: float) -> dict:
    """Lo que costaria al mes pagar por uso lo que Halo mando a la nube (promedio de los dias contados, x30).
    Precios en dolares por millon de tokens. Es una estimacion, no la factura de nadie."""
    with _lock:
        hist = dict(_datos.get("historial", {}))
    if not hist:
        return {"dias": 0}
    ent = sum(int(d.get("entrada", 0)) for d in hist.values()) / len(hist)
    sal = sum(int(d.get("salida", 0)) for d in hist.values()) / len(hist)
    dia = (ent * precio_entrada + sal * precio_salida) / 1e6
    return {"dias": len(hist), "tokens_dia": round(ent + sal), "salida_dia": round(sal),
            "dolares_dia": round(dia, 2), "dolares_mes": round(dia * 30, 2)}

"""Lo comun a los modelos de onnxruntime que usan la tarjeta de video, cuando ella falla.

La tarjeta se comparte con el modelo local y a veces no le queda memoria. El respaldo interno de onnxruntime no
sirve: al fallar run() rehace la sesion en el procesador sobre el mismo objeto, y si eso tambien falla lo deja sin
sesion y sin entradas, fallando para siempre. Por eso se apaga (disable_fallback), la sesion caida se suelta y se
carga otra; y tras un fallo de la tarjeta se usa el procesador un rato.
"""
from __future__ import annotations

import time

# lo que el modelo local sigue ocupando la tarjeta despues de usarlo (keep_alive "15m" en proveedores.py): antes de
# eso, volver a probar suele acabar en el mismo fallo
REPOSO = 15 * 60
_hasta = 0.0


class FalloSesion(RuntimeError):
    """El modelo se cayo y se solto: el siguiente intento lo carga de nuevo."""


def fallo():
    global _hasta
    _hasta = time.monotonic() + REPOSO


def en_reposo() -> bool:
    return time.monotonic() < _hasta


def es_de_onnx(e: BaseException) -> bool:
    return type(e).__module__.startswith("onnxruntime")

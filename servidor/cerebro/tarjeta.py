"""Lo comun a los modelos de onnxruntime que usan la tarjeta de video, cuando ella falla.

La tarjeta se comparte con el modelo local y a veces no le queda memoria. El respaldo interno de onnxruntime no
sirve: al fallar run() rehace la sesion en el procesador sobre el mismo objeto, y si eso tambien falla lo deja sin
sesion y sin entradas, fallando para siempre. Por eso se apaga (disable_fallback), la sesion caida se suelta y se
carga otra; y tras un fallo de la tarjeta se usa el procesador un rato.
"""
from __future__ import annotations

import ctypes
import glob
import logging
import os
import sys
import threading
import time

log = logging.getLogger("cerebro")

# lo que el modelo local sigue ocupando la tarjeta despues de usarlo (keep_alive "15m" en proveedores.py): antes de
# eso, volver a probar suele acabar en el mismo fallo
REPOSO = 15 * 60
_hasta = 0.0
_cudnn = None  # la biblioteca de NVIDIA ya cargada
_candado = threading.Lock()


class FalloSesion(RuntimeError):
    """El modelo se cayo y se solto: el siguiente intento lo carga de nuevo."""


def preparar():
    """Antes de usar la tarjeta (Windows): las DLL de CUDA son siempre las de los paquetes nvidia-* de pip, con cuDNN la primera.
    La PC puede tener otra cuDNN en el PATH (de otro programa) y el oido (ctranslate2) trae la suya. Si la vista se cargaba antes que
    el oido tomaba la de la PC; el oido agregaba despues estas carpetas y cuDNN abria el resto de sus piezas de otra version: la vista
    fallaba ("Failed to initialize CUDNN Frontend") o se quedaba colgada. Por eso se llama antes de importar faster_whisper y antes de
    abrir cualquier sesion en la tarjeta. Con candado: quien llega segundo espera a que esten todas."""
    global _cudnn
    if sys.platform != "win32":
        return
    with _candado:
        if _cudnn is not None:
            return
        for base in list(sys.path):
            for carpeta in glob.glob(os.path.join(base, "nvidia", "*", "bin")):
                try:
                    os.add_dll_directory(carpeta)
                except (OSError, AttributeError):
                    pass
                if carpeta not in os.environ.get("PATH", ""):
                    os.environ["PATH"] = carpeta + os.pathsep + os.environ.get("PATH", "")
        for base in list(sys.path):
            dll = os.path.join(base, "nvidia", "cudnn", "bin", "cudnn64_9.dll")
            if _cudnn is None and os.path.isfile(dll):
                try:
                    _cudnn = ctypes.CDLL(dll)
                except OSError as e:
                    log.warning("[tarjeta] no pude cargar cuDNN: %s", e)


def fallo():
    global _hasta
    _hasta = time.monotonic() + REPOSO


def en_reposo() -> bool:
    return time.monotonic() < _hasta


def es_de_onnx(e: BaseException) -> bool:
    return type(e).__module__.startswith("onnxruntime")

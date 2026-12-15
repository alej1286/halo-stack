"""Baja Whisper large-v3-turbo y prueba si corre en la GPU (lo usa actualizar.ps1)."""
import os
import sys
import time

sys.path.insert(0, os.getcwd())  # carpeta del cerebro

from faster_whisper.utils import download_model  # noqa: E402

t = time.time()
download_model("large-v3-turbo")
print(f"modelo descargado ({time.time() - t:.0f} s)", flush=True)

from cerebro.voz import Whisper  # noqa: E402

w = Whisper({"whisper": "large-v3-turbo", "dispositivo": "auto", "idioma": "es"})
w._cargar()
print("voz lista:", w.descripcion, flush=True)

# voz natural (Kokoro): se baja una sola vez (~350 MB) y se prueba la velocidad
from pathlib import Path  # noqa: E402

from cerebro.habla import Habla  # noqa: E402

h = Habla({"kokoro_voz": "ef_dora"}, Path.home() / "HaloStack")
t = time.time()
h.descargar()
print(f"kokoro descargado ({time.time() - t:.0f} s)", flush=True)
h._cargar()
t = time.time()
pcm = h._sintetizar("Hola Carlos, claro que sí, ya lo reviso.")
print(f"kokoro listo en {h.dispositivo}: {len(pcm) / 48000:.1f} s de voz en {time.time() - t:.2f} s", flush=True)

"""Corre UNA app de los lentes (Lua) en el emulador oficial de Brilliant Labs, en un proceso aparte.

Lo lanza apps_lentes.py con uv (paquetes halo-emulator y brilliant-msg). Asi una app de otra persona que se cuelga o
falla no afecta al cerebro. El Lua del emulador no ve Python, ni el sistema, ni archivos fuera de su carpeta.
Habla por la entrada y la salida, un JSON por linea:
  entra: {"t":"tocar","tipo":"toque|doble|largo|golpe"} {"t":"mic","pcm"} {"t":"cam","jpeg"} {"t":"salir"}
  sale:  {"t":"listo"} {"t":"cuadro","png"} {"t":"texto","texto"} {"t":"datos","n","hex"} {"t":"fin","error"}
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import sys
import tempfile
import threading
import time
from pathlib import Path


def main():
    from halo_emulator import HaloEmulator
    carpeta, entrada = Path(sys.argv[1]), sys.argv[2]
    permisos = set(filter(None, sys.argv[3].split(","))) if len(sys.argv) > 3 else set()
    salida = sys.stdout
    candado = threading.Lock()

    def decir(d: dict):
        with candado:
            salida.write(json.dumps(d, ensure_ascii=True) + "\n")
            salida.flush()

    escritos = [0, time.monotonic()]

    def texto(t):
        # una app que imprime sin parar no llena la pagina: 20 lineas por segundo como mucho
        ahora = time.monotonic()
        if ahora - escritos[1] > 1:
            escritos[0], escritos[1] = 0, ahora
        escritos[0] += 1
        if escritos[0] <= 20:
            decir({"t": "texto", "texto": str(t)[:400]})

    with tempfile.TemporaryDirectory(prefix="haloapp-") as tmp:
        zona = Path(tmp)
        total = 0
        for f in carpeta.rglob("*"):
            if f.is_file() and not f.is_symlink():
                total += f.stat().st_size
                if total > 4_000_000:
                    decir({"t": "fin", "error": "la app pesa mas de lo que cabe en los lentes"})
                    return
                d = zona / f.relative_to(carpeta)
                d.parent.mkdir(parents=True, exist_ok=True)
                d.write_bytes(f.read_bytes())
        # librerias del SDK que la app pide y no trae (data.min, camera.min...): las sube el programa anfitrion
        import brilliant_msg
        libs = Path(brilliant_msg.__file__).parent / "lua"
        vistos, cola = set(), list(zona.rglob("*.lua"))
        while cola:
            f = cola.pop()
            for m in re.findall(r"require\s*\(?\s*['\"]([\w./-]+)['\"]", f.read_text(encoding="utf-8", errors="replace")):
                if m in vistos:
                    continue
                vistos.add(m)
                origen, destino = libs / f"{m}.lua", zona / f"{m}.lua"
                if not destino.exists() and "/" not in m and ".." not in m and origen.is_file():
                    destino.write_bytes(origen.read_bytes())
                    cola.append(destino)
        emu = HaloEmulator(sandbox_dir=str(zona), print_handler=texto)
        emu.start(entrada)
        decir({"t": "listo"})
        parar = threading.Event()

        def leer():
            for linea in sys.stdin:
                try:
                    d = json.loads(linea)
                    t = d.get("t")
                    if t == "salir":
                        break
                    if t == "tocar":
                        {"toque": emu.inject_button_single, "doble": emu.inject_button_double,
                         "largo": emu.inject_button_long, "golpe": emu.inject_imu_tap}[d.get("tipo", "toque")]()
                    elif t == "mic" and "microfono" in permisos:
                        emu.inject_microphone_data(base64.b64decode(d["pcm"]))
                    elif t == "cam" and "camara" in permisos:
                        from PIL import Image
                        emu.set_camera_image(Image.open(io.BytesIO(base64.b64decode(d["jpeg"]))).convert("RGB"))
                except Exception as e:  # noqa: BLE001 - un evento malo no tumba la app
                    texto(f"(evento no entregado: {e})")
            parar.set()

        threading.Thread(target=leer, daemon=True).start()
        huella, n_ble = b"", 0
        while not parar.is_set():
            img = emu.get_framebuffer().convert("RGB")
            h = hashlib.md5(img.tobytes()).digest()
            if h != huella:
                huella = h
                b = io.BytesIO()
                img.save(b, "PNG")
                decir({"t": "cuadro", "png": base64.b64encode(b.getvalue()).decode()})
            enviados = emu.get_bluetooth_sent()
            for dato in enviados[n_ble:n_ble + 5]:
                decir({"t": "datos", "n": len(dato), "hex": bytes(dato[:24]).hex(" ")})
            n_ble = len(enviados)
            if n_ble > 2000:
                emu.clear_bluetooth_sent()
                n_ble = 0
            if not emu.is_running():
                e = emu.get_error()
                decir({"t": "fin", "error": str(e).split("\nstack traceback")[0][:400] if e else ""})
                parar.wait(3600)  # la ultima pantalla queda a la vista hasta que se cierre
                break
            parar.wait(0.1)
        threading.Timer(4, lambda: __import__("os")._exit(0)).start()  # una app en un bucle no impide cerrar
        emu.stop()
    __import__("os")._exit(0)


if __name__ == "__main__":
    main()

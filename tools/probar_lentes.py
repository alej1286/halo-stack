"""Prueba la app de los lentes en el emulador oficial de Halo (Brilliant Labs), con los mismos mensajes que manda el telefono.

    pip install halo-emulator==3.1.0 brilliant-msg==7.3.1
    python tools/probar_lentes.py

brilliant-msg 7.3.1 trae las mismas librerias Lua que el paquete de Flutter fijado en app/pubspec.yaml."""
import re
import shutil
import struct
import sys
import tempfile
import time
from pathlib import Path

import brilliant_msg
from halo_emulator import HaloEmulator
from PIL import Image

RAIZ = Path(__file__).resolve().parent.parent / "app"
DART = (RAIZ / "lib/servicios/halo_movil.dart").read_text(encoding="utf-8")


def principal() -> int:
    # los mismos archivos y ninguno mas: si a la lista de la app le falta uno, aqui no arranca
    lista = re.findall(r"'((?:packages|assets)/[^']+\.lua)'", DART[DART.index("_scriptsLentes"):DART.index("_pkgVersion")])
    carpeta, dichos = Path(tempfile.mkdtemp()), []
    for ruta in lista:
        origen = Path(brilliant_msg.__file__).parent / "lua" / Path(ruta).name if ruta.startswith("packages/") else RAIZ / ruta
        shutil.copy(origen, carpeta / origen.name)
    firmware = re.search(r"firmwareIncluido = '([\d.]+)'", DART).group(1)
    assert (RAIZ / f"assets/firmware/halo/{firmware}.bin").stat().st_size > 400_000, "falta el firmware incluido"

    e = HaloEmulator(sandbox_dir=str(carpeta), print_handler=lambda s: dichos.append(str(s)))

    def mandar(flag: int, datos: bytes, espera=.4) -> list[bytes]:
        e.clear_bluetooth_sent()
        e.inject_bluetooth_data(bytes([flag]) + struct.pack(">H", len(datos)) + datos)
        time.sleep(espera)
        assert e.is_running() and e.get_error() is None, f"los lentes se cayeron con {flag:#x}: {e.get_error()}"
        return [bytes(x) for x in e.get_bluetooth_sent()]

    def pantalla() -> bytes:
        return e.get_framebuffer().convert("L").tobytes()

    try:
        e.start("main.lua")
        for _ in range(60):
            time.sleep(.1)
            if any("App started" in x for x in dichos):
                break
        assert any("App started" in x for x in dichos), f"no arranco: {dichos[-3:]} {e.get_error()}"
        version = next(x[1:].decode() for x in mandar(0x22, b"\x16", 1) if x[:1] == b"\x16")
        local = re.search(r'VERSION\s*=\s*"([0-9a-f]+)"', (RAIZ / "assets/halo/app_version.min.lua").read_text()).group(1)
        paquete = re.search(r"_pkgVersion = '(\w+)'", DART).group(1)
        assert f"a_v:{local}" in version and f"p_v:{paquete}" in version, version
        mandar(0x22, b"\x10")                    # boton armado
        mandar(0x22, bytes([0x80 + 80]))         # volumen
        mandar(0x75, b"\x0c")                    # tamano de letra
        mandar(0x60, b"\x01")                    # vista de texto
        antes = pantalla()
        mandar(0x71, b"\x00" + "Mañana tienes cita a las 3".encode())
        assert pantalla() != antes, "el texto no se ve"
        for codigo in (0x11, 0x12, 0x40, 0x41):  # microfono y altavoz
            mandar(0x22, bytes([codigo]))
        e.set_camera_image(Image.new("RGB", (640, 480), (90, 140, 200)))
        trozos = [x for x in mandar(0x14, bytes([2, 1, 64, 0, 140, 0]), 5) if x[:1] in (b"\x07", b"\x08")]
        foto = b"".join(x[1:] for x in trozos)
        assert trozos[-1][:1] == b"\x08" and foto[:2] == b"\xff\xd8" and foto[-2:] == b"\xff\xd9", "la foto no llego entera"
        e.clear_bluetooth_sent()
        e.inject_button_single()
        time.sleep(.4)
        assert b"\x0b\x01" in [bytes(x) for x in e.get_bluetooth_sent()], "el boton no avisa"
        mandar(0x71, b"\x00")
        print(f"Lentes: {len(lista)} scripts, {version}, foto de {len(foto)} bytes. Todo bien")
    finally:
        e.stop()
        shutil.rmtree(carpeta, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(principal())

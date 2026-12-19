"""Pone el icono de Halo Stack (tools/icono/, hecho con hacer_icono.py) en el proyecto que crea el CI.
Uso: python3 tools/poner_icono.py app android|web"""
import shutil
import sys
from pathlib import Path

ICONO = Path(__file__).parent / "icono"
ADAPTABLE = """<?xml version="1.0" encoding="utf-8"?>
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@color/ic_launcher_background"/>
    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>
    <monochrome android:drawable="@mipmap/ic_launcher_monochrome"/>
</adaptive-icon>
"""
COLOR = """<?xml version="1.0" encoding="utf-8"?>
<resources>
    <color name="ic_launcher_background">#0C0C0E</color>
</resources>
"""


def android(app: Path):
    res = app / "android" / "app" / "src" / "main" / "res"
    for png in (ICONO / "android").rglob("*.png"):
        destino = res / png.parent.name / png.name
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, destino)
    v26 = res / "mipmap-anydpi-v26"
    v26.mkdir(parents=True, exist_ok=True)
    (v26 / "ic_launcher.xml").write_text(ADAPTABLE, encoding="utf-8")
    (v26 / "ic_launcher_round.xml").write_text(ADAPTABLE, encoding="utf-8")
    (res / "values").mkdir(parents=True, exist_ok=True)
    (res / "values" / "ic_launcher_background.xml").write_text(COLOR, encoding="utf-8")
    manifiesto = app / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    m = manifiesto.read_text(encoding="utf-8")
    if "android:roundIcon" not in m:
        m = m.replace('android:icon="@mipmap/ic_launcher"',
                      'android:icon="@mipmap/ic_launcher"\n        android:roundIcon="@mipmap/ic_launcher_round"', 1)
        manifiesto.write_text(m, encoding="utf-8")
    print("icono de Android listo")


def web(app: Path):
    for png in (ICONO / "web").rglob("*.png"):
        destino = app / "web" / png.relative_to(ICONO / "web")
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, destino)
    manifiesto = app / "web" / "manifest.json"
    if manifiesto.exists():
        t = manifiesto.read_text(encoding="utf-8")
        t = t.replace('"background_color": "#0175C2"', '"background_color": "#0C0C0E"').replace(
            '"theme_color": "#0175C2"', '"theme_color": "#0C0C0E"')
        manifiesto.write_text(t, encoding="utf-8")
    print("icono de la web listo")


if __name__ == "__main__":
    app = Path(sys.argv[1])
    {"android": android, "web": web}[sys.argv[2]](app)

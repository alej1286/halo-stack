"""Halo Stack - cerebro.

  python -m cerebro            arranca el servidor
  python -m cerebro vigilar    arranca y lo reinicia si se cae (lo usa Windows al iniciar)
  python -m cerebro vincular   abre la pagina con el QR para el telefono
  python -m cerebro mantener   corre el mantenimiento ahora
  python -m cerebro estado     muestra memoria y proveedores
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import webbrowser
from logging.handlers import RotatingFileHandler

from .config import Config


class BitacoraSegura(RotatingFileHandler):
    """Como RotatingFileHandler, pero si Windows no deja renombrar el archivo (otro programa lo tiene abierto)
    guarda una copia y lo vacia, en vez de quedarse sin escribir nada para siempre."""

    def doRollover(self):
        try:
            super().doRollover()
            return
        except OSError:
            pass
        import shutil
        try:
            if self.stream is None:
                self.stream = self._open()
            self.stream.flush()
            shutil.copyfile(self.baseFilename, self.baseFilename + ".1")
            self.stream.seek(0)
            self.stream.truncate()
        except OSError:
            pass


class _FormatoSinSecretos(logging.Formatter):
    """Nada secreto queda en los registros: lo que Halo dice o escucha ("tu Seguro Social es ...") se escribe con
    el numero tapado. Usa los mismos detectores que la boveda, mas cualquier 3-2-4 y A + 8/9 digitos."""

    def format(self, record):
        t = super().format(record)
        try:
            from .boveda import detectar
            for a, b, *_ in sorted(detectar(t), reverse=True):
                t = t[:a] + "‹dato›" + t[b:]
        except Exception:
            pass
        t = re.sub(r"(?<![\d-])\d{3}[- ]\d{2}[- ]\d{4}(?![\d-])", "‹dato›", t)
        return re.sub(r"(?<![\w-])A[- ]?\d{3}[- ]?\d{3}[- ]?\d{3}(?![\w-])", "‹dato›", t)


def texto_de_consola(s: str) -> str:
    """Lo que un programa escribe en pantalla, limpio para el registro. Las barras de avance de las descargas se callan:
    llegaban como errores, cientos por dia."""
    s = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", s).split("\r")[-1].strip()
    return "" if re.search(r"(?:it|B)/s|\d+%\|| \| *[\d.]+[kMGT]?B", s) else s


def _bitacora(cfg: Config, nombre: str = "cerebro.log"):
    carpeta = cfg.carpeta / "logs"
    carpeta.mkdir(exist_ok=True)
    h = BitacoraSegura(carpeta / nombre, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(_FormatoSinSecretos("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[h])

    class _AlLog:
        def __init__(self, nivel):
            self.nivel = nivel

        def write(self, s):
            if s := texto_de_consola(s):
                logging.getLogger("cerebro").log(self.nivel, s)

        def flush(self):
            pass

    if sys.stdout is None or not sys.stdout.isatty():  # pythonw / tarea programada
        sys.stdout, sys.stderr = _AlLog(logging.INFO), _AlLog(logging.WARNING)


def _sin_freno_de_energia():
    """Windows frena a los programas sin ventana (los manda a nucleos lentos). El cerebro
    necesita la CPU completa para hablar rapido: se pide prioridad normal-alta y sin freno."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class Estado(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

        e = Estado(1, 0x1, 0x0)  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED desactivado
        k32 = ctypes.windll.kernel32
        k32.SetProcessInformation(k32.GetCurrentProcess(), 4, ctypes.byref(e), ctypes.sizeof(e))
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x8000)  # ABOVE_NORMAL_PRIORITY_CLASS
    except Exception as ex:
        logging.getLogger("cerebro").warning("no pude quitar el freno de energia: %s", ex)


def _pedido_de_publicar(cfg):
    """Publicar sin tocar la pantalla: si aparece ~/HaloStack/publicar.pedido se lanza la tarea de Windows
    "Halo Stack Publicar" (corre aparte, asi sigue aunque se reinicie el cerebro y con la pantalla bloqueada)."""
    import subprocess

    pedido = cfg.carpeta / "publicar.pedido"
    if not pedido.exists():
        return
    import time
    from pathlib import Path

    sin_ventana = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    script = Path.home() / "Documents" / "HaloStack-instalador" / "instalar" / "publicar.ps1"
    registro = script.with_name("publicar.log")
    antes = registro.stat().st_mtime if registro.exists() else 0
    try:
        pedido.unlink()
        # en una laptop desenchufada Windows no arranca la tarea ("No Start On Batteries"): se permite primero
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "$t=Get-ScheduledTask -TaskName 'Halo Stack Publicar' -ErrorAction Stop;"
                        "$t.Settings.DisallowStartIfOnBatteries=$false;$t.Settings.StopIfGoingOnBatteries=$false;"
                        "Set-ScheduledTask -InputObject $t | Out-Null"],
                       capture_output=True, text=True, timeout=60, creationflags=sin_ventana)
        r = subprocess.run(["schtasks", "/Run", "/TN", "Halo Stack Publicar"], capture_output=True, text=True,
                           timeout=30, creationflags=sin_ventana)
        print(f"[vigilante] publicar pedido: {(r.stdout or r.stderr).strip()[:200]}")
        time.sleep(45)
        if script.exists() and (registro.stat().st_mtime if registro.exists() else 0) <= antes:
            # la tarea dijo que si pero no arranco: se lanza el mismo script aparte, sin ventana
            subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                              "-File", str(script)],
                             creationflags=sin_ventana | getattr(subprocess, "DETACHED_PROCESS", 0)
                             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                             | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0), close_fds=True)
            print("[vigilante] la tarea de publicar no arranco; lance publicar.ps1 directo")
    except Exception as e:
        print(f"[vigilante] publicar pedido fallo: {e}")


def _pedido_de_volver(cfg):
    """Volver a la version anterior: si aparece ~/HaloStack/volver.pedido (lo pone el boton de Ajustes) se deja
    instalar\\volver.modo y se lanza la misma tarea de Windows de publicar, que al ver volver.modo corre volver.ps1
    (un proceso suelto lanzado desde aqui no arrancaba: la tarea de Windows si)."""
    from pathlib import Path

    pedido = cfg.carpeta / "volver.pedido"
    if not pedido.exists():
        return
    instalar = Path.home() / "Documents" / "HaloStack-instalador" / "instalar"
    try:
        pedido.unlink()
        if not (instalar / "volver.ps1").exists():
            print("[vigilante] volver pedido pero no esta volver.ps1")
            return
        (instalar / "volver.modo").write_text("volver", encoding="utf-8")
        (cfg.carpeta / "publicar.pedido").write_text("volver", encoding="utf-8")
        print("[vigilante] volviendo a la version anterior (tarea de Windows con volver.ps1)")
        _pedido_de_publicar(cfg)
    except Exception as e:
        print(f"[vigilante] volver pedido fallo: {e}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="cerebro")
    p.add_argument("cmd", nargs="?", default="servir", choices=["servir", "vigilar", "vincular", "mantener", "estado"])
    args = p.parse_args(argv)
    cfg = Config()

    if args.cmd == "vincular":
        webbrowser.open(f"http://127.0.0.1:{cfg['servidor']['puerto']}/vincular")
        return
    if args.cmd in ("mantener", "estado"):
        import httpx

        url = f"http://127.0.0.1:{cfg['servidor']['puerto']}"
        h = {"Authorization": f"Bearer {cfg['servidor']['token']}"}
        r = (httpx.post(f"{url}/mantenimiento", headers=h, timeout=600) if args.cmd == "mantener"
             else httpx.get(f"{url}/estado", headers=h, timeout=30))
        print(r.text)
        return

    if args.cmd == "vigilar":
        # vigilante: si el servidor se cae lo levanta, y si llega codigo nuevo lo reinicia solo
        import subprocess
        import time
        from pathlib import Path

        _bitacora(cfg, "vigilante.log")  # su propio archivo: dos programas en uno no lo dejan rotar en Windows
        codigo = Path(__file__).parent

        def huella():
            return max((f.stat().st_mtime for f in codigo.rglob("*.py")), default=0)

        while True:
            inicio, vista = time.time(), huella()
            proc = subprocess.Popen([sys.executable, "-m", "cerebro", "servir"],
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            while proc.poll() is None:
                time.sleep(5)
                _pedido_de_publicar(cfg)
                _pedido_de_volver(cfg)
                if huella() != vista:
                    time.sleep(3)  # dejar terminar de copiar
                    print("[vigilante] codigo nuevo: reiniciando el servidor")
                    proc.terminate()
                    try:
                        proc.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    break
            else:
                print(f"[vigilante] el servidor termino (codigo {proc.returncode}); reiniciando")
                time.sleep(3 if time.time() - inicio > 60 else 15)

    _bitacora(cfg)
    import uvicorn

    from .servidor import Estado, crear_app

    app = crear_app(Estado(cfg))
    _sin_freno_de_energia()
    uvicorn.run(app, host="0.0.0.0", port=int(cfg["servidor"]["puerto"]), log_level="warning", log_config=None,
                ws_ping_interval=20, ws_ping_timeout=20, timeout_keep_alive=30,
                ws_max_size=64 * 1024 * 1024)  # varios archivos en un mensaje (hasta 30 MB, en base64)


if __name__ == "__main__":
    main()

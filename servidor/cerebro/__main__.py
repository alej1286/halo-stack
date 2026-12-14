"""Halo Stack - cerebro.

  python -m cerebro            arranca el servidor
  python -m cerebro vigilar    arranca y lo reinicia si se cae (lo usa Windows al iniciar)
  python -m cerebro vincular   abre la pagina con el QR para el telefono
  python -m cerebro mantener   corre el mantenimiento ahora
  python -m cerebro estado     muestra memoria y proveedores
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import webbrowser
from logging.handlers import RotatingFileHandler

from .config import Config


def _bitacora(cfg: Config):
    carpeta = cfg.carpeta / "logs"
    carpeta.mkdir(exist_ok=True)
    h = RotatingFileHandler(carpeta / "cerebro.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[h])

    class _AlLog:
        def __init__(self, nivel):
            self.nivel = nivel

        def write(self, s):
            s = s.strip()
            if s:
                logging.getLogger("cerebro").log(self.nivel, s)

        def flush(self):
            pass

    if sys.stdout is None or not sys.stdout.isatty():  # pythonw / tarea programada
        sys.stdout, sys.stderr = _AlLog(logging.INFO), _AlLog(logging.ERROR)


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
        # proceso vigilante: si el servidor se cae por cualquier motivo, lo levanta de nuevo
        import subprocess
        import time

        _bitacora(cfg)
        while True:
            inicio = time.time()
            codigo = subprocess.call([sys.executable, "-m", "cerebro", "servir"],
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            print(f"[vigilante] el servidor termino (codigo {codigo}); reiniciando")
            time.sleep(3 if time.time() - inicio > 60 else 15)

    _bitacora(cfg)
    import uvicorn

    from .servidor import Estado, crear_app

    app = crear_app(Estado(cfg))
    uvicorn.run(app, host="0.0.0.0", port=int(cfg["servidor"]["puerto"]), log_level="warning", log_config=None,
                ws_ping_interval=20, ws_ping_timeout=20, timeout_keep_alive=30)


if __name__ == "__main__":
    main()

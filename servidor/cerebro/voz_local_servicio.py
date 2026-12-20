"""Servicio de voz local (Qwen3-TTS con faster-qwen3-tts) en su propio entorno, solo en 127.0.0.1.

Lo arranca el cerebro con uv y lo reutiliza entre reinicios (no vuelve a cargar el modelo cada vez). Habla con
las voces ORIGINALES disenadas por descripcion (voz-local/referencia-*.wav), en streaming:

    GET  /estado                      -> {"listo": bool, "voces": [...], "ram_mb": n}
    POST /hablar {texto, voz, idioma} -> PCM 16 bits 24 kHz mono a medida que se genera (se cierra al terminar)
    POST /apagar                      -> se apaga (libera RAM y GPU)

Toda peticion lleva la cabecera X-Token con el contenido de voz-local/servicio.token.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from voz_local import LIGERO, REFERENCIA  # noqa: E402  (mismo texto con el que se disenaron las voces)

TASA = 24000
estado = {"listo": False, "voces": [], "error": ""}
_lock = threading.Lock()  # una frase a la vez (la GPU es una)
_modelo = None


def log(carpeta: Path, msg: str):
    with open(carpeta / "servicio.log", "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def _ram_mb() -> int:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 2**20)
    except Exception:
        return -1


def _pcm16(chunk, sr: int) -> bytes:
    import numpy as np
    a = np.asarray(chunk, dtype=np.float32).reshape(-1)
    if sr != TASA and len(a):
        a = np.interp(np.linspace(0, len(a) - 1, int(len(a) * TASA / sr)), np.arange(len(a)), a)
    return (np.clip(a, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def hablar(carpeta: Path, texto: str, voz: str, idioma: str):
    ref = carpeta / f"referencia-{voz}.wav"
    if not ref.exists():
        raise FileNotFoundError(f"no existe la voz {voz}")
    for chunk, sr, _ in _modelo.generate_voice_clone_streaming(
            text=texto, language=idioma, ref_audio=str(ref), ref_text=REFERENCIA, chunk_size=int(os.environ.get("HALO_VOZ_TROZO", "6"))):
        yield _pcm16(chunk, sr)


def cargar(carpeta: Path):
    global _modelo
    try:
        from faster_qwen3_tts import FasterQwen3TTS
        t0 = time.perf_counter()
        _modelo = FasterQwen3TTS.from_pretrained(LIGERO)
        voces = sorted(p.stem.removeprefix("referencia-") for p in carpeta.glob("referencia-*.wav"))
        for v in voces:  # calentar: la primera frase de cada voz captura los graficos de CUDA (lenta)
            for _ in hablar(carpeta, "Hola, ¿cómo estás?", v, "Spanish"):
                pass
        estado.update(listo=True, voces=voces)
        log(carpeta, f"listo en {time.perf_counter() - t0:.0f} s con {voces}, RAM {_ram_mb()} MB")
    except Exception as e:
        import traceback
        estado["error"] = repr(e)
        log(carpeta, f"no pudo cargar: {e!r}\n{traceback.format_exc()}")


def servir(carpeta: Path, puerto: int, token: str):
    class Pedido(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"  # el cuerpo termina al cerrar la conexion: ideal para streaming

        def log_message(self, *a):
            pass

        def _json(self, codigo: int, datos: dict):
            cuerpo = json.dumps(datos).encode()
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

        def _autorizado(self) -> bool:
            if self.headers.get("X-Token") != token:
                self._json(403, {"error": "token"})
                return False
            return True

        def do_GET(self):
            if self._autorizado():
                self._json(200, {**estado, "ram_mb": _ram_mb()})

        def do_POST(self):
            if not self._autorizado():
                return
            if self.path == "/apagar":
                self._json(200, {"ok": True})
                log(carpeta, "apagado a pedido del cerebro")
                threading.Thread(target=srv.shutdown, daemon=True).start()
                return
            if self.path != "/hablar":
                self._json(404, {"error": "no existe"})
                return
            if not estado["listo"]:
                self._json(503, {"error": "cargando"})
                return
            try:
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                texto = str(d.get("texto") or "").strip()[:1200]
                voz = str(d.get("voz") or estado["voces"][0])
                idioma = "English" if d.get("idioma") == "English" else "Spanish"
            except Exception as e:
                self._json(400, {"error": repr(e)})
                return
            with _lock:
                flujo = hablar(carpeta, texto, voz, idioma)
                try:
                    primero = next(flujo)
                except Exception as e:
                    log(carpeta, f"fallo al hablar: {e!r}")
                    self._json(500, {"error": repr(e)})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/L16; rate=24000; channels=1")
                self.end_headers()
                try:
                    self.wfile.write(primero)
                    for trozo in flujo:
                        self.wfile.write(trozo)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # el cerebro corto (por ejemplo, lo interrumpiste): se deja de generar

    srv = ThreadingHTTPServer(("127.0.0.1", puerto), Pedido)
    srv.daemon_threads = True
    log(carpeta, f"escuchando en 127.0.0.1:{puerto}")
    srv.serve_forever()


if __name__ == "__main__":
    carpeta, puerto = Path(sys.argv[1]), int(sys.argv[2])
    token = (carpeta / "servicio.token").read_text(encoding="utf-8").strip()
    threading.Thread(target=cargar, args=(carpeta,), daemon=True).start()
    servir(carpeta, puerto, token)

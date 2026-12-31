"""Vigilante: Halo se da cuenta solo de lo que le esta fallando, sin que el usuario tenga que decirlo.

Cada 15 minutos lee lo nuevo de su registro (logs/cerebro.log) y agrupa los errores que se repiten (sin los numeros
ni los nombres que cambian, "no pude descargar la nota 123" y "...la nota 456" son el mismo problema).
- Lo que tiene arreglo seguro lo arregla solo (reiniciar WhatsApp Web, volver a abrir el navegador de Halo).
- Lo que necesita al usuario (un permiso de Google que falta, volver a vincular WhatsApp) se lo avisa UNA vez, con el
  paso exacto.
- Lo demas queda anotado con cuantas veces paso, para que el que mantiene el codigo lo arregle de raiz.
Todo se ve en Memoria > Fiabilidad.
"""
from __future__ import annotations

import contextlib
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("cerebro")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS problemas (
    firma TEXT PRIMARY KEY,
    ejemplo TEXT NOT NULL,
    veces INTEGER NOT NULL DEFAULT 0,
    primero REAL NOT NULL,
    ultimo REAL NOT NULL,
    estado TEXT NOT NULL DEFAULT 'abierto',   -- abierto | arreglado_solo | avisado | resuelto
    accion TEXT NOT NULL DEFAULT ''            -- lo que hizo Halo o lo que necesita del usuario
);
"""

# (patron, que hacer, explicacion para el usuario). que: "reiniciar_whatsapp", "reiniciar_navegador" o "avisar"
REMEDIOS = [
    (r"\[whatsapp\].*(no disponible|closed|desconect|Target page)", "reiniciar_whatsapp",
     "WhatsApp Web se cerró; lo volví a abrir."),
    (r"\[navegador\].*(closed|no disponible|crash)", "reiniciar_whatsapp", "El navegador de Halo se cerró; lo volví a abrir."),
    (r"falta un permiso de Google", "avisar",
     "A Google le falta un permiso: en la app toca Ajustes > Cuentas de Google > Dar permisos nuevos."),
    (r"\[google\].*(invalid_grant|Google no acepto el acceso)", "avisar",
     "Google cerró la sesión de Halo: vuelve a conectar tu cuenta en Ajustes > Cuentas de Google."),
    (r"\[finanzas\].*volver a iniciar sesion", "avisar",
     "Un banco pide que vuelvas a iniciar sesión: en la PC abre http://127.0.0.1:8765/plaid y vuelve a conectarlo. Los demás siguen al día."),
    (r"\[whatsapp\].*(vincular|QR|cerro la sesion)", "avisar",
     "WhatsApp Web pide volver a vincular: abre WhatsApp en el celular > Dispositivos vinculados."),
]
LINEA = re.compile(r"^\d{4}-\d{2}-\d{2} [\d:,]+ (WARNING|ERROR|CRITICAL) [\w.]+: (.*)$")


def firma(mensaje: str) -> str:
    """El problema sin lo que cambia de una vez a otra (numeros, ids, rutas, lo que va entre comillas)."""
    m = re.sub(r"(['\"«]).*?(['\"»])", "…", mensaje)
    m = re.sub(r"https?://\S+|[A-Za-z]:\\\S+|/\S+/\S+", "<ruta>", m)
    m = re.sub(r"\b[0-9a-f]{8,}\b|\d+([.,:]\d+)*", "#", m)
    return " ".join(m.split())[:180]


class Vigilante:
    def __init__(self, mem, carpeta_logs: Path, estado=None, avisar=None):
        self.mem, self.carpeta, self.estado, self.avisar = mem, Path(carpeta_logs), estado, avisar
        self._pos = 0
        with mem._lock:
            mem.db.executescript(ESQUEMA)

    def _nuevas_lineas(self) -> list[str]:
        archivo = self.carpeta / "cerebro.log"
        if not archivo.exists():
            return []
        tam = archivo.stat().st_size
        if self._pos == 0 or tam < self._pos:  # primera vez o el registro se roto: solo lo ultimo
            self._pos = max(0, tam - 400_000)
        with archivo.open("r", encoding="utf-8", errors="replace") as f:
            f.seek(self._pos)
            texto = f.read()
            self._pos = f.tell()
        return texto.splitlines()

    def revisar(self, lineas: list[str] | None = None) -> dict:
        """Agrupa los errores nuevos. Devuelve {firma: (veces, ejemplo)} de esta pasada."""
        lineas = self._nuevas_lineas() if lineas is None else lineas
        vistos: dict[str, list] = {}
        traza = None
        for ln in lineas:
            if ln.startswith("Traceback"):
                traza = []
                continue
            if traza is not None:
                if ln.startswith((" ", "\t")):
                    continue
                vistos.setdefault(firma(ln), [0, ln.strip()[:300]])[0] += 1  # la ultima linea de la traza: el error
                traza = None
                continue
            m = LINEA.match(ln)
            if m:
                msg = m.group(2)
                if msg.startswith("[herramienta]") or "GET /" in msg:
                    continue
                vistos.setdefault(firma(msg), [0, msg[:300]])[0] += 1
        ahora = time.time()
        with self.mem._lock:
            for f, (n, ej) in vistos.items():
                self.mem.db.execute(
                    "INSERT INTO problemas (firma, ejemplo, veces, primero, ultimo) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(firma) DO UPDATE SET veces=veces+excluded.veces, ultimo=excluded.ultimo, "
                    "ejemplo=excluded.ejemplo, estado=CASE WHEN estado='resuelto' THEN 'abierto' ELSE estado END",
                    (f, ej, n, ahora, ahora))
            # lo que no volvio a pasar en 2 dias queda resuelto (si vuelve, se reabre solo): antes quedaban
            # abiertos para siempre y la lista no decia que seguia fallando de verdad. Tambien lo ya avisado: si meses
            # despues vuelve a caerse, se avisa otra vez
            self.mem.db.execute("UPDATE problemas SET estado='resuelto' WHERE estado!='resuelto' AND ultimo < ?",
                                (ahora - 2 * 86400,))
        return {f: tuple(v) for f, v in vistos.items()}

    async def actuar(self, vistos: dict) -> list[str]:
        """Lo que se arregla solo, se arregla; lo que necesita al usuario se le avisa una sola vez."""
        hecho = []
        for f, (n, ej) in vistos.items():
            for patron, que, explicacion in REMEDIOS:
                if not re.search(patron, ej, re.I):
                    continue
                with self.mem._lock:
                    fila = self.mem.db.execute("SELECT estado, accion FROM problemas WHERE firma=?", (f,)).fetchone()
                if que == "avisar":
                    if fila and fila["estado"] == "avisado":
                        break
                    if self.avisar is not None:
                        with contextlib.suppress(Exception):
                            await self.avisar(explicacion, titulo="🛠️ Necesito un paso tuyo")
                    self._marcar(f, "avisado", explicacion)
                    hecho.append(explicacion)
                else:
                    if await self._reiniciar(que):
                        self._marcar(f, "arreglado_solo", explicacion)
                        hecho.append(explicacion)
                break
        return hecho

    async def _reiniciar(self, que: str) -> bool:
        """Reabre el navegador oculto (WhatsApp Web, Discord y las paginas lo comparten), solo si de verdad esta
        caido: si esta vinculado y funcionando, no se toca."""
        e = self.estado
        wa = getattr(e, "whatsapp", None) if e is not None else None
        if que != "reiniciar_whatsapp" or wa is None or not wa.conf.get("activo"):
            return False
        try:
            if (await wa.estado()).get("estado") in ("vinculado", "esperando_qr", "esperando_codigo"):
                return False
            await wa.reabrir()
            return True
        except Exception as ex:
            log.info("[vigilante] no pude reabrir el navegador: %s", ex)
        return False

    def _marcar(self, f: str, estado: str, accion: str):
        with self.mem._lock:
            self.mem.db.execute("UPDATE problemas SET estado=?, accion=? WHERE firma=?", (estado, accion, f))

    def lista(self, dias: float = 7) -> list[dict]:
        with self.mem._lock:
            return [dict(x) for x in self.mem.db.execute(
                "SELECT * FROM problemas WHERE ultimo > ? ORDER BY ultimo DESC LIMIT 60",
                (time.time() - dias * 86400,))]

    async def programar(self, cada: float = 900):
        import asyncio
        await asyncio.sleep(120)
        while True:
            try:
                hecho = await self.actuar(self.revisar())
                if hecho:
                    log.info("[vigilante] %s", "; ".join(hecho))
            except Exception as e:
                log.info("[vigilante] no pude revisar: %s", e)
            await asyncio.sleep(cada)

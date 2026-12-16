"""Guardian de la cuota de tu Claude Pro.

Tu plan tiene dos limites que comparten Halo, la app de Claude y Claude Code: uno que se renueva cada 5 horas y
otro semanal. Halo lleva su propia cuenta para no gastarlo todo y dejarte reserva:

- "ahorro": Claude solo para lo dificil; lo demas con los modelos gratis y el local.
- "equilibrado" (por defecto): Claude para tus cuentas, mensajes y lo dificil, con tope por ventana y por semana.
- "maximo": Claude primero para casi todo, sin tope propio (solo el del plan).

Si Claude avisa que llegaste al limite del plan, Halo deja de usarlo hasta que se renueve y sigue con lo demas.
La memoria del dia a dia (escuchar, transcribir, guardar recuerdos, aprender habitos) nunca pasa por Claude.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone

MODOS = ("ahorro", "equilibrado", "maximo")
# respuestas de Halo con Claude por ventana de 5 horas y por semana (None = sin tope propio)
TOPES = {"ahorro": (12, 80), "equilibrado": (35, 250), "maximo": (None, None)}
# lo que se manda primero a Claude en cada modo
TIPOS_CLAUDE = {
    "ahorro": {"complejo", "pesado"},
    "equilibrado": {"complejo", "pesado", "google", "resumen"},
    "maximo": {"complejo", "pesado", "google", "resumen", "normal", "actual", "foto"},
}
CINCO_HORAS = 5 * 3600
SEMANA = 7 * 24 * 3600

_LIMITE_PLAN = re.compile(r"usage limit|limit reached|rate.?limit|hit your limit|out of (extra )?usage|"
                          r"exceeded .*limit|quota", re.I)


def hora_pico(ahora: datetime | None = None) -> bool:
    """Dias de semana de 5 a 11 am hora del Pacifico: ahi la cuota de 5 horas se gasta mas rapido."""
    utc = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    pacifico = utc - timedelta(hours=8)  # suficiente para decidir (una hora de diferencia en verano no importa)
    return pacifico.weekday() < 5 and 5 <= pacifico.hour < 11


class Cuota:
    def __init__(self, cfg, reloj=time.time):
        self.cfg = cfg
        self.reloj = reloj
        self.ruta = cfg.carpeta / "cuota_claude.json"
        try:
            self.datos = json.loads(self.ruta.read_text("utf-8"))
        except Exception:
            self.datos = {}
        self.datos.setdefault("usos", [])
        self.datos.setdefault("pausa_hasta", 0)

    # ------------------------------------------------------------------ ajustes
    @property
    def modo(self) -> str:
        m = self.cfg["modelo"].get("claude_modo", "equilibrado")
        return m if m in MODOS else "equilibrado"

    def poner_modo(self, modo: str):
        if modo not in MODOS:
            raise ValueError(f"modo desconocido: {modo}")
        self.cfg["modelo"]["claude_modo"] = modo
        self.cfg.guardar()

    # ------------------------------------------------------------------ cuenta
    def _guardar(self):
        ahora = self.reloj()
        self.datos["usos"] = [t for t in self.datos["usos"] if ahora - t < SEMANA]
        tmp = self.ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.datos), "utf-8")
        tmp.replace(self.ruta)

    def usados(self) -> tuple[int, int]:
        ahora = self.reloj()
        usos = self.datos["usos"]
        return sum(ahora - t < CINCO_HORAS for t in usos), sum(ahora - t < SEMANA for t in usos)

    def anotar(self):
        self.datos["usos"].append(self.reloj())
        self._guardar()

    def limite_del_plan(self, error: str) -> bool:
        """Claude dijo que se acabo el limite del plan: no se usa hasta que se renueve (o 1 hora)."""
        if not _LIMITE_PLAN.search(error or ""):
            return False
        espera = 3600
        m = re.search(r"resets? (?:at|in) [^0-9]*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", error or "", re.I)
        if m:
            h, mi = int(m.group(1)) % 12, int(m.group(2) or 0)
            if (m.group(3) or "").lower() == "pm":
                h += 12
            ahora = datetime.now()
            hasta = ahora.replace(hour=h, minute=mi, second=0, microsecond=0)
            if hasta <= ahora:
                hasta += timedelta(days=1)
            espera = min(max(300, (hasta - ahora).total_seconds()), SEMANA)
        self.datos["pausa_hasta"] = self.reloj() + espera
        self._guardar()
        return True

    # ------------------------------------------------------------------ decisiones
    def disponible(self) -> bool:
        """Se puede usar Claude ahora (sin pasar el tope de Halo ni el limite del plan)."""
        if self.reloj() < float(self.datos.get("pausa_hasta", 0)):
            return False
        tope5, tope_semana = TOPES[self.modo]
        en5, en_semana = self.usados()
        if tope5 is not None and en5 >= tope5:
            return False
        if tope_semana is not None and en_semana >= tope_semana:
            return False
        return True

    def claude_primero(self, tipo: str) -> bool:
        """Para este tipo de pregunta, ¿Claude va primero? Si no, queda de respaldo detras de los gratis."""
        if tipo not in TIPOS_CLAUDE[self.modo]:
            return False
        if self.modo == "equilibrado" and hora_pico() and tipo == "resumen":
            return False  # en la manana de semana los resumenes van con los gratis primero
        return True

    def modelo(self, tipo: str, sugerido: str | None) -> str | None:
        """En ahorro (o cerca del tope) se usa Haiku, que gasta menos; si no, el sugerido."""
        if self.modo == "ahorro":
            return "haiku"
        tope5, _ = TOPES[self.modo]
        if tope5 is not None and self.usados()[0] >= int(tope5 * 0.8):
            return "haiku"
        return sugerido

    def estado(self) -> dict:
        tope5, tope_semana = TOPES[self.modo]
        en5, en_semana = self.usados()
        pausa = float(self.datos.get("pausa_hasta", 0))
        return {"modo": self.modo, "modos": list(MODOS), "usados_5h": en5, "tope_5h": tope5,
                "usados_semana": en_semana, "tope_semana": tope_semana,
                "limite_del_plan_hasta": int(pausa) if pausa > self.reloj() else None,
                "hora_pico": hora_pico(), "disponible": self.disponible()}

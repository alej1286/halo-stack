"""Guardian de la cuota de tu Claude Pro.

Tu plan tiene dos limites que comparten Halo, la app de Claude y Claude Code: uno que se renueva cada 5 horas y
otro semanal. Halo lleva su propia cuenta para no gastarlo todo y dejarte reserva:

- "ahorro": Claude solo para lo dificil; lo demas con los modelos gratis y el local.
- "equilibrado" (por defecto): Claude para tus cuentas, mensajes y lo dificil, dejando reserva: hasta el 80 % de la
  ventana de 5 horas y el 85 % de la semana segun el % real del plan (sin lectura reciente, con tope de usos).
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
# con el % REAL del plan a la vista (se lee en cada respuesta), la reserva se cuida por porcentaje: Halo usa cada
# cuenta hasta ese % de la ventana de 5 horas y de la semana y deja el resto para ti. Contar usos (TOPES) queda solo
# para cuando no hay lectura reciente: contaba igual una pregunta corta que una larga y frenaba a Halo con el plan
# al 5 %
RESERVA = {"ahorro": (50, 60), "equilibrado": (80, 85), "maximo": (98, 99)}
LECTURA_FRESCA = 2 * 3600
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

    def limite_del_plan(self, error: str, cuenta: str = "claude-pro") -> bool:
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
        if cuenta == "claude-pro" and not self.otras_cuentas:
            self.datos["pausa_hasta"] = self.reloj() + espera
        self.datos.setdefault("pausas", {})[cuenta] = self.reloj() + espera  # solo esa cuenta: las otras siguen
        self._guardar()
        return True

    # varias cuentas Claude Pro: se usa la primera que tenga cupo; si una se acaba, salta a la siguiente
    otras_cuentas = False  # lo pone el asistente si hay mas de una

    def cuenta_disponible(self, cuenta: str) -> bool:
        if self.reloj() < float((self.datos.get("pausas") or {}).get(cuenta, 0)):
            return False
        p = self.plan(cuenta) or {}
        tope5, tope_sem = RESERVA[self.modo] if self._fresca(p) else (98, 99)
        if (p.get("cinco_horas") or {}).get("porcentaje", 0) >= tope5 or \
                (p.get("semana") or {}).get("porcentaje", 0) >= tope_sem:
            return False
        return True

    def _fresca(self, p: dict | None) -> bool:
        return bool(p) and self.reloj() - float(p.get("visto") or 0) < LECTURA_FRESCA

    def lectura_reciente(self, cuenta: str) -> bool:
        """Se leyo hace poco el % real de esa cuenta, con sus dos ventanas."""
        p = (self.datos.get("planes") or {}).get(cuenta) or {}
        return all(self._fresca(p.get(k)) for k in ("five_hour", "seven_day"))  # cada ventana con su hora: a veces llega una

    def _mas_reciente(self) -> dict | None:
        """El % de la cuenta leida hace menos tiempo (la que Halo esta usando)."""
        planes = [p for p in self.planes().values() if p]
        return max(planes, key=lambda p: p.get("visto") or 0) if planes else None

    def segun_plan(self) -> bool:
        """Hay lectura reciente del % real de alguna cuenta: la reserva se cuida por porcentaje, no contando usos."""
        return any(self._fresca(p) for p in self.planes().values())

    def planes(self) -> dict:
        nombres = set((self.datos.get("planes") or {})) | {"claude-pro"}
        return {c: self.plan(c) for c in sorted(nombres)}

    # ------------------------------------------------------------------ decisiones
    def disponible(self) -> bool:
        """Se puede usar Claude ahora (sin pasar el tope de Halo ni el limite del plan)."""
        if self.reloj() < float(self.datos.get("pausa_hasta", 0)):
            return False
        if self.segun_plan():
            return True  # cada cuenta se mira por su % real (cuenta_disponible)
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

    def gastado(self) -> float:
        """El % mas alto que va gastado de tu plan (ventana de 5 horas o semana), segun lo que informa Claude, en
        la cuenta que va primero."""
        p = self.plan() or {}
        return max([float((p.get(k) or {}).get("porcentaje") or 0) for k in ("cinco_horas", "semana")] or [0.0])

    def modelo(self, tipo: str, sugerido: str | None, critico: bool = False) -> str | None:
        """Que Claude usar. Lo critico (tu memoria, tus datos y documentos) siempre con Sonnet: ahi no puede haber
        errores. Lo demas con Haiku (rapido, gasta poco) y, aunque la tarea sea de Sonnet, con Haiku si estas en
        ahorro o (salvo en maximo) el plan ya va por mas del 85% (asi no te quedas sin Claude para lo importante)."""
        if critico:
            return "sonnet"
        if sugerido is None:
            return "haiku"
        if self.modo == "ahorro" or (self.modo != "maximo" and self.gastado() >= 85):
            return "haiku"
        tope5, _ = TOPES[self.modo]
        if tope5 is not None and self.usados()[0] >= int(tope5 * 0.8):
            return "haiku"
        return sugerido

    # ------------------------------------------------------------------ lo que dice tu plan (Claude Code)
    def anotar_plan(self, info: dict, cuenta: str = "claude-pro"):
        """rate_limit_event de Claude Code: % usado de tu plan (ventana de 5 horas y semana) y cuando se renueva.
        Es el mismo limite que ves en claude.ai (lo comparten Halo, la app de Claude y Claude Code)."""
        def seg(t):
            t = float(t or 0)
            return t / 1000 if t > 1e11 else t  # a veces viene en milisegundos

        def pct(u):
            u = float(u)
            return round(u * 100 if u <= 1.0 else u, 1)  # 0-1 o 0-100 segun la version
        ventanas = {}
        for k, v in ((info.get("unifiedWindows") or {}).items()):
            if isinstance(v, dict) and v.get("utilization") is not None:
                ventanas[k] = {"porcentaje": pct(v["utilization"]), "renueva": seg(v.get("resetsAt"))}
        tipo = info.get("rateLimitType")
        if tipo and info.get("utilization") is not None and tipo not in ventanas:
            ventanas[tipo] = {"porcentaje": pct(info["utilization"]), "renueva": seg(info.get("resetsAt"))}
        if not self.datos.get("plan_visto"):
            import logging
            logging.getLogger("cerebro").info("[cuota] Claude Code informa del plan: %s", json.dumps(info)[:400])
            self.datos["plan_visto"] = True
        planes = self.datos.setdefault("planes", {})
        if ventanas:
            for v in ventanas.values():
                v["visto"] = self.reloj()
            planes[cuenta] = {**(planes.get(cuenta) or {}), **ventanas, "visto": self.reloj()}
            if cuenta == "claude-pro":
                self.datos["plan"] = planes[cuenta]
        if info.get("status") == "rejected" and info.get("resetsAt"):  # el plan dice que se acabo
            pausas = self.datos.setdefault("pausas", {})
            pausas[cuenta] = max(float(pausas.get(cuenta, 0)), seg(info["resetsAt"]))
            if cuenta == "claude-pro" and not self.otras_cuentas:
                self.datos["pausa_hasta"] = max(float(self.datos.get("pausa_hasta", 0)), seg(info["resetsAt"]))
        self._guardar()

    def plan(self, cuenta: str = "claude-pro") -> dict | None:
        p = (self.datos.get("planes") or {}).get(cuenta) or (self.datos.get("plan") if cuenta == "claude-pro" else None)
        if not p:
            return None
        ahora = self.reloj()
        out = {}
        for k, nombre in (("five_hour", "cinco_horas"), ("seven_day", "semana")):
            v = p.get(k)
            if v:
                renovado = v.get("renueva") and v["renueva"] < ahora  # ya se renovo desde que lo vimos
                out[nombre] = {"porcentaje": 0.0 if renovado else v["porcentaje"],
                               "renueva": None if renovado else int(v["renueva"] or 0) or None}
        out["visto"] = int(p.get("visto", 0))
        return out

    def resumen_hablado(self) -> str:
        """Para "¿cuanto Claude llevo?": dicho como persona."""
        from datetime import datetime
        p = self.plan()
        en5, en_semana = self.usados()
        partes = []
        if p and p.get("cinco_horas"):
            c = p["cinco_horas"]
            h = datetime.fromtimestamp(c["renueva"]) if c.get("renueva") else None
            partes.append(f"Llevas el {c['porcentaje']:.0f}% de tu limite de 5 horas"
                          + (f", que se renueva a las {h.hour % 12 or 12}:{h.minute:02d} "
                             f"{'am' if h.hour < 12 else 'pm'}" if h else ""))
        if p and p.get("semana"):
            s = p["semana"]
            dias = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
            partes.append(f"y el {s['porcentaje']:.0f}% del semanal"
                          + (f", que se renueva el {dias[datetime.fromtimestamp(s['renueva']).weekday()]}"
                             if s.get("renueva") else ""))
        if not partes:
            partes.append("Todavia no tengo el porcentaje de tu plan: lo veo la proxima vez que conteste con Claude")
        return (" ".join(partes) + f". Halo lo uso {en5} veces en estas 5 horas y {en_semana} en la semana "
                f"(modo {self.modo}).")

    def estado(self) -> dict:
        tope5, tope_semana = TOPES[self.modo]
        en5, en_semana = self.usados()
        pausa = float(self.datos.get("pausa_hasta", 0))
        return {"modo": self.modo, "modos": list(MODOS), "usados_5h": en5, "tope_5h": tope5,
                "usados_semana": en_semana, "tope_semana": tope_semana,
                "limite_del_plan_hasta": int(pausa) if pausa > self.reloj() else None,
                "hora_pico": hora_pico(), "disponible": self.disponible(), "plan": self.plan(),
                "segun_plan": self.segun_plan(), "plan_reciente": self._mas_reciente(),
                "reserva_5h": RESERVA[self.modo][0],
                "reserva_semana": RESERVA[self.modo][1],
                "cuentas": {c: {"plan": p, "disponible": self.cuenta_disponible(c)} for c, p in self.planes().items()}}

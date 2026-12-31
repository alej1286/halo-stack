"""Las cuentas de Claude: horario de trabajo y reserva de la personal."""
from __future__ import annotations

from datetime import datetime

# ---------------------------------------------------------------- varias cuentas Claude Pro: trabajo y personal
HORARIO_TRABAJO = {"dias": [0, 1, 2, 3, 4], "desde": "08:00", "hasta": "17:00"}  # lunes a viernes
RESERVA_PERSONAL = 50  # % de la semana: en horario de trabajo, Halo no pasa de aqui con tu cuenta personal


def en_horario(horario: dict | None, ahora: datetime | None = None) -> bool:
    h = horario or HORARIO_TRABAJO
    ahora = ahora or datetime.now()
    if ahora.weekday() not in (h.get("dias") or []):
        return False
    hm = ahora.strftime("%H:%M")
    return str(h.get("desde") or "00:00") <= hm < str(h.get("hasta") or "24:00")


def cuentas_claude_en_orden(listas: dict, todas: dict, plan_de, ahora: datetime | None = None) -> list[str]:
    """Que cuentas Claude Pro se pueden usar ahora y en que orden.
    - Trabajo: solo en su horario (fuera de el no se tocan).
    - Personal: la mas cuidada. En horario de trabajo va al final y solo hasta RESERVA_PERSONAL % de la semana;
      fuera del horario (noches y fines de semana) es la que se usa.
    - Sin rol: como siempre."""
    trabajo = [k for k, v in listas.items() if v.get("rol") == "trabajo"]
    personales = [k for k, v in listas.items() if v.get("rol") == "personal"]
    otras = [k for k in listas if k not in trabajo and k not in personales]
    trabajo_ahora = [k for k in trabajo if en_horario(listas[k].get("horario"), ahora)]
    hay_trabajo_hoy = any(en_horario(v.get("horario"), ahora) for v in todas.values()
                          if v.get("tipo") == "claude_code" and v.get("rol") == "trabajo")
    orden = trabajo_ahora + otras
    for k in personales:
        if hay_trabajo_hoy:
            semana = ((plan_de(listas[k].get("cuenta") or "claude-pro") or {}).get("semana") or {}).get("porcentaje", 0)
            if semana >= float(listas[k].get("reserva") or RESERVA_PERSONAL):
                continue  # se guarda para ti
        orden.append(k)
    return orden

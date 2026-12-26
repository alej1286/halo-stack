"""Que modelos de la nube funcionan de verdad. Cada 6 horas (y unos minutos despues de arrancar) se le hace a cada
uno una pregunta minima con respuesta conocida. Los que fallan (sin cupo, de pago sin saldo, retirado, no contesta)
quedan EN PAUSA hasta la proxima revision: Halo no pierde tiempo probandolos en cada pregunta. No se cambia tu
configuracion: en cuanto vuelven a funcionar, vuelven solos. Te avisa una vez (en Ajustes) cuando cambia la lista.
El resultado queda en HaloStack/salud_modelos.json (y sobrevive a un reinicio)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

log = logging.getLogger("cerebro")

ARCHIVO = "salud_modelos.json"
CADA = 6 * 3600
QUE_ES = {"de_pago": "sin saldo o de pago", "sin_plan": "tu plan no lo incluye", "sin_cupo_gratis": "sin cupo",
          "retirado": "ya no existe", "fallo": "no contestó", "ocupado": "ocupado", "contesto_mal": "contestó mal",
          "sin_herramientas": "no acepta herramientas"}


def leer(carpeta) -> dict:
    try:
        return json.loads((Path(carpeta) / ARCHIVO).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"cuando": 0, "modelos": {}, "avisado": []}


def _pausar(nombre: str, segundos: float):
    from . import proveedores
    proveedores._PAUSA[nombre] = max(proveedores._PAUSA.get(nombre, 0), time.monotonic() + segundos)


def aplicar_al_arrancar(carpeta):
    """Los que fallaron en la ultima revision (de hace menos de 6 h) siguen en pausa despues de un reinicio."""
    d = leer(carpeta)
    falta = CADA - (time.time() - float(d.get("cuando") or 0))
    if falta <= 0:
        return
    for nombre, r in (d.get("modelos") or {}).items():
        if not r.get("ok"):
            _pausar(nombre, falta if r.get("estado") != "ocupado" else min(falta, 1800))


async def revisar(cfg, avisar=None) -> dict:
    from . import catalogo
    activos = {n: p for n, p in cfg.proveedores_activos().items() if p.get("tipo") not in ("ollama", "claude_code")}

    async def uno(nombre, p):
        try:
            r = await asyncio.wait_for(catalogo.probar(p, p.get("modelo") or ""), 40)
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "estado": "fallo", "error": str(e)[:200] or e.__class__.__name__}
        return nombre, {**r, "nombre_visible": p.get("nombre") or nombre, "cuando": time.time()}

    resultados = dict(await asyncio.gather(*(uno(n, p) for n, p in activos.items())))
    for nombre, r in resultados.items():
        if not r.get("ok") or r.get("estado") == "contesto_mal":
            # ocupado: media hora; lo demas (sin cupo, sin saldo, retirado, no contesta): hasta la proxima revision
            _pausar(nombre, 1800 if r.get("estado") == "ocupado" else CADA)
    previo = leer(cfg.carpeta)
    malos = sorted(n for n, r in resultados.items() if not r.get("ok") or r.get("estado") == "contesto_mal")
    d = {"cuando": time.time(), "modelos": resultados, "avisado": previo.get("avisado") or []}
    if malos != sorted(d["avisado"]) and avisar is not None:
        if malos:
            lineas = [f"- {resultados[n]['nombre_visible']}: {QUE_ES.get(resultados[n].get('estado'), 'falló')}"
                      for n in malos]
            buenos = [resultados[n]["nombre_visible"] for n in resultados if n not in malos]
            texto = ("Estos modelos no funcionan ahora y quedan en pausa (Halo no pierde tiempo con ellos; los vuelve "
                     "a probar cada 6 horas y vuelven solos):\n" + "\n".join(lineas)
                     + (f"\n\nFuncionan: {', '.join(buenos)}." if buenos else "\n\nNinguno de la nube funciona: "
                        "contesta tu Claude o el modelo local."))
            await avisar(texto, f"🛠️ Modelos en pausa: {len(malos)}")
        else:
            await avisar("Todos los modelos de la nube volvieron a funcionar.", "🛠️ Modelos: todos funcionan")
        d["avisado"] = malos
    (Path(cfg.carpeta) / ARCHIVO).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("[modelos] revisados: %d funcionan, en pausa: %s", len(resultados) - len(malos), ", ".join(malos) or "-")
    return d

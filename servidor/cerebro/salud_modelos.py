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


def _reactivar(nombre: str):
    """Paso la prueba: sale de la pausa YA (antes seguia en pausa hasta que vencia, aunque funcionara)."""
    from . import proveedores
    if proveedores._PAUSA.pop(nombre, None) is not None or proveedores._FALLOS.get(nombre):
        proveedores._FALLOS.pop(nombre, None)
        proveedores.guardar_fallos()


# cuanto dura la pausa segun lo que paso: lo pasajero se vuelve a probar en media hora; lo que no se arregla solo
# (sin saldo, fuera del plan, retirado) espera un dia; sin cupo, hasta la proxima revision
OCUPADO_S = 1800
DURA = {"ocupado": OCUPADO_S, "fallo": OCUPADO_S, "contesto_mal": OCUPADO_S, "sin_cupo_gratis": CADA,
        "de_pago": 24 * 3600, "sin_plan": 24 * 3600, "retirado": 24 * 3600, "sin_herramientas": 24 * 3600}


def _duracion(r: dict) -> float:
    return DURA.get(r.get("estado") or "fallo", OCUPADO_S)


def aplicar_al_arrancar(carpeta):
    """Los que fallaron siguen en pausa despues de un reinicio, pero SOLO lo que les quedaba (antes cada reinicio
    -y hay uno en cada publicacion- les volvia a poner media hora entera: Gemini casi nunca salia de la pausa)."""
    d = leer(carpeta)
    ahora = time.time()
    for nombre, r in (d.get("modelos") or {}).items():
        if r.get("ok") and r.get("estado") != "contesto_mal":
            continue
        cuando = float(r.get("cuando") or d.get("cuando") or 0)
        falta = cuando + _duracion(r) - ahora
        if falta > 0:
            _pausar(nombre, falta)


def proxima(d: dict) -> float:
    """Segundos hasta la proxima revision: si hay alguno pasajero (ocupado, no contesto), en media hora se vuelven a
    probar solo esos; si no, la revision completa cada 6 h."""
    pasajeros = [r for r in (d.get("modelos") or {}).values()
                 if (not r.get("ok") or r.get("estado") == "contesto_mal") and _duracion(r) <= OCUPADO_S]
    return OCUPADO_S if pasajeros else CADA


def pasajeros(d: dict) -> set[str]:
    return {n for n, r in (d.get("modelos") or {}).items()
            if (not r.get("ok") or r.get("estado") == "contesto_mal") and _duracion(r) <= OCUPADO_S}


async def revisar(cfg, avisar=None, solo: set[str] | None = None) -> dict:
    """solo: probar solo esos (los pasajeros, cada media hora); los demas conservan su ultimo resultado."""
    from . import catalogo
    activos = {n: p for n, p in cfg.proveedores_activos().items() if p.get("tipo") not in ("ollama", "claude_code")}
    if solo is not None:
        activos = {n: p for n, p in activos.items() if n in solo}

    async def uno(nombre, p):
        try:
            r = await asyncio.wait_for(catalogo.probar(p, p.get("modelo") or ""), 75)
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "estado": "fallo", "error": str(e)[:200] or e.__class__.__name__}
        return nombre, {**r, "nombre_visible": p.get("nombre") or nombre, "cuando": time.time()}

    # los que comparten servicio y clave se prueban UNO TRAS OTRO (los tres de Gemini a la vez se estorbaban y los
    # mas lentos pasaban de 30 s: quedaban "ocupados" sin estarlo); servicios distintos, a la vez
    grupos: dict[tuple, list] = {}
    for n, p in activos.items():
        grupos.setdefault((p.get("url") or n, p.get("api_key") or p.get("clave_de") or ""), []).append((n, p))

    async def en_fila(lista):
        return [await uno(n, p) for n, p in lista]

    resultados = {n: r for fila in await asyncio.gather(*(en_fila(g) for g in grupos.values())) for n, r in fila}
    for nombre, r in resultados.items():
        if not r.get("ok") or r.get("estado") == "contesto_mal":
            _pausar(nombre, _duracion(r))
        else:
            _reactivar(nombre)
    if solo is not None:  # los no probados ahora conservan su resultado anterior
        resultados = {**(leer(cfg.carpeta).get("modelos") or {}), **resultados}
        resultados = {n: r for n, r in resultados.items() if n in cfg.proveedores_activos()}
    previo = leer(cfg.carpeta)
    # los que ya no se usan (los apagaste, o «Solo costo cero» los bloqueo ahora mismo) no "vuelven solos"
    en_uso = cfg.proveedores_activos()
    malos = sorted(n for n, r in resultados.items() if n in en_uso and (not r.get("ok") or r.get("estado") == "contesto_mal"))
    d = {"cuando": time.time(), "modelos": resultados, "avisado": previo.get("avisado") or []}
    # y tampoco "volvieron a funcionar": se olvidan sin avisar
    d["avisado"] = [n for n in d["avisado"] if n in en_uso]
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

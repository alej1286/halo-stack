"""Revisar las notas de Google Keep del usuario y guardarlas en la boveda.

1. El navegador de Halo (con su sesion de Google) lee cada nota.
2. Antes de que ningun modelo la vea, los secretos (contrasenas, cuentas, tarjetas, numeros de identidad) se guardan
   cifrados y en el texto quedan marcadores ‹Bn›.
3. La nota entera tambien se guarda cifrada (categoria "nota"): no queda en claro en la base de datos.
4. SOLO el modelo local (en esta PC) lee la nota ya tapada y saca datos duraderos sobre el usuario; cada dato se
   guarda en la memoria solo si todo lo que dice esta en la nota (nada inventado). Ninguna nota va a la nube.
"""
from __future__ import annotations

import json
import logging
import time

log = logging.getLogger("cerebro")

PROMPT = """Esta es una nota del usuario (de su Google Keep). Los marcadores como ‹B3› son datos protegidos: si un \
dato los necesita, copialos exactamente igual; nunca los cambies ni adivines lo que esconden.
Saca SOLO datos duraderos y utiles sobre el usuario y su vida: personas y su relacion con el, lugares, cuentas o \
servicios que usa (por nombre), fechas importantes, tramites, metas, preferencias. Cada dato en una frase completa \
que empiece con "El usuario" o con el nombre de la persona. Solo lo que la nota dice, sin deducir ni completar.
Si la nota es pasajera (lista de compras, recordatorio ya vencido, apunte sin sentido), devuelve una lista vacia.
Responde solo JSON: {{"datos": ["...", "..."]}}

NOTA:
{nota}"""

ESTADO: dict = {"estado": "sin empezar"}


async def importar(estado, maximo: int = 300) -> dict:
    """Corre en segundo plano. Devuelve (y deja en ESTADO) lo que hizo."""
    b, asist, mem = estado.boveda, estado.asistente, estado.mem
    if b is None:
        raise RuntimeError("La boveda no esta disponible")
    ESTADO.clear()
    ESTADO.update({"estado": "leyendo", "inicio": time.time(), "total": 0, "hechas": 0, "nuevas": 0,
                   "secretos": 0, "datos": 0})
    try:
        notas = await estado.navegador.keep_notas(maximo)
    except Exception as e:
        ESTADO.update({"estado": "error", "error": str(e)[:200]})
        raise
    ESTADO.update({"estado": "clasificando", "total": len(notas)})
    for nota in notas:
        texto = nota["texto"].strip()
        ESTADO["hechas"] += 1
        if len(texto) < 3 or b.tiene(texto):
            continue  # ya revisada antes (la misma nota sin cambios)
        tapada, ids = b.tapar_nuevos(texto, "nota de Keep", "keep")
        ESTADO["secretos"] += len(ids)
        titulo = " ".join(tapada.split())[:60] or "Nota de Keep"
        b.guardar(texto, f"Nota de Keep: {titulo}", "nota", "keep")
        ESTADO["nuevas"] += 1
        if len(tapada) < 25:
            continue
        try:
            salida = await asist.completar(PROMPT.format(nota=tapada[:6000]), max_tokens=700, formato="json",
                                           solo_local=True)
            datos = json.loads(salida[salida.find("{"):salida.rfind("}") + 1] or "{}").get("datos") or []
        except RuntimeError:
            ESTADO.update({"estado": "error", "error": "El modelo local no está disponible; las notas quedaron "
                                                        "guardadas cifradas pero no clasificadas."})
            return dict(ESTADO)
        except Exception as e:
            log.info("[keep] una nota no se pudo clasificar: %s", e.__class__.__name__)
            continue
        for d in datos[:12]:
            if isinstance(d, str) and len(d) >= 12:
                if await mem.agregar(d.strip(), origen="keep", fuente=tapada) is not None:
                    ESTADO["datos"] += 1
    ESTADO.update({"estado": "listo", "fin": time.time()})
    log.info("[keep] %d notas leidas, %d nuevas, %d datos protegidos, %d datos a la memoria",
             ESTADO["total"], ESTADO["nuevas"], ESTADO["secretos"], ESTADO["datos"])
    asist.despertar()  # los datos nuevos se enlazan al grafo en la proxima pausa
    return dict(ESTADO)

"""Mantenimiento nocturno: mantiene la memoria chica, rapida y respaldada.

1. Conversaciones mas viejas que N dias -> un resumen por dia (recuerdo tipo
   'diario', con vector, para que el asistente lo encuentre) y el texto completo
   pasa al archivo comprimido (zlib, ~4x mas chico). No se pierde nada.
2. Fotos viejas: se reducen (lado 512, WebP) en vez de borrarse.
3. Compacta la base (incremental_vacuum, FTS optimize, optimize, checkpoint del WAL).
4. Copia de seguridad compacta (VACUUM INTO), se guardan las ultimas N.
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import datetime, timedelta
from pathlib import Path

PROMPT_DIA = """Resume en un parrafo (maximo 80 palabras, en espanol, tercera persona) lo
importante que el usuario hizo, pregunto o conto el {fecha}. Solo lo util para recordar
despues; omite saludos y preguntas triviales. Si no hay nada util responde: NADA

{charla}
"""


def _reducir_foto(ruta: Path, lado: int) -> bool:
    """Achica una foto vieja (si aun es grande). Devuelve True si la cambio."""
    try:
        from PIL import Image

        with Image.open(ruta) as img:
            if max(img.size) <= lado:
                return False
            img = img.convert("RGB")
            img.thumbnail((lado, lado))
            tmp = ruta.with_suffix(".tmp")
            img.save(tmp, "WEBP", quality=60, method=6)
        mtime = ruta.stat().st_mtime
        tmp.replace(ruta)
        import os
        os.utime(ruta, (mtime, mtime))
        return True
    except Exception as e:
        print(f"[mantenimiento] no pude reducir {ruta.name}: {e}")
        return False


async def ejecutar(cfg, mem, asistente) -> dict:
    inicio = time.perf_counter()
    cm = cfg["memoria"]
    rep = {"dias_resumidos": 0, "conversaciones_archivadas": 0, "fotos_reducidas": 0}

    # 1) resumir dias viejos
    limite = time.time() - float(cm.get("dias_conversaciones", 60)) * 86400
    with mem._lock:
        filas = [dict(f) for f in mem.db.execute(
            "SELECT id, ts, pregunta, respuesta, foto FROM conversaciones WHERE ts < ? ORDER BY ts", (limite,))]
    por_dia: dict[str, list[dict]] = {}
    for f in filas:
        por_dia.setdefault(datetime.fromtimestamp(f["ts"]).strftime("%Y-%m-%d"), []).append(f)
    for dia, convs in por_dia.items():
        charla = "\n".join(f"U: {c['pregunta'][:300]}\nA: {c['respuesta'][:300]}" for c in convs)[:6000]
        try:
            resumen = (await asistente.completar(PROMPT_DIA.format(fecha=dia, charla=charla), 200)).strip()
        except Exception as e:
            print(f"[mantenimiento] sin modelo, lo intento manana: {e}")
            break
        if resumen and "NADA" not in resumen.upper()[:10]:
            # el resumen solo puede contar lo que esta en las conversaciones de ese dia
            rid = await mem.agregar(f"{dia}: {resumen}", origen="auto", tipo="diario", fuente=f"{dia}\n{charla}",
                                    ref=f"tus conversaciones del {dia}")
            if rid:
                with mem._lock:  # fecha real del dia, no la de hoy
                    ts = datetime.strptime(dia, "%Y-%m-%d").timestamp()
                    mem.db.execute("UPDATE recuerdos SET creado=?, usado=? WHERE id=?", (ts, ts, rid))
        ids = [c["id"] for c in convs]
        with mem._lock:
            completas = [dict(f) for f in mem.db.execute(
                f"SELECT ts, origen, proveedor, pregunta, respuesta, foto, ms FROM conversaciones "
                f"WHERE id IN ({','.join('?' * len(ids))}) ORDER BY ts", ids)]
            mem.db.execute("BEGIN")
            try:
                mem.archivar_dia(dia, completas)
                mem.db.execute(f"DELETE FROM conversaciones WHERE id IN ({','.join('?' * len(ids))})", ids)
                mem.db.execute("COMMIT")
            except Exception:
                mem.db.execute("ROLLBACK")
                raise
        rep["dias_resumidos"] += 1
        rep["conversaciones_archivadas"] += len(ids)

    # 2) fotos viejas: mas chicas, pero se conservan
    limite_fotos = time.time() - float(cm.get("dias_fotos", 30)) * 86400
    lado = int(cm.get("lado_foto_vieja", 512))
    for foto in mem.fotos.glob("*"):
        if foto.is_file() and foto.stat().st_mtime < limite_fotos:
            if await asyncio.to_thread(_reducir_foto, foto, lado):
                rep["fotos_reducidas"] += 1

    # 3) grafo: enlazar recuerdos que quedaron pendientes y quitar entidades sueltas
    rep["recuerdos_enlazados"] = 0
    for rid, texto in await asyncio.to_thread(mem.grafo.pendientes, int(cm.get("enlazar_por_noche", 300))):
        try:
            await mem.grafo.enlazar(rid, texto, asistente.completar)
            rep["recuerdos_enlazados"] += 1
        except Exception as e:
            print(f"[mantenimiento] grafo: lo intento manana ({e})")
            break
    rep["entidades_sueltas_borradas"] = mem.grafo.limpiar_huerfanas()
    if (b := getattr(mem, "boveda", None)) is not None:  # un secreto que se colo en algun lado: se tapa solo
        try:
            rep["no_eran_secretos"] = await asyncio.to_thread(b.limpiar_invalidos)
            rep["secretos_protegidos"] = await b.proteger_existentes()
            rep["documentos_protegidos"] = await asyncio.to_thread(asistente.proteger_biblioteca)
            rep["titulos_claros"] = await asyncio.to_thread(b.titular)
        except Exception as e:
            print(f"[mantenimiento] boveda: {e}")
    try:  # reglas fijas: nodos que son fechas o numeros sueltos, relaciones que no encajan, direcciones repetidas
        rep["grafo_ordenado"] = await asyncio.to_thread(mem.grafo.depurar)
    except Exception as e:
        print(f"[mantenimiento] grafo: no pude ordenarlo ({e})")

    # 4) vectores pendientes (si los embeddings estuvieron caidos) y compactar
    await mem.preparar()
    rep["duplicados_unidos"] = mem.fusionar_duplicados()
    with contextlib.suppress(Exception):
        from . import consolidar
        if asistente is not None:
            rep["consolidados"] = await consolidar.consolidar(asistente)
    # cada noche: que cada dato diga de donde sale (se guardan fuente y cita; lo que no aparece en ninguna fuente
    # pasa a "por confirmar" y lo que quedo detenido por error en la cuarentena vuelve con su fuente)
    with contextlib.suppress(Exception):
        from . import auditar_memoria as am
        bov = getattr(asistente, "boveda", None) if asistente is not None else None
        extra = None
        google = getattr(getattr(asistente, "herramientas", None), "google", None)
        if google is not None and getattr(google, "conectada", False):
            extra = await am.buscar_en_correos(google, mem, cfg.carpeta, bov, maximo=60)
        a = await asyncio.to_thread(am.auditar, mem, cfg.carpeta, bov, True, extra)
        c = await am.rescatar_cuarentena(mem, cfg.carpeta, bov, True)
        rep["auditoria"] = {"respaldados": a["estados"].get("respaldado", 0), "por_confirmar": len(a["inventados"]),
                            "sin_comprobar": len(a["sin_comprobar"]), "rescatados": c["rescatados"]}
        am.guardar_reporte(cfg.carpeta, {**a, "cuarentena": c, "noche": True})
    # examen nocturno: preguntas con respuesta conocida; si Halo contesta peor que antes, te avisa
    with contextlib.suppress(Exception):
        from . import preparar_llamada
        entrenando = bool(preparar_llamada.TAREA.get("entrenando"))  # la tarjeta esta ocupada entrenando tu voz
        if asistente is not None and cfg["memoria"].get("examen_nocturno", True) and not entrenando:
            from . import examen
            # siempre: quita las preguntas mal hechas o de datos borrados y completa las que falten
            await examen.generar(mem, lambda p: asistente._completar_nube(p, max_tokens=300, espera=60),
                                 cfg.carpeta)
            r = await examen.tomar(asistente, cfg.carpeta)
            rep["examen"] = {"bien": r["bien"], "total": r["total"], "pct": r["pct"]}
            if examen.empeoro(examen.historial(cfg.carpeta)) and getattr(asistente, "avisar", None):
                titulo, texto = examen.aviso(r)
                await asistente.avisar(texto, titulo)
    # examen del buscador: ¿encuentra el dato cuando preguntas con otras palabras? (avisa si un cambio lo empeoro)
    with contextlib.suppress(Exception):
        if asistente is not None and cfg["memoria"].get("examen_nocturno", True):
            from . import examen_busqueda as eb
            await eb.generar(mem, lambda p: asistente._completar_nube(p, max_tokens=200, espera=60), cfg.carpeta)
            r = await eb.tomar(mem, cfg.carpeta)
            rep["examen_busqueda"] = {"bien": r["bien"], "total": r["total"], "pct": r["pct"]}
            if eb.empeoro(eb.historial(cfg.carpeta)) and getattr(asistente, "avisar", None):
                titulo, texto = eb.aviso(r)
                await asistente.avisar(texto, titulo)
    # datos que chocan entre si (dos direcciones "actuales"...): el modelo confirma y tu decides en Memoria
    with contextlib.suppress(Exception):
        if asistente is not None:
            from . import contradicciones
            r = await contradicciones.buscar(mem, lambda p: asistente._completar_nube(p, max_tokens=200, espera=60))
            rep["contradicciones"] = r
            if r["nuevas"] and getattr(asistente, "avisar", None):
                await asistente.avisar(f"Encontré {r['nuevas']} pareja(s) de datos que chocan entre sí. Elige cuál "
                                       "es el bueno en Memoria › Más › Datos que chocan.", "🧩 Datos que chocan en tu memoria")
    # pagos fijos de tus movimientos del banco (solo lectura): quedan en tu memoria con el dia y el monto reales
    with contextlib.suppress(Exception):
        fin = getattr(getattr(asistente, "herramientas", None), "finanzas", None)
        if fin is not None and fin.conectado:
            from . import finanzas as fz
            await fin.actualizar(si_mas_viejo_que=6 * 3600)
            rep["pagos_fijos"] = await fz.aprender_pagos_fijos(mem, fin)
            rep["cargos_evitables"] = await fz.avisar_cargos_evitables(mem, fin, getattr(asistente, "avisar", None))
    with mem._lock:
        mem.db.execute("PRAGMA incremental_vacuum")
        if mem.fts:
            mem.db.execute("INSERT INTO recuerdos_fts(recuerdos_fts) VALUES('optimize')")
        mem.db.execute("PRAGMA optimize")
        mem.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # 5) respaldo
    copias = cfg.carpeta / "respaldos"
    copias.mkdir(exist_ok=True)
    destino = copias / f"memoria-{datetime.now():%Y%m%d}.db"
    if not destino.exists():
        with mem._lock:
            mem.db.execute("VACUUM INTO ?", (str(destino),))
    n = max(1, int(cm.get("copias_seguridad", 3)))
    for viejo in sorted(copias.glob("memoria-*.db"))[:-n]:
        viejo.unlink(missing_ok=True)

    mem.meta("ultimo_mantenimiento", datetime.now().isoformat(timespec="seconds"))
    rep["segundos"] = round(time.perf_counter() - inicio, 2)
    # automejora: repasar lo de hoy con el modelo local (nunca tu cuenta personal), esperando RAM libre y que no estes
    # en una llamada
    try:
        from . import automejora
        rep["automejora"] = await automejora.noche(mem, asistente)
    except Exception as e:  # noqa: BLE001
        print(f"[mantenimiento] automejora: {e!r}")
    rep.update(mem.estadisticas())
    print(f"[mantenimiento] {rep}")
    return rep


async def programar(cfg, mem, asistente):
    """Corre todos los dias a la hora configurada (por defecto 3 am)."""
    while True:
        hora = int(cfg["memoria"].get("hora_mantenimiento", 3))
        ahora = datetime.now()
        prox = ahora.replace(hour=hora, minute=7, second=0, microsecond=0)
        if prox <= ahora:
            prox += timedelta(days=1)
        await asyncio.sleep((prox - ahora).total_seconds())
        try:
            await ejecutar(cfg, mem, asistente)
        except Exception as e:
            print(f"[mantenimiento] error: {e!r}")

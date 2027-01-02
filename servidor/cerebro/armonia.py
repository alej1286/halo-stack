"""Chequeo general: TODO lo acordado, comprobado a la vez sobre el sistema real.

Cada mejora tiene su prueba, pero una mejora nueva puede romper otra sin que nadie lo note. Este chequeo junta en un
solo lugar las especificaciones que el usuario fue pidiendo y las mira todas juntas, con sus datos reales:

1. base de datos sana (integridad, sin repetidos, sin huerfanos, cada dato con su fuente, todo con su vector);
2. privacidad (tus datos nunca van a un modelo que entrena con ellos; el trabajo de fondo tampoco);
3. rapidez (buscar en la memoria, el modelo local, tu Claude Pro);
4. calidad (los examenes de respuestas y del buscador, recientes y sobre el minimo);
5. servicios (WhatsApp y Discord vinculados, al menos un modelo de la nube o Claude, el modelo local);
6. la PC (RAM y tarjeta de video con margen, un solo modelo grande cargado);
7. acuerdos (web y app de la misma version, trabajo pesado de madrugada, tope de fondo, sin errores en el registro).

Solo lee: no cambia nada. De noche corre solo y avisa unicamente si algo no cumple.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("cerebro")

MINIMO_EXAMEN = 80        # % de respuestas correctas
MINIMO_BUSCADOR = 80      # % de datos encontrados con otras palabras
RAM_LIBRE_GB = 2.0
VRAM_LIBRE_GB = 0.4
BUSQUEDA_MAX_S = 1.5
LOCAL_PRIMERA_MAX_S = 5.0
CLAUDE_PRIMERA_MAX_S = 8.0


def _c(nombre: str, ok: bool, detalle: str, grave: bool = True) -> dict:
    return {"nombre": nombre, "ok": bool(ok), "detalle": detalle, "grave": grave}


# ---------------------------------------------------------------------------------------------- 1. base de datos
def revisar_bd(db, ids_boveda: set[int] | None, modelo_vec: str) -> list[dict]:
    out = []
    r = db.execute("PRAGMA quick_check").fetchone()[0]
    out.append(_c("bd: integridad", r == "ok", r))
    total = db.execute("SELECT count(*) FROM recuerdos").fetchone()[0]
    cols = {f[1] for f in db.execute("PRAGMA table_info(recuerdos)")}
    if "ref" in cols:
        sin_ref = db.execute("SELECT count(*) FROM recuerdos WHERE ref IS NULL OR trim(ref)=''").fetchone()[0]
        out.append(_c("bd: cada dato con su fuente", sin_ref == 0, f"{sin_ref} de {total} sin fuente"))
    # lo ya no vigente es historia: no se borra ni se usa, repetido o no
    vale = "WHERE vigente_hasta IS NULL " if "vigente_hasta" in cols else ""
    rep = db.execute(f"SELECT count(*) FROM (SELECT texto FROM recuerdos {vale}GROUP BY lower(trim(texto)) "
                     "HAVING count(*) > 1)").fetchone()[0]
    out.append(_c("bd: sin datos repetidos", rep == 0, f"{rep} textos repetidos"))
    sin_vec = db.execute("SELECT count(*) FROM recuerdos WHERE vec IS NULL OR modelo_vec IS NOT ?",
                         (modelo_vec,)).fetchone()[0]
    out.append(_c("bd: todo con su vector (buscador)", sin_vec == 0, f"{sin_vec} sin vector del modelo actual"))
    tablas = {f[0] for f in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if {"relaciones", "menciones", "entidades"} <= tablas:
        rel = db.execute("SELECT count(*) FROM relaciones r WHERE r.recuerdo NOT IN (SELECT id FROM recuerdos) "
                         "OR r.origen NOT IN (SELECT id FROM entidades) "
                         "OR r.destino NOT IN (SELECT id FROM entidades)").fetchone()[0]
        men = db.execute("SELECT count(*) FROM menciones m WHERE m.recuerdo NOT IN (SELECT id FROM recuerdos) "
                         "OR m.entidad NOT IN (SELECT id FROM entidades)").fetchone()[0]
        out.append(_c("bd: grafo sin piezas sueltas", rel + men == 0,
                      f"{rel} relaciones y {men} menciones que apuntan a algo borrado"))
        from .conocimiento import relaciones_sospechosas
        malas = relaciones_sospechosas(db)
        out.append(_c("bd: grafo sin relaciones al revés", not malas,
                      f"{len(malas)} al revés o sin sentido" + (f" (ids {', '.join(str(m['id']) for m in malas[:10])})"
                                                                if malas else ""), grave=False))
    if ids_boveda is not None:
        usados: set[int] = set()
        for (t,) in db.execute("SELECT texto FROM recuerdos WHERE texto LIKE '%‹B%'"):
            usados |= {int(n) for n in re.findall(r"‹B(\d+)›", t)}
        rotos = sorted(usados - ids_boveda)
        out.append(_c("bd: marcadores de la bóveda válidos", not rotos,
                      f"{len(rotos)} marcadores sin dato en la bóveda" + (f" ({rotos[:5]})" if rotos else "")))
    out.append(_c("bd: recuerdos", total > 0, f"{total} recuerdos", grave=False))
    return out


# ---------------------------------------------------------------------------------------------- 2. privacidad
def revisar_privacidad(activos: dict, proveedores: dict) -> list[dict]:
    from . import selector
    from .config import entrena_con_datos
    malos = []
    for tipo in sorted(selector.PRIVADOS):
        for origen in ("telefono", "voz", "llamada"):
            malos += [f"{tipo}/{origen}: {n}" for n in selector.alternativas(tipo, activos, origen)
                      if entrena_con_datos(n, proveedores)]
    for tipo in ("complejo", "normal", "pesado"):
        malos += [f"{tipo}/fondo: {n}" for n in selector.alternativas(tipo, activos, "fondo")
                  if entrena_con_datos(n, proveedores)]
    return [_c("privacidad: tus datos solo a modelos que no entrenan", not malos,
               "ninguno" if not malos else "; ".join(malos[:6]))]


# ---------------------------------------------------------------------------------------------- 4. calidad
def revisar_calidad(carpeta) -> list[dict]:
    from . import examen, examen_busqueda
    out = []
    for nombre, hist, minimo in (("calidad: examen de respuestas", examen.historial(Path(carpeta)), MINIMO_EXAMEN),
                                 ("calidad: examen del buscador", examen_busqueda.historial(carpeta),
                                  MINIMO_BUSCADOR)):
        ult = hist[-1] if hist else None
        if not ult or ult.get("pct") is None:
            out.append(_c(nombre, False, "todavía no se ha hecho", grave=False))
            continue
        horas = (time.time() - float(ult.get("cuando", 0))) / 3600
        c = _c(nombre, ult["pct"] >= minimo and horas < 36,
               f"{ult['pct']}% ({ult.get('bien')}/{ult.get('total')}), hace {horas:.0f} h; mínimo {minimo}%")
        c["aparte"] = horas < 36 and examen.avisado_hace_poco(hist)  # el examen ya aviso el mismo, con las que fallo
        out.append(c)
    return out


# ---------------------------------------------------------------------------------------------- 6. la PC
def revisar_pc(rec: dict) -> list[dict]:
    out = []
    ram = rec.get("ram") or {}
    if ram:
        out.append(_c("PC: RAM con margen", float(ram.get("libre_gb", 0)) >= RAM_LIBRE_GB,
                      f"{ram.get('libre_gb')} GB libres de {ram.get('total_gb')} (mínimo {RAM_LIBRE_GB})"))
    gpu = rec.get("gpu") or {}
    if gpu.get("total_gb"):
        out.append(_c("PC: tarjeta de video con margen", float(gpu.get("libre_gb", 0)) >= VRAM_LIBRE_GB,
                      f"{gpu.get('libre_gb')} GB libres de {gpu.get('total_gb')}"))
    grandes = [m for m in rec.get("modelos") or [] if "gemma" in str(m.get("nombre", "")).lower()]
    out.append(_c("PC: un solo modelo grande cargado", len(grandes) <= 1, f"{len(grandes)} cargado(s)"))
    return out


# ---------------------------------------------------------------------------------------------- 7. acuerdos
def revisar_acuerdos(cfg, carpeta) -> list[dict]:
    from . import tope_fondo
    out = []
    carpeta = Path(carpeta)
    hora = int(cfg["memoria"].get("hora_mantenimiento", 3))
    out.append(_c("acuerdo: trabajo pesado de madrugada", hora in tope_fondo.MADRUGADA,
                  f"mantenimiento a las {hora}:00"))
    tope = int(cfg["modelo"].get("tope_fondo_dia", tope_fondo.TOPE))
    out.append(_c("acuerdo: tope de fondo de día", tope != 0, f"{tope} tareas por modelo gratis"
                  + (" (sin tope)" if tope < 0 else ""), grave=False))
    v = (cfg.datos.get("voz") or {}) if hasattr(cfg, "datos") else {}
    out.append(_c("acuerdo: 'todo cargado en la tarjeta' apagado salvo que lo prendas",
                  True, "prendido por ti" if v.get("todo_cargado") else "apagado (por defecto)", grave=False))
    # la carpeta web (no sus archivos: el zip conserva la hora en que se compilo) se pone junto con el APK
    apk, web = carpeta / "app" / "HaloStack.apk", carpeta / "web"
    if apk.exists() and (web / "main.dart.js").exists():
        dif = abs(apk.stat().st_mtime - web.stat().st_mtime) / 60
        version = ""
        with contextlib.suppress(OSError):
            version = (carpeta / "app" / "version.txt").read_text().strip()
        out.append(_c("acuerdo: web y app de la misma versión", dif < 30,
                      f"app {version}; instaladas con {dif:.0f} min de diferencia"))
    return out


def errores_del_registro(carpeta, horas: float = 24) -> list[dict]:
    """Errores de verdad (Traceback/ERROR) del cerebro en las ultimas horas. Los 429/503 de modelos gratis no
    cuentan: son cupos ajenos y ya hay respaldo."""
    ruta = Path(carpeta) / "logs" / "cerebro.log"
    if not ruta.exists():
        return []
    desde = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - horas * 3600))
    errores = []
    with contextlib.suppress(OSError):
        with ruta.open("r", encoding="utf-8", errors="ignore") as f:
            for linea in f:
                if linea[:16] < desde:
                    continue
                if (" ERROR " in linea or "Traceback" in linea) and not re.search(r"\b(429|503)\b", linea):
                    errores.append(linea.strip()[:200])
    return [_c("registro: sin errores en 24 h", not errores,
               f"{len(errores)} error(es)" + (f"; último: {errores[-1]}" if errores else ""))]


# ---------------------------------------------------------------------------------------------- todo junto
async def revisar(estado, sesiones=None) -> dict:
    """Corre todo. `estado` es el del servidor (cfg, mem, asistente, boveda); `sesiones` una corrutina opcional que
    devuelve el estado de WhatsApp/Discord."""
    t0 = time.monotonic()
    cfg, mem = estado.cfg, estado.mem
    checks: list[dict] = []

    async def parte(nombre, fn):
        try:
            r = fn()
            r = await r if asyncio.iscoroutine(r) else r
            checks.extend(r)
        except Exception as e:  # noqa: BLE001
            checks.append(_c(nombre, False, f"no se pudo revisar: {str(e)[:150]}"))

    def bd():
        ids = None
        b = getattr(estado, "boveda", None)
        with mem._lock:
            if b is not None:
                ids = {f[0] for f in mem.db.execute("SELECT id FROM boveda")}
            return revisar_bd(mem.db, ids, mem.emb.nombre)
    await parte("bd", bd)

    def repetidos():
        from . import limpieza
        r = limpieza.proponer(mem)
        malos = [a for a in r["acciones"] if a["accion"] == "borrar"]
        dudosos = [a for a in r["acciones"] if a["accion"] == "por_confirmar"]
        return [_c("bd: sin repetidos con otras palabras ni datos basura", not malos,
                   f"{len(malos)} para quitar" + (f" (p. ej. {malos[0]['id']}: {malos[0]['motivo']})" if malos else "")),
                _c("bd: datos con fuente real", not dudosos, f"{len(dudosos)} sin fuente concreta o con fecha dudosa",
                   grave=False)]
    await parte("repetidos", lambda: asyncio.to_thread(repetidos))
    await parte("privacidad", lambda: revisar_privacidad(cfg.proveedores_activos(), cfg["proveedores"]))

    async def rapidez():
        out = []
        t = time.perf_counter()
        await mem.buscar_hibrido("¿cuándo vence el contrato de la casa?", 6, pesos={})
        s = time.perf_counter() - t
        out.append(_c("rapidez: buscar en la memoria", s <= BUSQUEDA_MAX_S, f"{s:.2f} s (máximo {BUSQUEDA_MAX_S})"))
        from . import catalogo
        local = cfg["modelo"].get("local_preferido", "local")
        activos = cfg.proveedores_activos()
        nombre_local = next((n for n in (local, "local_moe", "local") if n in activos), None)
        if nombre_local:
            r = await catalogo.probar(activos[nombre_local], activos[nombre_local].get("modelo") or "")
            pw = r.get("primera_palabra_s") or r.get("segundos") or 99
            out.append(_c("rapidez: modelo local", bool(r.get("ok")) and pw <= LOCAL_PRIMERA_MAX_S,
                          f"primera palabra {pw:.1f} s" if r.get("ok") else f"no contestó: {str(r.get('error'))[:80]}"))
        a = getattr(estado, "asistente", None)
        if a is not None:
            d = a._rapidez()
            claude = {n: v for n, v in d.items() if n.startswith("claude_pro") and (v or [0, 0])[1] >= 3}
            if claude:
                mejor = min(v[0] for v in claude.values()) / 1000
                out.append(_c("rapidez: tu Claude Pro", mejor <= CLAUDE_PRIMERA_MAX_S,
                              f"primera palabra ~{mejor:.1f} s (promedio medido)"))
        return out
    await parte("rapidez", rapidez)
    await parte("calidad", lambda: revisar_calidad(cfg.carpeta))

    async def servicios():
        from . import salud_modelos
        out = []
        if sesiones is not None:
            s = await sesiones()
            for v in s.values():
                out.append(_c(f"servicio: {v['nombre']} vinculado", not v.get("caducado"), v.get("estado", "")))
        h = getattr(estado, "herramientas", None) or getattr(getattr(estado, "asistente", None), "herramientas", None)
        if h is not None:
            try:
                cal = await asyncio.wait_for(h.ejecutar("calendario_ver", {"dias": 1}), 10)
                ok = not re.search(r"(?i)error|no pude|no esta conectad|vuelve a conectar|token", cal or "")
                out.append(_c("servicio: calendario de Google se puede leer", ok, "sí" if ok else (cal or "")[:120]))
            except Exception as e:  # noqa: BLE001
                out.append(_c("servicio: calendario de Google se puede leer", False, str(e)[:120]))
            fin = getattr(h, "finanzas", None)
            if fin is not None and getattr(fin, "conectado", False):
                horas = [(time.time() - float(b.get("actualizado_ts") or 0)) / 3600
                         for b in fin.datos.get("bancos", {}).values()]
                viejo = max(horas) if horas else 999
                out.append(_c("servicio: bancos (solo lectura) al día", viejo < 30,
                              f"{len(horas)} banco(s); el más viejo leído hace {viejo:.0f} h"))
        sm = salud_modelos.leer(cfg.carpeta).get("modelos") or {}
        bien = [n for n, v in sm.items() if v.get("ok")]
        claude = [n for n, v in cfg.proveedores_activos().items() if v.get("tipo") == "claude_code"]
        out.append(_c("servicio: hay modelo de la nube o Claude", bool(bien or claude),
                      f"nube que funciona: {', '.join(bien) or 'ninguna'}; Claude Pro: {len(claude)} cuenta(s)"))
        return out
    await parte("servicios", servicios)

    async def pc():
        from . import recursos
        d = await asyncio.get_running_loop().run_in_executor(recursos.proceso(), recursos.medir, str(cfg.carpeta))
        return revisar_pc(d)
    await parte("pc", pc)
    await parte("acuerdos", lambda: revisar_acuerdos(cfg, cfg.carpeta))
    await parte("registro", lambda: errores_del_registro(cfg.carpeta))
    fallas = [c for c in checks if not c["ok"] and c["grave"]]
    res = {"cuando": time.time(), "ok": not fallas, "fallas": len(fallas), "total": len(checks),
           "segundos": round(time.monotonic() - t0, 1), "checks": checks}
    with contextlib.suppress(OSError):
        (Path(cfg.carpeta) / "armonia.json").write_text(json.dumps(res, ensure_ascii=False, indent=1),
                                                         encoding="utf-8")
    return res


# lo que se dice la misma noche; lo demas (un examen flojo, una noche lenta), solo si falla dos seguidas
_YA = re.compile(r"^(bd: integridad|privacidad|servicio|rapidez real: todas contestan)")
# el modelo local llena la tarjeta a proposito: se anota, pero no es algo que tengas que saber
_CALLAR = re.compile(r"^PC: tarjeta de video")
_LLANO = (("calidad: examen de respuestas", "Contesta peor de lo acordado"), ("calidad: examen del buscador", "Encuentra peor tus datos"),
          ("rapidez real: todas contestan", "Hay preguntas que no contesta"), ("rapidez real: sabe", "No supo algo que debe saber"),
          ("rapidez real: respuestas coherentes", "Se contradice"), ("rapidez", "Está más lento"), ("privacidad", "Privacidad"), ("PC", "La PC va justa"), ("registro", "Hubo errores internos"),
          ("bd", "Tu memoria tiene algo por arreglar"))


def aviso(res: dict, anterior: dict | None = None) -> tuple[str, str] | None:
    """(titulo, texto), o None si nada de lo que falla merece avisarte."""
    antes = {c["nombre"] for c in (anterior or {}).get("checks") or [] if not c["ok"]}
    malos = [c for c in res["checks"] if not c["ok"] and c["grave"] and not _CALLAR.search(c["nombre"]) and not c.get("aparte")
             and (_YA.search(c["nombre"]) or c["nombre"] in antes)]
    if not malos:
        return None

    def llano(c):
        que = next((t for p, t in _LLANO if c["nombre"].startswith(p)), "No cumple: " + c["nombre"].split(": ", 1)[-1])
        return f"- {que}: {c['detalle']}"
    return "🛠️ Revisión de la noche", "Esto no cumple lo acordado:\n" + "\n".join(llano(c) for c in malos[:8])


# ---------------------------------------------------------------------------------------------- rapidez real
PREGUNTAS_RAPIDEZ = [  # de cada tipo; se pueden cambiar en HaloStack/rapidez_preguntas.json (no va al repo)
    "¿Qué hora es?", "¿Qué hora es en Madrid?", "¿Cuánto es el 15% de 80?", "¿Qué pagos tengo esta semana?",
    "¿Qué tengo mañana en el calendario?", "¿Dónde trabajo?", "¿Cuánto tengo en el banco?",
    "¿Me alcanza el dinero para los pagos de esta semana?", "¿Cuándo se vence el contrato de la casa?",
    "¿Cuál es la capital de Australia?", "¿Qué noticias hay hoy de tecnología?",
    # fallos que ya pasaron una vez (26-27/12): quedan medidos cada noche para que no vuelvan
    "hola", "¿Quién escribió Cien años de soledad?",
]
# respuestas que dicen que no sabe algo que si tiene que saber (su trabajo, cultura general, un saludo)
NO_SUPO = re.compile(r"(?i)no lo tengo claro|no lo tengo anotado|no tengo informaci[oó]n|no s[eé] (d[oó]nde|qui[eé]n)|no encontr[eé] nada|"
                     r"d[eé]jame revisarlo")


async def medir_rapidez(estado, preguntas: list[str] | None = None, espera: float = 90, fondo: bool = False) -> dict:
    """Cada pregunta como si la hicieras desde el telefono (mismas rutas y modelos), sin guardar nada: primera
    palabra de la respuesta (los avisos de espera no cuentan), total, consultas y quien contesto. Una a la vez, como las harias tu. fondo=True (la de cada noche): sin tu
    cuenta personal de Claude."""
    from .memoria import SIN_PERSONAL
    SIN_PERSONAL.set(fondo)
    carpeta = Path(estado.cfg.carpeta)
    if preguntas is None:
        with contextlib.suppress(Exception):
            preguntas = json.loads((carpeta / "rapidez_preguntas.json").read_text(encoding="utf-8"))
    preguntas = [str(p) for p in (preguntas or PREGUNTAS_RAPIDEZ)][:20]
    # recien arrancado, el modelo grande de la PC tarda ~50 s en quedar listo: medir antes da tiempos de arranque,
    # no los de siempre
    with contextlib.suppress(Exception):
        from . import local_moe
        if local_moe.definitivo(estado.cfg):
            hasta = time.monotonic() + 120
            while not local_moe.disponible() and time.monotonic() < hasta:
                await asyncio.sleep(2)
    filas = []
    for q in preguntas:
        t0 = time.perf_counter()
        primera, fin, consultas = None, {}, 0
        try:
            async def correr():
                nonlocal primera, fin, consultas
                async for ev in estado.asistente.responder(q, None, "prueba"):
                    if ev.get("t") == "delta" and not ev.get("espera") and (ev.get("texto") or "").strip():
                        # "Lo averiguo..." no es una respuesta: contarlo escondia lo que de verdad esperas
                        primera = primera if primera is not None else time.perf_counter() - t0
                    elif ev.get("t") == "reinicia":
                        primera = None  # lo dicho no vale: otro modelo la empieza de nuevo
                    elif ev.get("t") == "herramienta":
                        consultas += 1
                    elif ev.get("t") == "fin":
                        fin = ev
            await asyncio.wait_for(correr(), espera)
        except Exception as e:  # noqa: BLE001
            fin = {"proveedor": "error", "texto": str(e)[:80]}
        total = time.perf_counter() - t0
        filas.append({"pregunta": q, "primera_s": round(primera if primera is not None else total, 1),
                      "total_s": round(total, 1), "quien": fin.get("proveedor"), "tipo": fin.get("auto"),
                      "consultas": consultas, "agente": fin.get("agente"),
                      "respuesta": str(fin.get("texto") or "")[:160], "etapas_ms": fin.get("etapas") or {}})
    tot = [f["total_s"] for f in filas]
    # solo las que pasan por un modelo (los atajos dan 0 s y bajarian los percentiles)
    con_modelo = [f for f in filas if f["total_s"] > 0.05]
    etapas: dict[str, list[float]] = {}
    for f in con_modelo:
        for k, v in (f.get("etapas_ms") or {}).items():
            etapas.setdefault(k, []).append(float(v))
    res = {"cuando": time.time(), "preguntas": filas, "promedio_total_s": round(sum(tot) / len(tot), 1) if tot else 0,
           "mas_lenta": max(filas, key=lambda f: f["total_s"])["pregunta"] if filas else None,
           "p50_total_s": percentil([f["total_s"] for f in con_modelo], 50),
           "p95_total_s": percentil([f["total_s"] for f in con_modelo], 95),
           "p50_primera_s": percentil([f["primera_s"] for f in con_modelo], 50),
           "p95_primera_s": percentil([f["primera_s"] for f in con_modelo], 95),
           "consultas": sum(f["consultas"] for f in filas),
           "con_agente": sum(1 for f in filas if f["agente"]),
           "etapas_ms": {k: {"p50": percentil(v, 50), "p95": percentil(v, 95)} for k, v in etapas.items()}}
    with contextlib.suppress(OSError):
        (carpeta / "rapidez_medida.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def percentil(valores: list[float], p: float) -> float | None:
    """Percentil por interpolacion lineal (p50 = mediana)."""
    v = sorted(valores)
    if not v:
        return None
    pos = (len(v) - 1) * p / 100
    i = int(pos)
    return round(v[i] + (v[min(i + 1, len(v) - 1)] - v[i]) * (pos - i), 2)


def comparar_rapidez(nueva: dict, anterior: dict | None) -> list[dict]:
    """Chequeos de la medicion de cada noche: ninguna pregunta contesto con un error, ninguna empeoro mucho contra
    la medicion anterior, y las respuestas no se contradicen (la lista de pagos de la semana y "¿me alcanza?")."""
    out = []
    filas = nueva.get("preguntas") or []
    errores = [f["pregunta"] for f in filas if f.get("quien") in (None, "error")]
    out.append(_c("rapidez real: todas contestan", not errores,
                  "todas contestaron" if not errores else "sin respuesta: " + "; ".join(errores[:3])))
    no_supo = [f["pregunta"] for f in filas if NO_SUPO.search(f.get("respuesta") or "")
               and not re.search(r"(?i)noticias|calendario|mañana", f["pregunta"])]
    out.append(_c("rapidez real: sabe lo que debe saber", not no_supo,
                  "contestó todo" if not no_supo else "no supo: " + "; ".join(no_supo[:3])))
    antes = {f["pregunta"]: f["total_s"] for f in (anterior or {}).get("preguntas") or []}
    peores = [f"{f['pregunta']} {antes[f['pregunta']]:.0f}→{f['total_s']:.0f} s" for f in filas
              if f["pregunta"] in antes and f["total_s"] > 8 and f["total_s"] > max(2 * antes[f["pregunta"]],
                                                                                    antes[f["pregunta"]] + 5)]
    out.append(_c("rapidez real: nada empeoró", not peores,
                  f"promedio {nueva.get('promedio_total_s', 0)} s" if not peores else "; ".join(peores[:3])))
    por = {f["pregunta"]: _plano_simple(f.get("respuesta") or "") for f in filas}
    lista = next((t for q, t in por.items() if "pagos" in _plano_simple(q) and "semana" in _plano_simple(q)
                  and "alcanza" not in _plano_simple(q)), "")
    alcanza = next((t for q, t in por.items() if "alcanza" in _plano_simple(q)), "")
    n = re.search(r"\btienes (\d+)", lista)
    choca = bool(n and int(n.group(1)) > 0 and re.search(r"no te toca (ningun|nada)|ningun pago|no tienes pagos",
                                                         alcanza))
    if lista and alcanza:
        out.append(_c("rapidez real: respuestas coherentes", not choca,
                      "los pagos de la semana coinciden" if not choca else
                      "la lista de pagos de la semana y \"¿me alcanza?\" se contradicen"))
    return out


def _plano_simple(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")

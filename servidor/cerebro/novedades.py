"""Lo nuevo que todavia no viste, para los numeritos de la app (y de la web: se guarda en la PC, asi es igual en
los dos). Un numerito no se borra por entrar a la pestaña: se borra cuando abres lo nuevo.

Memoria:  cambios (registro desde la ultima vez que lo abriste), boveda (datos nuevos, uno por uno, y por categoria),
          notas de Keep nuevas, datos que chocan (hasta que decides), plazos de los proximos 7 dias (hasta que abres
          Plazos) y avisos de tu memoria (hasta que los quitas).
Asistente: avisos de la PC desde la ultima vez que abriste el chat.
Ajustes:  avisos de Halo sobre si mismo (version, entrenamiento, copias, examen...) hasta que los quitas.
Lo visto se guarda en HaloStack/vistos.json. La primera vez, todo lo que ya habia cuenta como visto."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

ARCHIVO = "vistos.json"
CLAVES = ("cambios", "boveda", "notas", "plazos", "asistente", "ajustes", "avisos_memoria")
DE_AJUSTES = re.compile(r"🛠️|entrenamiento|entren[eé]|whisper|frases que salen mal|copia de seguridad|"
                        r"actualizaci[oó]n|versi[oó]n nueva|nueva versi[oó]n|mantenimiento|modelo grande|"
                        r"necesito un paso tuyo|configuraci|acceso caduc|examen nocturno|examen del buscador|revis[eé] nuestras", re.I)
# lo que hace Halo solo para mantener ordenada la memoria (no es algo nuevo para ti)
ORDEN_INTERNO = re.compile(r"repetido|unido con otro|movido a la boveda|pago fijo actualizado|auditoria|fusion|"
                           r"consolid|reordenad|limpieza|formato", re.I)
DE_MEMORIA = re.compile(r"🧩|memoria|recuerdo|ficha|datos que chocan", re.I)


def _ruta(carpeta) -> Path:
    return Path(carpeta) / ARCHIVO


def cargar(carpeta) -> dict:
    try:
        d = json.loads(_ruta(carpeta).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001  primera vez: lo que ya habia cuenta como visto
        d = {"ts": {k: time.time() for k in CLAVES}, "ids": {}}
        _ruta(carpeta).write_text(json.dumps(d), encoding="utf-8")
    d.setdefault("ts", {})
    d.setdefault("ids", {})
    for k in CLAVES:
        d["ts"].setdefault(k, time.time())
    return d


def marcar(carpeta, clave: str, ids: list | None = None) -> dict:
    """Viste una clave entera (todo lo de antes de ahora) o solo algunos ids (un dato de la boveda, un aviso)."""
    d = cargar(carpeta)
    if ids:
        vistos = set(map(str, d["ids"].get(clave, []))) | set(map(str, ids))
        d["ids"][clave] = sorted(vistos)[-2000:]
    else:
        d["ts"][clave] = time.time()
        d["ids"].pop(clave, None)
    _ruta(carpeta).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return d


def _avisos(mem, desde: float, vistos: set[str], filtro) -> list[dict]:
    with mem._lock:
        filas = mem.db.execute("SELECT id, ts, pregunta, respuesta FROM conversaciones WHERE origen='aviso' AND ts > ? "
                               "ORDER BY ts DESC LIMIT 60", (desde,)).fetchall()
    return [{"id": f["id"], "ts": f["ts"], "titulo": f["pregunta"] or "Aviso", "texto": (f["respuesta"] or "")[:400]}
            for f in filas if str(f["id"]) not in vistos and filtro(f["pregunta"] or "")]


def calcular(mem, boveda, carpeta) -> dict:
    d = cargar(carpeta)
    ts, ids = d["ts"], {k: set(map(str, v)) for k, v in d["ids"].items()}
    out: dict = {"memoria": {}, "visto": ts}
    m = out["memoria"]
    # el numerito cuenta lo que importa: datos nuevos que siguen en tu memoria y cambios de verdad. El orden que hace
    # Halo solo (unir repetidos, mover un numero a la boveda, reemplazar un pago del banco) no suma: llegaba a 99+
    b = mem.bitacora(ts["cambios"], 3000)
    cambios = b.get("cambios") or []
    with mem._lock:
        vivos = {f[0] for f in mem.db.execute("SELECT id FROM recuerdos")}
    nuevos = {c["recuerdo"] for c in cambios if c.get("accion") == "creado" and c.get("recuerdo") in vivos}
    de_verdad = [c for c in cambios if c.get("accion") != "creado" and c.get("recuerdo") not in nuevos
                 and not ORDEN_INTERNO.search(str(c.get("motivo") or ""))]
    actualizados = len({c["recuerdo"] for c in de_verdad if c.get("accion") == "actualizado"})
    borrados = len({c["recuerdo"] for c in de_verdad if c.get("accion") == "borrado"})
    m["cambios"] = len(nuevos) + actualizados + borrados
    m["cambios_desde"] = ts["cambios"]
    m["cambios_detalle"] = {"creados": len(nuevos), "actualizados": actualizados, "borrados": borrados}
    m["orden_interno"] = len(cambios) - len(de_verdad) - sum(1 for c in cambios if c.get("accion") == "creado")
    nuevos = []
    if boveda is not None:
        for x in boveda.lista():
            if (x.get("creado") or 0) > ts["boveda"] and str(x["id"]) not in ids.get("boveda", set()):
                nuevos.append(x)
    m["boveda"] = len(nuevos)
    m["boveda_ids"] = [x["id"] for x in nuevos]
    por_cat: dict[str, int] = {}
    for x in nuevos:
        por_cat[x["categoria"]] = por_cat.get(x["categoria"], 0) + 1
    m["boveda_por_categoria"] = por_cat
    try:
        with mem._lock:
            m["notas"] = mem.db.execute("SELECT count(*) FROM keep_notas WHERE creado > ?",
                                        (ts["notas"],)).fetchone()[0]
    except Exception:  # noqa: BLE001
        m["notas"] = 0
    # solo los dos conteos (estadisticas() completa mide fotos, archivo y grafo: lenta para cada aviso)
    from . import reglas
    with mem._lock:
        m["por_confirmar"] = mem.db.execute("SELECT count(*) FROM recuerdos WHERE confianza=? AND revisado IS NULL",
                                            (reglas.POR_CONFIRMAR,)).fetchone()[0]
    m["contradicciones"] = int(mem._contradicciones_abiertas() or 0)
    try:
        from . import plazos as pl
        prox = pl.plazos(pl.leer_recuerdos(mem), dias=7)
        m["plazos"] = sum(1 for p in prox if f"{p['fecha']}|{p['id']}" not in ids.get("plazos", set()))
    except Exception:  # noqa: BLE001
        m["plazos"] = 0
    m["avisos"] = _avisos(mem, ts["avisos_memoria"], ids.get("avisos", set()),
                          lambda t: bool(DE_MEMORIA.search(t)) and not DE_AJUSTES.search(t))
    # lo que suma el numerito de la pestaña Memoria (lo pendiente por confirmar tiene el suyo en su boton)
    m["total"] = m["cambios"] + m["boveda"] + m["notas"] + m["contradicciones"] + m["plazos"] + len(m["avisos"])
    out["ajustes"] = _avisos(mem, ts["ajustes"], ids.get("avisos", set()), lambda t: bool(DE_AJUSTES.search(t)))
    out["asistente"] = len(_avisos(mem, ts["asistente"], set(),
                                   lambda t: not DE_AJUSTES.search(t) and not DE_MEMORIA.search(t)))
    return out


def ids_plazos(mem) -> list[str]:
    """Las claves de los plazos de 7 dias que se ven al abrir Plazos (para marcarlos como vistos)."""
    from . import plazos as pl
    return [f"{p['fecha']}|{p['id']}" for p in pl.plazos(pl.leer_recuerdos(mem), dias=7)]

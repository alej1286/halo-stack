"""Limpieza de la memoria con las mismas reglas que ahora corren al guardar.

Las reglas nuevas (anclas, texto de programa, publicidad y noticias, "sale de la memoria", "presente" viejo, fechas al
reves, avisos como fuente) evitan que entre basura nueva. Esto revisa lo que YA esta guardado con esas mismas reglas y
propone que hacer con cada dato. Por defecto solo propone; con aplicar=True borra o marca "por confirmar", y cada
cambio queda en la bitacora con su motivo.
"""
from __future__ import annotations

import numpy as np

from . import anclas, reglas

# que dato se queda cuando dos dicen lo mismo: lo que dijo el usuario, luego sus documentos y correos
PRIORIDAD = {"usuario": 5, "archivo": 4, "fuente": 3, "keep": 3, "auto": 1, "habitos": 0}
# fuentes que no son fuentes: un aviso o una lista de herramientas (resumenes de Halo, no el correo o chat real)
REF_NO_FUENTE = ("aviso:", "aviso del", "gmail_buscar", "investigacion", "investigación sobre", "whatsapp_chats",
                 "tareas_ver")


def _valor(f: dict) -> tuple:
    return (PRIORIDAD.get(f["origen"], 2), int(f.get("fijo") or 0), len(f["texto"]))


def proponer(mem) -> dict:
    with mem._lock:
        # lo ya retirado ("ya no vigente") es historia: no cuenta como repetido de lo actual
        vigencia = "vigente_hasta" in {c[1] for c in mem.db.execute("PRAGMA table_info(recuerdos)")}
        filas = [dict(f) for f in mem.db.execute(
            "SELECT id, texto, origen, tipo, fijo, ref, confianza FROM recuerdos"
            + (" WHERE vigente_hasta IS NULL" if vigencia else ""))]
    por_id = {f["id"]: f for f in filas}
    acciones: dict[int, dict] = {}

    def anotar(f, accion, motivo, queda=None):
        if f["id"] not in acciones and f.get("origen") != "usuario":
            acciones[f["id"]] = {"id": f["id"], "accion": accion, "motivo": motivo, "texto": f["texto"][:220],
                                 **({"queda": queda} if queda else {})}

    import datetime as _dt
    hoy = _dt.date.today().year
    for f in filas:
        p = reglas._plano(f["texto"])
        if reglas.COMO_CODIGO.search(f["texto"]):
            anotar(f, "borrar", "quedó como texto de programa")
        elif reglas.NO_DURADERO.search(p):
            anotar(f, "borrar", "no es un dato duradero (publicidad, noticia o aviso del día)")

    # habitos repetidos o banales
    from . import habitos
    vistos: list[str] = []
    for f in sorted((f for f in filas if f["tipo"] == "habito"), key=lambda f: f["id"]):
        if habitos.es_banal(f["texto"]):
            anotar(f, "borrar", "hábito banal (preguntas de prueba)")
        elif habitos.ya_esta(f["texto"], vistos):
            anotar(f, "borrar", "hábito repetido con otras palabras")
        else:
            vistos.append(f["texto"])

    # lo que ya se sabe con otras palabras: del menos valioso al mas valioso, contra los que se quedan
    ids, mat = getattr(mem, "_ids", np.zeros(0)), getattr(mem, "_mat", np.zeros((0, 0)))
    pos = {int(i): k for k, i in enumerate(ids)}
    if len(ids):
        matf = mat.astype(np.float32) / 127.0
        def protegido(f):  # los pagos fijos los escribe el codigo con los movimientos reales del banco
            return str(f.get("ref") or "").startswith("movimientos del banco")

        def puede_quedar(f):  # un dato que va a quedar por confirmar no reemplaza a uno con fuente real
            return not str(f.get("ref") or "").lower().startswith(REF_NO_FUENTE)
        for f in sorted(filas, key=_valor):
            if f["id"] in acciones or f["origen"] == "usuario" or f["id"] not in pos or protegido(f):
                continue
            sims = matf @ matf[pos[f["id"]]]
            if hasattr(mem.emb, "escala"):
                sims = mem.emb.escala(sims)
            orden = np.argsort(-sims)[:10]
            afines = [por_id[int(ids[k])] for k in orden
                      if int(ids[k]) != f["id"] and sims[k] >= 0.55 and int(ids[k]) in por_id
                      and int(ids[k]) not in acciones and puede_quedar(por_id[int(ids[k])])]
            if afines and anclas.no_aporta(f["texto"], [a["texto"] for a in afines]):
                queda = next(a for a in afines if anclas.cubre(f["texto"], a["texto"]))
                anotar(f, "borrar", f"repite lo que ya dice el recuerdo {queda['id']}", queda=queda["id"])
            elif (al_reves := anclas.fecha_al_reves(f["texto"], [a["texto"] for a in afines])) is not None \
                    and f["confianza"] != reglas.POR_CONFIRMAR:
                anotar(f, "por_confirmar", f"la fecha {al_reves[0]:02d}/{al_reves[1]:02d}/{al_reves[2]} parece "
                                           "leída al revés (día/mes)")
    for f in filas:  # lo que queda pero hay que confirmar
        if f["confianza"] == reglas.POR_CONFIRMAR:
            continue
        p = reglas._plano(f["texto"])
        if reglas.DE_LA_MEMORIA.search(p):  # si lo repetia, ya se fue arriba; si no, el dato puede ser real
            anotar(f, "por_confirmar", "dice que sale de la propia memoria: hay que ver su fuente real")
        elif str(f.get("ref") or "").lower().startswith(REF_NO_FUENTE):
            anotar(f, "por_confirmar", "su fuente es un aviso o una búsqueda de Halo, no el correo o chat real")
        elif reglas.presente_viejo(p, hoy):
            anotar(f, "por_confirmar", "dice 'presente' pero viene de una fuente vieja")
    for a in acciones.values():  # el que queda puede haberse ido tambien (cubierto por otro): el ultimo de la cadena
        while a.get("queda") in acciones and acciones[a["queda"]].get("queda"):
            a["queda"] = acciones[a["queda"]]["queda"]
        if a.get("queda"):
            a["motivo"] = f"repite lo que ya dice el recuerdo {a['queda']}"
    lista = sorted(acciones.values(), key=lambda a: a["id"])
    return {"total": len(filas), "borrar": sum(a["accion"] == "borrar" for a in lista),
            "por_confirmar": sum(a["accion"] == "por_confirmar" for a in lista), "acciones": lista}


def copias_boveda(mem, boveda) -> list[dict]:
    """Copias repetidas de notas de Keep en la boveda que nadie usa (ningun recuerdo ni nota apunta a ellas)."""
    import re
    from . import importar_keep
    if boveda is None or getattr(boveda, "bloqueada", False):
        return []
    usados: set[int] = set()
    with mem._lock:
        for tabla, col in (("recuerdos", "texto"), ("keep_notas", "texto"), ("keep_notas", "resumen")):
            try:
                for (t,) in mem.db.execute(f"SELECT {col} FROM {tabla}"):
                    usados |= {int(n) for n in re.findall(r"‹B(\d+)›", t or "")}
            except Exception:  # noqa: BLE001
                pass
    return [{**c, "accion": "borrar_boveda", "motivo": f"copia repetida de la nota {c['queda']} (mismo título)"}
            for c in importar_keep.copias_repetidas(boveda) if c["id"] not in usados]


def aplicar(mem, acciones: list[dict], boveda=None) -> dict:
    hechos = {"borrados": 0, "marcados": 0, "copias_boveda": 0}
    for a in acciones:
        if a["accion"] == "borrar_boveda" and boveda is not None:
            hechos["copias_boveda"] += int(boveda.borrar(a["id"]))
            continue
        if a["accion"] in ("corregir", "confirmar_fuente"):
            # corregido o comprobado contra su fuente real: queda confirmado, con su origen y la fuente concreta
            with mem._lock:
                fila = mem.db.execute("SELECT origen FROM recuerdos WHERE id=?", (a["id"],)).fetchone()
            if not fila:
                continue
            if a["accion"] == "corregir" and a.get("texto"):
                import asyncio
                ok = asyncio.run(mem.editar(a["id"], a["texto"], origen=fila[0] if fila[0] != "usuario" else "usuario",
                                            motivo=f"limpieza: {a.get('motivo', '')}"[:200],
                                            confianza=reglas.CONFIRMADO))
                if not ok:
                    continue
            with mem._lock:
                mem.db.execute("UPDATE recuerdos SET confianza=?, revisado=NULL" + (", ref=?" if a.get("ref") else "")
                               + " WHERE id=?", (reglas.CONFIRMADO, *([a["ref"][:120]] if a.get("ref") else []),
                                                 a["id"]))
            hechos["corregidos"] = hechos.get("corregidos", 0) + 1
            continue
        if a["accion"] == "borrar":
            hechos["borrados"] += int(mem.ocultar(a["id"], f"limpieza: {a['motivo']}"))
        elif a["accion"] == "por_confirmar":
            with mem._lock:
                cur = mem.db.execute("UPDATE recuerdos SET confianza=?, revisado=NULL WHERE id=?",
                                     (reglas.POR_CONFIRMAR, a["id"]))
                hechos["marcados"] += cur.rowcount
    return hechos

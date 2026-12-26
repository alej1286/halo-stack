"""Compara modelos de vectores (buscar por significado) con TUS recuerdos y preguntas de prueba con la respuesta
conocida: cuantas veces el recuerdo correcto sale entre los 5 primeros (acierto@5), en que puesto (MRR) y cuanto
tarda cada pregunta. Corre en otro proceso (en el CPU), sin tocar la memoria: solo lee.

Las preguntas llegan en el pedido (no viven en el codigo): [{"q": "...", "ids": [12, 34]}]."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

# como pide cada modelo que se le pasen las preguntas y los recuerdos
PREFIJOS = {
    "intfloat/multilingual-e5-large": ("query: ", "passage: "),
    "Qwen/Qwen3-Embedding-0.6B": ("Instruct: Dada una pregunta, encuentra el dato personal que la responde\nQuery: ", ""),
    "Qwen/Qwen3-Embedding-0.6B-Q": ("Instruct: Dada una pregunta, encuentra el dato personal que la responde\nQuery: ",
                                    ""),
}


def prefijos(modelo: str) -> tuple[str, str]:
    return PREFIJOS.get(modelo, ("", ""))


def probar(carpeta: str, modelos: list[str], preguntas: list[dict], hilos: int = 4) -> dict:
    import io
    import os
    import sys

    # en un proceso sin consola (la PC arranca a Halo sin ventana) la barra de descarga escribia en "nada" y fallaba
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("TQDM_DISABLE", "1")
    if sys.stdout is None:
        sys.stdout = io.StringIO()
    if sys.stderr is None:
        sys.stderr = io.StringIO()
    import numpy as np
    from fastembed import TextEmbedding

    db = sqlite3.connect(f"file:{Path(carpeta) / 'memoria.db'}?mode=ro", uri=True)
    filas = db.execute("SELECT id, texto FROM recuerdos").fetchall()
    db.close()
    ids = [f[0] for f in filas]
    textos = [f[1] for f in filas]
    out = {"recuerdos": len(textos), "preguntas": len(preguntas), "modelos": {}}
    for modelo in modelos:
        r: dict = {}
        try:
            t0 = time.perf_counter()
            fe = TextEmbedding(modelo, providers=["CPUExecutionProvider"], threads=hilos)
            r["carga_s"] = round(time.perf_counter() - t0, 1)
            pq, pp = prefijos(modelo)
            t0 = time.perf_counter()
            mat = np.stack(list(fe.embed([pp + t for t in textos], batch_size=16))).astype(np.float32)
            r["por_recuerdo_ms"] = round((time.perf_counter() - t0) * 1000 / max(1, len(textos)), 1)
            mat /= np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9
            aciertos, rr, tiempos, detalle = 0, 0.0, [], []
            for p in preguntas:
                t0 = time.perf_counter()
                v = np.asarray(list(fe.embed([pq + p["q"]]))[0], dtype=np.float32)
                tiempos.append((time.perf_counter() - t0) * 1000)
                v /= np.linalg.norm(v) + 1e-9
                orden = [ids[i] for i in np.argsort(-(mat @ v))[:20]]
                buenos = set(p["ids"])
                puesto = next((k + 1 for k, i in enumerate(orden) if i in buenos), None)
                aciertos += bool(puesto and puesto <= 5)
                rr += 1 / puesto if puesto else 0
                detalle.append(puesto)
            r.update(acierto_5=round(aciertos / max(1, len(preguntas)), 2), mrr=round(rr / max(1, len(preguntas)), 3),
                     pregunta_ms=round(sorted(tiempos)[len(tiempos) // 2], 1), dim=int(mat.shape[1]),
                     puestos=detalle)
            # para calibrar los umbrales (duplicado / tiene que ver) de cada modelo con tus datos
            sims = mat @ mat.T
            iu = np.triu_indices(len(ids), 1)
            todas = np.sort(sims[iu])
            pct = {f"p{q}": round(float(todas[int(len(todas) * q / 100) - 1]), 3) for q in (50, 90, 99, 100)}
            top = np.argsort(-sims[iu])[:12]
            buenas, malas = [], []
            for p in preguntas:
                v = np.asarray(list(fe.embed([pq + p["q"]]))[0], dtype=np.float32)
                v /= np.linalg.norm(v) + 1e-9
                s_q = mat @ v
                buenas += [float(s_q[ids.index(i)]) for i in p["ids"] if i in ids]
                malas.append(float(np.median(s_q)))
            r["calibrar"] = {"pares": pct,
                             "pares_mas_parecidos": [[ids[iu[0][k]], ids[iu[1][k]], round(float(sims[iu][k]), 3)]
                                                     for k in top],
                             "pregunta_vs_correcto": [round(min(buenas), 3), round(float(np.median(buenas)), 3)],
                             "pregunta_vs_cualquiera_mediana": round(float(np.median(malas)), 3)}
        except Exception as e:  # noqa: BLE001
            r["error"] = f"{e.__class__.__name__}: {e}"[:300]
        out["modelos"][modelo] = r
    return out

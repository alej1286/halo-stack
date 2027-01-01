"""Pasa por todas las pantallas de la app, ya compilada, con datos inventados. Si una se rompe, termina en error.

    cd servidor && uv run python ../tools/probar_pantallas.py ../app/build/web

La web es el mismo codigo que la app del telefono: esto corre en GitHub antes de publicar cada version, asi una pantalla en
gris no llega al telefono. El recorrido esta en servidor/cerebro/pantallas.py (en la PC lo usa el chequeo de cada dia)."""
import asyncio
import contextlib
import os
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servidor"))

DATOS = (
    "El usuario trabaja en una panadería de ejemplo", "El perro del usuario se llama Max",
    "El usuario paga $20 de internet el día 5 de cada mes", "La hermana del usuario se llama Ana Ejemplo",
    "El seguro del carro del usuario vence el {cerca}", "El usuario tiene cita con el dentista el {cerca} a las 10:00 AM",
)


async def llenar(est):
    """Algo en cada pantalla: vacias se dibujan casi solas, lo que se rompe es lo que lleva datos."""
    cerca = time.strftime("%d/%m/%Y", time.localtime(time.time() + 6 * 86400))
    ids = [await est.mem.agregar(t.format(cerca=cerca), origen="usuario", ref="lo dijiste en el chat") for t in DATOS]
    dudoso = await est.mem.agregar("Puede que el vecino del usuario venda su carro", origen="auto")
    ids = [i for i in ids if i]
    assert len(ids) >= 4, "no se guardaron los datos de prueba"
    est.mem.guardar_intercambio("¿Cómo se llama mi perro?", "Se llama **Max**.\n\n- uno\n- dos", "telefono", "local", None, 900)
    est.lecciones.agregar("Contestó con una fecha vieja", "Revisar la fecha de hoy antes de decir cuánto falta para una cita")
    if est.boveda is not None:
        est.boveda.guardar("clave-de-ejemplo-123", "Wi-Fi de ejemplo", "clave")
    from cerebro import contradicciones
    contradicciones.preparar_tabla(est.mem)
    est.fichas.lista()  # crea su tabla
    ahora = time.time()
    with est.mem._lock:
        bd = est.mem.db
        if dudoso:
            bd.execute("UPDATE recuerdos SET confianza='por_confirmar' WHERE id=?", (dudoso,))
        bd.execute("INSERT INTO contradicciones (a, b, tema, por_que, creado) VALUES (?,?,?,?,?)",
                   (ids[0], ids[1], "trabajo", "ejemplo", ahora))
        e = [bd.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES (?,?,?,?,?)", (n.lower(), n, t, ahora, ahora)).lastrowid
             for n, t in (("Ana Ejemplo", "persona"), ("Panadería de ejemplo", "lugar"))]
        bd.execute("INSERT INTO relaciones (origen, tipo, destino, recuerdo, creado) VALUES (?,?,?,?,?)", (e[0], "trabaja_en", e[1], ids[0], ahora))
        bd.executemany("INSERT OR IGNORE INTO menciones VALUES (?,?)", [(ids[0], e[1]), (ids[3], e[0])])
        bd.execute("INSERT INTO fichas (sujeto, clave, campo, valor, fuente, cita, ancla, creado) VALUES (?,?,?,?,?,?,?,?)",
                   ("Ana Ejemplo", "ana ejemplo", "telefono", "555 0100", "https://ejemplo.com", "Ana Ejemplo, 555 0100", "Ana Ejemplo", ahora))


async def principal(web: Path) -> int:
    import uvicorn

    from cerebro.config import Config
    from cerebro.embeddings import Embeddings
    from cerebro.estado import Estado
    from cerebro.pantallas import SIN_RECORRER, recorrer
    from cerebro.servidor import crear_app
    cfg = Config()
    cfg["memoria"]["embeddings"] = "prueba:hash"
    shutil.copytree(web, cfg.carpeta / "web")
    est = Estado(cfg, Embeddings("prueba:hash"))
    await llenar(est)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(crear_app(est, tareas_fondo=False), host="127.0.0.1", port=puerto, log_level="warning"))
    tarea = asyncio.create_task(srv.serve())
    while not srv.started:
        if tarea.done():
            raise SystemExit("el servidor de prueba no arrancó")
        await asyncio.sleep(.1)
    try:
        r = await recorrer(f"http://127.0.0.1:{puerto}", detalle=True)
    finally:
        srv.should_exit = True
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(tarea, 15)
    for f in r["fallos"]:
        print(f"MAL  {f['pantalla']}: {f['por_que']}")
    print(f"{r['vistas'] - len(r['fallos'])} de {r['vistas']} pantallas abren bien")
    print("No se recorren: " + "; ".join(f"{k} ({v})" for k, v in SIN_RECORRER.items()))
    return 1 if r["fallos"] else 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or not (Path(sys.argv[1]) / "main.dart.js").is_file():
        raise SystemExit("uso: probar_pantallas.py <carpeta de la web compilada>")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        os.environ["HALO_STACK_DIR"] = d
        sys.exit(asyncio.run(principal(Path(sys.argv[1]))))

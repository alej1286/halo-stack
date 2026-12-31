"""Los recuerdos: ver, corregir, confirmar, exportar e importar."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from .paginas import PAGINA_IMPORTAR


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ fiabilidad de la memoria
    def _ultima_auditoria() -> dict:
        try:
            return json.loads((cfg.carpeta / "auditorias" / "ultima.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @r.get("/memoria/salud")
    async def memoria_salud():
        """Cuanto esta confirmado, por confirmar, corregido y en cuarentena; la ultima auditoria y tus reglas."""
        return {"salud": estado.mem.salud(), "auditoria": _ultima_auditoria(),
                "auditando": bool(getattr(estado, "_auditando", None) and not estado._auditando.done()),
                "reglas": cfg["memoria"].get("reglas_usuario") or [], "cuarentena": estado.mem.cuarentena(50)}

    @r.post("/memoria/auditar")
    async def memoria_auditar(todo: bool = True):
        if getattr(estado, "_auditando", None) and not estado._auditando.done():
            return {"ok": True, "ya": True}
        estado._auditando = asyncio.create_task(estado.asistente.auditar_memoria(todo=todo, buen_modelo=True))
        return {"ok": True}

    @r.post("/memoria/deshacer-borrados")
    async def memoria_deshacer(desde: float = 0):
        return {"devueltos": await estado.asistente.deshacer_borrados_dudosos(desde)}

    @r.post("/memoria/reglas")
    async def memoria_regla_nueva(datos: dict = Body(...)):
        regla = " ".join(str(datos.get("regla") or "").split())
        if len(regla) < 5:
            raise HTTPException(400, "escribe la regla")
        lista = cfg["memoria"].setdefault("reglas_usuario", [])
        if regla not in lista:
            lista.append(regla)
            cfg.guardar()
        if not (getattr(estado, "_auditando", None) and not estado._auditando.done()):
            estado._auditando = asyncio.create_task(estado.asistente.auditar_memoria(todo=True, buen_modelo=True))
        return {"ok": True, "reglas": lista}

    @r.delete("/memoria/reglas/{n}")
    async def memoria_regla_quitar(n: int):
        lista = cfg["memoria"].setdefault("reglas_usuario", [])
        if 0 <= n < len(lista):
            lista.pop(n)
            cfg.guardar()
        return {"ok": True, "reglas": lista}

    @r.post("/memorias/{id_}/confirmar")
    async def memoria_confirmar(id_: int):
        return {"ok": estado.mem.confirmar(id_)}

    @r.get("/memoria/por-confirmar")
    async def memoria_por_confirmar(todos: bool = False, limite: int = 200):
        """Lo que el sistema no pudo confirmar, para que tu decidas: confirmar, corregir, dejar o borrar."""
        return {"recuerdos": estado.mem.por_confirmar(todos, min(max(limite, 1), 500)),
                "salud": estado.mem.salud()}

    @r.post("/memorias/{id_}/mantener")
    async def memoria_mantener(id_: int):
        if not estado.mem.mantener(id_):
            raise HTTPException(404, "no existe o ya no esta por confirmar")
        return {"ok": True}

    @r.post("/memorias/{id_}/retirar")
    async def memoria_retirar(id_: int, datos: dict = Body(default={})):
        """Marca un recuerdo como ya no vigente sin borrarlo (queda como historia y se puede volver atras)."""
        if not estado.mem.retirar(id_, str(datos.get("motivo") or "lo marco el usuario como ya no vigente")):
            raise HTTPException(404, "no existe o ya estaba retirado")
        return {"ok": True}

    @r.delete("/memoria/cuarentena/{id_}")
    async def memoria_descartar(id_: int):
        if not estado.mem.descartar_cuarentena(id_):
            raise HTTPException(404, "no existe")
        return {"ok": True}

    @r.post("/memoria/cuarentena/{id_}/rescatar")
    async def memoria_rescatar(id_: int):
        """Lo que una regla no dejo guardar y tu dices que si vale: entra como dicho por ti."""
        with estado.mem._lock:
            f = estado.mem.db.execute("SELECT texto FROM cuarentena WHERE id=?", (id_,)).fetchone()
            if f:
                estado.mem.db.execute("DELETE FROM cuarentena WHERE id=?", (id_,))
        if not f:
            raise HTTPException(404, "no existe")
        with estado.mem._lock:  # se guarda sin pasar otra vez por la regla que lo detuvo: lo decides tu
            estado.mem.db.execute(
                "INSERT INTO recuerdos (creado, usado, texto, tipo, origen, confianza) VALUES (?,?,?,?,?,?)",
                (time.time(), time.time(), f[0], "hecho", "usuario", "confirmado"))
        return {"ok": True}

    @r.post("/memoria/limpiar-grupos")
    async def memoria_limpiar_grupos():
        """Arregla ya lo que se guardo mal de los grupos (experiencias de otros como si fueran tuyas)."""
        return await estado.asistente.limpiar_experiencias_de_grupos()

    # ------------------------------------------------------------------ memoria
    @r.get("/memorias")
    async def memorias(q: str = "", limite: int = 100, desde: int = 0, tipo: str | None = None):
        if q:
            return {"memorias": await estado.mem.buscar(q, k=min(limite, 50))}
        return {"memorias": estado.mem.listar(limite, desde, tipo)}

    @r.post("/memorias")
    async def memorias_crear(datos: dict = Body(...)):
        id_ = await estado.mem.agregar(str(datos.get("texto", "")), origen="usuario",
                                       fijo=bool(datos.get("fijo")), ref="lo escribiste en Memoria")
        estado.asistente.despertar()
        return {"id": id_}

    @r.put("/memorias/{id_}")
    async def memorias_editar(id_: int, datos: dict = Body(...)):
        ok = True
        if "texto" in datos:
            ok = await estado.mem.editar(id_, str(datos["texto"]))
            estado.asistente.despertar()
        if "fijo" in datos:
            ok = estado.mem.fijar(id_, bool(datos["fijo"])) and ok
        if not ok:
            raise HTTPException(404, "no existe")
        return {"ok": True}

    @r.delete("/memorias/{id_}")
    async def memorias_borrar(id_: int):
        if not estado.mem.borrar(id_):
            raise HTTPException(404, "no existe")
        return {"ok": True}

    @r.get("/historial")
    async def historial(limite: int = 50, antes: float | None = None):
        return {"conversaciones": estado.mem.historial(min(limite, 200), antes)}

    @r.get("/fotos/{nombre}")
    async def foto(nombre: str):
        ruta = (estado.mem.fotos / nombre).resolve()
        if ruta.parent != estado.mem.fotos.resolve() or not ruta.is_file():
            raise HTTPException(404, "no existe")
        return FileResponse(ruta, media_type="image/webp")

    @r.get("/memoria/contradicciones")
    async def ver_contradicciones():
        from .. import contradicciones
        return {"abiertas": await asyncio.to_thread(contradicciones.abiertas, estado.mem)}

    @r.post("/memoria/contradicciones/buscar")
    async def buscar_contradicciones():
        from .. import contradicciones
        return await contradicciones.buscar(estado.mem, lambda p: estado.asistente._completar_nube(
            p, max_tokens=200, espera=60))

    @r.post("/memoria/contradicciones/{id_}")
    async def decidir_contradiccion(id_: int, datos: dict = Body(...)):
        """{"eleccion": "a" | "b" | "ambos"}: te quedas con uno (el otro se borra con su motivo) o los dos."""
        from .. import contradicciones
        e = str(datos.get("eleccion") or "")
        if e not in ("a", "b", "ambos"):
            raise HTTPException(400, "eleccion: a, b o ambos")
        r = await asyncio.to_thread(contradicciones.decidir, estado.mem, id_, e)
        await estado.avisar("memoria")
        return r

    @r.get("/memoria/estadisticas")
    async def memoria_estadisticas():
        e = estado.mem.estadisticas()
        e["ultimo_mantenimiento"] = estado.mem.meta("ultimo_mantenimiento")
        e["entidades_sueltas"] = len(await asyncio.to_thread(estado.mem.grafo.aisladas, 5000))
        return e

    @r.get("/memoria/bitacora")
    async def memoria_bitacora(desde: float = 0, limite: int = 300):
        """Lo que cambio en tu memoria desde 'desde' (creados, actualizados, borrados) con el detalle."""
        return await asyncio.to_thread(estado.mem.bitacora, desde, min(int(limite), 2000))

    @r.get("/memoria/grafo")
    async def memoria_grafo(maximo: int = 300):
        return await asyncio.to_thread(estado.mem.mapa_semantico, max(10, min(maximo, 500)))

    @r.get("/memoria/vectores")
    async def memoria_vectores(maximo: int = 400, q: str = ""):
        return await estado.mem.vectores(max(10, min(maximo, 800)), q)

    @r.get("/memoria/conocimiento")
    async def memoria_conocimiento(maximo: int = 150):
        return await asyncio.to_thread(estado.mem.grafo.mapa, max(10, min(maximo, 400)))

    @r.get("/memoria/entidad/{id_}")
    async def memoria_entidad(id_: int):
        d = estado.mem.grafo.detalle(id_)
        if d is None:
            raise HTTPException(404, "no existe")
        return d

    @r.post("/memoria/enlazar")
    async def memoria_enlazar():
        """Despierta el trabajo de fondo que enlaza recuerdos al grafo."""
        estado.asistente.despertar()
        return estado.mem.grafo.estadisticas()

    @r.get("/memoria/archivo")
    async def memoria_archivo(dia: str | None = None):
        if dia:
            return {"dia": dia, "conversaciones": estado.mem.archivo_dia(dia)}
        return {"dias": estado.mem.dias_archivados()}

    @r.get("/memoria/exportar")
    async def memoria_exportar(fotos: bool = True):
        """Exportar = copia de TODO el sistema cifrada (.halo): se abre con tu contrasena o tu huella."""
        from .. import copias
        try:
            r = await copias.hacer(estado, "exportar")
        except copias.ErrorCopia as e:
            raise HTTPException(409, str(e))
        ruta = Path(cfg.carpeta) / "respaldos" / "copias" / r["nombre"]
        return FileResponse(ruta, media_type="application/octet-stream", filename=r["nombre"])

    @r.post("/memoria/importar")
    async def memoria_importar(request: Request, modo: str = "combinar"):
        carpeta = cfg.carpeta / "exportados"
        carpeta.mkdir(exist_ok=True)
        ruta = carpeta / f"importando-{int(time.time())}.bin"
        try:
            with open(ruta, "wb") as f:
                async for trozo in request.stream():
                    f.write(trozo)
            if ruta.stat().st_size == 0:
                raise HTTPException(400, "archivo vacio")
            from .. import copias
            with open(ruta, "rb") as f:
                cifrada = f.read(len(copias.MAGIA)) == copias.MAGIA
            if cifrada:  # copia completa cifrada: se restaura todo (la contrasena llega en una cabecera, no en la URL)
                try:
                    import base64 as _b64
                    cod = request.headers.get("x-clave-boveda-b64") or ""  # en base64: una cabecera no lleva ñ
                    clave = _b64.b64decode(cod).decode("utf-8") if cod else None
                    rep = await copias.restaurar(estado, ruta, clave)
                except copias.ErrorCopia as e:
                    raise HTTPException(409, str(e))
                estado.asistente.despertar()
                return rep
            try:
                rep = await estado.mem.importar(ruta, modo)
                estado.asistente.despertar()
                return rep
            except ValueError as e:
                raise HTTPException(400, str(e))
        finally:
            ruta.unlink(missing_ok=True)

    # --- enlaces de un solo uso: el navegador del telefono baja o sube el archivo
    enlaces: dict[str, tuple[str, float]] = {}

    def _enlace_valido(codigo: str, accion: str) -> bool:
        ahora = time.time()
        for k in [k for k, (_, vence) in enlaces.items() if vence < ahora]:
            enlaces.pop(k, None)
        dato = enlaces.get(codigo)
        return bool(dato) and dato[0] == accion

    @r.post("/memoria/enlace")
    async def memoria_enlace(accion: str = "exportar"):
        if accion not in ("exportar", "importar"):
            raise HTTPException(400, "accion desconocida")
        codigo = secrets.token_urlsafe(24)
        enlaces[codigo] = (accion, time.time() + 600)
        return {"ruta": f"/memoria/x/{codigo}", "vence_en_s": 600}

    @r.get("/memoria/x/{codigo}")
    async def memoria_enlace_abrir(codigo: str):
        if _enlace_valido(codigo, "exportar"):
            enlaces.pop(codigo, None)
            return await memoria_exportar(True)
        if _enlace_valido(codigo, "importar"):
            return HTMLResponse(PAGINA_IMPORTAR.replace("{{codigo}}", codigo))
        return HTMLResponse("<meta name=viewport content='width=device-width'><p style='font-family:system-ui'>"
                            "Este enlace ya se uso o vencio. Pide otro desde la app.</p>", status_code=404)

    @r.post("/memoria/x/{codigo}")
    async def memoria_enlace_subir(codigo: str, request: Request, modo: str = "combinar"):
        if not _enlace_valido(codigo, "importar"):
            raise HTTPException(404, "enlace vencido")
        enlaces.pop(codigo, None)
        return await memoria_importar(request, modo)

    return r

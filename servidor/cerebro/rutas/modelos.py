"""Que modelos se usan, en que orden, con que clave y si estan sanos."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time

from fastapi import APIRouter, Body, HTTPException

from .. import agente, catalogo, costo_cero, cuentas, local_moe, proveedores, uso_modelos
from ..config import GRATIS
from ..tareas import lanzar

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    # ------------------------------------------------------------------ config
    @r.put("/config/proveedor/{nombre}")
    async def config_proveedor(nombre: str, datos: dict = Body(...)):
        provs = cfg["proveedores"]
        if nombre not in provs:
            raise HTTPException(404, "proveedor desconocido")
        if nombre in GRATIS:
            # perfil gratis: solo se usa si confirmaste la condicion de tu cuenta; cambiar la clave o la URL la
            # desconfirma (puede ser otra cuenta)
            if "confirmo_gratis" in datos and type(datos["confirmo_gratis"]) is not bool:
                raise HTTPException(400, "Confirmación inválida")
            if any(k in datos and datos[k] != provs[nombre].get(k) for k in ("api_key", "url")):
                provs[nombre]["confirmo_gratis"] = False
            if "confirmo_gratis" in datos:
                provs[nombre]["confirmo_gratis"] = datos["confirmo_gratis"]
            if "tope_tokens_dia" in datos and nombre == "openai_gratis":
                v = datos["tope_tokens_dia"]
                if type(v) is not int or not 10000 <= v <= 10000000:
                    raise HTTPException(400, "El tope debe ser un entero entre 10000 y 10000000")
                provs[nombre]["tope_tokens_dia"] = v
        if "generativelanguage.googleapis.com" in str(provs[nombre].get("url", "")) and nombre not in GRATIS:
            # Gemini: con facturacion activa en el proyecto de la clave, Google no entrena con lo que recibe y
            # puede recibir tus datos; sin confirmar, solo preguntas sin datos tuyos. Otra clave: hay que reconfirmar
            if "facturacion_confirmada" in datos and type(datos["facturacion_confirmada"]) is not bool:
                raise HTTPException(400, "Confirmación inválida")
            if "api_key" in datos and datos["api_key"] != provs[nombre].get("api_key"):
                provs[nombre]["facturacion_confirmada"] = False
            if "facturacion_confirmada" in datos:
                provs[nombre]["facturacion_confirmada"] = datos["facturacion_confirmada"]
        if nombre == "cloudflare_gratis" and "cuenta_id" in datos:
            cuenta = str(datos.pop("cuenta_id") or "").strip().lower()
            if not re.fullmatch(r"[0-9a-f]{32}", cuenta):
                raise HTTPException(400, "El ID de la cuenta de Cloudflare son 32 letras y números (está en el panel)")
            if cuenta != provs[nombre].get("cuenta_id") and "confirmo_gratis" not in datos:
                provs[nombre]["confirmo_gratis"] = False  # otra cuenta: hay que volver a confirmar el plan Free
            provs[nombre]["cuenta_id"] = cuenta
            provs[nombre]["url"] = f"https://api.cloudflare.com/client/v4/accounts/{cuenta}/ai/v1"
            datos["url"] = provs[nombre]["url"]  # para que se busquen sus modelos
        if nombre in catalogo.PERFILES and datos.get("modelo") and not catalogo.es_gratis(
                catalogo.PERFILES[nombre][0], catalogo._sin_prefijo(str(datos["modelo"]))):
            raise HTTPException(400, "Ese modelo no es gratis en este servicio: elige uno de $0")
        if "modelo_auto" in datos and type(datos["modelo_auto"]) is not bool:
            raise HTTPException(400, "modelo_auto debe ser verdadero o falso")
        recomendado = provs[nombre].get("modelo_recomendado") or ""
        if datos.get("modelo_auto") is True:
            datos.pop("modelo", None)  # automatico: manda el que eligio Halo
            provs[nombre]["modelo_auto"] = True
            if recomendado:
                provs[nombre]["modelo"] = recomendado
        elif "modelo" in datos and nombre in catalogo.PERFILES and str(datos["modelo"] or "") != (
                provs[nombre].get("modelo") or ""):
            provs[nombre]["modelo_auto"] = False  # lo elegiste tu: se respeta hasta que vuelvas a automatico
        elif datos.get("modelo_auto") is False:
            provs[nombre]["modelo_auto"] = False
        for k in ("api_key", "modelo", "activado", "url"):
            if k in datos:
                provs[nombre][k] = datos[k]
        # pediste usar Gemini: al poner su API key pasa a ser el modelo principal (si antes era uno local)
        m = cfg["modelo"]
        if (nombre == "gemini" and datos.get("api_key") and m.get("preferir_gemini", True)
                and "gemini" in cfg.proveedores_activos()
                and cfg["proveedores"].get(m.get("principal"), {}).get("tipo") == "ollama"):
            m["principal"] = "gemini"
        cfg.guardar()
        if ("api_key" in datos or "url" in datos or datos.get("modelo_auto") is True) and nombre in catalogo.PERFILES:
            # clave nueva o vuelve a automatico: se buscan sus modelos y se elige el mejor gratis (de fondo)
            hermanos = {n for n, q in provs.items() if n == nombre or q.get("clave_de") == nombre}
            lanzar(catalogo.actualizar(cfg, solo=hermanos))
        if "api_key" in datos or "url" in datos:
            # clave nueva: se averigua de que cuenta es (OpenAI y Mistral lo dicen; Google y Groq no)
            try:
                await asyncio.wait_for(cuentas.identificar_todos(cfg), 12)
            except Exception as e:
                log.warning("[cuentas] no pude revisar la cuenta de %s: %s", nombre, e)
        if provs[nombre]["tipo"] == "claude_code" and nombre in cfg.proveedores_activos():
            lanzar(proveedores.precalentar(provs[nombre]))
        return cfg.publico()

    @r.put("/config/principal")
    async def config_principal(datos: dict = Body(...)):
        if datos.get("nombre") != "auto" and datos.get("nombre") not in cfg.proveedores_activos():
            raise HTTPException(400, "ese proveedor no esta listo")
        cfg["modelo"]["principal"] = datos["nombre"]
        cfg.guardar()
        return cfg.publico()

    @r.post("/config/cuentas/identificar")
    async def identificar_cuentas():
        """Vuelve a averiguar de que cuenta es cada clave y cada sesion de Claude Pro."""
        await asyncio.wait_for(cuentas.identificar_todos(cfg), 60)
        return cfg.publico()

    def modelo_con_uso(nombre):
        p = estado.cfg["proveedores"].get(nombre)
        if not p or p.get("tipo") != "openai" or not p.get("modelo") or not uso_modelos.nube(p.get("url")):
            raise HTTPException(404, "Modelo de nube desconocido")
        return p

    @r.get("/uso-modelos")
    async def ver_uso_modelos():
        """Intentos de chat de Halo por modelo de nube hoy (dia UTC) y el limite local opcional. No es la factura."""
        filas = []
        activos = estado.cfg.proveedores_activos()
        for nombre, p in estado.cfg["proveedores"].items():
            if p.get("tipo") != "openai" or not uso_modelos.nube(p.get("url")):
                continue
            filas.append({"id": nombre, "nombre": p.get("nombre", nombre), "modelo": p.get("modelo") or "",
                          "listo": nombre in activos, "gratis": nombre in GRATIS,
                          "correo_cuenta": cuentas.nombre_cuenta(p),
                          "cuenta_detalle": (p.get("cuenta_detectada") or {}).get("detalle") or "",
                          "tope_tokens_dia": p.get("tope_tokens_dia"),
                          **uso_modelos.estado(p["url"], p.get("modelo") or "")})
        # el interruptor de Ajustes enciende o apaga el agente (investiga en tus cuentas antes de responder)
        ref = cfg["modelo"].get("precio_referencia") or {}
        est = uso_modelos.estimado(float(ref.get("entrada", 1.5)), float(ref.get("salida", 7.5)))
        claude = 0
        with contextlib.suppress(Exception):  # cuantas preguntas resolvio tu Claude Pro en 30 dias (precio fijo)
            usos = json.loads((cfg.carpeta / "cuota_claude.json").read_text(encoding="utf-8")).get("usos", [])
            claude = sum(1 for u in usos if time.time() - float(u) < 30 * 86400)
        return {"modelos": filas, "dia": "UTC", "planificar_consultas": bool(cfg["modelo"].get("agente", True)),
                "agente_partes": {x: bool(cfg["modelo"].get(f"agente_{x}", True)) for x in agente.PARTES},
                "estimado": {**est, "referencia": ref.get("nombre", ""), "fuente": ref.get("fuente", ""),
                             "claude_pro_usos_30d": claude}}

    @r.put("/funciones/planificar-consultas")
    async def configurar_planificacion(datos: dict = Body(...)):
        valor = datos.get("activo")
        if type(valor) is not bool:
            raise HTTPException(400, "Se requiere un valor booleano")
        cfg["modelo"]["agente"] = valor
        cfg.guardar()
        return {"activo": valor}

    @r.put("/funciones/agente/{parte}")
    async def configurar_agente(parte: str, datos: dict):
        """Apaga o enciende una mejora del agente sin quitar el resto (para volver atras sin reinstalar)."""
        if parte not in agente.PARTES:
            raise HTTPException(404, "Esa parte no existe")
        if type(datos.get("activo")) is not bool:
            raise HTTPException(400, "Se requiere un valor booleano")
        cfg["modelo"][f"agente_{parte}"] = datos["activo"]
        cfg.guardar()
        return {"parte": parte, "activo": datos["activo"]}

    @r.get("/costo-cero")
    async def ver_costo_cero():
        """«Solo costo cero»: si esta encendido y que modelos pueden salir, cuales esperan tu revision y cuales no."""
        return costo_cero.estado(cfg)

    @r.put("/costo-cero")
    async def encender_costo_cero(datos: dict):
        if type(datos.get("activo")) is not bool:
            raise HTTPException(400, "Se requiere un valor booleano")
        try:
            costo_cero.encender(cfg, datos["activo"])
        except OSError as e:
            raise HTTPException(500, "No se pudo guardar") from e
        return costo_cero.estado(cfg)

    @r.put("/costo-cero/{nombre}")
    async def confirmar_costo_cero(nombre: str, datos: dict):
        """Tu revision de que esa cuenta no cobra (vale 30 dias), o quitarla."""
        if type(datos.get("confirmo")) is not bool:
            raise HTTPException(400, "Se requiere un valor booleano")
        try:
            if not costo_cero.confirmar(cfg, nombre, datos["confirmo"]):
                raise HTTPException(404, "Ese modelo no existe o no tiene clave")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except OSError as e:
            raise HTTPException(500, "No se pudo guardar") from e
        return costo_cero.estado(cfg)

    @r.put("/uso-modelos/{nombre}")
    async def cambiar_uso_modelos(nombre: str, datos: dict = Body(...)):
        p = modelo_con_uso(nombre)
        try:
            uso_modelos.limite(p["url"], p["modelo"], datos.get("limite_local"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except OSError as e:
            raise HTTPException(500, "No se pudo guardar el límite local") from e
        return uso_modelos.estado(p["url"], p["modelo"])

    @r.get("/modelos/orden")
    async def modelos_orden():
        """Orden en que se usan los modelos: si uno se agota o no contesta, pasa solo al siguiente."""
        a = estado.asistente
        activos = cfg.proveedores_activos()
        def nombres(tipo):
            return [{"id": n, "nombre": activos[n].get("nombre", n), "modelo": activos[n].get("modelo") or "",
                     "en_pausa": proveedores.en_pausa(n)} for n in a._orden_con_cuota(tipo, "telefono") if n in activos]
        # con _activos_sin_pausa los pausados no salen: se agregan para mostrar el orden completo
        general = nombres("normal")
        vistos = {x["id"] for x in general}
        from ..selector import alternativas
        for n in alternativas("normal", activos, "telefono", cfg["modelo"].get("local_preferido", "local")):
            if n not in vistos:
                general.append({"id": n, "nombre": activos[n].get("nombre", n), "modelo": activos[n].get("modelo") or "",
                                "en_pausa": proveedores.en_pausa(n)})
        from .. import ranking
        _, detalle = await ranking.ordenar("inteligencia", activos, a.cuota)
        for x in general:
            x |= detalle.get(x["id"], {})
        return {"general": general, "tus_datos": nombres("personal"),
                "manual": bool(cfg["modelo"].get("orden_usuario")),
                "criterio": cfg["modelo"].get("orden_criterio") or ("manual" if cfg["modelo"].get("orden_usuario") else "auto"),
                "nota": "Si uno se agota o no contesta, Halo pasa solo al siguiente."}

    @r.put("/modelos/orden")
    async def modelos_cambiar_orden(datos: dict = Body(...)):
        """El orden de uso: a mano (lista de ids), por credito gratis que queda hoy, por inteligencia, o el
        automatico de Halo."""
        from .. import ranking
        criterio = str(datos.get("criterio") or "")
        activos = cfg.proveedores_activos()
        m = cfg["modelo"]
        if criterio == "auto":
            m.pop("orden_usuario", None)
            m.pop("orden_criterio", None)
        elif criterio in ("credito", "inteligencia"):
            orden, _ = await ranking.ordenar(criterio, activos, estado.asistente.cuota)
            m["orden_usuario"], m["orden_criterio"] = orden, criterio
        elif isinstance(datos.get("orden"), list):
            orden = [str(x) for x in datos["orden"] if str(x) in cfg["proveedores"]]
            if not orden:
                raise HTTPException(400, "El orden esta vacio")
            m["orden_usuario"], m["orden_criterio"] = list(dict.fromkeys(orden)), "manual"
        else:
            raise HTTPException(400, "Manda criterio (auto, credito, inteligencia) u orden (lista de modelos)")
        cfg.guardar()
        return await modelos_orden()

    @r.post("/modelos/actualizar")
    async def modelos_actualizar():
        """Busca ya los modelos nuevos de cada servicio y vuelve a elegir el mejor gratis (prueba real)."""
        r = await asyncio.wait_for(catalogo.actualizar(cfg, forzar=True), 170)
        return {"resumen": r, **cfg.publico()}

    @r.get("/modelos/{nombre}")
    async def modelos(nombre: str):
        p = cfg["proveedores"].get(nombre)
        if not p:
            raise HTTPException(404, "proveedor desconocido")
        info = catalogo.vista(cfg, nombre) if nombre in catalogo.PERFILES else {}
        try:
            lista = await proveedores.modelos({**p, "api_key": p.get("api_key") or cfg["proveedores"].get(
                p.get("clave_de") or "", {}).get("api_key", "")})
        except Exception as e:
            if not info.get("detectados"):
                raise HTTPException(502, f"no pude listar modelos: {e}")
            lista = info["detectados"]
        if nombre in catalogo.PERFILES:  # en los perfiles gratis solo se ofrecen los modelos de $0
            lista = [m for m in lista if catalogo.es_gratis(catalogo.PERFILES[nombre][0], catalogo._sin_prefijo(m))]
        return {"modelos": lista, **info}

    @r.post("/local/moe/probar")
    async def moe_probar(solo_comparar: bool = False, variantes: str = ""):
        """Prueba el modelo local nuevo AL LADO del actual: instala, ajusta a esta PC, compara y deja todo
        como estaba. Se sigue con GET /local/moe."""
        return {"empezo": local_moe.empezar(estado.asistente, solo_comparar,
                                                  [v for v in variantes.split(",") if v.strip()] or None), **local_moe.estado}

    @r.post("/local/moe/activar")
    async def moe_activar(modelo: str = "gemma4"):
        """Pone en uso el modelo grande ya probado (con el 9B de respaldo) y borra lo que no se usa."""
        return await local_moe.activar(estado.asistente, modelo)

    @r.get("/local/moe")
    async def moe_estado():
        return {**local_moe.estado, "corriendo": local_moe.corriendo(), "disponible": local_moe.disponible(),
                "vram": await local_moe.vram(),
                "ram": local_moe.ram(), "disco": local_moe.disco()}

    @r.get("/salud/modelos")
    async def modelos_salud():
        """La ultima revision: que modelos de la nube funcionan y cuales estan en pausa (y por que)."""
        from .. import salud_modelos, tope_fondo
        return {**salud_modelos.leer(cfg.carpeta), "tope_fondo": {
            **tope_fondo.estado(cfg.carpeta), "tope": int(cfg["modelo"].get("tope_fondo_dia", tope_fondo.TOPE))}}

    @r.post("/salud/modelos/revisar")
    async def modelos_salud_revisar():
        from .. import salud_modelos
        return await salud_modelos.revisar(cfg, estado.proactivo.avisar)

    @r.post("/probar/{nombre}")
    async def probar(nombre: str):
        """Prueba un modelo con una pregunta corta y mide el tiempo."""
        p = cfg.proveedores_activos().get(nombre)
        if not p:
            raise HTTPException(400, "ese modelo no esta listo (falta API key, modelo o instalacion)")
        t0 = time.perf_counter()
        primero, partes = None, []
        try:
            async for t in proveedores.responder(
                    p, [{"role": "system", "content": "Responde en espanol en una sola frase corta."},
                        {"role": "user", "content": "¿Cual es la capital de Australia?"}], None, 60, 0.2):
                if primero is None:
                    primero = time.perf_counter() - t0
                partes.append(t)
        except Exception as e:
            return {"ok": False, "error": str(e)[:300], "segundos": round(time.perf_counter() - t0, 2)}
        return {"ok": True, "respuesta": "".join(partes).strip(), "primera_palabra_s": round(primero or 0, 2),
                "segundos": round(time.perf_counter() - t0, 2)}

    return r

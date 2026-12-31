"""Entrenar el oido con la voz del usuario."""
from __future__ import annotations

import asyncio
import base64
import contextlib

from fastapi import APIRouter, Body, HTTPException

from .. import entrenar_voz
from ..tareas import lanzar


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    def _guion_nuevo():
        from ..boveda import detectar
        ev = entrenar_voz
        voc = []
        with contextlib.suppress(Exception):
            voc = estado.mem.grafo.vocabulario_voz(60)
        terminos = list(getattr(estado.whisper, "TERMINOS", []) or [])
        return ev.armar_guion(estado.mem, detectar=detectar, terminos=terminos, vocabulario=voc)

    @r.get("/voz/entreno")
    async def voz_entreno():
        return entrenar_voz.estado(cfg.carpeta, cfg["voz"])

    @r.post("/voz/entreno/empezar")
    async def voz_entreno_empezar(datos: dict = Body(default={})):
        """Activa el entrenamiento (desde ahora se guardan tus frases de llamadas) y arma el guion si falta."""
        ev = entrenar_voz
        ev.activar(cfg.carpeta, True)
        if not ev.guion(cfg.carpeta) or (datos or {}).get("rehacer_guion"):
            ev.poner_guion(cfg.carpeta, await asyncio.to_thread(_guion_nuevo))
        return ev.estado(cfg.carpeta, cfg["voz"])

    @r.post("/voz/entreno/pausar")
    async def voz_entreno_pausar():
        """Deja de guardar frases de tus llamadas (lo ya grabado se queda)."""
        entrenar_voz.activar(cfg.carpeta, False)
        return entrenar_voz.estado(cfg.carpeta, cfg["voz"])

    @r.post("/voz/entreno/grabar")
    async def voz_entreno_grabar(datos: dict = Body(...)):
        """Guarda tu lectura de una frase del guion (PCM 16 bits, 16 kHz, en base64) y dice lo que entiende hoy
        Whisper, para que veas la diferencia."""
        ev = entrenar_voz
        try:
            pcm = base64.b64decode(str(datos.get("audio") or ""))
        except Exception:
            raise HTTPException(400, "audio inválido") from None
        try:
            id_ = ev.grabar(cfg.carpeta, str(datos.get("id") or ""), pcm)
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from None
        oido = ""
        if estado.whisper:
            with contextlib.suppress(Exception):
                oido = await estado.whisper.transcribir(pcm, guardar=False)
            with contextlib.suppress(Exception):
                ev.actualizar_revision(cfg.carpeta, id_, oido)  # si era una de las que salian mal
        return {"ok": True, "id": id_, "oido": oido, "estado": ev.estado(cfg.carpeta, cfg["voz"])}

    @r.get("/voz/entreno/malas")
    async def voz_entreno_malas():
        """Solo tus grabaciones que el Whisper en uso todavia entiende mal, para arreglarlas."""
        ev = entrenar_voz
        return {"frases": ev.malas(cfg.carpeta), "revisado": ev._revision(cfg.carpeta).get("cuando", 0)}

    @r.post("/voz/entreno/revisar")
    async def voz_entreno_revisar():
        """Vuelve a pasar todas tus grabaciones por el Whisper en uso (1 a 2 minutos)."""
        return await entrenar_voz.revisar(estado)

    @r.post("/voz/entreno/refuerzo")
    async def voz_entreno_refuerzo():
        """Frases nuevas para practicar las palabras que Whisper sigue entendiendo mal (van primero en el guion)."""
        return await entrenar_voz.refuerzo(estado)

    @r.post("/voz/entreno/bien")
    async def voz_entreno_bien(datos: dict = Body(...)):
        """Esa frase esta bien (Whisper la escribe distinto pero dice lo mismo)."""
        entrenar_voz.marcar_bien(cfg.carpeta, str(datos.get("id") or ""))
        return {"frases": entrenar_voz.malas(cfg.carpeta)}

    @r.post("/voz/entreno/texto")
    async def voz_entreno_texto(datos: dict = Body(...)):
        """Leiste otra cosa: el texto de esa grabacion pasa a ser lo que de verdad dijiste."""
        try:
            f = entrenar_voz.cambiar_texto(cfg.carpeta, str(datos.get("id") or ""), str(datos.get("texto") or ""))
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from None
        return {"frase": f, "frases": entrenar_voz.malas(cfg.carpeta)}

    @r.post("/voz/entreno/saltar")
    async def voz_entreno_saltar(datos: dict = Body(...)):
        entrenar_voz.saltar(cfg.carpeta, str(datos.get("id") or ""))
        return entrenar_voz.estado(cfg.carpeta, cfg["voz"])

    @r.post("/voz/entreno/repetir")
    async def voz_entreno_repetir(datos: dict = Body(...)):
        """Borra tu grabacion de esa frase para leerla otra vez."""
        entrenar_voz.repetir(cfg.carpeta, str(datos.get("id") or ""))
        return entrenar_voz.estado(cfg.carpeta, cfg["voz"])

    @r.get("/voz/entreno/llamadas")
    async def voz_entreno_llamadas(solo_dudosas: bool = False):
        """Frases de tus llamadas; con solo_dudosas, solo las que Whisper no estuvo seguro de entender."""
        return {"frases": entrenar_voz.lista_llamadas(cfg.carpeta, 100 if solo_dudosas else 60, solo_dudosas)}

    @r.post("/voz/entreno/corregir")
    async def voz_entreno_corregir(datos: dict = Body(...)):
        try:
            return entrenar_voz.corregir(cfg.carpeta, str(datos.get("archivo") or ""), str(datos.get("texto") or ""),
                                  bool(datos.get("descartar")), bool(datos.get("bien")))
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from None

    @r.get("/voz/entreno/audio")
    async def voz_entreno_audio(tipo: str = "guion", nombre: str = ""):
        """Tu grabacion (para escucharla en la app y la web)."""
        p = entrenar_voz.audio(cfg.carpeta, tipo, nombre)
        if not p:
            raise HTTPException(404, "no existe")
        return {"wav": base64.b64encode(p.read_bytes()).decode()}

    @r.post("/voz/entreno/entrenar")
    async def voz_entreno_entrenar(datos: dict = Body(default={})):
        """Pide entrenar esta noche (2 a 5 am). Con ahora=true empieza ya (aparta el modelo grande un rato)."""
        ev = entrenar_voz
        if (datos or {}).get("ahora"):
            if ev.ESTADO["entrenando"]:
                return {"ok": False, "detalle": "ya está entrenando"}
            entreno, prueba = ev.datos(cfg.carpeta)
            if len(entreno) + len(prueba) < ev.MINIMO:
                return {"ok": False, "detalle": f"faltan grabaciones ({len(entreno) + len(prueba)} de {ev.MINIMO})"}
            lanzar(ev.entrenar(estado))
            return {"ok": True, "detalle": "empezó"}
        ev.pedir(cfg.carpeta, not (datos or {}).get("cancelar"))
        return ev.estado(cfg.carpeta, cfg["voz"])

    @r.post("/voz/entreno/volver")
    async def voz_entreno_volver():
        """Vuelve al Whisper original (sin tu entrenamiento)."""
        return await entrenar_voz.volver_original(estado)

    return r

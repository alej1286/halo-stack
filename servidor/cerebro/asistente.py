"""Arma el contexto (recuerdos + conversacion reciente), llama al modelo en
streaming y aprende de la conversacion en segundo plano."""
from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from datetime import datetime
from typing import AsyncIterator

from . import proveedores
from .memoria import Memoria

DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]

ESTILO = {
    "halo": "La respuesta se lee en la pantalla redonda de unos lentes: 1 a 3 frases cortas, sin listas ni markdown.",
    "voz": "La respuesta se va a leer en voz alta: 1 o 2 frases naturales, sin listas ni markdown.",
    "telefono": ("Responde en 1 o 2 frases cortas y directas, sin markdown ni negritas, "
                 "salvo que el usuario pida detalle, pasos o una lista."),
}

PROMPT_APRENDER = """Del siguiente intercambio, extrae SOLO hechos duraderos que el usuario dijo
sobre si mismo, su familia, su trabajo, sus planes o sus preferencias, que sirvan dentro de
un mes en otra conversacion. Nada de lo que dijo el asistente ni cosas pasajeras.
Ya se sabe (no repetir):
{conocidos}

Usuario: {pregunta}
Asistente: {respuesta}

Responde SOLO una lista JSON de frases cortas en tercera persona ("El usuario ...") o [].
"""

# palabras que indican que el usuario hablo de si mismo (filtro barato antes de gastar GPU)
PERSONAL = re.compile(
    r"\b(mi|mis|me|yo|mio|mia|tengo|soy|estoy|trabajo|vivo|prefiero|me gusta|odio|esposa|esposo|"
    r"hijo|hija|mama|papa|jefe|cumpleanos|siempre|nunca|quiero|voy a|planeo)\b", re.I)

RE_RECUERDA = re.compile(r"^\s*(?:por favor\s*,?\s*)?(?:recuerda|apunta|anota|guarda|memoriza)(?:\s+que)?\s*[:,]?\s+(.+)$", re.I)
RE_OLVIDA = re.compile(r"^\s*(?:por favor\s*,?\s*)?(?:olvida|borra|elimina)(?:\s+(?:lo de|que|el recuerdo de|eso de))?\s*[:,]?\s+(.+)$", re.I)


def plano(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


class Asistente:
    def __init__(self, cfg, memoria: Memoria):
        self.cfg = cfg
        self.mem = memoria
        self._tareas: set[asyncio.Task] = set()
        self._pendientes: list[tuple[str, str]] = []
        self._ultima = 0.0
        self._aprendiendo: asyncio.Task | None = None
        self._vigilante: asyncio.Task | None = None

    def proveedor(self, nombre: str | None) -> tuple[str, dict]:
        activos = self.cfg.proveedores_activos()
        nombre = nombre or self.cfg["modelo"]["principal"]
        if nombre not in activos:
            if not activos:
                raise proveedores.ErrorProveedor("No hay ningun modelo configurado.")
            nombre = self.cfg["modelo"]["principal"] if self.cfg["modelo"]["principal"] in activos else next(iter(activos))
        return nombre, activos[nombre]

    async def responder(self, pregunta: str, foto: bytes | None = None, origen: str = "telefono",
                        proveedor: str | None = None) -> AsyncIterator[dict]:
        """Genera eventos: {"t":"delta","texto"} ... {"t":"fin","texto","proveedor","ms"}"""
        t0 = time.perf_counter()
        self._ultima = time.monotonic()
        if self._aprendiendo and not self._aprendiendo.done():
            self._aprendiendo.cancel()  # tu pregunta tiene prioridad sobre aprender
        pregunta = unicodedata.normalize("NFC", pregunta.strip())
        ruta_foto = await asyncio.to_thread(self.mem.guardar_foto, foto) if foto else None

        comando = await self._comando(pregunta)
        if comando is not None:
            self.mem.guardar_intercambio(pregunta, comando, origen, "memoria", ruta_foto, 0)
            yield {"t": "delta", "texto": comando}
            yield {"t": "fin", "texto": comando, "proveedor": "memoria", "ms": 0}
            return

        nombre, p = self.proveedor(proveedor)
        mensajes = await self._contexto(pregunta, origen)
        ms_contexto = int((time.perf_counter() - t0) * 1000)
        partes: list[str] = []
        primer = None
        m = self.cfg["modelo"]
        async for trozo in proveedores.responder(p, mensajes, foto, int(m["max_tokens"]), float(m["temperatura"])):
            if primer is None:
                primer = int((time.perf_counter() - t0) * 1000)
            partes.append(trozo)
            yield {"t": "delta", "texto": trozo}
        respuesta = "".join(partes).strip() or "No tengo respuesta para eso."
        ms = int((time.perf_counter() - t0) * 1000)
        self.mem.guardar_intercambio(pregunta, respuesta, origen, nombre, ruta_foto, ms)
        yield {"t": "fin", "texto": respuesta, "proveedor": nombre, "ms": ms, "ms_primer": primer,
               "ms_contexto": ms_contexto, "ms_busqueda": getattr(self, "ms_busqueda", 0)}

        self._ultima = time.monotonic()
        if self.cfg["memoria"].get("aprender", True) and PERSONAL.search(plano(pregunta)):
            self._pendientes.append((pregunta, respuesta))
            self.despertar()

    async def _comando(self, pregunta: str) -> str | None:
        p = plano(pregunta)
        m = RE_RECUERDA.match(p)
        if m:
            texto = pregunta[m.start(1):].strip().rstrip(".")
            await self.mem.agregar(texto[:1].upper() + texto[1:], origen="usuario")
            self.despertar()
            return f"Anotado: {texto}."
        m = RE_OLVIDA.match(p)
        if m:
            borrados = await self.mem.olvidar(pregunta[m.start(1):])
            return ("Olvidado: " + "; ".join(borrados)) if borrados else "No encontre nada parecido en tu memoria."
        return None

    async def _contexto(self, pregunta: str, origen: str) -> list[dict]:
        """El mensaje de sistema y la conversacion previa no cambian entre preguntas,
        asi el modelo reutiliza su cache (KV) y solo procesa lo nuevo. La fecha y los
        recuerdos van en el ultimo mensaje."""
        ahora = datetime.now()
        cm = self.cfg["memoria"]
        sistema = f"{self.cfg['modelo']['instrucciones']}\n{ESTILO.get(origen, ESTILO['telefono'])}"
        t = time.perf_counter()
        recuerdos, hechos = await self.mem.buscar_hibrido(pregunta, k=int(cm.get("recuerdos_por_pregunta", 6)))
        self.ms_busqueda = int((time.perf_counter() - t) * 1000)
        contexto = f"Ahora: {DIAS[ahora.weekday()]} {ahora:%d/%m/%Y %H:%M}."
        if recuerdos:
            contexto += "\nLo que sabes del usuario:\n" + "\n".join(
                f"- {r['texto']}" + (f" ({datetime.fromtimestamp(r['creado']):%d/%m/%Y})" if r["tipo"] == "diario" else "")
                for r in recuerdos)
        if hechos:  # del grafo: relaciones exactas (Tu = el usuario)
            contexto += "\nRelaciones que conoces (Tu = el usuario):\n" + "\n".join(f"- {h}" for h in hechos[:10])
        mensajes = [{"role": "system", "content": sistema}]
        for c in self.mem.recientes(float(cm.get("minutos_de_contexto", 45))):
            mensajes += [{"role": "user", "content": c["pregunta"]}, {"role": "assistant", "content": c["respuesta"]}]
        mensajes.append({"role": "user", "content": f"[contexto]\n{contexto}\n[/contexto]\n\n{pregunta}"})
        return mensajes

    async def completar(self, prompt: str, max_tokens: int = 400) -> str:
        """Llamada simple (sin streaming hacia afuera) al modelo principal local."""
        locales = {k: v for k, v in self.cfg.proveedores_activos().items() if v["tipo"] == "ollama"}
        p = locales.get(self.cfg["modelo"]["principal"]) or next(iter(locales.values()), None)
        if p is None:
            _, p = self.proveedor(None)
        partes = [t async for t in proveedores.responder(p, [{"role": "user", "content": prompt}], None,
                                                           max_tokens, 0.1)]
        return "".join(partes)

    def despertar(self):
        """Hay trabajo de fondo (aprender o enlazar recuerdos al grafo): se hace en calma."""
        if not self._vigilante or self._vigilante.done():
            self._vigilante = asyncio.create_task(self._aprender_en_calma())

    async def _aprender_en_calma(self):
        """Cuando llevas 20 s sin preguntar nada: aprende de las conversaciones y enlaza
        recuerdos nuevos al grafo (entidades y relaciones). Una pregunta lo interrumpe."""
        fallos = 0
        while True:
            espera = 20 - (time.monotonic() - self._ultima)
            if espera > 0:
                await asyncio.sleep(espera)
                continue
            es_aprender = bool(self._pendientes)
            if es_aprender:
                pregunta, respuesta = self._pendientes[0]
                trabajo = self._aprender(pregunta, respuesta)
            else:
                pend = await asyncio.to_thread(self.mem.grafo.pendientes, 1)
                if not pend or fallos >= 3:
                    return
                trabajo = self._enlazar(*pend[0])
            self._aprendiendo = asyncio.create_task(trabajo)
            try:
                ok = await self._aprendiendo
                if es_aprender and self._pendientes:
                    self._pendientes.pop(0)
                fallos = 0 if ok is not False else fallos + 1
            except asyncio.CancelledError:
                if self._vigilante and self._vigilante.cancelling():
                    raise
                # llego una pregunta: se reintenta despues

    async def _enlazar(self, recuerdo: int, texto: str):
        try:
            await self.mem.grafo.enlazar(recuerdo, texto, self.completar)
            return True
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[grafo] no pude enlazar el recuerdo {recuerdo}: {e}")
            return False

    async def _aprender(self, pregunta: str, respuesta: str):
        try:
            conocidos = await self.mem.buscar(pregunta, k=8)
            salida = await self.completar(PROMPT_APRENDER.format(
                conocidos="\n".join(f"- {r['texto']}" for r in conocidos) or "(nada)",
                pregunta=pregunta, respuesta=respuesta[:800]), max_tokens=250)
            for hecho in leer_lista(salida)[:5]:
                await self.mem.agregar(hecho, origen="auto")
            return True
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[memoria] no pude aprender: {e}")

    async def terminar(self):
        if self._vigilante and not self._vigilante.done():
            self._vigilante.cancel()


def leer_lista(texto: str) -> list[str]:
    a, b = texto.find("["), texto.rfind("]")
    if a == -1 or b <= a:
        return []
    try:
        datos = json.loads(texto[a:b + 1])
    except json.JSONDecodeError:
        return []
    return [str(x).strip() for x in datos if isinstance(x, str) and str(x).strip()]

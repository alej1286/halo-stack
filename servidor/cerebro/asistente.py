"""El asistente: arma el contexto (recuerdos + conversacion reciente), llama al modelo en streaming y aprende de la
conversacion. Cada tarea esta en su modulo de charla/."""
from __future__ import annotations

import asyncio
import contextlib

from . import costo_cero, proveedores
from .charla.aprender import Aprender
from .charla.auditar import Auditar
from .charla.biblioteca import Biblioteca
from .charla.contexto import ArmarContexto
from .charla.investigar import Investigar
from .charla.modelos import Modelos
from .charla.ordenar import Ordenar
from .charla.respaldo import Respaldo
from .charla.turno import Responder
from .cuota import Cuota
from .memoria import Memoria
from .por_pregunta import PorPregunta

__all__ = ["Asistente"]


class Asistente(Responder, ArmarContexto, Modelos, Respaldo, Biblioteca, Ordenar, Investigar, Aprender, Auditar):
    _agente_hizo = PorPregunta()
    _alternativas = PorPregunta()
    _fijado = PorPregunta()  # el modelo lo eligio el usuario a mano: va primero aunque otro rinda mas
    _camara = PorPregunta()
    _con_lentes = PorPregunta()
    _doc = PorPregunta()
    _etapas = PorPregunta()
    _memoria_basta = PorPregunta()
    _nota_oro = PorPregunta()
    _origen = PorPregunta()
    _papel = PorPregunta()
    _previos = PorPregunta()
    _saber_general = PorPregunta()
    _t_inicio = PorPregunta()
    _tipo_actual = PorPregunta()
    _ultimo_contexto = PorPregunta()
    _usadas = PorPregunta()
    _vec_pregunta = PorPregunta()
    _web_actual = PorPregunta()
    _web_leida = PorPregunta()
    ms_busqueda = PorPregunta()

    def __init__(self, cfg, memoria: Memoria, herramientas=None):
        self.cfg = cfg
        self.mem = memoria
        self.herramientas = herramientas
        self.boveda = None  # lo pone el servidor (datos confidenciales cifrados)
        self.lecciones = None  # lo pone el servidor (reglas aprendidas de sus quejas)
        self._tareas: set[asyncio.Task] = set()
        self._pendientes: list[tuple[str, str]] = []
        self._ultima = 0.0
        self._aprendiendo: asyncio.Task | None = None
        self._vigilante: asyncio.Task | None = None
        self.cuota = Cuota(cfg)  # cuanto de tu Claude Pro usa Halo (te deja reserva)
        costo_cero.configurar(cfg, self.cuota)

        def al_plan(info, cuenta="claude-pro"):  # el % real de tu plan, en cada respuesta
            self.cuota.anotar_plan(info, cuenta)
            costo_cero.ver_plan(info, cuenta)
        proveedores.AL_LIMITE_DEL_PLAN = al_plan
        with contextlib.suppress(Exception):
            proveedores.cargar_fallos(self.mem.carpeta / "fallos_modelos.json")

    async def terminar(self):
        if self._vigilante and not self._vigilante.done():
            self._vigilante.cancel()

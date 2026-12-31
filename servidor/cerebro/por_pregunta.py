"""Lo que vale solo para UNA pregunta. Mientras contesta, Halo tambien puede estar investigando, tomando un examen o contestando
a otro aparato: con atributos sueltos, una pregunta leia lo de la otra (su documento, sus datos o lo que busco en internet)."""
from __future__ import annotations

import contextvars

_AHORA: contextvars.ContextVar[dict | None] = contextvars.ContextVar("halo_pregunta", default=None)


def empezar():
    """Desde aqui, y en las tareas que nazcan de aqui, los atributos PorPregunta son propios."""
    _AHORA.set({})


class PorPregunta:
    """Atributo propio de cada pregunta. Fuera de una pregunta (diagnosticos) se ve el ultimo valor."""

    def __set_name__(self, dueno, nombre):
        self.nombre = nombre

    def __get__(self, obj, tipo=None):
        if obj is None:
            return self
        d, k = _AHORA.get(), (id(obj), self.nombre)
        if d is not None and k in d:
            return d[k]
        try:
            return obj.__dict__[self.nombre]
        except KeyError:
            raise AttributeError(self.nombre) from None

    def __set__(self, obj, valor):
        obj.__dict__[self.nombre] = valor
        if (d := _AHORA.get()) is not None:
            d[(id(obj), self.nombre)] = valor

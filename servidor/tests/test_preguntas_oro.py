"""Preguntas de oro: como se clasifica y por donde va cada pregunta, sin llamar a ningun modelo.

Cada error de clasificacion o de ruta que ya paso una vez queda aqui como caso, ANTES de arreglarlo, para que no
vuelva (antes un arreglo rompia otra pregunta y se daban vueltas en circulo). Nombres ficticios: los datos reales
de la persona nunca van al repo.
"""
import pytest

from cerebro import selector
from cerebro.charla.patrones import TUYO, hora_o_fecha, plano, saludo_corto
from cerebro.herramientas import PREGUNTA_POR_ALGUIEN

# pregunta, tipo esperado, habla de el (TUYO), atajo esperado: "saludo" | "hora" | None
CASOS = [
    ("hola", "charla", False, "saludo"),
    ("¿me oyes?", None, True, "saludo"),  # lo contesta el atajo antes de mirar si habla de el
    ("¿Qué hora es?", "corto", False, "hora"),
    ("¿Cuánto es el 15% de 80?", "corto", False, None),
    # cultura general: corto (la ruta general la decide la memoria), nunca su correo ni "sobre ti"
    ("¿Quién escribió Cien años de soledad?", "corto", False, None),  # "escribió" iba a su correo (27/12)
    ("¿Cuál es la capital de Australia?", "corto", False, None),  # "capital" se tomaba como dato suyo (26/12)
    ("¿Cuál es el río más largo de Sudamérica?", "corto", False, None),
    ("¿Quién pintó la Mona Lisa?", "corto", False, None),
    # su vida
    ("¿Dónde trabajo?", "corto", True, None),  # perdia su memoria por la palabra "dónde" (27/12)
    ("¿Cuánto tengo en el banco?", "google", True, None),
    ("¿Me alcanza el dinero para los pagos de esta semana?", "google", True, None),
    ("¿Qué tengo mañana en el calendario?", "google", True, None),
    ("¿Ramiro me escribió?", "google", True, None),
    ("¿Ya mandó Marta el papel?", "google", False, None),
    # actualidad: internet
    ("¿Qué noticias hay hoy de tecnología?", "actual", False, None),
]


@pytest.mark.parametrize("pregunta,tipo,tuyo,atajo", CASOS)
def test_pregunta_de_oro(pregunta, tipo, tuyo, atajo):
    p = plano(pregunta).lower()
    corto = saludo_corto(p)
    hora = hora_o_fecha(p)
    assert ("saludo" if corto else "hora" if hora else None) == atajo, pregunta
    if tipo is not None:
        assert selector.tipo_de_pregunta(pregunta, "telefono", False, True, True) == tipo, pregunta
    assert bool(TUYO.search(p)) == tuyo, pregunta


def test_por_alguien_solo_si_va_dirigido_a_el():
    assert not PREGUNTA_POR_ALGUIEN.search("¿Quién escribió Cien años de soledad?")
    assert PREGUNTA_POR_ALGUIEN.search("¿Ramiro me escribió?")


ACTIVOS = {"local": {"tipo": "ollama"}, "groq": {"tipo": "openai"}, "gemini_rapido": {"tipo": "openai"},
           "zai_gratis": {"tipo": "openai"}, "claude_pro": {"tipo": "claude_code"}}


@pytest.mark.parametrize("tipo,primero", [
    ("corto", "local"),  # tus preguntas rapidas las contesta tu PC; un gratis saturado no va antes (27/12)
    ("general", "groq"),  # cultura general: el rapido de la nube, sin tus datos
    ("charla", "local"),
])
def test_ruta_de_oro(tipo, primero):
    assert selector.alternativas(tipo, ACTIVOS)[0] == primero


def test_respaldos_gratis_nunca_antes_del_local_en_lo_corto():
    alt = selector.alternativas("corto", ACTIVOS)
    assert alt.index("zai_gratis") > alt.index("local")

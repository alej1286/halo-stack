from cerebro.numeros import en_palabras, para_voz
from cerebro import selector


def test_numeros_en_palabras():
    assert en_palabras(9480) == "nueve mil cuatrocientos ochenta"
    assert en_palabras(207) == "doscientos siete"
    assert en_palabras(1992) == "mil novecientos noventa y dos"
    assert en_palabras(2026) == "dos mil veintiséis"
    assert en_palabras(100) == "cien"
    assert en_palabras(21000) == "veintiún mil"
    assert en_palabras(1000000) == "un millón"


def test_direccion_para_voz():
    t = para_voz("Viven en la calle 24 Suroeste, número 9480, unidad 207, en Miami.")
    assert "nueve mil cuatrocientos ochenta" in t and "doscientos siete" in t and not any(c.isdigit() for c in t)
    t = para_voz("9480 SW 24th St Apt 207")
    assert t == "nueve mil cuatrocientos ochenta calle veinticuatro suroeste apartamento doscientos siete"
    assert para_voz("Llama al 305-555-1234") == "Llama al tres cero cinco, cinco cinco cinco, uno dos tres cuatro"
    assert para_voz("Cuesta $1,250.50") == "Cuesta mil doscientos cincuenta dólares con cincuenta centavos"
    assert para_voz("Hola, te escucho.") == "Hola, te escucho."


def test_preguntas_de_su_vida_no_van_a_internet():
    q = ("¿Cuál es el nombre de mi hijo y cuándo nació? ¿Cuál es el nombre de mi esposa y cuándo nació? "
         "¿Cuándo nos casamos y dónde vivimos actualmente? ¿Me oyes?")
    assert selector.tipo_de_pregunta(q, "llamada", False, True, True) == "personal"
    assert selector.tipo_de_pregunta("¿cuál es el precio del dólar hoy?", "llamada", False, True, True) == "actual"

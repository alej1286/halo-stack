import gzip
from types import SimpleNamespace

from cerebro.asistente import Asistente


def _asistente(tmp_path, docs):
    bib = tmp_path / "biblioteca"
    bib.mkdir()
    for nombre, paginas in docs.items():
        texto = f"# {nombre}\n" + "".join(f"--- Pagina {i}\n{p}\n" for i, p in enumerate(paginas, 1))
        (bib / f"{nombre}.txt.gz").write_bytes(gzip.compress(texto.encode()))
    a = Asistente.__new__(Asistente)
    a.cfg = SimpleNamespace(carpeta=tmp_path)
    return a


def test_solo_entra_lo_que_se_parece(tmp_path):
    contrato = "Cash advances from an ATM. The court may order. " * 80
    foia = ("Notice of hearing before the immigration judge. Your asylum hearing is scheduled at the court. "
            "The judge will review the asylum application. ") * 20
    a = _asistente(tmp_path, {"Contrato tarjeta": [contrato] * 6, "FOIA": [foia, foia]})
    r = a.buscar_en_biblioteca("¿Que dice el FOIA de mi audiencia de asilo con el juez?")
    assert "[FOIA]" in r and "Cash advances" not in r
    assert len(r) <= 14_500


def test_tope_de_paginas_y_largo(tmp_path):
    pag = "asylum hearing judge court " * 400
    a = _asistente(tmp_path, {"Caso": [pag] * 10})
    r = a.buscar_en_biblioteca("audiencia de asilo juez")
    assert r.count("[Caso]") <= 3 and len(r) <= 14_500


def test_pagina_larga_manda_el_tramo_que_contesta(tmp_path):
    relleno = "Terms and general conditions of the program apply. " * 120
    pag = relleno + "Your employment authorization receipt number is IOE0000000001 for asylum. " + relleno
    a = _asistente(tmp_path, {"Permiso": [pag]})
    r = a.buscar_en_biblioteca("numero de recibo del permiso de trabajo de asilo, employment receipt")
    assert "IOE0000000001" in r and len(r) <= 3100


def test_documento_enorme_no_tapa_la_pagina_que_contesta(tmp_path):
    enorme = ("Operating agreement of the company. Florida filing, license, annual report, payment, date of "
              "issue, expiration date, contract. ") * 600
    licencia = "Florida temporary driver license. Date of issue 01/02/2024. Expiration date 01/03/2024. " * 5
    a = _asistente(tmp_path, {"Empresa": [enorme], "Peticion": ["Cover letter. " * 50, licencia]})
    r = a.buscar_en_biblioteca("fecha de emision y vencimiento de mi licencia temporal de conducir, license expiration")
    assert "Expiration date 01/03/2024" in r


def test_siglas_y_preguntas_en_espanol_con_documentos_en_ingles(tmp_path):
    a = _asistente(tmp_path, {
        "Expediente": ["Cover sheet. " * 40, "NOTICE TO APPEAR. Served at Miami on 03/04/2021, signature of officer."],
        "Contrato-de-arrendamiento": ["Lease agreement. The term of this lease ends on 30/06/2027."]})
    assert "Served at Miami" in a.buscar_en_biblioteca("¿Cuándo y dónde se firmó el NTA?")
    assert "ends on 30/06/2027" in a.buscar_en_biblioteca("¿Cuándo se me vence el contrato de la casa?")


def test_la_pagina_con_varias_palabras_gana_a_la_que_repite_una(tmp_path):
    otros = {f"Formulario-{i}": ["Date of issue. Expiration date. Date. Issue date. " * 30] for i in range(8)}
    otros["01-Driver-License"] = ["Florida TEMPORARY DRIVER LICENSE. EXP 12/11/2028. 4a 12/11/2024."]
    a = _asistente(tmp_path, otros)
    r = a.buscar_en_biblioteca("¿Cuál es la fecha de emisión y vencimiento de mi licencia temporal de conducir?")
    assert "EXP 12/11/2028" in r


def test_por_sentido_encuentra_lo_que_las_palabras_no(tmp_path):
    import asyncio
    import numpy as np

    class EmbFalso:  # "sentido" de mentira: dos temas, contrato y licencia, en espanol o ingles
        nombre, activo = "falso", True
        TEMAS = (("lease", "contrato", "rent", "arrendamiento", "tenant"), ("license", "licencia", "driver"))

        async def vectores(self, textos, consulta=False):
            m = np.array([[sum(t.lower().count(w) for w in tema) + 0.01 for tema in self.TEMAS] for t in textos],
                         dtype=np.float32)
            return m / np.linalg.norm(m, axis=1, keepdims=True)

        def escala(self, s):
            return s

    a = _asistente(tmp_path, {
        "Arrendamiento": ["The tenant shall pay rent monthly. The lease runs until 06/30/2027."],
        "Otro": ["Vencimiento del seguro: la fecha de vencimiento es importante. " * 3],
        "Licencia": ["Driver license EXP 12/11/2028."]})
    a.mem = SimpleNamespace(emb=EmbFalso())
    q = "¿Hasta cuándo puedo vivir en el apartamento?"  # ninguna palabra en comun con el documento del arrendamiento
    assert "06/30/2027" not in a.buscar_en_biblioteca(q)
    assert asyncio.run(a.vectorizar_biblioteca(8)) == 3
    assert (tmp_path / "biblioteca" / "vectores.npz").is_file()
    a._bib_vec = None  # se vuelve a leer de disco
    v = asyncio.run(a.vector_de_pregunta(q + " contrato"))
    r = a.buscar_en_biblioteca(q, vector=v)
    assert "06/30/2027" in r.split("\n[")[0]  # primero el contrato

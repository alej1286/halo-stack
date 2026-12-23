"""Lecciones: Halo aprende de sus errores.

Cuando el usuario se queja o corrige una respuesta ("no funciona", "eso no es la I-131", "te equivocaste"), un modelo
revisa lo que paso y escribe UNA regla corta y general para que no vuelva a pasar. Las reglas se guardan en su base
de datos y entran en cada conversacion (las que tienen que ver con la pregunta). El usuario las ve, las corrige o las
borra en Memoria > Lecciones.
"""
from __future__ import annotations

import json
import logging
import re
import time

log = logging.getLogger("cerebro")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS lecciones (
    id INTEGER PRIMARY KEY,
    creado REAL NOT NULL,
    problema TEXT NOT NULL DEFAULT '',
    regla TEXT NOT NULL,
    origen TEXT NOT NULL DEFAULT 'queja',   -- queja (aprendida de un error) | usuario (la escribio el)
    usos INTEGER NOT NULL DEFAULT 0
);
"""

QUEJA = re.compile(
    r"(?i)\b(no funciona|sigue sin|sigues sin|no sirve|est[aá] mal|te equivocaste|equivocad[oa]|"
    r"no es (la|el|eso|as[ií]|correcto|verdad)|eso no es|incorrect[oa]|no me (diste|dio|das|da|dices|dijiste)\b|"
    r"no entiendes|no entiende|poco inteligente|sin sentido|no tiene sentido|no hiciste|no hizo|mal hecho|"
    r"otra vez lo mismo|ya te dije|te lo dije|no pusiste|inventaste|te inventaste|no le hagas caso|"
    r"no era eso|no te ped[ií]|no quiero que)\b")

PROMPT = """Eres el control de calidad de Halo, el asistente personal del usuario. El usuario se quejo o corrigio \
lo ultimo que hizo Halo. Analiza que fallo y escribe UNA regla corta y general (en segunda persona: "Haz..." / \
"No hagas...") para que no vuelva a pasar en ninguna conversacion futura. Que ataque la causa, no el sintoma. No \
pongas datos personales concretos salvo que la regla los necesite. Si la queja no es por un error de Halo (por \
ejemplo, es una opinion o un pedido nuevo), o si ya existe una leccion que dice lo mismo, devuelve regla vacia.
Responde solo JSON: {{"problema": "que fallo, en una frase", "regla": "la regla, maximo 2 frases"}}

Lecciones que ya existen:
{existentes}

PREGUNTA ANTERIOR DEL USUARIO:
{pregunta}

LO QUE CONTESTO HALO:
{respuesta}

LO QUE DIJO EL USUARIO AHORA:
{queja}"""


class Lecciones:
    def __init__(self, mem):
        self.mem = mem
        with mem._lock:
            mem.db.executescript(ESQUEMA)

    def lista(self) -> list[dict]:
        with self.mem._lock:
            self.mem.db.executescript(ESQUEMA)  # por si la base se reemplazo al importar una copia
            return [dict(f) for f in self.mem.db.execute(
                "SELECT id, creado, problema, regla, origen, usos FROM lecciones ORDER BY id DESC")]

    def agregar(self, regla: str, problema: str = "", origen: str = "queja") -> int | None:
        regla = " ".join((regla or "").split())[:400]
        if len(regla) < 12:
            return None
        clave = set(re.findall(r"\w{4,}", regla.lower()))
        for x in self.lista():  # no repetir una leccion que ya esta (casi las mismas palabras)
            otras = set(re.findall(r"\w{4,}", x["regla"].lower()))
            if clave and len(clave & otras) / len(clave | otras) > 0.6:
                return None
        with self.mem._lock:
            return self.mem.db.execute(
                "INSERT INTO lecciones (creado, problema, regla, origen) VALUES (?,?,?,?)",
                (time.time(), (problema or "")[:300], regla, origen)).lastrowid

    def editar(self, id_: int, regla: str) -> bool:
        with self.mem._lock:
            return self.mem.db.execute("UPDATE lecciones SET regla=? WHERE id=?",
                                       (" ".join(regla.split())[:400], id_)).rowcount > 0

    def borrar(self, id_: int) -> bool:
        with self.mem._lock:
            return self.mem.db.execute("DELETE FROM lecciones WHERE id=?", (id_,)).rowcount > 0

    def relevantes(self, pregunta: str, maximo: int = 10) -> list[dict]:
        todas = self.lista()
        if len(todas) <= maximo:
            return todas
        q = set(re.findall(r"\w{4,}", (pregunta or "").lower()))
        puntos = [(len(q & set(re.findall(r"\w{4,}", (x["regla"] + " " + x["problema"]).lower()))), -i, x)
                  for i, x in enumerate(todas)]
        # las que tienen que ver con la pregunta y, si sobra lugar, las mas nuevas
        return [x for _, _, x in sorted(puntos, key=lambda t: (-t[0], -t[1]))][:maximo]

    def para_el_modelo(self, pregunta: str) -> str:
        rel = self.relevantes(pregunta)
        if not rel:
            return ""
        with self.mem._lock:
            self.mem.db.executemany("UPDATE lecciones SET usos = usos + 1 WHERE id=?", [(x["id"],) for x in rel])
        return ("\nLecciones de errores anteriores (el usuario se quejo; cumplelas siempre):\n" +
                "\n".join(f"- {x['regla']}" for x in rel))

    async def aprender(self, completar, pregunta: str, respuesta: str, queja: str) -> int | None:
        """Una queja del usuario: un modelo saca la regla y se guarda. completar(prompt) -> texto."""
        existentes = "\n".join(f"- {x['regla']}" for x in self.lista()[:40]) or "(ninguna)"
        texto = await completar(PROMPT.format(existentes=existentes, pregunta=pregunta[:2500],
                                              respuesta=respuesta[:3500], queja=queja[:1500]))
        try:
            d = json.loads(texto[texto.find("{"):texto.rfind("}") + 1])
        except (ValueError, TypeError):
            return None
        rid = self.agregar(str(d.get("regla") or ""), str(d.get("problema") or ""))
        if rid:
            log.info("[lecciones] aprendi de un error: %s", str(d.get("regla"))[:160])
        return rid

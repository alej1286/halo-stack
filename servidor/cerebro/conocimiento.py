"""Grafo de conocimiento: la otra mitad de la memoria.

Los vectores son buenos para "algo parecido a esto" (temas, frases, resumenes de dias).
El grafo es bueno para lo exacto y lo encadenado: quien es quien, donde vive, en que
trabaja, y saltos de varios pasos ("¿donde vive el hermano de mi esposa?").

- entidades: personas, lugares, organizaciones, mascotas, objetos, eventos, temas.
- relaciones: (origen) -tipo-> (destino), cada una con el recuerdo que la origino.
- menciones: que recuerdos hablan de que entidad (une el grafo con los vectores).

Las entidades y relaciones las saca el modelo local en segundo plano, cuando no estas
preguntando nada. Todo vive en la misma base SQLite (un solo archivo).
"""
from __future__ import annotations

import json
import re
import time
import unicodedata

ESQUEMA = """
CREATE TABLE IF NOT EXISTS entidades (
    id INTEGER PRIMARY KEY,
    clave TEXT NOT NULL UNIQUE,         -- nombre normalizado (sin acentos ni mayusculas)
    nombre TEXT NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'otro',
    creado REAL NOT NULL,
    usado REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS relaciones (
    id INTEGER PRIMARY KEY,
    origen INTEGER NOT NULL,
    tipo TEXT NOT NULL,
    destino INTEGER NOT NULL,
    recuerdo INTEGER NOT NULL,          -- de que recuerdo salio (si se borra el recuerdo, se va)
    creado REAL NOT NULL,
    UNIQUE (origen, tipo, destino, recuerdo)
);
CREATE INDEX IF NOT EXISTS rel_origen ON relaciones(origen);
CREATE INDEX IF NOT EXISTS rel_destino ON relaciones(destino);
CREATE INDEX IF NOT EXISTS rel_recuerdo ON relaciones(recuerdo);
CREATE TABLE IF NOT EXISTS menciones (
    recuerdo INTEGER NOT NULL,
    entidad INTEGER NOT NULL,
    PRIMARY KEY (recuerdo, entidad)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS men_entidad ON menciones(entidad);
CREATE TRIGGER IF NOT EXISTS g_ad AFTER DELETE ON recuerdos BEGIN
    DELETE FROM menciones WHERE recuerdo = old.id;
    DELETE FROM relaciones WHERE recuerdo = old.id; END;
CREATE TRIGGER IF NOT EXISTS g_au AFTER UPDATE OF texto ON recuerdos BEGIN
    DELETE FROM menciones WHERE recuerdo = old.id;
    DELETE FROM relaciones WHERE recuerdo = old.id;
    UPDATE recuerdos SET enlazado = 0 WHERE id = new.id; END;
"""

TIPOS = ("persona", "lugar", "organizacion", "mascota", "objeto", "evento", "tema", "otro")
USUARIO = "usuario"

PROMPT_ENLAZAR = """Extrae las entidades y relaciones de este recuerdo del usuario.
Entidades: personas, lugares, organizaciones, mascotas, objetos, eventos, temas (oficios, gustos, comidas).
"El usuario" es la entidad "Usuario". Usa nombres propios cuando existan.
"su/sus" se refiere a la persona nombrada justo antes. Solo lo que dice el texto, sin inventar.
Relaciones cortas en espanol con guion bajo, de quien hacia quien: esposa_de, hijo_de, padre_de,
madre_de, hermano_de, jefe_de, doctor_de, pediatra_de, trabaja_en, trabaja_como, vive_en, compra_en,
tiene_mascota, le_gusta, nacio_en, estudia_en, es_parte_de.

Ejemplo 1
Recuerdo: La esposa del usuario se llama Ana y es estilista; tienen un perro llamado Max.
JSON: {{"entidades":[["Usuario","persona"],["Ana","persona"],["estilista","tema"],["Max","mascota"]],
"relaciones":[["Ana","esposa_de","Usuario"],["Ana","trabaja_como","estilista"],["Usuario","tiene_mascota","Max"]]}}

Ejemplo 2
Recuerdo: El usuario trabaja en Acme; sus jefes son Laura Perez y su madre Rosa Perez. Compra en Publix y la
doctora de su hija Sofia es Ana Diaz.
JSON: {{"entidades":[["Usuario","persona"],["Acme","organizacion"],["Laura Perez","persona"],["Rosa Perez","persona"],
["Publix","organizacion"],["Sofia","persona"],["Ana Diaz","persona"]],
"relaciones":[["Usuario","trabaja_en","Acme"],["Laura Perez","jefe_de","Usuario"],["Rosa Perez","jefe_de","Usuario"],
["Rosa Perez","madre_de","Laura Perez"],["Usuario","compra_en","Publix"],["Sofia","hijo_de","Usuario"],
["Ana Diaz","doctor_de","Sofia"]]}}

Recuerdo: {texto}
Responde solo el JSON."""

_VACIAS = {"de", "del", "la", "el", "los", "las", "y", "en", "mi", "mis", "tu", "su", "un", "una", "que", "con",
           "por", "para", "como", "donde", "quien", "cual", "cuando", "esta", "este", "eso", "esa", "hoy"}


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower().strip())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", t))


def _tipo_relacion(t: str) -> str:
    return "_".join(normalizar(t).split())[:40] or "relacionado_con"


def leer_json(texto: str) -> dict:
    a, b = texto.find("{"), texto.rfind("}")
    if a == -1 or b <= a:
        return {}
    try:
        d = json.loads(texto[a:b + 1])
        return d if isinstance(d, dict) else {}
    except json.JSONDecodeError:
        return {}


class Conocimiento:
    def __init__(self, mem):
        self.mem = mem
        self._nombres: dict[str, int] = {}          # clave completa -> id
        self._palabras: dict[str, set[int]] = {}    # palabra de un nombre -> ids
        self.preparar_esquema()

    # ------------------------------------------------------------ esquema e indice
    def preparar_esquema(self):
        db = self.mem.db
        cols = {f[1] for f in db.execute("PRAGMA table_info(recuerdos)")}
        if "enlazado" not in cols:
            db.execute("ALTER TABLE recuerdos ADD COLUMN enlazado INTEGER NOT NULL DEFAULT 0")
        db.executescript(ESQUEMA)
        ahora = time.time()
        db.execute("INSERT OR IGNORE INTO entidades (clave, nombre, tipo, creado, usado) VALUES (?,?,?,?,?)",
                   (USUARIO, "Tú", "persona", ahora, ahora))
        self.recargar()

    def recargar(self):
        with self.mem._lock:
            filas = self.mem.db.execute("SELECT id, clave FROM entidades").fetchall()
        nombres, palabras = {}, {}
        for f in filas:
            nombres[f["clave"]] = f["id"]
            for p in f["clave"].split():
                if len(p) > 3 and p not in _VACIAS:
                    palabras.setdefault(p, set()).add(f["id"])
        self._nombres, self._palabras = nombres, palabras

    def id_usuario(self) -> int:
        return self._nombres.get(USUARIO, 0)

    # ------------------------------------------------------------ escribir
    def _entidad(self, nombre: str, tipo: str, ahora: float) -> int | None:
        nombre = " ".join(str(nombre).split())[:80]
        clave = normalizar(nombre)
        if not clave:
            return None
        if clave in ("usuario", "el usuario", "yo", "tu"):
            clave = USUARIO
        tipo = normalizar(str(tipo)).replace(" ", "_")
        tipo = tipo if tipo in TIPOS else ("organizacion" if tipo.startswith("organiz") else "otro")
        db = self.mem.db
        fila = db.execute("SELECT id, tipo FROM entidades WHERE clave=?", (clave,)).fetchone()
        if fila:
            if fila["tipo"] == "otro" and tipo != "otro":
                db.execute("UPDATE entidades SET tipo=?, usado=? WHERE id=?", (tipo, ahora, fila["id"]))
            else:
                db.execute("UPDATE entidades SET usado=? WHERE id=?", (ahora, fila["id"]))
            return fila["id"]
        return db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES (?,?,?,?,?)",
                          (clave, nombre, tipo, ahora, ahora)).lastrowid

    def guardar(self, recuerdo: int, datos: dict) -> dict:
        """Escribe lo extraido de un recuerdo (reemplaza lo anterior de ese recuerdo)."""
        ahora = time.time()
        tipos = {}
        for e in datos.get("entidades") or []:
            if isinstance(e, (list, tuple)) and e:
                tipos[normalizar(str(e[0]))] = (str(e[0]), str(e[1]) if len(e) > 1 else "otro")
            elif isinstance(e, dict) and e.get("nombre"):
                tipos[normalizar(str(e["nombre"]))] = (str(e["nombre"]), str(e.get("tipo", "otro")))
        n_rel = 0
        with self.mem._lock:
            db = self.mem.db
            existe = db.execute("SELECT 1 FROM recuerdos WHERE id=?", (recuerdo,)).fetchone()
            if not existe:
                return {"entidades": 0, "relaciones": 0}
            db.execute("BEGIN")
            try:
                db.execute("DELETE FROM menciones WHERE recuerdo=?", (recuerdo,))
                db.execute("DELETE FROM relaciones WHERE recuerdo=?", (recuerdo,))
                ids: dict[str, int] = {}

                def ent(nombre: str) -> int | None:
                    clave = normalizar(nombre)
                    if clave not in ids:
                        nom, tipo = tipos.get(clave, (nombre, "otro"))
                        i = self._entidad(nom, tipo, ahora)
                        if i is None:
                            return None
                        ids[clave] = i
                    return ids[clave]

                for nombre, _ in tipos.values():
                    ent(nombre)
                for r in datos.get("relaciones") or []:
                    if isinstance(r, dict):
                        r = [r.get("de"), r.get("rel") or r.get("tipo"), r.get("a")]
                    if not isinstance(r, (list, tuple)) or len(r) < 3 or not all(r[:3]):
                        continue
                    a, b = ent(str(r[0])), ent(str(r[2]))
                    if a and b and a != b:
                        db.execute("INSERT OR IGNORE INTO relaciones (origen, tipo, destino, recuerdo, creado) "
                                   "VALUES (?,?,?,?,?)", (a, _tipo_relacion(str(r[1])), b, recuerdo, ahora))
                        n_rel += 1
                for i in set(ids.values()):
                    db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)", (recuerdo, i))
                db.execute("UPDATE recuerdos SET enlazado=1 WHERE id=?", (recuerdo,))
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        self.recargar()
        return {"entidades": len(ids), "relaciones": n_rel}

    def pendientes(self, limite: int = 1) -> list[tuple[int, str]]:
        with self.mem._lock:
            return [(f["id"], f["texto"]) for f in self.mem.db.execute(
                "SELECT id, texto FROM recuerdos WHERE enlazado=0 ORDER BY fijo DESC, usado DESC LIMIT ?",
                (limite,))]

    async def enlazar(self, recuerdo: int, texto: str, completar) -> dict:
        """Pide al modelo local las entidades y relaciones de un recuerdo y las guarda."""
        salida = await completar(PROMPT_ENLAZAR.format(texto=texto[:600]), 300, formato="json")
        return self.guardar(recuerdo, leer_json(salida))

    # ------------------------------------------------------------ mantenimiento del grafo
    def lista(self, maximo: int = 400) -> list[dict]:
        """Entidades con su grado (relaciones) y menciones, las mas conectadas primero."""
        with self.mem._lock:
            return [dict(f) for f in self.mem.db.execute(
                "SELECT e.id, e.nombre, e.tipo, "
                "(SELECT count(*) FROM relaciones r WHERE r.origen=e.id OR r.destino=e.id) AS grado, "
                "(SELECT count(*) FROM menciones m WHERE m.entidad=e.id) AS menciones "
                "FROM entidades e ORDER BY grado DESC, menciones DESC LIMIT ?", (int(maximo),))]

    def unir(self, queda: int, otras: list[int]) -> int:
        """Une entidades que son la misma (Ana = Ana Perez Gomez): todo pasa a 'queda'."""
        n = 0
        with self.mem._lock:
            db = self.mem.db
            if not db.execute("SELECT 1 FROM entidades WHERE id=?", (queda,)).fetchone():
                return 0
            for o in otras:
                if o == queda or o == self.id_usuario():
                    continue
                db.execute("UPDATE OR IGNORE relaciones SET origen=? WHERE origen=?", (queda, o))
                db.execute("UPDATE OR IGNORE relaciones SET destino=? WHERE destino=?", (queda, o))
                db.execute("DELETE FROM relaciones WHERE origen=? OR destino=?", (o, o))
                db.execute("DELETE FROM relaciones WHERE origen=destino")
                db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) "
                           "SELECT recuerdo, ? FROM menciones WHERE entidad=?", (queda, o))
                db.execute("DELETE FROM menciones WHERE entidad=?", (o,))
                n += db.execute("DELETE FROM entidades WHERE id=?", (o,)).rowcount
        self.recargar()
        return n

    def borrar_entidad(self, entidad: int) -> bool:
        """Quita una entidad sin valor (una palabra suelta como 'rapido' o 'persona')."""
        if entidad == self.id_usuario():
            return False
        with self.mem._lock:
            db = self.mem.db
            db.execute("DELETE FROM relaciones WHERE origen=? OR destino=?", (entidad, entidad))
            db.execute("DELETE FROM menciones WHERE entidad=?", (entidad,))
            ok = db.execute("DELETE FROM entidades WHERE id=?", (entidad,)).rowcount > 0
        self.recargar()
        return ok

    def unir_nombre_del_usuario(self) -> int:
        """Si el usuario dijo su nombre ("El usuario se llama Juan ..."), la entidad con ese nombre es el mismo
        usuario: se une a su nodo (asi no quedan dos 'yo' en el grafo)."""
        with self.mem._lock:
            filas = [f[0] for f in self.mem.db.execute(
                "SELECT texto FROM recuerdos WHERE (origen='usuario' OR fijo=1) AND texto LIKE '%se llama%'")]
        nombres = set()
        for t in filas:
            m = re.search(r"\b[Ee]l usuario se llama ([^,.;]+?)(?:\s+y\s|,|\.|;|$)", t)
            if m:
                nombres.add(normalizar(m.group(1)))
        if not nombres:
            return 0
        with self.mem._lock:
            otras = [f[0] for f in self.mem.db.execute("SELECT id, clave FROM entidades WHERE clave != ?", (USUARIO,))
                     if f[1] in nombres]
        return self.unir(self.id_usuario(), otras) if otras else 0

    # relaciones que solo pueden tener UN valor actual (una direccion, un empleo, una abogada...)
    UNICAS = {"vive_en": "vivio_en", "trabaja_en": "trabajo_en", "trabaja_como": "trabajo_como",
              "abogada_de": "fue_abogada_de", "abogado_de": "fue_abogado_de", "paralegal_de": "fue_paralegal_de",
              "esposa_de": "fue_esposa_de", "esposo_de": "fue_esposo_de", "tiene_carro": "tuvo_carro",
              "estudia_en": "estudio_en"}

    # "X abogada_de Tu": varias personas apuntan al mismo (su abogado actual es uno solo; los demas fueron)
    HACIA = {"abogada_de": "abogado", "abogado_de": "abogado", "esposa_de": "pareja", "esposo_de": "pareja"}

    def conflictos(self) -> list[dict]:
        """La misma persona con dos 'vive_en' (o dos empleos, dos abogadas...): solo uno puede ser el actual."""
        with self.mem._lock:
            db = self.mem.db
            marcas = ",".join("?" * len(self.UNICAS))
            grupos = []
            hacia = ",".join("?" * len(self.HACIA))
            for f in db.execute(
                    f"SELECT destino FROM relaciones WHERE tipo IN ({hacia}) GROUP BY destino "
                    f"HAVING count(DISTINCT origen) > 1", list(self.HACIA)):
                quien = db.execute("SELECT nombre FROM entidades WHERE id=?", (f["destino"],)).fetchone()
                destinos = [dict(d) for d in db.execute(
                    f"SELECT DISTINCT r.origen AS id, e.nombre, r.tipo, (SELECT group_concat(substr(x.texto,1,220), "
                    f"' | ') FROM recuerdos x WHERE x.id IN (SELECT recuerdo FROM relaciones r2 WHERE "
                    f"r2.origen=r.origen AND r2.destino=r.destino AND r2.tipo=r.tipo)) AS fuentes FROM relaciones r "
                    f"JOIN entidades e ON e.id=r.origen WHERE r.destino=? AND r.tipo IN ({hacia})",
                    (f["destino"], *self.HACIA))]
                grupos.append({"destino": f["destino"], "quien": quien[0] if quien else "?", "tipo": "abogado/pareja",
                               "hacia": True, "destinos": destinos})
            for f in db.execute(
                    f"SELECT origen, tipo FROM relaciones WHERE tipo IN ({marcas}) GROUP BY origen, tipo "
                    f"HAVING count(DISTINCT destino) > 1", list(self.UNICAS)):
                quien = db.execute("SELECT nombre FROM entidades WHERE id=?", (f["origen"],)).fetchone()
                destinos = [dict(d) for d in db.execute(
                    "SELECT DISTINCT r.destino AS id, e.nombre, (SELECT group_concat(substr(x.texto,1,220), ' | ') "
                    "FROM recuerdos x WHERE x.id IN (SELECT recuerdo FROM relaciones r2 WHERE r2.origen=r.origen "
                    "AND r2.tipo=r.tipo AND r2.destino=r.destino)) AS fuentes FROM relaciones r JOIN entidades e "
                    "ON e.id=r.destino WHERE r.origen=? AND r.tipo=?", (f["origen"], f["tipo"]))]
                grupos.append({"origen": f["origen"], "quien": quien[0] if quien else "?", "tipo": f["tipo"],
                               "destinos": destinos})
        return grupos

    def retipar(self, origen: int, tipo: str, destino: int, nuevo: str) -> int:
        """Corrige el tipo de una relacion ('Rosa abogada_de Tu' -> 'paralegal_de')."""
        nuevo = _tipo_relacion(nuevo)
        if not nuevo or nuevo == tipo:
            return 0
        with self.mem._lock:
            db = self.mem.db
            n = db.execute("UPDATE OR IGNORE relaciones SET tipo=? WHERE origen=? AND tipo=? AND destino=?",
                           (nuevo, origen, tipo, destino)).rowcount
            db.execute("DELETE FROM relaciones WHERE origen=? AND tipo=? AND destino=?", (origen, tipo, destino))
        return n

    def pasar_a_pasado_hacia(self, origen: int, tipo: str, destino: int) -> int:
        """'Pedro abogado_de Tu' (un abogado anterior) -> 'fue_abogado_de'."""
        pasados = {"abogada_de": "fue_abogada_de", "abogado_de": "fue_abogado_de", "esposa_de": "fue_esposa_de",
                   "esposo_de": "fue_esposo_de"}
        return self.retipar(origen, tipo, destino, pasados[tipo]) if tipo in pasados else 0

    def pasar_a_pasado(self, origen: int, tipo: str, destino: int) -> int:
        """'vive_en' viejo -> 'vivio_en' (se conserva la historia, pero ya no es lo actual)."""
        pasado = self.UNICAS.get(tipo)
        if not pasado:
            return 0
        with self.mem._lock:
            db = self.mem.db
            n = db.execute("UPDATE OR IGNORE relaciones SET tipo=? WHERE origen=? AND tipo=? AND destino=?",
                           (pasado, origen, tipo, destino)).rowcount
            db.execute("DELETE FROM relaciones WHERE origen=? AND tipo=? AND destino=?", (origen, tipo, destino))
        return n

    def aisladas(self, maximo: int = 60) -> list[dict]:
        """Entidades sin ninguna relacion, con los recuerdos que las mencionan (para conectarlas)."""
        with self.mem._lock:
            db = self.mem.db
            ents = [dict(f) for f in db.execute(
                "SELECT e.id, e.nombre, e.tipo FROM entidades e WHERE e.clave != ? AND NOT EXISTS "
                "(SELECT 1 FROM relaciones r WHERE r.origen=e.id OR r.destino=e.id) LIMIT ?", (USUARIO, int(maximo)))]
            for e in ents:
                e["recuerdos"] = [dict(f) for f in db.execute(
                    "SELECT r.id, r.texto FROM menciones m JOIN recuerdos r ON r.id=m.recuerdo "
                    "WHERE m.entidad=? ORDER BY r.usado DESC LIMIT 3", (e["id"],))]
        return ents

    def conectar(self, a: int, tipo: str, b: int, recuerdo: int) -> bool:
        if not a or not b or a == b:
            return False
        with self.mem._lock:
            db = self.mem.db
            if not db.execute("SELECT 1 FROM recuerdos WHERE id=?", (recuerdo,)).fetchone():
                return False
            return db.execute("INSERT OR IGNORE INTO relaciones (origen, tipo, destino, recuerdo, creado) "
                              "VALUES (?,?,?,?,?)", (a, _tipo_relacion(tipo), b, recuerdo, time.time())).rowcount > 0

    def conectar_por_menciones(self, entidad: int) -> bool:
        """Ultimo recurso para no dejarla suelta: se une a la entidad mas conectada que aparece en el mismo
        recuerdo; si no hay ninguna, al usuario (todo lo que esta en su memoria tiene que ver con el)."""
        with self.mem._lock:
            db = self.mem.db
            f = db.execute(
                "SELECT m2.entidad, m.recuerdo, (SELECT count(*) FROM relaciones r WHERE r.origen=m2.entidad OR "
                "r.destino=m2.entidad) AS grado FROM menciones m JOIN menciones m2 ON m2.recuerdo=m.recuerdo "
                "AND m2.entidad<>m.entidad WHERE m.entidad=? ORDER BY grado DESC LIMIT 1", (entidad,)).fetchone()
            rec = f["recuerdo"] if f else (db.execute(
                "SELECT recuerdo FROM menciones WHERE entidad=? LIMIT 1", (entidad,)).fetchone() or [None])[0]
        if rec is None:
            return False
        otro = f["entidad"] if f else self.id_usuario()
        return self.conectar(entidad, "relacionado_con", otro, rec)

    def limpiar_huerfanas(self) -> int:
        with self.mem._lock:
            return self.mem.db.execute(
                "DELETE FROM entidades WHERE clave != ? AND id NOT IN (SELECT entidad FROM menciones) "
                "AND id NOT IN (SELECT origen FROM relaciones) AND id NOT IN (SELECT destino FROM relaciones)",
                (USUARIO,)).rowcount

    # ------------------------------------------------------------ leer (busqueda)
    def en_texto(self, texto: str) -> list[int]:
        """Entidades nombradas en un texto (busqueda en diccionario en RAM: microsegundos)."""
        palabras = normalizar(texto).split()
        halladas: list[int] = []
        vistos: set[int] = set()
        usadas: set[int] = set()  # posiciones de palabras ya cubiertas por un nombre completo
        for n in (4, 3, 2, 1):
            for i in range(len(palabras) - n + 1):
                trozo = " ".join(palabras[i:i + n])
                eid = self._nombres.get(trozo)
                if eid and eid not in vistos and trozo != USUARIO:
                    vistos.add(eid)
                    halladas.append(eid)
                    usadas.update(range(i, i + n))
        for i, p in enumerate(palabras):  # "Roberto" encuentra a "Roberto Diaz"
            ids = self._palabras.get(p, ())
            if i in usadas or not ids or len(ids) > 3:  # palabra comun a muchos: no distingue
                continue
            for eid in ids:
                if eid not in vistos:
                    vistos.add(eid)
                    halladas.append(eid)
        return halladas

    def consultar(self, consulta: str, ids_cercanos: list[int], limite: int = 12) -> tuple[list[int], list[str]]:
        """Parte grafo de la busqueda hibrida.
        Semillas: entidades nombradas en la pregunta, relaciones cuyo tipo aparece en la
        pregunta ("esposa", "hermano", "trabaja"...) y entidades de los recuerdos que hallaron
        los vectores. Desde lo nombrado se dan 2 saltos; desde lo demas, 1.
        Devuelve (recuerdos ordenados por cercania en el grafo, hechos 'A relacion B')."""
        nombradas = self.en_texto(consulta)
        palabras = [p for p in normalizar(consulta).split() if len(p) > 3 and p not in _VACIAS][:8]
        db = self.mem.db
        usuario = self.id_usuario()
        sel = ("SELECT r.id, r.origen, r.tipo, r.destino, r.recuerdo, a.nombre AS na, b.nombre AS nb "
               "FROM relaciones r JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino ")
        with self.mem._lock:
            de_vectores = [f[0] for f in db.execute(
                f"SELECT DISTINCT entidad FROM menciones WHERE recuerdo IN ({','.join('?' * len(ids_cercanos))})",
                ids_cercanos)] if ids_cercanos else []
            dist: dict[int, int] = {e: 0 for e in nombradas}
            relaciones: dict[int, tuple] = {}
            # relaciones nombradas por su tipo ("mi esposa" -> esposa_de), solo alrededor de ti
            # o de lo que nombraste (asi "hermano" no trae a todos los hermanos del mundo)
            anclas = [usuario, *nombradas]
            if palabras:
                marcas = ",".join("?" * len(anclas))
                for f in db.execute(sel + f"WHERE (r.origen IN ({marcas}) OR r.destino IN ({marcas})) AND ("
                                    + " OR ".join("r.tipo LIKE ?" for _ in palabras)
                                    + ") ORDER BY r.creado DESC LIMIT 40",
                                    [*anclas, *anclas, *[f"%{p}%" for p in palabras]]):
                    relaciones[f["id"]] = (0, f)
                    for e in (f["origen"], f["destino"]):
                        if e != usuario:
                            dist.setdefault(e, 0)
            for e in de_vectores:
                if e != usuario:
                    dist.setdefault(e, 1)
            if not dist and not relaciones:
                return [], []
            frontera = list(dist)
            for _ in range(2):
                if not frontera:
                    break
                marcas = ",".join("?" * len(frontera))
                nueva = []
                for f in db.execute(sel + f"WHERE r.origen IN ({marcas}) OR r.destino IN ({marcas}) "
                                          f"ORDER BY r.creado DESC LIMIT 200", frontera + frontera):
                    d = min(dist.get(f["origen"], 9), dist.get(f["destino"], 9))
                    if f["id"] not in relaciones or relaciones[f["id"]][0] > d:
                        relaciones[f["id"]] = (d, f)
                    for otro in (f["origen"], f["destino"]):
                        if otro not in dist:
                            dist[otro] = d + 1
                            if otro != usuario and d == 0:  # el usuario conecta con todo: no se expande
                                nueva.append(otro)
                frontera = nueva
            orden = sorted(relaciones.values(), key=lambda x: (x[0], -x[1]["recuerdo"]))
            hechos, recuerdos, vistos = [], [], set()
            for _, f in orden:
                texto = f"{f['na']} {f['tipo'].replace('_', ' ')} {f['nb']}"
                if texto not in vistos and len(hechos) < limite:
                    vistos.add(texto)
                    hechos.append(texto)
                if f["recuerdo"] not in recuerdos:
                    recuerdos.append(f["recuerdo"])
            if nombradas:  # recuerdos que mencionan lo que nombraste
                marcas = ",".join("?" * len(nombradas))
                for f in db.execute(f"SELECT recuerdo FROM menciones WHERE entidad IN ({marcas}) "
                                    f"ORDER BY recuerdo DESC LIMIT 30", nombradas):
                    if f[0] not in recuerdos:
                        recuerdos.append(f[0])
                db.execute(f"UPDATE entidades SET usado=? WHERE id IN ({marcas})", [time.time(), *nombradas])
        return recuerdos, hechos

    # ------------------------------------------------------------ para la app
    def mapa(self, maximo: int = 150) -> dict:
        with self.mem._lock:
            db = self.mem.db
            ents = [dict(f) for f in db.execute(
                "SELECT e.id, e.nombre, e.tipo, e.clave = ? AS es_usuario, "
                "(SELECT count(*) FROM menciones m WHERE m.entidad=e.id) AS menciones, "
                "(SELECT count(*) FROM relaciones r WHERE r.origen=e.id OR r.destino=e.id) AS grado "
                "FROM entidades e ORDER BY es_usuario DESC, grado DESC, menciones DESC, e.usado DESC LIMIT ?",
                (USUARIO, int(maximo)))]
            ids = {e["id"] for e in ents}
            rels = {}
            if ids:
                marcas = ",".join("?" * len(ids))
                for f in db.execute(
                        f"SELECT origen, tipo, destino, count(*) AS n FROM relaciones "
                        f"WHERE origen IN ({marcas}) AND destino IN ({marcas}) GROUP BY origen, tipo, destino",
                        [*ids, *ids]):
                    rels[(f["origen"], f["tipo"], f["destino"])] = f["n"]
        ents = [e for e in ents if e["grado"] or e["menciones"] or e["es_usuario"]]
        indice = {e["id"]: i for i, e in enumerate(ents)}
        aristas = {(indice[a], indice[b]): 1.0 for (a, _, b) in rels if a in indice and b in indice}
        aristas = {(min(k), max(k)): v for k, v in aristas.items()}
        pos = self.mem._acomodar(None, aristas, n=len(ents)) if ents else []
        for i, e in enumerate(ents):
            e["x"], e["y"] = round(float(pos[i][0]), 4), round(float(pos[i][1]), 4)
            e["es_usuario"] = bool(e["es_usuario"])
        return {"entidades": ents,
                "relaciones": [{"a": a, "tipo": t, "b": b, "n": n} for (a, t, b), n in rels.items()
                               if a in indice and b in indice]}

    def detalle(self, entidad: int) -> dict | None:
        with self.mem._lock:
            db = self.mem.db
            e = db.execute("SELECT id, nombre, tipo, creado FROM entidades WHERE id=?", (entidad,)).fetchone()
            if not e:
                return None
            rels = [dict(f) for f in db.execute(
                "SELECT r.origen, a.nombre AS de, r.tipo, r.destino, b.nombre AS a, count(*) AS n "
                "FROM relaciones r JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino "
                "WHERE r.origen=? OR r.destino=? GROUP BY r.origen, r.tipo, r.destino ORDER BY n DESC LIMIT 100",
                (entidad, entidad))]
            recs = [dict(f) for f in db.execute(
                "SELECT r.id, r.texto, r.tipo, r.creado FROM menciones m JOIN recuerdos r ON r.id=m.recuerdo "
                "WHERE m.entidad=? ORDER BY r.usado DESC LIMIT 50", (entidad,))]
        return {"entidad": dict(e), "relaciones": rels, "recuerdos": recs}

    def quien_es(self, relacion: str) -> str | None:
        """'esposa' -> el nombre de la persona que es tu esposa (segun lo que sabe el grafo)."""
        usuario = self.id_usuario()
        rel = normalizar(relacion).strip()
        if not rel or usuario is None:
            return None
        with self.mem._lock:
            f = self.mem.db.execute(
                "SELECT a.nombre FROM relaciones r JOIN entidades a ON a.id=r.origen "
                "WHERE r.destino=? AND r.origen<>? AND r.tipo LIKE ? ORDER BY r.creado DESC LIMIT 1",
                (usuario, usuario, f"{rel}%")).fetchone()
        return f[0] if f else None

    def nombres_conocidos(self, n: int = 40) -> list[str]:
        """Nombres propios guardados (para que el reconocimiento de voz los escriba bien)."""
        with self.mem._lock:
            return [f[0] for f in self.mem.db.execute(
                "SELECT nombre FROM entidades WHERE clave != ? AND tipo IN "
                "('persona','lugar','organizacion','mascota','evento') ORDER BY usado DESC LIMIT ?",
                (USUARIO, n))]

    def estadisticas(self) -> dict:
        with self.mem._lock:
            db = self.mem.db
            return {"entidades": db.execute("SELECT count(*) FROM entidades").fetchone()[0],
                    "relaciones": db.execute("SELECT count(*) FROM relaciones").fetchone()[0],
                    "por_enlazar": db.execute("SELECT count(*) FROM recuerdos WHERE enlazado=0").fetchone()[0]}

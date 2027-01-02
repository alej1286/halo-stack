"""La casa del usuario, por partes. El la recorre una vez con la camara diciendo donde esta ("esto es la cocina") y Halo
aprende como se ve cada parte y que hay en ella. Despues, de cualquier imagen, sabe en que parte esta.

- De cada parte se guardan huellas de la imagen entera (numeros, DINOv2): no quedan fotos de la casa.
- Para decir donde esta se comparan las huellas de los ultimos segundos y tienen que coincidir varias: una sola imagen
  (una pared blanca) engana. Si no esta claro, no lo dice.
- Examen: cada huella se compara con las demas, sin las de esos mismos segundos; dice que partes confunde.
Va en su propia base (vision/casa/casa.db)."""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
import unicodedata
from collections import deque
from pathlib import Path

from .base import abrir

log = logging.getLogger("cerebro")

META = 40              # vistas distintas para conocer bien una parte
TOPE = 90
DISTINTA = 0.93        # mas parecida que esto a una que ya tiene: no dice nada nuevo
PARECIDA = 0.62       # menos que esto: no es una parte conocida (medido: la propia da 0.68 o mas; una ajena, 0.59 o menos)
VENTAJA = 0.03         # cuanto mas se parece a esta parte que a la segunda
VENTANA = 6.0

PARTES = {"cocina", "sala", "cuarto", "bano", "pasillo", "comedor", "balcon", "terraza", "patio", "garaje", "closet", "oficina",
          "estudio", "entrada", "lavanderia", "habitacion", "recamara", "dormitorio", "portal", "sotano", "despensa", "escalera",
          "jardin", "recibidor", "vestidor", "lavadero", "living", "marquesina"}
_MASC = {"cuarto", "bano", "comedor", "pasillo", "balcon", "closet", "garaje", "patio", "estudio", "portal", "sotano", "dormitorio",
         "jardin", "recibidor", "vestidor", "lavadero", "living"}
EMPIEZA = re.compile(r"\b(?:empieza|empezar|empecemos|inicia|iniciar|comienza|comenzar|hagamos|vamos a (?:hacer|empezar)|quiero (?:hacer|darte)|te (?:doy|voy a dar))\b"
                     r".*\b(?:recorrido|tour)\b|"
                     r"\b(?:te (?:presento|enseno|muestro|voy a (?:presentar|ensenar|mostrar))|quiero (?:presentarte|ensenarte|mostrarte|que conozcas)|"
                     r"(?:voy|vamos) a (?:presentarte|ensenarte|mostrarte)|bienvenido a|conoce)\b(?: \w+){0,2} (?:casa|apartamento)$")
TERMINA = re.compile(r"\b(?:termina\w*|acaba\w*|fin|para|deten|listo)\b.*\b(?:recorrido|tour)\b|^(?:halo |bueno |listo )*(?:eso es todo|ya (?:termine|terminamos|esta todo|viste todo)|esa es (?:toda )?mi casa|esa es toda la casa)$")
ESTO_ES = re.compile(r"^(?:oye |halo |mira |ok |bueno |y |ahora |eso no es \w+(?: \w+)? )*(?:(?:esto|esta|este|eso|esa|ese|aqui|aca)(?: de aqui)? (?:es|son)|"
                     r"se llama|(?:estoy|estamos|entro|entramos|pasamos|paso|voy) (?:en|a|al)) (.{3,45})$")

# solo durante el recorrido, donde todo lo que dice es sobre la casa: "aqui esta el bano", "pasamos a la sala", "aqui tengo la impresora"
AQUI_ESTA = re.compile(r"^(?:oye |halo |mira |ok |bueno |y |ahora |luego |despues |al lado |al fondo |a la derecha |a la izquierda |enfrente |(?:aqui|aca|ahi|alli) )*"
                       r"(?:te presento|(?:esta|estan|queda|quedan|tenemos|tengo|hay|sigue|viene)|(?:llegamos|seguimos|vamos|llego|sigo|entramos|entro|salimos|salgo) (?:en|a|al)) (.{3,45})$")
CORTE = re.compile(r"[.;,:!]+\s*|\s+y\s+(?=(?:aqu[ií]|ac[aá]|ah[ií]|all[ií]|est[aeo]s?|es[aeo]s?|al|ahora|despu[eé]s|luego|tambi[eé]n)\b)", re.I)
UN_ARTICULO = re.compile(r"(?:el|la|los|las|un|una|unos|unas|mi|mis) ")
PREGUNTA_SITIO = re.compile(r"(?:donde (?:esta|estan|queda|quedan|tengo|hay)|en (?:que|cual) (?:parte|lugar|cuarto|sitio|habitacion)(?: de (?:la|mi) casa)?"
                            r" (?:esta|estan|queda|quedan|tengo|hay)) (?:(?:el|la|los|las|mi|mis|un|una|unos|unas) )?(.{3,40})$")


# con los lentes puestos se habla natural: "en la sala", "todo esto esta en la cocina", "aca esta la cama", "por aca se accede al cuarto"
RELLENO = re.compile(r"^(?:(?:oye|halo|mira|ok|bueno|bien|si|entonces|y|ahora|pues|aja|listo|ven|vamos) )+")
PARTE_SUELTA = re.compile(r"^(?:(?:todo )?(?:esto|esta|este|eso|aqui|aca|ahi)(?: todo)?(?: ya)? )?(?:(?:es|esta|estamos|estoy|queda|seguimos)(?: aqui| aca| ya)? )?"
                          r"(?:(?:en|dentro de) )?(.{3,40})$")
POR_AQUI = re.compile(r"^(?:por (?:aqui|aca|ahi|alli|esta puerta|este pasillo)|esta puerta|este pasillo|esa puerta)\b.*?\b(?:acced|entra|pasa|va|llega|sale|da|lleva|conduc|sigue|sube|baja)\w*"
                      r"(?: \w+)? (?:a|al|hacia|para|en) (.{3,40})$")
SENALA = re.compile(r"^(?:aqui|aca|ahi|alli|esto|este|esta|eso|ese|esa)\b")
ES_PREGUNTA = re.compile(r"^(?:que|quien|cual|cuales|donde|cuando|como|cuanto|cuanta|cuantos|cuantas|por que|para que|puedo|puedes|sabes|hay|tengo|dime|busca|ves|viste|recuerdas)\b")
DE_PAPEL = re.compile(r"\b(?:factura|recibo|carta|papel|documento|formulario|cuenta|contrato)\b")
MIRA = 90.0            # segundos que aprende una parte desde lo ultimo que dijo: despues podria estar ya en otra


def lo_que_dice_con_lentes(texto: str) -> list[tuple[str, str]]:
    """Como lo_que_presenta, para quien habla sin formulas y con la camara encendida: ("parte"|"cosa"|"paso", nombre)."""
    salida = []
    for trozo in CORTE.split(" ".join((texto or "").split())):
        q = RELLENO.sub("", plano(trozo))
        if not q or ES_PREGUNTA.match(q) or len(q.split()) > 12:
            continue
        palabras = re.sub(r"[^\w\s]", " ", trozo).split()

        def dicho(g: str, palabras=palabras) -> str:
            return " ".join(palabras[-len(g.split()):])
        if (m := POR_AQUI.match(q)) and es_parte(m.group(1)):
            salida.append(("paso", dicho(m.group(1))))
        elif (m := PARTE_SUELTA.match(q)) and es_parte(m.group(1)) and len(m.group(1).split()) <= 5:
            salida.append(("parte", dicho(m.group(1))))
        elif SENALA.match(q) and not DE_PAPEL.search(q):
            salida += [x for x in lo_que_presenta(trozo, True) if x[0] == "cosa"]
    return salida


def _raices(t: str) -> set[str]:
    return {re.sub(r"(?:es|s)$", "", w) for w in plano(t).split() if len(w) > 2 and w not in ("los", "las", "del", "mis", "una", "uno", "unos", "unas", "que", "con", "para", "tus")}


def lo_que_presenta(texto: str, recorrido: bool) -> list[tuple[str, str]]:
    """ "Esta es la cocina y aqui esta el termostato" -> [("parte", "la cocina"), ("cosa", "el termostato")]."""
    salida = []
    for trozo in CORTE.split(" ".join((texto or "").split())):
        q = plano(trozo)
        m = ESTO_ES.match(q) or (AQUI_ESTA.match(q) if recorrido else None)
        if not m or len(q.split()) > 12:
            continue
        # el nombre como lo dijo, con sus acentos
        n = len(m.group(1).split())
        dicho = " ".join(re.sub(r"[^\w\s]", " ", trozo).split()[-n:])
        if es_parte(m.group(1)):
            # "estoy en la oficina" fuera del recorrido es conversacion
            if recorrido or re.search(r"\b(?:esto|esta|aqui) es\b", q):
                salida.append(("parte", dicho))
        elif UN_ARTICULO.match(m.group(1)) and (not re.search(r"\b(?:estoy|estamos|voy|vamos|paso|pasamos|entro|entramos|llegamos|seguimos|salimos|salgo)\b", q)):
            salida.append(("cosa", re.split(r" (?:que|donde|en|para que|porque) ", dicho)[0]))
    return salida


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", str(t or "").lower())
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in t if not unicodedata.combining(c))).split())


def plano_con_acentos(t: str) -> str:
    return re.sub(r"^(?:el|la|los|las|un|una|unos|unas|mi|mis) ", "", " ".join(re.sub(r"[^\w\s]", " ", t or "").lower().split()))


def es_parte(nombre: str) -> bool:
    p = [w for w in plano(nombre).split() if w not in ("el", "la", "los", "las", "mi", "mis", "un", "una", "tu")]
    return bool(p) and p[0] in PARTES


def limpio(nombre: str) -> str:
    """ "mi cuarto" -> "tu cuarto"; "Cocina" -> "la cocina": como lo va a decir Halo despues de "en"."""
    n = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", nombre or "")).strip()[:40]
    if not n:
        return ""
    n = n[0].lower() + n[1:]
    if m := re.match(r"mis? (.+)", n):
        return ("tus " if n.startswith("mis") else "tu ") + m.group(1)
    if re.match(r"(el|la|los|las|tu|tus) ", n):
        return n
    p = plano(n).split()[0]
    return ("el " if p in _MASC or not p.endswith(("a", "ion")) else "la ") + n


def solo_la_parte(texto: str) -> bool:
    """ "Baño.", "El cuarto": en el recorrido es una parte de la casa, no un ruido, aunque se haya dicho muy bajito. Con una palabra
    mas ("Cuarto lugar", "Estudio mucho") ya no: eso sigue pudiendo ser ruido."""
    p = plano(texto).split()
    return bool(p) and p[-1] in PARTES and (len(p) == 1 or len(p) == 2 and p[0] in ("el", "la", "mi"))


class Casa:
    def __init__(self, carpeta: Path, emulador=None):
        self.raiz = Path(carpeta) / "vision" / "casa"
        self.emulador = emulador
        self._bd: sqlite3.Connection | None = None
        self._candado = threading.RLock()
        self._memo = None             # (ids de parte, huellas)
        self._notas: dict[int, float] | None = None
        self._ultimas: deque = deque(maxlen=12)
        self.apagar_despues = False
        self._sin_parte: list = []      # cosas que enseno sin haber dicho en que parte estaba
        self.aprendidas = lambda: []  # (parte, nombre) de lo que se vio en el recorrido y ya tiene nombre
        self.recorrido: dict | None = None  # {zona: id o None, van, aviso, desde}

    def _base(self) -> sqlite3.Connection:
        if self._bd is None:
            self._bd = abrir(self.raiz / "casa.db")
            self._bd.executescript("create table if not exists zonas (id integer primary key, nombre text unique, ts real);"
                                   "create table if not exists huellas (id integer primary key, zona integer, huella blob, ts real);"
                                   "create table if not exists cosas (zona integer, nombre text, veces integer, ts real, primary key (zona, nombre));"
                                   # lo que el usuario dijo que hay en cada parte, y de que parte se pasa a cual
                                   "create table if not exists dichas (zona integer, nombre text, ts real, primary key (zona, nombre));"
                                   "create table if not exists pasos (a integer, b integer, primary key (a, b));")
        return self._bd

    def _hay(self) -> bool:
        return (self.raiz / "casa.db").exists()

    def cerrar(self):
        with self._candado:
            if self._bd is not None:
                self._bd.close()
                self._bd = None
            self._memo = self._notas = None

    def _conocidas(self):
        import numpy as np
        if self._memo is None:
            with self._candado:  # tambien al guardarla: si no, podia quedar la de antes de un cambio
                f = self._base().execute("select zona, huella, ts from huellas").fetchall() if self._hay() else []
                memo = (np.array([x["zona"] for x in f]), np.array([np.frombuffer(x["huella"], np.float32) for x in f], np.float32),
                        np.array([x["ts"] for x in f]))
                self._memo = memo
            return memo
        return self._memo

    def lista_para_usar(self) -> bool:
        """Con dos partes o mas ya puede distinguir; con una sola, todo le pareceria esa."""
        return len(set(self._conocidas()[0].tolist())) >= 2

    # ------------------------------------------------------------------ recorrido
    def empezar(self) -> dict:
        self.recorrido = {"zona": None, "nombre": "", "van": 0, "aviso": "Dime en qué parte estás", "ts": time.monotonic(), "visto": time.monotonic(), "dicho": time.monotonic()}
        return self.estado()

    def entrar(self, nombre: str) -> str:
        """El usuario dice en que parte esta. Lo que se vea desde ahora es de esa parte."""
        n = limpio(nombre)
        if not n:
            raise ValueError("escribe qué parte de la casa es")
        with self._candado:
            bd = self._base()
            f = next((z for z in bd.execute("select * from zonas") if plano(z["nombre"]) == plano(n)), None)
            id_ = f["id"] if f else bd.execute("insert into zonas (nombre, ts) values (?,?)", (n, time.time())).lastrowid
            antes = self.recorrido
            if antes and antes["zona"] and antes["zona"] != id_ and time.monotonic() - antes["visto"] < 90:
                bd.execute("insert or ignore into pasos values (?,?)", (min(id_, antes["zona"]), max(id_, antes["zona"])))
            bd.commit()
            van = bd.execute("select count(*) from huellas where zona=?", (id_,)).fetchone()[0]
        self.recorrido = {"zona": id_, "nombre": n, "van": van, "aviso": "", "ts": time.monotonic(), "visto": time.monotonic(), "dicho": time.monotonic()}
        for x in [n for t, n in self._sin_parte if time.monotonic() - t < 180]:
            self.anotar_dicha(x)  # lo enseno antes de decir donde estaba
        self._sin_parte.clear()
        self._ultimas.clear()
        return n

    def terminar(self) -> dict:
        self.recorrido = None
        self._notas = None
        return self.estado()

    # ------------------------------------------------------------------ cada imagen
    def mirar(self, huella, nitida: bool = True):
        """La huella de una imagen entera. En el recorrido la aprende; si no, dice que parte es."""
        import numpy as np
        h, ahora = np.asarray(huella, np.float32), time.monotonic()
        r = self.recorrido
        if r and ahora - r["dicho"] > 300:
            self.terminar()  # se fue sin decir "eso es todo"
            r = None
        if r and r["zona"]:
            r["visto"] = ahora
            if ahora - r["dicho"] > MIRA:
                r["aviso"] = "Dime en qué parte estás para seguir aprendiendo"
                return
            if ahora - r["ts"] < 1.5:
                return  # todavia esta entrando
            if not nitida:
                r["aviso"] = "Más despacio: sale movida"
                return
            ids, m, _ = self._conocidas()
            mias = m[ids == r["zona"]] if len(ids) else m
            if len(mias) and float((mias @ h).max()) > DISTINTA:
                r["aviso"] = "Esto ya lo vi: muestra otro lado"
                return
            if len(mias) >= TOPE:
                r["aviso"] = "Esta parte ya la conozco bien: pasa a la siguiente"
                return
            with self._candado:
                self._base().execute("insert into huellas (zona, huella, ts) values (?,?,?)", (r["zona"], h.tobytes(), time.time()))
                self._bd.commit()
                self._memo = self._notas = None
            r["van"] += 1
            r["aviso"] = "Esta parte ya está: puedes pasar a la siguiente" if r["van"] >= META else "Bien, sigue mostrando"
            return
        if not self.lista_para_usar():
            return
        ids, m, _ = self._conocidas()
        self._ultimas.append((ahora, self._cual(m @ h, ids)))

    @staticmethod
    def _cual(s, ids) -> int:
        """La parte a la que mas se parece (promedio de sus 3 vistas mas parecidas); 0 si no esta claro."""
        import numpy as np
        notas = sorted(((float(np.sort(s[ids == z])[-3:].mean()), int(z)) for z in np.unique(ids)), reverse=True)
        if notas[0][0] < PARECIDA or (len(notas) > 1 and notas[0][0] - notas[1][0] < VENTAJA):
            return 0
        return notas[0][1]

    def id_actual(self) -> int:
        if self.recorrido:
            r = self.recorrido
            return (r["zona"] or 0) if time.monotonic() - r["dicho"] <= MIRA else 0
        ahora = time.monotonic()
        v = [z for t, z in self._ultimas if ahora - t < VENTANA]
        if len(v) < 3:
            return 0
        z = max(set(v), key=v.count)
        return z if z and v.count(z) >= max(3, .6 * len(v)) else 0

    def nombre(self, id_: int) -> str:
        if not id_ or not self._hay():
            return ""
        with self._candado:
            f = self._base().execute("select nombre from zonas where id=?", (id_,)).fetchone()
        return f["nombre"] if f else ""

    def partes(self) -> set[str]:
        if not self._hay():
            return set()
        with self._candado:
            return {f"en {z['nombre']}" for z in self._base().execute("select nombre from zonas")}

    def actual(self) -> str:
        """ "en la cocina", o vacio si no esta claro."""
        n = self.nombre(self.id_actual())
        return f"en {n}" if n else ""

    def anotar_cosas(self, nombres: set[str]):
        """Lo que hay en esta parte (muebles, aparatos y lo que el usuario enseno)."""
        z = self.id_actual()
        if not z or not nombres:
            return
        with self._candado:
            self._base().executemany("insert into cosas (zona, nombre, veces, ts) values (?,?,1,?) on conflict(zona, nombre) do update "
                                     "set veces=veces+1, ts=excluded.ts", [(z, n, time.time()) for n in nombres])
            self._bd.commit()

    def crear(self, nombre: str) -> int:
        """La parte con ese nombre (la crea si falta), sin entrar en ella."""
        n = limpio(nombre)
        if not n:
            raise ValueError("escribe qué parte de la casa es")
        with self._candado:
            bd = self._base()
            f = next((z for z in bd.execute("select * from zonas") if plano(z["nombre"]) == plano(n)), None)
            id_ = f["id"] if f else bd.execute("insert into zonas (nombre, ts) values (?,?)", (n, time.time())).lastrowid
            bd.commit()
        return id_

    def juntar(self, a: int, b: int):
        with self._candado:
            self._base().execute("insert or ignore into pasos values (?,?)", (min(a, b), max(a, b)))
            self._bd.commit()

    def poner_dicha(self, zona: int, nombre: str):
        n = " ".join(plano_con_acentos(nombre).split())
        if zona and n:
            with self._candado:
                self._base().execute("insert or replace into dichas values (?,?,?)", (zona, n, time.time()))
                self._bd.commit()

    def aprender_vista(self, zona: int, huella, nombres: set[str]):
        """Una imagen de un video del recorrido: se sabe de que parte es porque el usuario lo dijo."""
        import numpy as np
        h = np.asarray(huella, np.float32)
        ids, m, _ = self._conocidas()
        mias = m[ids == zona] if len(ids) else m
        with self._candado:
            bd = self._base()
            if len(mias) < TOPE and not (len(mias) and float((mias @ h).max()) > DISTINTA):
                bd.execute("insert into huellas (zona, huella, ts) values (?,?,?)", (zona, h.tobytes(), time.time()))
                self._memo = self._notas = None
            bd.executemany("insert into cosas (zona, nombre, veces, ts) values (?,?,1,?) on conflict(zona, nombre) do update "
                           "set veces=veces+1, ts=excluded.ts", [(zona, n, time.time()) for n in nombres])
            bd.commit()

    def hay_paso(self, nombre: str) -> str:
        """ "Por aca se accede al cuarto": esa parte existe y esta al lado de esta. No entra en ella."""
        n = limpio(re.sub(r"^(?:al|a la|a los|a las) ", "", nombre, flags=re.I))
        z = self.id_actual()
        with self._candado:
            bd = self._base()
            f = next((x for x in bd.execute("select * from zonas") if plano(x["nombre"]) == plano(n)), None)
            id_ = f["id"] if f else bd.execute("insert into zonas (nombre, ts) values (?,?)", (n, time.time())).lastrowid
            if z and z != id_:
                bd.execute("insert or ignore into pasos values (?,?)", (min(id_, z), max(id_, z)))
            bd.commit()
        if self.recorrido:
            self.recorrido["dicho"] = time.monotonic()
        return n

    def anotar_dicha(self, nombre: str) -> str:
        """El usuario dijo que esta cosa esta en la parte donde esta ahora. Devuelve la parte, o vacio si no se sabe cual es."""
        if self.recorrido:
            self.recorrido["dicho"] = time.monotonic()  # sigue ahi, ensenando
        z, n = self.id_actual(), " ".join(plano_con_acentos(nombre).split())
        if n and not z:
            self._sin_parte.append((time.monotonic(), nombre))
        if not z or not n:
            return ""
        with self._candado:
            self._base().execute("insert or replace into dichas values (?,?,?)", (z, n, time.time()))
            self._bd.commit()
        return self.nombre(z)

    # ------------------------------------------------------------------ que sabe
    def responder(self, pregunta: str) -> str | None:
        """ "¿Donde esta el termostato?", "¿en que parte queda la impresora?", "¿donde queda el baño?": al instante, con lo que
        el usuario presento. None si no lo sabe."""
        if not self._hay():
            return None
        m = PREGUNTA_SITIO.search(plano(pregunta))
        pide = _raices(m.group(1)) if m else set()
        if not pide:
            return None
        zs = self.zonas()
        for z in zs:
            if _raices(z["nombre"]) == pide:
                junto = ["del " + n[3:] if n.startswith("el ") else "de " + n for n in z["junto"]]
                return f"{z['nombre'][0].upper()}{z['nombre'][1:]} está al lado {' y '.join(junto)}." if junto else None
        for campo in ("dichas", "cosas"):
            en = [(z["nombre"], n) for z in zs for n in z[campo] if pide <= _raices(n)]
            if en:
                partes = list(dict.fromkeys(p for p, _ in en))
                if campo == "cosas":  # lo vio pasar, no lo dijo el usuario: puede haberse movido
                    return f"En el recorrido por tu casa vi {en[0][1]} en {' y en '.join(partes[:4])}."
                return (f"{en[0][1][0].upper()}{en[0][1][1:]}: en {' y en '.join(partes[:4])}.")
        return None

    def examen(self) -> dict[int, float]:
        """De cada parte, cuantas de sus vistas reconoce sin contar las tomadas en esos mismos segundos."""
        import numpy as np
        if self._notas is None:
            ids, m, ts = self._conocidas()
            self._notas = {}
            if len(set(ids.tolist())) >= 2:
                s, bien = m @ m.T, {}
                for i in range(len(ids)):
                    otras = np.abs(ts - ts[i]) > 4
                    if len(np.unique(ids[otras])) >= 2:
                        bien.setdefault(int(ids[i]), []).append(self._cual(s[i][otras], ids[otras]) == ids[i])
                self._notas = {z: round(sum(v) / len(v), 2) for z, v in bien.items()}
        return self._notas

    def zonas(self) -> list[dict]:
        if not self._hay():
            return []
        notas, vistas = self.examen(), {}
        for z, n in self.aprendidas():
            vistas.setdefault(z, []).append(n)
        with self._candado:
            bd = self._base()
            return [{"id": z["id"], "nombre": z["nombre"], "vistas": bd.execute("select count(*) from huellas where zona=?", (z["id"],)).fetchone()[0],
                     "acierto": notas.get(z["id"]),
                     "dichas": [c["nombre"] for c in bd.execute("select nombre from dichas where zona=? order by ts", (z["id"],))],
                     "junto": [o["nombre"] for o in bd.execute("select nombre from zonas where id in (select b from pasos where a=? union select a from pasos where b=?)", (z["id"], z["id"]))],
                     "cosas": list(dict.fromkeys([c["nombre"] for c in bd.execute("select nombre from cosas where zona=? and veces>=3 order by veces desc limit 25", (z["id"],))]
                                                + vistas.get(z["id"], [])))[:40]}
                    for z in bd.execute("select * from zonas order by id")]

    def parte(self, nombre: str) -> int:
        """El id de una parte que ya existe, o 0."""
        if not self._hay():
            return 0
        with self._candado:
            return next((z["id"] for z in self._base().execute("select * from zonas") if plano(z["nombre"]) == plano(limpio(nombre))), 0)

    def mover(self, desde: float, hasta: float, de: str, a: str, cosas: list[str] | None = None) -> dict:
        """Lo visto entre esas horas no era de una parte sino de otra (el usuario lo dijo y no se le oyo). De las cosas solo se
        sabe la ultima hora en que se vieron: pasan las que se vieron una vez y las que diga `cosas`; las demas de ese rato
        se devuelven en "dudosas", que pueden ser de las dos partes."""
        z = self.parte(de)
        if not z or not es_parte(a) or desde >= hasta or plano(limpio(de)) == plano(limpio(a)):
            return {}
        nueva, suyas = self.crear(a), {plano(x) for x in cosas or []}
        with self._candado, self._base() as bd:  # todo o nada
            rato = (z, desde, hasta)
            n = bd.execute("update huellas set zona=? where zona=? and ts>=? and ts<?", (nueva, *rato)).rowcount
            dudosas, movidas = [], set()
            for c in bd.execute("select nombre, veces, ts from cosas where zona=?", (z,)).fetchall():
                # la que se nombra pasa aunque se haya vuelto a ver despues: su hora es solo la de la ultima vez
                if plano(c["nombre"]) not in suyas:
                    if not desde <= c["ts"] < hasta:
                        continue
                    if c["veces"] > 1:
                        dudosas.append(c["nombre"])
                        continue
                bd.execute("delete from cosas where zona=? and nombre=?", (z, c["nombre"]))
                bd.execute("insert into cosas (zona, nombre, veces, ts) values (?,?,?,?) on conflict(zona, nombre) do update "
                           "set veces=veces+excluded.veces", (nueva, c["nombre"], c["veces"], c["ts"]))
                movidas.add(plano(c["nombre"]))
            for c in bd.execute("select nombre, ts from dichas where zona=? and ts>=? and ts<?", rato).fetchall():
                bd.execute("insert or replace into dichas values (?,?,?)", (nueva, c["nombre"], c["ts"]))
                bd.execute("delete from dichas where zona=? and nombre=?", (z, c["nombre"]))
            self._memo = self._notas = None
            self._ultimas.clear()
        return {"vistas": n, "de": z, "a": nueva, "dudosas": dudosas, "faltan": sorted(suyas - movidas)}

    def borrar(self, id_: int):
        with self._candado:
            bd = self._base()
            for t, c in (("huellas", "zona"), ("cosas", "zona"), ("dichas", "zona"), ("pasos", "a"), ("pasos", "b"), ("zonas", "id")):
                bd.execute(f"delete from {t} where {c}=?", (id_,))
            bd.commit()
            self._memo = self._notas = None
            self._ultimas.clear()
        if self.recorrido and self.recorrido["zona"] == id_:
            self.recorrido = None

    def estado(self) -> dict:
        r = self.recorrido
        return {"recorrido": {"nombre": r["nombre"], "van": r["van"], "aviso": r["aviso"], "meta": META} if r else None,
                "actual": self.nombre(self.id_actual()), "zonas": self.zonas()}

    async def decir(self):
        if self.emulador is not None:
            import asyncio
            await self.emulador.difundir({"t": "casa_estado", **await asyncio.to_thread(self.estado)})

    def contexto(self, pregunta: str) -> tuple[str, bool]:
        """Para "¿que hay en la cocina?" o "¿donde esta el termostato?": la casa por partes. (texto, si pregunta por una parte)"""
        zs = self.zonas()
        if not zs:
            return "", False
        p = " " + plano(pregunta) + " "
        nombradas = [z for z in zs if " " + " ".join(w for w in plano(z["nombre"]).split() if w not in ("el", "la", "los", "las", "tu", "tus")) + " " in p]
        if not nombradas and not re.search(r"\b(casa|apartamento|cuartos?|donde)\b", p):
            return "", False
        t = "\nLa casa del usuario por partes, como la aprendio en el recorrido (lo fijo que hay en cada una; no es una lista completa):\n" + "\n".join(
            f"- {z['nombre']}" + (f" (al lado: {', '.join(z['junto'])})" if z["junto"] else "") + ": "
            + (", ".join(list(dict.fromkeys(z["dichas"] + z["cosas"]))[:25]) or "sin cosas anotadas") for z in (nombradas or zs))
        # "¿donde esta el sofa?": la cosa esta en la lista de alguna parte
        w = _raices(p)
        if not nombradas and "donde" in p and any(w & _raices(n) for z in zs for n in z["dichas"] + z["cosas"]):
            return t, True
        return t, bool(nombradas) and bool(re.search(r"\b(que|cuales|hay|tengo|ves|viste)\b", p))



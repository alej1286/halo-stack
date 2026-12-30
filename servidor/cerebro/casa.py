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
                     r".*\b(?:recorrido|tour)\b")
TERMINA = re.compile(r"\b(?:termina\w*|acaba\w*|fin|para|deten|listo)\b.*\b(?:recorrido|tour)\b")
ESTO_ES = re.compile(r"^(?:oye |halo |mira |ok |bueno |y |ahora |eso no es \w+(?: \w+)? )*(?:(?:esto|esta|este|eso|esa|ese|aqui|aca)(?: de aqui)? (?:es|son)|"
                     r"se llama|(?:estoy|estamos|entro|entramos|pasamos|paso|voy) (?:en|a|al)) (.{3,45})$")


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", str(t or "").lower())
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in t if not unicodedata.combining(c))).split())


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


class Casa:
    def __init__(self, carpeta: Path, emulador=None):
        self.raiz = Path(carpeta) / "vision" / "casa"
        self.emulador = emulador
        self._bd: sqlite3.Connection | None = None
        self._candado = threading.RLock()
        self._memo = None             # (ids de parte, huellas)
        self._notas: dict[int, float] | None = None
        self._ultimas: deque = deque(maxlen=12)
        self.recorrido: dict | None = None  # {zona: id o None, van, aviso, desde}

    def _base(self) -> sqlite3.Connection:
        if self._bd is None:
            self.raiz.mkdir(parents=True, exist_ok=True)
            self._bd = sqlite3.connect(self.raiz / "casa.db", check_same_thread=False)
            self._bd.row_factory = sqlite3.Row
            self._bd.executescript("create table if not exists zonas (id integer primary key, nombre text unique, ts real);"
                                   "create table if not exists huellas (id integer primary key, zona integer, huella blob, ts real);"
                                   "create table if not exists cosas (zona integer, nombre text, veces integer, ts real, primary key (zona, nombre));")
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
            with self._candado:
                f = self._base().execute("select zona, huella, ts from huellas").fetchall() if self._hay() else []
            self._memo = (np.array([x["zona"] for x in f]), np.array([np.frombuffer(x["huella"], np.float32) for x in f], np.float32),
                          np.array([x["ts"] for x in f]))
        return self._memo

    def lista_para_usar(self) -> bool:
        """Con dos partes o mas ya puede distinguir; con una sola, todo le pareceria esa."""
        return len(set(self._conocidas()[0].tolist())) >= 2

    # ------------------------------------------------------------------ recorrido
    def empezar(self) -> dict:
        self.recorrido = {"zona": None, "nombre": "", "van": 0, "aviso": "Dime en qué parte estás", "ts": time.monotonic()}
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
            bd.commit()
            van = bd.execute("select count(*) from huellas where zona=?", (id_,)).fetchone()[0]
        self.recorrido = {"zona": id_, "nombre": n, "van": van, "aviso": "", "ts": time.monotonic()}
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
        if r and r["zona"]:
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
            return self.recorrido["zona"] or 0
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

    # ------------------------------------------------------------------ que sabe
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
        notas = self.examen()
        with self._candado:
            bd = self._base()
            return [{"id": z["id"], "nombre": z["nombre"], "vistas": bd.execute("select count(*) from huellas where zona=?", (z["id"],)).fetchone()[0],
                     "acierto": notas.get(z["id"]),
                     "cosas": [c["nombre"] for c in bd.execute("select nombre from cosas where zona=? and veces>=3 order by veces desc limit 25", (z["id"],))]}
                    for z in bd.execute("select * from zonas order by id")]

    def borrar(self, id_: int):
        with self._candado:
            bd = self._base()
            for t, c in (("huellas", "zona"), ("cosas", "zona"), ("zonas", "id")):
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
            f"- {z['nombre']}: {', '.join(z['cosas'][:18]) or 'sin cosas anotadas'}" for z in (nombradas or zs))
        return t, bool(nombradas) and bool(re.search(r"\b(que|cuales|hay|tengo|ves|viste)\b", p))



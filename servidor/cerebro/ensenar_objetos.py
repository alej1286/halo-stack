"""Ensenarle a Halo las cosas del usuario: junta fotos buenas de cada cosa y guarda que hay en ellas, para entrenar.

Todo queda en esta PC, en HaloStack/vision/mias:
  fotos/<id>.jpg     las fotos, tal como llegaron de la camara
  datos.json         las cosas ({id, nombre}) y, por foto, las cajas marcadas y su estado
Estados: "nueva" (falta marcar) -> "marcada" (alguien propuso las cajas) -> "buena" (el usuario dijo que estan bien) o
"mala" (no se usa). Solo se entrena con las "buenas", una vez al dia (aprender.entrenar); al terminar, esas fotos y las
"malas" se borran solas.
"""
from __future__ import annotations

import io
import json
import logging
import re
import threading
import time
import unicodedata
from pathlib import Path

log = logging.getLogger("cerebro")

POR_TANDA = 24        # fotos de una cosa cada vez que se ensena
CADA = 0.6            # segundos entre fotos
DISTINTA = 6.0        # cuanto tiene que cambiar la imagen para guardar otra
TOPE = 400            # sin entrenar; al entrenar se borran


def _id(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40]


def _chica(jpeg: bytes):
    """(imagen gris de 32x32, nitidez): para no guardar fotos movidas ni repetidas."""
    import numpy as np
    from PIL import Image
    im = Image.open(io.BytesIO(jpeg)).convert("L")
    g = np.asarray(im.resize((256, 256)), dtype=np.float32)
    borde = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return np.asarray(im.resize((32, 32)), dtype=np.float32), float(borde.var())


class Ensenar:
    def __init__(self, carpeta: Path, emulador=None):
        self.raiz = Path(carpeta) / "vision" / "mias"
        self.fotos = self.raiz / "fotos"
        self.emulador = emulador
        self._candado = threading.RLock()
        self.tanda: dict | None = None  # {cosa, nombre, van, meta, ultima, chica}

    # ------------------------------------------------------------------ guardar
    def _leer(self) -> dict:
        try:
            d = json.loads((self.raiz / "datos.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        return {"cosas": d.get("cosas") or [], "fotos": d.get("fotos") or {}}

    def _guardar(self, d: dict):
        self.raiz.mkdir(parents=True, exist_ok=True)
        tmp = self.raiz / "datos.tmp"
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.raiz / "datos.json")

    def _cosa(self, d: dict, nombre: str) -> str:
        nombre = " ".join((nombre or "").split())[:40]
        id_ = _id(nombre)
        if id_ and all(c["id"] != id_ for c in d["cosas"]):
            d["cosas"].append({"id": id_, "nombre": nombre})
        return id_

    def agregar(self, jpeg: bytes, nombre: str = "", origen: str = "camara") -> str:
        """Guarda una foto. Con nombre, es "aqui se ve esto"; sin nombre, es una foto del dia a dia."""
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(jpeg))).convert("RGB")  # derecha y sin ubicacion ni datos del celular
        im.thumbnail((1280, 1280))
        with self._candado:
            d = self._leer()
            if len(d["fotos"]) >= TOPE:
                raise ValueError("ya hay 400 fotos sin usar: revisa las marcadas para que entrene y se borren")
            cosa = self._cosa(d, nombre)
            id_ = f"{int(time.time() * 1000)}"
            while id_ in d["fotos"]:
                id_ = str(int(id_) + 1)
            self.fotos.mkdir(parents=True, exist_ok=True)
            im.save(self.fotos / f"{id_}.jpg", "JPEG", quality=90)
            d["fotos"][id_] = {"cosa": cosa, "origen": origen, "estado": "nueva", "cajas": [],
                               "examen": len(d["fotos"]) % 5 == 4, "ancho": im.width, "alto": im.height}
            self._guardar(d)
        return id_

    # ------------------------------------------------------------------ una tanda con la camara
    def empezar(self, nombre: str) -> dict:
        nombre = " ".join((nombre or "").split())[:40]
        self.tanda = {"nombre": nombre, "van": 0, "meta": POR_TANDA, "ultima": 0.0, "chica": None, "aviso": ""}
        return self.estado()

    def parar(self) -> dict:
        self.tanda = None
        return self.estado()

    def llego(self, jpeg: bytes) -> bool:
        """Una imagen de la camara durante la tanda: se guarda si esta nitida y es distinta a la anterior."""
        t = self.tanda
        if t is None or time.monotonic() - t["ultima"] < CADA:
            return False
        import numpy as np
        chica, nitida = _chica(jpeg)
        if nitida < 25:
            t["aviso"] = "Muy movida u oscura: más despacio y con luz"
            return False
        if t["chica"] is not None and float(np.abs(chica - t["chica"]).mean()) < DISTINTA:
            t["aviso"] = "Muy parecida a la anterior: muévete, gírala o cambia de sitio"
            return False
        self.agregar(jpeg, t["nombre"])
        t.update(ultima=time.monotonic(), chica=chica, van=t["van"] + 1, aviso="")
        if t["van"] >= t["meta"]:
            self.tanda = None
        return True

    # ------------------------------------------------------------------ marcar y revisar
    def marcar(self, marcas: dict[str, list[dict]], quien: str = "") -> int:
        """{foto: [{"cosa": nombre, "c": [x, y, ancho, alto] de 0 a 1}]}. No toca las que el usuario ya reviso."""
        n = 0
        with self._candado:
            d = self._leer()
            for id_, cajas in marcas.items():
                f = d["fotos"].get(id_)
                if f is None or f["estado"] in ("buena", "mala"):
                    continue
                limpias = []
                for c in cajas:
                    v = [float(x) for x in c["c"]]
                    if len(v) != 4 or min(v[2:]) <= 0.004 or min(v[:2]) < -.01 or v[0] + v[2] > 1.01 or v[1] + v[3] > 1.01:
                        raise ValueError(f"caja fuera de la foto {id_}: {v}")
                    limpias.append({"cosa": self._cosa(d, c["cosa"]), "c": [round(min(1., max(0., x)), 4) for x in v]})
                f.update(cajas=limpias, estado="marcada", marco=quien[:20])
                n += 1
            self._guardar(d)
        return n

    def revisar(self, id_: str, estado: str) -> dict:
        if estado not in ("buena", "mala", "nueva"):
            raise ValueError("estado")
        with self._candado:
            d = self._leer()
            if id_ in d["fotos"]:
                d["fotos"][id_]["estado"] = estado
                self._guardar(d)
        return self.estado()

    def borrar(self, id_: str) -> dict:
        with self._candado:
            d = self._leer()
            if d["fotos"].pop(id_, None) is not None:
                (self.fotos / f"{Path(id_).name}.jpg").unlink(missing_ok=True)
                self._guardar(d)
        return self.estado()

    def buenas(self) -> list[tuple[str, Path, list[dict]]]:
        """Las aprobadas que aun no se usaron: (id, archivo, [{nombre, caja}])."""
        d = self._leer()
        nombres = {c["id"]: c["nombre"] for c in d["cosas"]}
        return [(i, self.fotos / f"{i}.jpg", [{"nombre": nombres.get(c["cosa"], c["cosa"]), "caja": c["c"]} for c in f["cajas"]])
                for i, f in sorted(d["fotos"].items()) if f["estado"] == "buena" and (self.fotos / f"{i}.jpg").is_file()]

    def usadas(self, ids: list[str], borrar: bool = True) -> int:
        """Ya se entreno con ellas. Con borrar, se quitan del disco (y tambien las que el usuario dijo que estaban mal)."""
        with self._candado:
            d, n = self._leer(), 0
            for i in ids:
                if i in d["fotos"]:
                    d["fotos"][i]["estado"] = "usada"
            if borrar:
                for i in [i for i, f in d["fotos"].items() if f["estado"] in ("usada", "mala")]:
                    f = d["fotos"].pop(i)
                    if f["estado"] == "usada":
                        for c in d["cosas"]:
                            if any(x["cosa"] == c["id"] for x in f["cajas"]):
                                c["usadas"] = c.get("usadas", 0) + 1
                    (self.fotos / f"{Path(i).name}.jpg").unlink(missing_ok=True)
                    n += 1
            self._guardar(d)
        return n

    def siguiente(self, estado: str = "marcada") -> dict | None:
        """La proxima foto por revisar, con sus cajas y nombres."""
        d = self._leer()
        nombres = {c["id"]: c["nombre"] for c in d["cosas"]}
        for id_, f in sorted(d["fotos"].items()):
            a = self.fotos / f"{id_}.jpg"
            if f["estado"] == estado and a.is_file():
                return {"id": id_, "archivo": a, "cajas": [{"nombre": nombres.get(c["cosa"], c["cosa"]), "caja": c["c"]}
                                                          for c in f["cajas"]]}
        return None

    def estado(self) -> dict:
        d = self._leer()
        cuenta: dict = {}
        por_cosa: dict = {}
        for f in d["fotos"].values():
            cuenta[f["estado"]] = cuenta.get(f["estado"], 0) + 1
            if f["estado"] == "buena":
                for c in {c["cosa"] for c in f["cajas"]}:
                    por_cosa[c] = por_cosa.get(c, 0) + 1
            elif f["estado"] == "nueva" and f["cosa"]:
                por_cosa.setdefault(f["cosa"], 0)
        t = self.tanda
        return {"tanda": {k: t[k] for k in ("nombre", "van", "meta", "aviso")} if t else None,
                "fotos": len(d["fotos"]), "nuevas": cuenta.get("nueva", 0), "por_revisar": cuenta.get("marcada", 0),
                "buenas": cuenta.get("buena", 0),
                "cosas": [{"nombre": c["nombre"], "buenas": por_cosa.get(c["id"], 0) + c.get("usadas", 0)} for c in d["cosas"]]}

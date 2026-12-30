"""Reconocer objetos en lo que ve la camara y recordar donde quedaron ("¿donde estan mis llaves?").

Todo pasa en esta PC: el detector (D-FINE entrenado con Objects365, 365 tipos de objetos, licencia Apache 2.0) corre en
la CPU y ninguna imagen sale a internet. Viene apagado; se enciende en la pagina del emulador o en Ajustes.

- Reconocer: mira una imagen cada segundo y medio y dibuja lo que encuentra.
- Recordar: de las cosas que se pierden (llaves, billetera, lentes, control...) guarda donde las vio por ultima vez:
  sobre que estaban, en que cuarto parece ser, que habia al lado, la hora y un recorte de la imagen. A las personas
  nunca las guarda. Para no anotar un parpadeo, la cosa tiene que verse en dos imagenes seguidas.
Va en su propia base (objetos.db): no toca tu memoria.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("cerebro")

REPOS = ("onnx-community/dfine_m_obj365-ONNX", "onnx-community/dfine_s_obj365-ONNX")  # el segundo, si falta el primero
CADA = 1.5            # segundos entre imagenes
MOSTRAR = 0.35        # confianza para dibujarlo
RECORDAR = 0.45       # confianza para anotarlo
RAM_MINIMA_GB = 1.5   # con menos libre no se mira (la voz y el modelo van primero)
MISMA_VEZ = 20 * 60   # si sigue en el mismo sitio, es la misma vez: solo se actualiza la hora
GUARDAR_POR_COSA = 15
DIAS = 90

# nombre del modelo -> (como se dice con "unas/un", singular o plural, palabras con que preguntas)
COSAS = {
    "key": ("unas llaves", "llave llaves llavero"),
    "wallet/purse": ("una billetera", "billetera cartera monedero wallet"),
    "glasses": ("unos lentes", "lentes gafas espejuelos anteojos"),
    "cell phone": ("un celular", "celular telefono movil"),
    "remote": ("un control remoto", "control mando remoto"),
    "watch": ("un reloj", "reloj"),
    "earphone": ("unos audífonos", "audifonos auriculares airpods"),
    "head phone": ("unos audífonos", "audifonos auriculares cascos"),
    "headphone": ("unos audífonos", "audifonos auriculares cascos"),
    "laptop": ("una laptop", "laptop portatil computadora"),
    "tablet": ("una tablet", "tablet tableta ipad"),
    "backpack": ("una mochila", "mochila"),
    "handbag/satchel": ("un bolso", "bolso bolsa cartera"),
    "luggage": ("una maleta", "maleta"),
    "briefcase": ("un maletín", "maletin portafolio"),
    "umbrella": ("un paraguas", "paraguas sombrilla"),
    "hat": ("un sombrero", "sombrero gorra"),
    "gloves": ("unos guantes", "guantes"),
    "belt": ("un cinturón", "cinturon cinto correa"),
    "tie": ("una corbata", "corbata"),
    "bracelet": ("una pulsera", "pulsera"),
    "ring": ("un anillo", "anillo"),
    "necklace": ("un collar", "collar cadena"),
    "sneakers": ("unos tenis", "tenis zapatillas zapatos"),
    "leather shoes": ("unos zapatos", "zapatos"),
    "slippers": ("unas chancletas", "chancletas pantuflas chanclas"),
    "high heels": ("unos tacones", "tacones"),
    "book": ("un libro", "libro"),
    "notepaper": ("un papel", "papel nota"),
    "folder": ("una carpeta", "carpeta folder"),
    "pen/pencil": ("un lápiz o bolígrafo", "lapiz boligrafo lapicero pluma"),
    "marker": ("un marcador", "marcador"),
    "scissors": ("unas tijeras", "tijeras tijera"),
    "tape": ("una cinta", "cinta tape"),
    "stapler": ("una engrapadora", "engrapadora grapadora"),
    "calculator": ("una calculadora", "calculadora"),
    "camera": ("una cámara", "camara"),
    "bottle": ("una botella", "botella pomo"),
    "cup": ("una taza", "taza vaso"),
    "mask": ("una mascarilla", "mascarilla"),
    "screwdriver": ("un destornillador", "destornillador"),
    "hammer": ("un martillo", "martillo"),
    "pliers": ("unos alicates", "alicates pinza"),
    "wrench": ("una llave inglesa", "llave inglesa"),
    "power outlet": None, "toothbrush": ("un cepillo de dientes", "cepillo"),
    "extension cord": ("una extensión eléctrica", "extension"),
    "speaker": ("una bocina", "bocina parlante"),
    "mouse": ("un ratón", "raton mouse"),
    "game board": ("un juego de mesa", "juego"),
    "stuffed toy": ("un peluche", "peluche"),
    "soccer": ("una pelota", "pelota balon"),
    "basketball": ("una pelota de básquet", "pelota basket"),
}
COSAS = {k: v for k, v in COSAS.items() if v}
# donde se apoyan las cosas -> como se dice
SITIOS = {
    "desk": "sobre la mesa", "dining table": "sobre la mesa", "table": "sobre la mesa", "coffee table": "sobre la mesita",
    "side table": "sobre la mesita", "nightstand": "sobre la mesita de noche", "bed": "sobre la cama",
    "couch": "en el sofá", "chair": "en la silla", "stool": "en el banquito", "bench": "en el banco",
    "cabinet/shelf": "en el mueble o estante", "sink": "junto al fregadero", "refrigerator": "junto al refrigerador",
    "carpet": "en la alfombra", "gas stove": "junto a la estufa", "induction cooker": "junto a la estufa",
    "washing machine/drying machine": "sobre la lavadora", "storage box": "en una caja", "basket": "en una canasta",
    "tray": "en una bandeja", "trolley": "en un carrito", "monitor/tv": "junto a la pantalla", "piano": "sobre el piano",
}
# objetos que dicen en que cuarto estas (pistas con su peso)
CUARTOS = {
    "en la cocina": {"refrigerator": 3, "gas stove": 3, "oven": 3, "microwave": 3, "sink": 1, "toaster": 2, "kettle": 2,
                     "induction cooker": 3, "pot": 2, "pan": 2, "coffee machine": 2, "extractor": 3, "rice cooker": 3,
                     "blender": 2, "cutting/chopping board": 2},
    "en el cuarto": {"bed": 3, "nightstand": 2, "pillow": 1},
    "en la sala": {"couch": 3, "monitor/tv": 1, "coffee table": 2, "carpet": 1},
    "en el baño": {"toilet": 4, "bathtub": 4, "toothbrush": 1, "faucet": 1, "toilet paper": 1, "urinal": 4},
    "en el carro": {"steering wheel": 4, "car": 0},
    "en la oficina": {"keyboard": 1, "mouse": 1, "monitor/tv": 1, "desk": 1, "printer": 3, "computer box": 2},
}
OTROS = {"person": "persona", "lamp": "lámpara", "monitor/tv": "pantalla", "keyboard": "teclado", "bed": "cama",
         "couch": "sofá", "chair": "silla", "desk": "mesa", "dining table": "mesa", "coffee table": "mesita",
         "side table": "mesita", "nightstand": "mesita de noche", "cabinet/shelf": "mueble o estante",
         "picture/frame": "cuadro", "plate": "plato", "bowl/basin": "tazón", "potted plant": "planta", "flower": "flor",
         "vase": "florero", "pillow": "almohada", "refrigerator": "refrigerador", "sink": "fregadero", "faucet": "grifo",
         "toilet": "inodoro", "microwave": "microondas", "oven": "horno", "mirror": "espejo", "clock": "reloj de pared",
         "carpet": "alfombra", "curtain": "cortina", "car": "carro", "dog": "perro", "cat": "gato", "fan": "ventilador",
         "air conditioner": "aire acondicionado", "trash bin can": "basurero", "storage box": "caja", "basket": "canasta",
         "stool": "banquito", "bench": "banco", "knife": "cuchillo", "fork": "tenedor", "spoon": "cuchara", "door": "puerta",
         "window": "ventana", "towel": "toalla", "tissue": "pañuelos", "toilet paper": "papel higiénico", "bread": "pan",
         "apple": "manzana", "banana": "plátano", "wine glass": "copa", "pot": "olla", "canned": "lata",
         "bicycle": "bicicleta", "motorcycle": "moto", "bus": "autobús", "truck": "camión", "suv": "camioneta",
         "van": "furgoneta", "traffic light": "semáforo", "street lights": "farola", "toy": "juguete",
         "telephone": "teléfono fijo", "printer": "impresora", "computer box": "torre de computadora", "kettle": "tetera"}

# de estas se entiende aunque digas mas ("las llaves del carro"); de las demas, "la carpeta de inmigracion" o "el libro
# de Ana" preguntan por UNA en concreto que la camara no puede distinguir: eso lo contesta tu memoria
PERSONALES = {"key", "wallet/purse", "glasses", "cell phone", "remote", "watch", "earphone", "head phone", "headphone",
              "laptop", "tablet", "backpack", "umbrella", "luggage", "wrench"}
PREGUNTA = re.compile(
    r"^(?:oye |halo |hey |y |por favor )*(?:me puedes decir |puedes decirme |quiero saber |(?:me )?(?:dime |sabes |recuerdas |te acuerdas ))?"
    r"(?:(?:en )?donde (?:estan?|quedo|quedaron|deje|puse|vi|viste|habre dejado|habre puesto|me deje|andan?)|"
    r"has visto|no encuentro|no se donde (?:estan?|deje|puse)|perdi|se me perdi(?:o|eron)|ayudame a encontrar)"
    r"(?: (?:a|por ultima vez))? (?:(mis?|los|las|el|la|unas?|unos|un)) (.+?)$")


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", t).split())


def nombre_es(n: str) -> str:
    return re.sub(r"^(una?s?|unos)\s+", "", COSAS[n][0]) if n in COSAS else OTROS.get(n, n)


def con_articulo(n: str) -> str:
    if n in COSAS:
        return COSAS[n][0]
    t = nombre_es(n)
    p = t.split()[0]
    return f"{'unos' if p.endswith('s') else 'una' if p.endswith('a') or p in ('flor', 'torre', 'moto') else 'un'} {t}"


def cosas_de(texto: str) -> set[str]:
    """"mis llaves del carro" -> {"key"}: la primera palabra manda ("la llave inglesa" gana entera)."""
    p = plano(texto)
    if p.startswith("llave inglesa"):
        return {"wrench"}
    primera = p.split()[0] if p else ""
    mas = len(p.split()) > 1
    if p.startswith("control de") or p == "control remoto":
        return {"remote"}
    return {k for k, (_, pal) in COSAS.items() if primera and primera in pal.split() and k != "wrench"
            and (not mas or k in PERSONALES)}


def ubicar(cosa: dict, todos: list[dict]) -> tuple[str, str, list[str]]:
    """(sobre que esta, en que cuarto parece ser, que hay al lado). Con reglas simples, sin inventar: si no se ve
    el mueble, no se dice."""
    x, y, w, h = cosa["caja"]
    pie = (x + w / 2, y + h * 0.9)
    debajo = []
    for o in todos:
        if o["n"] not in SITIOS or o is cosa:
            continue
        ox, oy, ow, oh = o["caja"]
        if ox - .02 <= pie[0] <= ox + ow + .02 and oy - .03 <= pie[1] <= oy + oh + .02 and ow * oh > w * h * 1.5:
            debajo.append((ow * oh, SITIOS[o["n"]]))
    sitio = min(debajo)[1] if debajo else ""
    puntos = {c: sum(p for n, p in pistas.items() if any(o["n"] == n and o["p"] >= .4 for o in todos))
              for c, pistas in CUARTOS.items()}
    cuarto, mejor = max(puntos.items(), key=lambda t: t[1])
    if mejor < 3 or list(puntos.values()).count(mejor) > 1:
        cuarto = ""
    cerca = []
    for o in sorted(todos, key=lambda o: abs(o["caja"][0] + o["caja"][2] / 2 - pie[0]) + abs(o["caja"][1] + o["caja"][3] / 2 - pie[1])):
        n = con_articulo(o["n"])
        if o is cosa or o["n"] == "person" or o["n"] in SITIOS or o["n"] == cosa["n"] or n in cerca or o["p"] < .4:
            continue
        if o["n"] not in COSAS and o["n"] not in OTROS:
            continue  # sin nombre en espanol: no se dice
        cerca.append(n)
        if len(cerca) == 2:
            break
    return sitio, cuarto, cerca


def cuando(ts: float, ahora: float | None = None) -> str:
    d, hoy = datetime.fromtimestamp(ts), datetime.fromtimestamp(ahora or time.time())
    if (hoy - d).total_seconds() < 90:
        return "hace un momento"
    hora = f"{d.hour % 12 or 12}:{d.minute:02d} {'a. m.' if d.hour < 12 else 'p. m.'}"
    if d.date() == hoy.date():
        return f"hoy a las {hora}"
    if d.date() == (hoy - timedelta(days=1)).date():
        return f"ayer a las {hora}"
    dias = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    return f"el {dias[d.weekday()]} {d.day}/{d.month} a las {hora}"


class Detector:
    """El modelo, cargado solo cuando hace falta. Se suelta de la memoria al apagarlo."""

    def __init__(self, carpeta: Path):
        self.carpeta = Path(carpeta) / "vision"
        self.sesion = None
        self.nombres: dict[int, str] = {}
        self.aviso = ""

    async def _bajar(self, c, url: str, destino: Path, que: str):
        parcial = destino.with_suffix(".parcial")
        async with c.stream("GET", url, follow_redirects=True) as r:
            r.raise_for_status()
            total, hecho = int(r.headers.get("content-length") or 0), 0
            with open(parcial, "wb") as f:
                async for t in r.aiter_bytes(1 << 18):
                    f.write(t)
                    hecho += len(t)
                    if total > 1 << 20:
                        self.aviso = f"Bajando {que}: {hecho / 2**20:.0f} de {total / 2**20:.0f} MB"
        if total and hecho != total:
            raise OSError("la descarga quedó a medias")
        os.replace(parcial, destino)

    async def preparar(self):
        if self.sesion is not None:
            return
        self.carpeta.mkdir(parents=True, exist_ok=True)
        modelo, config = self.carpeta / "objetos.onnx", self.carpeta / "objetos.json"
        if not (modelo.is_file() and config.is_file()):
            import httpx
            error = None
            async with httpx.AsyncClient(timeout=httpx.Timeout(60), headers={"User-Agent": "halo-stack"}) as c:
                for repo in REPOS:
                    base = f"https://huggingface.co/{repo}/resolve/main"
                    try:
                        await self._bajar(c, f"{base}/config.json", config, "la lista de objetos")
                        await self._bajar(c, f"{base}/onnx/model.onnx", modelo, "el reconocedor de objetos (una sola vez)")
                        log.info("[objetos] modelo %s bajado", repo)
                        error = None
                        break
                    except Exception as e:  # noqa: BLE001
                        error = e
            if error is not None:
                config.unlink(missing_ok=True)
                raise RuntimeError(f"no pude bajar el reconocedor: {error}")
        self.aviso = "Cargando el reconocedor"
        await asyncio.to_thread(self._cargar, modelo, config)
        self.aviso = ""

    def _cargar(self, modelo: Path, config: Path):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = max(2, min(4, (os.cpu_count() or 4) // 3))  # deja procesador para la voz
        self.nombres = {int(k): str(v).strip().lower() for k, v in
                        (json.loads(config.read_text(encoding="utf-8")).get("id2label") or {}).items()}
        if len(self.nombres) < 80:
            raise RuntimeError("la lista de objetos del modelo no sirve")
        self.sesion = ort.InferenceSession(str(modelo), sess_options=o, providers=["CPUExecutionProvider"])

    def soltar(self):
        self.sesion = None

    def mirar(self, jpeg: bytes) -> list[dict]:
        """[{n: nombre en ingles, p: confianza, caja: [x, y, ancho, alto] de 0 a 1}]"""
        import numpy as np
        from PIL import Image
        im = Image.open(io.BytesIO(jpeg)).convert("RGB").resize((640, 640), Image.BILINEAR)
        x = np.asarray(im, dtype=np.float32).transpose(2, 0, 1)[None] / 255.0
        salidas = {o.name: s for o, s in zip(self.sesion.get_outputs(),
                                             self.sesion.run(None, {self.sesion.get_inputs()[0].name: x}))}
        cajas, notas = salidas["pred_boxes"][0], salidas["logits"][0]
        p = 1 / (1 + np.exp(-np.clip(notas.astype(np.float32), -50, 50)))
        cual, conf = p.argmax(1), p.max(1)
        salida = []
        for i in np.argsort(-conf)[:60]:
            if conf[i] < MOSTRAR:
                break
            n = self.nombres.get(int(cual[i]), "")
            if not n or n == "none":
                continue
            cx, cy, w, h = (float(v) for v in cajas[i])
            c = [max(0., cx - w / 2), max(0., cy - h / 2), min(1., w), min(1., h)]
            if any(o["n"] == n and _encima(o["caja"], c) > .6 for o in salida):
                continue
            salida.append({"n": n, "p": round(float(conf[i]), 2), "caja": [round(v, 4) for v in c]})
        return salida


def _encima(a, b) -> float:
    x = max(0., min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    y = max(0., min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    u = a[2] * a[3] + b[2] * b[3] - x * y
    return x * y / u if u > 0 else 0.


class Objetos:
    def __init__(self, carpeta: Path, emulador=None, detector=None):
        self.carpeta = Path(carpeta)
        self.fotos = self.carpeta / "vistas"
        self.emulador = emulador
        self.detector = detector or Detector(self.carpeta)
        self._ajustes = self.carpeta / "objetos.json"
        try:
            a = json.loads(self._ajustes.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            a = {}
        self.activa, self.recordar = bool(a.get("activa")), bool(a.get("recordar", True))
        self._bd: sqlite3.Connection | None = None
        self._candado = threading.Lock()
        self._ocupado = False
        self._ultima = 0.0
        self._antes: dict[str, float] = {}   # vistos en la imagen anterior
        self.error = ""
        self.hablando = lambda: False
        self._fallo_en = 0.0

    # ------------------------------------------------------------------ ajustes
    def estado(self) -> dict:
        return {"activa": self.activa, "recordar": self.recordar, "aviso": self.detector.aviso, "error": self.error}

    async def poner(self, activa: bool | None = None, recordar: bool | None = None) -> dict:
        if activa is not None:
            self.activa = bool(activa)
        if recordar is not None:
            self.recordar = bool(recordar)
        self.error, self._fallo_en = "", 0.0
        self._ajustes.write_text(json.dumps({"activa": self.activa, "recordar": self.recordar}), encoding="utf-8")
        if not self.activa:
            self._antes = {}
            if not self._ocupado:
                self.detector.soltar()
        await self._avisar()
        return self.estado()

    async def _avisar(self):
        if self.emulador is not None:
            await self.emulador.difundir({"t": "obj_estado", **self.estado()})

    # ------------------------------------------------------------------ cada imagen
    def llego(self, jpeg: bytes, forzar: bool = False):
        """Llega una imagen de la camara: se mira si toca. No espera ni frena el video."""
        ahora = time.monotonic()
        if not self.activa or self._ocupado or (not forzar and ahora - self._ultima < CADA) or ahora < self._fallo_en:
            return None
        self._ocupado, self._ultima = True, ahora
        t = asyncio.get_running_loop().create_task(self._mirar(jpeg, forzar))
        self._tarea = t
        return t

    async def _mirar(self, jpeg: bytes, una_sola: bool = False):
        try:
            if self.detector.sesion is None:
                avisa = asyncio.create_task(self._avisar_mientras())
                try:
                    await self.detector.preparar()
                finally:
                    avisa.cancel()
                self.error = ""
                await self._avisar()
            if self.hablando() or _ram_libre_gb() < RAM_MINIMA_GB:
                return  # estas en una llamada o la PC va justa: la voz primero
            t0 = time.perf_counter()
            vistos = await asyncio.to_thread(self.detector.mirar, jpeg)
            ms = int((time.perf_counter() - t0) * 1000)
            if not self.activa:
                return
            if self.recordar:
                await asyncio.to_thread(self._anotar, vistos, jpeg, una_sola)
            if self.emulador is not None:
                await self.emulador.difundir({"t": "obj_vistos", "ms": ms, "objetos": [
                    {"nombre": nombre_es(v["n"]), "p": v["p"], "caja": v["caja"], "cosa": v["n"] in COSAS} for v in vistos]})
        except Exception as e:  # noqa: BLE001
            self.error = str(e)[:200] or e.__class__.__name__
            self.detector.aviso = ""
            self._fallo_en = time.monotonic() + 60  # se reintenta al minuto, no en cada imagen
            log.warning("[objetos] %s", self.error)
            await self._avisar()
        finally:
            self._ocupado = False
            if not self.activa:
                self.detector.soltar()

    async def _avisar_mientras(self):
        while True:
            await self._avisar()
            await asyncio.sleep(1)

    # ------------------------------------------------------------------ donde quedaron
    def _base(self) -> sqlite3.Connection:
        if self._bd is None:
            self._bd = sqlite3.connect(self.carpeta / "objetos.db", check_same_thread=False)
            self._bd.row_factory = sqlite3.Row
            self._bd.execute("create table if not exists vistos (id integer primary key, cosa text not null, sitio text, "
                             "cuarto text, cerca text, p real, primera real, ultima real, foto text)")
            self._bd.execute("create index if not exists vistos_cosa on vistos (cosa, ultima)")
            self._bd.commit()
        return self._bd

    def cerrar(self):
        """Suelta la base (al restaurar una copia se reemplaza el archivo)."""
        with self._candado:
            if self._bd is not None:
                self._bd.close()
                self._bd = None

    def _anotar(self, vistos: list[dict], jpeg: bytes, una_sola: bool = False):
        ahora = time.time()
        mejores: dict[str, dict] = {}
        for v in vistos:
            if v["n"] in COSAS and v["p"] >= RECORDAR and v["p"] > mejores.get(v["n"], {"p": 0})["p"]:
                mejores[v["n"]] = v
        seguros = {n: v for n, v in mejores.items() if una_sola or ahora - self._antes.get(n, 0) < 10}
        self._antes = {**{n: t for n, t in self._antes.items() if ahora - t < 10}, **{n: ahora for n in mejores}}
        for n, v in seguros.items():
            sitio, cuarto, cerca = ubicar(v, vistos)
            with self._candado:
                bd = self._base()
                ult = bd.execute("select * from vistos where cosa=? order by ultima desc limit 1", (n,)).fetchone()
                if ult and ahora - ult["ultima"] < MISMA_VEZ and (ult["sitio"] == sitio or not sitio) \
                        and (ult["cuarto"] == cuarto or not cuarto or not ult["cuarto"]):
                    bd.execute("update vistos set ultima=?, cuarto=?, cerca=? where id=?",
                               (ahora, cuarto or ult["cuarto"], json.dumps(cerca or json.loads(ult["cerca"] or "[]"),
                                                                         ensure_ascii=False), ult["id"]))
                    bd.commit()
                    continue
                foto = self._recorte(jpeg, v["caja"], n, ahora)
                bd.execute("insert into vistos (cosa, sitio, cuarto, cerca, p, primera, ultima, foto) values (?,?,?,?,?,?,?,?)",
                           (n, sitio, cuarto, json.dumps(cerca, ensure_ascii=False), v["p"], ahora, ahora, foto))
                sobran = bd.execute("select id, foto from vistos where (cosa=? and id not in (select id from vistos where "
                                    "cosa=? order by ultima desc limit ?)) or ultima<?",
                                    (n, n, GUARDAR_POR_COSA, ahora - DIAS * 86400)).fetchall()
                self._borrar_filas(bd, sobran)
                bd.commit()
            log.info("[objetos] %s: %s %s", nombre_es(n), sitio or "(sin mueble a la vista)", cuarto)

    def _recorte(self, jpeg: bytes, caja, n: str, ts: float) -> str:
        """Un recorte alrededor de la cosa (no la imagen entera), con la cosa marcada."""
        try:
            from PIL import Image, ImageDraw
            im = Image.open(io.BytesIO(jpeg)).convert("RGB")
            W, H = im.size
            x, y, w, h = caja[0] * W, caja[1] * H, caja[2] * W, caja[3] * H
            ImageDraw.Draw(im).rectangle([x, y, x + w, y + h], outline=(0, 180, 220), width=3)
            lado = min(max(w, h) * 4, max(W, H)) / 2
            cx, cy = x + w / 2, y + h / 2
            im = im.crop((int(max(0, cx - lado)), int(max(0, cy - lado)), int(min(W, cx + lado)), int(min(H, cy + lado))))
            im.thumbnail((420, 420))
            self.fotos.mkdir(parents=True, exist_ok=True)
            nombre = f"{int(ts * 1000)}-{re.sub('[^a-z]+', '-', n)}.jpg"
            im.save(self.fotos / nombre, "JPEG", quality=75)
            return nombre
        except Exception as e:  # noqa: BLE001
            log.warning("[objetos] sin recorte: %s", e)
            return ""

    def _borrar_filas(self, bd, filas):
        for f in filas:
            bd.execute("delete from vistos where id=?", (f["id"],))
            if f["foto"]:
                (self.fotos / Path(f["foto"]).name).unlink(missing_ok=True)

    def lista(self, limite: int = 60) -> list[dict]:
        """La ultima vez que se vio cada cosa."""
        if not (self.carpeta / "objetos.db").exists():
            return []
        with self._candado:
            filas = self._base().execute(
                "select * from vistos v where id=(select id from vistos where cosa=v.cosa order by ultima desc limit 1) "
                "order by ultima desc limit ?", (limite,)).fetchall()
        return [{"id": f["id"], "nombre": nombre_es(f["cosa"]), "donde": self._donde(f), "cuando": cuando(f["ultima"]),
                 "foto": bool(f["foto"])} for f in filas]

    @staticmethod
    def _donde(f) -> str:
        t = ", ".join(x for x in (f["sitio"], f["cuarto"]) if x)
        cerca = json.loads(f["cerca"] or "[]")
        if cerca:
            t += (", al lado de " if t else "cerca de ") + " y ".join(cerca)
        return t or "sin un mueble a la vista"

    def foto(self, id_: int) -> Path | None:
        with self._candado:
            f = self._base().execute("select foto from vistos where id=?", (id_,)).fetchone()
        p = self.fotos / Path(f["foto"]).name if f and f["foto"] else None
        return p if p and p.is_file() else None

    def olvidar(self, id_: int | None = None) -> int:
        """Borra lo anotado de una cosa (todas sus veces), o todo. Lo pide el usuario."""
        with self._candado:
            bd = self._base()
            if id_ is None:
                filas = bd.execute("select id, foto from vistos").fetchall()
            else:
                filas = bd.execute("select id, foto from vistos where cosa=(select cosa from vistos where id=?)", (id_,)).fetchall()
            self._borrar_filas(bd, filas)
            bd.commit()
        return len(filas)

    def responder(self, pregunta: str) -> str | None:
        """"¿Donde estan mis llaves?": al instante, con lo que vio. None si no es eso o nunca las vio."""
        p = re.sub(r"\b(?:por favor|halo|por ultima vez)\b", " ", plano(pregunta))
        m = PREGUNTA.match(" ".join(p.split()))
        if not m or len(p) > 90 or not (self.carpeta / "objetos.db").exists():
            return None
        cosas = cosas_de(m.group(2))
        if not cosas:
            return None
        with self._candado:
            filas = self._base().execute(
                f"select * from vistos where cosa in ({','.join('?' * len(cosas))}) order by ultima desc limit 2",
                tuple(cosas)).fetchall()
        if not filas:
            return None
        f = filas[0]
        texto = f"Vi {COSAS[f['cosa']][0]} {cuando(f['ultima'])}"
        donde = self._donde(f)
        texto += f", {donde}." if donde != "sin un mueble a la vista" else ", pero no se veía sobre qué estaban." \
            if COSAS[f["cosa"]][0].startswith(("unas", "unos")) else ", pero no se veía sobre qué estaba."
        if len(filas) > 1 and self._donde(filas[1]) not in (donde, "sin un mueble a la vista"):
            texto += f" Antes, {cuando(filas[1]['ultima'])}: {self._donde(filas[1])}."
        return texto


def _ram_libre_gb() -> float:
    try:
        import psutil
        return psutil.virtual_memory().available / 2**30
    except Exception:  # noqa: BLE001
        return 99.0

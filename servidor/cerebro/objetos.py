"""Reconocer objetos en lo que ve la camara y recordar donde quedaron ("¿donde estan mis llaves?").

Todo pasa en esta PC y ninguna imagen sale a internet. Viene apagado; se enciende en la pagina del emulador o en
Ajustes. Son dos modelos, los dos con licencia Apache 2.0:
- D-FINE (Objects365, 365 tipos de objetos): rapido, en la CPU. Ve los muebles y lo que rodea a las cosas.
- OWLv2: busca por palabras las cosas que se pierden (llaves, billetera, lentes...). En la prueba con 23 fotos encontro
  las llaves en 16 de 18; D-FINE solo, en 1. Va en la tarjeta de video si hay sitio; si no, en la CPU y mas espaciado.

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

from . import tarjeta
from .base import abrir

log = logging.getLogger("cerebro")

GRANDE = "onnx-community/dfine_x_obj365-ONNX"  # en la tarjeta de video: ve mejor y es igual de rapido
REPOS = ("onnx-community/dfine_m_obj365-ONNX", "onnx-community/dfine_s_obj365-ONNX")  # el segundo, si falta el primero
CADA = 1.5            # segundos entre imagenes (en la CPU)
CADA_GPU = 0.4
QUIETA = 2.2          # si la imagen casi no cambio, no se vuelve a mirar...
QUIETA_MAX = 3.0      # ...hasta pasados estos segundos
RESPONDIENDO = 10.0   # mientras contesta una pregunta, la tarjeta es para la respuesta
MOSTRAR = 0.35        # confianza para dibujarlo
# confianza para anotarlo; las llaves, medidas: con 0.38 sigue sin inventar en las fotos que no tienen
# (en la prueba por su casa, de 0.45 a 0.6 salian tijeras que no habia y un termostato como reloj)
RECORDAR = {"": 0.6, "key": 0.38, "wallet/purse": 0.45, "glasses": 0.45, "remote": 0.45, "earphone": 0.45, "watch": 0.45}
CERCA = 1.0             # al lado: a menos de un tamano de la cosa mas grande de las dos, y nunca al otro lado de la imagen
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
# lo demas del dia a dia: no lo conoce D-FINE; lo busca OWLv2 con estas mismas palabras en ingles
MAS_COSAS = {
    "phone charger": ("un cargador", "cargador"), "charging cable": ("un cable", "cable"),
    "power bank": ("una batería portátil", "powerbank"), "battery": ("unas pilas", "pilas pila bateria"),
    "usb flash drive": ("una memoria USB", "usb pendrive"), "game controller": ("un control de juego", "mando"),
    "pill bottle": ("un frasco de medicina", "medicina medicinas pastillas frasco medicamento"), "blister pack of pills": ("unas pastillas", "pastillas pastilla"),
    "inhaler": ("un inhalador", "inhalador"), "thermometer": ("un termómetro", "termometro"),
    "credit card": ("una tarjeta", "tarjeta tarjetas"), "passport": ("un pasaporte", "pasaporte"),
    "coins": ("unas monedas", "monedas moneda"), "banknotes": ("unos billetes", "billetes dinero efectivo"),
    "envelope": ("un sobre", "sobre carta"), "receipt": ("un recibo", "recibo factura"), "notebook": ("una libreta", "libreta cuaderno"),
    "sunglasses": ("unos lentes de sol", "gafas"), "cap": ("una gorra", "gorra"), "jacket": ("una chaqueta", "chaqueta abrigo sueter"),
    "socks": ("unas medias", "medias calcetines"), "earrings": ("unos aretes", "aretes"),
    "lighter": ("un encendedor", "encendedor fosforera mechero"), "flashlight": ("una linterna", "linterna"),
    "tape measure": ("una cinta métrica", "metro"), "padlock": ("un candado", "candado"), "utility knife": ("una cuchilla", "cuchilla cutter"),
    "drill": ("un taladro", "taladro"), "toolbox": ("una caja de herramientas", "herramientas"), "work gloves": ("unos guantes de trabajo", "guantes"),
    "hairbrush": ("un cepillo de pelo", "cepillo"), "comb": ("un peine", "peine"), "nail clipper": ("un cortaúñas", "cortaunas"),
    "razor": ("una rasuradora", "rasuradora afeitadora"), "perfume bottle": ("un perfume", "perfume colonia"), "deodorant": ("un desodorante", "desodorante"),
    "lotion bottle": ("una crema", "crema locion"), "toothpaste tube": ("una pasta de dientes", "pasta"),
    "baby bottle": ("un biberón", "biberon pomo tetero"), "pacifier": ("un chupete", "chupete bobo tete"), "diaper": ("unos pañales", "panales panal"),
    "toy car": ("un carrito de juguete", "carrito"), "lunch box": ("una lonchera", "lonchera"), "water bottle": ("una botella de agua", "termo"),
    "wall charger adapter": ("un adaptador", "adaptador"), "id badge": ("un gafete", "gafete credencial"), "barcode scanner": ("un escáner", "escaner lector"),
    "clipboard": ("una tabla con papeles", "tabla"), "cardboard box": ("una caja de cartón", "caja paquete"),
    "bag": ("una bolsa", "bolsa"), "candle": ("una vela", "vela"),
}
COSAS |= MAS_COSAS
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

# el resto de lo que nombra D-FINE, para que en la pagina nada salga en ingles
RESTO = {
    "other shoes": "zapatos", "helmet": "casco", "boat": "bote", "flag": "bandera", "boots": "botas",
    "microphone": "micrófono", "barrel/bucket": "cubeta", "sandals": "sandalias", "drum": "tambor", "wild bird": "pájaro",
    "guitar": "guitarra", "traffic cone": "cono", "cymbal": "platillo", "lifesaver": "salvavidas", "candle": "vela",
    "sailboat": "velero", "awning": "toldo", "tent": "carpa", "horse": "caballo", "power outlet": "tomacorriente",
    "hockey stick": "palo de hockey", "paddle": "remo", "pickup truck": "camioneta", "traffic sign": "señal de tránsito",
    "balloon": "globo", "tripod": "trípode", "cow": "vaca", "cake": "pastel", "dinning table": "mesa", "sheep": "oveja",
    "hanger": "percha", "blackboard/whiteboard": "pizarra", "napkin": "servilleta", "other fish": "pescado",
    "orange/tangerine": "naranja", "toiletry": "artículo de aseo", "tomato": "tomate", "lantern": "farol",
    "machinery vehicle": "maquinaria", "green vegetables": "verduras", "baseball glove": "guante de béisbol",
    "airplane": "avión", "train": "tren", "pumpkin": "calabaza", "skiboard": "esquí", "tea pot": "tetera",
    "sports car": "carro deportivo", "stop sign": "señal de pare", "dessert": "postre", "scooter": "patineta eléctrica",
    "stroller": "coche de bebé", "crane": "grúa", "lemon": "limón", "duck": "pato", "baseball bat": "bate",
    "surveillance camera": "cámara de seguridad", "jug": "jarra", "broccoli": "brócoli", "piano": "piano", "pizza": "pizza",
    "elephant": "elefante", "skateboard": "patineta", "surfboard": "tabla de surf", "skating and skiing shoes": "patines",
    "gas stove": "estufa", "donut": "dona", "bow tie": "corbatín", "carrot": "zanahoria", "kite": "cometa",
    "strawberry": "fresa", "other balls": "pelota", "shovel": "pala", "pepper": "pimiento",
    "cleaning products": "producto de limpieza", "chopsticks": "palillos", "pigeon": "paloma",
    "baseball": "pelota de béisbol", "cutting/chopping board": "tabla de cortar", "pie": "pay", "ladder": "escalera",
    "snowboard": "tabla de nieve", "cookies": "galletas", "radiator": "radiador", "fire hydrant": "hidrante",
    "zebra": "cebra", "grape": "uvas", "giraffe": "jirafa", "potato": "papa", "sausage": "salchicha",
    "tricycle": "triciclo", "violin": "violín", "egg": "huevo", "fire extinguisher": "extintor", "candy": "dulce",
    "fire truck": "camión de bomberos", "billiards": "billar", "converter": "adaptador", "bathtub": "bañera",
    "wheelchair": "silla de ruedas", "golf club": "palo de golf", "cucumber": "pepino", "cigar/cigarette": "cigarro",
    "paint brush": "brocha", "pear": "pera", "heavy truck": "camión", "hamburger": "hamburguesa", "extractor": "campana",
    "tong": "pinzas", "tennis racket": "raqueta", "american football": "balón de fútbol americano",
    "tennis": "pelota de tenis", "ship": "barco", "swing": "columpio", "coffee machine": "cafetera", "slide": "tobogán",
    "carriage": "carruaje", "onion": "cebolla", "green beans": "habichuelas", "projector": "proyector",
    "frisbee": "disco volador", "washing machine/drying machine": "lavadora", "chicken": "pollo", "watermelon": "sandía",
    "saxophone": "saxofón", "ice cream": "helado", "hot-air balloon": "globo aerostático", "cello": "violonchelo",
    "french fries": "papas fritas", "scale": "báscula", "trophy": "trofeo", "cabbage": "repollo",
    "hot dog": "perro caliente", "blender": "licuadora", "peach": "durazno", "rice": "arroz",
    "volleyball": "pelota de voleibol", "deer": "venado", "goose": "ganso", "cosmetics": "cosmético", "trumpet": "trompeta",
    "pineapple": "piña", "golf ball": "pelota de golf", "ambulance": "ambulancia", "parking meter": "parquímetro",
    "mango": "mango", "hurdle": "valla", "fishing rod": "caña de pescar", "medal": "medalla", "flute": "flauta",
    "brush": "cepillo", "penguin": "pingüino", "megaphone": "megáfono", "corn": "maíz", "lettuce": "lechuga",
    "garlic": "ajo", "swan": "cisne", "helicopter": "helicóptero", "green onion": "cebollín", "sandwich": "sándwich",
    "nuts": "nueces", "speed limit sign": "señal de velocidad", "induction cooker": "cocina de inducción",
    "broom": "escoba", "trombone": "trombón", "plum": "ciruela", "rickshaw": "bicitaxi", "goldfish": "pez",
    "kiwi fruit": "kiwi", "router/modem": "router", "poker card": "naipes", "toaster": "tostadora", "shrimp": "camarón",
    "sushi": "sushi", "cheese": "queso", "cherry": "cereza", "cd": "disco", "pasta": "pasta", "cue": "taco de billar",
    "avocado": "aguacate", "hamimelon": "melón", "flask": "frasco", "mushroom": "hongo", "soap": "jabón",
    "recorder": "grabadora", "bear": "oso", "eggplant": "berenjena", "board eraser": "borrador de pizarra",
    "coconut": "coco", "tape measure/ruler": "cinta métrica o regla", "pig": "cerdo", "showerhead": "ducha",
    "globe": "globo terráqueo", "chips": "papitas", "steak": "bistec", "crosswalk sign": "señal de cruce",
    "camel": "camello", "formula 1": "carro de carreras", "pomegranate": "granada", "dishwasher": "lavaplatos",
    "crab": "cangrejo", "hoverboard": "patineta eléctrica", "meat ball": "albóndiga", "rice cooker": "arrocera",
    "tuba": "tuba", "papaya": "papaya", "antelope": "antílope", "parrot": "loro", "seal": "foca", "butterfly": "mariposa",
    "dumbbell": "mancuerna", "donkey": "burro", "lion": "león", "urinal": "urinario", "dolphin": "delfín",
    "electric drill": "taladro", "hair dryer": "secador de pelo", "egg tart": "tartaleta", "jellyfish": "medusa",
    "treadmill": "caminadora", "grapefruit": "toronja", "mop": "trapeador", "radish": "rábano", "baozi": "pan al vapor",
    "target": "diana", "french": "pan francés", "spring rolls": "rollitos", "monkey": "mono", "rabbit": "conejo",
    "pencil case": "estuche", "yak": "yak", "red cabbage": "repollo morado", "binoculars": "binoculares",
    "asparagus": "espárragos", "barbell": "barra de pesas", "scallop": "vieira", "noddles": "fideos",
    "dumpling": "empanadilla", "oyster": "ostra", "table tennis paddle": "raqueta de ping-pong",
    "cosmetics brush/eyeliner pencil": "brocha de maquillaje", "chainsaw": "motosierra", "eraser": "borrador",
    "lobster": "langosta", "durian": "durián", "okra": "quimbombó", "lipstick": "lápiz labial",
    "cosmetics mirror": "espejo de maquillaje", "curling": "curling", "table tennis": "pelota de ping-pong",
    "tray": "bandeja",
}
# lo que ve donde no esta (un llavero le parecio un arma, con 0.82): nunca se afirma, solo sirve de "aqui hay algo"
NO_SE_AFIRMA = {"gun"}
# las palabras agregadas a OWLv2 fallan mas que las medidas (llaveros de colores salian "encendedor" con 0.52): por debajo
# de esto no se afirman; el modo entrenamiento las recoge para que las confirme Claude o el usuario
MAS_SEGURA = 0.6

# de estas se entiende aunque digas mas ("las llaves del carro"); de las demas, "la carpeta de inmigracion" o "el libro
# de Ana" preguntan por UNA en concreto que la camara no puede distinguir: eso lo contesta tu memoria
PERSONALES = {"key", "sunglasses", "phone charger", "pill bottle", "inhaler", "wallet/purse", "glasses", "cell phone", "remote", "watch", "earphone", "head phone", "headphone",
              "laptop", "tablet", "backpack", "umbrella", "luggage", "wrench"}
# de estas suele preguntar por el papel o la cuenta, no por el objeto: no se da por hecho que hable de lo que se vio
DE_PAPELES = {"notepaper", "folder", "book", "receipt", "envelope", "credit card", "banknotes", "notebook"}
MOVIBLES = {"plate", "bowl/basin", "knife", "fork", "spoon", "towel", "wine glass", "pot", "canned", "toy", "storage box", "basket",
            "keyboard", "kettle", "telephone", "tissue", "toilet paper", "vase", "pillow", "fan", "clock"}
# lo que casi no se mueve: dice como es cada parte de la casa
FIJAS = {"monitor/tv", "refrigerator", "gas stove", "oven", "microwave", "sink", "faucet", "toilet", "bathtub", "bed", "couch", "desk",
         "dining table", "dinning table", "coffee table", "side table", "nightstand", "cabinet/shelf", "mirror", "picture/frame", "lamp",
         "potted plant", "carpet", "curtain", "air conditioner", "washing machine/drying machine", "dishwasher", "coffee machine",
         "toaster", "blender", "piano", "printer", "clock", "fan", "extractor", "induction cooker", "rice cooker", "chair", "trash bin can",
         "speaker", "router/modem", "computer box"}
# preguntas sueltas en que sirve lo que vio la camara: "¿y la cosa esa de cargar el telefono?", "¿que habia en la mesa?"
SUENA_A_COSA = re.compile(
    r"\b(?:dond\w*|vist[eoa]s?|vio|viste|deje|dejad\w|dejaste|puse|puest\w|guard\w+|qued\w+|perd\w+|encuentr\w+|encontr\w+|busc(?:o|ando)|"
    r"anda(?:n|ba)?|agarr\w+|tenia|estaba[ns]?|cosas?|que (?:hay|habia) (?:en|sobre|encima)|sobre la mes\w+|en el (?:sofa|carro|cuarto|bano))\b")
PREGUNTA = re.compile(
    r"^(?:oye |halo |hey |y |por favor )*(?:me puedes decir |puedes decirme |quiero saber |(?:me )?(?:dime |sabes |recuerdas |te acuerdas ))?"
    r"(?:(?:en )?donde (?:estan?|quedo|quedaron|deje|puse|vi|viste|habre dejado|habre puesto|me deje|andan?)|"
    r"has visto|no encuentro|no se donde (?:estan?|deje|puse)|perdi|se me perdi(?:o|eron)|ayudame a encontrar)"
    r"(?: (?:a|por ultima vez))? (?:(mis?|los|las|el|la|unas?|unos|un)) (.+?)$")


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", t).split())


def _raiz(w: str) -> str:
    """"pastillas" y "pastilla", "cargar" y "cargador": el mismo comienzo."""
    return re.sub(r"(?:es|e|s)$", "", w)[:5]


MIA = "mia:"  # una cosa que el usuario (o Claude) nombro en el modo entrenamiento: "mia:cargador de celular"
VACIAS = {"de", "del", "la", "el", "los", "las", "mi", "mis", "un", "una", "para", "con"}


def es_cosa(n: str) -> bool:
    return n in COSAS or n in MOVIBLES or n.startswith(MIA)


def afirmable(n: str) -> bool:
    """Lo que el reconocedor puede dar por identificado solo: lo del dia a dia. Lo raro (un arma, una jirafa) lo confirma alguien."""
    return n in OTROS or (n in COSAS and n not in MAS_COSAS)


def cosa_de_nombre(nombre: str) -> str:
    """"llaves" es la cosa que ya existe; "llaves del carro" o "inhalador" son cosas propias."""
    pal = [w for w in plano(nombre).split() if w not in VACIAS]
    ya = cosas_de(pal[0]) if len(pal) == 1 else set()
    return next(iter(ya)) if len(ya) == 1 else MIA + nombre


def frase(n: str) -> str:
    """"unas llaves", o el nombre que le puso el usuario: "mis llaves" -> "tus llaves"."""
    if n in COSAS:
        return COSAS[n][0]
    if n in MOVIBLES:
        t = nombre_es(n)
        p = t.split()[0]
        return f"{'unos' if p.endswith('s') and p != 'tos' else 'una' if p.endswith('a') else 'un'} {t}"
    t = n[len(MIA):]
    return re.sub(r"^mi(s?)\b", r"tu\1", t, flags=re.I) if re.match(r"mis?\b", t, re.I) else f"«{t}»"


def nombre_es(n: str) -> str:
    if n.startswith(MIA):
        return n[len(MIA):]
    return re.sub(r"^(una?s?|unos)\s+", "", COSAS[n][0]) if n in COSAS else OTROS.get(n) or RESTO.get(n, n)


def con_articulo(n: str) -> str:
    if es_cosa(n):
        return frase(n)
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


def separacion(a, b, forma: float = .75) -> float:
    """Distancia entre los bordes de dos cajas, en tamanos de la mas grande (0: se tocan). forma: ancho/alto de la imagen."""
    dx = max(0., max(a[0], b[0]) - min(a[0] + a[2], b[0] + b[2])) * forma
    dy = max(0., max(a[1], b[1]) - min(a[1] + a[3], b[1] + b[3]))
    tam = max(max(a[2] * forma, a[3]), max(b[2] * forma, b[3]))
    d = (dx * dx + dy * dy) ** .5
    return d / max(tam, 1e-6) if d <= .15 else 99.


def ubicar(cosa: dict, todos: list[dict], forma: float = .75) -> tuple[str, str, list[str]]:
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
        if o is cosa or o["n"] == "person" or o["n"] in SITIOS or o["n"] == cosa["n"] or n in cerca or o["p"] < .6 \
                or o.get("sola") or separacion(cosa["caja"], o["caja"], forma) > CERCA:
            continue
        if not es_cosa(o["n"]) and o["n"] not in OTROS:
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
        self.en_gpu = False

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

    async def preparar(self, gpu: bool = False):
        if self.sesion is not None:
            return
        self.carpeta.mkdir(parents=True, exist_ok=True)
        x = "-x" if gpu else ""
        modelo, config = self.carpeta / f"objetos{x}.onnx", self.carpeta / f"objetos{x}.json"
        if not (modelo.is_file() and config.is_file()):
            import httpx
            error = None
            async with httpx.AsyncClient(timeout=httpx.Timeout(60), headers={"User-Agent": "halo-stack"}) as c:
                for repo in ((GRANDE,) if gpu else REPOS):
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
        await asyncio.to_thread(self._cargar, modelo, config, gpu)
        self.aviso = ""

    def _cargar(self, modelo: Path, config: Path, gpu: bool = False):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = max(2, min(4, (os.cpu_count() or 4) // 3))  # deja procesador para la voz
        self.nombres = {int(k): str(v).strip().lower() for k, v in
                        (json.loads(config.read_text(encoding="utf-8")).get("id2label") or {}).items()}
        if len(self.nombres) < 80:
            raise RuntimeError("la lista de objetos del modelo no sirve")
        prov = ["CPUExecutionProvider"]
        if gpu and "CUDAExecutionProvider" in ort.get_available_providers():
            tarjeta.preparar()
            prov = [("CUDAExecutionProvider", {"arena_extend_strategy": "kSameAsRequested", "gpu_mem_limit": 1100 * 2**20}), *prov]
        s = ort.InferenceSession(str(modelo), sess_options=o, providers=prov)
        s.disable_fallback()  # ver tarjeta.py
        self.en_gpu = "CUDAExecutionProvider" in s.get_providers()
        if gpu and not self.en_gpu:
            raise RuntimeError("la tarjeta de video no está disponible")  # el grande en la CPU seria muy lento
        self.sesion = s

    def soltar(self):
        self.sesion = None

    def mirar(self, jpeg: bytes, piso: float = MOSTRAR) -> list[dict]:
        """[{n: nombre en ingles, p: confianza, caja: [x, y, ancho, alto] de 0 a 1}]"""
        import numpy as np
        from PIL import Image
        im = Image.open(io.BytesIO(jpeg)).convert("RGB").resize((640, 640), Image.BILINEAR)
        x = np.asarray(im, dtype=np.float32).transpose(2, 0, 1)[None] / 255.0
        salidas = _correr(self, lambda s: {o.name: v for o, v in zip(s.get_outputs(), s.run(None, {s.get_inputs()[0].name: x}))})
        cajas, notas = salidas["pred_boxes"][0], salidas["logits"][0]
        p = 1 / (1 + np.exp(-np.clip(notas.astype(np.float32), -50, 50)))
        cual, conf = p.argmax(1), p.max(1)
        salida = []
        for i in np.argsort(-conf)[:60]:
            if conf[i] < piso:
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


class Buscador:
    """OWLv2: encuentra en la imagen lo que se le dice con palabras."""
    REPO = "https://huggingface.co/Xenova/owlv2-base-patch16-ensemble/resolve/main"
    # en estas manda sobre D-FINE (medido con las llaves); las demas las agrega
    BUSCA = {"key": ("keys", "car key"), "wallet/purse": ("wallet",), "glasses": ("eyeglasses",),
             "remote": ("remote control",), "earphone": ("earbuds",), "watch": ("wristwatch",)}
    TAMBIEN = tuple(MAS_COSAS)
    LADO = 960
    MEDIA, DESVIO = (0.48145466, 0.4578275, 0.40821073), (0.26862954, 0.26130258, 0.27577711)

    def __init__(self, carpeta: Path):
        self.carpeta = Path(carpeta) / "vision"
        self.sesion = None
        self.en_gpu = False
        self.palabras: list[tuple[str, str]] = [(c, f"a photo of {p}") for c, ps in self.BUSCA.items() for p in ps] \
            + [(c, f"a photo of {c}") for c in self.TAMBIEN]
        self._texto: dict = {}

    async def preparar(self, bajar, libre_mb: int):
        if self.sesion is not None:
            return
        import httpx
        gpu = libre_mb >= 2000
        nombre = "model_fp16.onnx" if gpu else "model_quantized.onnx"
        modelo, tok = self.carpeta / f"buscador-{'gpu' if gpu else 'cpu'}.onnx", self.carpeta / "buscador-palabras.json"
        async with httpx.AsyncClient(timeout=httpx.Timeout(60), headers={"User-Agent": "halo-stack"}) as c:
            if not tok.is_file():
                await bajar(c, f"{self.REPO}/tokenizer.json", tok, "las palabras")
            if not modelo.is_file():
                await bajar(c, f"{self.REPO}/onnx/{nombre}", modelo, "el buscador de tus cosas (una sola vez)")
        await asyncio.to_thread(self._cargar, modelo, tok, gpu)

    def _cargar(self, modelo: Path, tok: Path, gpu: bool):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        t = Tokenizer.from_file(str(tok))
        ids, mascara = np.zeros((len(self.palabras), 16), np.int64), np.zeros((len(self.palabras), 16), np.int64)
        for i, (_, frase) in enumerate(self.palabras):
            v = [x for x in t.encode(frase.lower()).ids][:16]
            ids[i, :len(v)], mascara[i, :len(v)] = v, 1
        self._texto = {"input_ids": ids, "attention_mask": mascara}
        o = ort.SessionOptions()
        o.intra_op_num_threads = max(2, min(4, (os.cpu_count() or 4) // 3))
        prov = ["CPUExecutionProvider"]
        if gpu and "CUDAExecutionProvider" in ort.get_available_providers():
            tarjeta.preparar()
            prov = [("CUDAExecutionProvider", {"arena_extend_strategy": "kSameAsRequested",
                                               "gpu_mem_limit": 1900 * 2**20}), "CPUExecutionProvider"]
        s = ort.InferenceSession(str(modelo), sess_options=o, providers=prov)
        s.disable_fallback()  # ver tarjeta.py
        self.en_gpu = "CUDAExecutionProvider" in s.get_providers()
        self.sesion = s

    def soltar(self):
        self.sesion = None

    def mirar(self, jpeg: bytes, piso: float = MOSTRAR) -> list[dict]:
        import numpy as np
        from PIL import Image
        im = Image.open(io.BytesIO(jpeg)).convert("RGB")
        W, H = im.size
        e = self.LADO / max(W, H)
        cuadro = Image.new("RGB", (self.LADO, self.LADO), (128, 128, 128))  # se rellena hasta hacerla cuadrada
        cuadro.paste(im.resize((max(1, round(W * e)), max(1, round(H * e))), Image.BICUBIC), (0, 0))
        x = (np.asarray(cuadro, np.float32) / 255 - np.array(self.MEDIA, np.float32)) / np.array(self.DESVIO, np.float32)
        x = x.transpose(2, 0, 1)[None]
        def correr(s):
            entradas = {i.name: i.type for i in s.get_inputs()}
            d = {**self._texto, "pixel_values": x.astype(np.float16) if "float16" in entradas["pixel_values"] else x}
            nombres = [o.name for o in s.get_outputs()]
            return dict(zip(nombres, s.run(None, {k: v for k, v in d.items() if k in entradas})))
        s = _correr(self, correr)
        notas, cajas = s["logits"][0].astype(np.float32), s["pred_boxes"][0].astype(np.float32)
        p = 1 / (1 + np.exp(-np.clip(notas, -50, 50)))
        cual, conf = p.argmax(1), p.max(1)
        salida, m = [], max(W, H)
        for i in np.argsort(-conf)[:80]:
            if conf[i] < piso:
                break
            n = self.palabras[int(cual[i])][0]
            cx, cy, w, h = (float(v) * m for v in cajas[i])
            x0, y0, x1, y1 = max(0., (cx - w / 2) / W), max(0., (cy - h / 2) / H), min(1., (cx + w / 2) / W), min(1., (cy + h / 2) / H)
            if x1 - x0 < .005 or y1 - y0 < .005:
                continue
            c = [x0, y0, x1 - x0, y1 - y0]
            # un llavero sale como el conjunto y como cada llave: se queda la mas segura de las que se pisan
            if any(o["n"] == n and (_encima(o["caja"], c) > .3 or _dentro(o["caja"], c) > .7) for o in salida):
                continue
            salida.append({"n": n, "p": round(float(conf[i]), 2), "caja": [round(v, 4) for v in c]})
        return salida


def _correr(modelo, hacer):
    """hacer(sesion) con la sesion de Detector o Buscador. Se usa por una referencia propia: si otro hilo la suelta
    mientras tanto, sigue viva hasta terminar. Si se cae, se suelta (no la que otro ya haya cargado)."""
    s = modelo.sesion
    if s is None:
        raise tarjeta.FalloSesion("el reconocedor no está cargado")
    try:
        return hacer(s)
    except Exception as e:
        if modelo.sesion is s:
            modelo.sesion = None
        if modelo.en_gpu:
            modelo.en_gpu = False
            tarjeta.fallo()
        raise tarjeta.FalloSesion(str(e)) from e


def _un_nombre_por_cosa(vistos: list[dict]) -> list[dict]:
    """Dos cajas casi iguales son la misma cosa con dos nombres ("mesa" y "mueble"): queda el mas seguro."""
    salida: list[dict] = []
    for v in sorted(vistos, key=lambda v: -v["p"]):
        if v["n"] == "person" or not any(o["n"] != "person" and _encima(o["caja"], v["caja"]) > .7 for o in salida):
            salida.append(v)
    return salida


def _dentro(a, b) -> float:
    """Cuanto de la caja mas chica cae dentro de la otra."""
    x = max(0., min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    y = max(0., min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return x * y / max(1e-9, min(a[2] * a[3], b[2] * b[3]))


def _encima(a, b) -> float:
    x = max(0., min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    y = max(0., min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    u = a[2] * a[3] + b[2] * b[3] - x * y
    return x * y / u if u > 0 else 0.


FOTO_CADA = 5.0          # segundos entre fotos grandes en modo entrenamiento


class Objetos:
    def __init__(self, carpeta: Path, emulador=None, detector=None, buscador=None):
        self.carpeta = Path(carpeta)
        self.fotos = self.carpeta / "vistas"
        self.emulador = emulador
        self.detector = detector or Detector(self.carpeta)
        self.buscador = buscador or (Buscador(self.carpeta) if detector is None else None)
        self._otra_foto = 0.0
        self.aprender = None  # modo entrenamiento (aprender.Aprender)
        self.casa = None      # las partes de su casa (casa.Casa)
        self._gris_busco = None
        self.papeles = None   # leer lo que muestra a la camara (papeles.Papeles)
        self.vram_libre = None  # funcion async: MB libres en la tarjeta de video
        self._busco = 0.0
        self._reviso = 0.0
        self._por_fallo = False  # algo se cargo en el procesador porque la tarjeta fallo
        self._caidas = 0         # modelos caidos seguidos, sin una imagen bien mirada en medio
        self._gris = None
        self.ultima_pregunta = lambda: 0.0  # cuando le preguntaron algo a Halo (time.monotonic)
        self._halladas: list[dict] = []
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
        self._vecinos: dict[str, float] = {}
        self._sitios: dict[str, tuple] = {}  # a donde parece que se movio cada cosa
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
        self.error, self._fallo_en, self._caidas = "", 0.0, 0
        self._ajustes.write_text(json.dumps({"activa": self.activa, "recordar": self.recordar}), encoding="utf-8")
        if not self.activa:
            self._antes = {}
            if not self._ocupado:
                self._soltar()
        await self._avisar()
        return self.estado()

    def _soltar(self):
        self.detector.soltar()
        self._halladas = []
        if self.buscador is not None:
            self.buscador.soltar()
        if self.aprender is not None and hasattr(self.aprender.huellas, "soltar"):
            self.aprender.huellas.soltar()

    async def _cabe_ahora(self) -> bool:
        """Si cargo en el procesador porque la tarjeta estaba llena (al arrancar, mientras carga el modelo local), cada dos
        minutos mira si ya hay sitio: en la tarjeta es unas 20 veces mas rapido."""
        if self._por_fallo and not tarjeta.en_reposo():
            self._por_fallo = False
            return True  # paso el reposo: se vuelve a probar la tarjeta
        if tarjeta.en_reposo():
            return False  # la tarjeta fallo hace poco: que haya MB libres no basta
        b = self.buscador
        if b is None or b.sesion is None or b.en_gpu or self.vram_libre is None or time.monotonic() - self._reviso < 120:
            return False
        self._reviso = time.monotonic()
        try:
            return int(await self.vram_libre()) >= 2900
        except Exception:  # noqa: BLE001
            return False

    async def preparar(self):
        self._reviso = time.monotonic()

        async def libres() -> int:
            if tarjeta.en_reposo():
                self._por_fallo = True
                return 0  # fallo hace poco: todo al procesador
            try:
                return int(await self.vram_libre()) if self.vram_libre is not None else 0
            except Exception:  # noqa: BLE001
                return 0
        if self.detector.sesion is None:
            libre = await libres()
            try:
                # el grande solo si despues queda sitio para el buscador, que es el que encuentra tus cosas
                await self.detector.preparar(**({"gpu": True} if libre >= 2900 else {}))
            except Exception as e:  # noqa: BLE001
                if libre < 2900:
                    raise
                if tarjeta.es_de_onnx(e):
                    tarjeta.fallo()
                log.warning("[objetos] el grande no cargo en la tarjeta (%s): sigo con el mediano", str(e)[:120])
                await self.detector.preparar()
        if self.buscador is not None and self.buscador.sesion is None:
            libre = await libres()
            if self.aprender is not None and hasattr(self.aprender.huellas, "gpu"):
                self.aprender.huellas.gpu = libre >= 2600  # cabe junto al buscador
            self.detector.aviso = "Cargando el buscador de tus cosas"
            try:
                await self.buscador.preparar(self.detector._bajar, libre)
            except Exception as e:
                if libre >= 2000 and tarjeta.es_de_onnx(e):
                    tarjeta.fallo()  # el de la tarjeta no carga: se repite con el del procesador (ver _mirar)
                    raise tarjeta.FalloSesion(str(e)) from e
                raise
            finally:
                self.detector.aviso = ""

    def reconocer(self, jpeg: bytes, piso: float = MOSTRAR) -> list[dict]:
        """Los dos modelos juntos: lo que busca OWLv2 manda sobre lo mismo visto por D-FINE."""
        vistos = self._juntar(jpeg, piso)
        for v in vistos:
            if v["n"] in NO_SE_AFIRMA or (v.get("palabra") and v["n"] in MAS_COSAS and v["p"] < MAS_SEGURA):
                v["p"] = min(v["p"], MOSTRAR - .01)
        return [v for v in vistos if v["p"] >= piso]

    def _juntar(self, jpeg: bytes, piso: float) -> list[dict]:
        vistos = self.detector.mirar(jpeg) if piso == MOSTRAR else self.detector.mirar(jpeg, piso)
        if self.buscador is None or self.buscador.sesion is None:
            return vistos
        cada = 0.9 if self.buscador.en_gpu else 9.0
        nuevo = time.monotonic() - self._busco >= cada
        if not nuevo and self._gris is not None:
            import numpy as np
            if self._gris_busco is None or float(np.abs(self._gris - self._gris_busco).mean()) > 6:
                # la camara se movio: lo que encontro antes ya no esta en ese sitio de la imagen. Ponerlo ahi hacia que
                # las llaves salieran "al lado" de cosas que estaban en otra parte
                nuevo, self._halladas = self.buscador.en_gpu, []
        if nuevo:
            self._busco, self._gris_busco = time.monotonic(), self._gris
            self._halladas = self.buscador.mirar(jpeg, *((0.2,) if piso < MOSTRAR else ()))
        busca = set(self.buscador.BUSCA)
        # lo que busca este modelo no se toma del otro: ahi se equivocaba (o no lo veia)
        otros = [v for v in vistos if v["n"] not in busca]
        salida = []
        for h in self._halladas:
            igual = next((v for v in otros if _encima(v["caja"], h["caja"]) > .6), None)
            if igual is not None:  # los dos ven algo ahi: se queda un solo nombre
                if h["n"] not in busca and (igual["p"] >= MOSTRAR or h["p"] < MAS_SEGURA) and h["p"] < igual["p"] + .3:
                    continue
                otros.remove(igual)
            salida.append({**h, "nueva": nuevo, "palabra": True})
        return _un_nombre_por_cosa(salida + otros)

    async def _avisar(self):
        if self.emulador is not None:
            await self.emulador.difundir({"t": "obj_estado", **self.estado()})

    # ------------------------------------------------------------------ cada imagen
    def llego(self, jpeg: bytes, forzar: bool = False):
        """Llega una imagen de la camara: se mira si toca. No espera ni frena el video."""
        ahora = time.monotonic()
        cada = CADA_GPU if getattr(self.detector, "en_gpu", False) else CADA
        if not self.activa or self._ocupado or (not forzar and ahora - self._ultima < cada) or ahora < self._fallo_en:
            return None
        if not forzar and ahora - self.ultima_pregunta() < RESPONDIENDO:
            return None  # esta contestando: la tarjeta y el procesador son para eso
        if not forzar and not self._cambio(jpeg, ahora):
            return None
        self._ocupado, self._ultima = True, ahora
        t = asyncio.get_running_loop().create_task(self._mirar(jpeg, forzar))
        self._tarea = t
        return t

    def _cambio(self, jpeg: bytes, ahora: float) -> bool:
        """False si la imagen es casi la misma que la ultima mirada: volver a mirarla no dice nada nuevo."""
        try:
            import numpy as np
            from PIL import Image
            im = Image.open(io.BytesIO(jpeg))
            im.draft("L", (80, 60))  # se abre ya reducida: uno o dos milisegundos
            g = np.asarray(im.convert("L").resize((40, 30)), dtype=np.float32)
        except Exception:  # noqa: BLE001
            return True
        if self._gris is not None and ahora - self._ultima < QUIETA_MAX and float(np.abs(g - self._gris).mean()) < QUIETA:
            return False
        self._gris = g
        return True

    async def _mirar(self, jpeg: bytes, una_sola: bool = False):
        otra_vez = False
        try:
            if self.hablando():
                self._soltar()  # en una llamada la tarjeta de video es para tu voz
                return
            if await self._cabe_ahora():
                self._soltar()  # se vuelve a cargar aqui abajo, ya en la tarjeta
            if self._falta():
                avisa = asyncio.create_task(self._avisar_mientras())
                try:
                    await self.preparar()
                finally:
                    avisa.cancel()
                log.info("[objetos] listos: %s", ", ".join(f"{n} en {'la tarjeta' if getattr(m, 'en_gpu', False) else 'el procesador'}"
                                                         for n, m in (("reconocedor", self.detector), ("buscador", self.buscador)) if m is not None))
                self.error = ""
                await self._avisar()
            if _ram_libre_gb() < RAM_MINIMA_GB:
                return  # la PC va justa: la voz primero
            t0 = time.perf_counter()
            if una_sola:
                self._busco = 0.0  # una foto suelta: se busca en ella, no en la anterior
            apr = self.aprender if self.aprender is not None and self.aprender.hay_aprendidas() else None
            vistos = await asyncio.to_thread(self.reconocer, jpeg, *((0.12,) if apr else ()))
            if apr:
                vistos = await asyncio.to_thread(self._con_lo_aprendido, apr, jpeg, vistos)
            if self.casa is not None:
                await asyncio.to_thread(self._en_la_casa, jpeg, vistos)
            ms = int((time.perf_counter() - t0) * 1000)
            self._caidas = 0
            if not self.activa:
                return
            if self.papeles is not None:
                self.papeles.llego(vistos, jpeg)
            if self.recordar:
                await asyncio.to_thread(self._anotar, vistos, jpeg, una_sola)
            if self.emulador is not None:
                await self.emulador.difundir({"t": "obj_vistos", "ms": ms, "donde": self.casa.actual() if self.casa is not None else "", "objetos": [
                    {"nombre": nombre_es(v["n"]), "p": v["p"], "caja": v["caja"], "cosa": es_cosa(v["n"])} for v in vistos]})
            if apr and apr.activa:
                if not una_sola and getattr(apr, "quiere_foto", False) and self.papeles is not None and time.monotonic() >= self._otra_foto:
                    self._otra_foto = time.monotonic() + FOTO_CADA
                    self._foto_buena = asyncio.get_running_loop().create_task(self._con_foto_grande(apr))
                await apr._decir()
                self._pregunta = asyncio.get_running_loop().create_task(apr.identificar())
        except Exception as e:  # noqa: BLE001
            self.error = str(e)[:200] or e.__class__.__name__
            self.detector.aviso = ""
            if isinstance(e, tarjeta.FalloSesion) and not self._caidas and tarjeta.en_reposo():
                # fallo la tarjeta: los demas modelos que esten en ella tambien van a fallar. Se sueltan todos y se mira esta misma
                # imagen con el procesador. Antes caian de uno en uno y pasaba mas de un minuto sin reconocer nada
                self._soltar()
                otra_vez = True
            # se reintenta al minuto, no en cada imagen; la primera vez que se cae un modelo, pronto: se carga de nuevo
            self._caidas = self._caidas + 1 if isinstance(e, tarjeta.FalloSesion) else 0
            self._fallo_en = time.monotonic() + (5 if self._caidas == 1 else 60)
            log.warning("[objetos] %s", self.error)
            await self._avisar()
        finally:
            self._ocupado = False
            if not self.activa:
                self._soltar()
        if otra_vez and self.activa:
            self._ocupado, self._fallo_en = True, 0.0
            await self._mirar(jpeg, una_sola)

    def _en_la_casa(self, jpeg: bytes, vistos: list[dict]):
        """En que parte de la casa esta, por la imagen entera, y lo fijo que hay en ella."""
        c = self.casa
        if self.aprender is None or not (c.recorrido or c.lista_para_usar()):
            return
        from PIL import Image

        from .aprender import _nitidez
        im = Image.open(io.BytesIO(jpeg)).convert("RGB")
        c.mirar(self.aprender.huellas.calcular([im])[0], _nitidez(im) >= 12)
        c.anotar_cosas({nombre_es(v["n"]) for v in vistos if v["p"] >= .7 and (v["n"].startswith(MIA) or v["n"] in FIJAS)})

    async def ensenar_aqui(self, nombre: str, jpeg: bytes, punto=None, caja=None) -> str:
        """ "Esto es el termostato": lo que esta en el centro de la imagen (o donde tocaron) se llama asi desde ahora."""
        nombre = re.sub(r"^(?:el|la|los|las|un|una|unos|unas) ", "", " ".join(nombre.split()), flags=re.I)

        def hacer():
            c = caja or self._caja_en(jpeg, punto or (.5, .5))
            return self.aprender.ensenar_caja(jpeg, c, nombre)
        await self.con_sesion(hacer)
        await self.aprender._decir()
        return nombre

    def _caja_en(self, jpeg: bytes, punto) -> list[float]:
        """La cosa mas chica que contiene ese punto; si el reconocedor no ve ninguna, un cuadro alrededor."""
        x, y = punto
        vs = self.detector.mirar(jpeg, .1)
        if self.buscador is not None and self.buscador.sesion is not None:
            vs = vs + self.buscador.mirar(jpeg, .1)
        dentro = [v["caja"] for v in vs if v["n"] != "person" and v["caja"][0] <= x <= v["caja"][0] + v["caja"][2]
                  and v["caja"][1] <= y <= v["caja"][1] + v["caja"][3] and .004 < v["caja"][2] * v["caja"][3] < .4]
        if dentro:
            return min(dentro, key=lambda c: c[2] * c[3])
        return [max(0., x - .2), max(0., y - .15), .4, .3]

    @staticmethod
    def _con_lo_aprendido(apr, jpeg: bytes, vistos: list[dict]) -> list[dict]:
        """Cambia el nombre generico por el aprendido, y en modo entrenamiento recoge lo que no se conoce."""
        if apr.activa:
            r = apr.mirar(jpeg, vistos, nombre_es, afirmable)
            apr.quiere_foto, mias = r["borrosas"] > 0, r["mias"]
        else:
            mias = apr.nombrar(jpeg, vistos)
        nuevas = {id(m["caja"]): m for m in mias if m["mia"] and m["quien"] != "reconocedor"}
        grupo = {id(m["caja"]): m["grupo"] for m in mias if m.get("grupo") and m.get("clara", True)}
        salida = []
        for v in vistos:
            m = nuevas.get(id(v["caja"]))
            if m:
                salida.append({"n": cosa_de_nombre(m["mia"]), "p": round(min(.99, m["parecido"]), 2), "caja": v["caja"], "grupo": m["grupo"]})
            elif v["p"] >= MOSTRAR:
                salida.append({**v, "grupo": grupo[id(v["caja"])]} if id(v["caja"]) in grupo else v)
        return salida

    def mirar_para_aprender(self, foto: bytes, zona: int | None = None, de_la_parte: bool = True) -> dict:
        """Una foto buena (del celular o de un video): recoge sus cosas para aprenderlas. No anota donde estan. zona: la parte de la casa,
        si se sabe por un video; de_la_parte: ya entro del todo en ella."""
        vs = self.detector.mirar(foto, .12)
        if self.buscador is not None and self.buscador.sesion is not None:
            vs = _un_nombre_por_cosa([{**v, "palabra": True} for v in self.buscador.mirar(foto, .2)] + [v for v in vs if v["n"] not in set(self.buscador.BUSCA)])
        if zona and de_la_parte:
            from PIL import Image
            h = self.aprender.huellas.calcular([Image.open(io.BytesIO(foto)).convert("RGB")])[0]
            self.casa.aprender_vista(zona, h, {nombre_es(v["n"]) for v in vs if v["p"] >= .7 and v["n"] in FIJAS})
        return self.aprender.mirar(foto, vs, nombre_es, afirmable, zona=zona)

    async def _con_foto_grande(self, apr):
        """En modo entrenamiento las cosas se guardan de una foto grande (unos 5 megapixeles), no del video de 640x480: se ven unas cuatro
        veces mas grandes. Se le pide al celular mientras haya algo que en el video se ve chico."""
        foto, grande = await self.papeles._foto(None)
        if not grande or not foto:
            self._otra_foto = time.monotonic() + 60  # app vieja o camara ocupada: no insistir
            return
        for _ in range(60):
            if not self._ocupado:
                break
            await asyncio.sleep(.1)
        if self._ocupado or not self.activa or not apr.activa or self.detector.sesion is None or self.hablando():
            return
        self._ocupado = True
        try:
            r = await asyncio.to_thread(self.mirar_para_aprender, foto)
            log.info("[aprender] foto grande: %d nuevas, %d mejoradas, %d conocidas", r["nuevas"], r["mejoradas"], r["conocidas"])
            await apr._decir()
        except Exception as e:  # noqa: BLE001
            log.warning("[aprender] foto grande: %s", str(e)[:150])
        finally:
            self._ocupado = False

    def _falta(self) -> bool:
        return self.detector.sesion is None or (self.buscador is not None and self.buscador.sesion is None)

    async def con_sesion(self, hacer, *args):
        """hacer(*args) en un hilo con los modelos cargados. Si uno se cae, se carga de nuevo y se repite una vez."""
        for intento in (1, 2):
            try:
                if self._falta():
                    await self.preparar()
                return await asyncio.to_thread(hacer, *args)
            except tarjeta.FalloSesion as e:
                if intento == 2:
                    raise
                log.warning("[objetos] %s: lo cargo de nuevo", str(e)[:200])

    async def _avisar_mientras(self):
        while True:
            await self._avisar()
            await asyncio.sleep(1)

    # ------------------------------------------------------------------ donde quedaron
    def _base(self) -> sqlite3.Connection:
        if self._bd is None:
            self._bd = abrir(self.carpeta / "objetos.db")
            self._bd.execute("create table if not exists vistos (id integer primary key, cosa text not null, sitio text, "
                             "cuarto text, cerca text, p real, primera real, ultima real, foto text)")
            self._bd.execute("create index if not exists vistos_cosa on vistos (cosa, ultima)")
            cols = {c[1] for c in self._bd.execute("pragma table_info(vistos)")}
            for c, t in (("grupo", "integer default 0"), ("quien", "text default ''")):  # el perfil que le da el nombre; quien lo confirmo
                if c not in cols:
                    self._bd.execute(f"alter table vistos add column {c} {t}")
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
        # solo lo de ESTA imagen, y los vecinos solo si tambien salieron en la anterior: un parpadeo no es un vecino
        vistos = [{**v, "sola": not una_sola and ahora - self._vecinos.get(v["n"], 0) > 4} for v in vistos if v.get("nueva", True)]
        self._vecinos = {v["n"]: ahora for v in vistos}
        forma = self._forma(jpeg)
        parte = self.casa.actual() if self.casa is not None else ""
        mejores: dict[str, dict] = {}
        for v in vistos:
            if es_cosa(v["n"]) and v["p"] >= RECORDAR.get(v["n"], RECORDAR[""]) and v.get("nueva", True) and v["p"] > mejores.get(v["n"], {"p": 0})["p"]:
                mejores[v["n"]] = v
        seguros = {n: v for n, v in mejores.items() if una_sola or ahora - self._antes.get(n, 0) < 25}
        self._antes = {**{n: t for n, t in self._antes.items() if ahora - t < 25}, **{n: ahora for n in mejores}}
        for n, v in seguros.items():
            sitio, cuarto, cerca = ubicar(v, vistos, forma)
            if self.casa is not None:
                cuarto = parte  # solo lo que aprendio en el recorrido: adivinar por los muebles daba "en el sofa, en el baño"
            with self._candado:
                bd = self._base()
                ult = bd.execute("select * from vistos where cosa=? order by ultima desc limit 1", (n,)).fetchone()
                # el cuarto que se vio antes solo se conserva si es el mismo rato (45 s) y el mismo mueble: si no, podia
                # decir "en la sala" de una mesa que ya era otra
                seguido = bool(ult) and ahora - ult["ultima"] < 45
                if ult and ahora - ult["ultima"] < MISMA_VEZ and (ult["sitio"] == sitio or (not sitio and seguido)) \
                        and (ult["cuarto"] == cuarto or seguido and not (cuarto and ult["cuarto"])):
                    self._sitios.pop(n, None)
                    bd.execute("update vistos set ultima=?, cuarto=?, cerca=? where id=?",
                               (ahora, cuarto or ult["cuarto"], json.dumps(cerca or (json.loads(ult["cerca"] or "[]") if ahora - ult["ultima"] < 10 else []), ensure_ascii=False), ult["id"]))
                    bd.commit()
                    continue
                if ult and seguido and not self._se_quedo(n, sitio, ahora):
                    # hace un momento estaba en otro mueble: las cosas no saltan. Era la misma taza, "en la mesa" y "en el sofa" cada segundo
                    bd.execute("update vistos set ultima=? where id=?", (ahora, ult["id"]))
                    bd.commit()
                    continue
                foto = self._recorte(jpeg, v["caja"], n, ahora)
                bd.execute("insert into vistos (cosa, sitio, cuarto, cerca, p, primera, ultima, foto, grupo, quien) values (?,?,?,?,?,?,?,?,?,?)",
                           (n, sitio, cuarto, json.dumps(cerca, ensure_ascii=False), v["p"], ahora, ahora, foto, v.get("grupo") or 0, "perfil" if n.startswith(MIA) else ""))
                sobran = bd.execute("select id, foto from vistos where (cosa=? and id not in (select id from vistos where "
                                    "cosa=? order by ultima desc limit ?)) or ultima<?",
                                    (n, n, GUARDAR_POR_COSA, ahora - DIAS * 86400)).fetchall()
                self._borrar_filas(bd, sobran)
                bd.commit()
            log.info("[objetos] %s: %s %s", nombre_es(n), sitio or "(sin mueble a la vista)", cuarto)

    def _se_quedo(self, n: str, sitio: str, ahora: float) -> bool:
        """True cuando lleva unos segundos seguidos en ese sitio nuevo."""
        s, desde, veces, ult = self._sitios.get(n, ("", 0.0, 0, 0.0))
        if s != sitio or ahora - ult > 6:
            desde, veces = ahora, 0
        self._sitios[n] = (sitio, desde, veces + 1, ahora)
        if veces + 1 >= 3 and ahora - desde >= 4:
            self._sitios.pop(n, None)
            return True
        return False

    @staticmethod
    def _forma(jpeg: bytes) -> float:
        try:
            from PIL import Image
            w, h = Image.open(io.BytesIO(jpeg)).size
            return w / h
        except Exception:  # noqa: BLE001
            return .75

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

    def ultima_hoja(self) -> float:
        """Cuando se vio la ultima hoja (el reconocedor la llama libro, papel...); 0 si ninguna."""
        from .papeles import HOJAS
        if not (self.carpeta / "objetos.db").exists():
            return 0.0
        with self._candado:
            f = self._base().execute(f"select max(ultima) from vistos where cosa in ({','.join('?' * len(HOJAS))})", tuple(HOJAS)).fetchone()
        return float(f[0] or 0)

    def era_papel(self, tipo: str, desde: float):
        """Se leyo lo que habia: ya no es "un libro", es una factura (o lo que sea)."""
        from .papeles import HOJAS
        with self._candado:
            bd = self._base()
            bd.execute(f"update vistos set cosa=? where ultima>? and cosa in ({','.join('?' * len(HOJAS))})", (MIA + tipo, desde, *HOJAS))
            bd.commit()

    def lista(self, limite: int = 60) -> list[dict]:
        """La ultima vez que se vio cada cosa. por_confirmar: el nombre es solo lo que le parecio al reconocedor."""
        if not (self.carpeta / "objetos.db").exists():
            return []
        self.tomar_nombres()
        with self._candado:
            filas = self._base().execute(
                "select * from vistos v where id=(select id from vistos where cosa=v.cosa order by ultima desc limit 1) "
                "order by ultima desc limit ?", (limite,)).fetchall()
        return [{"id": f["id"], "nombre": nombre_es(f["cosa"]), "donde": self._donde(f), "cuando": cuando(f["ultima"]),
                 "foto": bool(f["foto"]), "por_confirmar": not f["quien"]} for f in filas]

    def tomar_nombres(self):
        """El nombre lo manda el perfil: si Claude o el usuario lo corrigieron alli, aqui cambia; si no era nada, se va."""
        if self.aprender is None or not (self.carpeta / "objetos.db").exists():
            return
        with self._candado:
            filas = self._base().execute("select id, cosa, grupo, quien, foto from vistos where grupo>0").fetchall()
        sabe = self.aprender.de_quien({f["grupo"] for f in filas})
        with self._candado:
            for f in filas:
                g = sabe.get(f["grupo"])
                if f["quien"] == "tu":
                    continue
                if g is None:
                    self._bd.execute("update vistos set grupo=0 where id=?", (f["id"],))
                elif g["nada"]:
                    self._borrar_filas(self._bd, [f])
                elif g["seguro"]:
                    self._bd.execute("update vistos set cosa=?, quien=?, grupo=? where id=?", (cosa_de_nombre(g["nombre"]), g["quien"], g["grupo"], f["id"]))
            self._bd.commit()

    def corregir(self, id_: int, nombre: str = "") -> dict:
        """El usuario dice que es (o que el nombre esta bien, si va vacio). Lo aprende tambien el perfil, para no volver a fallar."""
        nombre = " ".join(re.sub(r"[^\w\s]", " ", nombre or "").split())[:40]
        with self._candado:
            f = self._base().execute("select * from vistos where id=?", (id_,)).fetchone()
        if f is None:
            raise ValueError("esa ya no está")
        n = cosa_de_nombre(nombre) if nombre else f["cosa"]
        g = (self.aprender.de_quien({f["grupo"]}).get(f["grupo"]) if self.aprender is not None and f["grupo"] else None) or {}
        if g.get("grupo"):
            self.aprender.ensenar(g["grupo"], nombre or nombre_es(n))
        with self._candado:
            self._bd.execute("update vistos set cosa=?, quien='tu' where id=? or (grupo>0 and grupo=?)", (n, id_, f["grupo"]))
            self._bd.commit()
        return {"nombre": nombre_es(n), "aprendido": bool(g.get("grupo"))}

    def revisar(self, a_fondo: bool = False) -> dict:
        """Parte de la revision (revision.py): lo que nadie confirmo no se queda para siempre."""
        self.tomar_nombres()
        ahora, partes = time.time(), self.casa.partes() if self.casa is not None else set()
        with self._candado:
            bd = self._base()
            antes = bd.execute("select count(*) from vistos").fetchone()[0]
            if a_fondo:  # de lo que solo creyo el reconocedor, queda la ultima vez de cada cosa, si estaba bastante seguro y es de hoy
                quedan = "select max(id) from vistos where quien='' and p>=.6 and ultima>? group by cosa"
                sobran = bd.execute(f"select id, foto from vistos where quien='' and id not in ({quedan})", (ahora - 86400,)).fetchall()
            else:
                sobran = bd.execute("select id, foto from vistos where quien='' and ultima<?", (ahora - 7 * 86400,)).fetchall()
            self._borrar_filas(bd, sobran)
            for f in bd.execute("select id, cuarto from vistos where cuarto!=''").fetchall():
                if f["cuarto"] not in partes:  # una parte de la casa que el usuario nunca presento
                    bd.execute("update vistos set cuarto='' where id=?", (f["id"],))
            bd.commit()
            con = {Path(f["foto"]).name for f in bd.execute("select foto from vistos where foto!=''")}
            for f in self.fotos.glob("*.jpg") if self.fotos.is_dir() else ():
                if f.name not in con and ahora - f.stat().st_mtime > 60:
                    f.unlink()
            quedan_ = bd.execute("select count(*) from vistos").fetchone()[0]
        return {"sitios_quitados": antes - quedan_, "sitios": quedan_}

    def _donde(self, f) -> str:
        # un cuarto anotado antes del recorrido era una suposicion: solo se dice si es una parte que el usuario presento
        cuarto = f["cuarto"] if self.casa is None or f["cuarto"] in self.casa.partes() else ""
        t = ", ".join(x for x in (f["sitio"], cuarto) if x)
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

    def contexto(self, pregunta: str, tope: int = 25) -> tuple[str, bool]:
        """Para una pregunta suelta ("¿y la cosa esa de cargar el telefono?"): lo que vio la camara, para que el modelo
        lo una con lo que quiere decir. (texto, si pregunta claramente por algo visto). Vacio si no suena a cosas."""
        p = plano(pregunta)
        casa, por_parte = self.casa.contexto(pregunta) if self.casa is not None else ("", False)
        if not (self.carpeta / "objetos.db").exists() or not (SUENA_A_COSA.search(p) or por_parte):
            return (casa, por_parte) if por_parte else ("", False)
        with self._candado:
            filas = self._base().execute("select * from vistos order by ultima desc limit 400").fetchall()
        porcosa: dict[str, list] = {}
        for f in filas:
            porcosa.setdefault(f["cosa"], []).append(f)
        if not porcosa:
            return casa, por_parte
        pal = {_raiz(w) for w in p.split() if len(w) > 3 and w not in VACIAS}

        def toca(c: str) -> int:
            return len(pal & {_raiz(w) for w in f"{plano(nombre_es(c))} {COSAS[c][1] if c in COSAS else ''}".split() if len(w) > 3})
        orden = sorted(porcosa, key=lambda c: (-toca(c), -porcosa[c][0]["ultima"]))
        clara = (orden[0] not in DE_PAPELES and toca(orden[0]) > 0) or bool(re.search(
            r"\b(?:has|habia[sn]?|lo|la|los|las) vist\w+|\bviste\b|\bcosas? es[ao]s?\b|\bes[ao]s? cosas?\b|que (?:hay|habia) (?:en|sobre|encima)", p))
        lineas = []
        for c in orden[:tope]:
            f, *antes = porcosa[c]
            t = f"- {frase(c)}{'' if f['quien'] else ' (sin confirmar: di que te parecio verlo)'}: {cuando(f['ultima'])}, {self._donde(f)}"
            if antes and self._donde(antes[0]) != self._donde(f):
                t += f" (antes, {cuando(antes[0]['ultima'])}: {self._donde(antes[0])})"
            lineas.append(t)
        return ("\nCosas que vio la camara de sus lentes, con la ultima vez y el sitio. Usalo solo si pregunta por un objeto fisico, "
                "aunque no lo nombre bien ('la cosa de cargar el telefono' es el cargador): di cuando y donde fue la ultima vez que lo "
                "viste, sin asegurar que siga ahi. Si ese objeto no esta aqui ni en sus recuerdos, di que no lo has visto:\n"
                + "\n".join(lineas) + casa), clara or por_parte

    def responder(self, pregunta: str) -> str | None:
        """"¿Donde estan mis llaves?": al instante, con lo que vio. None si no es eso o nunca las vio."""
        p = re.sub(r"\b(?:por favor|halo|por ultima vez)\b", " ", plano(pregunta))
        m = PREGUNTA.match(" ".join(p.split()))
        if not m or len(p) > 90 or not (self.carpeta / "objetos.db").exists():
            return None
        cosas = cosas_de(m.group(2))
        pide = {_raiz(w) for w in m.group(2).split() if w not in VACIAS}
        self.tomar_nombres()
        with self._candado:
            # las que se nombraron en el entrenamiento: "el cargador" encuentra "cargador de celular", no al reves
            propias = {f["cosa"] for f in self._base().execute("select distinct cosa from vistos where cosa like 'mia:%'")
                       if pide and pide <= {_raiz(w) for w in plano(f["cosa"][len(MIA):]).split() if w not in VACIAS}}
        # "mis llaves": tambien la "llave de auto" que nombro Claude; "las llaves del carro": solo esas, si las conoce
        cosas = propias if propias and len(pide) > 1 else propias | cosas
        if not cosas:
            return None
        with self._candado:
            filas = self._base().execute(
                f"select * from vistos where cosa in ({','.join('?' * len(cosas))}) order by ultima desc limit 2",
                tuple(cosas)).fetchall()
        if not filas:
            return None
        f = filas[0]
        texto = f"{'Vi' if f['quien'] else 'Me pareció ver'} {frase(f['cosa'])} {cuando(f['ultima'])}"
        donde = self._donde(f)
        texto += f", {donde}." if donde != "sin un mueble a la vista" else ", pero no se veía sobre qué estaban." \
            if frase(f["cosa"]).startswith(("unas", "unos", "tus")) else ", pero no se veía sobre qué estaba."
        if len(filas) > 1 and self._donde(filas[1]) not in (donde, "sin un mueble a la vista"):
            texto += f" Antes, {cuando(filas[1]['ultima'])}: {self._donde(filas[1])}."
        return texto


def _ram_libre_gb() -> float:
    try:
        import psutil
        return psutil.virtual_memory().available / 2**30
    except Exception:  # noqa: BLE001
        return 99.0

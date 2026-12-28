"""Mejora continua a bajo costo, todo dentro de memoria.db:

1. memoria_cache: una pregunta personal que ya se contesto solo con la memoria sale al instante (sin modelo) mientras
   los recuerdos de los que salio sigan vigentes y sin cambios. Nunca lo que cambia (clima, noticias, horas, saldos,
   correos, citas...).
2. metricas_modelos: intentos, aciertos, fallos, tiempos agotados y latencia de cada modelo por tipo de consulta (corta,
   larga, con herramientas), por hora; el orden de respaldo usa el puntaje de las ultimas 24 h.
3. Reflexion nocturna (solo modelos locales o de fondo, nunca la cuenta personal de Claude) sobre las ultimas
   interacciones: correcciones a una cola para revisar (no se borra nada), "no lo tengo anotado" que si estaba
   (sugiere un alias de busqueda) y busquedas en internet que no hacian falta (patron para la ruta).
4. alias_entidades: como llama el usuario a alguien o algo ("la doctora del nino") -> el nodo del grafo; solo se activa
   al repetirse con el mismo nodo y nunca contra los pares marcados como distintos.
5. ejemplos_oro: las mejores respuestas (cortas, naturales, sin listas) como ejemplo de estilo para el modelo local, con
   los datos tapados y al final de la pregunta (no cambia el comienzo fijo que el modelo ya tiene leido).

Antes de crear estas tablas por primera vez se guarda una copia .zip de la memoria en respaldos/."""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import time
import unicodedata
from datetime import datetime

import numpy as np

TABLAS = ("memoria_cache", "metricas_modelos", "interacciones", "reflexion", "patrones_router", "alias_entidades",
          "ejemplos_oro")
ESQUEMA = """
CREATE TABLE IF NOT EXISTS memoria_cache (
    id INTEGER PRIMARY KEY,
    pregunta_norm TEXT NOT NULL UNIQUE,
    embedding BLOB,                          -- e5-large normalizado, int8 (x127)
    respuesta TEXT NOT NULL,
    ids_recuerdos_fuente TEXT NOT NULL,      -- json: los recuerdos que tenia delante al contestar
    hash_fuentes TEXT NOT NULL,              -- si cambia uno, la respuesta ya no vale
    proveedor TEXT,
    creado_en REAL NOT NULL,
    usado_en REAL NOT NULL,
    usos INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS metricas_modelos (
    proveedor TEXT NOT NULL,
    modelo TEXT NOT NULL DEFAULT '',
    tipo TEXT NOT NULL,                      -- corta | larga | con_herramientas
    hora INTEGER NOT NULL,                   -- epoch // 3600
    intentos INTEGER NOT NULL DEFAULT 0,
    exitos INTEGER NOT NULL DEFAULT 0,
    fallos INTEGER NOT NULL DEFAULT 0,
    timeouts INTEGER NOT NULL DEFAULT 0,
    latencias TEXT NOT NULL DEFAULT '[]',    -- las ultimas 20 (s, primera palabra)
    latencia_p50 REAL,
    ultima_respuesta REAL,
    PRIMARY KEY (proveedor, modelo, tipo, hora)
);
CREATE TABLE IF NOT EXISTS interacciones (
    conversacion INTEGER PRIMARY KEY,        -- id en conversaciones
    ts REAL NOT NULL,
    ids_fuente TEXT NOT NULL DEFAULT '[]',
    herramientas TEXT NOT NULL DEFAULT '[]',
    web INTEGER NOT NULL DEFAULT 0,
    personal INTEGER NOT NULL DEFAULT 0,
    solo_memoria INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reflexion (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    tipo TEXT NOT NULL,                      -- correccion | falso_no_lo_tengo | web_innecesaria
    conversacion INTEGER,
    detalle TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'pendiente',
    UNIQUE (tipo, conversacion)
);
CREATE TABLE IF NOT EXISTS patrones_router (
    patron TEXT PRIMARY KEY,
    veces INTEGER NOT NULL DEFAULT 1,
    ultimo REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS alias_entidades (
    id INTEGER PRIMARY KEY,
    expresion TEXT NOT NULL UNIQUE,          -- normalizada
    entidad INTEGER NOT NULL,
    veces INTEGER NOT NULL DEFAULT 1,
    estado TEXT NOT NULL DEFAULT 'sugerido', -- sugerido | activo | conflicto
    creado REAL NOT NULL,
    usado REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ejemplos_oro (
    id INTEGER PRIMARY KEY,
    pregunta TEXT NOT NULL UNIQUE,
    hechos TEXT NOT NULL,
    respuesta TEXT NOT NULL,
    embedding BLOB,
    conversacion INTEGER,
    creado REAL NOT NULL,
    usado REAL
);
"""

SIMILITUD_CACHE = 0.94
MAX_CACHE = 500
DURA_CACHE = 7 * 86400
MAX_EJEMPLOS = 200
TOPE_EJEMPLO = 300          # caracteres por ejemplo (~85 tokens)
TOPE_NOTA_ORO = 650         # los 2 ejemplos juntos (~180 tokens)
VENTANA = 24                # horas del puntaje de modelos
NO_LO_TENGO = "no lo tengo anotado"

# lo que cambia o hay que mirar en vivo: nunca sale de la cache
NO_CACHE = re.compile(
    r"\b(clima|temperatura|llueve|lluvia|llover|pronostico|noticias?|titulares|hora|horas|que dia|fecha de hoy|"
    r"precios?|cuesta|cotiza|dolar|bolsa|acciones|bitcoin|saldo|saldos|balance|gaste|gasto|deposito|"
    r"correos?|email|mensajes?|whatsapp|discord|llamadas?|agenda|calendario|citas?|reunion|evento|"
    r"donde esta|donde estoy|ubicacion|trafico|vuelos?|paquete|envio|pedido|rastreo|resultados?|partido|marcador|"
    r"busca|buscame|investiga|internet|web|google|hoy|ahora|ahorita|ayer|manana|esta semana|este mes|"
    r"ultimo|ultima|nuevo|nueva|reciente|todavia|aun|ya)\b")
ORDEN = re.compile(r"\b(manda|mandale|envia|escribe|responde|borra|elimina|agenda|agendame|ponme|crea|cambia|llama|"
                   r"paga|compra|recuerdame|avisame|guarda|anota|apunta|olvida|corrige|actualiza)\b")
RELLENO = re.compile(r"^(?:oye|halo|hola|por favor|porfa|dime|me dices|sabes|me recuerdas|recuerdas)\s+|"
                     r"\s+(?:por favor|porfa)$")
VACIAS = frozenset("""a al como con cual cuales cuando cuanto cuantos de del donde el ella ellos en es esta este eso
esto fue la las lo los me mi mis mio nos o para por que quien quienes se sea ser si sin sobre son su sus te tengo
tiene tu tus un una uno y yo hay sabes dime""".split())
# palabras que cambian de quien o de que se habla: si difieren, nunca es la misma pregunta
DISTINGUEN = frozenset("""hijo hija hijos hijas esposa esposo mama papa madre padre hermano hermana hermanos abuelo
abuela abuelos tio tia primo prima suegro suegra cunado cunada sobrino sobrina nieto nieta novia novio jefe jefa amigo
amiga doctor doctora medico maestro maestra perro perra gato gata carro casa trabajo escuela banco seguro
enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre
nacio nacimiento cumpleanos edad anos direccion telefono correo numero nombre apellido llama llamo empresa puesto
primero primera segundo segunda mayor menor""".split())


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", t))


def clave(pregunta: str) -> str:
    t = plano(pregunta)
    for _ in range(3):
        t = RELLENO.sub("", t).strip()
    return t


def _palabras(k: str) -> set[str]:
    return {p for p in k.split() if p not in VACIAS and len(p) > 1}


def compatibles(a: str, b: str) -> bool:
    """Dos preguntas normalizadas dicen lo mismo: mismas palabras con contenido, o casi, sin cambiar de persona, mes
    ni numero ("¿cuando nacio mi hijo?" nunca es "¿cuando nacio mi esposa?")."""
    pa, pb = _palabras(a), _palabras(b)
    if pa == pb:
        return True
    distinto = pa ^ pb
    if any(p in DISTINGUEN or p.isdigit() or any(c.isdigit() for c in p) for p in distinto):
        return False
    union = pa | pb
    return bool(union) and len(pa & pb) / len(union) >= 0.5 and len(distinto) <= 2


def cacheable(pregunta: str) -> bool:
    k = clave(pregunta)
    if not 6 <= len(k) <= 160 or NO_CACHE.search(k) or ORDEN.search(k) or es_correccion(pregunta) \
            or re.search(r"\b(recuerda que|ya no|ahora (vivo|trabajo)|se llama \w+$)", k):
        return False
    with contextlib.suppress(Exception):
        from . import agente
        if agente.es_fresco(pregunta):
            return False
    return True


# ------------------------------------------------------------------ esquema y respaldo
def preparar(mem) -> str | None:
    """Crea las tablas que falten. Si falta alguna, antes guarda una copia .zip de la memoria en respaldos/ (si la
    copia falla, no se toca el esquema). Devuelve el nombre de la copia, o None si no hizo falta."""
    if getattr(mem, "_automejora_lista", False):
        return None
    with mem._lock:
        tiene = {f[0] for f in mem.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    faltan = [t for t in TABLAS if t not in tiene]
    copia = None
    if faltan and tiene & {"recuerdos"}:
        with mem._lock:
            hay = mem.db.execute("SELECT COUNT(*) FROM recuerdos").fetchone()[0]
        if hay:
            respaldos = mem.carpeta / "respaldos"
            respaldos.mkdir(exist_ok=True)
            copia = mem.exportar(respaldos / f"antes-de-automejora-{datetime.now():%Y%m%d-%H%M%S}.zip", fotos=False)
    if faltan:
        with mem._lock:
            mem.db.executescript(ESQUEMA)
    mem._automejora_lista = True
    return getattr(copia, "name", None)


def _db(mem):
    if not getattr(mem, "_automejora_lista", False):
        preparar(mem)
    return mem.db


def _a_int8(v) -> bytes:
    v = np.asarray(v, dtype=np.float32)
    v = v / (np.linalg.norm(v) + 1e-9)
    return np.clip(np.round(v * 127), -127, 127).astype(np.int8).tobytes()


def _de_int8(b) -> np.ndarray:
    v = np.frombuffer(b, dtype=np.int8).astype(np.float32) / 127.0
    return v / (np.linalg.norm(v) + 1e-9)


# ------------------------------------------------------------------ 1. cache de respuestas de la memoria
def _huella(filas: list[tuple]) -> str:
    h = hashlib.sha1()
    for id_, texto in sorted(filas):
        h.update(f"{id_}:{texto}\n".encode())
    return h.hexdigest()


def _fuentes_vigentes(db, ids: list[int]) -> list[tuple] | None:
    """(id, texto) de esos recuerdos si TODOS siguen existiendo y vigentes; None si alguno cambio de estado."""
    if not ids:
        return None
    marcas = ",".join("?" * len(ids))
    filas = list(db.execute(f"SELECT id, texto, vigente_hasta FROM recuerdos WHERE id IN ({marcas})", ids))
    if len(filas) != len(set(ids)) or any(f[2] is not None for f in filas):
        return None
    return [(f[0], f[1]) for f in filas]


async def buscar_cache(mem, pregunta: str) -> tuple[dict | None, np.ndarray | None]:
    """(respuesta guardada valida o None, vector de la pregunta para reusar en la busqueda o None).
    Primero la misma pregunta escrita igual (sin calcular nada); si no, una equivalente por significado."""
    if not cacheable(pregunta):
        return None, None
    k = clave(pregunta)
    db = _db(mem)
    with mem._lock:
        fila = db.execute("SELECT id, respuesta, ids_recuerdos_fuente, hash_fuentes, proveedor, creado_en "
                          "FROM memoria_cache WHERE pregunta_norm=?", (k,)).fetchone()
    vec = None
    sim = 1.0
    if fila is None:
        with contextlib.suppress(Exception):
            m = await mem.emb.vectores([pregunta], consulta=True)
            vec = m[0] if m is not None else None
        if vec is None:
            return None, None
        with mem._lock:
            filas = list(db.execute("SELECT id, pregunta_norm, embedding FROM memoria_cache WHERE embedding IS NOT NULL"))
        mejor, mejor_sim = None, 0.0
        if filas:
            mat = np.stack([_de_int8(f[2]) for f in filas if len(f[2]) == len(vec)] or [np.zeros(len(vec))])
            validas = [f for f in filas if len(f[2]) == len(vec)]
            if validas:
                sims = mat @ vec.astype(np.float32)
                for i in np.argsort(-sims)[:3]:
                    if sims[i] >= SIMILITUD_CACHE and compatibles(k, validas[i][1]):
                        mejor, mejor_sim = validas[i][0], float(sims[i])
                        break
        if mejor is None:
            return None, vec
        sim = mejor_sim
        with mem._lock:
            fila = db.execute("SELECT id, respuesta, ids_recuerdos_fuente, hash_fuentes, proveedor, creado_en "
                              "FROM memoria_cache WHERE id=?", (mejor,)).fetchone()
        if fila is None:
            return None, vec
    id_, respuesta, ids_json, huella, proveedor, creado = fila
    with mem._lock:
        fuentes = _fuentes_vigentes(db, json.loads(ids_json))
        if fuentes is None or _huella(fuentes) != huella or time.time() - creado > DURA_CACHE:
            db.execute("DELETE FROM memoria_cache WHERE id=?", (id_,))  # la respuesta (no un recuerdo) ya no vale
            return None, vec
        db.execute("UPDATE memoria_cache SET usado_en=?, usos=usos+1 WHERE id=?", (time.time(), id_))
    return {"texto": respuesta, "proveedor": proveedor or "", "similitud": round(sim, 3)}, vec


def guardar_cache(mem, pregunta: str, respuesta: str, ids: list[int], vec=None, proveedor: str = "") -> bool:
    respuesta = (respuesta or "").strip()
    ids = [int(i) for i in dict.fromkeys(ids or [])]
    if (not cacheable(pregunta) or not ids or not respuesta or len(respuesta) > 1200
            or NO_LO_TENGO in plano(respuesta) or "(ojo" in respuesta.lower()):
        return False
    db = _db(mem)
    ahora = time.time()
    with mem._lock:
        fuentes = _fuentes_vigentes(db, ids)
        if fuentes is None:
            return False
        db.execute("INSERT INTO memoria_cache (pregunta_norm, embedding, respuesta, ids_recuerdos_fuente, hash_fuentes, "
                   "proveedor, creado_en, usado_en) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(pregunta_norm) DO UPDATE SET "
                   "embedding=excluded.embedding, respuesta=excluded.respuesta, "
                   "ids_recuerdos_fuente=excluded.ids_recuerdos_fuente, hash_fuentes=excluded.hash_fuentes, "
                   "proveedor=excluded.proveedor, creado_en=excluded.creado_en, usado_en=excluded.usado_en",
                   (clave(pregunta), _a_int8(vec) if vec is not None else None, respuesta, json.dumps(ids),
                    _huella(fuentes), proveedor, ahora, ahora))
        db.execute("DELETE FROM memoria_cache WHERE id NOT IN (SELECT id FROM memoria_cache ORDER BY usado_en DESC "
                   "LIMIT ?)", (MAX_CACHE,))
    return True


def vaciar_cache(mem) -> int:
    with mem._lock:
        return _db(mem).execute("DELETE FROM memoria_cache").rowcount


# ------------------------------------------------------------------ 2. metricas de modelos
def tipo_consulta(usa_herramientas: bool, tokens: int) -> str:
    return "con_herramientas" if usa_herramientas else ("larga" if tokens > 3000 else "corta")


def anotar_modelo(mem, proveedor: str, modelo: str, tipo: str, ok: bool, timeout: bool = False,
                  latencia_s: float | None = None, ahora: float | None = None):
    ahora = ahora or time.time()
    hora = int(ahora // 3600)
    db = _db(mem)
    with mem._lock:
        f = db.execute("SELECT latencias FROM metricas_modelos WHERE proveedor=? AND modelo=? AND tipo=? AND hora=?",
                       (proveedor, modelo or "", tipo, hora)).fetchone()
        lat = json.loads(f[0]) if f else []
        if ok and latencia_s is not None:
            lat = (lat + [round(float(latencia_s), 2)])[-20:]
        p50 = float(np.median(lat)) if lat else None
        db.execute("INSERT INTO metricas_modelos (proveedor, modelo, tipo, hora, intentos, exitos, fallos, timeouts, "
                   "latencias, latencia_p50, ultima_respuesta) VALUES (?,?,?,?,1,?,?,?,?,?,?) "
                   "ON CONFLICT(proveedor, modelo, tipo, hora) DO UPDATE SET intentos=intentos+1, "
                   "exitos=exitos+excluded.exitos, fallos=fallos+excluded.fallos, timeouts=timeouts+excluded.timeouts, "
                   "latencias=excluded.latencias, latencia_p50=excluded.latencia_p50, "
                   "ultima_respuesta=COALESCE(excluded.ultima_respuesta, ultima_respuesta)",
                   (proveedor, modelo or "", tipo, hora, int(ok), int(not ok), int(timeout), json.dumps(lat), p50,
                    ahora if ok else None))


def resumen_24h(mem, tipo: str, ahora: float | None = None) -> dict[str, dict]:
    """Por proveedor (todos sus modelos juntos): intentos, exitos, fallos, timeouts y p50 de las ultimas 24 h."""
    desde = int((ahora or time.time()) // 3600) - VENTANA + 1
    out: dict[str, dict] = {}
    with mem._lock:
        filas = list(_db(mem).execute("SELECT proveedor, intentos, exitos, fallos, timeouts, latencias "
                                      "FROM metricas_modelos WHERE tipo=? AND hora>=?", (tipo, desde)))
    for prov, n, ok, mal, to, lat in filas:
        d = out.setdefault(prov, {"intentos": 0, "exitos": 0, "fallos": 0, "timeouts": 0, "lat": []})
        d["intentos"] += n
        d["exitos"] += ok
        d["fallos"] += mal
        d["timeouts"] += to
        d["lat"] += json.loads(lat)
    for d in out.values():
        lat = d.pop("lat", [])
        d["latencia_p50"] = float(np.median(lat)) if lat else None
    return out


def puntaje(d: dict, total: int, c: float = 0.15) -> float:
    """UCB suave: acierto con prior (1 de 2) + exploracion pequena - latencia - tiempos agotados."""
    n = d.get("intentos", 0)
    acierto = (d.get("exitos", 0) + 1) / (n + 2)
    explora = c * math.sqrt(math.log(total + 1) / (n + 1))
    lat = d.get("latencia_p50")
    castigo = min((lat if lat is not None else 6.0) / 20.0, 0.5)
    return acierto + explora - castigo - 0.1 * d.get("timeouts", 0) / (n + 1)


def ordenar(mem, lista: list[str], tipo: str, movible) -> list[str]:
    """Reordena solo los `movible(nombre)` entre sus mismos lugares (las cuentas Claude y el local no se mueven).
    Sin datos suficientes (menos de 2 con 3 intentos en 24 h) no cambia nada."""
    from . import selector
    try:
        res = resumen_24h(mem, tipo)
    except Exception:  # noqa: BLE001
        return lista
    return selector.ordenar_por_metricas(lista, res, movible, puntaje)


# ------------------------------------------------------------------ interacciones (para la reflexion)
def anotar_interaccion(mem, conversacion: int, ids_fuente: list[int], herramientas: list[str], web: bool,
                       personal: bool, solo_memoria: bool):
    if not conversacion:
        return
    with mem._lock:
        _db(mem).execute("INSERT OR REPLACE INTO interacciones (conversacion, ts, ids_fuente, herramientas, web, personal, "
                         "solo_memoria) VALUES (?,?,?,?,?,?,?)",
                         (int(conversacion), time.time(), json.dumps([int(i) for i in ids_fuente][:12]),
                          json.dumps(list(dict.fromkeys(herramientas))[:12]), int(bool(web)), int(bool(personal)),
                          int(bool(solo_memoria))))


def _ultimas(mem, n: int) -> list[dict]:
    with mem._lock:
        filas = [dict(zip(("id", "ts", "origen", "pregunta", "respuesta", "ids_fuente", "herramientas", "web",
                           "personal", "solo_memoria"), f)) for f in _db(mem).execute(
            "SELECT c.id, c.ts, c.origen, c.pregunta, c.respuesta, i.ids_fuente, i.herramientas, i.web, i.personal, "
            "i.solo_memoria FROM conversaciones c LEFT JOIN interacciones i ON i.conversacion=c.id "
            "WHERE c.origen NOT IN ('examen','investigacion','automatico') ORDER BY c.id DESC LIMIT ?", (n,))]
    for f in filas:
        f["ids_fuente"] = json.loads(f["ids_fuente"] or "[]")
        f["herramientas"] = json.loads(f["herramientas"] or "[]")
    return filas[::-1]  # de la mas vieja a la mas nueva


def es_correccion(texto: str) -> bool:
    from .lecciones import QUEJA
    p = plano(texto)
    return bool(QUEJA.search(texto) or re.search(r"\b(correccion|corrige|en realidad|no es asi|esta mal|"
                                                  r"te equivocaste|eso no es|no era)\b", p))


def _cola(mem, tipo: str, conversacion: int, detalle: dict) -> bool:
    with mem._lock:
        return bool(_db(mem).execute("INSERT OR IGNORE INTO reflexion (ts, tipo, conversacion, detalle) "
                                     "VALUES (?,?,?,?)", (time.time(), tipo, conversacion,
                                                          json.dumps(detalle, ensure_ascii=False))).rowcount)


def patron_de(pregunta: str) -> str:
    """Lo esencial de la pregunta para reconocer la misma clase otra vez (palabras con contenido, en orden)."""
    return " ".join(p for p in clave(pregunta).split() if p not in VACIAS)[:80]


def anotar_patron(mem, pregunta: str) -> str | None:
    pat = patron_de(pregunta)
    if not pat:
        return None
    with mem._lock:
        _db(mem).execute("INSERT INTO patrones_router (patron, veces, ultimo) VALUES (?,1,?) ON CONFLICT(patron) DO "
                         "UPDATE SET veces=veces+1, ultimo=excluded.ultimo", (pat, time.time()))
    return pat


def evitar_web(mem, pregunta: str, minimo: int = 2) -> bool:
    """Esta clase de pregunta personal se busco en internet sin hacer falta varias veces: va con la memoria."""
    pat = patron_de(pregunta)
    if not pat:
        return False
    with contextlib.suppress(Exception):
        with mem._lock:
            f = _db(mem).execute("SELECT veces FROM patrones_router WHERE patron=?", (pat,)).fetchone()
        return bool(f and f[0] >= minimo)
    return False


# ------------------------------------------------------------------ 4. alias de entidades
POSESIVO = re.compile(r"\b((?:el|la|los|las) \w+ de (?:mi|mis) \w+|(?:mi|mis) \w+(?: \w+)?)\b")
_ALIAS_RAM: dict[int, tuple[float, dict[str, int]]] = {}


def expresiones(pregunta: str) -> list[str]:
    """"la doctora de mi hijo", "mi jefe": como nombra el usuario a alguien sin decir su nombre."""
    out = []
    for m in POSESIVO.finditer(clave(pregunta)):
        e = m.group(1)
        palabras = e.split()
        while palabras and palabras[-1] in VACIAS:
            palabras.pop()
        if len(palabras) >= 2 and palabras[-1] not in VACIAS:
            out.append(" ".join(palabras))
    return list(dict.fromkeys(out))


def proponer_alias(mem, expresion: str, entidad: int) -> str:
    """Suma una vez la expresion -> entidad. Devuelve el estado: sugerido, listo (2+ veces, falta confirmar),
    conflicto (otra entidad) o rechazado (es el nombre de otra entidad o choca con un par marcado como distinto)."""
    from .conocimiento import normalizar
    e = normalizar(expresion)
    grafo = mem.grafo
    db = _db(mem)
    with mem._lock:
        fila = db.execute("SELECT clave FROM entidades WHERE id=?", (entidad,)).fetchone()
        if fila is None:
            return "rechazado"
        clave_ent = fila[0]
        if e == clave_ent or db.execute("SELECT 1 FROM entidades WHERE clave=?", (e,)).fetchone():
            return "rechazado"  # ya es el nombre de alguien: no se duplica
    if any(e in par and clave_ent in par for par in grafo.no_unir()):
        return "rechazado"
    ahora = time.time()
    with mem._lock:
        f = db.execute("SELECT entidad, veces, estado FROM alias_entidades WHERE expresion=?", (e,)).fetchone()
        if f is None:
            db.execute("INSERT INTO alias_entidades (expresion, entidad, creado, usado) VALUES (?,?,?,?)",
                       (e, entidad, ahora, ahora))
            return "sugerido"
        if f[0] != entidad:
            db.execute("UPDATE alias_entidades SET estado='conflicto', usado=? WHERE expresion=?", (ahora, e))
            _ALIAS_RAM.pop(id(mem), None)
            return "conflicto"
        if f[2] == "conflicto":
            return "conflicto"
        db.execute("UPDATE alias_entidades SET veces=veces+1, usado=? WHERE expresion=?", (ahora, e))
        return "activo" if f[2] == "activo" else ("listo" if f[1] + 1 >= 2 else "sugerido")


def activar_alias(mem, expresion: str) -> bool:
    from .conocimiento import normalizar
    with mem._lock:
        n = _db(mem).execute("UPDATE alias_entidades SET estado='activo' WHERE expresion=? AND estado!='conflicto'",
                             (normalizar(expresion),)).rowcount
    _ALIAS_RAM.pop(id(mem), None)
    return bool(n)


def alias_activos(mem) -> dict[str, int]:
    ahora = time.monotonic()
    t, d = _ALIAS_RAM.get(id(mem), (0.0, {}))
    if ahora - t < 60 and t:
        return d
    d = {}
    if not getattr(mem, "_automejora_lista", False):
        return d  # sin tablas aun (se crean al arrancar): aqui no se crean, se esta leyendo en plena busqueda
    with contextlib.suppress(Exception):
        # con la conexion de solo lectura (la busqueda ya la tiene tomada): sin cruzar candados con las escrituras
        with mem._lock_lectura:
            d = dict(mem.db_lectura.execute("SELECT expresion, entidad FROM alias_entidades WHERE estado='activo'"))
    _ALIAS_RAM[id(mem)] = (ahora, d)
    return d


def entidades_por_alias(mem, texto: str) -> list[int]:
    """Entidades nombradas por un alias activo en el texto (para las semillas del recorrido del grafo)."""
    d = alias_activos(mem)
    if not d:
        return []
    from .conocimiento import normalizar
    t = f" {normalizar(texto)} "
    return list(dict.fromkeys(eid for e, eid in d.items() if f" {e} " in t))


# ------------------------------------------------------------------ 5. ejemplos de oro
BUEN_ESPANOL = re.compile(r"\b(el|la|los|las|de|en|es|que|tu|su|y|con|se)\b", re.I)


def respuesta_de_oro(respuesta: str) -> bool:
    r = (respuesta or "").strip()
    return (15 <= len(r) <= TOPE_EJEMPLO and "**" not in r and "\n" not in r and not re.search(r"(^|\s)[-*•]\s", r)
            and not re.search(r"\b\d+[.)]\s", r) and NO_LO_TENGO not in plano(r) and "(ojo" not in r.lower()
            and len(BUEN_ESPANOL.findall(r)) >= 1 and not r.lower().startswith(("lo siento", "perdona", "error")))


def tapar_datos(texto: str) -> str:
    """Solo queda el estilo: nombres propios, numeros y fechas -> [dato] (asi un ejemplo nunca presta sus datos)."""
    t = re.sub(r"\b\d[\d/.,:-]*\b", "[dato]", texto)
    palabras = t.split(" ")
    out = []
    for i, w in enumerate(palabras):
        limpio = w.strip("¿¡.,;:!?\"'()")
        inicio = i == 0 or palabras[i - 1].endswith((".", "!", "?"))
        if limpio[:1].isupper() and not inicio and limpio.lower() not in ("ee", "uu"):
            w = w.replace(limpio, "[dato]")
        out.append(w)
    return re.sub(r"(\[dato\]\s*){2,}", "[dato] ", " ".join(out)).strip()


def guardar_ejemplo(mem, pregunta: str, hechos: list[str], respuesta: str, vec=None, conversacion: int | None = None):
    hechos_txt = " | ".join(h.strip()[:160] for h in hechos[:3] if h.strip())
    with mem._lock:
        db = _db(mem)
        db.execute("INSERT OR IGNORE INTO ejemplos_oro (pregunta, hechos, respuesta, embedding, conversacion, creado) "
                   "VALUES (?,?,?,?,?,?)", (pregunta.strip()[:200], hechos_txt, respuesta.strip(),
                                            _a_int8(vec) if vec is not None else None, conversacion, time.time()))
        db.execute("DELETE FROM ejemplos_oro WHERE id NOT IN (SELECT id FROM ejemplos_oro ORDER BY "
                   "COALESCE(usado, creado) DESC LIMIT ?)", (MAX_EJEMPLOS,))


def ejemplos_parecidos(mem, vec, pregunta: str = "", k: int = 2) -> list[dict]:
    if vec is None:
        return []
    with contextlib.suppress(Exception):
        with mem._lock:
            filas = list(_db(mem).execute("SELECT id, pregunta, hechos, respuesta, embedding FROM ejemplos_oro "
                                          "WHERE embedding IS NOT NULL"))
        filas = [f for f in filas if len(f[4]) == len(vec) and clave(f[1]) != clave(pregunta)]
        if not filas:
            return []
        sims = np.stack([_de_int8(f[4]) for f in filas]) @ np.asarray(vec, dtype=np.float32)
        elegidos = [filas[i] for i in np.argsort(-sims)[:k]]
        with mem._lock:
            mem.db.executemany("UPDATE ejemplos_oro SET usado=? WHERE id=?", [(time.time(), f[0]) for f in elegidos])
        return [{"pregunta": f[1], "hechos": f[2], "respuesta": f[3]} for f in elegidos]
    return []


def nota_ejemplos(ejemplos: list[dict]) -> str:
    """Para el final de la pregunta (parte variable): estilo, nunca datos."""
    if not ejemplos:
        return ""
    partes = []
    for e in ejemplos:
        bloque = (f"P: {tapar_datos(e['pregunta'])}\nDatos: {tapar_datos(e['hechos'])[:140]}\n"
                  f"R: {tapar_datos(e['respuesta'])}")
        if sum(len(p) for p in partes) + len(bloque) > TOPE_NOTA_ORO:
            break
        partes.append(bloque)
    if not partes:
        return ""
    return ("Ejemplos de como contestar (solo el estilo: corto, natural, sin listas; los datos de esta pregunta son "
            "los de arriba):\n" + "\n\n".join(partes))


# ------------------------------------------------------------------ 3. reflexion nocturna
async def reflexionar(mem, juez=None, puede=None, n: int = 15) -> dict:
    """Sobre las ultimas `n` interacciones reales. `juez(prompt)->str` es un modelo local o de fondo (nunca la cuenta
    personal de Claude); sin juez, solo las reglas. `puede()` False (poca RAM o una llamada) -> se para ahi.
    Nunca borra ni cambia recuerdos: deja cola para revisar, sugiere alias y anota patrones."""
    rep = {"revisadas": 0, "correcciones": 0, "falsos_no_lo_tengo": 0, "web_innecesaria": 0, "alias_sugeridos": 0,
           "alias_activados": 0, "ejemplos_oro": 0, "pausada": False}
    filas = _ultimas(mem, n + 1)
    corregidas = {filas[i]["id"] for i in range(len(filas) - 1) if es_correccion(filas[i + 1]["pregunta"])}
    for i, f in enumerate(filas[:n] if len(filas) > n else filas):
        if puede is not None and not puede():
            rep["pausada"] = True
            break
        rep["revisadas"] += 1
        siguiente = filas[i + 1] if i + 1 < len(filas) else None
        # a) te corrigio justo despues: a la cola para revisar (no se borra nada)
        if f["id"] in corregidas and siguiente is not None:
            if _cola(mem, "correccion", f["id"], {"pregunta": f["pregunta"][:300], "respuesta": f["respuesta"][:300],
                                                  "correccion": siguiente["pregunta"][:300]}):
                rep["correcciones"] += 1
        # b) dijo "no lo tengo anotado" pero un recuerdo vigente lo contesta: sugerir enlace de busqueda
        if NO_LO_TENGO in plano(f["respuesta"]) and f["id"] not in corregidas:
            with contextlib.suppress(Exception):
                recs, _ = await mem.buscar_hibrido(f["pregunta"], k=3)
                # con juez (modelo local) basta un recuerdo que se parezca; sin juez, solo si se parece mucho
                buenos = [r for r in recs if r.get("vigente_hasta") is None
                          and (juez is not None or r.get("similitud", 0) >= 0.5)]
                if buenos and (juez is None or await _juez_si(juez, (
                        f"Pregunta: {f['pregunta']}\nNota guardada: {buenos[0]['texto']}\n"
                        "¿La nota contesta la pregunta? Responde solo SI o NO."))):
                    if _cola(mem, "falso_no_lo_tengo", f["id"], {"pregunta": f["pregunta"][:300],
                                                                 "recuerdo": buenos[0]["id"]}):
                        rep["falsos_no_lo_tengo"] += 1
                    ents = [e for e in mem.grafo.en_texto(buenos[0]["texto"], parciales=False)
                            if e != mem.grafo.id_usuario()]
                    for expr in expresiones(f["pregunta"]):
                        if len(ents) == 1 and proponer_alias(mem, expr, ents[0]) != "rechazado":
                            rep["alias_sugeridos"] += 1
        # c) pregunta personal que salio a internet sin hacer falta (la memoria ya la tenia)
        if f.get("web") and f.get("personal") and f["ids_fuente"] and f["id"] not in corregidas:
            with contextlib.suppress(Exception):
                with mem._lock:
                    fuentes = _fuentes_vigentes(mem.db, f["ids_fuente"][:3]) or []
                if fuentes and _cola(mem, "web_innecesaria", f["id"], {"pregunta": f["pregunta"][:300]}):
                    anotar_patron(mem, f["pregunta"])
                    rep["web_innecesaria"] += 1
        # d) alias: "mi jefe" contestado con un solo nombre que esta en sus recuerdos, varias veces igual
        if (f.get("solo_memoria") or f.get("personal")) and f["id"] not in corregidas \
                and NO_LO_TENGO not in plano(f["respuesta"]):
            with contextlib.suppress(Exception):
                ents = [e for e in mem.grafo.en_texto(f["respuesta"], parciales=False)]
                with mem._lock:
                    de_fuentes = {x[0] for x in mem.db.execute(
                        f"SELECT DISTINCT entidad FROM menciones WHERE recuerdo IN "
                        f"({','.join('?' * len(f['ids_fuente']))})", f["ids_fuente"])} if f["ids_fuente"] else set()
                ents = [e for e in ents if e in de_fuentes and e != mem.grafo.id_usuario()]
                for expr in expresiones(f["pregunta"]):
                    if len(ents) != 1:
                        break
                    estado = proponer_alias(mem, expr, ents[0])
                    if estado == "sugerido":
                        rep["alias_sugeridos"] += 1
                    elif estado == "listo":
                        with mem._lock:
                            nombre = (mem.db.execute("SELECT nombre FROM entidades WHERE id=?", (ents[0],))
                                      .fetchone() or [""])[0]
                        if juez is None or await _juez_si(juez, (
                                f"Cuando el usuario dice \"{expr}\", ¿se refiere a {nombre or 'esa persona o cosa'}? "
                                f"Pregunta: {f['pregunta']}\nRespuesta: {f['respuesta'][:300]}\nResponde solo SI o NO.")):
                            if activar_alias(mem, expr):
                                rep["alias_activados"] += 1
        # e) ejemplo de oro: corta, natural, sin listas, de su memoria y sin correccion despues
        if (f.get("solo_memoria") and f["id"] not in corregidas and respuesta_de_oro(f["respuesta"])
                and f["ids_fuente"]):
            with contextlib.suppress(Exception):
                with mem._lock:
                    hechos = [x[1] for x in _fuentes_vigentes(mem.db, f["ids_fuente"][:3]) or []]
                if hechos and (juez is None or await _juez_si(juez, (
                        f"Pregunta: {f['pregunta']}\nRespuesta: {f['respuesta']}\n¿Es una respuesta clara, concisa y "
                        "en espanol natural? Responde solo SI o NO."))):
                    m = await mem.emb.vectores([f["pregunta"]], consulta=True)
                    guardar_ejemplo(mem, f["pregunta"], hechos, f["respuesta"], m[0] if m is not None else None, f["id"])
                    rep["ejemplos_oro"] += 1
    return rep


async def _juez_si(juez, prompt: str) -> bool:
    try:
        r = await juez(prompt)
    except Exception:  # noqa: BLE001 - sin modelo de fondo: no se activa nada (queda sugerido)
        return False
    return plano(str(r)).startswith("si")


def limpiar(mem, ahora: float | None = None) -> dict:
    """Lo viejo de la cache y de las metricas (nada de esto es un recuerdo)."""
    ahora = ahora or time.time()
    with mem._lock:
        db = _db(mem)
        c = db.execute("DELETE FROM memoria_cache WHERE creado_en < ?", (ahora - DURA_CACHE,)).rowcount
        m = db.execute("DELETE FROM metricas_modelos WHERE hora < ?", (int(ahora // 3600) - 7 * 24,)).rowcount
        i = db.execute("DELETE FROM interacciones WHERE ts < ?", (ahora - 30 * 86400,)).rowcount
    return {"cache": c, "metricas": m, "interacciones": i}


def estado(mem) -> dict:
    with mem._lock:
        db = _db(mem)
        cuenta = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLAS}  # noqa: S608
        cuenta["alias_activos"] = db.execute("SELECT COUNT(*) FROM alias_entidades WHERE estado='activo'").fetchone()[0]
        cuenta["reflexion_pendiente"] = db.execute(
            "SELECT COUNT(*) FROM reflexion WHERE estado='pendiente'").fetchone()[0]
    return cuenta


async def noche(mem, asistente, espera_max: float = 1800) -> dict:
    """La parte nocturna: espera RAM libre y que no estes en una llamada (hasta 30 min), luego reflexiona con el
    modelo local (nunca la nube personal) y limpia lo viejo."""
    import asyncio

    from .memoria import SIN_PERSONAL
    SIN_PERSONAL.set(True)
    puede = getattr(asistente, "_hay_ram_para_fondo", None) or (lambda: True)
    hasta = time.monotonic() + espera_max
    while not puede():
        if time.monotonic() > hasta:
            return {"pausada": True, "motivo": "poca RAM o llamada"}
        await asyncio.sleep(60)

    async def juez(prompt: str) -> str:
        return await asistente.completar(prompt, 5, solo_local=True)

    rep = await reflexionar(mem, juez=juez, puede=puede)
    rep["limpieza"] = limpiar(mem)
    return rep

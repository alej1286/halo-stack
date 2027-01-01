"""Entrenar el oido (Whisper) con TU voz, en esta PC.

1. Guion: frases que de verdad dices (tus nombres, lugares, tramites, frases mezcladas con ingles y preguntas que
   le has hecho a Halo), sin ningun dato secreto de la boveda.
2. Grabaciones: las lees en la pantalla "Entrenar mi voz" (app y web). Como el texto ya esta escrito, cada
   grabacion queda con su respuesta correcta.
3. Mientras el entrenamiento esta activo, las frases de tus llamadas tambien se guardan (sin borrarse a los
   7 dias) para que corrijas las que Whisper entendio mal.
4. De noche (2 a 5 am, unos 15 a 30 min) se entrena una capa pequena encima del mismo Whisper (no olvida lo que ya sabe), se
   compara con el actual en un 20% de tus grabaciones que no vio, y SOLO se cambia si gana. El original queda
   para volver a el con un toque.

Nada de esto sale de la PC ni va al repositorio. Solo tu voz: las notas de voz de otras personas nunca se guardan.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import random
import re
import shutil
import time
import wave
from datetime import datetime
from pathlib import Path

log = logging.getLogger("cerebro")

TASA = 16000
MINIMO = 150          # grabaciones para el primer entrenamiento
NUEVAS_PARA_REPETIR = 100
MAX_LLAMADAS = 3000
MEJORA_MINIMA = 0.5   # puntos de error que tiene que bajar para cambiar de Whisper
ESTADO = {"entrenando": False, "fase": "", "desde": 0.0}
# la barra de progreso del entrenamiento: el entrenamiento en si va de 3% a 85%; despues comparar y revisar
_TRAMOS = {"preparando": (0.0, 0.03), "entrenando": (0.03, 0.85), "comparando": (0.85, 0.93), "revisando": (0.93, 1.0)}

TERMINOS_FRASES = [
    "Necesito revisar el estado de mi caso en la página de USCIS.",
    "¿Ya llegó alguna carta de USCIS esta semana?",
    "Busca el recibo del I-589 en mis documentos.",
    "¿Cuándo vence el permiso de trabajo I-765?",
    "Revisa si el I-131 ya fue aprobado.",
    "Dime qué dice la última carta del I-485.",
    "¿El I-130 sigue pendiente?",
    "¿Tengo alguna cita con la corte de EOIR?",
    "Busca la notificación de ICE en mis correos.",
    "¿Cuándo se vence el parole?",
    "Recuérdame la entrevista del asilo.",
    "Revisa si la carta de Medicaid llegó al correo.",
    "¿Qué cubre Medicare para mis padres?",
    "Busca la carta del Social Security.",
    "¿Dónde guardé la tarjeta del Seguro Social?",
    "Busca mi A-Number en la bóveda.",
    "Abre la nota de Google Keep de la compra.",
    "Busca en Google Keep la nota de las contraseñas del banco.",
    "Revisa mi Gmail a ver si me escribió la abogada.",
    "Guarda este documento en Google Drive.",
    "Mándale un WhatsApp a mi esposa.",
    "Lee los mensajes nuevos de WhatsApp.",
    "¿Cuánto me queda en la cuenta antes del pago por Zelle?",
    "Halo, ¿qué tengo pendiente para hoy?",
    "Halo, apunta esto en mis notas.",
    "¿Cuándo es el próximo pago del préstamo?",
    "Revisa el saldo de la cuenta del banco.",
    "¿A qué hora abre el supermercado hoy?",
]

SPANGLISH = [
    "Pásame por el Home Depot de Bird Road y después vamos al Publix.",
    "Dile que el appointment es el Monday a las tres en el doctor's office.",
    "Ponme un reminder para pagar el car insurance y revisar el email de Walgreens.",
    "Tengo que hacer el check in del vuelo y bajar el boarding pass.",
    "Busca un parking cerca del downtown que no sea muy caro.",
    "Llama al customer service y pregunta por el refund.",
    "Mándame el link del meeting por email.",
    "Hay mucho traffic en el Palmetto, mejor coge la Turnpike.",
    "Pide un Uber para el airport a las seis de la mañana.",
    "¿El deadline del paperwork es este Friday o el próximo?",
    "Ve al Walmart y compra el charger del phone.",
    "Revisa el schedule de la escuela del niño.",
    "Ponle gas al carro antes del weekend.",
    "Haz la reservation para cuatro personas el Saturday a las ocho.",
    "Dime cuál es el copay del urgent care.",
    "El landlord dijo que el rent sube el mes que viene.",
    "Cancela la subscription de Netflix y deja la de Spotify.",
    "Pregúntale al manager si mañana hay overtime.",
    "Necesito el tracking number del package de Amazon.",
    "Busca la receipt de Costco del fin de semana.",
    "Ponme la alarma para el early shift del Tuesday.",
    "¿Ya pagaste el bill de FPL y el del internet?",
    "Haz un follow up con el insurance sobre el claim.",
    "Pon en el calendar la cita del dentist para el Thursday.",
    "Avísame cuando llegue el delivery de la pharmacy.",
    "Mira si el Target tiene el TV en stock.",
    "Hazme una lista del grocery para el supermercado.",
    "¿A qué hora es el pickup del niño en el after school?",
    "Busca el tax return del año pasado en Google Drive.",
    "El doctor dijo que haga un follow up appointment en dos semanas.",
]

NUMEROS_FRASES = [
    "La cita es el quince de enero a las tres y media de la tarde.",
    "Recuérdame el martes a las nueve de la mañana.",
    "El pago es de doscientos cincuenta dólares el primero de cada mes.",
    "Ponme una alarma a las seis y cuarenta y cinco.",
    "Llama al siete ocho seis, cinco cinco cinco, uno dos tres cuatro.",
    "Son cuarenta y tres dólares con noventa y nueve centavos.",
    "Faltan veinte minutos para la reunión.",
    "El código postal es tres tres uno cinco cinco.",
    "La factura vence el veintiocho de este mes.",
    "Mi turno empieza a las siete y termina a las tres y media.",
    "El vuelo sale el doce de febrero a las cinco de la tarde.",
    "Tengo que pagar mil doscientos de renta antes del día cinco.",
    "La medicina es dos veces al día, en la mañana y en la noche.",
    "Despiértame mañana a las cinco y media.",
    "El paquete llega entre el lunes y el miércoles.",
    "Gasté como ochenta dólares en la compra de hoy.",
    "La reunión se movió para el jueves a las diez.",
    "Faltan tres semanas para la fecha de la corte.",
    "¿Cuántos días faltan para el cumpleaños de mi hijo?",
    "El carro necesita el cambio de aceite a los cinco mil millas.",
]

PLANTILLAS = {
    "persona": ["Llama a {n} y dile que ya voy para allá.", "¿Qué me dijo {n} la última vez?",
                "Recuérdame escribirle a {n} mañana temprano.", "Mándale un mensaje a {n} diciendo que llego tarde.",
                "Busca el número de teléfono de {n}.", "¿Cuándo fue la última vez que hablé con {n}?"],
    "organizacion": ["Busca el número de teléfono de {n}.", "¿Tengo algo pendiente con {n}?",
                     "Revisa si me escribieron de {n}.", "¿A qué hora abre {n}?"],
    "lugar": ["¿Cuánto se tarda en llegar a {n}?", "Llévame a {n}.", "¿Qué tiempo hace en {n}?",
              "Busca un restaurante cerca de {n}."],
    "mascota": ["¿Cuándo le toca la vacuna a {n}?", "Recuérdame comprarle comida a {n}."],
}


def nombre_util(n: str) -> bool:
    """Un nombre que se dice en voz alta (no una direccion, una fecha ni una descripcion larga)."""
    n = (n or "").strip()
    return (bool(n) and n[0].isupper() and "‹" not in n and not re.search(r"[\d(),/#@]", n) and len(n) <= 35
            and len(n.split()) <= 4)


def base(carpeta) -> Path:
    return Path(carpeta) / "voz_entreno"


def activo(carpeta) -> bool:
    return bool(carpeta) and (base(carpeta) / "activo").exists()


def _leer(p: Path, defecto):
    try:
        return json.loads(p.read_text("utf-8"))
    except Exception:
        return defecto


def _escribir(p: Path, datos):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(p)


def _id(texto: str) -> str:
    return hashlib.sha1(texto.strip().lower().encode("utf-8")).hexdigest()[:10]


def _wav(ruta: Path, pcm16: bytes):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TASA)
        w.writeframes(pcm16)


def _pcm_util(pcm16: bytes) -> str:
    """'' si sirve; si no, por que (muy corta, muy larga, sin voz)."""
    import numpy as np
    seg = len(pcm16) / (TASA * 2)
    if seg < 0.6:
        return "muy corta"
    if seg > 30:
        return "muy larga (máximo 30 s)"
    a = np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    if float(np.sqrt(np.mean(a ** 2))) < 0.003:
        return "no se oye voz"
    return ""


# ---------------------------------------------------------------- guion
def _apta(t: str, detectar) -> bool:
    t = (t or "").strip()
    palabras = t.split()
    if not 4 <= len(palabras) <= 18 or len(t) > 140 or "\n" in t:
        return False
    if "‹" in t or "http" in t.lower() or "@" in t or re.search(r"\d{4,}", t) or t.startswith("/"):
        return False
    if not re.search(r"[a-záéíóúñ]{3}", t.lower()):
        return False
    with contextlib.suppress(Exception):
        if detectar and detectar(t):
            return False  # parece un dato secreto (SSN, A-Number, tarjeta, clave...)
    return True


def armar_guion(mem, detectar=None, terminos: list[str] | None = None, vocabulario: list[str] | None = None,
                maximo: int = 260) -> list[dict]:
    """Frases para leer: tramites, ingles mezclado, numeros, tus nombres y tus propias preguntas a Halo."""
    rnd = random.Random(7)
    frases: list[tuple[str, str]] = []
    frases += [(t, "tramites") for t in TERMINOS_FRASES]
    frases += [(t, "ingles") for t in SPANGLISH]
    frases += [(t, "numeros") for t in NUMEROS_FRASES]
    nombres = [n for n in (vocabulario or []) if nombre_util(n)][:40]
    tipos: dict[str, str] = {}
    with contextlib.suppress(Exception), mem._lock:
        for nom, tipo in mem.db.execute("SELECT nombre, tipo FROM entidades"):
            tipos[str(nom).lower()] = tipo
    for i, n in enumerate(nombres):
        # tu familia (de tus datos) no siempre esta como entidad: por defecto, persona
        tipo = tipos.get(n.lower(), "persona" if i < 6 else "")
        if tipo not in PLANTILLAS or tipo == "otro":
            continue  # sin saber que es, la frase saldria rara ("¿Qué sabes de lunes a viernes?")
        pl = PLANTILLAS[tipo]
        for k in (0, 1):
            frases.append((pl[(2 * i + k) % len(pl)].format(n=n), "nombres"))
    propias: list[str] = []
    with contextlib.suppress(Exception), mem._lock:
        for (t,) in mem.db.execute(
                "SELECT pregunta FROM conversaciones WHERE origen IN ('telefono','web','reloj','llamada','voz') "
                "ORDER BY id DESC LIMIT 4000"):
            if _apta(t, detectar):
                propias.append(re.sub(r"\s+", " ", t.strip()))
    claves = [w.lower() for w in (nombres + list(terminos or []))]
    utiles = [t for t in propias if any(c in t.lower() for c in claves)]
    resto = [t for t in propias if t not in utiles]
    rnd.shuffle(resto)
    for t in utiles + resto:
        frases.append((t, "tuyas"))
    out, vistas, inicios, conjuntos = [], set(), set(), []
    for t, origen in frases:
        k = re.sub(r"[^a-z0-9áéíóúñ ]", "", t.lower()).strip()
        ini = " ".join(k.split()[:5])
        if not k or k in vistas or (origen == "tuyas" and ini in inicios):
            continue
        palabras = k.split()
        if origen == "tuyas":
            if max(palabras.count(w) for w in palabras) >= 4:  # "¿me oyes? ¿me oyes? ¿me oyes?..."
                continue
            c = set(palabras)
            if any(len(c & o) / max(1, len(c | o)) >= 0.6 for o in conjuntos):  # casi la misma pregunta
                continue
            conjuntos.append(c)
        vistas.add(k)
        inicios.add(ini)
        out.append({"id": _id(t), "texto": t, "origen": origen})
        if len(out) >= maximo:
            break
    # mezcladas para que no sean 30 seguidas del mismo tipo, pero siempre en el mismo orden
    rnd.shuffle(out)
    return out


def guion(carpeta) -> list[dict]:
    return _leer(base(carpeta) / "guion.json", {}).get("frases", [])


def poner_guion(carpeta, frases: list[dict]):
    _escribir(base(carpeta) / "guion.json", {"creado": time.time(), "frases": frases})


def activar(carpeta, si: bool = True):
    b = base(carpeta)
    b.mkdir(parents=True, exist_ok=True)
    if si:
        (b / "activo").write_text(str(time.time()), "utf-8")
    else:
        with contextlib.suppress(OSError):
            (b / "activo").unlink()


def _meta(carpeta) -> dict:
    return _leer(base(carpeta) / "estado.json", {"saltadas": [], "pedido": False, "entrenadas": 0})


def _poner_meta(carpeta, m: dict):
    _escribir(base(carpeta) / "estado.json", m)


def _grabadas(carpeta) -> set[str]:
    d = base(carpeta) / "grab"
    return {f.stem for f in d.glob("*.wav")} if d.exists() else set()


def progreso(carpeta) -> dict | None:
    """Por donde va el entrenamiento: fraccion (0 a 1), que esta haciendo y cuanto falta mas o menos."""
    if not ESTADO["entrenando"]:
        return None
    f = ESTADO["fase"]
    ahora = time.time()
    if f.startswith("entrenando"):
        p = _leer(base(carpeta) / "progreso.json", {})
        a, z = _TRAMOS["entrenando"]
        falta = p.get("falta_s")
        return {"fraccion": round(a + (z - a) * float(p.get("fraccion", 0)), 3),
                "texto": p.get("texto") or "empezando", "falta_s": None if falta is None else falta + 150}
    if f.startswith("comparando"):
        a, z = _TRAMOS["comparando"]
        x = min(1.0, (ahora - ESTADO.get("desde_fase", ahora)) / 60)
        return {"fraccion": round(a + (z - a) * x, 3), "texto": "comparando con el Whisper de ahora", "falta_s": 120}
    if f.startswith("buscando"):
        a, z = _TRAMOS["revisando"]
        x = min(1.0, (ahora - ESTADO.get("desde_fase", ahora)) / 100)
        return {"fraccion": round(a + (z - a) * x, 3), "texto": "buscando las frases que todavía salen mal",
                "falta_s": max(10, round(100 * (1 - x)))}
    return {"fraccion": 0.01, "texto": "apartando el modelo grande", "falta_s": None}


def estado(carpeta, cfg_voz: dict | None = None) -> dict:
    fr = guion(carpeta)
    hechas = _grabadas(carpeta)
    m = _meta(carpeta)
    saltadas = set(m.get("saltadas", []))
    siguiente = next((f for f in fr if f["id"] not in hechas and f["id"] not in saltadas), None)
    if siguiente is None:  # se acabaron: vuelven las saltadas
        siguiente = next((f for f in fr if f["id"] not in hechas), None)
    ll = _llamadas(carpeta)
    corregidas = sum(1 for x in ll if x.get("texto") and not x.get("descartada"))
    hechas_guion = len([f for f in fr if f["id"] in hechas])
    usable = hechas_guion + corregidas
    r = _leer(base(carpeta) / "resultado.json", None)
    actual = str((cfg_voz or {}).get("whisper", "large-v3-turbo"))
    rv = _revision(carpeta)
    return {"progreso": progreso(carpeta), "malas": len(malas(carpeta)), "revisado": rv.get("cuando", 0),
            "llamadas_dudosas": sum(1 for x in ll if _dudosa(x)),
            "activo": activo(carpeta), "total": len(fr), "hechas": hechas_guion, "saltadas": len(saltadas - hechas),
            "siguiente": siguiente, "llamadas": len(ll), "llamadas_corregidas": corregidas,
            "listas_para_entrenar": usable, "minimo": MINIMO, "pedido": bool(m.get("pedido")),
            "entrenando": ESTADO["entrenando"], "fase": ESTADO["fase"], "resultado": r,
            "usando_entrenado": "voz_entreno" in actual.replace("\\", "/")}


def grabar(carpeta, id_: str, pcm16: bytes) -> str:
    if id_ not in {f["id"] for f in guion(carpeta)}:
        raise ValueError("esa frase no está en el guion")
    malo = _pcm_util(pcm16)
    if malo:
        raise ValueError(malo)
    _wav(base(carpeta) / "grab" / f"{id_}.wav", pcm16)
    m = _meta(carpeta)
    if id_ in m.get("saltadas", []):
        m["saltadas"].remove(id_)
        _poner_meta(carpeta, m)
    return id_


def saltar(carpeta, id_: str):
    m = _meta(carpeta)
    if id_ not in m.setdefault("saltadas", []):
        m["saltadas"].append(id_)
    _poner_meta(carpeta, m)


def repetir(carpeta, id_: str) -> bool:
    """Borra TU grabacion de esa frase para volver a leerla."""
    f = base(carpeta) / "grab" / f"{id_}.wav"
    if f.exists():
        f.unlink()
        return True
    return False


def pedir(carpeta, si: bool = True):
    m = _meta(carpeta)
    m["pedido"] = bool(si)
    _poner_meta(carpeta, m)


# ---------------------------------------------------------------- frases de llamadas
DUDOSA = 0.55  # seguridad de Whisper por debajo de esto: la frase pudo salir mal y se te muestra para revisar


def guardar_de_llamada(carpeta, pcm16: bytes, texto: str, seguridad: float | None = None):
    """Mientras el entrenamiento esta activo, cada frase TUYA de una llamada o dictado queda guardada (sin el
    limite de 7 dias) con lo que entendio Whisper, para que la corrijas si salio mal."""
    if not activo(carpeta) or len(pcm16) < TASA * 2 * 0.6:
        return
    d = base(carpeta) / "llamadas"
    nombre = f"{int(time.time() * 1000)}"
    _wav(d / f"{nombre}.wav", pcm16)
    _escribir(d / f"{nombre}.json", {"whisper": texto or "", "texto": "", "descartada": False,
                                      "seguridad": seguridad})
    wavs = sorted(d.glob("*.wav"))
    if len(wavs) > MAX_LLAMADAS:  # se van primero las mas viejas que no corregiste
        for f in wavs[: len(wavs) - MAX_LLAMADAS]:
            j = _leer(f.with_suffix(".json"), {})
            if not j.get("texto"):
                for g in (f, f.with_suffix(".json")):
                    with contextlib.suppress(OSError):
                        g.unlink()


def _llamadas(carpeta) -> list[dict]:
    d = base(carpeta) / "llamadas"
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("*.json")):
        j = _leer(f, {})
        if f.with_suffix(".wav").exists():
            out.append({"archivo": f.stem, **j})
    return out


def _dudosa(x: dict) -> bool:
    """Una frase de llamada que pudo salir mal: Whisper no estuvo seguro, no escribio nada o la revisaste ya no."""
    if x.get("texto") or x.get("descartada") or x.get("bien"):
        return False
    s = x.get("seguridad")
    return not (x.get("whisper") or "").strip() or (s is not None and s < DUDOSA)


def lista_llamadas(carpeta, n: int = 60, solo_dudosas: bool = False) -> list[dict]:
    out = []
    for x in reversed(_llamadas(carpeta)):
        x["dudosa"] = _dudosa(x)
        if solo_dudosas and not x["dudosa"]:
            continue
        with contextlib.suppress(ValueError):
            x["cuando"] = datetime.fromtimestamp(int(x["archivo"]) / 1000).strftime("%d/%m %H:%M")
        out.append(x)
        if len(out) >= n:
            break
    return out


def corregir(carpeta, archivo: str, texto: str = "", descartar: bool = False, bien: bool = False) -> dict:
    archivo = Path(str(archivo)).name
    f = base(carpeta) / "llamadas" / f"{archivo}.json"
    if not f.exists():
        raise ValueError("no existe esa frase")
    j = _leer(f, {})
    if descartar:
        j.update(descartada=True, texto="")
    else:
        t = (j.get("whisper") or "") if bien else re.sub(r"\s+", " ", str(texto or "")).strip()
        if not t:
            raise ValueError("falta el texto")
        j.update(texto=t[:400], descartada=False, bien=bool(bien))
    _escribir(f, j)
    return {"archivo": archivo, **j}


def audio(carpeta, tipo: str, nombre: str) -> Path | None:
    nombre = Path(str(nombre)).name
    p = base(carpeta) / ("grab" if tipo == "guion" else "llamadas") / f"{nombre}.wav"
    return p if p.exists() else None


# ---------------------------------------------------------------- frases que salen mal
def _revision(carpeta) -> dict:
    return _leer(base(carpeta) / "revision.json", {"cuando": 0, "modelo": "", "malas": {}})


def malas(carpeta) -> list[dict]:
    """Tus grabaciones del guion que el Whisper en uso todavia entiende mal (de la ultima revision), sin las que
    ya arreglaste. Cada una: lo que leiste, lo que entendio y que tan mal (porcentaje de palabras)."""
    r = _revision(carpeta)
    textos = {f["id"]: f for f in guion(carpeta)}
    hechas = _grabadas(carpeta)
    m = _meta(carpeta)
    ok = set(m.get("revisadas_ok", []))
    out = []
    for i, x in r.get("malas", {}).items():
        f = textos.get(i)
        if not f or i not in hechas or i in ok or f["texto"] != x.get("texto"):
            continue  # ya no esta, la regrabaste o le cambiaste el texto: se ve en la proxima revision
        out.append({"id": i, "texto": f["texto"], "oido": x.get("oido", ""), "wer": x.get("wer", 0)})
    return sorted(out, key=lambda x: -x["wer"])


def _revisar(e, carpeta) -> dict:
    """Pasa todas tus grabaciones del guion por el Whisper en uso y anota las que no entiende bien."""
    from .comparar_whisper import wer
    w = e.whisper
    modelo = w._cargar()
    prompt = w._prompt()
    textos = {f["id"]: f["texto"] for f in guion(carpeta)}
    resultado: dict[str, dict] = {}
    n = 0
    for i in sorted(_grabadas(carpeta)):
        if i not in textos:
            continue
        segs, _ = modelo.transcribe(_leer_wav(str(base(carpeta) / "grab" / f"{i}.wav")), language="es", beam_size=1,
                                    temperature=0.0, condition_on_previous_text=False, initial_prompt=prompt or None,
                                    without_timestamps=True, vad_filter=False)
        oido = " ".join(sg.text.strip() for sg in segs).strip()
        n += 1
        x = wer(textos[i], oido)
        if x > 0:
            resultado[i] = {"texto": textos[i], "oido": oido, "wer": x}
    r = {"cuando": time.time(), "modelo": str(e.cfg["voz"].get("whisper", "")), "revisadas": n, "malas": resultado}
    _escribir(base(carpeta) / "revision.json", r)
    m = _meta(carpeta)
    m["revisadas_ok"] = []  # con un Whisper nuevo se vuelve a mirar todo
    _poner_meta(carpeta, m)
    return {"revisadas": n, "malas": len(resultado)}


async def revisar(e) -> dict:
    if ESTADO["entrenando"]:
        return {"ok": False, "detalle": "está entrenando"}
    w = e.whisper
    async with w._lock:
        await w.precargar()
        r = await asyncio.to_thread(_revisar, e, e.cfg.carpeta)
    return {"ok": True, **r}


def actualizar_revision(carpeta, id_: str, oido: str):
    """Al regrabar una frase: si el Whisper en uso ya la entiende, sale de la lista; si no, queda con lo nuevo."""
    from .comparar_whisper import wer
    r = _revision(carpeta)
    f = next((x for x in guion(carpeta) if x["id"] == id_), None)
    if not f or not r.get("cuando"):
        return
    x = wer(f["texto"], oido or "")
    if x > 0:
        r.setdefault("malas", {})[id_] = {"texto": f["texto"], "oido": oido, "wer": x}
    else:
        r.get("malas", {}).pop(id_, None)
    _escribir(base(carpeta) / "revision.json", r)


_COMUNES = {"de", "la", "el", "los", "las", "y", "a", "en", "que", "un", "una", "mi", "mis", "me", "se", "lo", "al",
            "del", "por", "con", "para", "es", "yo", "tu", "su"}


def confusiones(carpeta) -> list[dict]:
    """Palabras que Whisper sigue cambiando por otra en tus grabaciones ("llevo" -> "llego"), con la frase donde pasa."""
    import difflib
    from .comparar_whisper import normal
    out, vistas = [], set()
    for m in malas(carpeta):
        ref_orig = re.findall(r"[\wáéíóúñü'-]+", m["texto"].lower())
        r, h = normal(m["texto"]), normal(m["oido"])
        if len(ref_orig) != len(r):
            ref_orig = r
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=r, b=h, autojunk=False).get_opcodes():
            if op != "replace":
                continue
            for k in range(i1, i2):
                w = ref_orig[k]
                oido = " ".join(h[j1:j2])
                if len(w) >= 3 and w not in _COMUNES and w not in vistas:
                    vistas.add(w)
                    out.append({"palabra": w, "oida": oido, "frase": m["texto"]})
    return out


def palabras_extra(carpeta) -> list[str]:
    """Palabras que estas practicando: tambien van en la pista de Whisper."""
    return list(_leer(base(carpeta) / "palabras.json", {}).get("palabras", []))


async def refuerzo(e, maximo_palabras: int = 5, por_palabra: int = 8) -> dict:
    """Para cada palabra que Whisper sigue entendiendo mal, frases nuevas que la usan (escritas por el modelo LOCAL
    a partir de tu frase, sin datos tuyos), al principio del guion para que las grabes; y la palabra va en la pista
    de Whisper. Una sola frase repetida no le alcanza para aprender una palabra; varias distintas si."""
    from .boveda import detectar
    carpeta = e.cfg.carpeta
    conf = confusiones(carpeta)[:maximo_palabras]
    if not conf:
        return {"ok": False, "detalle": "no hay palabras que salgan mal ahora mismo"}
    fr = guion(carpeta)
    hechas = _grabadas(carpeta)
    palabras = {c["palabra"] for c in conf}
    # las de practica de antes para estas mismas palabras que todavia no grabaste se cambian por las nuevas
    fr = [f for f in fr if not (f.get("origen") == "refuerzo" and f.get("palabra") in palabras and f["id"] not in hechas)]
    existentes = {f["texto"].strip().lower() for f in fr}
    nuevas: list[dict] = []
    for c in conf:
        w = c["palabra"]
        prompt = (f"Escribe {por_palabra + 4} frases cortas en español latino (de 4 a 12 palabras), como las diría "
                  f"una persona en su día a día, que usen la palabra exacta «{w}». Que sean MUY distintas entre sí: "
                  f"temas distintos (trabajo, casa, familia, compras, salud, carro), la palabra al principio, en medio "
                  f"y al final, preguntas y afirmaciones; nunca dos que empiecen igual. Ejemplo de uso: «{c['frase']}». "
                  f"No uses la palabra «{c['oida']}». Sin nombres de personas ni números largos. Responde solo con un "
                  f"JSON: {{\"frases\": [\"...\"]}}")
        texto = ""
        with contextlib.suppress(Exception):
            texto = await e.asistente.completar(prompt, max_tokens=500, formato="json", solo_local=True)
        lista: list = []
        with contextlib.suppress(Exception):
            lista = json.loads(texto[texto.find("{"):texto.rfind("}") + 1]).get("frases", [])
        n = 0
        conjuntos: list[set] = []
        for t in lista:
            if n >= por_palabra:
                break
            t = re.sub(r"\s+", " ", str(t)).strip()
            c_t = set(re.findall(r"[\wáéíóúñ]+", t.lower()))
            if any(len(c_t & o) / max(1, len(c_t | o)) >= 0.5 for o in conjuntos):
                continue  # casi igual a otra: no ensena nada nuevo
            conjuntos.append(c_t)
            if not re.search(rf"(?i)(?<![\wáéíóúñ]){re.escape(w)}(?![\wáéíóúñ])", t):
                continue  # tiene que llevar la palabra exacta
            if t.lower() in existentes or not _apta(t, detectar) or len(t.split()) > 14:
                continue
            existentes.add(t.lower())
            nuevas.append({"id": _id(t), "texto": t, "origen": "refuerzo", "palabra": w})
            n += 1
        c["agregadas"] = n
    if nuevas:
        poner_guion(carpeta, nuevas + fr)  # primero las de practica
        extra = sorted(set(palabras_extra(carpeta)) | {c["palabra"] for c in conf if c.get("agregadas")})
        _escribir(base(carpeta) / "palabras.json", {"palabras": extra[-30:]})
    return {"ok": bool(nuevas), "agregadas": len(nuevas),
            "palabras": [{"palabra": c["palabra"], "oida": c["oida"], "frases": c.get("agregadas", 0)} for c in conf],
            "detalle": "" if nuevas else "el modelo local no pudo escribir frases ahora"}


def marcar_bien(carpeta, id_: str):
    """La frase esta bien como la dijiste aunque Whisper la escriba distinto (por ejemplo "10" por "diez")."""
    m = _meta(carpeta)
    if id_ not in m.setdefault("revisadas_ok", []):
        m["revisadas_ok"].append(id_)
    _poner_meta(carpeta, m)


def cambiar_texto(carpeta, id_: str, texto: str) -> dict:
    """Leiste otra cosa (cambiaste una palabra): el texto de esa grabacion pasa a ser lo que de verdad dijiste."""
    t = re.sub(r"\s+", " ", str(texto or "")).strip()
    if not t or len(t) > 300:
        raise ValueError("falta el texto")
    fr = guion(carpeta)
    for f in fr:
        if f["id"] == id_:
            f["texto"] = t
            f["corregida"] = True
            poner_guion(carpeta, fr)
            return f
    raise ValueError("esa frase no está en el guion")


# ---------------------------------------------------------------- datos y entrenamiento
def datos(carpeta) -> tuple[list[dict], list[dict]]:
    """(entreno, prueba). La prueba es fija por frase (1 de cada 5) para que la comparacion sea siempre justa."""
    textos = {f["id"]: f["texto"] for f in guion(carpeta)}
    pares = [{"wav": str(base(carpeta) / "grab" / f"{i}.wav"), "texto": textos[i], "clave": i}
             for i in sorted(_grabadas(carpeta)) if i in textos]
    pares += [{"wav": str(base(carpeta) / "llamadas" / f"{x['archivo']}.wav"), "texto": x["texto"],
               "clave": x["archivo"]} for x in _llamadas(carpeta) if x.get("texto") and not x.get("descartada")]
    entreno, prueba = [], []
    for p in pares:
        (prueba if int(hashlib.md5(p["clave"].encode()).hexdigest(), 16) % 5 == 0 else entreno).append(p)
    return entreno, prueba


def _con_peso(carpeta, entreno: list[dict]) -> list[dict]:
    """Las frases de practica y las que salen mal se repiten 3 veces en el entrenamiento: una palabra dificil
    ("llevo") necesita mas peso que las 200 frases que ya entiende bien."""
    origen = {f["id"]: f.get("origen") for f in guion(carpeta)}
    malas_ids = set(_revision(carpeta).get("malas", {}))
    out = []
    for p in entreno:
        veces = 3 if (origen.get(p["clave"]) == "refuerzo" or p["clave"] in malas_ids) else 1
        out += [p] * veces
    return out


def _dificiles(carpeta, entreno: list[dict]) -> list[dict]:
    """Las grabaciones que hoy salen mal (con su texto correcto): con ellas se ve si el nuevo las arregla."""
    malas_ids = set(_revision(carpeta).get("malas", {}))
    return [p for p in entreno if p["clave"] in malas_ids]


def _leer_wav(ruta: str):
    import numpy as np
    with wave.open(ruta) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        tasa = w.getframerate()
    if tasa != TASA:
        idx = np.linspace(0, len(a) - 1, int(len(a) * TASA / tasa))
        a = np.interp(idx, np.arange(len(a)), a).astype(np.float32)
    return a


def evaluar(modelo, prueba: list[dict], prompt: str) -> dict:
    """Error medio (WER) de un modelo faster-whisper ya cargado sobre las frases de prueba."""
    from .comparar_whisper import wer
    filas, total = [], 0.0
    for p in prueba:
        segs, _ = modelo.transcribe(_leer_wav(p["wav"]), language="es", beam_size=1, temperature=0.0,
                                    condition_on_previous_text=False, initial_prompt=prompt or None,
                                    without_timestamps=True, vad_filter=False)
        t = " ".join(s.text.strip() for s in segs).strip()
        w = wer(p["texto"], t)
        total += w
        filas.append({"texto": p["texto"], "oido": t, "wer": w})
    return {"wer": round(total / max(1, len(prueba)), 2), "filas": filas}


async def entrenar(e, forzar: bool = False, minimo: int | None = None, ensayo: dict | None = None) -> dict:
    """Entrena, compara y cambia solo si gana. e = estado del servidor.
    ensayo: prueba del proceso ({"base": modelo chico, "epocas": 1}): nunca cambia nada y borra lo que hizo."""
    if ESTADO["entrenando"]:
        return {"ok": False, "detalle": "ya está entrenando"}
    carpeta = e.cfg.carpeta
    if ensayo and ensayo.get("carpeta"):  # el ensayo usa sus propias frases, aparte de tus grabaciones
        carpeta = Path(e.cfg.carpeta) / Path(str(ensayo.pop("carpeta"))).name
    entreno, prueba = datos(carpeta)
    necesita = MINIMO if minimo is None else minimo
    if len(entreno) + len(prueba) < necesita and not forzar:
        return {"ok": False, "detalle": f"faltan grabaciones ({len(entreno) + len(prueba)} de {necesita})"}
    if len(prueba) < 3 or len(entreno) < 8:
        return {"ok": False, "detalle": "muy pocas grabaciones para entrenar y comparar"}
    from . import local_moe
    from .preparar_llamada import TAREA
    ESTADO.update(entrenando=True, fase="preparando", desde=time.time())
    TAREA["entrenando"] = True
    b = base(carpeta)
    salida = b / "modelos" / datetime.now().strftime("whisper-%Y%m%d-%H%M")
    res: dict = {"inicio": time.time(), "n_entreno": len(entreno), "n_prueba": len(prueba), "cambiado": False}
    try:
        # la tarjeta de video (8 GB) es para entrenar: fuera el modelo grande (aunque el cerebro no lo tenga
        # anotado) y lo que Ollama tenga cargado
        n = await asyncio.to_thread(local_moe.apartar)
        with contextlib.suppress(Exception):
            await local_moe._vaciar_ollama()
        log.info("[voz-entreno] empiezo con %d grabaciones; modelo grande apartado (%d proceso(s))",
                 len(entreno) + len(prueba), n)
        await asyncio.sleep(3)
        prompt = e.whisper._prompt() if e.whisper else ""
        with contextlib.suppress(OSError):
            (b / "progreso.json").unlink()
        dificiles = _dificiles(carpeta, entreno)
        _escribir(b / "datos.json", {"entreno": _con_peso(carpeta, entreno), "prueba": prueba, "prompt": prompt,
                                     "progreso": str(b / "progreso.json"), **(ensayo or {})})
        ESTADO["fase"] = "entrenando (unos 15 a 30 minutos)"
        rc = await _correr_entreno(b, salida)
        r = _leer(salida / "resultado_entreno.json", {})
        res["entreno"] = r
        if rc != 0 or not (salida / "model.bin").exists():
            raise RuntimeError(r.get("error") or f"el entrenamiento terminó con código {rc}")
        ESTADO["fase"] = "comparando con el actual"
        ESTADO["desde_fase"] = time.time()
        res.update(await asyncio.to_thread(_comparar, e, salida, prueba, prompt, dificiles))
        if ensayo:
            res["ensayo"] = True
            with contextlib.suppress(OSError):
                shutil.rmtree(salida)
        elif _gana(res):
            await _cambiar(e, str(salida))
            res["cambiado"] = True
            _limpiar_modelos(b, conservar=salida)
        else:
            with contextlib.suppress(OSError):
                shutil.rmtree(salida)  # no gano: no ocupa disco
        if not ensayo:
            m = _meta(carpeta)
            m.update(pedido=False, entrenadas=len(entreno) + len(prueba))
            _poner_meta(carpeta, m)
            ESTADO["fase"] = "buscando las frases que todavía salen mal"
            ESTADO["desde_fase"] = time.time()
            with contextlib.suppress(Exception):
                w = e.whisper
                async with w._lock:
                    await w.precargar()
                    res["revision"] = await asyncio.to_thread(_revisar, e, carpeta)
    except Exception as ex:  # noqa: BLE001
        res["error"] = f"{type(ex).__name__}: {ex}"[:500]
        log.warning("[voz-entreno] %s", res["error"])
        with contextlib.suppress(OSError):
            if salida.exists() and not res["cambiado"]:
                shutil.rmtree(salida)
    finally:
        TAREA["entrenando"] = False
        ESTADO.update(entrenando=False, fase="")
        res["fin"] = time.time()
        _escribir(b / ("ensayo.json" if ensayo else "resultado.json"), res)
        with contextlib.suppress(Exception):
            from .preparar_llamada import en_llamada
            if local_moe.definitivo(e.cfg) and not local_moe.corriendo() and not en_llamada(e.asistente):
                await local_moe._liberar(e.asistente)
                await local_moe.iniciar(e.asistente)
    if not ensayo:
        with contextlib.suppress(Exception):
            await e.proactivo.avisar(_resumen(res), "🎤 Entrenamiento de tu voz")
    return {"ok": "error" not in res, **res}


def _resumen(res: dict) -> str:
    if res.get("error"):
        return f"No pude terminar de entrenar tu voz: {res['error'][:160]}"
    a, n = res.get("wer_actual"), res.get("wer_nuevo")
    if res.get("cambiado"):
        arr = ""
        if res.get("dificiles"):
            arr = (f" De las {res['dificiles']} que salían mal, ahora fallan {res.get('dificiles_nuevo')} "
                   f"(antes {res.get('dificiles_actual')}).")
        return (f"Entrené a Whisper con {res['n_entreno']} grabaciones tuyas. En {res['n_prueba']} frases que no vio, "
                f"el error quedó en {n}% (antes {a}%).{arr} Ya está en uso. Si notas algo raro, en Entrenar mi "
                "voz puedes volver al original.")
    return (f"Entrené a Whisper con {res['n_entreno']} grabaciones tuyas, pero no mejoró lo suficiente "
            f"({a}% → {n}%), así que sigue el de antes. Con más grabaciones lo vuelvo a intentar.")


async def _correr_entreno(b: Path, salida: Path) -> int:
    import shutil as _sh
    uv = _sh.which("uv")
    if not uv:
        raise RuntimeError("no encuentro uv")
    script = Path(__file__).resolve().parent / "entrenar_whisper.py"
    log_f = open(b / "entreno.log", "w", encoding="utf-8")
    try:
        p = await asyncio.create_subprocess_exec(
            uv, "run", "--no-project", "--python", "3.12", "--with", "torch", "--with", "transformers",
            "--with", "peft", "--with", "accelerate", "--with", "ctranslate2", "--with", "huggingface_hub",
            "--index", "https://download.pytorch.org/whl/cu128",
            "python", str(script), str(b / "datos.json"), str(salida),
            stdout=log_f, stderr=log_f, creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        try:
            return await asyncio.wait_for(p.wait(), 5 * 3600)
        except asyncio.TimeoutError:
            p.kill()
            raise RuntimeError("tardó más de 5 horas") from None
    finally:
        log_f.close()


def _gana(res: dict) -> bool:
    """El nuevo se usa si en las frases que no vio no es peor (medio punto de margen) y ademas o mejora en ellas o
    arregla frases que hoy salen mal. Antes solo contaba lo primero: con el actual ya en 0,35% de error era
    imposible que un arreglo de una palabra ("llevo") llegara a usarse."""
    a, n = res.get("wer_actual", 0), res.get("wer_nuevo", 100)
    if n > a + MEJORA_MINIMA:
        return False
    mejora = n <= a - MEJORA_MINIMA
    arregla = res.get("dificiles_nuevo", 0) < res.get("dificiles_actual", 0)
    return mejora or arregla


def _comparar(e, salida: Path, prueba: list[dict], prompt: str, dificiles: list[dict] | None = None) -> dict:
    w = e.whisper
    actual = w._cargar()  # primero: deja lista la tarjeta antes de importar el oido (ver tarjeta.preparar)
    from faster_whisper import WhisperModel
    a = evaluar(actual, prueba, prompt)
    ad = evaluar(actual, dificiles, prompt) if dificiles else {"filas": []}
    nuevo = WhisperModel(str(salida), device="cuda", compute_type="int8_float16")
    try:
        n = evaluar(nuevo, prueba, prompt)
        nd = evaluar(nuevo, dificiles, prompt) if dificiles else {"filas": []}
    finally:
        del nuevo
    ejemplos = [{"texto": x["texto"], "actual": x["oido"], "nuevo": y["oido"]}
                for x, y in zip(ad["filas"] + a["filas"], nd["filas"] + n["filas"]) if x["oido"] != y["oido"]][:12]
    return {"wer_actual": a["wer"], "wer_nuevo": n["wer"], "ejemplos": ejemplos, "dificiles": len(dificiles or []),
            "dificiles_actual": sum(1 for x in ad["filas"] if x["wer"] > 0),
            "dificiles_nuevo": sum(1 for x in nd["filas"] if x["wer"] > 0)}


async def _cambiar(e, modelo: str):
    v = e.cfg["voz"]
    if "voz_entreno" not in str(v.get("whisper", "")).replace("\\", "/"):
        v["whisper_original"] = v.get("whisper", "large-v3-turbo")
    v["whisper"] = modelo
    e.cfg.guardar()
    w = e.whisper
    async with w._lock:
        w._m, w._carga = None, None
    await w.precargar()
    entrenado = "voz_entreno" in modelo.replace("\\", "/")
    if entrenado and Path(modelo).name not in str(getattr(w, "descripcion", "") or ""):
        # no cargo en la tarjeta: vuelve al original para no quedarte con un oido peor
        v["whisper"] = v.get("whisper_original") or "large-v3-turbo"
        e.cfg.guardar()
        async with w._lock:
            w._m, w._carga = None, None
        await w.precargar()
        raise RuntimeError("el Whisper entrenado no cargó en la tarjeta; sigue el original")


async def volver_original(e) -> dict:
    v = e.cfg["voz"]
    original = v.get("whisper_original") or "large-v3-turbo"
    await _cambiar(e, original)
    return {"whisper": original}


def _limpiar_modelos(b: Path, conservar: Path):
    """Se quedan el que esta en uso y el anterior entrenado; los mas viejos se borran (1,6 GB cada uno)."""
    d = b / "modelos"
    viejos = sorted([p for p in d.iterdir() if p.is_dir() and p != conservar])
    for p in viejos[:-1]:
        with contextlib.suppress(OSError):
            shutil.rmtree(p)


async def programar(e):
    """Cada 10 min: de 2 a 5 am, si pediste entrenar o hay 100 grabaciones nuevas desde la ultima vez (y al
    menos 150 en total), entrena. Nunca durante una llamada."""
    await asyncio.sleep(120)
    while True:
        try:
            carpeta = e.cfg.carpeta
            if activo(carpeta) and not ESTADO["entrenando"] and 2 <= datetime.now().hour < 5:
                from .preparar_llamada import en_llamada
                entreno, prueba = datos(carpeta)
                n = len(entreno) + len(prueba)
                m = _meta(carpeta)
                nuevas = n - int(m.get("entrenadas", 0))
                if n >= MINIMO and (m.get("pedido") or nuevas >= NUEVAS_PARA_REPETIR) \
                        and not en_llamada(e.asistente):
                    log.info("[voz-entreno] empiezo: %d grabaciones (%d nuevas)", n, nuevas)
                    await entrenar(e)
        except Exception as ex:  # noqa: BLE001
            log.warning("[voz-entreno] revisando: %s", ex)
        await asyncio.sleep(600)

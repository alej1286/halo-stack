"""Chequeo de uso: despues de cada version nueva y una vez al dia, Halo se usa a si mismo como lo harias tu.

armonia.py mira que los datos y los ajustes cumplan lo acordado; aqui se prueba que las cosas FUNCIONEN: abrir cada pantalla,
que la camara reconozca una foto conocida, decir una frase y entenderla, leer la lista de WhatsApp y contestar una pregunta.
Una prueba de codigo no ve una libreria de video cambiada por otro programa ni una pagina de WhatsApp distinta; esto si.

- Lo que falla se prueba otra vez antes de avisar. Un aviso dice en palabras simples que no funciona.
- Lo que no se pudo comprobar se anota como tal, nunca como bueno; si pasa varias veces seguidas, tambien se avisa.
- Espera a que no estes usando Halo. No guarda nada en tu memoria, no escribe a nadie y no gasta tu cuenta personal de Claude.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from .limites import CODIGO

log = logging.getLogger("cerebro")

AL_ARRANCAR = 240    # que termine de cargar lo suyo: antes, todo sale lento o a medias
CADA = 300
HORA = 6             # el del dia, despues del mantenimiento y de armonia (5:30)
QUIETO = 120         # segundos sin que le hables
OTRA_VEZ = 60        # lo que fallo se repite despues de esta pausa
REPETIR = 3 * 86400  # lo mismo roto se recuerda cada tres dias, no cada dia
SEGUIDAS = 3         # veces sin poder comprobar algo hasta avisarlo
FRASE = "Hola, esta es una prueba de la voz de Halo."
PREGUNTA = "¿Cuál es la capital de Australia?"


class SinComprobar(Exception):
    """No se pudo probar (apagado por ti, sin navegador): no es un fallo ni un acierto."""


class Fallo(AssertionError):
    """Lo que no funciona, pieza por pieza: {"Grafo": "no abrió"}."""

    def __init__(self, cuales: dict[str, str]):
        self.cuales = cuales
        super().__init__("; ".join(f"{k} ({v})" for k, v in list(cuales.items())[:5])
                         + (f" y {len(cuales) - 5} más" if len(cuales) > 5 else ""))


class Ocupado(Exception):
    """Empezaste a usar Halo: se deja para despues."""


def _plano(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


# ------------------------------------------------------------------ las pruebas: devuelven el detalle o dicen que fallo
async def pantallas(estado) -> str:
    from . import pantallas as p
    if not (estado.cfg.carpeta / "web" / "index.html").is_file():
        raise SinComprobar("la PC no tiene la web instalada")
    try:
        r = await p.recorrer(f"http://127.0.0.1:{int(estado.cfg['servidor'].get('puerto', 8765))}")
    except p.SinNavegador as e:
        raise SinComprobar(str(e)) from e
    except p.NoAbre as e:
        raise AssertionError(str(e)) from e
    if r["fallos"]:
        raise Fallo({f["pantalla"]: f["por_que"] for f in r["fallos"]})
    return f"{r['vistas']} pantallas abren bien"


async def camara(estado) -> str:
    o = estado.objetos
    if not o.activa:
        raise SinComprobar("reconocer objetos está apagado")
    cargada = not o._falta()
    foto = (CODIGO / "prueba_taza.jpg").read_bytes()

    def mirar():
        vistos = o.detector.mirar(foto)
        if o.buscador is not None:
            o.buscador.mirar(foto)  # el que encuentra tus cosas: aqui solo importa que no se caiga
        return vistos
    try:
        vistos = await o.con_sesion(mirar)
        donde = "en la tarjeta" if o.detector.en_gpu else "en el procesador"
    finally:
        if not cargada and not estado.emulador.celular.get("conectado"):
            o._soltar()
    if not any(v["n"] == "cup" and v["p"] >= .5 for v in vistos):
        raise AssertionError("no reconoció una taza en la foto de prueba")
    return f"reconoció la taza, {donde}"


async def voz(estado) -> str:
    import numpy as np

    from .habla import TASA as TASA_HABLA
    from .voz import TASA as TASA_OIDO
    if not estado.habla.disponible:
        raise SinComprobar("la PC no tiene voz instalada")
    pcm = await estado.habla.sintetizar(FRASE, sin_gemini=True)  # la cuota de Gemini es para ti
    audio = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
    if len(audio) < TASA_HABLA // 2 or float(np.abs(audio).max()) < 300:
        raise AssertionError("la voz salió muda")
    donde = np.linspace(0, len(audio) - 1, int(len(audio) * TASA_OIDO / TASA_HABLA))
    audio = np.interp(donde, np.arange(len(audio)), audio).astype(np.int16)
    cargado = estado.whisper.cargado
    try:
        # como una nota de voz ajena: no se guarda para entrenar tu voz
        oido = await estado.whisper.transcribir(audio.tobytes(), idioma=None, guardar=False)
        con = estado.whisper.descripcion
    finally:
        if not cargado and not _en_llamada(estado):
            estado.whisper.soltar()
    if sum(w in _plano(oido) for w in ("hola", "prueba", "voz")) < 2:
        raise AssertionError("habló, pero el oído no entendió la frase")
    return f"habla y se entiende ({con.rsplit(' en ', 1)[-1]})"


async def whatsapp(estado) -> str:
    wa = estado.whatsapp
    if not wa.conf.get("activo"):
        raise SinComprobar("WhatsApp está apagado")
    e = (await wa.estado()).get("estado")
    if e in ("esperando_qr", "esperando_codigo"):
        raise SinComprobar("pide el código QR otra vez (de eso ya hay un aviso)")
    if not await wa.chats(cantidad=3):
        raise AssertionError("está abierto pero la lista de chats sale vacía")
    return "lee la lista de chats"


async def pregunta(estado) -> str:
    from .memoria import SIN_DATOS, SIN_PERSONAL
    if all(p.get("tipo") == "claude_code" for p in estado.cfg.proveedores_activos().values()):
        raise SinComprobar("solo hay cuentas de Claude, que siempre llevan tus herramientas")
    SIN_PERSONAL.set(True)  # cada prueba corre en su propia tarea: no alcanza a lo demas
    SIN_DATOS.set(True)     # nadie pregunto nada: lo tuyo no sale a la nube por una prueba
    t0, texto = time.monotonic(), ""
    async for ev in estado.asistente.responder(PREGUNTA, None, "prueba"):
        if ev.get("t") == "fin":
            texto = str(ev.get("texto") or "")
    if "canberra" not in _plano(texto):
        raise AssertionError("no contestó bien una pregunta fácil" if texto.strip() else "no contestó")
    return f"contestó bien en {time.monotonic() - t0:.0f} s"


# (nombre, prueba, segundos como mucho)
PRUEBAS = (("Pantallas", pantallas, 600), ("Cámara", camara, 240), ("Voz", voz, 180), ("WhatsApp", whatsapp, 90),
           ("Preguntas", pregunta, 90))


# ------------------------------------------------------------------ cuando y como
def _en_llamada(estado) -> bool:
    from .preparar_llamada import LLAMADA
    return bool(LLAMADA["activa"])


def libre(estado) -> bool:
    a = estado.asistente
    return (not _en_llamada(estado) and not estado.emulador.celular.get("conectado") and a._hay_ram_para_fondo()
            and time.monotonic() - float(getattr(a, "_ultima", 0) or 0) > QUIETO)


def _lo_usas(estado, ultima: float) -> bool:
    """Empezaste a usarlo desde que arranco el chequeo."""
    return (_en_llamada(estado) or bool(estado.emulador.celular.get("conectado"))
            or float(getattr(estado.asistente, "_ultima", 0) or 0) != ultima)


def version(carpeta: Path, codigo: Path = CODIGO) -> str:
    """Cambia si cambia el codigo del cerebro o la web instalada."""
    h = hashlib.md5(usedforsecurity=False)
    for f in sorted(codigo.rglob("*")):
        if f.suffix in (".py", ".html") and f.is_file():
            h.update(f.relative_to(codigo).as_posix().encode() + f.read_bytes())
    with contextlib.suppress(OSError):
        h.update((Path(carpeta) / "web" / ".last_build_id").read_bytes())
    return h.hexdigest()[:12]


def leer(carpeta: Path) -> dict:
    try:
        d = json.loads((Path(carpeta) / "chequeo.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def toca(ultimo: dict, version_ahora: str, ahora: datetime | None = None) -> bool:
    ahora = ahora or datetime.now()
    if ultimo.get("version") != version_ahora:
        return True
    return ahora.hour >= HORA and datetime.fromtimestamp(float(ultimo.get("cuando") or 0)).date() != ahora.date()


async def _probar(estado, nombre: str, prueba, tope: float) -> dict:
    """{"nombre", "ok": True, False o None (sin comprobar), "detalle"}"""
    try:
        detalle = await asyncio.wait_for(asyncio.create_task(prueba(estado)), tope)
        return {"nombre": nombre, "ok": True, "detalle": detalle}
    except SinComprobar as e:
        return {"nombre": nombre, "ok": None, "detalle": str(e)}
    except AssertionError as e:
        return {"nombre": nombre, "ok": False, "detalle": str(e), "cuales": sorted(getattr(e, "cuales", {}))}
    except asyncio.TimeoutError:
        return {"nombre": nombre, "ok": False, "detalle": f"no terminó en {tope / 60:.0f} minutos"}
    except Exception as e:  # noqa: BLE001
        # el mensaje puede traer un pedazo de la pagina (nombres): al registro y al aviso, solo que clase de error fue
        log.info("[chequeo] %s: %s", nombre, e.__class__.__name__)
        return {"nombre": nombre, "ok": False, "detalle": f"se cayó al probarlo ({e.__class__.__name__})"}


async def revisar(estado, pruebas=PRUEBAS, pausa: float = OTRA_VEZ, obligado: bool = False) -> dict:
    """Corre todo, uno a la vez, y guarda el resultado. Ocupado: empezaste a usarlo (obligado=True no espera)."""
    async with estado.__dict__.setdefault("_candado_chequeo", asyncio.Lock()):
        t0, carpeta = time.monotonic(), estado.cfg.carpeta
        antes, partes = leer(carpeta), []
        # al empezar: si algo cambia a mitad, lo nuevo queda por revisar
        ahora_es = await asyncio.to_thread(version, carpeta)
        ultima = float(getattr(estado.asistente, "_ultima", 0) or 0)
        for nombre, prueba, tope in pruebas:
            if not obligado and _lo_usas(estado, ultima):
                raise Ocupado
            r = await _probar(estado, nombre, prueba, tope)
            if r["ok"] is False:
                await asyncio.sleep(pausa)
                if not obligado and _lo_usas(estado, ultima):
                    raise Ocupado
                r = await _probar(estado, nombre, prueba, tope)
            r["seguidas"] = 0 if r["ok"] is not None else 1 + next(
                (int(p.get("seguidas") or 0) for p in antes.get("partes") or [] if p.get("nombre") == nombre), 0)
            partes.append(r)
            log.log(logging.WARNING if r["ok"] is False else logging.INFO, "[chequeo] %s: %s%s", nombre,
                    {True: "bien, ", False: "MAL, ", None: "sin comprobar, "}[r["ok"]], r["detalle"])
        res = {"version": ahora_es, "cuando": time.time(),
               "segundos": round(time.monotonic() - t0), "ok": all(p["ok"] is not False for p in partes), "partes": partes,
               "avisado": antes.get("avisado") or {}}
        _guardar(carpeta, res)
        return res


def _guardar(carpeta: Path, res: dict):
    try:
        (Path(carpeta) / "chequeo.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as e:
        log.warning("[chequeo] no pude guardar el resultado: %s", e.__class__.__name__)


def _para_decir(res: dict) -> tuple[list[dict], list[dict]]:
    """Lo que falla y lo que lleva varias veces sin poderse comprobar. Lo apagado por ti no cuenta."""
    return ([p for p in res["partes"] if p["ok"] is False],
            [p for p in res["partes"] if p["ok"] is None and p["seguidas"] >= SEGUIDAS and "apagad" not in p["detalle"]
             and "ya hay un aviso" not in p["detalle"]])


def hay_novedad(res: dict, ahora: float | None = None) -> bool:
    """¿Falla algo que no te dije en los ultimos dias? Pieza por pieza: otra pantalla rota es otra cosa. Lo que ya funciona se olvida,
    asi si vuelve a romperse se dice. Lo apunta en res["avisado"]."""
    ahora, antes = ahora or time.time(), res.get("avisado") or {}
    mal, ciegas = _para_decir(res)
    fallan = [f"{p['nombre']}: {c}" for p in mal + ciegas for c in p.get("cuales") or [str(p["ok"])]]
    nuevas = [f for f in fallan if ahora - float(antes.get(f) or 0) > REPETIR]
    res["avisado"] = {f: ahora if nuevas else antes[f] for f in fallan}
    return bool(nuevas)


def aviso(res: dict) -> tuple[str, str] | None:
    """(titulo, texto), o None si no hay nada que decir. Lo apagado por ti no se avisa nunca."""
    mal, ciegas = _para_decir(res)
    if not mal and not ciegas:
        return None
    lineas = [f"- {p['nombre']}: {p['detalle']}." for p in mal]
    lineas += [f"- {p['nombre']}: no lo puedo comprobar ({p['detalle']})." for p in ciegas]
    bien = [p["nombre"] for p in res["partes"] if p["ok"]]
    if bien:
        lineas.append(f"- Funciona: {', '.join(bien)}.")
    return "🛠️ Algo de Halo no funciona" if mal else "🛠️ Algo de Halo sin comprobar", "Me revisé y encontré esto:\n" + "\n".join(lineas)


async def programar(estado):
    await asyncio.sleep(AL_ARRANCAR)
    hecho: dict = {}        # tambien aqui: si el archivo no se puede escribir, no se repite cada cinco minutos
    espera = time.time()    # desde cuando toca y no hay un rato libre
    while True:
        try:
            # la web se actualiza sin reiniciar el cerebro: la version se mira cada vez
            ahora_es = await asyncio.to_thread(version, estado.cfg.carpeta)
            if not toca(hecho or leer(estado.cfg.carpeta), ahora_es):
                espera = time.time()
            elif libre(estado):
                hecho = res = await revisar(estado)
                espera = time.time()
                if hay_novedad(res) and (a := aviso(res)) is not None:
                    # sin filtro: lo callaba por "tecnico" o por parecido a otro, y nadie se enteraba de lo roto
                    await estado.proactivo.avisar(a[1], a[0], clave=f"chequeo:{res['cuando']}", sin_filtro=True)
                _guardar(estado.cfg.carpeta, res)
            elif time.time() - espera > REPETIR:
                espera = time.time()
                await estado.proactivo.avisar("Llevo tres días sin encontrar un rato libre (o memoria) para revisar que todo funcione.",
                                              "🛠️ Algo de Halo sin comprobar", clave=f"chequeo:{espera}", sin_filtro=True)
        except Ocupado:
            log.info("[chequeo] estas usando Halo: lo dejo para despues")
        except Exception as e:  # noqa: BLE001
            log.warning("[chequeo] no pude revisar: %s", e.__class__.__name__)
        await asyncio.sleep(CADA)

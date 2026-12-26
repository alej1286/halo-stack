"""Auditoria de la memoria: cada dato tiene que decir de donde sale.

Para cada recuerdo busca, sin ningun modelo, el pedazo de una fuente que lo respalda:
- lo que tu escribiste o dijiste en el chat o en una llamada (tus mensajes, no las respuestas de Halo),
- los avisos que Halo te mando con lo que leyo (correos, grupos, documentos),
- tus notas de Google Keep,
- los documentos de tu biblioteca.

Un recuerdo queda respaldado si TODOS sus nombres, fechas y cifras estan en ese pedazo (la misma regla con la que se
revisa antes de guardar, verdad.sin_respaldo) y ademas comparte la mayoria de sus palabras importantes. Se guarda
la referencia y la cita en el recuerdo (columnas ref y cita) para poder ver siempre de donde salio.

Lo que no tiene respaldo en ninguna fuente no se borra: pasa a la cuarentena (se puede rescatar) con el motivo.
Los habitos ("suele preguntar por...") son deducciones de tus preguntas por diseno: se marcan como deducidos.
"""
from __future__ import annotations

import gzip
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

from . import verdad

log = logging.getLogger("cerebro")

ORIGENES_TUYOS = ("telefono", "web", "reloj", "llamada", "voz", "halo", "app")
VACIAS = set("""el la los las un una unos unas de del al a en y o u que se su sus mi mis tu tus es son fue ser
esta este esto estos estas ese esa eso para por con sin sobre como mas pero ya le les lo no si al usuario usuaria
tiene tienen tenia hay entre desde hasta cuando donde quien cual cuales muy tambien otro otra otros otras dijo
segun fecha numero nombre caso dato datos parte""".split())
# palabras con mayuscula que el modelo traduce del ingles (Border Patrol -> Patrulla Fronteriza): no son nombres
TRADUCIDAS = {"patrulla", "tecnologias", "correcciones", "solicitud", "aviso", "recibo", "permiso", "trabajo",
              "licencia", "pasaporte", "acta", "nacimiento", "matrimonio", "certificado", "formulario", "orden",
              "liberacion", "ley", "ajuste", "cubano", "cubana", "salud", "refugiados", "seguro", "social"}
VENTANA = 700
PASO = 350


def _pal(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9ñ]+", verdad.plano(t or "").lower())]


def _clave(t: str) -> set[str]:
    return {w for w in _pal(t) if (len(w) >= 4 or w.isdigit()) and w not in VACIAS}


def anclas(texto: str) -> list[str]:
    """Lo que hace comprobable un dato: nombres propios, cifras de 3+ digitos, fechas, marcadores de la boveda,
    correos y enlaces. (Un dato sin anclas, como "el usuario habla español", no se puede comprobar solo.)"""
    t = texto or ""
    out = re.findall(r"‹B\d+›|[\w.+-]+@[\w-]+\.[\w.]+|https?://\S+|\b\d{1,2}/\d{1,2}/\d{2,4}\b", t)
    out += [x for x in re.findall(r"\d[\d,.]{2,}\d|\d{3,}", t)]
    out += [m for m in verdad.nombres_sin_respaldo(t, "")
            if not re.match(r"\d", m) and verdad.plano(m).lower() not in TRADUCIDAS]
    vistos = []
    for x in out:
        if x not in vistos:
            vistos.append(x)
    return vistos


_FORMAS: dict[str, tuple[str, str, list[str]]] = {}


def _forma(a: str) -> tuple[str, str, list[str]]:
    """(digitos si es una cifra de 3+, forma plana en minusculas, formas de escribir la fecha si es una fecha).
    Una fecha se busca de todas las formas (31/12/2025, 12/31/2025, December 31, 2025, 31 de diciembre...): los
    documentos de EE. UU. ponen el mes primero."""
    f = _FORMAS.get(a)
    if f is None:
        formas: list[str] = []
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", a)
        if m:
            x, y, an = int(m.group(1)), int(m.group(2)), int(m.group(3))
            an = an + 2000 if an < 100 else an
            for d, mes in ((x, y), (y, x)):
                if 1 <= d <= 31 and 1 <= mes <= 12:
                    formas += [verdad.plano(z).lower() for z in verdad._formas_de_fecha(d, mes, an)]
        d = re.sub(r"\D", "", a)
        f = _FORMAS[a] = ("" if formas else (d if len(d) >= 3 else ""), verdad.plano(a).lower(), formas)
    return f


class Fuente:
    """Una fuente completa (un documento, una nota, un aviso, un mensaje tuyo)."""

    def __init__(self, ref: str, texto: str):
        self.ref, self.texto = ref, texto
        self.plano = verdad.plano(texto).lower()
        self.digitos = re.sub(r"\D", "", texto)

    def podria(self, anc: list[str]) -> bool:
        """Filtro rapido antes de la comprobacion fina: cada ancla esta (como texto o como digitos)."""
        for a in anc:
            d, p, fechas = _forma(a)
            if fechas:
                if not any(z in self.plano for z in fechas):
                    return False
            elif d:
                if d not in self.digitos:
                    return False
            elif p not in self.plano:
                return False
        return True


class Corpus:
    """Todas las fuentes en pedazos con un indice de palabras (para no comparar cada recuerdo con todo)."""

    def __init__(self):
        self.trozos: list[tuple[str, str]] = []  # (ref, texto)
        self.indice: dict[str, set[int]] = {}
        self.fuentes: list[Fuente] = []

    def agregar(self, ref: str, texto: str):
        texto = (texto or "").strip()
        if not texto:
            return
        self.fuentes.append(Fuente(ref, texto))
        pasos = range(0, max(1, len(texto) - VENTANA // 2), PASO) if len(texto) > VENTANA else [0]
        for i in pasos:
            t = texto[i:i + VENTANA]
            n = len(self.trozos)
            self.trozos.append((ref, t))
            for w in _clave(t):
                self.indice.setdefault(w, set()).add(n)

    def respaldo(self, texto: str, vale=None) -> tuple[str, str, float] | None:
        """(ref, cita, parecido) del mejor pedazo que respalda el texto, o None. vale(ref) filtra las fuentes."""
        claves = _clave(texto)
        if not claves:
            return None
        votos: dict[int, int] = {}
        for w in claves:
            for n in self.indice.get(w, ()):
                votos[n] = votos.get(n, 0) + 1
        mejores = sorted(votos.items(), key=lambda x: -x[1])[:40]
        for n, v in mejores:
            parecido = v / len(claves)
            if parecido < 0.5:
                break
            ref, t = self.trozos[n]
            if vale is not None and not vale(ref):
                continue
            if not verdad.sin_respaldo(texto, t):
                return ref, _cita(texto, t), round(parecido, 2)
        return None


    def por_anclas(self, texto: str, extra: list[Fuente] | None = None, vale=None) -> tuple[str, str, float] | None:
        """Para datos traducidos o resumidos (un documento en ingles, un correo): la fuente completa donde estan
        TODOS sus nombres, fechas y cifras (al menos 2). Devuelve (ref, cita, parecido) o None."""
        a = anclas(texto)
        if len(a) < 2:
            return None
        mejor = None
        for f in (extra or []) + self.fuentes:
            if vale is not None and not vale(f.ref):
                continue
            if f.podria(a) and not verdad.sin_respaldo(texto, f.texto):
                cerca = _cita(texto, f.texto)
                p = len(_clave(texto) & _clave(f.texto)) / max(1, len(_clave(texto)))
                if mejor is None or p > mejor[2]:
                    mejor = (f.ref, cerca, round(p, 2))
        return mejor

    def faltan_en_todas(self, texto: str) -> list[str]:
        """Nombres, fechas y cifras del dato que no aparecen en NINGUNA fuente (senal de invento)."""
        # cada nombre, fecha o cifra que no esta escrito en ninguna fuente (ni como texto ni como digitos)
        return [a for a in anclas(texto) if not any(f.podria([a]) for f in self.fuentes)]


def _cita(texto: str, trozo: str, largo: int = 280) -> str:
    """El pedazo del trozo (de ~280 letras) que mas palabras comparte con el texto."""
    claves = _clave(texto)
    if len(trozo) <= largo:
        return trozo.strip()
    mejor, pos = -1, 0
    for i in range(0, len(trozo) - largo + 1, 40):
        v = len(claves & _clave(trozo[i:i + largo]))
        if v > mejor:
            mejor, pos = v, i
    return trozo[pos:pos + largo].strip()


def armar_corpus(mem, carpeta: Path, boveda=None) -> Corpus:
    return corpus_de(_fuentes_crudas(mem, boveda), carpeta)


def corpus_de(fuentes: list[tuple[str, str]], carpeta: Path | None) -> Corpus:
    """El corpus con las fuentes dadas (ref, texto) y los documentos de la biblioteca (se leen aqui: asi el otro
    proceso no recibe megas de texto por el tubo)."""
    c = Corpus()
    for ref, t in fuentes:
        c.agregar(ref, t)
    bib = Path(carpeta) / "biblioteca" if carpeta else None
    if bib is not None and bib.exists():
        for f in sorted(bib.glob("*.txt.gz")):
            try:
                t = gzip.open(f, "rt", encoding="utf-8", errors="replace").read()
            except Exception:
                continue
            c.agregar(f"documento: {f.name[:-7]}", t)
    return c


def _fuentes_crudas(mem, boveda=None) -> list[tuple[str, str]]:
    """Tus mensajes, los avisos, Keep y tus notas de la boveda (tapadas), como (ref, texto)."""
    c: list[tuple[str, str]] = []
    tapar = (lambda t: boveda.tapar(t or "")) if boveda is not None else (lambda t: t or "")
    with mem._lock:
        conv = mem.db.execute("SELECT id, ts, origen, pregunta, respuesta FROM conversaciones").fetchall()
        try:
            keep = mem.db.execute("SELECT titulo, texto FROM keep_notas").fetchall()
        except Exception:  # todavia no se leyo Keep
            keep = []
    for r in conv:
        fecha = datetime.fromtimestamp(r["ts"]).strftime("%d/%m/%Y")
        if r["origen"] == "aviso":
            # lo que Halo te aviso que leyo (correo, grupo, documento): la pregunta es el titulo del aviso
            c.append((f"aviso del {fecha}: {(r['pregunta'] or '')[:60]}", f"{r['pregunta']}\n{r['respuesta']}"))
        elif r["origen"] in ORIGENES_TUYOS or r["origen"] not in ("aviso", "sistema"):
            c.append((f"lo dijiste el {fecha} ({r['origen']})", tapar(r["pregunta"])))
    for r in keep:
        c.append((f"Keep: {(r['titulo'] or 'nota')[:60]}", r["texto"] or ""))
    if boveda is not None:
        import contextlib
        with contextlib.suppress(Exception):
            for x in boveda.lista():
                if x.get("categoria") == "nota":
                    c.append((f"nota guardada: {(x.get('titulo') or '')[:50]}",
                              boveda.tapar(boveda.valor(x["id"]) or "")))
    return c


# El trabajo pesado (comparar cientos de datos con megas de texto) va en OTRO proceso: en un hilo del cerebro se
# peleaba el candado de Python con todo lo demas y el cerebro quedaba trabado hasta 36 s (nada respondia).
EN_PROCESO = True


def _en_proceso(fn, *args):
    if not EN_PROCESO:
        return fn(*args)
    import concurrent.futures
    import multiprocessing
    with concurrent.futures.ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as ex:
        return ex.submit(fn, *args).result()


def _extracto(texto: str, ref: str, corpus: Corpus, limite: int = 8) -> str:
    """Los pedazos de una fuente donde estan los nombres, fechas y cifras del dato (para guardarlo con su fuente
    sin pasar el documento entero, que trababa la revision al guardar)."""
    a = anclas(texto) or []
    trozos = [t for r, t in corpus.trozos if r == ref]
    elegidos = [t for t in trozos if any(Fuente(ref, t).podria([x]) for x in a)] or trozos[:2]
    return "\n…\n".join(elegidos[:limite])


# de donde viene cada dato segun quien lo guardo: ahi se busca primero su fuente
ORIGEN_FUENTE = {"usuario": ("lo dijiste",), "keep": ("Keep:", "nota guardada:"), "archivo": ("documento:",)}
# referencias que no dicen de donde salio el dato: se vuelven a buscar en cada revision
REF_A_REHACER = ("lo que Halo leyó", "documento", "Keep", "aviso", "nota guardada", "investigaci", "no encontr",
                 "sin fuente", "calendario_ver", "drive_leer", "gmail_buscar")


def _clasificar(r, corpus: Corpus, extra: list[Fuente] | None = None) -> tuple[str, str, str, list]:
    """(estado, ref, cita, faltan). estado: respaldado | tuyo | deducido | inventado | sin_comprobar."""
    o, texto = r["origen"] or "?", r["texto"]
    if o == "habitos" or r["tipo"] == "habito":
        return "deducido", "deducido de tus preguntas (hábito)", "", []
    t = texto.split(":", 1)[-1] if r["tipo"] == "diario" else texto

    def buscar(vale):
        h = corpus.respaldo(t, vale) or corpus.por_anclas(t, extra, vale)
        if h is None and len(t) > 160:
            frases = [f for f in re.split(r"(?<=[.;])\s+", t) if len(f) > 20]
            partes = [corpus.respaldo(f, vale) or corpus.por_anclas(f, extra, vale) for f in frases]
            if partes and all(partes):
                h = (partes[0][0], " … ".join(p[1][:120] for p in partes[:3]), 0.5)
        return h

    # primero la fuente de donde vino (lo que dijiste, tu nota de Keep, el documento); despues cualquier fuente
    # original. Un aviso de Halo NO es fuente: es un resumen que escribio Halo (antes un dato tuyo podia quedar
    # "De: aviso de tus grupos de WhatsApp", o un dato del trabajo "De: un expediente de inmigracion" que no lo dice)
    propia = ORIGEN_FUENTE.get(o)
    h = buscar(lambda ref: ref.startswith(propia)) if propia else None
    # lo que dijiste tu se respalda con tus palabras: un documento que comparte un apellido no es su fuente
    if h is None and o not in ("usuario", "keep"):
        h = buscar(lambda ref: not ref.startswith("aviso"))
    if h:
        return "respaldado", h[0], h[1], []
    if o == "keep":  # vino de tus notas de Keep aunque no se encuentre el pedazo exacto (la nota cambio)
        return "tuyo", "de tus notas de Keep", texto, []
    if o == "usuario":
        cuando = datetime.fromtimestamp(r["creado"]).strftime("%d/%m/%Y") if r["creado"] else ""
        return "tuyo", f"lo dijiste tú (guardado el {cuando})", texto, []
    faltan = corpus.faltan_en_todas(t)
    if faltan:
        return "inventado", "", "", faltan
    return "sin_comprobar", "", "", []


def auditar(mem, carpeta: Path, boveda=None, aplicar: bool = False, extra: dict | None = None) -> dict:
    """Revisa todos los recuerdos. Con aplicar=True guarda la referencia y la cita de los respaldados y pasa a la
    cuarentena los que no tienen respaldo en ninguna fuente."""
    t0 = time.time()
    fuentes = _fuentes_crudas(mem, boveda)
    with mem._lock:
        filas = [dict(f) for f in mem.db.execute(
            "SELECT id, texto, origen, tipo, ref, cita, creado FROM recuerdos").fetchall()]
    ext = {k: [(f.ref, f.texto) for f in v] for k, v in (extra or {}).items()}
    calc = _en_proceso(_calcular, fuentes, str(carpeta), filas, ext)
    rep = {"total": len(filas), "trozos": calc["trozos"], "fuentes": calc["fuentes"], "estados": {},
           "por_origen": {}, "inventados": [], "sin_comprobar": [], "ya_tenian": 0}
    cambios: list[tuple[int, str, str]] = []
    for r in filas:
        o = r["origen"] or "?"
        if r["id"] not in calc["res"]:
            rep["ya_tenian"] += 1
            continue
        est, ref, cita, faltan = calc["res"][r["id"]]
        rep["estados"][est] = rep["estados"].get(est, 0) + 1
        po = rep["por_origen"].setdefault(o, {})
        po[est] = po.get(est, 0) + 1
        if est in ("respaldado", "tuyo", "deducido"):
            cambios.append((r["id"], ref, cita))
        elif est == "inventado":
            rep["inventados"].append({"id": r["id"], "origen": o, "texto": r["texto"], "faltan": faltan})
        else:
            rep["sin_comprobar"].append({"id": r["id"], "origen": o, "texto": r["texto"]})
    rep["segundos"] = round(time.time() - t0, 1)
    if aplicar:
        with mem._lock:
            for id_, ref, cita in cambios:
                mem.db.execute("UPDATE recuerdos SET ref=?, cita=? WHERE id=?", (ref[:120], (cita or "")[:400], id_))
            for x in rep["sin_comprobar"]:
                mem.db.execute("UPDATE recuerdos SET ref=? WHERE id=?",
                               ("sin fuente guardada: no se pudo comprobar", x["id"]))
            # no se borran: su fuente puede ser algo que la auditoria no puede releer (tus contactos, un correo
            # viejo, un mensaje de WhatsApp). Pasan a "por confirmar": Halo no los da por seguros y te aparecen en
            # Memoria para que digas si son ciertos.
            for x in rep["inventados"]:
                mem.db.execute("UPDATE recuerdos SET confianza='por_confirmar', revisado=NULL, ref=? WHERE id=?",
                               (("no encontré en ninguna fuente: " + ", ".join(x["faltan"][:4]))[:120], x["id"]))
                mem._motivo(x["id"], "actualizado", "auditoría: por confirmar (datos sin fuente encontrada)")
        rep["aplicado"] = True
    return rep


def _calcular(fuentes: list[tuple[str, str]], carpeta: str, filas: list[dict], extra: dict) -> dict:
    """La parte pesada de auditar (va en otro proceso): {id: (estado, ref, cita, faltan)}."""
    corpus = corpus_de(fuentes, Path(carpeta))
    res = {}
    for r in filas:
        ref = str(r["ref"] or "")
        if ref and r["cita"] and not ref.startswith(REF_A_REHACER) and "_ver" not in ref and "_buscar" not in ref:
            continue
        ext = [Fuente(a, b) for a, b in extra.get(r["id"], extra.get(str(r["id"]), []))]
        res[r["id"]] = _clasificar(r, corpus, ext)
    return {"res": res, "trozos": len(corpus.trozos), "fuentes": len(corpus.fuentes)}


def _calcular_rescate(fuentes: list[tuple[str, str]], carpeta: str, filas: list[dict]) -> list[dict]:
    """Que datos de la cuarentena tienen ahora fuente original (va en otro proceso)."""
    corpus = corpus_de(fuentes, Path(carpeta))
    por_ref: dict[str, str] = {}
    for f in corpus.fuentes:
        por_ref.setdefault(f.ref, f.texto)
    out = []
    for r in filas:
        t = (r["texto"] or "").strip()
        # formatos internos que no son una frase para la memoria
        if not t or re.match(r"^\w+_de_\w+:|^asistente \(\?\):", t):
            continue
        h = corpus.respaldo(t) or corpus.por_anclas(t)
        if not h or h[0].startswith("aviso"):
            continue  # solo vuelve con una fuente original (un aviso es un resumen que escribio Halo)
        if verdad.sin_respaldo(t, por_ref.get(h[0], h[1])):
            continue
        ext = _extracto(t, h[0], corpus)
        if verdad.sin_respaldo(t, ext):
            ext = por_ref.get(h[0], h[1])  # los datos estan repartidos: va la fuente entera
        out.append({"id": r["id"], "texto": t, "origen": r["origen"], "ref": h[0], "fuente": ext})
    return out


async def buscar_en_correos(google, mem, carpeta: Path, boveda=None, maximo: int = 120) -> dict:
    """Para los datos que no se encontraron en la PC: busca en tus correos (Gmail) por sus nombres y cifras mas
    raros y devuelve {id_recuerdo: [Fuente(correo)]} para comprobarlos contra el correo completo."""
    import asyncio
    import base64
    rep = await asyncio.to_thread(auditar, mem, carpeta, boveda, False)  # sin trabar el cerebro
    pendientes = rep["inventados"] + rep["sin_comprobar"]
    out: dict[int, list[Fuente]] = {}
    gmail = "https://gmail.googleapis.com/gmail/v1/users/me"

    def texto(parte: dict) -> str:
        if parte.get("mimeType") == "text/plain" and parte.get("body", {}).get("data"):
            return base64.urlsafe_b64decode(parte["body"]["data"]).decode("utf-8", "ignore")
        for p in parte.get("parts", []) or []:
            if t := texto(p):
                return t
        if parte.get("mimeType") == "text/html" and parte.get("body", {}).get("data"):
            html = base64.urlsafe_b64decode(parte["body"]["data"]).decode("utf-8", "ignore")
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
        return ""

    for x in pendientes[:maximo]:
        a = [y for y in anclas(x["texto"]) if not y.startswith("‹") and not re.match(r"\d{1,2}/\d", y)]
        a = sorted(a, key=len, reverse=True)[:3]
        if not a:
            continue
        try:
            ids: list[str] = []
            # primero las dos anclas juntas; si no aparece nada, cada una por separado
            for q in [" ".join(f'"{y}"' for y in a[:2])] + [f'"{y}"' for y in a]:
                r = await google.api("GET", f"{gmail}/messages", params={"q": q, "maxResults": 3})
                ids = [m["id"] for m in r.json().get("messages", [])]
                if ids:
                    break
            fuentes = []
            # tu calendario (citas, cumpleanos, aniversarios)
            for y in a[:2]:
                with __import__("contextlib").suppress(Exception):
                    ev = (await google.api("GET", "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                                           params={"q": y, "maxResults": 5, "singleEvents": "true",
                                                   "timeMin": "2015-01-01T00:00:00Z"})).json()
                    for e in ev.get("items", []):
                        inicio = (e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date") or ""
                        t = f"{e.get('summary', '')}\n{e.get('description', '')}\n{e.get('location', '')}\n{inicio}"
                        fuentes.append(Fuente(f"calendario: {e.get('summary', '')[:50]} ({inicio[:10]})",
                                              boveda.tapar(t) if boveda is not None else t))
            for i in ids:
                m = (await google.api("GET", f"{gmail}/messages/{i}", params={"format": "full"})).json()
                h = {z["name"]: z["value"] for z in m.get("payload", {}).get("headers", [])}
                cuerpo = texto(m.get("payload", {}))
                t = f"{h.get('Subject', '')}\n{h.get('From', '')}\n{h.get('Date', '')}\n{cuerpo}"
                if boveda is not None:
                    t = boveda.tapar(t)
                fuentes.append(Fuente(f"correo: {h.get('Subject', '(sin asunto)')[:60]} ({h.get('Date', '')[:16]})",
                                      t[:20000]))
            if fuentes:
                out[x["id"]] = fuentes
        except Exception as e:  # noqa: BLE001
            log.info("[auditoria] no pude buscar en correos: %s", str(e)[:120])
            if "Quota exceeded" in str(e) or "429" in str(e):
                await asyncio.sleep(60)  # cupo por minuto de Gmail: esperar y seguir con el siguiente
        await asyncio.sleep(0.6)  # sin pasarse del cupo por minuto de Gmail
    return out


def guardar_reporte(carpeta: Path, rep: dict):
    (Path(carpeta) / "auditoria_memoria.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")


async def rescatar_cuarentena(mem, carpeta: Path, boveda=None, aplicar: bool = False) -> dict:
    """Datos que quedaron en la cuarentena por "no esta en la fuente" cuando la revision no reconocia nombres
    traducidos ("Policía" por "Police"), abreviados ("Texas" por "TX") o fechas en orden de EE. UU.: si ahora SI
    estan respaldados en una fuente, vuelven a la memoria con su fuente y su cita."""
    import asyncio
    fuentes = await asyncio.to_thread(_fuentes_crudas, mem, boveda)
    with mem._lock:
        filas = [dict(f) for f in mem.db.execute("SELECT id, texto, origen, motivo FROM cuarentena WHERE motivo LIKE "
                                                 "'no esta en la fuente%'").fetchall()]
    buenos = await asyncio.to_thread(_en_proceso, _calcular_rescate, fuentes, str(carpeta), filas)
    rep = {"revisados": len(filas), "rescatables": len(buenos), "rescatados": 0, "ejemplos": []}
    for x in buenos:
        if len(rep["ejemplos"]) < 8:
            rep["ejemplos"].append({"texto": x["texto"][:140], "fuente": x["ref"]})
        if aplicar:
            # la fila vieja sale siempre: si otra regla lo rechaza, agregar() lo deja otra vez en la cuarentena
            # con el motivo nuevo (asi no queda repetido)
            nuevo = await mem.agregar(x["texto"], x["origen"] or "archivo", fuente=x["fuente"], ref=x["ref"])
            with mem._lock:
                mem.db.execute("DELETE FROM cuarentena WHERE id=?", (x["id"],))
            rep["rescatados"] += 1 if nuevo else 0
            await asyncio.sleep(0)
    return rep

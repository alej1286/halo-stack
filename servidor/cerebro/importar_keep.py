"""Revisar las notas de Google Keep del usuario y guardarlas en la boveda.

1. El navegador de Halo (con su sesion de Google) lee cada nota.
2. Antes de que ningun modelo la vea, los secretos (contrasenas, cuentas, tarjetas, numeros de identidad) se guardan
   cifrados y en el texto quedan marcadores ‹Bn›.
3. La nota entera tambien se guarda cifrada (categoria "nota"): no queda en claro en la base de datos.
4. Claude lee la nota YA TAPADA (sin ningun secreto: solo marcadores; las de accesos no las lee ningun modelo) y dice
   que tipo de informacion es (contacto, tramite, finanzas, salud, idea, receta...), un titulo, un resumen y si sigue
   vigente. Nunca mientras hablas con Halo, y nunca con el modelo grande de la PC (le quitaba memoria a la voz). La nota queda guardada por tipo en
   keep_notas (con marcadores) para encontrarla cuando la pidas, y sus datos duraderos pasan a la memoria solo si todo
   lo que dicen esta en la nota (nada inventado).
"""
from __future__ import annotations

import contextlib
import json
import logging
import re
import time

log = logging.getLogger("cerebro")

TIPOS = {"acceso": "Accesos y cuentas", "contacto": "Contactos", "direccion": "Direcciones", "tramite": "Trámites y "
         "documentos", "finanzas": "Dinero y pagos", "salud": "Salud", "trabajo": "Trabajo", "familia": "Familia",
         "tarea": "Pendientes", "idea": "Ideas y proyectos", "receta": "Recetas", "compras": "Compras",
         "aprendizaje": "Estudio y aprendizaje", "otro": "Otras"}

PROMPT = """Esta es una nota del usuario (de su Google Keep). Los marcadores como ‹B3› son datos protegidos: si un \
dato los necesita, copialos exactamente igual; nunca los cambies ni adivines lo que esconden.
1) "tipo": que clase de informacion es, UNA de: {tipos}.
2) "titulo": de que trata, en pocas palabras. "resumen": una frase con lo esencial.
3) "vigente": false si es pasajera o ya paso (lista de compras vieja, recordatorio vencido, apunte sin sentido).
4) "datos": SOLO datos duraderos y utiles sobre el usuario y su vida (personas y su relacion con el, lugares \
donde vive o vivio, cuentas o servicios por nombre, fechas importantes, tramites). Maximo 6, cada uno en una frase \
completa. Solo lo que la nota dice, sin deducir ni completar. La nota puede ser vieja: lo que puede haber cambiado \
(planes, deseos, pendientes, cuantos dias faltan, si tiene o no tiene algo) va como lo que la nota dice, no como \
algo de hoy ("En una nota de Keep, el usuario anoto que queria estudiar una maestria"). NO son datos: informacion \
general que no es de su vida (direcciones, horarios, telefonos o paginas de negocios con los que no tiene relacion, \
coordenadas, comandos de programacion, enlaces, recetas, apuntes de estudio, precios de una lista vieja).
Responde solo JSON: {{"tipo": "...", "titulo": "...", "resumen": "...", "vigente": true, "datos": ["..."]}}

NOTA:
{nota}"""

ESTADO: dict = {"estado": "sin empezar"}

ESQUEMA = """
CREATE TABLE IF NOT EXISTS keep_notas (
    id INTEGER PRIMARY KEY,
    huella TEXT NOT NULL UNIQUE,       -- de la nota original (si cambia en Keep, es otra version)
    tipo TEXT NOT NULL DEFAULT 'otro',
    titulo TEXT NOT NULL DEFAULT '',
    resumen TEXT NOT NULL DEFAULT '',
    texto TEXT NOT NULL,               -- la nota con los secretos tapados (marcadores)
    vigente INTEGER NOT NULL DEFAULT 1,
    creado REAL NOT NULL
);
"""


# una nota de accesos aunque el secreto no tenga una forma reconocible: no la lee ningun modelo
_SENSIBLE = re.compile(
    r"(?i)\b(passwords?|contrase[nñ]as?|clave|pin|passcode|backup codes?|c[oó]digos? de (respaldo|recuperaci[oó]n)|"
    r"recovery|recuperaci[oó]n|seed|semilla|wallet|billetera|private key|llave privada|secret|keys?\b|token|2fa|"
    r"authenticator|ssn|social security|seguro social|routing|member|miembro|account number|n[uú]mero de cuenta|"
    r"cvv|tarjeta de cr[eé]dito)\b")


def es_sensible(texto: str) -> bool:
    from .boveda import detectar
    return bool(_SENSIBLE.search(texto or "")) or any(c == "contrasena" for _, _, c, _ in detectar(texto or ""))


def _parecida(a: str, b: str) -> bool:
    import difflib
    a, b = " ".join(a.split()).lower(), " ".join(b.split()).lower()
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def copias_de(b, titulo: str, texto: str) -> list[int]:
    """Las notas de la boveda con ese titulo que son la misma nota (casi el mismo texto): copias de una relectura."""
    return [x["id"] for x in b.lista() if x["categoria"] == "nota" and x["titulo"] == titulo
            and _parecida(b.valor(x["id"]) or "", texto)]


def copias_repetidas(b) -> list[dict]:
    """Copias de la misma nota de Keep en la boveda: se queda la mas nueva de cada grupo. Solo titulos e ids (nunca
    el contenido)."""
    grupos: dict[str, list[dict]] = {}
    for x in b.lista():
        if x["categoria"] == "nota" and str(x["titulo"]).startswith("Nota de Keep"):
            grupos.setdefault(x["titulo"], []).append(x)
    out = []
    for titulo, xs in grupos.items():
        xs = sorted(xs, key=lambda x: -x["id"])  # la mas nueva primero
        quedan: list[tuple[int, str]] = []
        for x in xs:
            v = b.valor(x["id"]) or ""
            igual = next((i for i, w in quedan if _parecida(v, w)), None)
            if igual is None:
                quedan.append((x["id"], v))
            else:
                out.append({"id": x["id"], "titulo": titulo, "queda": igual})
    return out


def titulo_seguro(tapada: str, sensible: bool) -> str:
    """Un titulo que no revela nada: las primeras palabras (sin numeros ni marcadores) y nada si es de accesos."""
    import re as _re
    primera = next((ln.strip() for ln in (tapada or "").splitlines() if ln.strip()), "")
    palabras = [w for w in primera.split() if not _re.search(r"\d|‹|@|/", w)][:5]
    if sensible:  # solo la primera palabra (el servicio): la segunda puede ser ya parte de una frase secreta
        return f"Accesos: {palabras[0]}" if palabras and len(palabras[0]) <= 20 else "Nota de accesos"
    return " ".join(palabras)[:50] or "Nota de Keep"


def corregir_titulos(estado) -> int:
    """Titulos de notas en la boveda y en keep_notas con las reglas de ahora (sin reclasificar nada)."""
    b, mem, n = estado.boveda, estado.mem, 0
    for x in b.lista():
        if x["categoria"] == "nota" and str(x["titulo"]).startswith("Nota de Keep"):
            with contextlib.suppress(Exception):
                v = b.valor(x["id"]) or ""
                t = f"Nota de Keep: {titulo_seguro(b.tapar(v), es_sensible(v))}"
                if t != x["titulo"] and b.renombrar(x["id"], t):
                    n += 1
    preparar(mem)
    with mem._lock:
        for f in mem.db.execute("SELECT id, titulo FROM keep_notas WHERE tipo='acceso'").fetchall():
            t = titulo_seguro(f["titulo"].replace("Accesos: ", ""), True)
            if t != f["titulo"]:
                mem.db.execute("UPDATE keep_notas SET titulo=? WHERE id=?", (t, f["id"]))
                n += 1
    return n


def ssn_bajo_nombres(estado) -> list[str]:
    """Patron de tus notas: el nombre de una persona y debajo su numero ("Juan Perez" / "123456789"). En una nota
    que ya tiene Seguros Sociales (o dice "social"/"SSN"), un numero de 9 digitos que puede ser SSN, en la linea
    de abajo de un nombre, es el Seguro Social de esa persona. Se guarda con su nombre; de quien es lo decide el
    nombre de arriba (titular). Devuelve los titulos guardados (sin el valor)."""
    b = estado.boveda
    from .boveda import Boveda
    ssn_conocidos = {re.sub(r"\D", "", b.valor(x["id"]) or "") for x in b.lista()
                     if re.search(r"(?i)seguro social|ssn", x["titulo"])}
    hechos = []
    for x in b.lista():
        if x["categoria"] != "nota":
            continue
        v = b.valor(x["id"]) or ""
        digitos = {re.sub(r"\D", "", m.group(0)) for m in re.finditer(r"\d[\d -]{7,12}\d", v)}
        if not (re.search(r"(?i)\b(ssn|social|seguro|ss)\b", v) or digitos & ssn_conocidos):
            continue
        lineas = [ln.strip() for ln in v.splitlines() if ln.strip()]
        for prev, ln in zip(lineas, lineas[1:]):
            m = re.fullmatch(r"(?:[A-Za-z#.]{0,12}\s*[:#]?\s*)?(\d{3}[- ]?\d{2}[- ]?\d{4})", ln)
            nombre = re.fullmatch(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){0,4}\s*:?", prev)
            if m and nombre and Boveda.es_ssn(m.group(1)) and re.sub(r"\D", "", m.group(1)) not in ssn_conocidos:
                b.guardar(m.group(1), "Seguro Social (SSN), de tu nota de Keep", "identidad", "keep")
                ssn_conocidos.add(re.sub(r"\D", "", m.group(1)))
                hechos.append("Seguro Social (SSN)")
    return hechos


def numeros_reconocidos(estado) -> list[str]:
    """Sentido comun con evidencia: un numero sin etiqueta en una nota es tu Seguro Social si termina en los mismos
    4 digitos que tus documentos dicen que tiene ("numero de Seguro Social terminado en 1234"). Se guarda en la
    boveda con su nombre, para que Halo sepa que lo tiene. Devuelve los titulos guardados (sin el valor)."""
    b, mem = estado.boveda, estado.mem
    with mem._lock:
        finales = {m.group(1) for (t,) in mem.db.execute("SELECT texto FROM recuerdos WHERE lower(texto) LIKE "
                                                          "'%seguro social%' OR lower(texto) LIKE '%ssn%'")
                   for m in re.finditer(r"(?i)(?:seguro social|ssn)\D{0,40}?terminad[oa] en (\d{4})", t)}
    if not finales:
        return []
    hechos = []
    ya = {re.sub(r"\D", "", v)[-4:] for v in b._valores().values() if len(re.sub(r"\D", "", v)) == 9}
    for x in b.lista():
        if x["categoria"] != "nota":
            continue
        v = b.valor(x["id"]) or ""
        for m in re.finditer(r"(?<![\d-])(\d{3}[-. ]?\d{2}[-. ]?\d{4})(?![\d-])", v):
            d = re.sub(r"\D", "", m.group(1))
            if len(d) == 9 and d[-4:] in finales and d[-4:] not in ya:
                b.guardar(m.group(1), "Seguro Social (SSN), de tu nota de Keep", "identidad", "keep")
                ya.add(d[-4:])
                hechos.append("Seguro Social (SSN)")
    return hechos


async def reprocesar(estado) -> dict:
    """Vuelve a revisar TODAS las notas con las reglas de ahora: titulos de la boveda que no revelen nada, lo de
    accesos fuera de los modelos y de la memoria, y la clasificacion de nuevo."""
    b, mem = estado.boveda, estado.mem
    preparar(mem)
    # antes se borraba TODO lo de Keep y se volvia a crear (1697 borrados en un dia, casi todo igual que antes).
    # Ahora se vuelve a sacar con las reglas de ahora y solo cambia lo distinto: lo que sale igual se queda como
    # esta y solo se quita lo que las reglas nuevas ya no sacan de ninguna nota
    inicio = time.time()
    with mem._lock:
        viejos = {f[0]: f[1] for f in mem.db.execute(
            "SELECT id, texto FROM recuerdos WHERE origen='keep' AND fijo=0")}
    for x in b.lista():
        if x["categoria"] == "nota" and str(x["titulo"]).startswith("Nota de Keep"):
            with contextlib.suppress(Exception):
                v = b.valor(x["id"]) or ""
                t = f"Nota de Keep: {titulo_seguro(b.tapar(v), es_sensible(v))}"
                if t != x["titulo"]:
                    b.renombrar(x["id"], t)
    sacados: list[str] = []
    rep = await importar(estado, forzar=True, sacados=sacados)
    quitar = ya_no_salen(viejos, sacados)
    for rid in quitar:
        mem.ocultar(rid, motivo="ya no sale de ninguna nota de Keep con las reglas de ahora")
    with mem._lock:  # fichas de notas que ya no estan en Keep
        mem.db.execute("DELETE FROM keep_notas WHERE creado < ?", (inicio,))
    rep["quitados_por_reglas_nuevas"] = len(quitar)
    rep["sin_cambios"] = len(viejos) - len(quitar)
    # copias viejas de notas de Keep que no se podian abrir (cifradas con otro titulo): la nota sigue en Keep y ya
    # se volvio a guardar bien; la copia rota sobra
    rotas = [i for i in b.danados() if any(x["id"] == i and x["categoria"] == "nota"
                                            and str(x["titulo"]).startswith("Nota de Keep") for x in b.lista())]
    for i in rotas:
        b.borrar(i)
    rep["copias_rotas_quitadas"] = len(rotas)
    # copias viejas recortadas (Keep solo mostraba el principio de cada nota): si la nota entera ya esta guardada,
    # la recortada sobra
    notas = [(x["id"], (b.valor(x["id"]) or "").strip()) for x in b.lista()
             if x["categoria"] == "nota" and str(x["titulo"]).startswith("Nota de Keep")]
    recortadas = [i for i, v in notas if v and any(j != i and es_recorte(v, w) for j, w in notas)]
    for i in recortadas:
        b.borrar(i)
    rep["copias_recortadas_quitadas"] = len(recortadas)
    if rotas:
        log.info("[keep] %d copias de notas que no se podian abrir quitadas (ya estan guardadas de nuevo)", len(rotas))
    return rep


def es_recorte(corto: str, largo: str) -> bool:
    """La nota "corto" es el principio de "largo" tal como lo mostraba la cuadricula de Keep (con otros saltos de
    linea y "…" al final)."""
    a = re.sub(r"\s+", " ", corto.replace("…", " ")).strip()
    b = re.sub(r"\s+", " ", largo.replace("…", " ")).strip()
    if not a or len(b) <= len(a):
        return False
    return b.startswith(a[:max(20, int(len(a) * 0.9))])


def preparar(mem):
    with mem._lock:
        mem.db.executescript(ESQUEMA)


def lista(mem) -> list[dict]:
    preparar(mem)
    with mem._lock:
        return [dict(f) for f in mem.db.execute(
            "SELECT id, tipo, titulo, resumen, texto, vigente, creado FROM keep_notas ORDER BY vigente DESC, tipo, "
            "creado DESC")]


def para_el_modelo(mem, pregunta: str, maximo: int = 3) -> str:
    """Las notas de Keep que tienen que ver con la pregunta (con marcadores: ningun secreto)."""
    import re
    import unicodedata

    def palabras(t: str) -> set[str]:
        t = unicodedata.normalize("NFKD", (t or "").lower())
        return set(re.findall(r"[a-z0-9]{4,}", "".join(c for c in t if not unicodedata.combining(c))))
    p = palabras(pregunta)
    if not p:
        return ""
    notas = sorted(((len(p & palabras(f"{n['titulo']} {n['resumen']} {n['texto']}")), n) for n in lista(mem)),
                   key=lambda x: -x[0])
    elegidas = [n for k, n in notas if k >= 2][:maximo]
    if not elegidas:
        return ""
    return "\nNotas de Google Keep del usuario relacionadas (los ‹Bn› son datos protegidos):\n" + "\n".join(
        f"- [{TIPOS.get(n['tipo'], n['tipo'])}] {n['titulo']}: {n['texto'][:700]}" for n in elegidas)


def ya_no_salen(viejos: dict[int, str], sacados: list[str]) -> list[int]:
    """Recuerdos de Keep que ninguna nota vuelve a dar con las reglas de ahora (ni igual ni dicho con otras palabras)."""
    from . import anclas
    from .memoria import _plano
    planos = {" ".join(_plano(t).split()) for t in sacados}
    return [rid for rid, t in viejos.items()
            if " ".join(_plano(t).split()) not in planos
            and not any(anclas.cubre(t, n) or anclas.cubre(n, t) for n in sacados)]


async def importar(estado, maximo: int = 300, forzar: bool = False, sacados: list | None = None) -> dict:
    """Corre en segundo plano. Devuelve (y deja en ESTADO) lo que hizo. forzar: vuelve a revisar tambien las notas ya
    vistas (reglas nuevas); sacados: junta ahi cada dato que sale, se guarde o ya estuviera."""
    b, asist, mem = estado.boveda, estado.asistente, estado.mem
    if b is None:
        raise RuntimeError("La boveda no esta disponible")
    ESTADO.clear()
    ESTADO.update({"estado": "leyendo", "inicio": time.time(), "total": 0, "hechas": 0, "nuevas": 0,
                   "secretos": 0, "datos": 0})
    try:
        notas = await estado.navegador.keep_notas(maximo)
    except Exception as e:
        ESTADO.update({"estado": "error", "error": str(e)[:200]})
        raise
    # Keep no siempre carga todas las notas al desplazarse (una vez 61, otra 46): las que ya estaban guardadas
    # enteras en la boveda tambien se revisan, asi ninguna se pierde por una lectura incompleta
    vistas = {n["texto"].strip() for n in notas}
    leidas = len(notas)
    for x in b.lista():
        if x["categoria"] == "nota" and str(x["titulo"]).startswith("Nota de Keep"):
            v = (b.valor(x["id"]) or "").strip()
            if v and v not in vistas and not any(es_recorte(v, w) for w in vistas):
                notas.append({"texto": v})
                vistas.add(v)
    ESTADO.update({"estado": "clasificando", "total": len(notas), "leidas_de_keep": leidas, "por_tipo": {}})
    preparar(mem)
    import hashlib
    for nota in notas:
        texto = nota["texto"].strip()
        ESTADO["hechas"] += 1
        if len(texto) < 3:
            continue
        huella = hashlib.sha256(texto.encode("utf-8", "replace")).hexdigest()
        with mem._lock:
            if not forzar and mem.db.execute("SELECT 1 FROM keep_notas WHERE huella=?", (huella,)).fetchone():
                continue  # ya revisada y clasificada (la misma nota sin cambios)
        tapada, ids = b.tapar_nuevos(texto, "nota de Keep", "keep")
        ESTADO["secretos"] += len(ids)
        sensible = es_sensible(texto)
        titulo = titulo_seguro(tapada, sensible)
        if not b.tiene(texto):
            # la misma nota apenas cambiada (un espacio, una linea editada) reemplaza a su copia vieja: antes cada
            # relectura de Keep dejaba otra copia con el mismo titulo en la boveda
            for viejo in copias_de(b, f"Nota de Keep: {titulo}", texto):
                b.borrar(viejo)
            b.guardar(texto, f"Nota de Keep: {titulo}", "nota", "keep")
            ESTADO["nuevas"] += 1
        d = {}
        if sensible:
            # claves, codigos, frases de recuperacion, cuentas: la nota entera queda solo en la boveda; ningun modelo
            # la lee (ni el local) y aqui no se guarda su texto
            d = {"tipo": "acceso", "titulo": titulo, "resumen": "Nota con datos de acceso: está guardada cifrada en "
                 "la bóveda.", "vigente": True}
            tapada = ""
        elif len(tapada) >= 15:
            prompt = PROMPT.format(nota=tapada[:6000], tipos=", ".join(TIPOS))
            salida = ""
            # nunca mientras hablas con Halo, y con Claude (la nota ya tapada; las de accesos no llegan aqui): el
            # modelo grande de la PC se comia la memoria y la voz y la llamada se ponian lentas y entrecortadas
            with contextlib.suppress(Exception):
                await asist.esperar_calma()
            with contextlib.suppress(Exception):
                salida = await asist._completar_nube(prompt, 900, 90)
            with contextlib.suppress(Exception):
                d = json.loads(salida[salida.find("{"):salida.rfind("}") + 1] or "{}")
        tipo = str(d.get("tipo") or "otro").strip().lower()
        tipo = tipo if tipo in TIPOS else "otro"
        if (ids or sensible) and tipo == "otro":
            tipo = "acceso"  # tenia contrasenas, cuentas o numeros: es de accesos
        with mem._lock:
            mem.db.execute("INSERT OR REPLACE INTO keep_notas (huella, tipo, titulo, resumen, texto, vigente, creado) "
                           "VALUES (?,?,?,?,?,?,?)", (huella, tipo, str(d.get("titulo") or titulo)[:120],
                                                     str(d.get("resumen") or "")[:400], tapada[:8000],
                                                     0 if d.get("vigente") is False else 1, time.time()))
        ESTADO["por_tipo"][tipo] = ESTADO["por_tipo"].get(tipo, 0) + 1
        if d.get("vigente") is False or sensible:
            continue
        for x in (d.get("datos") or [])[:12]:
            if isinstance(x, str) and len(x) >= 12:
                if sacados is not None:
                    sacados.append(x.strip())
                if await mem.agregar(x.strip(), origen="keep", fuente=tapada,
                                     ref=f"Keep: {str(d.get('titulo') or titulo)[:60]}") is not None:
                    ESTADO["datos"] += 1
    with contextlib.suppress(Exception):  # numeros sin etiqueta que se reconocen por lo que ya se sabe (tu SSN)
        ESTADO["reconocidos"] = numeros_reconocidos(estado)
    with contextlib.suppress(Exception):  # nombre y debajo su Seguro Social
        ESTADO["ssn_bajo_nombres"] = ssn_bajo_nombres(estado)
    with contextlib.suppress(Exception):  # al terminar, una pasada que tapa cualquier secreto que se haya colado
        ESTADO["protegidos_despues"] = await b.proteger_existentes()
    with contextlib.suppress(Exception):  # y nombres claros para lo guardado (que es y de quien)
        ESTADO["titulos"] = b.titular()
    ESTADO.update({"estado": "listo", "fin": time.time()})
    log.info("[keep] %d notas leidas, %d nuevas, %d datos protegidos, %d datos a la memoria",
             ESTADO["total"], ESTADO["nuevas"], ESTADO["secretos"], ESTADO["datos"])
    asist.despertar()  # los datos nuevos se enlazan al grafo en la proxima pausa
    return dict(ESTADO)

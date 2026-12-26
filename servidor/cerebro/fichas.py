"""Fichas: Halo completa solo los datos que faltan de tus contactos y de la gente con la que tratas.

Ejemplo: sabes que Pedro es tu barbero y tienes su telefono, pero no donde trabaja. Halo busca en tus contactos, en tus
correos y en internet, y si encuentra una pagina donde aparece EL MISMO telefono (o el mismo correo, o el nombre
completo) junto a una barberia, te propone: "Pedro trabaja en X (fuente: pagina, coincide su telefono)". Tu lo
aceptas, lo rechazas o lo agregas a su contacto de Google. Con el tiempo las fichas se van completando.

Para no volver a ensuciar la memoria, un dato solo se propone si:
- la frase que lo dice esta copiada tal cual de la fuente (el modelo no puede inventarla);
- el valor esta escrito en esa frase;
- en la MISMA fuente aparece algo que ya se sabe de esa persona y la identifica (telefono, correo o nombre completo):
  un "Pedro" cualquiera de internet no es tu Pedro;
- y es de un profesional o negocio (barbero, abogado, medico, tienda...): de tu familia y amigos no se busca nada.
Lo comprobado sin duda Halo lo usa enseguida; en tus contactos y tu calendario no escribe nada sin tu aprobacion.

Lo mismo con tus citas del calendario: si a una cita le falta la direccion, el telefono o el horario del lugar, Halo
lo busca. Una fuente solo cuenta si la identifica sin duda: un correo tuyo con el nombre del lugar Y la fecha de la
cita, o una pagina con el nombre del lugar Y algo que ya se sabe (su telefono o la direccion que ya tenia la cita).
Un nombre de cadena cualquiera no sirve: hay cientos de sucursales. Lo aceptado lo puedes agregar a la cita con un toque.
"""
from __future__ import annotations

import contextlib
import json
import logging
import re
import time
import unicodedata
import urllib.parse

log = logging.getLogger("cerebro")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS fichas (
    id INTEGER PRIMARY KEY,
    sujeto TEXT NOT NULL,                  -- de quien es el dato (como lo conoce el usuario)
    clave TEXT NOT NULL,
    campo TEXT NOT NULL,                   -- trabajo, direccion, telefono, correo, web, horario, cargo
    valor TEXT NOT NULL,
    fuente TEXT NOT NULL,                  -- la pagina o el correo de donde sale
    cita TEXT NOT NULL,                    -- la frase de la fuente que lo dice, tal cual
    ancla TEXT NOT NULL,                   -- lo que ya se sabia y aparece en la misma fuente (prueba que es el)
    estado TEXT NOT NULL DEFAULT 'propuesta',  -- propuesta | aceptada | rechazada | en_contacto
    creado REAL NOT NULL,
    decidido REAL,
    UNIQUE (clave, campo, valor)
);
CREATE TABLE IF NOT EXISTS fichas_revisadas (clave TEXT PRIMARY KEY, ts REAL NOT NULL);
"""
CAL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"

CAMPOS = {"trabajo": "Trabaja en", "direccion": "Dirección", "telefono": "Teléfono", "correo": "Correo",
          "web": "Sitio web", "horario": "Horario", "cargo": "Cargo"}

# a quien SI se le buscan datos: profesionales y negocios con los que trata el usuario
PROFESIONAL = re.compile(
    r"(?i)\b(barber[oa]?|barberia|peluquer[oa]|estilista|abogad[oa]|paralegal|bufete|notari[oa]|m[eé]dic[oa]|doctor[a]?|"
    r"pediatra|dentista|dermat[oó]log[oa]|ur[oó]log[oa]|especialista|cl[ií]nica|consultorio|farmacia|mec[aá]nic[oa]|"
    r"taller|contador[a]?|reclutador[a]?|arrendador[a]?|landlord|due[nñ]o de la casa|plomer[oa]|electricista|"
    r"daycare|escuela|maestr[oa]|profesor[a]?|tienda|negocio|restaurante|agente|vendedor[a]?|seguro[s]?|"
    r"taxi|chofer|tutor[a]?|entrenador[a]?|veterinari[oa]|inmobiliaria|realtor)\b")
# a quien NO: la familia y la gente cercana
FAMILIA = re.compile(r"(?i)\b(esposa|esposo|hij[oa]|madre|padre|mam[aá]|pap[aá]|herman[oa]|t[ií][oa]|sobrin[oa]|"
                     r"prim[oa]|abuel[oa]|suegr[oa]|cu[nñ]ad[oa]|novi[oa]|amig[oa]|pareja)\b")

def es_profesional(nombre: str, textos: str) -> bool:
    """¿El papel dicho junto al nombre es de profesional? Gana la palabra mas cercana al nombre: "la doctora Ana, la
    dermatologa de mi hijo" es una profesional (la doctora de un familiar no es familia); "mi hermana Ana, que es
    doctora" es familia."""
    primero = (nombre.split() or [""])[0]
    if not primero:
        return False
    for m in re.finditer(rf"(?i)\b{re.escape(primero)}\b", textos):
        antes, despues = textos[max(0, m.start() - 60):m.start()], textos[m.end():m.end() + 60]

        def distancia(rx):
            d = [len(antes[x.end():].split()) for x in rx.finditer(antes)]
            d += [len(despues[:x.start()].split()) for x in rx.finditer(despues)]
            return min(d) if d else None
        p, f = distancia(PROFESIONAL), distancia(FAMILIA)
        if p is not None and (f is None or p < f):
            return True
    return False


PROMPT = """Eres el asistente personal del usuario y completas la ficha de una persona o negocio con el que el trata:
{sujeto}.
Lo que ya se sabe (de su memoria y sus contactos):
{sabido}

Abajo hay fuentes ([F1], [F2]...): paginas de internet y correos. Saca SOLO datos de ESTA persona o negocio que
falten: donde trabaja (nombre del negocio), direccion del negocio, telefono, correo, sitio web, horario, cargo.
Reglas (si no se cumplen, no lo pongas):
- "cita": copia TAL CUAL la frase de la fuente que dice el dato (sin cambiar una letra).
- "ancla": lo que ya se sabe de la persona (su telefono, su correo o su nombre completo) que aparece EN LA MISMA
  fuente. Si en esa fuente no aparece nada que ya se sabe, NO es esa persona: no lo pongas.
- Nada que no este escrito en la fuente. Nada de la vida privada (familia, salud, deudas, opiniones).
Responde solo JSON: {{"datos": [{{"campo": "trabajo|direccion|telefono|correo|web|horario|cargo", "valor": "...",
"fuente": "F1", "cita": "...", "ancla": "..."}}]}}

{fuentes}"""


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def _clave(t: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", _plano(t)))


def _digitos(t: str) -> str:
    return re.sub(r"\D", "", t or "")


def telefonos_en(texto: str) -> set[str]:
    """Los ultimos 10 digitos de cada telefono escrito (asi +1 (786) 555-0100 = 786.555.0100)."""
    out = set()
    for m in re.finditer(r"\+?\d[\d\s().‑-]{8,}\d", texto or ""):
        d = _digitos(m.group(0))
        if 10 <= len(d) <= 13:
            out.add(d[-10:])
    return out


def correos_en(texto: str) -> set[str]:
    return {c.lower() for c in re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", texto or "")}


def ancla_en(fuente: str, telefonos: set[str], correos: set[str], nombre_completo: str) -> str:
    """Lo que ya se sabe de la persona y aparece en la fuente (vacio si nada la identifica ahi)."""
    tel = telefonos & telefonos_en(fuente)
    if tel:
        t = next(iter(tel))
        return f"teléfono {t[:3]}-{t[3:6]}-{t[6:]}"
    mail = correos & correos_en(fuente)
    if mail:
        return f"correo {next(iter(mail))}"
    toks = [w for w in _clave(nombre_completo).split() if len(w) >= 3]
    if len(toks) >= 2 and _clave(" ".join(toks)) in _clave(fuente):
        return f"nombre completo {nombre_completo}"
    return ""


def verificar(dato: dict, fuente_texto: str, telefonos: set[str], correos: set[str], nombre_completo: str) -> str | None:
    """Devuelve el ancla si el dato se puede comprobar en su fuente; None si no."""
    from .verdad import sin_respaldo
    cita, valor = str(dato.get("cita") or "").strip(), str(dato.get("valor") or "").strip()
    if len(cita) < 6 or not valor or str(dato.get("campo")) not in CAMPOS:
        return None
    if _plano(cita) not in _plano(fuente_texto):
        return None  # la frase no esta en la fuente: la escribio el modelo
    if sin_respaldo(valor, cita) or not set(_clave(valor).split()) <= set(_clave(cita).split()) | {""}:
        return None  # el valor no esta en la frase
    return ancla_en(fuente_texto, telefonos, correos, nombre_completo) or None


class Fichas:
    def __init__(self, mem, herramientas, cfg, completar=None):
        self.mem, self.h, self.cfg = mem, herramientas, cfg
        self.modelo = completar  # modelo de la nube (texto -> texto)
        with mem._lock:
            mem.db.executescript(ESQUEMA)
            if "evento" not in {f[1] for f in mem.db.execute("PRAGMA table_info(fichas)")}:
                mem.db.execute("ALTER TABLE fichas ADD COLUMN evento TEXT")  # la cita del calendario, si es de una

    # ------------------------------------------------------------------ ajustes y lista
    @property
    def auto(self) -> bool:
        return bool((self.cfg.datos.get("fichas") or {}).get("auto", True))

    def poner_auto(self, si: bool):
        self.cfg.datos.setdefault("fichas", {})["auto"] = bool(si)
        with contextlib.suppress(Exception):
            self.cfg.guardar()

    @property
    def aplicar_solo(self) -> bool:
        """Lo comprobado sin duda (coincide su telefono, su correo, o la fecha de la cita en tu correo) Halo lo da por
        bueno y lo usa. Lo de solo el nombre queda para revisar. En el celular no se escribe nada sin aprobacion."""
        return bool((self.cfg.datos.get("fichas") or {}).get("aplicar_solo", True))

    def poner_aplicar_solo(self, si: bool):
        self.cfg.datos.setdefault("fichas", {})["aplicar_solo"] = bool(si)
        with contextlib.suppress(Exception):
            self.cfg.guardar()

    @staticmethod
    def sin_duda(ancla: str) -> bool:
        return ancla.startswith(("teléfono", "correo")) or "fecha de la cita" in ancla or "que ya tenía la cita" in ancla

    def lista(self, estado: str | None = None) -> list[dict]:
        with self.mem._lock:
            q = "SELECT * FROM fichas" + (" WHERE estado=?" if estado else "") + \
                " ORDER BY CASE estado WHEN 'propuesta' THEN 0 ELSE 1 END, creado DESC LIMIT 300"
            return [dict(f) for f in self.mem.db.execute(q, (estado,) if estado else ())]

    def para_el_modelo(self, pregunta: str, extra: str = "") -> str:
        """Fichas de las personas que nombra la pregunta, o que nombran los recuerdos hallados para ella (`extra`):
        "¿donde atiende la dermatologa?" no dice el nombre, pero el recuerdo hallado si. Lo aceptado va como dato;
        lo propuesto (encontrado, sin tu aprobacion) va marcado para decirlo asi y ofrecer guardarlo; si hay varios
        valores distintos del mismo campo (dos direcciones), para preguntarte cual."""
        p = set(_clave(pregunta).split())
        en_extra = set(_clave(extra).split()) if extra else set()
        if not p:
            return ""

        def nombrada(f):
            ws = set(f["clave"].split())
            return bool(ws & p) or (len(ws) >= 2 and ws <= en_extra)
        filas = [f for f in self.lista() if f["estado"] in ("aceptada", "en_contacto", "propuesta") and nombrada(f)]
        if not filas:
            return ""
        valores: dict[tuple, set] = {}
        for f in filas:
            valores.setdefault((f["clave"], f["campo"]), set()).add(f["valor"])
        lineas = []
        for f in filas[:14]:
            marca = "" if f["estado"] != "propuesta" else " [PROPUESTA sin confirmar: dilo asi y ofrece guardarla]"
            if len(valores[(f["clave"], f["campo"])]) > 1:
                marca += f" [hay {len(valores[(f['clave'], f['campo'])])} distintos: di todos y pregunta cual es]"
            lineas.append(f"- {f['sujeto']}: {CAMPOS.get(f['campo'], f['campo'])} {f['valor']} "
                          f"(fuente: {f['fuente']}){marca}")
        return "\nFichas de contactos (comprobadas en su fuente):\n" + "\n".join(lineas)

    def decidir(self, id_: int, decision: str) -> bool:
        estado = {"aceptar": "aceptada", "rechazar": "rechazada", "contacto": "en_contacto"}.get(decision)
        if not estado:
            return False
        with self.mem._lock:
            return self.mem.db.execute("UPDATE fichas SET estado=?, decidido=? WHERE id=?",
                                       (estado, time.time(), int(id_))).rowcount > 0

    # ------------------------------------------------------------------ a quien completar
    def candidatos(self, maximo: int = 2) -> list[str]:
        """Profesionales y negocios con los que trata el usuario (no familia), que no se revisaron en 30 dias."""
        g = self.mem.grafo
        familia = {f["clave"] for f in g.identidades()["familia"].values()}
        hace = time.time() - 30 * 86400
        with self.mem._lock:
            db = self.mem.db
            vistos = {f[0] for f in db.execute("SELECT clave FROM fichas_revisadas WHERE ts > ?", (hace,))}
            ents = [dict(f) for f in db.execute(
                "SELECT e.id, e.nombre, e.clave, group_concat(x.texto, ' || ') AS textos FROM entidades e "
                "JOIN menciones m ON m.entidad=e.id JOIN recuerdos x ON x.id=m.recuerdo "
                "WHERE e.tipo='persona' AND e.clave<>'usuario' GROUP BY e.id ORDER BY e.usado DESC LIMIT 200")]
        out = []
        for e in ents:
            if e["clave"] in familia or _clave(e["nombre"]) in vistos:
                continue
            if es_profesional(e["nombre"], e["textos"] or ""):
                out.append(e["nombre"])
            if len(out) >= maximo:
                break
        return out

    # ------------------------------------------------------------------ completar
    async def _sabido(self, nombre: str) -> tuple[str, set[str], set[str], str]:
        """Lo que se sabe de la persona: recuerdos que la nombran y su contacto (telefonos, correos, nombre)."""
        primero = nombre.split()[0]
        # el nombre como palabra entera, y si tiene apellido, con el apellido: "Ana" estaba dentro de "semana" y
        # "mañana", y se colaban telefonos de otros recuerdos (de otra persona) como si fueran suyos
        partes = [re.sub(r"\s*\(.*?\)", "", nombre).split()[i] for i in (0, -1)] if len(nombre.split()) > 1 else [primero]
        rx = re.compile(r"(?i)\b" + r"\b.{0,40}\b".join(re.escape(x) for x in dict.fromkeys(partes)) + r"\b")
        with self.mem._lock:
            textos = [f[0] for f in self.mem.db.execute(
                "SELECT texto FROM recuerdos WHERE texto LIKE ? ORDER BY usado DESC LIMIT 40", (f"%{primero}%",))]
        textos = [t for t in textos if rx.search(t)][:8]
        contacto = ""
        with contextlib.suppress(Exception):
            contacto = await self.h.ejecutar("contactos_buscar", {"nombre": nombre})
        if "No encontre" in contacto:
            contacto = ""
        lineas = [ln for ln in contacto.splitlines() if ln.startswith("- ") and rx.search(ln)]
        telefonos, correos = set(), set()
        for t in lineas + [t for t in textos if len(telefonos_en(t)) <= 1]:
            telefonos |= telefonos_en(t)
            correos |= correos_en(t)
        # el nombre completo sin lo de entre parentesis ("Pedro (Barber)" es Pedro, no un nombre de dos palabras)
        completo = max([re.sub(r"\s*\(.*?\)", "", x).strip() for x in
                        [ln[2:].split(":")[0] for ln in lineas] + [nombre]], key=lambda n: len(n.split()))
        sabido = "\n".join(["Contactos:"] + (lineas or ["(no esta en contactos)"]) + ["Memoria:"] +
                           [f"- {t}" for t in textos[:6]])
        return sabido, telefonos, correos, completo

    async def completar_uno(self, nombre: str) -> dict:
        rep = {"sujeto": nombre, "fuentes": 0, "propuestos": [], "descartados": 0}
        sabido, telefonos, correos, completo = await self._sabido(nombre)
        if not (telefonos or correos or len(completo.split()) >= 2):
            rep["motivo"] = "no hay ningun dato que lo identifique (telefono, correo o nombre completo)"
            return rep
        rol = PROFESIONAL.search(sabido)
        consultas = [f'"{t[:3]}-{t[3:6]}-{t[6:]}"' for t in list(telefonos)[:2]]
        consultas += [f'"{c}"' for c in list(correos)[:1]]
        if len(completo.split()) >= 2:
            consultas.append(f'"{completo}" {rol.group(0) if rol else ""}'.strip())
        fuentes: list[tuple[str, str]] = []
        for q in consultas[:3]:  # correos del usuario que lo nombran
            with contextlib.suppress(Exception):
                r = await self.h.ejecutar("gmail_buscar", {"consulta": q.strip('"'), "cantidad": 3})
                if "No hay correos" not in r:
                    fuentes.append(("tus correos (" + q.strip('"') + ")", r))
        urls = []
        respondio = bool(fuentes)  # algun correo o algun buscador contesto algo
        for q in consultas[:3]:  # internet
            with contextlib.suppress(Exception):
                r = await self.h.ejecutar("buscar_web", {"consulta": q, "fondo": True})
                fuentes.append((f"búsqueda: {q}", r))
                urls += [u for u in re.findall(r"https?://\S+", r) if u not in urls]
                respondio = respondio or "No encontre resultados" not in r
        if not respondio:
            # los buscadores no contestaron (bloquean por rato): no cuenta como revisado, se intenta la proxima vuelta
            rep["motivo"] = "los buscadores no respondieron; lo intento en la próxima vuelta"
            return rep
        for u in urls[:4]:
            with contextlib.suppress(Exception):
                t = await self.h.ejecutar("leer_pagina", {"url": u})
                if not t.startswith(("La pagina respondio", "Esa direccion")):
                    fuentes.append((u, t))
        # solo sirven las fuentes donde aparece algo que ya se sabe de la persona
        fuentes = [(n, t) for n, t in fuentes if ancla_en(t, telefonos, correos, completo)]
        rep["fuentes"] = len(fuentes)
        self._revisado(nombre)
        if not fuentes or self.modelo is None:
            rep["motivo"] = "ninguna fuente lo identifica con seguridad"
            return rep
        bloque = "\n\n".join(f"[F{i}] {n}\n{t[:3500]}" for i, (n, t) in enumerate(fuentes, 1))
        d = {}
        with contextlib.suppress(Exception):
            salida = await self.modelo(PROMPT.format(sujeto=nombre, sabido=sabido, fuentes=bloque))
            m = re.search(r"\{.*\}", salida or "", re.S)
            d = json.loads(m.group(0)) if m else {}
        ya = sabido.lower()
        for x in (d.get("datos") or [])[:12]:
            if not isinstance(x, dict):
                continue
            try:
                n, texto = fuentes[int(str(x.get("fuente", "F0")).strip("F[] ")) - 1]
            except (ValueError, IndexError):
                rep["descartados"] += 1
                continue
            ancla = verificar(x, texto, telefonos, correos, completo)
            valor = " ".join(str(x.get("valor")).split())[:200]
            if not ancla or valor.lower() in ya:  # sin prueba de que es el, o ya se sabia
                rep["descartados"] += 1
                continue
            fuente = n
            with self.mem._lock:
                ok = self.mem.db.execute(
                    "INSERT OR IGNORE INTO fichas (sujeto, clave, campo, valor, fuente, cita, ancla, creado) "
                    "VALUES (?,?,?,?,?,?,?,?)", (nombre, _clave(nombre), x["campo"], valor, fuente,
                                                 " ".join(str(x["cita"]).split())[:400], ancla, time.time())).rowcount
            if ok:
                rep["propuestos"].append(f"{CAMPOS[x['campo']]} {valor} ({_host(fuente)}, coincide {ancla})")
                await self._aplicar_si_sin_duda(ancla, rep)
        log.info("[fichas] %s: %d fuentes, %d propuestos, %d descartados", nombre, rep["fuentes"],
                 len(rep["propuestos"]), rep["descartados"])
        return rep

    # ------------------------------------------------------------------ citas del calendario
    async def citas_por_completar(self, dias: int = 30, maximo: int = 3) -> list[dict]:
        """Citas de los proximos dias a las que les falta la direccion o el telefono del lugar."""
        google = getattr(self.h, "google", None)
        if google is None or not getattr(google, "conectada", False):
            return []
        from datetime import datetime, timedelta
        ahora = datetime.now().astimezone()
        r = await google.api("GET", CAL, params={"timeMin": ahora.isoformat(), "singleEvents": "true",
                                                 "timeMax": (ahora + timedelta(days=dias)).isoformat(),
                                                 "orderBy": "startTime", "maxResults": 50})
        hace = time.time() - 7 * 86400
        with self.mem._lock:
            vistos = {f[0] for f in self.mem.db.execute("SELECT clave FROM fichas_revisadas WHERE ts > ?", (hace,))}
        out = []
        for e in r.json().get("items", []):
            titulo, lugar = (e.get("summary") or "").strip(), (e.get("location") or "").strip()
            desc = e.get("description") or ""
            if not titulo or f"cita {e.get('id')}" in vistos or "dateTime" not in (e.get("start") or {}):
                continue
            falta_dir = not re.search(r"\d{2,6}\s+\w", lugar)
            falta_tel = not telefonos_en(f"{lugar} {desc}")
            # una cita con un lugar o alguien con nombre (no "Almuerzo", "Gym", "Pagar renta")
            if (falta_dir or falta_tel) and len(_clave(titulo).split()) >= 2 and not FAMILIA.search(titulo):
                out.append({"id": e["id"], "titulo": titulo, "lugar": lugar, "descripcion": desc[:500],
                            "inicio": e["start"]["dateTime"]})
            if len(out) >= maximo:
                break
        return out

    @staticmethod
    def _fechas_de(inicio: str) -> list[str]:
        """La fecha de la cita como la escriben los correos (12/24/2026, 24/12/2026, December 24, 24 de diciembre)."""
        from datetime import datetime
        d = datetime.fromisoformat(inicio)
        meses_es = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
                    "octubre", "noviembre", "diciembre"]
        return [f"{d.month:02d}/{d.day:02d}/{d.year}", f"{d.month}/{d.day}/{d.year}", f"{d.day:02d}/{d.month:02d}/"
                f"{d.year}", f"{d:%B} {d.day}", f"{d:%b} {d.day}", f"{d.day} de {meses_es[d.month - 1]}",
                f"{d.year}-{d.month:02d}-{d.day:02d}"]

    async def completar_cita(self, cita: dict) -> dict:
        titulo = cita["titulo"]
        sujeto = f"Cita: {titulo} ({cita['inicio'][:10]})"
        rep = {"sujeto": sujeto, "fuentes": 0, "propuestos": [], "descartados": 0}
        self._revisado(f"cita {cita['id']}")
        conocido = f"{cita['lugar']} {cita['descripcion']}"
        telefonos, fechas = telefonos_en(conocido), self._fechas_de(cita["inicio"])
        dir_conocida = cita["lugar"] if re.search(r"\d{2,6}\s+\w", cita["lugar"]) else ""
        from datetime import datetime
        hora = datetime.fromisoformat(cita["inicio"])
        nombre = re.sub(r"(?i)^(cita|appointment|appt|visita)\s+(con|en|at|with|a)?\s*", "", titulo).strip() or titulo

        def identifica(texto: str, de_correo: bool) -> str:
            t = _plano(texto)
            if _clave(nombre) not in _clave(texto):
                return ""
            if de_correo:
                con_mes = any(_plano(f) in t for f in fechas if not f[0].isdigit() or "-" in f)
                # 01/12 puede ser 1 de diciembre o 12 de enero: una fecha en numeros solo vale con la hora de la cita
                numerica = any(f in texto for f in fechas if f[0].isdigit() and "/" in f) and re.search(
                    rf"\b0?{hora.hour % 12 or 12}:{hora.minute:02d}", texto)
                if con_mes or numerica:
                    return f"correo con «{nombre}» y la fecha de la cita"
            if telefonos & telefonos_en(texto):
                return f"«{nombre}» y el teléfono que ya tenía la cita"
            if dir_conocida and _clave(dir_conocida.split(",")[0]) in _clave(texto):
                return f"«{nombre}» y la dirección que ya tenía la cita"
            return ""
        fuentes: list[tuple[str, str, str]] = []
        with contextlib.suppress(Exception):
            r = await self.h.ejecutar("gmail_buscar", {"consulta": f'"{nombre}" newer_than:90d', "cantidad": 5})
            for idc in re.findall(r"\bid[:= ]+([0-9a-f]{12,})", r)[:3]:
                t = await self.h.ejecutar("gmail_leer", {"id": idc})
                if (a := identifica(t, True)):
                    fuentes.append((f"tu correo {idc}", t, a))
        if dir_conocida or telefonos:  # internet solo si la cita ya dice algo que identifique el lugar
            q = f'"{nombre}" ' + (dir_conocida.split(",")[0] if dir_conocida else
                                  "{0}-{1}-{2}".format(*(lambda t: (t[:3], t[3:6], t[6:]))(next(iter(telefonos)))))
            with contextlib.suppress(Exception):
                r = await self.h.ejecutar("buscar_web", {"consulta": q, "fondo": True})
                for u in re.findall(r"https?://\S+", r)[:3]:
                    t = await self.h.ejecutar("leer_pagina", {"url": u})
                    if (a := identifica(t, False)):
                        fuentes.append((u, t, a))
        rep["fuentes"] = len(fuentes)
        if not fuentes or self.modelo is None:
            rep["motivo"] = "ninguna fuente identifica el lugar de la cita sin duda"
            return rep
        bloque = "\n\n".join(f"[F{i}] {n}\n{t[:3500]}" for i, (n, t, _) in enumerate(fuentes, 1))
        sabido = f"Cita «{titulo}» el {cita['inicio']}. Lugar en el calendario: {cita['lugar'] or '(vacio)'}."
        d = {}
        with contextlib.suppress(Exception):
            salida = await self.modelo(PROMPT.format(sujeto=f"el lugar de la cita «{titulo}»", sabido=sabido,
                                                     fuentes=bloque))
            m = re.search(r"\{.*\}", salida or "", re.S)
            d = json.loads(m.group(0)) if m else {}
        from .verdad import sin_respaldo
        for x in (d.get("datos") or [])[:8]:
            if not isinstance(x, dict) or x.get("campo") not in ("direccion", "telefono", "web", "horario"):
                rep["descartados"] += 1
                continue
            try:
                n, texto, ancla = fuentes[int(str(x.get("fuente", "F0")).strip("F[] ")) - 1]
            except (ValueError, IndexError):
                rep["descartados"] += 1
                continue
            cita_txt, valor = str(x.get("cita") or ""), " ".join(str(x.get("valor") or "").split())[:200]
            if (len(cita_txt) < 6 or _plano(cita_txt) not in _plano(texto) or not valor or sin_respaldo(valor, cita_txt)
                    or not set(_clave(valor).split()) <= set(_clave(cita_txt).split()) or valor.lower() in
                    conocido.lower()):
                rep["descartados"] += 1
                continue
            with self.mem._lock:
                ok = self.mem.db.execute(
                    "INSERT OR IGNORE INTO fichas (sujeto, clave, campo, valor, fuente, cita, ancla, creado, evento) "
                    "VALUES (?,?,?,?,?,?,?,?,?)", (sujeto, _clave(f"{nombre} cita"), x["campo"], valor, n,
                                                   " ".join(cita_txt.split())[:400], ancla, time.time(),
                                                   cita["id"])).rowcount
            if ok:
                rep["propuestos"].append(f"{CAMPOS[x['campo']]} {valor} ({_host(n)}, coincide {ancla})")
                await self._aplicar_si_sin_duda(ancla, rep)
        return rep

    async def a_la_cita(self, id_: int) -> str:
        """Agrega a la cita del calendario el dato aceptado (lugar vacio -> direccion; lo demas, en la descripcion)."""
        with self.mem._lock:
            f = self.mem.db.execute("SELECT * FROM fichas WHERE id=?", (int(id_),)).fetchone()
        if not f or not f["evento"]:
            return "Esa ficha no es de una cita."
        google = self.h.google
        e = (await google.api("GET", f"{CAL}/{f['evento']}")).json()
        cambio = {}
        if f["campo"] == "direccion" and not re.search(r"\d{2,6}\s+\w", e.get("location") or ""):
            cambio["location"] = f["valor"]
        else:
            linea = f"{CAMPOS[f['campo']]}: {f['valor']} (comprobado por Halo en {_host(f['fuente'])})"
            if linea in (e.get("description") or ""):
                return "Ese dato ya esta en la cita."
            cambio["description"] = ((e.get("description") or "") + "\n" + linea).strip()
        await google.api("PATCH", f"{CAL}/{f['evento']}", json=cambio)
        self.decidir(id_, "contacto")
        return f"Listo: agregue «{f['valor']}» a la cita."

    async def _aplicar_si_sin_duda(self, ancla: str, rep: dict):
        """Lo comprobado sin duda Halo lo da por bueno y lo usa enseguida. Escribirlo en el celular (contactos,
        calendario) siempre espera la aprobacion del usuario: asi lo pidio."""
        if not (self.aplicar_solo and self.sin_duda(ancla)):
            return
        with self.mem._lock:
            fid = self.mem.db.execute("SELECT max(id) FROM fichas").fetchone()[0]
            f = self.mem.db.execute("SELECT clave, campo, valor FROM fichas WHERE id=?", (fid,)).fetchone()
            otros = self.mem.db.execute(
                "SELECT count(*) FROM fichas WHERE clave=? AND campo=? AND valor<>? AND estado<>'rechazada'",
                (f[0], f[1], f[2])).fetchone()[0] if f else 0
        if otros:
            return  # hay otro valor del mismo campo (dos direcciones): eso lo decides tu
        self.decidir(fid, "aceptar")
        rep.setdefault("por_aprobar", []).append(fid)

    def _revisado(self, nombre: str):
        with self.mem._lock:
            self.mem.db.execute("INSERT OR REPLACE INTO fichas_revisadas (clave, ts) VALUES (?,?)",
                                (_clave(nombre), time.time()))

    async def completar(self, nombre: str = "", maximo: int = 2, citas: bool = True) -> list[dict]:
        if nombre.strip() and FAMILIA.search(nombre):
            return [{"sujeto": nombre, "motivo": "de tu familia y amigos no se busca nada en internet"}]
        nombres = [nombre] if nombre.strip() else self.candidatos(maximo)
        asist = getattr(self, "asistente", None)
        reps = []
        for n in nombres:
            if not nombre.strip() and asist is not None:  # lo de fondo, nunca mientras hablas con Halo
                with contextlib.suppress(Exception):
                    await asist.esperar_calma()
            reps.append(await self.completar_uno(n))
        if citas and not nombre.strip():
            with contextlib.suppress(Exception):
                for c in await self.citas_por_completar(maximo=maximo):
                    reps.append(await self.completar_cita(c))
        return reps

    # ------------------------------------------------------------------ a su contacto de Google
    def _ficha(self, id_: int):
        with self.mem._lock:
            return self.mem.db.execute("SELECT * FROM fichas WHERE id=?", (int(id_),)).fetchone()

    async def aplicar(self, id_: int) -> str:
        """Agrega el dato donde va: a la cita, o al contacto del celular (si es de Google se sincroniza solo) y si no
        se pudo en el celular, al contacto de Google."""
        f = self._ficha(id_)
        if not f:
            return "No existe esa ficha."
        if f["evento"]:
            return await self.a_la_cita(id_)
        tel = getattr(self.h, "telefono", None)
        if f["campo"] != "horario" and tel is not None and tel.conectado:
            numero = re.sub(r"\D", "", f["ancla"]) if f["ancla"].startswith("teléfono") else ""
            r = await tel.accion("contacto_editar", numero=numero, nombre=re.sub(r"\s*\(.*?\)", "", f["sujeto"]),
                                 campos={f["campo"]: f["valor"]})
            if r.get("ok"):
                self.decidir(id_, "contacto")
                if r.get("cuenta") == "com.google" or r.get("nada"):
                    return f"Listo: «{f['valor']}» quedó en el contacto {f['sujeto']} (celular y Google)."
                with contextlib.suppress(Exception):  # contacto solo del celular: tambien a Google si esta ahi
                    await self.al_contacto(id_)
                return f"Listo: «{f['valor']}» quedó en el contacto {f['sujeto']} del celular."
        return await self.al_contacto(id_)

    async def quitar(self, id_: int) -> str:
        """'No es': se quita de la ficha y, si ya estaba agregado, del contacto del celular (o de la cita)."""
        f = self._ficha(id_)
        if not f:
            return "No existe esa ficha."
        hecho = ""
        if f["estado"] == "en_contacto":
            tel = getattr(self.h, "telefono", None)
            if f["evento"]:
                with contextlib.suppress(Exception):
                    google = self.h.google
                    e = (await google.api("GET", f"{CAL}/{f['evento']}")).json()
                    cambio = {}
                    if (e.get("location") or "") == f["valor"]:
                        cambio["location"] = ""
                    desc = "\n".join(ln for ln in (e.get("description") or "").splitlines()
                                     if not (f["valor"] in ln and "Halo" in ln))
                    if desc != (e.get("description") or ""):
                        cambio["description"] = desc
                    if cambio:
                        await google.api("PATCH", f"{CAL}/{f['evento']}", json=cambio)
                        hecho = " y lo quité de la cita"
            elif tel is not None and tel.conectado:
                numero = re.sub(r"\D", "", f["ancla"]) if f["ancla"].startswith("teléfono") else ""
                r = await tel.accion("contacto_editar", numero=numero, nombre=re.sub(r"\s*\(.*?\)", "", f["sujeto"]),
                                     campos={f["campo"]: f["valor"]}, quitar=True)
                if r.get("ok") and r.get("hechos"):
                    hecho = " y lo quité del contacto"
        self.decidir(id_, "rechazar")
        return f"Quitado{hecho}."

    async def al_contacto(self, id_: int) -> str:
        with self.mem._lock:
            f = self.mem.db.execute("SELECT * FROM fichas WHERE id=?", (int(id_),)).fetchone()
        if not f:
            return "No existe esa ficha."
        if f["evento"]:
            return await self.a_la_cita(id_)
        google = getattr(self.h, "google", None)
        if google is None:
            return "Google no esta conectado."
        url = "https://people.googleapis.com/v1/people:searchContacts"
        mascara = "names,organizations,addresses,urls,phoneNumbers,emailAddresses,biographies"
        await google.api("GET", url, params={"query": "", "readMask": mascara})
        r = await google.api("GET", url, params={"query": f["sujeto"].split("(")[0].strip(), "readMask": mascara,
                                                  "pageSize": 5})
        gente = [x.get("person", {}) for x in r.json().get("results", [])]
        if len(gente) != 1:
            return ("No lo agregue: hay varios contactos con ese nombre." if gente else
                    "No lo encontre en tus contactos.")
        p = gente[0]
        campos, cuerpo = [], {"etag": p.get("etag")}
        if f["campo"] in ("trabajo", "cargo"):
            orgs = p.get("organizations") or [{}]
            orgs[0] = {**orgs[0], ("name" if f["campo"] == "trabajo" else "title"): f["valor"]}
            cuerpo["organizations"], campos = orgs, ["organizations"]
        elif f["campo"] == "direccion":
            cuerpo["addresses"] = (p.get("addresses") or []) + [{"formattedValue": f["valor"], "type": "work"}]
            campos = ["addresses"]
        elif f["campo"] == "web":
            cuerpo["urls"] = (p.get("urls") or []) + [{"value": f["valor"], "type": "work"}]
            campos = ["urls"]
        elif f["campo"] == "telefono":
            cuerpo["phoneNumbers"] = (p.get("phoneNumbers") or []) + [{"value": f["valor"], "type": "work"}]
            campos = ["phoneNumbers"]
        elif f["campo"] == "correo":
            cuerpo["emailAddresses"] = (p.get("emailAddresses") or []) + [{"value": f["valor"], "type": "work"}]
            campos = ["emailAddresses"]
        else:  # horario: como nota del contacto
            nota = ((p.get("biographies") or [{}])[0].get("value", "") + f"\nHorario: {f['valor']}").strip()
            cuerpo["biographies"], campos = [{"value": nota, "contentType": "TEXT_PLAIN"}], ["biographies"]
        await google.api("PATCH", f"https://people.googleapis.com/v1/{p['resourceName']}:updateContact",
                         params={"updatePersonFields": ",".join(campos)}, json=cuerpo)
        self.decidir(id_, "contacto")
        return f"Listo: agregue «{f['valor']}» al contacto {f['sujeto']}."

    async def programar(self, avisar=None, cada: float = 6 * 3600):
        """Poco a poco: unas pocas personas cada 6 horas (si esta prendido), y te avisa lo que encontro."""
        import asyncio
        await asyncio.sleep(900)
        while True:
            espera = cada
            try:
                if self.auto:
                    reps = await self.completar(maximo=2)
                    nuevos = [f"{r['sujeto']}: {p}" for r in reps for p in r.get("propuestos", [])]
                    varios = varios_valores(reps)
                    if nuevos and avisar is not None:
                        await avisar("Encontré datos que faltaban, comprobados en su fuente:\n" +
                                     "\n".join(f"• {x}" for x in nuevos[:6]) +
                                     "".join(f"\n{sujeto} tiene {n} {campo} distintas: ¿a cuál vas tú?"
                                             for sujeto, campo, n in varios) +
                                     "\nRevísalos en Memoria > Fichas (aceptar, rechazar o agregar al contacto).",
                                     titulo="📇 Completé datos de tus contactos y citas")
                    if any("no respondieron" in (r.get("motivo") or "") for r in reps):
                        espera = hasta_la_madrugada()  # los buscadores bloquean de dia: se reintenta de madrugada
            except Exception as e:
                log.info("[fichas] no pude completar: %s", e)
            await asyncio.sleep(espera)


def varios_valores(reps: list[dict]) -> list[tuple[str, str, int]]:
    """(sujeto, campo en plural, cuantos) cuando una vuelta propuso varios valores del mismo campo."""
    out = []
    for r in reps:
        cuenta: dict[str, int] = {}
        for p in r.get("propuestos", []):
            m = re.match(r"(Dirección|Teléfono|Horario|Trabaja en)\b", p)
            if m:
                cuenta[m.group(1)] = cuenta.get(m.group(1), 0) + 1
        plural = {"Dirección": "direcciones", "Teléfono": "teléfonos", "Horario": "horarios", "Trabaja en": "lugares de trabajo"}
        out += [(r["sujeto"], plural[c], n) for c, n in cuenta.items() if n > 1]
    return out


def hasta_la_madrugada(ahora=None, hora: int = 4) -> float:
    """Segundos hasta la proxima madrugada (4:00), cuando los buscadores casi no bloquean."""
    from datetime import datetime, timedelta
    ahora = ahora or datetime.now()
    meta = ahora.replace(hour=hora, minute=0, second=0, microsecond=0)
    if meta <= ahora:
        meta += timedelta(days=1)
    return (meta - ahora).total_seconds()


def _host(fuente: str) -> str:
    return urllib.parse.urlparse(fuente).hostname or fuente

"""Criterio para los avisos: que te interrumpe AHORA, que va al resumen del dia y que se calla.

Aprende de ti, no de suposiciones:
- De tu Gmail (solo lectura, una vez al dia): de cada remitente, cuantos te llegan, cuantos abres y si tu le
  escribes. Lo que casi nunca abres no te interrumpe, aunque el tema te importe (salvo algo grave: dinero,
  seguridad, un plazo tuyo); va al resumen.
- De lo que le dices: "no me avises de esto" (boton en la notificacion o en el chat) calla a ese remitente;
  "avisame siempre" hace que siempre te avise.
- El modelo (local) juzga cada correo con esas senales y con tu momento (lo reciente).
Todo queda solo en esta PC (HaloStack/triaje.json).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

log = logging.getLogger("cerebro")

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
NIVELES = ("ahora", "resumen", "nada")


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def direccion(de: str) -> str:
    """'Banco <no-reply@alertas.banco.com>' -> 'no-reply@alertas.banco.com'."""
    m = re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", (de or "").lower())
    return m[-1] if m else _plano(de)


def nombre_de(de: str) -> str:
    n = re.sub(r"\s*<[^>]+>", "", de or "").strip().strip('"').strip()
    return n or direccion(de)


def dominio(addr: str) -> str:
    """El dominio que se registra (mail.creditkarma.com -> creditkarma.com)."""
    d = addr.split("@")[-1]
    partes = d.split(".")
    if len(partes) >= 3 and len(partes[-1]) == 2 and partes[-2] in ("co", "com", "gov", "org", "net", "edu"):
        return ".".join(partes[-3:])
    return ".".join(partes[-2:])


def asunto_base(asunto: str) -> str:
    """Asunto sin numeros, fechas ni 'Re:' (para no avisar dos veces lo mismo en el dia)."""
    a = _plano(asunto)
    a = re.sub(r"^((re|rv|fw|fwd)\s*:\s*)+", "", a)
    a = re.sub(r"\d+", "#", a)
    return a[:120]


def decidir(nivel: str, critico: bool, masivo: bool, senal: dict, regla: str | None) -> str:
    """La decision final (no depende solo del modelo):
    - "no me avises" del usuario: nada (lo grave pasa al resumen, nunca te interrumpe).
    - "avisame siempre": ahora.
    - Un remitente que casi nunca abres, o un correo masivo de alguien con quien no tratas, no interrumpe salvo
      que sea grave (dinero, seguridad, un plazo suyo): baja al resumen."""
    if nivel not in NIVELES:  # el modelo a veces contesta otra palabra ("critico"): lo grave no se pierde
        nivel = "ahora" if critico else "resumen"
    if regla == "silenciar":
        return "resumen" if critico else "nada"
    if regla == "importante":
        return "ahora"
    # una persona con la que tratas (le has escrito) y que te escribe a ti, no un envio masivo: como haria una
    # secretaria, te lo pasa (la respuesta de tu abogada no espera al resumen)
    if senal.get("tipo") == "persona" and not masivo and nivel == "resumen":
        return "ahora"
    if nivel == "ahora" and not critico:
        tipo = senal.get("tipo")
        if tipo == "ignorado":
            return "resumen"
        if masivo and tipo not in ("persona", "lees"):
            return "resumen"
    return nivel


class Triaje:
    def __init__(self, carpeta: Path):
        self.ruta = Path(carpeta) / "triaje.json"
        self.datos = self._leer()
        self.marcado: str | None = None  # el ultimo asunto anotado, por si no se llega a juzgar

    def _leer(self) -> dict:
        try:
            d = json.loads(self.ruta.read_text("utf-8"))
        except (OSError, ValueError):
            d = {}
        for k in ("remitentes", "reglas", "hechos", "avisados", "reacciones", "chats"):
            d.setdefault(k, {})
        d.setdefault("resumen", [])
        return d

    def guardar(self):
        tmp = self.ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.datos, ensure_ascii=False), "utf-8")
        tmp.replace(self.ruta)

    # ------------------------------------------------------------------ lo que haces con tu correo
    async def actualizar(self, google, cada_horas: float = 20, pausa: float = 0.3) -> bool:
        """Una vez al dia, despacio (Gmail limita por minuto): los ultimos 60 dias de tu bandeja y a quien escribes."""
        if time.time() - float(self.datos.get("actualizado", 0)) < cada_horas * 3600:
            return False
        ids, tok = [], None
        while len(ids) < 400:
            p = {"q": "in:inbox newer_than:60d", "maxResults": 200, **({"pageToken": tok} if tok else {})}
            r = (await google.api("GET", f"{GMAIL}/messages", params=p)).json()
            ids += [m["id"] for m in r.get("messages", [])]
            tok = r.get("nextPageToken")
            if not tok:
                break
        stats: dict = defaultdict(lambda: {"n": 0, "leidos": 0, "masivo": 0, "resp": 0, "nombre": ""})
        for i in ids:
            await asyncio.sleep(pausa)
            m = (await google.api("GET", f"{GMAIL}/messages/{i}", params={
                "format": "metadata", "metadataHeaders": ["From", "List-Unsubscribe", "Precedence"]})).json()
            h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
            a = direccion(h.get("from", ""))
            s = stats[a]
            s["n"] += 1
            s["leidos"] += "UNREAD" not in (m.get("labelIds") or [])
            s["masivo"] += bool(h.get("list-unsubscribe") or h.get("precedence", "").lower() in ("bulk", "list"))
            s["nombre"] = s["nombre"] or nombre_de(h.get("from", ""))[:80]
        r = (await google.api("GET", f"{GMAIL}/messages", params={"q": "in:sent newer_than:180d",
                                                                  "maxResults": 150})).json()
        nombres: dict[str, int] = defaultdict(int)
        for m in r.get("messages", []):
            await asyncio.sleep(pausa)
            d = (await google.api("GET", f"{GMAIL}/messages/{m['id']}", params={
                "format": "metadata", "metadataHeaders": ["To", "Cc", "From"]})).json()
            for x in d.get("payload", {}).get("headers", []):
                if x["name"].lower() == "from":  # su nombre, tal como firma (para saber cuando le hablan a el)
                    n = nombre_de(x["value"])
                    if "@" not in n:
                        nombres[n] += 1
                    continue
                for a in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", x["value"].lower()):
                    stats[a]["resp"] += 1
        if nombres:
            self.datos["yo"] = max(nombres, key=nombres.get)[:80]
        self.datos["remitentes"] = {a: s for a, s in stats.items() if s["n"] or s["resp"]}
        self.datos["actualizado"] = time.time()
        self.guardar()
        log.info("[triaje] aprendi de %d correos y %d remitentes", len(ids), len(self.datos["remitentes"]))
        return True

    # ------------------------------------------------------------------ que hiciste con lo que te avise
    def anotar_aviso(self, id_: str, addr: str):
        """Halo te interrumpio por este correo: en un dia se mira si lo abriste (asi aprende solo)."""
        self.datos["avisados"][id_] = {"addr": addr, "t": time.time()}
        self.guardar()

    async def revisar_reacciones(self, google, despues_horas: float = 24) -> int:
        """Los correos por los que te interrumpio: si pasado un dia sigue sin abrir, no te importaba; si lo
        abriste, si. Sin que tengas que decir nada, deja de interrumpirte con lo que nunca abres."""
        listos = {i: a for i, a in self.datos["avisados"].items() if time.time() - a["t"] >= despues_horas * 3600}
        n = 0
        for i, a in listos.items():
            self.datos["avisados"].pop(i, None)
            if time.time() - a["t"] > 7 * 86400:
                continue
            try:
                m = (await google.api("GET", f"{GMAIL}/messages/{i}", params={"format": "minimal"})).json()
            except Exception:
                continue
            r = self.datos["reacciones"].setdefault(a["addr"], {"abrio": 0, "ignoro": 0})
            r["ignoro" if "UNREAD" in (m.get("labelIds") or []) else "abrio"] += 1
            n += 1
        if listos:
            self.guardar()
        return n

    def senal(self, addr: str) -> dict:
        """Como tratas a este remitente (o a su dominio, si es nuevo)."""
        s = self._senal(addr)
        r = self.datos["reacciones"].get(addr) or {}
        s["avisos_abiertos"], s["avisos_ignorados"] = r.get("abrio", 0), r.get("ignoro", 0)
        # te interrumpio 2 veces o mas por este remitente y no abriste ninguno: ya no te interrumpe
        if s["avisos_ignorados"] >= 2 and not s["avisos_abiertos"] and s["tipo"] != "persona":
            s["tipo"] = "ignorado"
        elif s["avisos_abiertos"] >= 2 and s["tipo"] in ("ignorado", "normal", "nuevo"):
            s["tipo"] = "lees"
        return s

    def _senal(self, addr: str) -> dict:
        rem = self.datos["remitentes"]
        s = rem.get(addr)
        fuente = "remitente"
        if not s or not s.get("n"):
            dom = dominio(addr)
            juntos = [v for a, v in rem.items() if a.endswith("@" + dom) or a.endswith("." + dom)]
            if juntos:
                s = {k: sum(v.get(k, 0) for v in juntos) for k in ("n", "leidos", "masivo", "resp")}
                fuente = "dominio"
        s = dict(s or {"n": 0, "leidos": 0, "masivo": 0, "resp": 0})
        n, leidos, resp = s.get("n", 0), s.get("leidos", 0), s.get("resp", 0)
        tasa = leidos / n if n else None
        if resp:
            tipo = "persona"
        elif n >= 4 and tasa is not None and tasa < 0.25:
            tipo = "ignorado"
        elif n >= 3 and tasa is not None and tasa >= 0.6:
            tipo = "lees"
        elif not n:
            tipo = "nuevo"
        else:
            tipo = "normal"
        return {**s, "tasa": tasa, "tipo": tipo, "fuente": fuente}

    def describir(self, addr: str) -> str:
        s = self.senal(addr)
        if s["tipo"] == "nuevo":
            return "Es la primera vez que le escribe este remitente (no hay historial)."
        de = "este remitente" if s["fuente"] == "remitente" else f"ese dominio ({dominio(addr)})"
        txt = (f"En 60 dias le llegaron {s['n']} correos de {de} y abrio {s['leidos']}"
               f" ({round(100 * (s['tasa'] or 0))}%).")
        txt += f" El le ha escrito {s['resp']} veces." if s["resp"] else " Nunca le ha escrito."
        if s["avisos_ignorados"] or s["avisos_abiertos"]:
            txt += (f" Cuando su asistente le aviso de este remitente, abrio {s['avisos_abiertos']} de "
                    f"{s['avisos_abiertos'] + s['avisos_ignorados']}.")
        return txt + {"ignorado": " Casi nunca los abre: no le interesan.",
                      "lees": " Casi siempre los abre.", "persona": " Es alguien con quien trata."}.get(s["tipo"], "")

    # ------------------------------------------------------------------ chats y grupos (WhatsApp, Discord)
    def reaccion_chat(self, app: str, chat: str, como: str, grupo: bool = False):
        """Que hiciste con la notificacion de un chat en tu telefono: "abrio" (la tocaste) o "descarto" (la
        deslizaste sin abrirla). Asi aprende que grupos y chats sigues y cuales no te interesan."""
        if como not in ("abrio", "descarto") or not chat:
            return
        c = self.datos["chats"].setdefault(f"{app}|{chat[:120]}", {"abrio": 0, "descarto": 0})
        c[como] += 1
        c["grupo"], c["t"] = bool(grupo), time.time()
        if len(self.datos["chats"]) > 400:  # los mas viejos se olvidan
            viejos = sorted(self.datos["chats"], key=lambda k: self.datos["chats"][k].get("t", 0))[:50]
            for k in viejos:
                self.datos["chats"].pop(k, None)
        self.guardar()

    def senal_chat(self, app: str, chat: str) -> dict:
        c = self.datos["chats"].get(f"{app}|{chat[:120]}") or {}
        abrio, descarto = c.get("abrio", 0), c.get("descarto", 0)
        if abrio >= 2 and abrio >= descarto:
            tipo = "sigues"
        elif descarto >= 3 and abrio == 0:
            tipo = "ignorado"
        elif abrio or descarto:
            tipo = "normal"
        else:
            tipo = "nuevo"
        return {"abrio": abrio, "descarto": descarto, "tipo": tipo}

    def describir_chat(self, app: str, chat: str) -> str:
        s = self.senal_chat(app, chat)
        if s["tipo"] == "nuevo":
            return f"{chat}: sin datos de lo que hace con sus notificaciones."
        return (f"{chat}: abrio {s['abrio']} notificaciones y descarto sin abrir {s['descarto']}"
                + {"sigues": " (lo sigue).", "ignorado": " (no le interesa)."}.get(s["tipo"], "."))

    @property
    def yo(self) -> str:
        return str(self.datos.get("yo") or "")

    # ------------------------------------------------------------------ lo que tu le dices
    def regla(self, addr: str) -> str | None:
        r = self.datos["reglas"]
        x = r.get("addr:" + addr) or r.get("dom:" + dominio(addr))
        return x.get("opinion") if x else None

    def opinar(self, objetivo: str, opinion: str, ejemplo: str = "") -> list[str]:
        """opinion: silenciar | importante | normal (borra la regla). objetivo: un correo, un dominio o un nombre
        ("alertas de Google"): se busca entre los remitentes que conoce. Devuelve a quienes se aplico."""
        if opinion not in ("silenciar", "importante", "normal"):
            raise ValueError("opinion debe ser silenciar, importante o normal")
        claves = self.resolver(objetivo)
        for c in claves:
            if opinion == "normal":
                self.datos["reglas"].pop(c, None)
            else:
                self.datos["reglas"][c] = {"opinion": opinion, "t": time.time(), "ejemplo": ejemplo[:120]}
        if claves:
            self.guardar()
            log.info("[triaje] %s: %s", opinion, ", ".join(claves))
        return claves

    def resolver(self, objetivo: str) -> list[str]:
        o = (objetivo or "").strip().lower()
        if not o:
            return []
        if "@" in o:
            return ["addr:" + direccion(o)]
        if re.fullmatch(r"[\w-]+(\.[\w-]+)+", o):
            return ["dom:" + dominio(o)]
        p = _plano(o)
        vacias = {"de", "del", "la", "las", "los", "el", "alertas", "alerta", "correos", "correo", "avisos", "mails"}
        palabras = [w for w in re.findall(r"[a-z0-9]+", p) if w not in vacias and len(w) >= 3]
        if not palabras:
            return []
        hallados = []
        for a, s in self.datos["remitentes"].items():
            texto = _plano(f"{s.get('nombre', '')} {a}")
            if s.get("n") and all(w in texto for w in palabras):
                hallados.append("addr:" + a)
        return hallados[:10]

    def reglas(self) -> list[dict]:
        return [{"quien": k.split(":", 1)[1], "opinion": v["opinion"], "ejemplo": v.get("ejemplo", ""),
                 "desde": datetime.fromtimestamp(v.get("t", 0)).strftime("%Y-%m-%d")}
                for k, v in self.datos["reglas"].items()]

    # ------------------------------------------------------------------ no repetir y el resumen del dia
    def repetido(self, addr: str, asunto: str) -> bool:
        """El mismo remitente con el mismo asunto (sin numeros) en el dia: no se avisa otra vez."""
        hoy = datetime.now().strftime("%Y-%m-%d")
        clave = f"{hoy}|{addr}|{asunto_base(asunto)}"
        h = {k: t for k, t in self.datos["hechos"].items() if k.startswith(hoy)}
        ya = clave in h
        self.marcado = None if ya else clave
        h[clave] = time.time()
        self.datos["hechos"] = h
        return ya

    def desmarcar(self):
        """El ultimo asunto anotado no se llego a juzgar: que no cuente como ya visto."""
        if self.marcado:
            self.datos["hechos"].pop(self.marcado, None)
            self.marcado = None

    def al_resumen(self, origen: str, titulo: str, texto: str, quien: str = ""):
        self.datos["resumen"].append({"t": time.time(), "origen": origen, "titulo": titulo[:200],
                                      "texto": texto[:600], "quien": quien})
        self.datos["resumen"] = self.datos["resumen"][-60:]
        self.guardar()

    def tomar_resumen(self) -> list[dict]:
        r = [x for x in self.datos["resumen"] if time.time() - x.get("t", 0) < 2 * 86400]
        self.datos["resumen"] = []
        self.guardar()
        return r

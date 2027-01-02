"""Catalogo de modelos gratis: Halo ve solo que modelos ofrece cada servicio y elige el mejor para cada perfil.

Cada 12 horas (y al poner una clave nueva):
1. Pide a cada servicio la lista de sus modelos (Google, Groq, Mistral, OpenAI): nada se escribe a mano.
2. Ordena los que sirven para conversar: version mas nueva primero y, segun el papel del perfil, el mas capaz
   ("mejor") o el mas rapido ("rapido"). Quedan fuera los de voz, imagen, embeddings, moderacion, etc.
3. Comprueba de verdad los primeros con una pregunta minima (cuanto es 17 por 23): solo se recomienda uno que
   contesto en tu plan gratis, y bien. Si el perfil usa herramientas, la prueba las lleva, asi se sabe que las
   acepta. Un modelo sin cupo gratis contesta 429 y queda descartado.
4. Si el perfil esta en automatico (lo normal), ese pasa a ser su modelo. Si elegiste uno a mano, se respeta y
   solo se muestra cual recomienda Halo.

Si a mitad del dia un modelo se queda sin cupo o lo retiran, el perfil pasa solo al siguiente comprobado
(cambiar_por_agotado) y en la proxima revision vuelve al mejor.

OpenAI gratis solo regala tokens en algunos modelos y NO hay forma de preguntarselo a la API: alli Halo solo
recomienda modelos de la lista publicada por OpenAI (MODELOS_OPENAI_GRATIS); uno nuevo se muestra pero no se
elige solo, porque podria cobrarte.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import costo_cero

log = logging.getLogger("cerebro")

CADA = 12 * 3600          # cada cuanto se revisa el catalogo
VIGENCIA_PRUEBA = 20 * 3600  # una prueba buena vale este tiempo (no se repite en cada revision)
PROBAR_HASTA = 3          # modelos buenos que se buscan por perfil (los primeros de la lista que contesten)
PROBAR_MAXIMO = 10        # pruebas como mucho por perfil en cada revision
VIGENCIA_OCUPADO = 3600   # "ocupado" (503, demora) es pasajero: se vuelve a probar en una hora
CONFIANZA_OCUPADO = 3 * 86400  # un modelo que funciono hace poco y ahora esta ocupado no se cambia por eso

# perfil -> (servicio, papel). Los perfiles del mismo servicio comparten la lista y las pruebas
PERFILES = {
    "gemini": ("gemini", "mejor"),
    "gemini_pro": ("gemini", "mejor"),
    "gemini_rapido": ("gemini", "rapido"),
    "gemini_gratis": ("gemini", "rapido"),
    "groq": ("groq", "mejor"),
    "mistral_gratis": ("mistral", "mejor"),
    "openai_gratis": ("openai_gratis", "mini"),
    "openrouter_gratis": ("openrouter", "mejor"),
    "zai_gratis": ("zai", "mejor"),
    "cloudflare_gratis": ("cloudflare", "mejor"),
}
# OpenRouter gratis da 50 pedidos al dia (1000 con 10 creditos comprados): las pruebas se gastan con cuidado
LIMITES_PRUEBA = {"openrouter": (2, 5)}   # servicio -> (buenos que se buscan, pruebas como mucho)
# Z.ai: los GLM "Flash" cuestan $0; los "FlashX" y los demas se pagan
_ZAI_GRATIS = re.compile(r"glm-[\d.]+v?-flash", re.I)
# familias de modelos abiertos, de mas a menos capaz para conversar y usar herramientas (lo conocido a diciembre
# de 2026); dentro de cada una manda la version mas nueva. Una familia que no esta aqui va al final.
FAMILIAS_ABIERTAS = ("glm", "nemotron", "deepseek", "kimi", "qwen", "gpt-oss", "gemma", "llama", "mistral")
# Cloudflare reparte 10.000 neuronas al dia entre todos sus modelos: primero los que rinden mas por neurona
# (GLM-4.7-Flash gasta 5.500 por millon de tokens de entrada; Nemotron 120B, 45.455)
FAMILIAS_CLOUDFLARE = ("glm", "gemma", "gpt-oss", "qwen", "kimi", "nemotron", "llama", "mistral")
# los que Cloudflare publica en su pagina de precios, por si la busqueda de modelos no contesta
MODELOS_CLOUDFLARE = ("@cf/zai-org/glm-4.7-flash", "@cf/google/gemma-4-26b-a4b-it", "@cf/openai/gpt-oss-120b",
                      "@cf/openai/gpt-oss-20b", "@cf/nvidia/nemotron-3-120b-a12b")

# Lista publicada por OpenAI de los modelos con tokens diarios gratis (grupo grande, de 2.5 o 10 millones):
# help.openai.com/en/articles/10306912 (revisada 22/12/2026). Fuera de esta lista se cobra.
MODELOS_OPENAI_GRATIS = ("gpt-5.4-mini", "gpt-5.4-nano", "gpt-5.1-codex-mini", "gpt-5-mini", "gpt-5-nano",
                         "gpt-4.1-mini", "gpt-4.1-nano", "gpt-4o-mini", "o4-mini", "o3-mini", "o1-mini")

# lo que no es para conversar: voz, imagen, video, embeddings, moderacion, agentes de busqueda, codigo puro...
_NO_CHAT = re.compile(
    r"embed|aqa|tts|speech|audio|image|imagen|veo|video|live|realtime|transcri|whisper|guard|moderation|ocr|"
    r"learnlm|robotics|computer-use|deep-research|search|codestral|devstral|codex|voxtral|pixtral|"
    r"compound|allam|playai|orpheus|distil|saba|vision|lyria|native|exp-\d{4}|-tuning|"
    r"dall-e|sora|davinci|babbage|realtime|transcribe|omni-moderation|chatgpt-4o|gpt-3\.5|"
    r"magistral|ocr|classif|\bft:|antigravity|nano-banana|genie|-fim|mistral-code|vibe-cli", re.I)
_SIN_CUPO = re.compile(r"\b429\b|quota|rate.?limit|resource.?exhausted|limit: ?0|free.?tier", re.I)
_OCUPADO = re.compile(r"\b50[0234]\b|high demand|overloaded|unavailable|try again later|timeout|no contesto a tiempo|"
                      r"sin conexion", re.I)
# el modelo existe pero se paga (Z.ai "Insufficient balance", Cloudflare "not available on the Workers Free plan")
_DE_PAGO = re.compile(r"insufficient balance|recharge|no resource package|not available on the .{0,20}free plan|"
                      r"no credits|credits remaining|add credits|insufficient_quota",
                      re.I)
_SIN_PLAN = re.compile(r"\b402\b|subscription|billing_no|payment required", re.I)
_SIN_HERRAMIENTAS = re.compile(r"function calling is not enabled|does not support tools|tool.{0,20}not supported|"
                               r"tools? (are|is) not supported", re.I)
_RETIRADO = re.compile(r"\b404\b|not.?found|does not exist|decommission|deprecat|no longer|retired|unsupported model|"
                       r"model_not_found|invalid model", re.I)


def _carpeta(cfg) -> Path:
    return cfg.carpeta / "catalogo_modelos.json"


def leer(cfg) -> dict:
    try:
        return json.loads(_carpeta(cfg).read_text("utf-8"))
    except Exception:
        return {}


def _guardar(cfg, d: dict):
    tmp = _carpeta(cfg).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(_carpeta(cfg))


def _sin_prefijo(m: str) -> str:
    return m[7:] if m.startswith("models/") else m


# ------------------------------------------------------------------ orden (sin llamar a nadie)
def version(m: str) -> tuple:
    """'gemini-3.8-flash' -> (3, 8); 'gpt-5.4-mini' -> (5, 4); 'llama-3.3-70b' -> (3, 3). Los tamanos (70b) y las
    fechas no cuentan como version."""
    m = _sin_prefijo(m).lower()
    m = re.sub(r"\d{4}-\d{2}-\d{2}|\d{8}|-\d{4}\b|\d+(\.\d+)?b-\d+e\b|\b\d+(\.\d+)?[bm]\b", " ", m)
    v = re.search(r"(\d+(?:\.\d+)*)", m)
    partes = [int(x) for x in v.group(1).split(".")[:3]] if v else []
    return tuple(partes + [0] * (3 - len(partes)))  # 3 == 3.0.0: se comparan bien con 3.8


# Groq sirve modelos de muchos fabricantes y el nombre no dice cual es mejor: familias en orden de calidad para
# conversar y usar herramientas (lo conocido a diciembre de 2026). Dentro de cada familia manda la version mas
# nueva (una "qwen4" pasa delante de "qwen3" sola); una familia desconocida va despues, por tamano.
FAMILIAS_GROQ = ("gpt-oss", "kimi", "qwen", "deepseek", "llama")


def _familia_groq(m: str) -> int:
    m = m.lower()
    return next((i for i, f in enumerate(FAMILIAS_GROQ) if f in m), len(FAMILIAS_GROQ))


def _familia_abierta(m: str, familias: tuple = FAMILIAS_ABIERTAS) -> int:
    m = m.lower()
    return next((i for i, f in enumerate(familias) if f in m), len(familias))


def es_gratis(servicio: str, mid: str, d: dict | None = None) -> bool:
    """Solo para los servicios donde Halo sabe por el nombre o el precio que el modelo cuesta $0."""
    if servicio == "openrouter":
        return mid.endswith(":free") and not mid.startswith("openrouter/") and (d or {}).get("gratis", True)
    if servicio == "zai":
        return bool(_ZAI_GRATIS.fullmatch(mid))
    return True


def _tamano(m: str) -> float:
    """Miles de millones de parametros que dice el nombre ('gpt-oss-120b' -> 120; '17b-128e' -> 17*128)."""
    m = m.lower()
    if x := re.search(r"(\d+(?:\.\d+)?)b-(\d+)e", m):
        return float(x.group(1)) * float(x.group(2))
    x = re.findall(r"(\d+(?:\.\d+)?)b\b", m)
    return max((float(n) for n in x), default=0.0)


def _nivel(servicio: str, papel: str, m: str) -> int:
    """Que tan bien encaja el modelo en el papel del perfil (mas alto = mejor)."""
    m = _sin_prefijo(m).lower()
    lite = "lite" in m or "nano" in m or "ministral" in m or re.search(r"\b(mini|tiny|small)\b", m.replace("-", " "))
    if servicio == "gemini" and "gemma" in m:
        return 0  # Gemma en AI Studio: respaldo de ultimo recurso
    if servicio == "gemini":
        if papel == "rapido":
            return 3 if "flash" in m and "lite" not in m else 2 if "flash" in m else 1 if "pro" not in m else 0
        return 1 if "lite" in m else 2 if "flash" in m else 3   # "pro" y los nuevos sin flash ni lite: los mas capaces
    if servicio == "mistral":
        return 4 if "large" in m else 3 if "medium" in m else 2 if "small" in m else 1
    if servicio == "openai_gratis":
        return 3 if "mini" in m else 2 if "nano" in m else 1
    return 1 if lite else 2


def _preliminar(m: str) -> bool:
    return bool(re.search(r"preview|exp\b|experimental|beta|alpha|-rc\b", m, re.I))


def candidatos(servicio: str, papel: str, modelos: list[dict]) -> list[str]:
    """Los modelos de conversar en el orden en que conviene probarlos para ese papel."""
    vistos, lista = set(), []
    for d in modelos:
        mid = _sin_prefijo(d["id"])
        if mid in vistos or _NO_CHAT.search(mid) or d.get("chat") is False or d.get("herramientas") is False:
            continue
        if not es_gratis(servicio, mid, d):
            continue  # cuesta dinero: nunca se elige solo
        if servicio == "openai_gratis" and not any(re.fullmatch(re.escape(b) + r"(-\d{4}-\d{2}-\d{2})?", mid)
                                                   for b in MODELOS_OPENAI_GRATIS):
            continue  # fuera de la lista publicada: podria cobrar
        if servicio == "mistral" and re.search(r"-\d{4}$", mid) and d.get("alias_latest"):
            continue  # la version fechada de un "-latest" que ya esta: se usa el "-latest" (se actualiza solo)
        vistos.add(mid)
        lista.append(mid)

    def clave(mid: str):
        v = version(mid)
        if servicio == "groq":
            return (-_nivel(servicio, papel, mid), _preliminar(mid), _familia_groq(mid), [-x for x in v],
                    -_tamano(mid))
        if servicio in ("openrouter", "zai", "cloudflare"):
            base = mid.removesuffix(":free")
            fam = _familia_abierta(base, FAMILIAS_CLOUDFLARE if servicio == "cloudflare" else FAMILIAS_ABIERTAS)
            # dentro de la familia, el mas grande (Nemotron Ultra 550B antes que los chicos) y luego el mas nuevo
            return (fam, _preliminar(base), -_tamano(base), [-x for x in version(base.split("/")[-1])], mid)
        if servicio == "mistral":  # los "-latest" ya apuntan a la version mas nueva de cada nivel
            return (-_nivel(servicio, papel, mid), not mid.endswith("-latest"), [-x for x in v], mid)
        return ("gemma" in mid.lower(), [-x for x in v], -_nivel(servicio, papel, mid), _preliminar(mid), mid)

    lista.sort(key=clave)
    if servicio == "gemini" and papel == "rapido":
        # rapido: primero el nivel (flash antes que pro), luego lo mas nuevo
        lista.sort(key=lambda mid: (-_nivel(servicio, papel, mid), [-x for x in version(mid)], _preliminar(mid)))
    return lista


# ------------------------------------------------------------------ lo que dice cada servicio
async def listar(servicio: str, p: dict) -> list[dict]:
    """[{id, chat?, contexto?, herramientas?}] tal como los informa el servicio."""
    clave = p.get("api_key") or ""
    async with httpx.AsyncClient(timeout=25) as c:
        if servicio == "gemini":
            base = p["url"].rstrip("/").removesuffix("/openai")
            out, pagina = [], ""
            for _ in range(5):
                r = await c.get(f"{base}/models", params={"pageSize": 1000, "pageToken": pagina},
                                headers={"x-goog-api-key": clave})
                r.raise_for_status()
                d = r.json()
                out += [{"id": _sin_prefijo(m["name"]), "contexto": m.get("inputTokenLimit"),
                         "chat": "generateContent" in (m.get("supportedGenerationMethods") or []),
                         "nombre": m.get("displayName") or ""} for m in d.get("models", [])]
                pagina = d.get("nextPageToken") or ""
                if not pagina:
                    break
            return out
        if servicio == "cloudflare":
            base = p["url"].rstrip("/").removesuffix("/ai/v1")
            try:
                r = await c.get(f"{base}/ai/models/search", params={"task": "Text Generation", "per_page": 200},
                                headers={"Authorization": f"Bearer {clave}"})
                r.raise_for_status()
                out = []
                for m in r.json().get("result") or []:
                    props = {str(x.get("property_id")): str(x.get("value")) for x in m.get("properties") or []}
                    out.append({"id": m.get("name") or "", "chat": "text generation" in str(
                        (m.get("task") or {}).get("name", "text generation")).lower(),
                        "herramientas": None if "function_calling" not in props else props["function_calling"] == "true"})
                if out:
                    return [x for x in out if x["id"]]
            except Exception as e:
                log.info("[catalogo] Cloudflare no dio la lista de modelos (%s): uso los de su pagina de precios",
                         str(e)[:100])
            return [{"id": m} for m in MODELOS_CLOUDFLARE]
        if servicio == "openrouter":  # la lista con precios es publica
            r = await c.get("https://openrouter.ai/api/v1/models")
            r.raise_for_status()
            out = []
            for m in r.json().get("data", []):
                precio = m.get("pricing") or {}
                salida = (m.get("architecture") or {}).get("output_modalities") or ["text"]
                out.append({"id": m["id"], "chat": "text" in salida, "contexto": m.get("context_length"),
                            "herramientas": "tools" in (m.get("supported_parameters") or ["tools"]),
                            "gratis": str(precio.get("prompt", "0")) in ("0", "0.0") and
                            str(precio.get("completion", "0")) in ("0", "0.0")})
            return out
        try:
            r = await c.get(f"{p['url'].rstrip('/')}/models", headers={"Authorization": f"Bearer {clave}"})
            r.raise_for_status()
            datos = r.json().get("data", [])
        except Exception:
            if servicio != "zai":
                raise
            # Z.ai puede no dar la lista: los Flash gratis que publica en su pagina de precios (docs.z.ai)
            datos = []
        if servicio == "zai":
            # la lista de Z.ai no siempre trae los Flash gratis: se agregan los que su pagina de precios da a $0
            vistos = {m.get("id") for m in datos}
            datos += [{"id": m} for m in ("glm-4.7-flash", "glm-4.5-flash") if m not in vistos]
    if servicio == "mistral":
        latest = {a for m in datos for a in (m.get("aliases") or []) if a.endswith("-latest")}
        return [{"id": m["id"], "chat": bool((m.get("capabilities") or {}).get("completion_chat", True))
                 and not m.get("deprecation"),
                 "herramientas": (m.get("capabilities") or {}).get("function_calling"),
                 "contexto": m.get("max_context_length"),
                 "alias_latest": bool(set(m.get("aliases") or []) & latest) and not m["id"].endswith("-latest")}
                for m in datos]
    if servicio == "groq":
        return [{"id": m["id"], "chat": m.get("active", True) is not False, "contexto": m.get("context_window")}
                for m in datos]
    return [{"id": m["id"]} for m in datos]


class _HerramientaDePrueba:
    """Una herramienta inofensiva: si el modelo la acepta en la prueba, acepta las de Halo."""
    def esquemas(self):
        return [{"type": "function", "function": {
            "name": "hora_actual", "description": "Devuelve la hora actual (no hace falta para cuentas).",
            "parameters": {"type": "object", "properties": {}, "required": []}}}]

    async def ejecutar(self, nombre, args):
        return "12:00"


async def probar(p: dict, modelo: str) -> dict:
    """Una pregunta minima con respuesta conocida. ok = contesto en tu plan; bien = la respuesta fue correcta."""
    from . import proveedores

    # los que piensan antes de contestar no dicen nada en 30-40 s: necesitan mas plazo para la primera palabra
    q = {**p, "modelo": modelo, "_espera": 60 if p.get("razonamiento") else 30,
         "razonamiento": "low" if p.get("razonamiento") else None}
    t0 = time.perf_counter()
    partes: list[str] = []
    try:
        async for t in proveedores.responder(
                q, [{"role": "user", "content": "¿Cuánto es 17 por 23? Responde solo con el número."}], None,
                300, 0.0, herramientas=_HerramientaDePrueba() if p.get("usa_herramientas") else None):
            if isinstance(t, str):
                partes.append(t)
    except Exception as e:
        texto = str(e)
        estado = ("de_pago" if _DE_PAGO.search(texto) else "sin_plan" if _SIN_PLAN.search(texto) else "sin_herramientas" if _SIN_HERRAMIENTAS.search(texto)
                  else "ocupado" if re.search(r"temporarily|upstream|try again", texto, re.I)
                  else "sin_cupo_gratis" if _SIN_CUPO.search(texto) else "retirado" if _RETIRADO.search(texto)
                  else "ocupado" if _OCUPADO.search(texto) else "fallo")
        return {"ok": False, "estado": estado, "error": texto[:200], "segundos": round(time.perf_counter() - t0, 2)}
    respuesta = "".join(partes)
    bien = "391" in respuesta.replace(".", "").replace(",", "")
    return {"ok": True, "bien": bien, "estado": "comprobado" if bien else "contesto_mal",
            "segundos": round(time.perf_counter() - t0, 2), "cuando": time.time()}


def _hasta_medianoche_pacifico() -> float:
    ahora = datetime.now(timezone(timedelta(hours=-8)))
    manana = (ahora + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return time.time() + (manana - ahora).total_seconds()


def _cuenta(servicio: str, p: dict) -> str:
    """Servicio + huella de la clave: dos claves (dos proyectos de Google) pueden tener modelos y cupos distintos.
    La huella no permite recuperar la clave."""
    return f"{servicio}#{hashlib.sha256((p.get('api_key') or '').encode()).hexdigest()[:8]}"


def _perfil_listo(cfg, nombre: str) -> dict | None:
    """El perfil con su clave (los que usan la de otro la heredan). None si no tiene clave."""
    provs = cfg.datos["proveedores"]
    p = provs.get(nombre)
    if not p or p.get("activado") is False:
        return None
    clave = p.get("api_key") or (provs.get(p.get("clave_de") or "", {}).get("api_key") if p.get("clave_de") else "")
    return {**p, "api_key": clave} if clave else None


_bloqueo = asyncio.Lock()
hay_ocupados = False  # algun modelo estaba ocupado en la ultima revision: la proxima va antes (en una hora)


async def actualizar(cfg, forzar: bool = False, solo: set[str] | None = None) -> dict:
    """Revisa las listas, prueba y elige. Devuelve un resumen {perfil: {...}}."""
    async with _bloqueo:
        cat = leer(cfg)
        if cat.get("formato") != 2:  # pruebas de la version anterior (no distinguia "ocupado"): se repiten
            cat["pruebas"], cat["formato"] = {}, 2
        pruebas: dict = cat.setdefault("pruebas", {})        # "servicio|modelo|h" -> resultado
        agotados: dict = cat.setdefault("agotados", {})      # "servicio|modelo" -> hasta (epoch)
        servicios: dict = cat.setdefault("servicios", {})
        ahora = time.time()
        for k in [k for k, v in agotados.items() if v < ahora]:
            del agotados[k]
        resumen, listas = {}, {}
        cambios = False
        ocupados: set[str] = set()
        for nombre, (servicio, papel) in PERFILES.items():
            if solo and nombre not in solo:
                continue
            p = _perfil_listo(cfg, nombre)
            if p is None or not costo_cero.puede_cambiar_solo(p, cfg):
                continue
            cuenta = _cuenta(servicio, p)
            if cuenta not in listas:
                try:
                    listas[cuenta] = await listar(servicio, p)
                    servicios[cuenta] = {"modelos": [m["id"] for m in listas[cuenta]], "revisado": ahora}
                except Exception as e:
                    log.warning("[catalogo] no pude pedir la lista de modelos de %s: %s", servicio, str(e)[:150])
                    listas[cuenta] = None
            if not listas[cuenta]:
                resumen[nombre] = {"error": "no pude pedir la lista de modelos"}
                continue
            orden = candidatos(servicio, papel, listas[cuenta])
            buenos: list[tuple[str, dict]] = []
            detalle = []
            actual = _sin_prefijo(cfg.datos["proveedores"][nombre].get("modelo") or "")
            hasta, maximo = LIMITES_PRUEBA.get(servicio, (PROBAR_HASTA, PROBAR_MAXIMO))
            for mid in orden:
                if len(buenos) >= hasta or len(detalle) >= maximo:
                    break
                k = f"{cuenta}|{mid}|{'h' if p.get('usa_herramientas') else '-'}"
                previa = pruebas.get(k)
                if f"{cuenta}|{mid}" in agotados:
                    detalle.append({"id": mid, "estado": "agotado_hoy"})
                    continue
                vigencia = VIGENCIA_OCUPADO if (previa or {}).get("estado") == "ocupado" else VIGENCIA_PRUEBA
                if not forzar and previa and ahora - previa.get("cuando", 0) < vigencia:
                    r = previa
                else:
                    if servicio == "openai_gratis":
                        r = {"ok": True, "bien": True, "estado": "en_lista_gratis", "cuando": ahora}  # no se gasta
                    else:
                        r = await probar(p, mid)
                        r["cuando"] = ahora
                        if servicio == "mistral":
                            await asyncio.sleep(1.2)  # plan gratis: 1 pedido por segundo
                    if r.get("ok") and r.get("bien", True):
                        r["ultimo_ok"] = ahora
                    elif previa and previa.get("ultimo_ok"):
                        r["ultimo_ok"] = previa["ultimo_ok"]
                    pruebas[k] = r
                detalle.append({"id": mid, **{x: r[x] for x in ("estado", "segundos") if r.get(x) is not None}})
                if r.get("estado") == "sin_plan":
                    break  # la cuenta no tiene plan de API (402): los demas modelos contestan lo mismo
                if r.get("ok") and r.get("bien", True):
                    buenos.append((mid, r))
                elif r.get("estado") == "ocupado" and (mid == actual or ahora - r.get("ultimo_ok", 0) < CONFIANZA_OCUPADO):
                    # ocupado un rato (Google en horas pico): no se cambia por un modelo peor por eso
                    buenos.append((mid, r))
                    ocupados.add(nombre)
            if not buenos:
                sin_plan = any(d.get("estado") == "sin_plan" for d in detalle)
                resumen[nombre] = {"error": "la cuenta no tiene un plan de API activo (el servicio pide suscripcion)"
                                   if sin_plan else "ningun modelo contesto bien en el plan gratis", "detalle": detalle}
                cat.setdefault("perfiles", {})[nombre] = {"detalle": detalle, "revisado": ahora}
                continue
            # el primero de la lista que sirve: por papel (rapido: flash antes que pro) y luego lo mas nuevo
            elegido = buenos[0][0]
            prov = cfg.datos["proveedores"][nombre]
            alternos = [elegido] + [b[0] for b in buenos if b[0] != elegido]
            prov["modelo_recomendado"] = elegido
            prov["modelos_alternos"] = alternos
            cat.setdefault("perfiles", {})[nombre] = {"detalle": detalle, "revisado": ahora}
            prov.setdefault("modelo_auto", True)
            antes = prov.get("modelo") or ""
            if prov.get("modelo_auto") is not False and _sin_prefijo(antes) != elegido:
                prov["modelo"] = elegido
                log.info("[catalogo] %s: %s -> %s (el mejor gratis comprobado)", nombre, antes or "-", elegido)
            cambios = True
            resumen[nombre] = {"recomendado": elegido, "modelo": prov["modelo"], "auto": prov.get("modelo_auto"),
                               "detalle": detalle}
        cat["revisado"] = ahora
        global hay_ocupados
        hay_ocupados = bool(ocupados)
        _guardar(cfg, cat)
        if cambios:
            cfg.guardar()
        return resumen


def cambiar_por_agotado(cfg, nombre: str, error) -> str | None:
    """El modelo del perfil se quedo sin cupo del dia o lo retiraron: pasa al siguiente comprobado (solo en
    automatico). Devuelve el modelo nuevo o None."""
    texto = str(error)
    sin_cupo_dia = bool(re.search(r"\b429\b", texto) and re.search(r"per ?day|perday|daily", texto, re.I))  # el del minuto se espera
    retirado = bool(re.search(r"\b404\b", texto) and _RETIRADO.search(texto))
    if not (sin_cupo_dia or retirado) or nombre not in PERFILES:
        return None
    prov = cfg.datos["proveedores"].get(nombre) or {}
    if prov.get("modelo_auto") is False:
        return None
    listo = _perfil_listo(cfg, nombre)
    if listo is None or not costo_cero.puede_cambiar_solo(listo, cfg):
        return None
    servicio = _cuenta(PERFILES[nombre][0], listo)
    actual = _sin_prefijo(prov.get("modelo") or "")
    cat = leer(cfg)
    agotados = cat.setdefault("agotados", {})
    agotados[f"{servicio}|{actual}"] = _hasta_medianoche_pacifico() if sin_cupo_dia else time.time() + 7 * 86400
    siguiente = next((m for m in prov.get("modelos_alternos") or []
                      if m != actual and agotados.get(f"{servicio}|{m}", 0) < time.time()), None)
    try:
        _guardar(cfg, cat)
    except OSError:
        pass
    if not siguiente:
        return None
    prov["modelo"] = siguiente
    cfg.guardar()
    log.info("[catalogo] %s: %s %s, paso a %s", nombre, actual, "sin cupo hoy" if sin_cupo_dia else "retirado",
             siguiente)
    return siguiente


def vista(cfg, nombre: str) -> dict:
    """Lo que la app muestra de un perfil: modelos detectados, cual recomienda Halo y si esta en automatico."""
    prov = cfg.datos["proveedores"].get(nombre) or {}
    cat = leer(cfg)
    listo = _perfil_listo(cfg, nombre)
    servicio = _cuenta(PERFILES[nombre][0], listo) if listo and nombre in PERFILES else ""
    return {"auto": prov.get("modelo_auto") is not False, "recomendado": prov.get("modelo_recomendado") or "",
            "modelo": prov.get("modelo") or "", "detalle": (cat.get("perfiles", {}).get(nombre) or {}).get("detalle") or [],
            "detectados": (cat.get("servicios", {}).get(servicio) or {}).get("modelos") or [],
            "revisado": cat.get("revisado"), "automatizable": nombre in PERFILES}

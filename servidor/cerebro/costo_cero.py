"""Solo costo cero (opcional, apagado de fabrica): ningun pedido sale hacia un servicio que no se sepa gratis.

Todo lo que se le manda a un modelo pasa por aqui (chat, fotos, voz, trabajo de fondo, pruebas y reintentos):

- permitido: lo que corre en la PC, y los servicios donde el propio modelo cuesta $0 (OpenRouter ":free", Z.ai Flash).
- permitido: tus cuentas de Claude. Son una suscripcion de precio fijo y siguen siendo las principales.
- permitido mientras dure tu revision (30 dias): los demas. Si cambia la clave, la cuenta o el modelo, hay que revisar.
- sin confirmar: no sale.
- bloqueado: servicios que se pagan, los que dijiste que no se usen, los que tienen facturacion, y cualquiera que haya
  contestado que falta pagar. No vuelve solo: lo revisas tu.

Claude se detiene en la reserva de su plan, y se bloquea si tiene encendidos los creditos extra (se cobran aparte).
No cambia tus modelos ni su orden: los que no pueden salir se saltan y contesta el siguiente (al final, el de la PC).
En costo_cero.json solo se guardan huellas, nunca claves. No viaja en las copias: lo que revisaste vale en esta PC."""
from __future__ import annotations

import contextlib
import ipaddress
import json
import logging
import re
import time
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse

log = logging.getLogger("cerebro")

ARCHIVO = "costo_cero.json"
DIAS = 30
PERMITIDO, SIN_CONFIRMAR, BLOQUEADO = "permitido", "sin_confirmar", "bloqueado"
VOZ = "voz_gemini"  # la voz de Gemini usa la misma clave que el chat, pero no es un perfil
DE_PAGO = ("api.openai.com", "api.mistral.ai", "api.anthropic.com")
# el modelo mismo dice que cuesta $0 (catalogo.es_gratis)
POR_NOMBRE = {"openrouter.ai": "openrouter", "api.z.ai": "zai"}
GOOGLE = "https://generativelanguage.googleapis.com/v1beta"
SIN_LECTURA = 600  # tras no poder leer el plan de Claude, cuanto se espera para volver a preguntar

# solo lo que dice "hay que pagar". Un 429 de Gemini gratis habla de "billing details" y el de OpenRouter de "add 10
# credits": eso es cupo agotado, no un cobro
_PAGO = re.compile(r"payment.?required|insufficient.{0,12}balance|insufficient_quota|insufficient credits|no credits|"
                   r"credits remaining|credits are depleted|requires more credits|please recharge|billing_hard_limit|"
                   r"billing_not_active|credit balance is too low", re.I)

_lock = RLock()
_cfg = None
_cuota = None
_datos: dict = {}
_ruta: Path | None = None
_avisos: list[str] = []
_sin_lectura: dict[str, float] = {}   # cuenta de Claude -> hasta cuando no se vuelve a preguntar por su plan
_dichos: dict[str, str] = {}          # lo que ya se aviso hoy
_remotos: dict[str, tuple[bool, float]] = {}  # modelos de Ollama: ¿corren en su nube?, y cuando lo dijo
REMOTO_VALE = 3600


class NoPermitido(Exception):
    """Este pedido no puede salir con «Solo costo cero»."""
    def __init__(self, motivo: str):
        super().__init__(f"no sale con «Solo costo cero»: {motivo}")


def configurar(cfg, cuota=None):
    """La configuracion que manda y el guardian del plan de Claude. Lo llaman el servidor y el asistente al arrancar."""
    global _cfg, _cuota
    with _lock:
        _cfg = cfg
        _cuota = cuota or _cuota
        for d in (_sin_lectura, _dichos, _remotos, _avisos):
            d.clear()


def activo(cfg=None) -> bool:
    cfg = cfg or _cfg
    return cfg is not None and bool(cfg["modelo"].get("solo_costo_cero", False))


# ------------------------------------------------------------------ lo guardado
def _leer(cfg) -> dict:
    global _ruta, _datos
    ruta = Path(cfg.carpeta) / ARCHIVO
    if ruta != _ruta:
        _ruta = ruta
        try:
            _datos = _sano(json.loads(ruta.read_text(encoding="utf-8")))
        except FileNotFoundError:
            # si al apartar el danado no se pudo escribir el nuevo (disco lleno), sigue en duda
            _datos = {**_sano({}), "dudoso": ruta.with_suffix(".danado.json").exists()}
        except OSError as e:
            # otro programa lo tiene abierto un momento: no se toca, y se vuelve a leer la proxima vez
            log.warning("[costo cero] no pude leer %s ahora (%s)", ARCHIVO, e)
            _ruta, _datos = None, {**_sano({}), "dudoso": True, "sembrado": True}
        except (ValueError, RecursionError) as e:
            # se pudo perder un bloqueo: nada de la nube sale, ni lo que cuesta $0, hasta que lo revises otra vez
            log.warning("[costo cero] no pude leer %s (%s)", ARCHIVO, e)
            _datos = {**_sano({}), "dudoso": True, "sembrado": True}
            with contextlib.suppress(OSError):
                ruta.replace(ruta.with_suffix(".danado.json"))
            _intentar_guardar()
            _avisar("archivo", "Se dañó el archivo con tus revisiones. No uso ningún modelo de la nube hasta que los "
                    "revises otra vez; contesta el de tu PC.", cfg)
    return _datos


def _sano(d) -> dict:
    """Lo guardado con la forma que se espera. Una entrada rara de lo confirmado se descarta; una de lo bloqueado bloquea."""
    if not isinstance(d, dict) or not all(isinstance(d.get(k, {}), dict) for k in ("confirmado", "bloqueado", "apagado")):
        raise ValueError("no tiene la forma esperada")
    confirmado = {k: v for k, v in d.get("confirmado", {}).items()
                  if isinstance(v, dict) and type(v.get("cuando")) in (int, float) and 0 < v["cuando"] < 1e11}
    return {"confirmado": confirmado, "bloqueado": dict(d.get("bloqueado", {})), "apagado": dict(d.get("apagado", {})),
            "sembrado": bool(d.get("sembrado")), "dudoso": bool(d.get("dudoso")),
            "locales": [x for x in d.get("locales", []) if isinstance(x, str)] if isinstance(d.get("locales", []), list) else []}


def _avisar(que: str, texto: str, cfg=None):
    """Una vez al dia por asunto, y solo con el interruptor encendido."""
    hoy = time.strftime("%Y-%m-%d")
    if activo(cfg) and _dichos.get(que) != hoy:
        _dichos[que] = hoy
        _avisos.append(texto)


def _guardar():
    if _ruta is None:
        raise OSError("no se pudo leer lo guardado: no se escribe encima")
    tmp = _ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(_datos, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_ruta)


def _huella(*partes: str) -> str:
    return sha256("|".join(partes).encode("utf-8")).hexdigest()


def _host(p: dict) -> str:
    return (urlparse(p.get("url") or "").hostname or "").lower().rstrip(".")


def _puede_ser_ollama(p: dict) -> bool:
    """Ollama, tambien por su direccion compatible con OpenAI (un perfil como lmstudio). llama.cpp lo arranca Halo."""
    return p.get("tipo") in ("ollama", "openai") and p.get("motor") != "llamacpp"


def _modelo_ollama(p: dict) -> str:
    return _huella(str(p.get("url")), str(p.get("modelo")))


def _en_casa(p: dict) -> bool:
    """El pedido va a un programa de esta PC. Ollama tambien ofrece modelos que corren en su nube: esos no cuentan."""
    if p.get("tipo") not in ("ollama", "openai"):
        return False
    if _puede_ser_ollama(p) and (_remotos.get(_modelo_ollama(p), (False, 0))[0] or re.search(r"[:-]cloud(?![\w-])", str(p.get("modelo") or ""), re.I)):
        return False
    host = _host(p)
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def cuenta_de(p: dict) -> str:
    """La cuenta que pagaria este pedido: el servicio y la clave. En Claude, su carpeta (claude-pro, claude-pro-2): el
    archivo que dice de quien es puede no leerse un momento, y un bloqueo no se puede perder por eso."""
    if p.get("tipo") == "claude_code":
        return _huella("claude_code", p.get("cuenta") or "claude-pro")
    u = urlparse(p.get("url") or "")
    return _huella(str(p.get("tipo")), u.scheme, u.netloc.lower(), u.path if "cloudflare" in _host(p) else "",
                   str(p.get("api_key") or ""))


def _revision_de(p: dict) -> str:
    """A que se refiere una revision tuya: la cuenta y el modelo; en Claude, y donde el modelo ya dice que
    cuesta $0, solo la cuenta."""
    return cuenta_de(p) if p.get("tipo") == "claude_code" or _siempre_gratis(p) else _huella(cuenta_de(p), str(p.get("modelo") or ""))


# ------------------------------------------------------------------ la decision
def _siempre_gratis(p: dict) -> bool | None:
    """True o False si el servicio lo dice por el modelo; None si depende de la cuenta."""
    u = urlparse(p.get("url") or "")
    servicio = POR_NOMBRE.get(u.netloc.lower()) if u.scheme == "https" else None
    if servicio is None:
        return None
    from . import catalogo
    return catalogo.es_gratis(servicio, str(p.get("modelo") or ""))


def de_pago(p: dict) -> bool:
    """Se paga siempre: no hay revision que valga."""
    return (p.get("tipo") == "anthropic" or any(_host(p) == h or _host(p).endswith("." + h) for h in DE_PAGO)
            or _de_pago_por_nombre(p))


def _de_pago_por_nombre(p: dict) -> bool:
    """El servicio se mira sin importar como este escrita la direccion; para darlo por gratis si tiene que ser la exacta."""
    from . import catalogo
    servicio = POR_NOMBRE.get(_host(p))
    return servicio is not None and not catalogo.es_gratis(servicio, str(p.get("modelo") or ""))


def _con_facturacion(p: dict, cfg) -> bool:
    """Dijiste en Ajustes que el proyecto de esa clave tiene la facturacion activa: entonces cobra."""
    provs = cfg["proveedores"]
    clave = p.get("api_key")
    return bool(clave) and any(
        q.get("facturacion_confirmada") and (q.get("api_key") or (provs.get(q.get("clave_de") or "") or {}).get("api_key")) == clave
        for q in provs.values())


def revisar(p: dict, cfg=None) -> dict:
    """{"estado", "motivo", "vence"} de un perfil ya con su clave. No pregunta nada a nadie."""
    cfg = cfg or _cfg
    if _en_casa(p):
        return {"estado": PERMITIDO, "motivo": "corre en tu PC", "vence": None}
    if de_pago(p):
        return {"estado": BLOQUEADO, "motivo": "este servicio se paga por uso", "vence": None}
    if cfg is None:
        return {"estado": SIN_CONFIRMAR, "motivo": "falta tu revisión", "vence": None}
    with _lock:
        d = _leer(cfg)
        cuenta = cuenta_de(p)
        if cuenta in d["apagado"]:
            return {"estado": BLOQUEADO, "motivo": "dijiste que no se use", "vence": None}
        if _con_facturacion(p, cfg):
            if d["confirmado"].pop(_revision_de(p), None):  # si luego se quita esa marca, hay que revisar otra vez
                _intentar_guardar()
            return {"estado": BLOQUEADO, "motivo": "dijiste que esa clave tiene la facturación activa", "vence": None}
        if cuenta in d["bloqueado"]:
            b = d["bloqueado"][cuenta]
            motivo = b.get("motivo") if isinstance(b, dict) else None
            return {"estado": BLOQUEADO, "motivo": f"{motivo or 'hay que pagar'}; no vuelve hasta que lo revises", "vence": None}
        if p.get("tipo") == "claude_code" and not d["dudoso"]:  # tu suscripcion: precio fijo, se usa como siempre
            return {"estado": PERMITIDO, "motivo": "tu suscripción, a precio fijo", "vence": None}
        if _siempre_gratis(p) and not d["dudoso"]:
            return {"estado": PERMITIDO, "motivo": "el modelo cuesta $0", "vence": None}
        c = d["confirmado"].get(_revision_de(p))
        if not c:
            return {"estado": SIN_CONFIRMAR, "motivo": "falta tu revisión de esta cuenta y este modelo", "vence": None}
        cuando = float(c.get("cuando") or 0)
        vence = cuando + DIAS * 86400
        # una fecha del futuro (reloj cambiado) no alarga la revision
        if not cuando - 86400 <= time.time() < vence:
            if activo(cfg) and not c.get("avisado"):
                c["avisado"] = True
                _avisos.append(f"{p.get('nombre') or 'Un modelo'}: pasaron {DIAS} días desde que revisaste que es "
                               "gratis. Dejo de usarlo hasta que lo revises otra vez.")
                _intentar_guardar()
            return {"estado": SIN_CONFIRMAR, "motivo": f"tu revisión tiene más de {DIAS} días", "vence": int(vence)}
        return {"estado": PERMITIDO, "motivo": "lo revisaste tú", "vence": int(vence)}


def _intentar_guardar():
    try:
        _guardar()
    except OSError as e:  # sigue valiendo en memoria hasta el proximo reinicio
        log.warning("[costo cero] no pude guardar %s: %s", ARCHIVO, e)


def permitido(p: dict, cfg=None) -> bool:
    """¿Se puede contar con este modelo? Con el interruptor apagado, siempre."""
    return not activo(cfg) or revisar(p, cfg)["estado"] == PERMITIDO


def puede_cambiar_solo(p: dict, cfg=None) -> bool:
    """¿Halo puede probar y elegir otro modelo de este servicio? Solo donde el nombre ya dice que cuesta $0: en los
    demas, cambiar de modelo anularia tu revision."""
    if not activo(cfg):
        return True
    if urlparse(p.get("url") or "").netloc.lower() not in POR_NOMBRE:
        return False
    with _lock:
        d, cuenta = _leer(cfg or _cfg), cuenta_de(p)
        return cuenta not in d["bloqueado"] and cuenta not in d["apagado"] and (not d["dudoso"] or cuenta in d["confirmado"])


def exigir(p: dict):
    """La puerta: justo antes de mandar. Lanza NoPermitido si no puede salir."""
    if not activo():
        return
    r = revisar(p)
    if r["estado"] != PERMITIDO:
        raise NoPermitido(r["motivo"])


async def exigir_con_plan(p: dict):
    """Como exigir, y ademas pregunta lo que no gasta nada: a Ollama si el modelo corre en su nube (un nombre o un alias
    no siempre lo dice) y a Claude cuanto va del plan."""
    exigir(p)
    if not activo():
        return
    if _puede_ser_ollama(p) and _en_casa(p):
        await _mirar_ollama(p)
    if p.get("tipo") != "claude_code":
        return
    cuenta = p.get("cuenta") or "claude-pro"
    if _cuota is None:
        raise NoPermitido("no puedo ver el plan de Claude")
    if not _cuota.lectura_reciente(cuenta) and time.monotonic() >= _sin_lectura.get(cuenta, 0):
        from . import proveedores
        info = await proveedores.leer_plan_claude(cuenta, 2)
        if info:
            _cuota.anotar_plan(info, cuenta)
            ver_plan(info, cuenta)
        if not _cuota.lectura_reciente(cuenta):
            _sin_lectura[cuenta] = time.monotonic() + SIN_LECTURA
    exigir(p)  # la lectura pudo decir que tiene creditos extra encendidos
    if not _cuota.cuenta_disponible(cuenta):
        _avisar_reserva(cuenta, p.get("nombre") or "Claude")
        raise NoPermitido("el plan de Claude llegó a la reserva")


async def _mirar_ollama(p: dict):
    k = _modelo_ollama(p)
    visto = _remotos.get(k)
    if visto and time.monotonic() - visto[1] < REMOTO_VALE:
        return
    from . import proveedores
    remoto = await proveedores.ollama_remoto(p)
    if remoto is not None:
        ver_ollama(p, remoto)
        exigir(p)
    elif p.get("tipo") == "ollama" and k not in _leer(_cfg)["locales"]:
        # un tropiezo de Ollama no deja muda a la PC: vale lo que ya dijo antes de ese modelo
        raise NoPermitido("Ollama no dijo si ese modelo corre en tu PC")


def ver_ollama(p: dict, remoto: bool):
    """Lo que Ollama dice de donde corre un modelo."""
    if not activo():
        return
    k = _modelo_ollama(p)
    _remotos[k] = (remoto, time.monotonic())
    with _lock:
        locales = _leer(_cfg)["locales"]
        if remoto == (k in locales):
            locales.remove(k) if remoto else locales.append(k)
            _intentar_guardar()


# ------------------------------------------------------------------ lo que se aprende de las respuestas
def _bloquear(p: dict, motivo: str):
    """Se anota aunque este apagado (al encender ya se sabe); el aviso, solo encendido."""
    if _cfg is None:
        return
    with _lock:
        d = _leer(_cfg)
        k = cuenta_de(p)
        if k in d["bloqueado"]:
            return
        d["bloqueado"][k] = {"cuando": time.time(), "motivo": motivo}
        if activo():
            _avisos.append(f"{p.get('nombre') or 'Un modelo'}: {motivo}. Dejo de usar esa cuenta hasta que la revises; "
                           "sigo con los demás.")
        _intentar_guardar()
    log.warning("[costo cero] %s bloqueado: %s", p.get("nombre"), motivo)


def ver_error(p: dict, error: str, codigo: int | None = None):
    """Si el servicio contesto que hay que pagar, esa cuenta no se usa mas hasta que la revises."""
    if activo() and not _en_casa(p) and p.get("tipo") != "claude_code" and (codigo == 402 or _PAGO.search(error or "")):
        _bloquear(p, "contestó que hay que pagar")


def ver_plan(info: dict, cuenta: str = "claude-pro"):
    """Lo que Claude informa de su plan: si los creditos extra (se cobran aparte) estan encendidos, no se usa."""
    if info.get("isUsingOverage") is True or info.get("overageStatus") in ("allowed", "allowed_warning"):
        _bloquear({"tipo": "claude_code", "cuenta": cuenta, "nombre": f"Claude ({cuenta})"},
                  "tiene encendidos los créditos extra, que se cobran aparte")
    elif _cuota is not None and not _cuota.cuenta_disponible(cuenta):
        _avisar_reserva(cuenta, f"Claude ({cuenta})")


def _avisar_reserva(cuenta: str, nombre: str):
    _avisar(f"reserva:{cuenta}", f"{nombre}: su plan llegó a la reserva. Contestan los demás hasta que se renueve.")


def repetir_aviso(texto: str):
    """No se pudo entregar: se vuelve a intentar."""
    with _lock:
        _avisos.append(texto)


def avisos() -> list[str]:
    """Lo que hay que contarle al usuario desde la ultima vez."""
    with _lock:
        out = list(_avisos)
        _avisos.clear()
    return out


# ------------------------------------------------------------------ tu revision
def voz(clave: str, modelo: str) -> dict:
    return {"tipo": "openai", "url": GOOGLE, "api_key": clave, "modelo": modelo, "nombre": "Voz de Gemini"}


def perfiles(cfg) -> Iterator[tuple[str, dict]]:
    """Los perfiles con su clave puesta (los que usan la de otro la heredan), y la voz de Gemini."""
    provs = cfg["proveedores"]
    for nombre, p in provs.items():
        clave = p.get("api_key") or (provs.get(p.get("clave_de") or "") or {}).get("api_key") or ""
        if p.get("tipo") in ("openai", "anthropic") and not clave:
            continue
        yield nombre, {**p, "api_key": clave}
    if clave := (provs.get("gemini") or {}).get("api_key"):
        from .habla import GEMINI_TTS
        yield VOZ, voz(clave, str(cfg["voz"].get("gemini_modelo") or GEMINI_TTS))


def confirmar(cfg, nombre: str, valor: bool) -> bool:
    """Tu revision de una cuenta (vale para todos sus modelos puestos hoy). valor=False: dejar de usarla.
    False si no existe; ValueError si ese servicio siempre se paga."""
    todos = dict(perfiles(cfg))
    p = todos.get(nombre)
    if p is None:
        return False
    if valor and de_pago(p):
        raise ValueError("Ese servicio se paga por uso: con «Solo costo cero» no se puede usar")
    if valor and _con_facturacion(p, cfg):
        raise ValueError("En Ajustes dice que esa clave tiene la facturación activa: no se puede confirmar como gratis")
    cuenta = cuenta_de(p)
    with _lock:
        d = _leer(cfg)
        if valor:
            d["bloqueado"].pop(cuenta, None)
            d["apagado"].pop(cuenta, None)
        else:  # un cobro sigue anotado: quitar tu revision nunca abre la puerta
            d["apagado"][cuenta] = {"cuando": time.time()}
        for q in todos.values():
            if cuenta_de(q) != cuenta or _en_casa(q):
                continue
            if valor and not de_pago(q):
                d["confirmado"][_revision_de(q)] = {"cuando": time.time()}
            else:
                d["confirmado"].pop(_revision_de(q), None)
        _guardar()
    _sin_lectura.clear()
    _dichos.clear()
    return True


def encender(cfg, valor: bool):
    """Cloudflare ya lo revisaste en Ajustes (confirmo_gratis): cuenta desde la PRIMERA vez que enciendes esto, y nada mas
    que esa vez. Apagar y volver a encender no alarga ni rehace ninguna revision."""
    if valor:
        with _lock:
            d = _leer(cfg)
            if not d["sembrado"]:
                d["sembrado"] = True
                for _, p in perfiles(cfg):
                    if "cloudflare" in _host(p) and p.get("confirmo_gratis") is True and cuenta_de(p) not in d["apagado"]:
                        d["confirmado"].setdefault(_revision_de(p), {"cuando": time.time()})
                _guardar()
    antes = activo(cfg)
    cfg["modelo"]["solo_costo_cero"] = valor
    cfg.guardar()
    if valor and not antes:
        fuera = [f"- {m['nombre']}: {m['motivo']}" for m in estado(cfg)["modelos"]
                 if m["encendido"] and m["estado"] != PERMITIDO]
        if fuera:
            _avisar("encendido", "Encendido. Estos no se usan; contestan los demás:\n" + "\n".join(fuera), cfg)


def elegido_no_sale(cfg, nombre: str) -> bool:
    """El modelo que fijaste a mano no puede salir: se contesta como en automatico, y se dice por que."""
    if not activo(cfg) or nombre in (None, "", "auto") or nombre in cfg.proveedores_activos():
        return False
    p = dict(perfiles(cfg)).get(nombre)
    r = revisar(p, cfg) if p else {"estado": PERMITIDO}
    if r["estado"] == PERMITIDO:  # no esta listo por otra cosa (sin clave, sin sesion): como siempre
        return False
    _avisar(f"elegido:{nombre}", f"Elegiste {p.get('nombre') or nombre}, pero no lo uso: {r['motivo']}. Contesta el "
            "siguiente que no cuesta.", cfg)
    return True


def estado(cfg) -> dict:
    """Como esta cada modelo con esta regla (tambien con el interruptor apagado, para verlo antes de encenderlo)."""
    def uno(n, p):
        r = revisar(p, cfg)
        if p.get("tipo") == "claude_code" and r["estado"] == PERMITIDO and _cuota is not None:
            cuenta = p.get("cuenta") or "claude-pro"
            r = {**r, "ahora_no": "" if _cuota.cuenta_disponible(cuenta) else "el plan llegó a la reserva"}
        return {"id": n, "nombre": p.get("nombre", n), "modelo": p.get("modelo") or "",
                "encendido": p.get("activado") is not False, **r}
    return {"activo": activo(cfg), "dias": DIAS, "modelos": [uno(n, p) for n, p in perfiles(cfg)]}

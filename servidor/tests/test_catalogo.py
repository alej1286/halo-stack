import asyncio

from cerebro import catalogo
from cerebro.config import Config


def _ids(lista):
    return [{"id": x} for x in lista]


def test_orden_de_candidatos():
    gem = _ids(["models/antigravity-preview-09-2026", "models/gemini-4-hydrogen", "models/gemini-3.8-flash", "models/gemini-3.5-flash-lite",
                "models/text-embedding-004", "models/gemini-3.8-flash-tts", "models/gemma-3-27b-it", "models/imagen-4"])
    assert catalogo.candidatos("gemini", "mejor", gem)[:2] == ["gemini-4-hydrogen", "gemini-3.8-flash"]
    assert catalogo.candidatos("gemini", "rapido", gem)[0] == "gemini-3.8-flash"
    assert catalogo.candidatos("gemini", "rapido", _ids(["gemini-3-flash-preview", "gemini-3.8-flash"]))[0] == \
        "gemini-3.8-flash"  # 3.8 es mas nuevo que 3
    assert not {"text-embedding-004", "gemini-3.8-flash-tts", "imagen-4"} & set(
        catalogo.candidatos("gemini", "mejor", gem))  # no son para conversar
    assert catalogo.candidatos("gemini", "mejor", gem + _ids(["gemma-4-31b-it"]))[-2:] == ["gemma-4-31b-it",
                                                                                          "gemma-3-27b-it"]  # al final
    gq = _ids(["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "whisper-large-v3", "groq/compound",
               "meta-llama/llama-guard-4-12b", "llama-3.1-8b-instant"])
    assert catalogo.candidatos("groq", "mejor", gq) == ["openai/gpt-oss-120b", "llama-3.3-70b-versatile",
                                                        "llama-3.1-8b-instant"]
    mi = [{"id": "mistral-large-latest"}, {"id": "mistral-large-2512", "alias_latest": True},
          {"id": "mistral-small-latest"}, {"id": "codestral-latest"}]
    assert catalogo.candidatos("mistral", "mejor", mi) == ["mistral-large-latest", "mistral-small-latest"]
    # OpenAI: solo los de la lista publicada de tokens gratis (uno nuevo podria cobrar)
    oa = _ids(["gpt-6-mini", "gpt-5.5", "gpt-5.4-mini-2026-03-17", "gpt-4o-mini"])
    assert catalogo.candidatos("openai_gratis", "mini", oa) == ["gpt-5.4-mini-2026-03-17", "gpt-4o-mini"]


def test_elige_el_mejor_comprobado_y_respeta_el_manual(tmp_path, monkeypatch):
    cfg = Config(tmp_path / "config.toml")
    cfg["proveedores"]["gemini"]["api_key"] = "clave-g"
    cfg["proveedores"]["groq"]["api_key"] = "clave-q"
    cfg["proveedores"]["groq"]["modelo_auto"] = False  # lo eligio el a mano
    cfg["proveedores"]["groq"]["modelo"] = "llama-3.3-70b-versatile"
    listas = {"gemini": _ids(["gemini-5-pro", "gemini-4-hydrogen", "gemini-3.8-flash"]),
              "groq": _ids(["openai/gpt-oss-120b", "llama-3.3-70b-versatile"])}
    probados = []

    async def listar(servicio, p):
        return listas[servicio]

    async def probar(p, modelo):
        probados.append(modelo)
        if modelo == "gemini-5-pro":  # sin cupo gratis
            return {"ok": False, "estado": "sin_cupo_gratis", "segundos": 0.3}
        return {"ok": True, "bien": True, "estado": "comprobado", "segundos": 0.9 if "flash" in modelo else 2.0}

    monkeypatch.setattr(catalogo, "listar", listar)
    monkeypatch.setattr(catalogo, "probar", probar)
    r = asyncio.run(catalogo.actualizar(cfg))
    p = cfg["proveedores"]
    assert p["gemini"]["modelo"] == "gemini-4-hydrogen"  # el de version mas alta que si contesto gratis
    assert p["gemini_rapido"]["modelo"] == "gemini-3.8-flash"
    assert p["groq"]["modelo"] == "llama-3.3-70b-versatile"  # manual: se respeta
    assert p["groq"]["modelo_recomendado"] == "openai/gpt-oss-120b"
    assert r["gemini"]["detalle"][0]["estado"] == "sin_cupo_gratis"
    # las pruebas de Gemini sirven para sus tres perfiles (misma clave): no se repiten
    assert probados.count("gemini-4-hydrogen") == 1
    # una segunda revision no vuelve a probar lo que se comprobo hace poco
    n = len(probados)
    asyncio.run(catalogo.actualizar(cfg))
    assert len(probados) == n
    assert Config(tmp_path / "config.toml")["proveedores"]["gemini"]["modelo"] == "gemini-4-hydrogen"  # guardado


def test_sin_cupo_del_dia_pasa_al_siguiente(tmp_path):
    cfg = Config(tmp_path / "config.toml")
    p = cfg["proveedores"]["gemini"]
    p.update(api_key="clave-g", modelo="gemini-4-hydrogen", modelos_alternos=["gemini-4-hydrogen", "gemini-3.8-flash"])
    error = "Gemini 429: Quota exceeded for metric generate_content_free_tier_requests, limit per day"
    assert catalogo.cambiar_por_agotado(cfg, "gemini", error) == "gemini-3.8-flash"
    assert p["modelo"] == "gemini-3.8-flash"
    assert catalogo.cambiar_por_agotado(cfg, "gemini", error) is None  # el otro ya se agoto hoy: no hay mas
    # un limite por minuto no cambia de modelo (se espera unos segundos)
    p["modelo"] = "gemini-4-hydrogen"
    assert catalogo.cambiar_por_agotado(cfg, "gemini", "429 rate limit, try again in 4s") is None
    assert catalogo.cambiar_por_agotado(cfg, "gemini", "429 Quota exceeded, limit PerMinute") is None
    p["modelo_auto"] = False  # manual: no se toca
    assert catalogo.cambiar_por_agotado(cfg, "gemini", error) is None


def test_prueba_real_con_herramientas(monkeypatch):
    from cerebro import proveedores
    vistos = {}

    async def responder(p, mensajes, foto, max_tokens, temperatura, herramientas=None):
        vistos["herr"] = herramientas.esquemas() if herramientas else None
        vistos["modelo"] = p["modelo"]
        yield "391"

    monkeypatch.setattr(proveedores, "responder", responder)
    r = asyncio.run(catalogo.probar({"tipo": "openai", "url": "x", "usa_herramientas": True}, "m1"))
    assert r["ok"] and r["bien"] and vistos["herr"] and vistos["modelo"] == "m1"

    async def sin_cupo(*a, **k):
        raise proveedores.ErrorProveedor("API 429: RESOURCE_EXHAUSTED limit: 0")
        yield

    monkeypatch.setattr(proveedores, "responder", sin_cupo)
    r = asyncio.run(catalogo.probar({"tipo": "openai", "url": "x"}, "m2"))
    assert not r["ok"] and r["estado"] == "sin_cupo_gratis"


def test_ocupado_un_rato_no_cambia_el_modelo(tmp_path, monkeypatch):
    """Google contesta 503 (mucha demanda) un momento: no se baja a un modelo mas viejo por eso. Un 402 (sin plan)
    o un modelo que no acepta herramientas si quedan fuera."""
    cfg = Config(tmp_path / "config.toml")
    cfg["proveedores"]["gemini"]["api_key"] = "clave-g"
    cfg["proveedores"]["gemini_rapido"]["modelo"] = "gemini-3.8-flash"
    lista = _ids(["gemini-3.8-flash", "gemini-3-flash-preview", "gemini-5-pro", "gemini-4-hydrogen"])
    from cerebro import proveedores
    errores = {"gemini-3.8-flash": "API 503: This model is currently experiencing high demand",
               "gemini-5-pro": "API 400: Function calling is not enabled for models/gemini-5-pro"}

    async def listar(servicio, p):
        return lista

    async def responder(p, mensajes, foto, max_tokens, temperatura, herramientas=None):
        if p["modelo"] in errores:
            raise proveedores.ErrorProveedor(errores[p["modelo"]])
        yield "391"

    monkeypatch.setattr(catalogo, "listar", listar)
    monkeypatch.setattr(proveedores, "responder", responder)
    r = asyncio.run(catalogo.actualizar(cfg, solo={"gemini_rapido", "gemini"}))
    assert cfg["proveedores"]["gemini_rapido"]["modelo"] == "gemini-3.8-flash"  # ocupado, pero es el que usa
    assert catalogo.hay_ocupados
    estados = {d["id"]: d["estado"] for d in r["gemini"]["detalle"]}
    assert estados["gemini-5-pro"] == "sin_herramientas" and cfg["proveedores"]["gemini"]["modelo"] == "gemini-4-hydrogen"
    assert catalogo._SIN_PLAN.search("402: You need a subscription to access this API")


def test_openrouter_y_zai_solo_modelos_de_cero(tmp_path, monkeypatch):
    lista = [{"id": "deepseek/deepseek-v4:free", "gratis": True}, {"id": "deepseek/deepseek-v4", "gratis": False},
             {"id": "openrouter/free"}, {"id": "z-ai/glm-5.2:free"}, {"id": "acme/raro-1:free"},
             {"id": "meta-llama/llama-3.3-70b-instruct:free"}, {"id": "qwen/qwen4-35b:free", "herramientas": False},
             {"id": "google/gemma-4-27b:free", "gratis": False}]
    orden = catalogo.candidatos("openrouter", "mejor", lista)
    assert orden == ["z-ai/glm-5.2:free", "deepseek/deepseek-v4:free", "meta-llama/llama-3.3-70b-instruct:free",
                     "acme/raro-1:free"]  # sin los de pago, sin el enrutador al azar ni los que no usan herramientas
    zai = _ids(["glm-4.7-flash", "glm-4.7-flashx", "glm-5.2", "glm-4.5-flash"])
    assert catalogo.candidatos("zai", "mejor", zai) == ["glm-4.7-flash", "glm-4.5-flash"]


def test_mistral_queda_apagado_y_gratis_sin_tus_datos(tmp_path):
    from cerebro import selector
    from cerebro.config import ENTRENAN_CON_DATOS
    cfg = Config(tmp_path / "config.toml")
    assert cfg["proveedores"]["mistral_gratis"]["activado"] is False  # Free mode ya no incluye API (402)
    for n in ("openrouter_gratis", "zai_gratis"):
        cfg["proveedores"][n]["api_key"] = "clave"
    cfg["proveedores"]["openrouter_gratis"]["modelo"] = "deepseek/deepseek-v4:free"
    act = cfg.proveedores_activos()
    assert {"openrouter_gratis", "zai_gratis"} <= set(act)  # gratis por como funcionan: sin casilla que confirmar
    assert {"openrouter_gratis", "zai_gratis"} <= set(ENTRENAN_CON_DATOS)
    assert "zai_gratis" in selector.alternativas("normal", act)
    assert "zai_gratis" not in selector.alternativas("personal", act)


def test_cloudflare_pide_cuenta_y_elige_el_que_rinde_mas(tmp_path):
    cfg = Config(tmp_path / "config.toml")
    p = cfg["proveedores"]["cloudflare_gratis"]
    p.update(api_key="token", confirmo_gratis=True)
    assert "cloudflare_gratis" not in cfg.proveedores_activos()  # falta el ID de la cuenta
    p["url"] = "https://api.cloudflare.com/client/v4/accounts/" + "a" * 32 + "/ai/v1"
    assert "cloudflare_gratis" in cfg.proveedores_activos()
    orden = catalogo.candidatos("cloudflare", "mejor", _ids(catalogo.MODELOS_CLOUDFLARE))
    assert orden[0] == "@cf/zai-org/glm-4.7-flash" and orden[-1] == "@cf/nvidia/nemotron-3-120b-a12b"
    # OpenRouter: dentro de una familia, el mas grande primero
    o = catalogo.candidatos("openrouter", "mejor", _ids(["nvidia/nemotron-3.5-super-vl:free",
                                                         "nvidia/nemotron-3-ultra-550b-a55b:free", "z-ai/glm-5.3:free",
                                                         "google/gemma-4-31b-it:free"]))
    assert o == ["z-ai/glm-5.3:free", "nvidia/nemotron-3-ultra-550b-a55b:free", "nvidia/nemotron-3.5-super-vl:free",
                 "google/gemma-4-31b-it:free"]


def test_modelo_de_pago_no_corta_la_busqueda(tmp_path, monkeypatch):
    """Z.ai lista un Flash nuevo que en realidad se paga: queda marcado y se sigue con los gratis de siempre."""
    from cerebro import proveedores
    cfg = Config(tmp_path / "config.toml")
    cfg["proveedores"]["zai_gratis"]["api_key"] = "clave"

    async def listar(servicio, p):
        return [{"id": "glm-5.3-flash"}, {"id": "glm-4.7-flash"}]

    async def responder(p, mensajes, foto, max_tokens, temperatura, herramientas=None):
        if p["modelo"] == "glm-5.3-flash":
            raise proveedores.ErrorProveedor('429: {"error":{"code":"1113","message":"Insufficient balance or no '
                                             'resource package. Please recharge."}}')
        yield "391"

    monkeypatch.setattr(catalogo, "listar", listar)
    monkeypatch.setattr(proveedores, "responder", responder)
    r = asyncio.run(catalogo.actualizar(cfg, solo={"zai_gratis"}))
    assert r["zai_gratis"]["detalle"][0]["estado"] == "de_pago"
    assert cfg["proveedores"]["zai_gratis"]["modelo"] == "glm-4.7-flash"

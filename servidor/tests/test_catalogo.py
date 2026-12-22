import asyncio

from cerebro import catalogo
from cerebro.config import Config


def _ids(lista):
    return [{"id": x} for x in lista]


def test_orden_de_candidatos():
    gem = _ids(["models/gemini-4-hydrogen", "models/gemini-3.8-flash", "models/gemini-3.5-flash-lite",
                "models/text-embedding-004", "models/gemini-3.8-flash-tts", "models/gemma-3-27b-it", "models/imagen-4"])
    assert catalogo.candidatos("gemini", "mejor", gem)[:2] == ["gemini-4-hydrogen", "gemini-3.8-flash"]
    assert catalogo.candidatos("gemini", "rapido", gem)[0] == "gemini-3.8-flash"
    assert not {"text-embedding-004", "gemini-3.8-flash-tts", "gemma-3-27b-it", "imagen-4"} & set(
        catalogo.candidatos("gemini", "mejor", gem))  # no son para conversar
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

import asyncio
import json

from cerebro import proveedores, selector, uso_modelos
from cerebro.config import Config


def _activos(cfg):
    return cfg.proveedores_activos()


def test_gratis_solo_con_confirmacion(tmp_path):
    cfg = Config(tmp_path / "config.toml")
    cfg["proveedores"]["mistral_gratis"]["activado"] = True  # apagado de fabrica (ya no tiene API gratis)
    for n in ("mistral_gratis", "openai_gratis", "gemini_gratis"):
        cfg["proveedores"][n]["api_key"] = "clave"
    assert not {"mistral_gratis", "openai_gratis", "gemini_gratis"} & set(_activos(cfg))
    for n in ("mistral_gratis", "openai_gratis", "gemini_gratis"):
        cfg["proveedores"][n]["confirmo_gratis"] = True
    assert {"mistral_gratis", "openai_gratis", "gemini_gratis"} <= set(_activos(cfg))
    assert cfg["proveedores"]["openai_gratis"]["usa_herramientas"] is False  # el plan no cubre herramientas


def test_gratis_que_entrenan_no_ven_tus_datos(tmp_path):
    cfg = Config(tmp_path / "config.toml")
    cfg["proveedores"]["mistral_gratis"]["activado"] = True
    for n in ("mistral_gratis", "openai_gratis", "gemini_gratis", "groq"):
        cfg["proveedores"][n].update(api_key="clave", confirmo_gratis=True)
    act = _activos(cfg)
    normal = selector.alternativas("normal", act)
    assert "mistral_gratis" in normal and "openai_gratis" in normal
    assert normal.index("groq") < normal.index("mistral_gratis")  # son respaldo, no lo primero
    for tipo in ("personal", "resumen", "google", "foto"):
        lista = selector.alternativas(tipo, act)
        assert "mistral_gratis" not in lista and "openai_gratis" not in lista
    assert "mistral_gratis" not in selector.alternativas("complejo", act, origen="fondo")


def test_tope_de_tokens(tmp_path):
    uso_modelos.configurar(tmp_path)
    url, mod = "https://api.openai.com/v1", "gpt-5.4-mini-2026-03-17"
    uso_modelos.intentar(url, mod, tope_tokens=1000, estimados=400)
    uso_modelos.sumar_tokens(url, mod, 700)
    assert uso_modelos.estado(url, mod)["tokens_hoy"] == 700
    try:
        uso_modelos.intentar(url, mod, tope_tokens=1000, estimados=400)  # 700 + 400 > 1000: no se manda
        assert False
    except uso_modelos.LimiteLocal:
        pass


def test_sin_datos_personales():
    from cerebro.asistente import Asistente
    a = Asistente.__new__(Asistente)
    a._web_actual = ""
    a._ultimo_origen = "telefono"
    msgs = [{"role": "system", "content": "Datos fijos del usuario: se llama Pedro"},
            {"role": "user", "content": "¿como se llama mi perro?"}, {"role": "assistant", "content": "Toby"},
            {"role": "user", "content": "[contexto]\nLo que sabes del usuario: vive en la calle 8\n[/contexto]\n\n"
                                        "¿que es la fotosintesis?"}]
    limpio = a._sin_datos_personales(msgs)
    texto = json.dumps(limpio, ensure_ascii=False)
    assert "fotosintesis" in texto and "Pedro" not in texto and "Toby" not in texto and "calle 8" not in texto


def test_cuenta_de_claude_y_servicios_sin_identidad(tmp_path):
    from cerebro import cuentas
    (tmp_path / ".credentials.json").write_text("{}")
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "pro@ejemplo.com",
                                                                        "organizationName": "Org"}}))
    r = asyncio.run(cuentas.identificar({"tipo": "claude_code"}, "", tmp_path))
    assert r["correo"] == "pro@ejemplo.com" and r["detalle"] == "Org"
    # con token, el .claude.json puede ser de una sesion vieja de otra cuenta: no se dice un correo que puede estar mal
    (tmp_path / "oauth_token.txt").write_text("sk-ant-oat-prueba")
    r = asyncio.run(cuentas.identificar({"tipo": "claude_code"}, "", tmp_path))
    assert r["correo"] == "" and "token" in r["detalle"]
    r = asyncio.run(cuentas.identificar({"tipo": "openai", "url": "https://api.groq.com/openai/v1"}, "k", None))
    assert r["correo"] == "" and r["detalle"] == cuentas.SIN_IDENTIDAD
    assert asyncio.run(cuentas.identificar({"tipo": "ollama", "url": "http://127.0.0.1:11434"}, "", None)) is None
    assert cuentas.nombre_cuenta({"cuenta_detectada": {"correo": ""}}) == ""

import asyncio

from cerebro import guardian, local_moe, proveedores


def test_llamacpp_va_por_api_openai_sin_pensar(monkeypatch):
    visto = {}

    async def falso(p, mensajes, foto, max_tokens, temperatura, herramientas=None):
        visto.update(p=p, herramientas=herramientas)
        yield "hola"

    monkeypatch.setattr(proveedores, "_openai", falso)
    p = local_moe._proveedor_moe()

    async def correr():
        return [t async for t in proveedores.responder(p, [{"role": "user", "content": "x"}], None, 50, 0.1,
                                                       herramientas="H")]

    assert asyncio.run(correr()) == ["hola"]
    assert visto["p"]["usa_herramientas"] and visto["p"]["sin_pensar"] and visto["herramientas"] == "H"
    assert p["tipo"] == "ollama"  # para el asistente sigue siendo "local" (modo estricto, nunca en pausa)


def test_guardian_no_confunde_llamacpp_con_ollama():
    class Cfg:
        def proveedores_activos(self):
            return {"local_moe": local_moe._proveedor_moe()}

    assert guardian.Guardian(Cfg())._locales() == []


def test_prueba_cortada_no_deja_nada(tmp_path, monkeypatch):
    monkeypatch.setenv("HALO_STACK_DIR", str(tmp_path))

    class Cfg:
        guardado = False
        datos = {"proveedores": {"local": {}, "local_moe": local_moe._proveedor_moe()},
                 "modelo": {"local_preferido": "local_moe"}}

        def guardar(self):
            self.guardado = True

    c = Cfg()
    local_moe.limpiar_al_arrancar(c)
    assert "local_moe" not in c.datos["proveedores"]
    assert c.datos["modelo"]["local_preferido"] == "local" and c.guardado

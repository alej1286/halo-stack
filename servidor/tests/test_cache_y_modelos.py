import asyncio
import time

from cerebro import asistente, proveedores, salud_modelos
from cerebro.charla import filtros, textos, utiles


def test_solo_memoria_mismas_herramientas_sin_buscar():
    class H:
        def esquemas(self):
            return [{"function": {"name": "buscar_web"}}]

        async def ejecutar(self, nombre, args):
            raise AssertionError("no debia salir a buscar")

    h = filtros.SoloMemoria(H())
    assert h.esquemas() == H().esquemas()  # el modelo ve lo mismo: su cache sirve
    assert "memoria" in asyncio.run(h.ejecutar("buscar_web", {"q": "x"}))


def test_nota_al_final_una_sola_vez():
    m = [{"role": "system", "content": "fijo"}, {"role": "user", "content": "pregunta"}]
    una = utiles.con_nota(m, textos.NOTA_SOLO_MEMORIA)
    assert una[0] == m[0] and una[-1]["content"].endswith(textos.NOTA_SOLO_MEMORIA)
    assert utiles.con_nota(una, textos.NOTA_SOLO_MEMORIA) == una


def test_al_arrancar_solo_lo_que_le_quedaba(tmp_path):
    ahora = time.time()
    (tmp_path / salud_modelos.ARCHIVO).write_text(__import__("json").dumps({"cuando": ahora, "modelos": {
        "viejo": {"ok": False, "estado": "ocupado", "cuando": ahora - 3600},   # ocupado hace 1 h: ya no
        "nuevo": {"ok": False, "estado": "ocupado", "cuando": ahora - 600},    # le quedan ~20 min
        "sin_saldo": {"ok": False, "estado": "de_pago", "cuando": ahora - 3600},  # un dia
        "bueno": {"ok": True, "estado": "comprobado", "cuando": ahora}}}))
    for n in ("viejo", "nuevo", "sin_saldo", "bueno"):
        proveedores._PAUSA.pop(n, None)
    salud_modelos.aplicar_al_arrancar(tmp_path)
    assert not proveedores.en_pausa("viejo") and not proveedores.en_pausa("bueno")
    assert 1100 < proveedores._PAUSA["nuevo"] - time.monotonic() < 1300
    assert proveedores._PAUSA["sin_saldo"] - time.monotonic() > 20 * 3600


def test_revision_reactiva_al_que_funciona_y_prueba_en_fila(tmp_path, monkeypatch):
    from cerebro import catalogo

    corriendo = {"n": 0, "max": 0}

    async def probar(p, modelo):
        corriendo["n"] += 1
        corriendo["max"] = max(corriendo["max"], corriendo["n"])
        await asyncio.sleep(0.01)
        corriendo["n"] -= 1
        return {"ok": True, "bien": True, "estado": "comprobado"}

    monkeypatch.setattr(catalogo, "probar", probar)

    class Cfg:
        carpeta = tmp_path

        def proveedores_activos(self):
            g = {"tipo": "openai", "url": "https://google", "api_key": "k"}
            return {"gemini": g, "gemini_rapido": dict(g), "gemini_pro": dict(g)}

    proveedores._PAUSA["gemini"] = time.monotonic() + 1800  # estaba en pausa
    d = asyncio.run(salud_modelos.revisar(Cfg()))
    assert not proveedores.en_pausa("gemini")  # paso la prueba: vuelve ya
    assert corriendo["max"] == 1  # misma clave: uno tras otro, no los tres a la vez
    assert salud_modelos.proxima(d) == salud_modelos.CADA


def test_pasajeros_se_vuelven_a_probar_en_media_hora():
    d = {"modelos": {"a": {"ok": False, "estado": "ocupado"}, "b": {"ok": False, "estado": "de_pago"},
                     "c": {"ok": True, "estado": "comprobado"}}}
    assert salud_modelos.pasajeros(d) == {"a"} and salud_modelos.proxima(d) == salud_modelos.OCUPADO_S


def test_sin_creditos_es_de_pago():
    from cerebro import catalogo
    assert catalogo._DE_PAGO.search("You have no credits remaining. Add credits to continue")


def test_donde_trabajo_lleva_el_puesto(tmp_path):
    from cerebro.charla.patrones import PREGUNTA_TRABAJO, plano
    from cerebro.charla.utiles import puesto_actual
    from cerebro.memoria import Memoria

    for q in ("¿Dónde trabajo?", "¿En qué trabajo?", "¿Cuál es mi puesto?", "¿A qué me dedico?"):
        assert PREGUNTA_TRABAJO.search(plano(q).lower()), q
    assert not PREGUNTA_TRABAJO.search(plano("¿Dónde trabaja mi esposa?").lower())
    import inspect
    assert "puesto" in inspect.getsource(puesto_actual)


def test_hermano_se_salta_en_la_pregunta_pero_no_queda_en_pausa():
    import inspect
    src = inspect.getsource(asistente.Asistente._con_respaldo)
    assert "for k in hermanos if caido else []" in src


def test_si_el_grande_se_apago_contesta_el_9b(monkeypatch):
    from cerebro import local_moe

    monkeypatch.setattr(local_moe, "disponible", lambda: False)
    llamadas = []

    async def responder(p, mensajes, foto, max_tokens, temperatura, herramientas=None):
        llamadas.append(p.get("modelo"))
        yield "listo"

    monkeypatch.setattr(proveedores, "responder", responder)
    moe = {"tipo": "ollama", "motor": "llamacpp", "modelo": "gemma", "url": "http://x/v1"}
    nueve = {"tipo": "ollama", "modelo": "qwen3.5:9b", "url": "http://127.0.0.1:11434"}

    class Cfg:
        datos = {"modelo": {"local_preferido": "local_moe", "temperatura": 0.3}, "proveedores": {}}

        def proveedores_activos(self):
            return {"local": nueve}

        def __getitem__(self, k):
            return self.datos[k]

    a = asistente.Asistente.__new__(asistente.Asistente)
    a.cfg = Cfg()
    a.herramientas = None
    a._tokens = lambda: 100
    a._tipo_actual = "charla"
    a._activos_sin_pausa = lambda: {"local_moe": moe, "local": nueve}

    async def todo():
        return [t async for t in a._con_respaldo("local_moe", moe, [{"role": "user", "content": "hola"}], None, False)]

    out = asyncio.run(todo())
    assert "listo" in out and llamadas == ["qwen3.5:9b"]


def test_ram_baja_al_cargar_no_apaga(monkeypatch):
    from cerebro import local_moe
    monkeypatch.setattr(local_moe, "_listo_desde", 1000.0)  # sin depender de cuanto lleva encendida la maquina
    monkeypatch.setattr(local_moe.time, "monotonic", lambda: 1030.0)
    assert not local_moe.asentado()
    monkeypatch.setattr(local_moe.time, "monotonic", lambda: 1400.0)
    assert local_moe.asentado()


def test_regla_estricta_al_final_en_el_modelo_grande(monkeypatch):
    vistos = []

    async def responder(p, mensajes, foto, max_tokens, temperatura, herramientas=None):
        vistos.append(mensajes)
        yield "Listo."

    monkeypatch.setattr(proveedores, "responder", responder)

    class X:
        _tokens = staticmethod(lambda: 100)

    msgs = [{"role": "system", "content": "fijo"}, {"role": "user", "content": "¿algo?"}]
    moe = {"tipo": "ollama", "motor": "llamacpp"}

    async def correr():
        return [t async for t in asistente.Asistente._local_estricto(X(), moe, msgs, None, None)]

    asyncio.run(correr())
    enviados = vistos[0]
    assert [m["role"] for m in enviados] == ["system", "user"]  # sin un segundo mensaje de sistema
    assert enviados[0] == msgs[0] and enviados[-1]["content"].endswith(textos.REGLA_LOCAL)


def test_se_puede_preguntar_en_el_primer_minuto_de_la_pc(monkeypatch):
    """time.monotonic() cuenta desde que se encendio la PC: con menos de 60 s fallaba la primera pregunta."""
    import types

    from cerebro.asistente import Asistente
    from cerebro.charla import aprender
    a = Asistente.__new__(Asistente)
    a.mem = types.SimpleNamespace(grafo=types.SimpleNamespace(nombres_conocidos=lambda n: ["Fulano"]))
    monkeypatch.setattr(aprender.time, "monotonic", lambda: 5.0)
    assert a._vale_aprender("que sabes de fulano")

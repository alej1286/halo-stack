"""Una llamada nunca se queda callada, no promete lo que no llega y no la cambia una tarea de fondo."""
import ast
import asyncio
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cerebro import asistente, local_moe, preparar_llamada
from cerebro.charla import turno
from cerebro.tope_llamada import con_tope_de_llamada


async def _llamar(gen, tope=.1, esperar=.3):
    avisos = []

    async def avisar(texto, titulo, urgente=False):
        avisos.append(texto)
    salida = [e async for e in con_tope_de_llamada(gen, "¿que me escribio Ana?", avisar, tope=tope)]
    await asyncio.sleep(esperar)
    return salida, avisos


def test_reviso_tu_whatsapp_no_cuenta_como_respuesta():
    async def lento():
        yield {"t": "delta", "texto": "Reviso tu WhatsApp… ", "espera": True}
        await asyncio.sleep(.25)
        yield {"t": "fin", "texto": "Ana llega a las cinco."}
    salida, avisos = asyncio.run(_llamar(lento()))
    assert "por mensaje" in salida[-1]["texto"] and "Ana llega a las cinco." in avisos[0]


def test_toda_frase_de_espera_va_marcada():
    """Una frase que termina en puntos suspensivos no es la respuesta: sin la marca, el tope de la llamada se apaga."""
    arbol = ast.parse(Path(turno.__file__).read_text(encoding="utf-8"))
    sin_marca, marcadas = [], 0
    for n in ast.walk(arbol):
        if not isinstance(n, ast.Dict):
            continue
        d = {k.value: v for k, v in zip(n.keys, n.values, strict=True) if isinstance(k, ast.Constant)}
        texto = ast.unparse(d["texto"]) if "texto" in d else ""
        if isinstance(d.get("t"), ast.Constant) and d["t"].value == "delta" and ("…" in texto or texto == "espera"):
            marcadas += "espera" in d
            if "espera" not in d:
                sin_marca.append(texto)
    assert not sin_marca and marcadas >= 11


@pytest.mark.parametrize("fin", [{"t": "error", "mensaje": "sin conexion"}, {"t": "fin", "texto": ""}])
def test_lo_prometido_siempre_llega(fin):
    async def falla():
        await asyncio.sleep(.2)
        yield fin
    salida, avisos = asyncio.run(_llamar(falla()))
    assert "por mensaje" in salida[-1]["texto"] and len(avisos) == 1 and "no lo pude conseguir" in avisos[0]


def test_cerrar_el_modelo_grande_no_congela_a_halo(tmp_path, monkeypatch):
    monkeypatch.setattr(local_moe, "base", lambda: tmp_path)
    codigo = "import signal,time\ndef f(*_):\n time.sleep(1); raise SystemExit\nsignal.signal(signal.SIGTERM,f); print(1,flush=True); time.sleep(60)"
    p = subprocess.Popen([sys.executable, "-c", codigo], stdout=subprocess.PIPE)
    p.stdout.readline()
    monkeypatch.setattr(local_moe, "_proc", p)

    async def nada():
        pass
    monkeypatch.setattr(local_moe, "_vaciar_ollama", nada)

    async def todo():
        pausas, t = [], time.monotonic()
        tarea = asyncio.create_task(preparar_llamada._preparar(SimpleNamespace(cfg={"voz": {}}, habla=None)))
        while p.poll() is None:
            await asyncio.sleep(.02)
            pausas.append(time.monotonic() - t)
            t = time.monotonic()
        tarea.cancel()
        return max(pausas)
    assert asyncio.run(todo()) < .5


def _asistente():
    a = asistente.Asistente.__new__(asistente.Asistente)
    activos = {"trabajo": {"tipo": "claude_code", "rol": "trabajo"}, "personal": {"tipo": "claude_code", "rol": "personal"},
               "gemini": {"tipo": "openai", "url": "https://x.test", "modelo": "g"}, "local": {"tipo": "ollama", "modelo": "q"}}

    class Cfg(dict):
        def proveedores_activos(self):
            return activos
    a.cfg = Cfg(modelo={"local_preferido": "local"}, proveedores=activos)
    a.cuota = SimpleNamespace(claude_primero=lambda _: True)
    a._activos_sin_pausa = lambda: activos
    a._aprendiendo, a._ultima, a._ultimo_origen = None, 0.0, ""
    return a


def test_el_fondo_nunca_usa_su_claude_personal():
    a = _asistente()
    for origen in ("fondo", "examen", "investigacion", "automatico"):
        for tipo in ("complejo", "google", "corto"):
            assert "personal" not in a._orden_base(tipo, origen), (origen, tipo)
    assert "personal" in a._orden_base("complejo", "telefono")


def test_una_tarea_de_fondo_no_te_saca_de_la_llamada():
    a = _asistente()
    preparar_llamada.LLAMADA.update(activa=False, colgada_en=0.0)

    async def corta(c):
        c.listo = True
        vistos.append(a._origen_de_esta())
        yield {"t": "fin", "texto": "x"}
    a._al_instante, vistos = corta, []

    async def todo():
        async for _ in a._responder("hola", origen="llamada"):
            pass

        async def fondo():
            async for _ in a._responder("¿que falta?", origen="investigacion"):
                pass
        ultima = a._ultima
        await asyncio.create_task(fondo())
        assert a._ultima == ultima and a._origen_de_esta() == "llamada"
    asyncio.run(todo())
    assert vistos == ["llamada", "investigacion"] and preparar_llamada.en_llamada(a)

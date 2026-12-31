import asyncio
import base64

import numpy as np
from test_cerebro import entorno  # noqa: F401

from cerebro import subtitulos as sb


def _voz(s, nivel=.1):
    t = np.arange(int(s * 16000)) / 16000
    return (np.sin(2 * np.pi * 180 * t) * nivel * (1 + .3 * np.sin(2 * np.pi * 4 * t)) * 32767).astype(np.int16).tobytes()


def _calla(s):
    return (np.random.default_rng(2).normal(0, 15, int(s * 16000))).astype(np.int16).tobytes()


async def _hablar(tmp, trozos, ingles=lambda n: True):
    visto, oidos = [], []

    async def oir(audio, seguro, seguido):
        oidos.append((len(audio) / 16000, seguro, seguido))
        si = ingles(len(oidos))
        return si, f"word {len(audio) // 1600}" if si else ""

    async def difundir(d):
        if d["t"] == "sub_texto":
            visto.append((d["texto"], d["final"]))
    s = sb.Subtitulos(tmp, oir, difundir)
    await s.poner(True)
    visto.clear()
    for t in trozos:
        for i in range(0, len(t), 3200):
            s.llego(t[i:i + 3200])
            await asyncio.sleep(.012)
    await asyncio.sleep(.2)
    return s, visto, oidos


def test_sale_mientras_habla_y_queda_al_callar(tmp_path):
    s, visto, oidos = asyncio.run(_hablar(tmp_path, [_calla(1), _voz(3), _calla(1.2)]))
    assert any(not f for _, f in visto) and visto[-1][1]  # primero a medias, al final la frase entera
    assert 2.9 < oidos[-1][0] < 5.2 and oidos[1][1]  # ya sabia que era ingles
    assert len(oidos) >= 3 and not s._frase


def test_en_silencio_no_trabaja_y_lo_que_no_es_ingles_se_ignora(tmp_path):
    _, visto, oidos = asyncio.run(_hablar(tmp_path, [_calla(4)]))
    assert not oidos and not visto
    _, visto, oidos = asyncio.run(_hablar(tmp_path, [_calla(1), _voz(5), _calla(1)], lambda n: False))
    assert not visto and len(oidos) <= 4  # cuando esta claro que no es ingles deja de preguntar hasta la pausa


def test_frase_larga_se_corta(tmp_path):
    _, visto, oidos = asyncio.run(_hablar(tmp_path, [_calla(1), _voz(14), _calla(1)]))
    assert max(o[0] for o in oidos) < sb.LARGA + 1.5 and sum(f for _, f in visto) >= 2


def test_cabe_en_la_pantalla_y_distingue_idiomas():
    t = sb.en_pantalla(["one two three four"] * 20, "the last words")
    assert len(t) <= sb.CABEN and t.endswith("the last words") and t.split()[0] in ("one", "two", "three", "four")
    assert sb.es_ingles("What are you doing here today?") and sb.es_ingles("I don't think that's going to work")
    for q in ("¿Dónde están mis llaves?", "busca Home Depot en Bird Road", "esto es la cocina", "", "que me llamen de Walgreens"):
        assert not sb.es_ingles(q), q


def test_por_voz_y_el_asistente_no_le_contesta_a_otro(entorno):
    cfg, est, c, whisper = entorno
    f = lambda t: asyncio.run(est._orden_camara(t))  # noqa: E731
    assert "escrito" in f("Halo, activa los subtítulos en inglés") and est.subtitulos.activa
    oido = []
    est.subtitulos.llego = lambda pcm: oido.append(len(pcm))
    est._sonido_de_lentes(base64.b64encode(b"\0" * 3200).decode())
    assert oido == [3200]

    async def ingles(pcm, **_):
        return "What time are you going to be there?"
    whisper.transcribir = ingles
    with c.websocket_connect(f"/ws?token={cfg['servidor']['token']}") as ws:
        ws.receive_text()
        for virtual in (True, False):
            ws.send_json({"t": "audio_inicio", "id": "v", "origen": "halo", "virtual": virtual})
            ws.send_bytes(b"\0\0" * 1600)
            ws.send_json({"t": "audio_fin", "id": "v"})
            while (d := ws.receive_json())["t"] != "fin":
                pass
            assert (d["texto"] == "") is virtual  # solo se calla con los lentes
    assert "Apagué" in f("quita los subtítulos") and not est.subtitulos.activa
    for q in ("busca una película con subtítulos", "¿qué son los subtítulos?"):
        est.emulador.celular["conectado"] = False
        assert f(q) is None, q


def test_carga_el_modelo_al_encender_no_con_la_primera_frase(tmp_path):
    veces = []

    async def nada(*a):
        return False, ""

    async def cargar():
        veces.append(1)

    async def todo():
        s = sb.Subtitulos(tmp_path, nada, nada, preparar=cargar)
        await s.poner(True)
        await asyncio.sleep(.02)
        assert len(veces) == 1
        otra = sb.Subtitulos(tmp_path, nada, nada, preparar=cargar)  # reinicio con los subtitulos encendidos
        otra.llego(_calla(.1))
        await asyncio.sleep(.02)
    asyncio.run(todo())
    assert len(veces) == 2


def test_la_voz_recien_pedida_no_se_suelta_mientras_carga(tmp_path):
    import time

    from cerebro.habla import ServicioLocal
    s = ServicioLocal(tmp_path)

    async def todo():
        await s.asegurar()
        await s._tarea
    asyncio.run(todo())  # sin voces disenadas no arranca nada, pero ya cuenta como usada
    assert time.monotonic() - s.usado < 5

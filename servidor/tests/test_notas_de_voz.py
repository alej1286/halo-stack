"""Las notas de voz de los grupos: WhatsApp no siempre crea el audio al darle play."""
import asyncio
import base64

import pytest
from test_cerebro import _ogg_de_prueba

from cerebro.config import Config
from cerebro.whatsapp import JS_AUDIO, JS_NO_LEIDOS, ErrorWhatsApp, WhatsApp, audio_a_pcm

FILA = '<div role="row"><div data-id="ID" data-pre-plain-text="[9:12, 12/16/2026] Luis: ">%s</div>%s</div>'
VOZ = '<button aria-label="Play voice message" id="b">p</button>'
CASOS = {
    # la app creo el audio al dibujar la fila (lo bajo sola): el play no crea nada nuevo
    "bajado antes": (FILA % (VOZ, ""), "const a=new Audio(crear('audio/ogg')); b.onclick=()=>a.play().catch(()=>{});"),
    "sin decir que es audio": (FILA % (VOZ, ""), "b.onclick=()=>new Audio(crear('')).play().catch(()=>{});"),
    "se crea al dar play": (FILA % (VOZ, ""), "b.onclick=()=>new Audio(crear('audio/ogg')).play().catch(()=>{});"),
    "sin etiqueta de audio": (FILA % (VOZ, ""), "b.onclick=async()=>{const c=new AudioContext(), s=c.createBufferSource();"
                                      "s.buffer=await c.decodeAudioData(OGG.slice().buffer); s.connect(c.destination); s.start()};"),
    "boton en otra parte de la fila": (FILA % ("", VOZ), "const a=new Audio(crear('audio/ogg')); b.onclick=()=>a.play().catch(()=>{});"),
    "hay que bajarla": (FILA % ('<button aria-label="Download voice message" id="d">d</button>', ""),
                        "d.onclick=()=>setTimeout(()=>{d.outerHTML=`" + VOZ + "`; const a=new Audio(crear('audio/ogg'));"
                        "document.getElementById('b').onclick=()=>a.play().catch(()=>{})},300);"),
}


async def _con_pagina(tmp_path, cuerpo, script, hacer):
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        nav = await pw.chromium.launch(channel="chrome", headless=True)
        ctx = await nav.new_context()
        await ctx.add_init_script(JS_AUDIO)
        p = await ctx.new_page()

        async def servir(route):
            await route.fulfill(content_type="text/html; charset=utf-8", body=(
                f"<body><div id=main><header><span title=G>G</span></header>{cuerpo}</div><script>const OGG=Uint8Array.from("
                f"atob('{base64.b64encode(_ogg_de_prueba()).decode()}'),c=>c.charCodeAt(0));"
                f"const crear=t=>URL.createObjectURL(new Blob([OGG],{{type:t}}));{script}</script>"))
        await ctx.route("https://web.whatsapp.com/**", servir)
        await p.goto("https://web.whatsapp.com/")
        try:
            return await hacer(WhatsApp(Config(tmp_path / "config.toml")), p)
        finally:
            await nav.close()


@pytest.mark.parametrize("caso", CASOS)
def test_se_oye_como_sea_que_la_pagina_la_guarde(tmp_path, caso):
    async def hacer(wa, p):
        async def transcribir(pcm):
            assert 30000 < len(pcm) < 34000
            return "hola"
        return await transcribir(await wa._escuchar(p, "ID"))
    assert asyncio.run(_con_pagina(tmp_path, *CASOS[caso], hacer)) == "hola"


def test_si_no_llega_dice_por_que_sin_datos_personales(tmp_path):
    async def hacer(wa, p):
        with pytest.raises(ErrorWhatsApp) as e:
            await wa._escuchar(p, "ID")
        return str(e.value)
    porque = asyncio.run(_con_pagina(tmp_path, FILA % (VOZ, ""), "crear('image/jpeg')", hacer))
    assert "no llego a descargarse" in porque and '"sono":0' in porque and '"image/jpeg":1' in porque and "Luis" not in porque


def test_un_video_no_es_una_nota_de_voz(tmp_path):
    cuerpo = (FILA % ('<button aria-label="Play video">p</button><span data-icon="media-play"></span>', "")
              + FILA % (VOZ, "") + FILA % ('<button aria-label="Play">p</button><div role="slider"></div>', ""))

    async def hacer(_, p):
        return [m["tipo"] for m in (await p.evaluate(JS_NO_LEIDOS, 10))["mensajes"]]
    assert asyncio.run(_con_pagina(tmp_path, cuerpo, "", hacer)) == ["nota de voz", "nota de voz"]


def test_audio_de_prueba_dura_un_segundo():
    assert 30000 < len(audio_a_pcm(_ogg_de_prueba())) < 34000

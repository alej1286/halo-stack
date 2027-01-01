"""Notas de voz en grupos grandes: WhatsApp quita y vuelve a dibujar las filas, y nunca se oye la de otro."""
import asyncio
import base64
import time

import pytest
from test_cerebro import _ogg_de_prueba
from test_notas_de_voz import FILA, VOZ, _con_pagina

from cerebro import whatsapp as W
from cerebro.config import Config
from cerebro.whatsapp import ErrorWhatsApp

SUENA = "new Audio(crear('audio/ogg')).play().catch(()=>{})"

# lista que solo dibuja las filas a la vista (40 de 100 px; la pedida es la 20) y las rehace al desplazar
LISTA = ("<div id=caja style='height:600px;overflow-y:auto'><div style='height:4000px;position:relative' id=alto></div></div>",
         """let antes='';
const pintar=()=>{const a=Math.floor(caja.scrollTop/100), k=a+'';if(k===antes)return;antes=k;
 alto.innerHTML=Array.from({length:8},(_,j)=>a+j).filter(n=>n<40).map(n=>
  `<div role=row style="position:absolute;top:${n*100}px;height:100px"><div data-id="${n==20?'ID':'x'+n}">`+
  (n==20?'<button aria-label="Play voice message" id=b>p</button>':'texto')+'</div></div>').join('');
 const b=document.getElementById('b'); if(b) b.onclick=()=>SUENA;};
caja.onscroll=pintar; caja.scrollTop=POS; pintar();""".replace("SUENA", SUENA))


def _oir(tmp_path, cuerpo, script, ident="ID", firma=("", "")):
    async def hacer(wa, p):
        async def transcribir(_):
            return "hola"
        await p.wait_for_timeout(200)
        return await transcribir(await asyncio.wait_for(wa._escuchar(p, ident, firma), 40))
    return asyncio.run(_con_pagina(tmp_path, cuerpo, script, hacer))


def _falla(tmp_path, cuerpo, script, **k) -> str:
    with pytest.raises(ErrorWhatsApp) as e:
        _oir(tmp_path, cuerpo, script, **k)
    assert "Luis" not in str(e.value)
    return str(e.value)


@pytest.mark.parametrize("posicion", [0, 3400])
def test_vuelve_a_la_fila_que_salio_de_la_pagina(tmp_path, posicion):
    assert _oir(tmp_path, LISTA[0], LISTA[1].replace("POS", str(posicion))) == "hola"


# como el WhatsApp de verdad en un grupo con muchos mensajes: todas las filas estan, pero solo las cercanas tienen algo dentro
VACIAS = LISTA[1].replace(LISTA[1][LISTA[1].index("const pintar"):LISTA[1].index("caja.onscroll")], """
alto.innerHTML=Array.from({length:40},(_,n)=>`<div role=row style="position:absolute;top:${n*100}px;height:100px"><div data-id="${n==20?'ID':'x'+n}"></div></div>`).join('');
const pintar=()=>setTimeout(()=>document.querySelectorAll('[data-id]').forEach((e,n)=>{const cerca=Math.abs(n*100-caja.scrollTop-250)<500;
 if(cerca&&!e.innerHTML){e.innerHTML=n==20?'<button aria-label="Play voice message" id=b>p</button>':'texto'; if(n==20) b.onclick=()=>SUENA;}
 if(!cerca) e.innerHTML='';}),300);
""".replace("SUENA", SUENA))


@pytest.mark.parametrize("posicion", [0, 3400])
def test_una_fila_vacia_por_dentro_se_trae_a_la_vista(tmp_path, posicion):
    assert _oir(tmp_path, LISTA[0], VACIAS.replace("POS", str(posicion))) == "hola"


def test_espera_el_play_aunque_la_fila_ya_tenga_otro_icono(tmp_path):
    tarde = f"""const v=b.outerHTML, c=b.parentElement; b.outerHTML='<span data-icon=reenviar id=b></span>';
        setTimeout(()=>{{b.outerHTML=v; b.onclick=()=>{SUENA}}}, 1500);"""
    assert _oir(tmp_path, FILA % (VOZ, ""), tarde) == "hola"


def test_si_la_fila_se_va_mientras_se_espera_no_se_alarga(tmp_path):
    """Cada consulta esperaba un segundo a que volviera: 19 s en vez de 4, y la nota se quedaba sin segundo intento."""
    async def hacer(wa, p):
        t = time.monotonic()
        await wa._a_la_vista(p, "ID")
        return time.monotonic() - t
    se_va = "b.remove(); setTimeout(()=>document.querySelector('#main [data-id]').remove(), 300);"
    assert asyncio.run(_con_pagina(tmp_path, FILA % (VOZ, ""), se_va, hacer)) < 6


def test_si_la_fila_no_aparece_lo_dice_con_tope_de_tiempo(tmp_path, monkeypatch):
    monkeypatch.setattr(W.WhatsApp, "TOPE_BUSCAR", 2, raising=False)
    porque = _falla(tmp_path, LISTA[0], LISTA[1].replace("POS", "0"), ident="NO-ESTA")
    assert "fila fuera de la pagina" in porque and '"con_ese_id":0' in porque


def test_si_el_clic_agota_el_tiempo_pero_suena_se_usa(tmp_path):
    lento = f"b.onclick=()=>{{{SUENA}; const t=Date.now(); while(Date.now()-t<4500){{}}}};"
    assert _oir(tmp_path, FILA % (VOZ, ""), lento) == "hola"


def test_boton_tapado_se_le_da_a_ese_boton(tmp_path):
    capa = "<div style='position:fixed;inset:0'></div>"
    assert _oir(tmp_path, FILA % (VOZ, "") + capa, f"b.onclick=()=>{SUENA};") == "hola"


OTRA = ('<div role=row><div data-id="OTRO" data-pre-plain-text="[9:13, 12/16/2026] Ana: ">'
        '<button aria-label="Play voice message" id=o>p</button></div></div>')


def test_no_toma_el_audio_de_la_nota_que_tapa(tmp_path):
    """El boton de otra nota queda encima del pedido: forzar el clic por posicion la oia como si fuera esta."""
    encima = "<div style='position:relative'>" + FILA % (VOZ, "") + "</div>"
    script = f"""document.body.insertAdjacentHTML('beforeend',`{OTRA}`);
        o.style.cssText='position:fixed;left:0;top:0;width:100vw;height:100vh'; o.onclick=()=>{SUENA};"""
    assert "boton tapado" in _falla(tmp_path, encima, script)


def test_no_toma_un_audio_que_la_pagina_bajo_por_su_cuenta(tmp_path):
    """El clic no entra y justo llega la descarga de otra nota: no es la pedida."""
    capa = "<div style='position:fixed;inset:0'></div>"
    script = "b.addEventListener('click',e=>e.stopImmediatePropagation()); setTimeout(()=>crear('audio/ogg'),4500);"
    porque = _falla(tmp_path, FILA % (VOZ, "") + capa, script)
    assert "boton tapado" in porque


def test_dos_audios_distintos_que_suenan_no_se_adivina(tmp_path):
    script = ("b.onclick=()=>{" + SUENA + "; new Audio(URL.createObjectURL(new Blob([OGG, 'x'],{type:'audio/ogg'}))).play().catch(()=>{})};")
    assert "varios audios" in _falla(tmp_path, FILA % (VOZ, ""), script)


def test_un_gif_que_arranca_solo_no_es_la_nota(tmp_path):
    gif = "const v=document.createElement('video'); v.src=crear('video/mp4'); v.play().catch(()=>{});"
    assert "sin audio" in _falla(tmp_path, FILA % (VOZ, ""), f"b.onclick=()=>{{{gif}}};")
    assert _oir(tmp_path, FILA % (VOZ, ""), f"b.onclick=()=>{{{gif} {SUENA}}};") == "hola"


def test_si_el_clic_nunca_llego_lo_que_suene_no_es_la_nota(tmp_path):
    assert "el clic no entro" in _falla(tmp_path, FILA % (VOZ, ""), f"b.disabled=true; setTimeout(()=>{SUENA}, 2000);")


def test_la_nota_anterior_se_calla_antes_de_la_siguiente(tmp_path):
    """Si no se calla, al terminar salta sola a la que sigue y se tomaria como la pedida."""
    script = ("window.vieja=new Audio(crear('audio/ogg')); vieja.loop=true; s.onclick=()=>vieja.play();"
              "b.onclick=()=>{window.seguia=!vieja.paused;" + SUENA + "};")

    async def hacer(wa, p):
        async def transcribir(_):
            return "hola"
        await p.click("#s")  # sin un clic, Chrome no deja sonar nada
        assert await p.evaluate("vieja.paused") is False
        await transcribir(await wa._escuchar(p, "ID"))
        return await p.evaluate("window.seguia")
    assert asyncio.run(_con_pagina(tmp_path, FILA % (VOZ, "") + "<button id=s>s</button>", script, hacer)) is False


def test_un_contenedor_con_varias_filas_no_presta_su_boton(tmp_path):
    cuerpo = f'<div data-id="ID">{OTRA}<div role=row>texto</div></div>'
    assert "sin boton de play" in _falla(tmp_path, cuerpo, f"o.onclick=()=>{SUENA};")


def test_sin_id_solo_si_hora_y_autor_la_distinguen(tmp_path):
    firma = ("9:12, 12/16/2026", "Luis")
    una = '<div role=row><div data-pre-plain-text="[9:12, 12/16/2026] Luis: ">' + VOZ + "</div></div>"
    script = f"b.onclick=()=>{SUENA};"
    assert _oir(tmp_path, OTRA + una, script, ident="", firma=firma) == "hola"
    assert "fila fuera de la pagina" in _falla(tmp_path, una + una.replace('id="b"', ""), script, ident="", firma=firma)


def test_el_registro_no_lleva_ids():
    assert W._sin_ids("locator(\"#main [data-id='false_1_15550000000@c.us']\")") == "locator(\"#main [data-id=...]\")"


def test_una_nota_no_reintenta_pasado_su_tope(tmp_path, monkeypatch):
    wa = W.WhatsApp(Config(tmp_path / "config.toml"))
    veces = []

    class Pagina:
        async def wait_for_timeout(self, _):
            pass

    async def vinculado():
        return Pagina()

    async def escuchar(*_):
        veces.append(1)
        await asyncio.sleep(.2)
        raise ErrorWhatsApp("no")
    wa._vinculado, wa._escuchar, wa._abierto = vinculado, escuchar, "G"
    monkeypatch.setattr(W.WhatsApp, "TOPE_NOTA", .1, raising=False)
    asyncio.run(wa._oir_notas("G", [{"tipo": "nota de voz", "id": "a", "i": 0, "texto": ""}], None, 20))
    assert veces == [1]



BAJADA_LENTA = "b.onclick=()=>setTimeout(()=>{%s}, %d);"
DECODIFICA = "window.c=new AudioContext(); c.decodeAudioData(OGG.slice().buffer).then(x=>{window.buf=x});"
REPRODUCE = "const s=c.createBufferSource(); s.buffer=buf; s.start();"


@pytest.mark.parametrize("ajeno", ["crear('audio/ogg')", "new AudioContext().decodeAudioData(OGG.slice().buffer)"])
def test_el_clic_entra_pero_lo_que_llega_sin_sonar_no_es_la_nota(tmp_path, ajeno):
    """Su descarga tarda y mientras la pagina baja por su cuenta la nota de otro."""
    assert "sin audio" in _falla(tmp_path, FILA % (VOZ, ""), f"b.onclick=()=>setTimeout(()=>{ajeno}, 300);")


@pytest.mark.parametrize("forma", ["c.decodeAudioData(OGG.slice().buffer).then(x=>{const buf=x;%s})",
                                   "c.decodeAudioData(OGG.slice().buffer, buf=>{%s})"])
def test_lo_decodificado_vale_si_se_reproduce(tmp_path, forma):
    script = "const c=new AudioContext(); b.onclick=()=>" + forma % REPRODUCE + ";"
    assert _oir(tmp_path, FILA % (VOZ, ""), script) == "hola"


def test_si_suena_la_nota_atrasada_de_otra_fila_no_se_toma(tmp_path):
    script = f"b.onclick=()=>setTimeout(()=>{{{SUENA}; o.setAttribute('aria-label','Pause voice message')}}, 300);"
    assert "otra fila" in _falla(tmp_path, FILA % (VOZ, "") + OTRA, script)


def _oir_una(tmp_path, monkeypatch, escuchar, tope, transcribir=None, abrir=None, abierto="G", corridos=None):
    corridos = [] if corridos is None else corridos
    wa = W.WhatsApp(Config(tmp_path / "config.toml"))

    class Pagina:
        async def wait_for_timeout(self, _):
            pass

        async def evaluate(self, js, *_):
            corridos.append(js)

    async def vinculado():
        return Pagina()
    wa._vinculado, wa._escuchar, wa._abierto = vinculado, escuchar, abierto
    if abrir:
        wa._abrir_chat = abrir
    monkeypatch.setattr(W.WhatsApp, "TOPE_NOTA", tope)
    nota = {"tipo": "nota de voz", "id": "a", "texto": ""}

    async def todo():
        await asyncio.wait_for(wa._oir_notas("G", [nota], transcribir or (lambda _: None), 20), 10)
        return wa
    asyncio.run(todo())
    return nota


def test_un_intento_que_se_cuelga_se_corta_en_el_tope(tmp_path, monkeypatch, caplog):
    async def colgado(*_):
        await asyncio.sleep(60)
    _oir_una(tmp_path, monkeypatch, colgado, .2)
    assert "paso su tope de tiempo" in caplog.text


def test_se_transcribe_sin_tener_whatsapp_ocupado(tmp_path, monkeypatch):
    ocupado = []

    async def escuchar(*_):
        return b"pcm"

    async def transcribir(_):
        ocupado.append(wa_lock[0].locked())
        return " hola "
    wa_lock = []
    real = W.WhatsApp.__init__

    def iniciar(self, cfg):
        real(self, cfg)
        wa_lock.append(self._lock)
    monkeypatch.setattr(W.WhatsApp, "__init__", iniciar)
    assert _oir_una(tmp_path, monkeypatch, escuchar, 5, transcribir)["texto"] == "hola" and ocupado == [False]


def test_el_nombre_del_chat_no_sale_en_el_registro(tmp_path, monkeypatch, caplog):
    async def abrir(*_):
        raise ErrorWhatsApp("no encontre el chat 'Grupo Secreto' en WhatsApp")
    _oir_una(tmp_path, monkeypatch, None, 5, abrir=abrir, abierto="")
    assert "volver a abrir el chat" in caplog.text and "Secreto" not in caplog.text


def test_al_cortar_por_tiempo_la_nota_se_calla(tmp_path, monkeypatch):
    async def colgado(*_):
        await asyncio.sleep(60)
    corridos = []
    _oir_una(tmp_path, monkeypatch, colgado, .2, corridos=corridos)
    assert W.JS_CALLAR in corridos


def test_callar_tambien_para_lo_que_suena_sin_etiqueta_de_audio(tmp_path):
    script = ("const c=new AudioContext(); b.onclick=async()=>{const s=c.createBufferSource(); "
              "s.buffer=await c.decodeAudioData(OGG.slice().buffer); s.loop=true; window.parado=false; "
              "const para=s.stop.bind(s); s.stop=()=>{parado=true; para()}; s.start()};")

    async def hacer(wa, p):
        await wa._escuchar(p, "ID")
        return await p.evaluate("window.parado")
    assert asyncio.run(_con_pagina(tmp_path, FILA % (VOZ, ""), script, hacer)) is True

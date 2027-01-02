"""Al arrancar: calentar los modelos y programar lo que Halo hace solo, sin estorbar."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import sqlite3
import time
from functools import partial

from fastapi import FastAPI

from . import catalogo, cuentas, documentos, entrenar_voz, local_moe, mantenimiento, proveedores, recursos, version_app
from .guardian import Guardian
from .rutas.comun import sesiones_de

log = logging.getLogger("cerebro")


async def _vigilar_trabas():
    """Si algo traba el cerebro (trabajo pesado sin hilo aparte), la app deja de recibir el latido y se reconecta.
    Se anota cuando pasa, para encontrarlo."""
    import time as _t
    inicio = _t.monotonic()
    while True:
        antes = _t.monotonic()
        await asyncio.sleep(1)
        retraso = _t.monotonic() - antes - 1
        if retraso > 2:
            # en los primeros 2 minutos se cargan la voz, Whisper y los modelos: es esperable (se anota sin alarma)
            arrancando = _t.monotonic() - inicio < 120
            (log.info if arrancando else log.warning)(
                "[cerebro] se trabo %.1f s%s (nada respondia mientras tanto)", retraso,
                " al arrancar" if arrancando else "")


def _limpiar_huerfanos() -> int:
    """Procesos auxiliares de Python (lectura de documentos en otro proceso) cuyo cerebro ya no existe: con cada
    reinicio quedaban vivos ocupando 1-2 GB cada uno. Solo los de este mismo Python y con el padre muerto."""
    import sys

    import psutil
    # en Windows un entorno virtual lanza el Python base: los procesos aparte corren con ese, no con el del entorno
    mios = {os.path.normcase(os.path.dirname(x)) for x in
            (sys.executable, getattr(sys, "_base_executable", ""), sys.base_prefix + os.sep + "python.exe") if x}
    n = 0
    for pr in psutil.process_iter(["name", "cmdline", "exe"]):
        with contextlib.suppress(Exception):
            cmd = " ".join(pr.info["cmdline"] or [])
            if "python" in (pr.info["name"] or "").lower() and re.search(
                    r"(entrenar_whisper|comparar_qwen|comparar_whisper|comparar_voz)\.py|cerebro\.(comparar_\w+)", cmd):
                pr.kill()  # entrenamiento o prueba de voz de un cerebro anterior: nadie va a usar su resultado
                n += 1
                continue
            m = re.search(r"spawn_main\(parent_pid=(\d+)", cmd)
            if not m or "python" not in (pr.info["name"] or "").lower():
                continue
            if os.path.normcase(os.path.dirname(pr.info["exe"] or "")) not in mios:
                continue  # de otro programa: no se toca
            if not psutil.pid_exists(int(m.group(1))):
                pr.kill()
                n += 1
    return n


async def _whatsapp_arrancar(estado):
    await asyncio.sleep(30)
    # si el navegador anterior todavia no termino de cerrarse (tras actualizar), su perfil sigue
    # ocupado: se reintenta unas veces antes de rendirse
    for intento in range(4):
        try:
            await estado.whatsapp.iniciar()
            if estado.discord.configurado:
                await estado.discord.iniciar()
            return
        except Exception as e:
            estado.whatsapp.ultimo_error = str(e)
            log.warning("[whatsapp] no arranco (intento %d): %s", intento + 1, e)
            await asyncio.sleep(30 * (intento + 1))


async def calentar(estado):
    cfg = estado.cfg
    try:
        voz = asyncio.create_task(estado.habla.precargar())  # proceso aparte: arranca en paralelo
        await estado.emb.precargar()
        await estado.mem.preparar()
        _, p = estado.asistente.proveedor(None)
        await proveedores.precalentar(p)
        for q in cfg.proveedores_activos().values():
            if q["tipo"] == "claude_code":  # Claude Pro ya arrancado y esperando
                await proveedores.precalentar(q)
        # el oido (Whisper) se carga al arrancar solo con "dejar todo cargado"; si no, la primera vez que
        # hablas (acuerdo del 24/12: por defecto se carga al hablar). Ademas cargarlo al arrancar trababa
        # el cerebro varios segundos
        from . import preparar_llamada as _pl_arranque
        if _pl_arranque.todo_cargado(cfg):
            await estado.whisper.precargar()
        await voz
        estado.asistente.despertar()  # enlazar al grafo lo que este pendiente
        print("[cerebro] listo")
    except Exception as e:
        print(f"[cerebro] aviso al calentar: {e!r}")


def corregir_casa(estado, cambios: list[dict]) -> dict:
    """Partes de la casa que quedaron con el nombre de otra: [{"desde", "hasta" (hora de reloj), "de", "a", "cosas": [...]}]. Mueve las
    vistas, lo que se aprendio y donde se vio cada cosa. Se revisa todo antes de tocar nada, y antes de cambiar se hace una copia."""
    from .casa import es_parte, limpio, plano
    casa, apr, obj, limpios = estado.casa, estado.aprender, estado.objetos, []
    for c in cambios:
        c = {"desde": float(c["desde"]), "hasta": float(c["hasta"]), "de": str(c["de"]), "a": str(c["a"]), "cosas": [str(x) for x in c.get("cosas") or []]}
        if not casa.parte(c["de"]) or not es_parte(c["a"]) or c["desde"] >= c["hasta"] or plano(limpio(c["de"])) == plano(limpio(c["a"])):
            raise ValueError(f"no se puede mover de \"{c['de']}\" a \"{c['a']}\": parte que no existe, la misma parte u horas al reves")
        limpios.append(c)
    rep = {"vistas": 0, "aprendidas": 0, "cosas": 0, "dudosas": [], "faltan": [], "copia": str(estado.revision.copia())}
    for c in limpios:
        m = casa.mover(**c)
        rep["vistas"] += m["vistas"]
        rep["dudosas"] += m["dudosas"]
        rep["faltan"] += m["faltan"]
        rato = (c["desde"], c["hasta"])
        with apr._candado:  # ultima: lo que ya conocia y volvio a ver en ese rato tambien cambio de parte
            rep["aprendidas"] += apr._base().execute(
                "update grupos set zona=? where zona=? and (primera>=? and primera<? or ultima>=? and ultima<?)", (m["a"], m["de"], *rato, *rato)).rowcount
            apr._base().commit()
        de, a = f"en {casa.nombre(m['de'])}", f"en {casa.nombre(m['a'])}"
        with obj._candado:
            rep["cosas"] += obj._base().execute("update vistos set cuarto=? where cuarto=? and ultima>=? and ultima<?", (a, de, *rato)).rowcount
            obj._base().commit()
    return rep


async def _correcciones(estado):
    """Correcciones que el usuario pidio (archivo correcciones.json en la carpeta de Halo, solo en la PC):
    [{"recuerdo": id, "texto": "..."}]. Se aplican como dichas por el y el archivo queda como aplicado.
    Despues se revisa quien es quien en el grafo."""
    cfg = estado.cfg
    ruta = cfg.carpeta / "correcciones.json"
    if ruta.exists():
        try:
            for c in json.loads(ruta.read_text(encoding="utf-8")):
                ok = await estado.mem.editar(int(c["recuerdo"]), str(c["texto"]), origen="usuario",
                                             motivo="corregido por el usuario")
                log.info("[memoria] correccion del recuerdo %s: %s", c["recuerdo"], "hecha" if ok else "no")
            ruta.rename(ruta.with_name(f"correcciones-aplicadas-{int(time.time())}.json"))
        except Exception as e:
            log.warning("[memoria] no pude aplicar correcciones.json: %s", e)
    ruta = cfg.carpeta / "casa-correcciones.json"
    if ruta.exists():
        try:
            rep = await asyncio.to_thread(corregir_casa, estado, json.loads(ruta.read_text(encoding="utf-8-sig")))
            log.info("[casa] correcciones: %d vistas, %d aprendidas y %d cosas a su parte; sin mover por duda: %s; no estaban: %s", rep["vistas"],
                     rep["aprendidas"], rep["cosas"], ", ".join(rep["dudosas"]) or "-", ", ".join(rep["faltan"]) or "-")
            ruta.rename(ruta.with_name(f"casa-correcciones-aplicadas-{int(time.time())}.json"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error) as e:
            log.warning("[casa] no pude aplicar casa-correcciones.json: %s", e)
    try:
        n = await asyncio.to_thread(estado.mem.limpiar_etiquetas)
        rep = await asyncio.to_thread(estado.mem.grafo.reparar_identidades)
        log.info("[grafo] quien es quien revisado: %s (etiquetas quitadas: %d)", rep, n)
        estado.asistente.despertar()  # lo que quedo por enlazar, se enlaza con quien es quien
    except Exception as e:
        log.warning("[grafo] no pude revisar quien es quien: %s", e)


async def _vigilar_sesiones(estado):
    """Cada 5 min: si el acceso de WhatsApp o Discord caduco (piden QR otra vez), las apps lo sepan al
    instante (numerito en Ajustes) y suene UNA notificacion; al volver a vincular, se quita sola."""
    await asyncio.sleep(120)
    antes: dict = {}
    while True:
        try:
            ahora = await sesiones_de(estado)
            if ahora != antes:
                await estado.avisar("sesiones")  # la app vuelve a leer /sesiones
            # la notificacion la manda proactivo.revisar_sesiones (confirmada en dos revisiones): aqui
            # solo se avisa a las apps para el numerito, sin repetir la notificacion
            antes = ahora
        except Exception as e:  # noqa: BLE001
            log.info("[sesiones] no pude revisar: %s", e)
        await asyncio.sleep(300)


async def _avisos_costo_cero(estado):
    """Cuando un modelo deja de usarse por «Solo costo cero», se te dice por que."""
    from . import costo_cero
    n = 0
    while True:
        await asyncio.sleep(30)
        for texto in costo_cero.avisos():
            n += 1
            try:  # cada uno con su clave: un segundo cobro el mismo dia tambien se dice
                await estado.proactivo.avisar(texto, "💵 Solo costo cero", sin_filtro=True, clave=f"costo cero {time.time()} {n}")
            except Exception as e:  # noqa: BLE001
                log.warning("[costo cero] no pude avisar: %s", str(e)[:120])
                costo_cero.repetir_aviso(texto)


async def _revisar_modelos(estado):
    """Cada 6 h: que modelos de la nube funcionan; los que no, en pausa hasta la proxima (ver
    salud_modelos). Los que fallaron antes del reinicio siguen en pausa."""
    cfg = estado.cfg
    from . import salud_modelos
    with contextlib.suppress(Exception):
        salud_modelos.aplicar_al_arrancar(cfg.carpeta)
    await asyncio.sleep(300)
    completa = 0.0
    d: dict = {}
    while True:
        with contextlib.suppress(Exception):
            if time.time() - completa >= salud_modelos.CADA or not d:
                d = await salud_modelos.revisar(cfg, estado.proactivo.avisar)
                completa = time.time()
            elif salud_modelos.pasajeros(d):
                # los que estaban ocupados o no contestaron: se vuelven a probar a la media hora y, si
                # funcionan, vuelven ya (sin esperar 6 h)
                d = await salud_modelos.revisar(cfg, estado.proactivo.avisar,
                                                solo=salud_modelos.pasajeros(d))
        await asyncio.sleep(salud_modelos.proxima(d) if d else 1800)


async def _calentar_vision(estado):
    """La primera vez que se usa la tarjeta para reconocer objetos, Windows carga ~1.5 GB de librerias y todo lo demas se queda
    parado (11 s medidos): justo cuando encendias los lentes y abrias la pagina. Se hace al arrancar."""
    cfg = estado.cfg
    await asyncio.sleep(20)
    for f in estado.videos.pendientes():
        estado.videos.agregar(f)  # se reinicio a medias
    modelo = cfg.carpeta / "vision" / "dinov2-small.onnx"
    if not estado.objetos.activa or not modelo.is_file():
        return

    def hacer():
        from .aprender import Huellas
        h = Huellas(modelo.parent)
        h.gpu = True
        h._cargar()
        h.soltar()
    with contextlib.suppress(Exception):
        await asyncio.to_thread(hacer)


async def _entrenar_ojos(estado):
    """Una vez al dia, de madrugada o cuando la PC este libre: sin llamadas, con RAM y sin que le estes hablando."""
    while True:
        await asyncio.sleep(1200)
        try:
            if estado.revision.toca() and not estado.emulador.celular.get("conectado") and estado.asistente._hay_ram_para_fondo():
                await asyncio.to_thread(estado.revision.revisar)
        except Exception as e:  # noqa: BLE001
            log.warning("[revision] %s", str(e)[:200])
        with contextlib.suppress(Exception):
            if estado.asistente._hay_ram_para_fondo():
                await estado.aprender.ponerse_al_dia()
        with contextlib.suppress(Exception):
            a = estado.asistente
            if a._hay_ram_para_fondo() and time.monotonic() - a._ultima > 300 \
                    and await asyncio.to_thread(estado.aprender.toca_entrenar):
                await estado.entrenar_ojos()


async def _armonia_nocturna(estado):
    """Cada dia a las 5:30 (despues del mantenimiento y los examenes): el chequeo general de todo lo
    acordado. Solo avisa si algo no cumple."""
    cfg = estado.cfg
    from . import armonia
    from . import fichas as _fx
    while True:
        await asyncio.sleep(_fx.hasta_la_madrugada(hora=5) + 1800)
        with contextlib.suppress(Exception):
            anoche = None
            with contextlib.suppress(Exception):  # revisar() escribe encima
                anoche = json.loads((cfg.carpeta / "armonia.json").read_text(encoding="utf-8"))
            r = await armonia.revisar(estado, partial(sesiones_de, estado))
            # y la rapidez real de cada tipo de pregunta (sin guardar nada), contra la noche anterior
            anterior = None
            with contextlib.suppress(Exception):
                anterior = json.loads((cfg.carpeta / "rapidez_medida.json").read_text(encoding="utf-8"))
            with contextlib.suppress(Exception):
                nueva = await armonia.medir_rapidez(estado, fondo=True)
                r["checks"] += armonia.comparar_rapidez(nueva, anterior)
                r["ok"] = not [c for c in r["checks"] if not c["ok"] and c["grave"]]
                r["total"] = len(r["checks"])
                (cfg.carpeta / "armonia.json").write_text(json.dumps(r, ensure_ascii=False, indent=1),
                                                          encoding="utf-8")
            if (a := armonia.aviso(r, anoche)) is not None:
                # juzgado: el filtro lo tomaba por "datos tecnicos" y lo callaba (30/12 y 01/01)
                await estado.proactivo.avisar(a[1], a[0], juzgado=True)


async def _precalentar_recursos(estado):
    """Deja listo el proceso que mide la PC (y su memoria de video): la primera vez que abres "Uso de la PC"
    tardaba 15 s; despues del arranque (sin estorbarlo) se mide una vez detras."""
    cfg = estado.cfg
    await asyncio.sleep(240)
    with contextlib.suppress(Exception):
        from . import recursos
        estado._recursos = await asyncio.get_running_loop().run_in_executor(
            recursos.proceso(), recursos.medir, str(cfg.carpeta))


async def _revisar_cuentas(estado):
    cfg = estado.cfg
    await asyncio.sleep(30)  # despues del arranque, sin estorbar
    while True:
        try:
            if await cuentas.identificar_todos(cfg):
                await estado.avisar("config", **cfg.publico())
        except Exception as e:
            log.warning("[cuentas] no pude revisar las cuentas: %s", e)
        await asyncio.sleep(12 * 3600)


async def _revisar_catalogo(estado):
    cfg = estado.cfg
    await asyncio.sleep(90)  # despues del arranque, sin estorbar
    while True:
        try:
            r = await catalogo.actualizar(cfg)
            if r:
                log.info("[catalogo] modelos revisados: %s", {k: v.get("modelo") or v.get("error")
                                                             for k, v in r.items()})
                await estado.avisar("config", **cfg.publico())
        except Exception as e:
            log.warning("[catalogo] no pude revisar los modelos: %s", e)
        # si alguno estaba ocupado (Google en horas pico) se vuelve a mirar en una hora
        await asyncio.sleep(3600 if catalogo.hay_ocupados else catalogo.CADA)


async def _revision_casos(estado):
    cfg = estado.cfg
    from . import consultas as _cons
    await asyncio.sleep(600)
    while True:
        try:
            if _cons.toca(cfg, time.time()):
                await estado.avisar("consulta_auto")  # el celular conectado la hace detras de la pantalla
        except Exception as e:
            log.info("[consultas] no pude pedir la revision: %s", e)
        await asyncio.sleep(1800)


async def _keep_semanal(estado):
    """Tus notas de Keep: una vez por semana se revisan las nuevas o cambiadas (si hay sesion)."""
    await asyncio.sleep(1800)
    while True:
        with contextlib.suppress(Exception):
            if time.time() - float(estado.mem.meta("keep_ultimo") or 0) > 7 * 86400 and \
                    estado.boveda is not None and await estado.navegador.google_conectado():
                estado.mem.meta("keep_ultimo", str(time.time()))
                estado._importar_keep()
        await asyncio.sleep(6 * 3600)


async def _proteger_viejos(estado):
    cfg = estado.cfg
    await asyncio.sleep(60)
    if estado.boveda is not None:
        with contextlib.suppress(Exception):
            from . import importar_keep
            await asyncio.to_thread(importar_keep.corregir_titulos, estado)
            if r := await asyncio.to_thread(importar_keep.numeros_reconocidos, estado):
                log.info("[keep] reconocido y guardado en la boveda: %s", ", ".join(r))
    with contextlib.suppress(Exception):
        n = await estado.mem.restaurar_lo_del_usuario()
        if n:
            log.info("[memoria] %d datos tuyos vueltos a como los dejaste", n)
    if estado.boveda is not None:
        try:
            await estado.boveda.proteger_existentes()
            a_num = (cfg.datos.get("consultas") or {}).get("a_number_id")
            await estado.boveda.unir_repetidos({int(a_num)} if a_num else set())
            await asyncio.to_thread(estado.boveda.limpiar_invalidos)
            if n := await asyncio.to_thread(estado.asistente.proteger_biblioteca):
                log.info("[boveda] %d documentos de tu biblioteca protegidos", n)
            if n := await asyncio.to_thread(estado.boveda.titular):
                log.info("[boveda] %d titulos claros", n)
        except Exception as e:
            log.warning("[boveda] no pude proteger lo viejo: %s", e.__class__.__name__)
    try:
        log.info("[grafo] orden: %s", await asyncio.to_thread(estado.mem.grafo.depurar))
    except Exception as e:
        log.warning("[grafo] no pude ordenar: %s", e)


def ciclo_de(estado, tareas_fondo: bool):
    """Lo que pasa al arrancar y al apagar: con tareas_fondo=False (pruebas) no se carga ni se programa nada."""
    cfg = estado.cfg

    @contextlib.asynccontextmanager
    async def ciclo(app: FastAPI):
        tareas = []
        from . import automejora, cargas
        cargas.configurar(cfg.carpeta)
        try:  # tablas de la automejora; la primera vez, antes, una copia .zip de la memoria en respaldos/
            if (copia := await asyncio.to_thread(automejora.preparar, estado.mem)):
                log.info("[automejora] tablas nuevas; copia previa: %s", copia)
        except Exception as e:  # noqa: BLE001
            log.warning("[automejora] no prepare las tablas: %s", e)
        if tareas_fondo:
            # tu Claude Pro recibe las herramientas de Halo por MCP (llama de vuelta a este servidor)
            proveedores.MCP_HALO = {"url": f"http://127.0.0.1:{int(cfg['servidor'].get('puerto', 8765))}",
                                    "token": cfg["servidor"]["token"], "carpeta": str(cfg.carpeta)}
            with contextlib.suppress(Exception):
                local_moe.limpiar_al_arrancar(cfg)  # una prueba cortada a mitad no deja nada raro
            with contextlib.suppress(Exception):
                if n := await asyncio.to_thread(_limpiar_huerfanos):
                    log.info("[cerebro] cerre %d proceso(s) huerfano(s) de un arranque anterior", n)

            from . import chequeo, copias
            from . import preparar_llamada as _pl
            tareas = [asyncio.create_task(calentar(estado)),
                      asyncio.create_task(mantenimiento.programar(cfg, estado.mem, estado.asistente)),
                      asyncio.create_task(estado.proactivo.programar()),
                      asyncio.create_task(estado.fichas.programar(estado.proactivo.avisar)),
                      asyncio.create_task(estado.vigilante.programar()),
                      asyncio.create_task(_keep_semanal(estado)),
                      asyncio.create_task(version_app.programar(cfg, estado.avisar)),
                      asyncio.create_task(Guardian(cfg).programar()),  # si Ollama se cae, lo levanta
                      asyncio.create_task(estado.asistente.programar_archivero()),
                      asyncio.create_task(estado.asistente.programar_optimizacion()),
                      asyncio.create_task(estado.asistente.programar_vectores_biblioteca()),
                      asyncio.create_task(_vigilar_trabas()),
                      asyncio.create_task(entrenar_voz.programar(estado)),
                      # la voz local se suelta a los 10 min sin hablar, salvo en llamada o con "dejar todo cargado"
                      asyncio.create_task(estado.habla.local.vigilar(
                          lambda: _pl.LLAMADA["activa"] or _pl.todo_cargado(cfg))),
                      asyncio.create_task(local_moe.vigilar(estado.asistente)),  # modelo local grande: arranca y se cuida solo
                      asyncio.create_task(_revisar_cuentas(estado)),
                      asyncio.create_task(_vigilar_sesiones(estado)),
                      asyncio.create_task(_precalentar_recursos(estado)),
                      asyncio.create_task(_revisar_modelos(estado)),
                      asyncio.create_task(_avisos_costo_cero(estado)),
                      asyncio.create_task(_armonia_nocturna(estado)),
                      asyncio.create_task(chequeo.programar(estado)),  # tras cada version y cada dia: ¿de verdad funciona?
                      asyncio.create_task(_calentar_vision(estado)),
                      asyncio.create_task(_entrenar_ojos(estado)),
                      asyncio.create_task(_revisar_catalogo(estado)),  # el mejor modelo gratis de cada servicio
                      asyncio.create_task(_correcciones(estado)),
                      asyncio.create_task(_proteger_viejos(estado)),
                      asyncio.create_task(copias.programar(estado)),
                      asyncio.create_task(_revision_casos(estado))]  # corte y USCIS: una vez al dia, sola  # copia cifrada automatica (Drive y/o carpeta)  # secretos guardados antes de la boveda: cifrados  # de que cuenta es cada clave (solo lee)
            if estado.whatsapp.conf["activo"] or estado.discord.configurado:
                # tu WhatsApp y/o tu Discord vinculados: el navegador propio arranca solo
                tareas.append(asyncio.create_task(_whatsapp_arrancar(estado)))
            if estado.whatsapp.conf["activo"]:
                def _transcribir():
                    w = getattr(estado.asistente.herramientas, "whisper", None)
                    return (lambda pcm: w.transcribir(pcm, idioma=None)) if w is not None else None
                tareas.append(asyncio.create_task(estado.whatsapp.dia.programar(_transcribir)))
        yield
        local_moe.parar()
        estado.vueltas.cerrar()
        documentos.cerrar()
        recursos.cerrar()
        for t in tareas:
            t.cancel()
        with contextlib.suppress(Exception):
            await estado.discord.apagar()
        with contextlib.suppress(Exception):
            await estado.whatsapp.apagar()
        await estado.asistente.terminar()
        await proveedores.caliente.soltar()
        estado.habla.cerrar()
        estado.mem.cerrar()

    return ciclo

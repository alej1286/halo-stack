"""Ensenarle con un video grabado con la camara del celular: mejor imagen que el video en vivo y sin repetir pruebas.

Del video se sacan los cuadros nitidos y distintos, y lo que el usuario va diciendo: "esta es la cocina" abre una parte de la casa,
"esto es la cafetera" nombra lo que se ve en ese momento. Los nombres los confirma despues Claude (aprender.organizar), igual que con
la camara en vivo. Un video es de antes: sirve para aprender, no para decir donde esta algo ahora. Al terminar se borra."""
from __future__ import annotations

import asyncio
import io
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("cerebro")
CADA = 0.7              # segundos: de cada tramo, el cuadro mas nitido
TOPE_CUADROS = 700      # unos 8 minutos de recorrido sin repetir
LADO = 2560
EXTENSIONES = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".3gp", ".jpg", ".jpeg", ".png", ".webp"}
FOTOS = {".jpg", ".jpeg", ".png", ".webp"}


def cuadros(ruta: Path):
    """(segundo, imagen) de cada tramo, el mas nitido y solo si cambio respecto al anterior."""
    import numpy as np
    from PIL import Image, ImageOps

    from .aprender import _nitidez
    if ruta.suffix.lower() in FOTOS:
        im = ImageOps.exif_transpose(Image.open(ruta)).convert("RGB")
        im.thumbnail((LADO, LADO))
        yield 0.0, im
        return
    import av
    with av.open(str(ruta)) as c:
        s = c.streams.video[0]
        s.codec_context.thread_type = "AUTO"
        s.codec_context.skip_frame = "NONREF"
        fps = float(s.average_rate or 30)
        paso, mejor, tramo, antes, n = max(1, round(fps / 8)), None, 0, None, 0

        def sacar(f):
            nonlocal antes, n
            im = f[2].to_image()
            if giro := int(getattr(f[2], "rotation", 0) or 0):
                im = im.rotate(giro, expand=True)
            im.thumbnail((LADO, LADO))
            g = np.asarray(im.convert("L").resize((40, 30)), np.float32)
            if antes is not None and float(np.abs(g - antes).mean()) < 7:
                return None
            antes, n = g, n + 1
            return f[1], im
        for i, f in enumerate(c.decode(s)):
            if i % paso:
                continue
            t = float(f.time if f.time is not None else i / fps)
            if t >= (tramo + 1) * CADA:
                if mejor is not None and (x := sacar(mejor)):
                    yield x
                if n >= TOPE_CUADROS:
                    return
                mejor, tramo = None, int(t / CADA)
            nit = _nitidez(Image.fromarray(f.reformat(width=256, height=256, format="gray").to_ndarray()))
            if nit >= 12 and (mejor is None or nit > mejor[0]):
                mejor = (nit, t, f)
        if mejor is not None and (x := sacar(mejor)):
            yield x


def sonido(ruta: Path):
    """El audio en 16 kHz, o None si no trae."""
    import numpy as np
    if ruta.suffix.lower() in FOTOS:
        return None
    import av
    with av.open(str(ruta)) as c:
        if not c.streams.audio:
            return None
        r, partes = av.AudioResampler(format="s16", layout="mono", rate=16000), []
        for f in c.decode(c.streams.audio[0]):
            partes += [x.to_ndarray().reshape(-1) for x in r.resample(f)]
        partes += [x.to_ndarray().reshape(-1) for x in r.resample(None)]
    return np.concatenate(partes).astype(np.float32) / 32768.0 if partes else None


class Videos:
    def __init__(self, carpeta: Path, objetos, aprender, casa):
        self.raiz = Path(carpeta) / "vision" / "videos"
        self.objetos, self.aprender, self.casa = objetos, aprender, casa
        self.oir = None                   # async (audio) -> [(inicio, fin, texto)]
        self.puede = lambda: True         # False en una llamada o con poca RAM: espera
        self.emulador = None
        self.lista: list[dict] = []       # los de esta sesion, el ultimo primero
        self._tarea = None

    def pendientes(self) -> list[Path]:
        """Los que quedaron a medias si se reinicio el cerebro."""
        return sorted(f for f in self.raiz.glob("*") if f.suffix.lower() in EXTENSIONES) if self.raiz.is_dir() else []

    def ruta_para(self, nombre: str, parte: str = "") -> Path:
        ext = Path(nombre).suffix.lower()
        if ext not in EXTENSIONES:
            raise ValueError("Ese archivo no es un video ni una foto que pueda abrir (sirven MP4, MOV, JPG y PNG)")
        self.raiz.mkdir(parents=True, exist_ok=True)
        # la parte de la casa va en el nombre del archivo: sobrevive a un reinicio
        p = re.sub(r"[^\w ]", "", parte or "").strip()[:40].replace(" ", "_")
        return self.raiz / f"{time.time_ns()}-{p}{ext}"

    def agregar(self, ruta: Path, nombre: str = "") -> dict:
        parte = ruta.stem.split("-", 1)[1].replace("_", " ") if "-" in ruta.stem else ""
        v = {"id": ruta.stem.split("-")[0], "nombre": (nombre or ruta.name)[:80], "parte": parte, "estado": "En espera", "listo": False, "error": "", "ruta": ruta}
        self.lista.insert(0, v)
        del self.lista[20:]
        if self._tarea is None or self._tarea.done():
            self._tarea = asyncio.get_running_loop().create_task(self._trabajar())
        return self._publico(v)

    @staticmethod
    def _publico(v: dict) -> dict:
        return {k: x for k, x in v.items() if k != "ruta"}

    def estado(self) -> list[dict]:
        return [self._publico(v) for v in self.lista]

    async def _trabajar(self):
        while v := next((x for x in reversed(self.lista) if not x["listo"] and not x["error"]), None):
            try:
                v["estado"] = await self._procesar(v)
                v["listo"] = True
                v["ruta"].unlink(missing_ok=True)  # ya se aprendio de el; el original sigue en el celular
            except Exception as e:  # noqa: BLE001
                log.warning("[videos] %s", str(e)[:200] or e.__class__.__name__)
                v["error"] = f"No pude leerlo: {str(e)[:120] or e.__class__.__name__}"
                v["ruta"].unlink(missing_ok=True)

    async def _esperar(self, v: dict):
        while not self.puede():
            v["estado"] = "En pausa: la PC está ocupada, sigo solo"
            await asyncio.sleep(5)

    async def _procesar(self, v: dict) -> str:
        from .casa import lo_que_dice_con_lentes, plano_con_acentos
        await self._esperar(v)
        v["estado"] = "Escuchando lo que dices"
        audio = await asyncio.to_thread(sonido, v["ruta"])
        dichos = []
        if audio is not None and self.oir is not None and len(audio) > 8000:
            for ini, _, texto in await self.oir(audio):
                dichos += [(ini, tipo, n) for tipo, n in lo_que_dice_con_lentes(texto)]
        dichos.sort(key=lambda x: x[0])
        o, a = self.objetos, self.aprender
        zona = self.casa.crear(v["parte"]) if v["parte"] else 0
        zonas, r = {zona} - {0}, {"nuevas": 0, "conocidas": 0, "cosas": []}
        if o.detector.sesion is None or (o.buscador is not None and o.buscador.sesion is None):
            v["estado"] = "Cargando el reconocedor"
            await o.preparar()
        it, total = cuadros(v["ruta"]), 0
        desde = -9.0          # cuando entro a la parte de ahora
        while (x := await asyncio.to_thread(next, it, None)) is not None:
            t, im = x
            await self._esperar(v)
            nombrar = []
            while dichos and dichos[0][0] <= t:
                _, tipo, n = dichos.pop(0)
                if tipo == "parte":
                    antes, zona, desde = zona, self.casa.crear(n), t
                    zonas.add(zona)
                    if antes and antes != zona:
                        self.casa.juntar(antes, zona)
                elif tipo == "paso":
                    otra = self.casa.crear(re.sub(r"^(?:al|a la|a los|a las) ", "", n, flags=re.I))
                    if zona and otra != zona:
                        self.casa.juntar(zona, otra)
                else:
                    nombrar.append(n)
            b = io.BytesIO()
            im.save(b, "JPEG", quality=92)
            for _ in range(100):
                if not o._ocupado:
                    break
                await asyncio.sleep(.1)
            o._ocupado = True
            try:
                q = await asyncio.to_thread(o.mirar_para_aprender, b.getvalue(), zona, t - desde > 1.5)
                for n in nombrar:
                    await o.ensenar_aqui(n, b.getvalue())
                    self.casa.poner_dicha(zona, n)
                    r["cosas"].append(plano_con_acentos(n))
            finally:
                o._ocupado = False
            r["nuevas"] += q["nuevas"] + q["solas"]
            r["conocidas"] += q["conocidas"]
            total += 1
            v["estado"] = f"Mirando: segundo {int(t)}, {total} imágenes, {r['nuevas']} cosas nuevas"
            if total % 10 == 0:
                await a._decir()
        if not o.activa and not o._ocupado:
            o._soltar()
        if not total:
            raise ValueError("no encontré ninguna imagen nítida. Grábalo más despacio y con luz")
        a.organizar_pendiente = True  # los nombres los confirma Claude
        a._guardar_ajustes()
        await a._decir()
        await self.casa.decir()
        partes = [self.casa.nombre(z) for z in zonas]
        log.info("[videos] %d imagenes, %d nuevas, partes: %s, dichas: %d", total, r["nuevas"], len(partes), len(r["cosas"]))
        return (f"Listo: {total} imágenes, {r['nuevas']} cosas nuevas"
                + (f", {len(r['cosas'])} que nombraste ({', '.join(r['cosas'][:5])})" if r["cosas"] else "")
                + (f". Partes de la casa: {', '.join(partes)}" if partes else ". No oí en qué parte de la casa estabas")
                + ". Claude confirma los nombres cuando abra tu cuenta de trabajo")

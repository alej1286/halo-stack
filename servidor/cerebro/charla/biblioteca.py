"""Los documentos guardados: leerlos, archivarlos y buscar en ellos."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import re
import time
import unicodedata
from pathlib import Path

import numpy as np

from .. import documentos, proveedores
from .patrones import DE_QUIEN
from .textos import PROMPT_DOCUMENTOS
from .utiles import _en_pedazos, _leer_objeto, _partir, _tramo_con_claves, sin_repetidos

log = logging.getLogger("cerebro")


class Biblioteca:
    # --- busqueda por SENTIDO en la biblioteca (el mismo modelo de la memoria, e5, en el CPU) ---
    # Las palabras fallan cuando la pregunta es en espanol y el documento en ingles, o con otras palabras ("cuando
    # vence mi contrato" vs "the term of this lease ends"). Cada pedazo se vectoriza una vez, de fondo y solo con la
    # PC libre; mientras no este, se busca por palabras como siempre.
    SENTIDO_MINIMO = 0.12  # el mismo umbral de "tiene que ver" de la memoria (ya en la escala de siempre)

    async def _ver_imagen(self, imagen: bytes, origen: str) -> str:
        """Una foto entre varios archivos: un modelo con vista la pasa a texto (todo lo escrito + que es), asi se
        pueden revisar juntas muchas fotos y documentos (al modelo final solo se le puede dar una imagen)."""
        mensajes = [{"role": "system", "content": "Pasas imagenes a texto con exactitud. No inventas nada."},
                    {"role": "user", "content": "Primero di en una linea que es esta imagen (recibo, carta, "
                     "factura, identificacion, captura, foto de algo...). Luego copia TODO el texto que se lee, tal "
                     "cual (nombres, fechas, montos, numeros de cuenta o caso). Si no hay texto, describe lo que se ve "
                     "con detalle util."}]
        for nombre in self._orden_con_cuota("foto", origen)[:5]:
            _, p = self.proveedor(nombre)
            partes: list[str] = []
            try:
                async def leer():
                    async for t in proveedores.responder(p, mensajes, imagen, 1500, 0.1):
                        if isinstance(t, str):
                            partes.append(t)
                await asyncio.wait_for(leer(), 60)
            except Exception as e:  # este no pudo (cuota, tiempo): el siguiente
                log.info("[archivos] %s no pudo ver una imagen: %s", nombre, str(e)[:120])
                continue
            texto = "".join(partes).strip()
            if texto:
                return texto
        return ""

    async def preparar_archivos(self, archivos: list[tuple[str, bytes]], origen: str = "telefono",
                                completo: bool = False) -> tuple[dict, bytes | None]:
        """Lee uno o varios archivos (PDF, Word, Excel, texto, fotos) y busca en la memoria lo que tiene que ver
        con cada uno, para que el modelo diga que es cada cosa, lo util, lo que no cuadra y como se relaciona con
        tu vida. Devuelve (adjunto, foto). Con un solo archivo escaneado o una foto, la imagen va directo al modelo."""
        leidos = []
        for nombre, datos in archivos:
            try:
                texto, imagen = await documentos.leer_aparte(  # todo el texto; el OCR largo solo de fondo
                    nombre, datos, True, None if completo else documentos.MAX_PAGINAS_OCR)
            except Exception as e:  # un archivo raro no frena a los demas (si es el unico, se dice el error)
                if len(archivos) == 1:
                    raise
                texto, imagen = f"(No se pudo leer: {e})", None
            leidos.append({"nombre": nombre, "texto": texto or "", "imagen": imagen})
        foto = None
        def poco(t: str) -> bool:  # el OCR casi no saco nada (foto de un objeto, escaneo muy malo)
            return len(re.sub(r"\s", "", t.replace(documentos.AVISO_OCR, ""))) < 40
        if len(leidos) == 1:
            d = leidos[0]
            if d["imagen"] and poco(d["texto"]):
                foto = d["imagen"]  # foto o escaneo sin texto legible: el modelo lo "ve"
        else:
            sin_texto = [d for d in leidos if d["imagen"] and poco(d["texto"])]
            turno = asyncio.Semaphore(2)  # de a dos: todas a la vez agotan la cuota gratis por minuto

            async def ver(img):
                async with turno:
                    return await self._ver_imagen(img, origen)
            vistos = await asyncio.gather(*(ver(d["imagen"]) for d in sin_texto))
            for d, v in zip(sin_texto, vistos):
                d["texto"] = v or d["texto"] or "(imagen sin texto que se pudiera leer)"
        # cada archivo con su parte del espacio (asi uno largo no tapa a los demas)
        # con varios, cada uno con su parte del espacio; uno solo enorme se deja entero y al contestar se eligen
        # sus paginas importantes para la pregunta (documentos.seleccionar)
        cupo = documentos.MAX_TEXTO_COMPLETO if (completo or len(leidos) == 1) else \
            max(4000, documentos.MAX_TEXTO // max(1, len(leidos)))
        partes = []
        incompleto = False
        for i, d in enumerate(leidos, 1):
            t = d["texto"]
            if documentos.SIGUE in t:  # quedaron paginas escaneadas sin leer: se leen de fondo
                incompleto = True
            if len(t) > cupo:
                t = t[:cupo] + f"\n{documentos.SIGUE}; se leyo solo el principio)"
                incompleto = True
            partes.append(f"### Archivo {i}: {d['nombre']}\n{t}" if len(leidos) > 1 else t)
        # lo que ya sabes del usuario que tiene que ver con cada archivo (personas, casos, cuentas, fechas)
        relacion: list[str] = []
        for d in leidos:
            consulta = f"{d['nombre']} {d['texto'][:600]}".strip()
            if len(consulta) < 8:
                continue
            with contextlib.suppress(Exception):
                recuerdos, hechos = await self.mem.buscar_hibrido(consulta, k=4)
                for r in recuerdos:
                    if r.get("texto") and r["texto"] not in relacion:
                        relacion.append(r["texto"])
                for h in hechos[:4]:
                    if h not in relacion:
                        relacion.append(h)
        nombres = ", ".join(d["nombre"] for d in leidos)
        adjunto = {"nombre": nombres if len(leidos) == 1 else f"{len(leidos)} archivos: {nombres}",
                   "texto": "\n\n".join(partes), "varios": len(leidos) > 1, "relacion": relacion[:15],
                   "incompleto": incompleto and not completo,
                   "grande": sum(len(p) for p in partes) > documentos.MAX_TEXTO and not completo}
        log.info("[archivos] %d leidos (%d caracteres, %d recuerdos relacionados)", len(leidos),
                 len(adjunto["texto"]), len(adjunto["relacion"]))
        return adjunto, foto

    def _guardar_en_biblioteca(self, nombres: list[str], texto: str):
        """El texto de cada documento (no el PDF ni las imagenes) queda comprimido en la PC: pesa poco y permite
        contestar despues cualquier pregunta sobre cualquier pagina."""
        import gzip
        carpeta = self.cfg.carpeta / "biblioteca"
        carpeta.mkdir(parents=True, exist_ok=True)
        if len(nombres) == 1:
            partes = {nombres[0]: texto}
        else:
            partes = {}
            for trozo in re.split(r"(?=^### Archivo \d+: )", texto, flags=re.M):
                m = re.match(r"### Archivo \d+: (.+)\n", trozo)
                if m:
                    partes[m.group(1).strip()] = trozo[m.end():]
        b = getattr(self, "boveda", None)
        for nombre, t in partes.items():
            if len(t.strip()) >= 30:
                if b is not None:  # el SSN, el A-Number, las cuentas de tus documentos: a la boveda, no en claro
                    with contextlib.suppress(Exception):
                        t = b.tapar_nuevos(t, "de tus documentos", "documento")[0]
                (carpeta / (documentos.nombre_seguro(Path(nombre).stem) + ".txt.gz")).write_bytes(
                    gzip.compress(f"# {nombre}\n{t}".encode("utf-8")))
        self._biblioteca_cache = None

    def proteger_biblioteca(self) -> int:
        """Los textos de tus documentos que ya estaban guardados: cada SSN, A-Number, pasaporte o cuenta pasa a la
        boveda y en el texto queda el marcador (asi ningun modelo los lee al buscar en tus documentos)."""
        import gzip
        b = getattr(self, "boveda", None)
        carpeta = self.cfg.carpeta / "biblioteca"
        if b is None or b.bloqueada or not carpeta.is_dir():
            return 0
        n = 0
        for f in carpeta.glob("*.txt.gz"):
            with contextlib.suppress(Exception):
                t = gzip.decompress(f.read_bytes()).decode("utf-8", "ignore")
                nuevo = b.tapar_nuevos(t, "de tus documentos", "documento")[0]
                if nuevo != t:
                    f.write_bytes(gzip.compress(nuevo.encode("utf-8")))
                    n += 1
        self._biblioteca_cache = None
        return n

    def buscar_en_biblioteca(self, pregunta: str, maximo: int = 14_000, paginas_max: int = 6,
                             vector=None) -> str:
        """Las paginas de sus documentos guardados que mas tienen que ver con la pregunta (de cualquier documento)."""
        import gzip
        carpeta = self.cfg.carpeta / "biblioteca"
        if not carpeta.is_dir():
            return ""
        cache = getattr(self, "_biblioteca_cache", None)
        firma = tuple(sorted((f.name, f.stat().st_mtime) for f in carpeta.glob("*.txt.gz")))
        if not cache or cache[0] != firma:
            paginas = []
            for f in carpeta.glob("*.txt.gz"):
                with contextlib.suppress(Exception):
                    t = gzip.decompress(f.read_bytes()).decode("utf-8", "replace")
                    nombre = t.split("\n", 1)[0].lstrip("# ").strip()
                    for p in re.split(r"(?=--- Pagina \d+)", t.split("\n", 1)[-1]):
                        if p.strip():
                            paginas.extend((nombre, trozo) for trozo in _en_pedazos(p))
            cache = (firma, paginas)
            self._biblioteca_cache = cache
        paginas = cache[1]
        if not paginas:
            return ""
        q = "".join(c for c in unicodedata.normalize("NFKD", pregunta.lower()) if not unicodedata.combining(c))
        claves = {w for w in re.findall(r"[a-z0-9-]{4,}", q) if w not in documentos._VACIAS}
        # siglas escritas en mayusculas (NTA, EAD, SSN, W-2): cortas, pero son lo que mas identifica al documento
        claves |= {w.lower() for w in re.findall(r"\b[A-Z][A-Z0-9-]{1,5}\b", pregunta) if any(c.isalpha() for c in w)}
        # equivalencias ingles-espanol de lo que mas se pregunta de inmigracion
        for es, en in (("audiencia", "hearing"), ("juez", "judge"), ("corte", "court"), ("asilo", "asylum"),
                       ("deportacion", "removal"), ("fianza", "bond"), ("orden", "order"), ("decision", "decision"),
                       ("direccion", "address"), ("matrimonio", "marriage"), ("entrada", "entry"),
                       ("cerrado", "closure"), ("permiso de trabajo", "employment"), ("foia", "freedom"),
                       # lo de todos los dias: sus documentos suelen estar en ingles y la pregunta en espanol
                       ("licencia", "license"), ("conducir", "driver"), ("temporal", "temporary"), ("vencimiento", "expiration"),
                       ("vence", "expiration"), ("vencer", "expiration"), ("emision", "issue"), ("fecha", "date"),
                       ("contrato", "agreement"), ("arrendamiento", "lease"), ("renta", "lease"),
                       ("alquiler", "lease"), ("casa", "property"), ("pago", "payment"), ("factura", "invoice"),
                       ("prima", "premium"), ("seguro", "insurance"), ("recibo", "receipt"), ("firma", "signature"),
                       ("firmado", "signed"), ("tarjeta", "card"), ("cuenta", "account"), ("deuda", "balance"),
                       ("impuesto", "tax"), ("nacimiento", "birth"), ("pasaporte", "passport"),
                       ("cita", "appointment"), ("direccion", "address"), ("residencia", "resident"),
                       ("nombre", "name"), ("multa", "fine"), ("poliza", "policy"), ("empresa", "company"),
                       ("nta", "notice to appear"), ("firmo", "signature"), ("permiso", "authorization")):
            if es in q:
                claves.add(en)
        if not claves:
            return ""

        # cada palabra pesa segun que tan rara es en SU biblioteca: "date" o "license" salen en casi todos los
        # formularios y no distinguen nada; "temporary" o el nombre del documento si
        bajas = [(n.lower(), p.lower()) for n, p in paginas]
        total_p = len(bajas)
        peso = {k: math.log(1 + total_p / (1 + sum(1 for _, b in bajas if k in b))) for k in claves}

        def puntaje(n: str, p: str) -> tuple[float, int]:
            bajo, nombre = p.lower(), n.lower()
            en_nombre = {k for k in claves if k in nombre}  # "contrato de la casa" -> Contrato-de-arrendamiento.pdf
            presentes = {k for k in claves if k in bajo}
            return (sum(peso[k] * (2 + min(bajo.count(k), 3) * 0.5) for k in presentes)
                    + sum(peso[k] * 2 for k in en_nombre)
                    + min(len(documentos._PALABRAS_CLAVE.findall(p)), 10) * 0.1, len(presentes | en_nombre))
        puntuadas = sorted(((*puntaje(n, p), n, p) for n, p in paginas), key=lambda x: -x[0])
        sentido = self._biblioteca_por_sentido(vector, paginas) if vector is not None else {}
        if sentido:
            return self._elegir_fusionado(puntuadas, sentido, claves, maximo, paginas_max)
        if not puntuadas:
            return ""
        mejor = puntuadas[0][0]
        # solo lo que de verdad se parece a la pregunta: antes bastaba UNA palabra en comun ("court", "order") y se
        # colaban hasta 40,000 caracteres de documentos ajenos (un contrato de tarjeta), ~19,000 tokens por pregunta
        minimo_distintas = min(2, max(x[1] for x in puntuadas))
        salida, total, por_doc = [], 0, {}
        for s, distintas, n, p in puntuadas:
            if s < 2 or s < mejor * 0.3 or len(salida) >= paginas_max or total >= maximo:
                break
            if distintas < minimo_distintas or por_doc.get(n, 0) >= 3:  # que un solo documento no ocupe todo
                continue
            por_doc[n] = por_doc.get(n, 0) + 1
            trozo = _tramo_con_claves(p, claves, min(3000, maximo - total))
            salida.append(f"[{n}] {trozo}")
            total += len(trozo)
        return "\n".join(salida)

    @staticmethod
    def _clave_pedazo(n: str, p: str) -> str:
        import hashlib
        return hashlib.sha1((n + "\n" + p).encode("utf-8", "replace")).hexdigest()[:20]

    def _vectores_biblioteca(self) -> dict:
        """{clave del pedazo: vector int8} guardado junto a la biblioteca (solo en la PC)."""
        cache = getattr(self, "_bib_vec", None)
        if cache is None:
            cache = {}
            ruta = self.cfg.carpeta / "biblioteca" / "vectores.npz"
            with contextlib.suppress(Exception):
                if ruta.is_file():
                    z = np.load(ruta, allow_pickle=False)
                    if str(z["modelo"]) == self.mem.emb.nombre:
                        cache = {str(k): v for k, v in zip(z["claves"], z["vec"])}
            self._bib_vec = cache
        return cache

    def _guardar_vectores_biblioteca(self):
        cache = getattr(self, "_bib_vec", None) or {}
        if not cache:
            return
        ruta = self.cfg.carpeta / "biblioteca" / "vectores.npz"
        tmp = ruta.with_name("vectores.tmp.npz")
        np.savez_compressed(tmp, modelo=np.array(self.mem.emb.nombre), claves=np.array(list(cache.keys())),
                            vec=np.stack(list(cache.values())))
        os.replace(tmp, ruta)

    def _biblioteca_por_sentido(self, vector, paginas) -> dict:
        """{indice del pedazo: parecido (escala de siempre)} de los pedazos que ya tienen vector."""
        cache = self._vectores_biblioteca()
        if not cache:
            return {}
        idx, filas = [], []
        for i, (n, p) in enumerate(paginas):
            v = cache.get(self._clave_pedazo(n, p))
            if v is not None:
                idx.append(i)
                filas.append(v)
        if not filas:
            return {}
        m = np.stack(filas).astype(np.float32) / 127.0
        sims = m @ np.asarray(vector, dtype=np.float32)
        if hasattr(self.mem.emb, "escala"):
            sims = self.mem.emb.escala(sims)
        return {i: float(x) for i, x in zip(idx, sims) if x >= self.SENTIDO_MINIMO}

    def _elegir_fusionado(self, puntuadas, sentido: dict, claves, maximo: int, paginas_max: int) -> str:
        """Une el orden por palabras y el orden por sentido (fusion por posiciones, sentido x2 como en la memoria:
        las palabras siguen salvando codigos, recibos y numeros)."""
        mejor_kw = puntuadas[0][0] if puntuadas else 0
        orden_kw = {}
        for pos, (s, _d, n, p) in enumerate(puntuadas):
            if s < 2 or s < mejor_kw * 0.3:
                break
            orden_kw[(n, p)] = pos
        paginas = self._biblioteca_cache[1]
        orden_sen = {paginas[i]: pos for pos, i in enumerate(sorted(sentido, key=lambda i: -sentido[i]))}
        candidatos = set(orden_kw) | set(orden_sen)
        def fusion(c):
            return (1 / (60 + orden_kw[c]) if c in orden_kw else 0) + (2 / (60 + orden_sen[c]) if c in orden_sen else 0)
        salida, total, por_doc = [], 0, {}
        for n, p in sorted(candidatos, key=fusion, reverse=True):
            if len(salida) >= paginas_max or total >= maximo:
                break
            if por_doc.get(n, 0) >= 3:  # que un solo documento no ocupe todo
                continue
            por_doc[n] = por_doc.get(n, 0) + 1
            trozo = _tramo_con_claves(p, claves, min(3000, maximo - total))
            salida.append(f"[{n}] {trozo}")
            total += len(trozo)
        return "\n".join(salida)

    async def vector_de_pregunta(self, pregunta: str):
        with contextlib.suppress(Exception):
            if self._vectores_biblioteca():
                m = await self.mem.emb.vectores([pregunta], consulta=True)
                if m is not None:
                    return m[0]
        return None

    async def vectorizar_biblioteca(self, tanda: int = 2) -> int:
        """Vectoriza los pedazos que faltan (una tanda). Devuelve cuantos hizo."""
        if not getattr(self.mem.emb, "activo", False):
            return 0
        self.buscar_en_biblioteca("")  # carga los pedazos
        paginas = (getattr(self, "_biblioteca_cache", None) or (None, []))[1]
        cache = self._vectores_biblioteca()
        faltan = [(self._clave_pedazo(n, p), n, p) for n, p in paginas]
        faltan = [x for x in faltan if x[0] not in cache][:tanda]
        if not faltan:
            return 0
        # en el CPU cada token cuesta: el nombre del documento + el comienzo del pedazo (~250 tokens, lo que mejor lo
        # describe). Tandas chicas: el modelo atiende una cosa a la vez y una pregunta tuya no debe esperar
        t0 = time.perf_counter()
        m = await self.mem.emb.vectores([f"{n}\n{p[:1000]}" for _, n, p in faltan])
        self._bib_vec_ms = int((time.perf_counter() - t0) * 1000 / max(1, len(faltan)))
        if m is None:
            return 0
        for (k, _n, _p), v in zip(faltan, m):
            cache[k] = np.clip(np.round(v * 127), -127, 127).astype(np.int8)
        vivas = {self._clave_pedazo(n, p) for n, p in paginas}
        for k in [k for k in cache if k not in vivas]:  # pedazos de documentos que ya no estan
            del cache[k]
        await asyncio.to_thread(self._guardar_vectores_biblioteca)
        return len(faltan)

    async def programar_vectores_biblioteca(self, cada: float = 60):
        """De fondo: solo con la PC libre (sin llamada, RAM suficiente, sin preguntas en el ultimo par de minutos)."""
        await asyncio.sleep(240)
        while True:
            hechos = 0
            try:
                if time.monotonic() - self._ultima > 120 and self._hay_ram_para_fondo():
                    hechos = await self.vectorizar_biblioteca()
            except Exception as e:  # noqa: BLE001
                log.warning("[biblioteca] vectores: %s", e)
            await asyncio.sleep(2 if hechos else cada)

    async def _verificar_ocr(self, imagen: bytes, texto_ocr: str) -> str:
        """Un modelo que ve compara la imagen con lo que leyo el OCR y devuelve el texto corregido (las primeras
        paginas, donde estan los numeros de caso y las fechas). Si no hay cuota, queda el OCR."""
        mensajes = [{"role": "system", "content": "Transcribes documentos con exactitud total. No inventas nada."},
                    {"role": "user", "content": "Este es el texto que un OCR leyo de la imagen. Compara con la "
                     "imagen y devuelve SOLO el texto corregido de lo que se ve en la imagen (numeros, fechas, "
                     "nombres y numeros de caso exactos; separa las palabras pegadas). Si algo no se lee, pon [?].\n"
                     "<<<\n" + texto_ocr[:6000] + "\n>>>"}]
        for nombre in self._orden_con_cuota("foto", "fondo")[:6]:
            _, p = self.proveedor(nombre)
            partes: list[str] = []
            try:
                async def leer():
                    async for t in proveedores.responder(p, mensajes, imagen, 2500, 0.0):
                        if isinstance(t, str):
                            partes.append(t)
                await asyncio.wait_for(leer(), 90)
            except Exception as e:
                log.info("[documentos] %s no pudo verificar el OCR: %s", nombre, str(e)[:100])
                continue
            texto = re.sub(r"<think>.*?</think>", "", "".join(partes), flags=re.S).strip()
            if len(texto) > 40:
                return texto
        return ""

    async def archivar_pendientes(self, minimo_segundos: float = 120) -> int:
        if not hasattr(self, "_archivando"):
            self._archivando = asyncio.Lock()
        if self._archivando.locked():  # ya hay una pasada en marcha (esa tambien toma lo nuevo al terminar)
            self._archivar_otra_vez = True
            return 0
        async with self._archivando:
            nuevos = await self._archivar_pendientes(minimo_segundos)
            while getattr(self, "_archivar_otra_vez", False):
                self._archivar_otra_vez = False
                nuevos += await self._archivar_pendientes(0)
            return nuevos

    async def _archivar_pendientes(self, minimo_segundos: float = 120) -> int:
        """El archivero: cada archivo que le pasaste (guardado en 'adjuntos') se lee una vez de fondo, fotos y
        escaneos incluidos, y sus datos duraderos quedan en tu memoria. Asi sabe tus numeros de caso, fechas y
        estados aunque no se los vuelvas a pasar. Devuelve cuantos datos nuevos guardo."""
        carpeta = self.cfg.carpeta / "adjuntos"
        registro = self.cfg.carpeta / "adjuntos_archivados.json"
        try:
            hechos_ya = set(json.loads(registro.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            hechos_ya = set()
        if not carpeta.is_dir():
            return 0
        tandas: dict[str, list] = {}
        ahora = time.time()
        for f in sorted(carpeta.iterdir()):
            if (not f.is_file() or f.name in hechos_ya or f.name.endswith((".md", ".subiendo"))
                    or ahora - f.stat().st_mtime < minimo_segundos):  # lo recien subido: primero se contesta
                continue
            m = re.match(r"(\d{4}-\d{2}-\d{2}_\d{6})_(.+)$", f.name)
            tandas.setdefault(m.group(1) if m else f.name, []).append((f, m.group(2) if m else f.name))
        nuevos = 0
        for _, archivos in tandas.items():
            try:
                adjunto, foto = await self.preparar_archivos([(n, f.read_bytes()) for f, n in archivos], "fondo",
                                                             completo=True)
                texto = adjunto.get("texto") or ""
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self._guardar_en_biblioteca, [n for _, n in archivos], texto)
                activo = getattr(self, "_doc_activo", None)
                if activo and activo["adjunto"].get("nombre") == adjunto["nombre"]:
                    # el documento que estan conversando: desde ya las preguntas usan el texto completo
                    activo["adjunto"] = dict(activo["adjunto"], texto=texto, incompleto=False)
                if foto is not None and len(re.sub(r"\s", "", texto.replace(documentos.AVISO_OCR, ""))) < 40:
                    # foto sin texto que el OCR pudiera leer: un modelo que ve la describe
                    texto = (texto + "\n" + await self._ver_imagen(foto, "fondo")).strip()
                elif documentos.AVISO_OCR in texto:
                    # escaneos: un modelo que ve revisa el OCR de las primeras paginas de cada archivo (donde
                    # estan los numeros de caso y las fechas), para no guardar un numero mal leido
                    verificados = []
                    for f, n in archivos:
                        img = None
                        with contextlib.suppress(Exception):
                            if f.suffix.lower() == ".pdf":
                                img = await asyncio.to_thread(documentos.pdf_a_imagen, f.read_bytes())
                            elif f.suffix.lower() in documentos.EXT_IMAGEN:
                                img = f.read_bytes()
                        if img:
                            ocr_n = texto.split(f": {n}\n", 1)[-1][:6000] if len(archivos) > 1 else texto[:6000]
                            v = await self._verificar_ocr(img, ocr_n)
                            if v:
                                verificados.append(f"### {n} (primeras paginas, revisado contra la imagen; "
                                                   f"esto manda sobre el OCR)\n{v}")
                    if verificados:
                        texto = "\n\n".join(verificados) + "\n\n" + texto
                if len(texto.strip()) >= 30:
                    nuevos += await self._registrar_documentos(adjunto["nombre"], texto)
            except Exception as e:
                log.warning("[documentos] no pude archivar %s: %s", archivos[0][1], e)
                continue
            hechos_ya.update(f.name for f, _ in archivos)
            registro.write_text(json.dumps(sorted(hechos_ya)), encoding="utf-8")
        # lo que se archivo antes de existir la biblioteca: su texto tambien queda (una sola vez)
        if not self.mem.meta("biblioteca_v1"):
            biblio = self.cfg.carpeta / "biblioteca"
            for f in sorted(carpeta.iterdir()):
                nombre = re.sub(r"^\d{4}-\d{2}-\d{2}_\d{6}_", "", f.name)
                if (f.is_file() and f.name in hechos_ya and not
                        (biblio / (documentos.nombre_seguro(Path(nombre).stem) + ".txt.gz")).exists()):
                    with contextlib.suppress(Exception):
                        t, _ = await documentos.leer_aparte(nombre, f.read_bytes(), True)
                        await asyncio.to_thread(self._guardar_en_biblioteca, [nombre], t)
            self.mem.meta("biblioteca_v1", "1")
        # los originales no se guardan para siempre: lo importante ya quedo en tu memoria
        dias = float(self.cfg["memoria"].get("dias_adjuntos", 3))
        for f in carpeta.iterdir() if dias >= 0 else []:
            with contextlib.suppress(OSError):
                if f.is_file() and f.name in hechos_ya and ahora - f.stat().st_mtime > dias * 86400:
                    f.unlink()
                    log.info("[documentos] borrado el original ya archivado: %s", f.name)
        if not self.mem.meta("documentos_depurados_v1") and \
                self.mem.db.execute("SELECT count(*) FROM recuerdos WHERE origen='archivo'").fetchone()[0]:
            with contextlib.suppress(Exception):
                await self.depurar_documentos()
                self.mem.meta("documentos_depurados_v1", "1")
        return nuevos

    async def programar_archivero(self, cada: float = 300):
        await asyncio.sleep(180)  # que primero arranque todo
        while True:
            try:
                if time.monotonic() - self._ultima > 60:  # no compite con lo que estas preguntando
                    await self.archivar_pendientes()
            except Exception as e:
                log.warning("[documentos] archivero: %s", e)
            await asyncio.sleep(cada)

    async def _registrar_documentos(self, nombres: str, texto: str, parte: int = 24000) -> int:
        """Guarda en la memoria los datos duraderos de los documentos que le pasaste (no la interpretacion del
        asistente): asi despues sabe tus numeros de caso, fechas y estados sin que se los vuelvas a dar.
        Un documento grande (un FOIA de cientos de paginas) se lee por partes y al final te avisa lo importante."""
        trozos = _partir(texto, parte)
        n, guardados = 0, []
        # lo que sale de ESTA lectura se junta y se guarda al final, ya sin repetidos: antes cada parte guardaba sus
        # datos y la siguiente los borraba o reescribia minutos despues (de ahi salia gran parte del churn)
        inicio, por_guardar = time.time(), []
        for i, trozo in enumerate(trozos, 1):
            cual = nombres[:300] + (f" (parte {i} de {len(trozos)})" if len(trozos) > 1 else "")
            if not hasattr(self, "_progreso"):
                self._progreso = {}
            self._progreso[nombres] = (i, len(trozos))
            try:
                # lo que ya sabe de esto (para actualizar en vez de duplicar o contradecir)
                conocidos = [c for c in await self.mem.buscar(f"{nombres[:200]} {trozo[:1500]}", k=25)
                             if float(c.get("creado") or 0) < inicio]
                por_id = {r["id"]: r for r in conocidos}
                # lo ya sacado de las partes anteriores va sin numero: no se puede borrar ni corregir, solo no repetir
                ya = [f"[ya sacado de este documento] {h}" for h, _ in por_guardar[-40:]]
                r = await self._completar_nube(PROMPT_DOCUMENTOS.format(
                    nombres=cual, texto=trozo,
                    conocidos="\n".join([f"[{c['id']}] {c['texto']}" for c in conocidos] + ya) or "(nada)"))
            except Exception as e:
                log.warning("[documentos] no pude registrar %s: %s", cual, e)
                continue
            d = _leer_objeto(r)
            n += await self._aplicar_cambios(d, por_id, fuente=f"{cual}\n{trozo}")
            respaldo = f"{cual}\n{trozo}\n" + "\n".join(c["texto"] for c in conocidos)
            for h in [str(h).strip() for h in (d.get("hechos") or []) if str(h).strip()][:20]:
                guardados.append(h)
                por_guardar.append((h, (respaldo, f"documento: {cual}"[:120])))
            if len(trozos) > 1:
                log.info("[documentos] %s: %d datos sacados hasta ahora", cual, len(por_guardar))
        for h, (respaldo, ref) in sin_repetidos(por_guardar):
            if await self.mem.agregar(h, "archivo", "hecho", fuente=respaldo, ref=ref) is not None:
                n += 1
        log.info("[documentos] %d datos nuevos guardados de: %s", n, nombres[:120])
        getattr(self, "_progreso", {}).pop(nombres, None)
        avisar = getattr(self, "avisar", None)
        if len(trozos) >= 3 and guardados and avisar is not None:
            # documento grande: lo que encontro, como aviso (lo importante y lo que no cuadra)
            with contextlib.suppress(Exception):
                sabe = await self.mem.buscar(" ".join(guardados[:15])[:2000], k=15)
                resumen = await self._completar_nube(
                    "Terminaste de leer completo un documento grande del usuario (" + nombres[:200] + "). Estos son "
                    "los datos que sacaste:\n" + "\n".join(f"- {h}" for h in guardados[:300]) +
                    "\n\nLo que ya sabias de su vida y sus casos:\n" + "\n".join(f"- {r['texto']}" for r in sabe) +
                    "\n\nEscribele en espanol, en 5 a 10 frases cortas, como su asistente personal: que es el "
                    "documento; lo mas importante para EL (decisiones, audiencias, ordenes, fechas, estados); lo que "
                    "no cuadra con lo que ya sabias o con otros documentos; y que le conviene hacer o preguntarle a "
                    "su abogada ACTUAL (la que diga lo que ya sabias; un abogado que solo aparece en el documento "
                    "puede ser uno anterior). Termina con una frase: que todo quedo guardado en su memoria y que "
                    "puede preguntarte cualquier parte. No ofrezcas Drive ni otros formatos. Solo con estos datos; "
                    "no inventes.", 1200)
                if resumen.strip():
                    await avisar(resumen.strip(), titulo=f"📄 Termine de leer {nombres[:60]}", urgente=True,
                                 clave=f"documento:{nombres[:120]}")
        return n

    async def _adjuntos_de_correo(self, pregunta: str) -> tuple[dict, bytes | None]:
        """Busca el correo (el mas reciente con adjuntos, o de quien digas), baja sus adjuntos a Drive
        (carpeta Halo Temporal) y devuelve su contenido como adjunto para el modelo."""
        h = self.herramientas
        consulta = "has:attachment"
        m = DE_QUIEN.search(pregunta)
        if m:
            consulta += f' from:"{m.group(1).strip()}"'
        r = await h.google.api("GET", f"{h.GMAIL}/messages", params={"q": consulta, "maxResults": 1})
        ids = [x["id"] for x in r.json().get("messages", [])]
        if not ids and m:  # quizas el nombre esta en el asunto y no en el remitente
            r = await h.google.api("GET", f"{h.GMAIL}/messages",
                                   params={"q": f"has:attachment {m.group(1).strip()}", "maxResults": 1})
            ids = [x["id"] for x in r.json().get("messages", [])]
        if not ids:
            return {"nombre": "correo", "texto": f"(No encontre correos con adjuntos para: {consulta})"}, None
        cab = (await h.google.api("GET", f"{h.GMAIL}/messages/{ids[0]}", params={
            "format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})).json()
        hd = {x["name"]: x["value"] for x in cab.get("payload", {}).get("headers", [])}
        adj = await h.bajar_adjuntos(ids[0])
        partes = [f"Correo de {hd.get('From', '?')} | Asunto: {hd.get('Subject', '')} | {hd.get('Date', '')}"]
        foto = None
        for a in adj:
            partes.append(f"### Adjunto: {a['nombre']}\nDrive: {a['enlace']}\n"
                          + (a["texto"][:12000] if a["texto"].strip() else "(imagen o escaneo: miralo en la imagen)"))
            if a["imagen"] and not a["texto"].strip() and foto is None:
                foto = a["imagen"]
        nombres = ", ".join(a["nombre"] for a in adj) or "sin adjuntos"
        return {"nombre": nombres, "texto": "\n\n".join(partes)}, foto

    @property
    def carpeta_documentos(self):
        return self.cfg.carpeta / "documentos"

"""Documentos: entender lo que subes (PDF, Word, Excel, texto) y crear PDF o Word cuando lo pides.

- Leer: se saca el texto. Los PDF escaneados y las fotos se leen con OCR en esta PC (RapidOCR, sin internet ni
  cuota), pagina por pagina; ademas la imagen va al modelo para que la "vea" cuando es un solo archivo.
- Crear: el modelo escribe el documento en markdown sencillo (# titulos, listas, tablas |...|, **negritas**)
  y aqui se convierte en .pdf o .docx. Asi funciona con cualquier modelo, incluido Claude Pro.
- Los archivos quedan en ~/HaloStack/documentos (creados) y ~/HaloStack/adjuntos (los que subes).
"""
from __future__ import annotations

import atexit
import contextlib

import io
import logging
import re
import time
import unicodedata
from pathlib import Path

from . import tarjeta

log = logging.getLogger("cerebro")

MAX_TEXTO = 60_000  # caracteres de un adjunto que se le pasan al modelo
MAX_PAGINAS_OCR = 20  # paginas escaneadas que se leen con OCR al contestar (rapido)
MAX_PAGINAS_COMPLETO = 800  # al archivar de fondo se lee el documento entero (un FOIA de cientos de paginas)
MAX_TEXTO_COMPLETO = 4_000_000
SIGUE = "(... el documento sigue"
AVISO_OCR = "(Texto leido con OCR de una imagen: puede confundir O/0, I/1/l o acentos; usalo con sentido comun.)"
EXT_IMAGEN = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif"}

try:  # las fotos HEIC/HEIF del Samsung y del iPhone: sin esto Pillow no las abre
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:  # noqa: BLE001
    pass
EXT_TEXTO = {".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm", ".log", ".tsv"}

# "hazme un pdf...", "en word", "genera un documento .docx"
PIDE_PDF = re.compile(r"\b(pdf)\b", re.I)
PIDE_WORD = re.compile(r"\b(word|docx|\.docx|documento de word)\b", re.I)
PIDE_CREAR = re.compile(r"\b(haz|hazme|crea|creame|genera|generame|prepara|preparame|redacta|redactame|escribe|"
                        r"escribeme|pasa|pasalo|pasame|convierte|conviertelo|exporta|exportalo|dame|quiero|necesito|"
                        r"guarda|guardalo|ponlo|en (?:un |formato |archivo )?(?:pdf|word))\b", re.I)
# un nombre de archivo ("ResponsiveRecord_2_of_2.pdf") no es pedir un PDF
ARCHIVO_NOMBRADO = re.compile(r"\S+\.(?:pdf|docx?)\b", re.I)


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def formato_pedido(pregunta: str) -> str | None:
    """'pdf' o 'docx' si la pregunta pide crear un archivo; si no, None."""
    p = ARCHIVO_NOMBRADO.sub(" ", _plano(pregunta))
    if not PIDE_CREAR.search(p):
        return None
    if PIDE_WORD.search(p):
        return "docx"
    if PIDE_PDF.search(p):
        return "pdf"
    return None


def nombre_seguro(nombre: str, maximo: int = 60) -> str:
    base = unicodedata.normalize("NFKD", nombre)
    base = "".join(c for c in base if not unicodedata.combining(c))
    base = re.sub(r"[^A-Za-z0-9 ._-]+", "", base).strip().replace(" ", "-")
    base = re.sub(r"-{2,}", "-", base).strip("-.") or "documento"
    return base[:maximo]


# ---------------------------------------------------------------------------- leer adjuntos
_OCR = None
_OCR_EN_GPU = False
_OCR_POR_FALLO = False  # cargado en el procesador porque la tarjeta fallo


def _motor_ocr():
    global _OCR, _OCR_EN_GPU, _OCR_POR_FALLO
    if _OCR_POR_FALLO and not tarjeta.en_reposo():
        _OCR, _OCR_POR_FALLO = None, False  # paso el reposo: de vuelta a la tarjeta
    if _OCR is None:
        try:
            import sys
            from rapidocr_onnxruntime import RapidOCR
            _OCR_POR_FALLO = sys.platform == "win32" and tarjeta.en_reposo()
            _OCR_EN_GPU = sys.platform == "win32" and not _OCR_POR_FALLO
            if _OCR_EN_GPU:
                tarjeta.preparar()
            try:  # en la PC con tarjeta NVIDIA, en la GPU (mucho mas rapido con cientos de paginas)
                _OCR = RapidOCR(det_use_cuda=True, cls_use_cuda=True, rec_use_cuda=True) if _OCR_EN_GPU else RapidOCR()
            except Exception:
                _OCR, _OCR_EN_GPU = RapidOCR(), False
        except Exception:  # sin OCR instalado: se usa solo el modelo que ve
            _OCR = False
    return _OCR or None


def pasar_ocr(imagen, **opciones):
    """motor(imagen) de RapidOCR, o None sin OCR. Si una de sus sesiones se cae (ver tarjeta.py) se suelta el motor
    entero y se repite con otro."""
    global _OCR
    for intento in (1, 2):
        motor = _motor_ocr()
        if motor is None:
            return None
        try:
            return motor(imagen, **opciones)
        except Exception as e:
            if not (type(e).__name__ == "ONNXRuntimeError" or tarjeta.es_de_onnx(e)):
                raise
            if _OCR is motor:
                _OCR = None
            if _OCR_EN_GPU:
                tarjeta.fallo()
            if intento == 2:
                raise
            log.warning("[ocr] %s: lo cargo de nuevo", str(e)[-200:])


# numeros de recibo de USCIS y de asilo: 3 letras + 10 digitos (IOE, MSC, EAC, ZMI...). El OCR a veces lee
# I como 1, O como 0, S como 5: en las 3 primeras posiciones solo puede haber letras.
_A_LETRA = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z", "6": "G", "4": "A", "7": "T"})
_A_DIGITO = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "B": "8", "Z": "2"})
_RECIBO = re.compile(r"\b([A-Z0-9]{3})([0-9OIlSBZ]{10})\b")


_PALABRAS_CLAVE = re.compile(
    r"\b(order|ordered|decision|decided|granted|denied|dismiss\w*|terminat\w*|hearing|judge|removal|relief|"
    r"asylum|parole|notice|appear|bond|custody|charge\w*|deadline|due|must|shall|approved|closed|reopen\w*|"
    r"audiencia|juez|orden|decisi[oó]n|plazo|deportaci[oó]n|asilo|aprobad\w*|negad\w*|cerrad\w*)\b", re.I)
_VACIAS = {"que", "como", "para", "este", "esta", "esto", "todo", "toda", "sobre", "documento", "archivo", "quiero",
           "dime", "revisa", "revisalo", "completo", "informacion", "valiosa", "relacionado", "conmigo", "obten",
           "chequea", "puedes", "tiene", "tengo", "with", "from", "that", "this", "the", "and"}


def seleccionar(texto: str, pregunta: str, maximo: int = 55_000) -> tuple[str, int, int]:
    """De un documento enorme (un FOIA de cientos de paginas) elige las paginas que mas importan para la pregunta
    (y las que tienen decisiones, fechas, ordenes) sin pasarse de 'maximo'. Devuelve (texto, elegidas, total)."""
    if len(texto) <= maximo:
        return texto, 0, 0
    paginas = re.split(r"(?=--- Pagina \d+)", texto)
    paginas = [p for p in paginas if p.strip()]
    claves = {w for w in re.findall(r"[a-záéíóúñ0-9-]{4,}", pregunta.lower()) if w not in _VACIAS}

    def puntaje(i: int, p: str) -> float:
        bajo = p.lower()
        s = sum(bajo.count(k) * 3 for k in claves) + len(_PALABRAS_CLAVE.findall(p))
        s += len(re.findall(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", p)) * 0.5  # fechas
        return s + (1000 if i < 2 else 0)  # las primeras: que es el documento
    orden = sorted(range(len(paginas)), key=lambda i: -puntaje(i, paginas[i]))
    elegidas, total = set(), 0
    for i in orden:
        tam = min(len(paginas[i]), 6000)
        if total + tam > maximo:
            continue
        elegidas.add(i)
        total += tam
    salida = "\n".join(paginas[i][:6000] for i in sorted(elegidas))
    return salida, len(elegidas), len(paginas)


def corregir_ocr(texto: str) -> str:
    """Arregla errores tipicos del OCR en datos que tienen formato fijo (numeros de recibo de inmigracion)."""
    def recibo(m):
        pre, num = m.group(1), m.group(2)
        if not any(ch.isalpha() for ch in pre) and not any(ch.isalpha() for ch in num):
            return m.group(0)  # 13 digitos: no es un recibo (telefono, cuenta...)
        pre2 = pre.translate(_A_LETRA)
        num2 = num.translate(_A_DIGITO)
        if pre2.isalpha() and num2.isdigit() and sum(ch.isalpha() for ch in pre) >= 1:
            return pre2 + num2
        return m.group(0)
    return _RECIBO.sub(recibo, texto)


def ocr(imagen) -> str:
    """Texto de una imagen (PIL o bytes) con OCR local. Lineas en orden de lectura (arriba-abajo, izq-der)."""
    if _motor_ocr() is None:
        return ""
    try:
        import numpy as np
        from PIL import Image
        if isinstance(imagen, (bytes, bytearray)):
            imagen = Image.open(io.BytesIO(imagen))
        imagen = imagen.convert("RGB")
        if max(imagen.size) > 3000:
            imagen.thumbnail((3000, 3000))
        res, _ = pasar_ocr(np.array(imagen)) or (None, None)
    except Exception:
        return ""
    if not res:
        return ""
    cajas = []
    for caja, texto, conf in res:
        if float(conf) < 0.5 or not str(texto).strip():
            continue
        ys = [p[1] for p in caja]
        xs = [p[0] for p in caja]
        cajas.append((min(ys), max(ys), min(xs), str(texto).strip()))
    # agrupa en renglones: cajas cuyo centro vertical cae dentro del mismo renglon
    cajas.sort(key=lambda c: (c[0] + c[1]) / 2)
    renglones: list[list] = []
    for c in cajas:
        centro = (c[0] + c[1]) / 2
        if renglones and abs(centro - renglones[-1][0]) <= max(8.0, (c[1] - c[0]) * 0.6):
            renglones[-1][1].append(c)
        else:
            renglones.append([centro, [c]])
    return corregir_ocr("\n".join("  ".join(c[3] for c in sorted(r[1], key=lambda c: c[2])) for r in renglones))


_POOL = None
_USO = {"ultimo": 0.0}


def _vigilar_padre(pid: int):
    """Dentro del proceso aparte: si el cerebro que lo lanzo ya no existe (se reinicio), se cierra solo. Antes
    quedaban procesos huerfanos de 1-2 GB despues de cada reinicio."""
    import os
    import threading
    import time as _t

    def mirar():
        while True:
            _t.sleep(10)
            try:
                import psutil
                vivo = psutil.pid_exists(pid)
            except Exception:
                vivo = True
            if not vivo:
                os._exit(0)
    threading.Thread(target=mirar, daemon=True).start()


def _cerrar_si_ocioso():
    """El proceso aparte (con el OCR cargado ocupa 1-2 GB) se cierra a los 5 min sin leer nada."""
    import time as _t
    if _POOL is not None and _t.monotonic() - _USO["ultimo"] >= 290:
        cerrar()


def cerrar():
    """El proceso aparte termina con Halo: sin esto quedaba suelto (o se quejaba al salir)."""
    global _POOL
    p, _POOL = _POOL, None
    if p is not None:
        with contextlib.suppress(Exception):
            p.shutdown(wait=False, cancel_futures=True)


atexit.register(cerrar)


async def leer_aparte(nombre: str, datos: bytes, completo: bool = False, paginas_ocr: int | None = None
                      ) -> tuple[str, bytes | None]:
    """Como leer(), pero en otro proceso: leer un PDF grande (Python puro) en un hilo dejaba trabado al cerebro
    varios segundos (nada mas respondia, ni la llamada). Si el proceso aparte falla, se lee en un hilo."""
    import asyncio
    import concurrent.futures
    import multiprocessing
    global _POOL
    try:
        import os
        import time as _t
        if _POOL is None:
            _POOL = concurrent.futures.ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"),
                                                           initializer=_vigilar_padre, initargs=(os.getpid(),))
        _USO["ultimo"] = _t.monotonic()
        bucle = asyncio.get_running_loop()
        try:
            return await bucle.run_in_executor(_POOL, leer, nombre, datos, completo, paginas_ocr)
        finally:
            _USO["ultimo"] = _t.monotonic()
            bucle.call_later(300, _cerrar_si_ocioso)
    except ValueError:
        raise
    except Exception:
        cerrar()
        return await asyncio.to_thread(leer, nombre, datos, completo, paginas_ocr)


def leer(nombre: str, datos: bytes, completo: bool = False, paginas_ocr: int | None = None
         ) -> tuple[str, bytes | None]:
    """Devuelve (texto, imagen). Fotos y PDF escaneados se leen con OCR; la imagen (primeras paginas) tambien
    se devuelve para que un modelo que ve pueda mirarla. completo=True lee el documento entero (de fondo)."""
    ext = Path(nombre).suffix.lower()
    if ext in EXT_IMAGEN:
        texto = ocr(datos)
        return (f"{AVISO_OCR}\n{texto}" if texto.strip() else ""), datos
    if ext == ".pdf":
        return _leer_pdf(datos, completo, paginas_ocr)
    if ext == ".docx":
        return _leer_docx(datos), None
    if ext in (".xlsx", ".xlsm"):
        return _leer_xlsx(datos), None
    if ext == ".zip":
        return _leer_zip(datos), None
    if ext in EXT_TEXTO or not ext:
        for cod in ("utf-8", "utf-16", "latin-1"):
            try:
                return datos.decode(cod)[:MAX_TEXTO], None
            except UnicodeDecodeError:
                continue
    raise ValueError(f"No se leer archivos {ext or 'sin extension'} (si: PDF, Word, Excel, texto, fotos o .zip de Google Keep).")


def _leer_zip(datos: bytes) -> str:
    """Un .zip: si es una exportacion de Google (Takeout) con Keep, cada nota es una pagina (titulo, fecha,
    etiquetas, texto y listas); si no, los archivos de texto que traiga."""
    import json
    import zipfile
    from datetime import datetime
    try:
        z = zipfile.ZipFile(io.BytesIO(datos))
    except zipfile.BadZipFile:
        raise ValueError("el .zip esta danado")
    notas, otros = [], []
    for info in z.infolist()[:5000]:
        n = info.filename
        if info.file_size > 20 * 1024 * 1024 or info.is_dir():
            continue
        if "/Keep/" in f"/{n}" and n.endswith(".json"):
            try:
                d = json.loads(z.read(n).decode("utf-8", "replace"))
            except ValueError:
                continue
            if d.get("isTrashed"):
                continue
            cuando = d.get("userEditedTimestampUsec") or d.get("createdTimestampUsec") or 0
            fecha = datetime.fromtimestamp(int(cuando) / 1e6).strftime("%d/%m/%Y") if cuando else ""
            lista = "\n".join(("[x] " if i.get("isChecked") else "[ ] ") + str(i.get("text", ""))
                              for i in d.get("listContent") or [])
            etiquetas = ", ".join(x.get("name", "") for x in d.get("labels") or [])
            texto = "\n".join(x for x in (d.get("textContent", ""), lista) if x).strip()
            if texto or d.get("title"):
                notas.append((cuando, f"Nota de Google Keep: {d.get('title') or '(sin titulo)'}"
                                      f"{' — ' + fecha if fecha else ''}{' — etiquetas: ' + etiquetas if etiquetas else ''}"
                                      f"{' — archivada' if d.get('isArchived') else ''}\n{texto}"))
        elif Path(n).suffix.lower() in EXT_TEXTO and not n.endswith(".json") and "/Keep/" not in f"/{n}":
            otros.append(f"Archivo {n}:\n" + z.read(n).decode("utf-8", "replace")[:20000])
    notas.sort(key=lambda x: -int(x[0] or 0))  # las mas nuevas primero
    paginas = [x for _, x in notas] + otros
    if not paginas:
        raise ValueError("el .zip no trae notas de Keep ni archivos de texto que pueda leer")
    return "\n\n".join(f"--- Pagina {i} ---\n{p}" for i, p in enumerate(paginas, 1))[:MAX_TEXTO_COMPLETO]


def _leer_pdf(datos: bytes, completo: bool = False, paginas_ocr: int | None = None) -> tuple[str, bytes | None]:
    from pypdf import PdfReader
    lector = PdfReader(io.BytesIO(datos))
    max_texto = MAX_TEXTO_COMPLETO if completo else MAX_TEXTO
    max_ocr = paginas_ocr if paginas_ocr is not None else (MAX_PAGINAS_COMPLETO if completo else MAX_PAGINAS_OCR)
    paginas = []
    for i, pag in enumerate(lector.pages):
        try:
            paginas.append(f"--- Pagina {i + 1} ---\n{(pag.extract_text() or '').strip()}")
        except Exception:
            paginas.append(f"--- Pagina {i + 1} --- (no se pudo leer)")
        if sum(len(p) for p in paginas) > max_texto:
            paginas.append(f"{SIGUE}; se leyo solo el principio)")
            break
    # paginas escaneadas (casi sin texto): se leen con OCR en esta PC, todas (hasta MAX_PAGINAS_OCR)
    vacias = [i for i, p in enumerate(paginas[:len(lector.pages)])
              if p.startswith("--- Pagina") and len((p.split("\n", 1)[1] if "\n" in p else "").strip()) < 40]
    imagen = None
    if vacias:
        hubo_ocr = False
        try:
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(datos)
            for i in vacias[:max_ocr]:
                t = ocr(doc[i].render(scale=3.0).to_pil())  # mas resolucion = menos errores
                if t.strip():
                    paginas[i] = f"--- Pagina {i + 1} (OCR) ---\n{t}"
                    hubo_ocr = True
            if len(vacias) > max_ocr:
                paginas.append(f"{SIGUE}: se leyeron con OCR las primeras {max_ocr} paginas escaneadas de "
                               f"{len(lector.pages)})")
        except Exception:
            pass
        if hubo_ocr:
            paginas.insert(0, AVISO_OCR)
        imagen = pdf_a_imagen(datos)  # ademas, para que un modelo que ve lo mire
    texto = "\n\n".join(paginas)
    util = len(re.sub(r"--- Pagina \d+[^\n]*---|\s", "", texto.replace(AVISO_OCR, "")))
    return (texto[:max_texto] if util else ""), imagen


def pdf_a_imagen(datos: bytes, paginas: int = 2) -> bytes | None:
    """Primeras paginas de un PDF como una sola imagen JPG (una debajo de la otra)."""
    try:
        import pypdfium2 as pdfium
        from PIL import Image
        doc = pdfium.PdfDocument(datos)
        imgs = []
        for i in range(min(paginas, len(doc))):
            img = doc[i].render(scale=1.6).to_pil().convert("RGB")
            img.thumbnail((1400, 1800))
            imgs.append(img)
        if not imgs:
            return None
        ancho = max(i.width for i in imgs)
        total = Image.new("RGB", (ancho, sum(i.height for i in imgs)), "white")
        y = 0
        for i in imgs:
            total.paste(i, (0, y))
            y += i.height
        salida = io.BytesIO()
        total.save(salida, "JPEG", quality=85)
        return salida.getvalue()
    except Exception:
        return None


def _leer_docx(datos: bytes) -> str:
    import docx
    d = docx.Document(io.BytesIO(datos))
    partes = [p.text for p in d.paragraphs if p.text.strip()]
    for t in d.tables:
        for fila in t.rows:
            partes.append(" | ".join(c.text.strip() for c in fila.cells))
    return "\n".join(partes)[:MAX_TEXTO]


def _leer_xlsx(datos: bytes) -> str:
    import openpyxl
    libro = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    partes = []
    for hoja in libro.worksheets:
        partes.append(f"--- Hoja {hoja.title} ---")
        for n, fila in enumerate(hoja.iter_rows(values_only=True)):
            if n >= 300:
                partes.append("(... mas filas)")
                break
            if any(v is not None for v in fila):
                partes.append(" | ".join("" if v is None else str(v) for v in fila))
    return "\n".join(partes)[:MAX_TEXTO]


# ---------------------------------------------------------------------------- markdown sencillo
def _bloques(md: str) -> list[tuple[str, object]]:
    """[(tipo, contenido)]: h1/h2/h3, p, li, ol, tabla (lista de filas), hr."""
    md = re.sub(r"^```\w*\s*$", "", md, flags=re.M)  # el modelo a veces lo envuelve en ```markdown
    lineas = md.replace("\r\n", "\n").split("\n")
    bloques: list[tuple[str, object]] = []
    parrafo: list[str] = []
    tabla: list[list[str]] = []

    def cerrar():
        nonlocal parrafo, tabla
        if parrafo:
            bloques.append(("p", " ".join(parrafo)))
            parrafo = []
        if tabla:
            bloques.append(("tabla", tabla))
            tabla = []

    for linea in lineas:
        s = linea.strip()
        if s.startswith("|") and s.endswith("|") and len(s) > 1:
            if parrafo:
                bloques.append(("p", " ".join(parrafo)))
                parrafo = []
            celdas = [c.strip() for c in s.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in celdas if c):  # la fila |---|---|
                tabla.append(celdas)
            continue
        if tabla:
            bloques.append(("tabla", tabla))
            tabla = []
        if not s:
            cerrar()
            continue
        m = re.match(r"^(#{1,3})\s+(.*)", s)
        if m:
            cerrar()
            bloques.append((f"h{len(m.group(1))}", m.group(2).strip()))
        elif re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", s):
            cerrar()
            bloques.append(("hr", ""))
        elif re.match(r"^[-*•]\s+", s):
            cerrar()
            bloques.append(("li", re.sub(r"^[-*•]\s+", "", s)))
        elif re.match(r"^\d+[.)]\s+", s):
            cerrar()
            bloques.append(("ol", s))
        else:
            parrafo.append(s)
    cerrar()
    return bloques


def titulo_de(md: str, por_defecto: str = "Documento") -> str:
    for tipo, cont in _bloques(md):
        if tipo in ("h1", "h2"):
            return re.sub(r"[*_`]", "", str(cont)).strip()[:80] or por_defecto
    return por_defecto


def limpiar_respuesta(md: str) -> str:
    """Quita frases de introduccion del modelo ("Aqui tienes el documento:") antes del primer titulo."""
    lineas = md.strip().split("\n")
    for i, l in enumerate(lineas[:4]):
        if l.strip().startswith("#"):
            return "\n".join(lineas[i:]).strip()
    return md.strip()


def _runs(texto: str) -> list[tuple[str, bool, bool]]:
    """'hola **negrita** y *cursiva*' -> [(texto, negrita, cursiva)]"""
    partes = re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)", texto)
    out = []
    for p in partes:
        if not p:
            continue
        if p.startswith("**") and p.endswith("**") and len(p) > 4:
            out.append((p[2:-2], True, False))
        elif p.startswith("*") and p.endswith("*") and len(p) > 2:
            out.append((p[1:-1], False, True))
        elif p.startswith("`") and p.endswith("`"):
            out.append((p[1:-1], False, False))
        else:
            out.append((p, False, False))
    return out


# ---------------------------------------------------------------------------- crear archivos
def crear(md: str, formato: str, carpeta: Path, titulo: str | None = None) -> Path:
    md = limpiar_respuesta(md)
    titulo = titulo or titulo_de(md)
    carpeta.mkdir(parents=True, exist_ok=True)
    base = f"{time.strftime('%Y-%m-%d')}-{nombre_seguro(titulo)}"
    ruta = carpeta / f"{base}.{formato}"
    n = 2
    while ruta.exists():
        ruta = carpeta / f"{base}-{n}.{formato}"
        n += 1
    datos = crear_docx(md) if formato == "docx" else crear_pdf(md, titulo)
    ruta.write_bytes(datos)
    return ruta


def crear_docx(md: str) -> bytes:
    import docx
    from docx.shared import Pt
    d = docx.Document()
    estilo = d.styles["Normal"]
    estilo.font.name = "Calibri"
    estilo.font.size = Pt(11)

    def escribir(par, texto):
        for t, b, i in _runs(texto):
            r = par.add_run(t)
            r.bold, r.italic = b, i

    for tipo, cont in _bloques(md):
        if tipo in ("h1", "h2", "h3"):
            d.add_heading(re.sub(r"[*_`]", "", str(cont)), level={"h1": 0, "h2": 1, "h3": 2}[tipo])
        elif tipo == "p":
            escribir(d.add_paragraph(), str(cont))
        elif tipo == "li":
            escribir(d.add_paragraph(style="List Bullet"), str(cont))
        elif tipo == "ol":
            escribir(d.add_paragraph(style="List Number"), re.sub(r"^\d+[.)]\s+", "", str(cont)))
        elif tipo == "hr":
            d.add_paragraph()
        elif tipo == "tabla":
            filas = cont  # type: ignore[assignment]
            cols = max(len(f) for f in filas)
            t = d.add_table(rows=0, cols=cols)
            t.style = "Table Grid"
            for n, fila in enumerate(filas):
                celdas = t.add_row().cells
                for j in range(cols):
                    txt = fila[j] if j < len(fila) else ""
                    par = celdas[j].paragraphs[0]
                    for tt, b, i in _runs(txt):
                        r = par.add_run(re.sub(r"\*\*", "", tt))
                        r.bold = b or n == 0
                        r.italic = i
            d.add_paragraph()
    salida = io.BytesIO()
    d.save(salida)
    return salida.getvalue()


_FUENTES = [  # con acentos y simbolos; en Windows siempre esta Arial
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/ariali.ttf",
     "C:/Windows/Fonts/arialbi.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf"),
]
_LATIN1 = {"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u2013": "-", "\u2014": "-",
           "\u2026": "...", "\u2022": "-", "\u00a0": " "}


def crear_pdf(md: str, titulo: str = "Documento") -> bytes:
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    pdf = FPDF(format="Letter")
    pdf.set_margins(20, 18, 20)
    pdf.set_auto_page_break(True, 18)
    pdf.set_title(titulo)
    fuente = "helvetica"
    for normal, negrita, cursiva, ambas in _FUENTES:
        if Path(normal).exists() and Path(negrita).exists():
            pdf.add_font("Texto", "", normal)
            pdf.add_font("Texto", "B", negrita)
            pdf.add_font("Texto", "I", cursiva if Path(cursiva).exists() else normal)
            pdf.add_font("Texto", "BI", ambas if Path(ambas).exists() else negrita)
            fuente = "Texto"
            break

    def t(s: str) -> str:
        if fuente != "helvetica":
            return s
        for a, b in _LATIN1.items():
            s = s.replace(a, b)
        return s.encode("latin-1", "replace").decode("latin-1")

    def md_fpdf(s: str) -> str:  # fpdf usa **negrita** y __cursiva__
        s = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"__\1__", s)
        return t(s.replace("`", ""))

    pdf.add_page()
    ancho = pdf.epw
    for tipo, cont in _bloques(md):
        if tipo in ("h1", "h2", "h3"):
            tam = {"h1": 18, "h2": 14, "h3": 12}[tipo]
            pdf.ln(2 if tipo != "h1" else 0)
            pdf.set_font(fuente, "B", tam)
            pdf.multi_cell(ancho, tam * 0.55, t(re.sub(r"[*_`]", "", str(cont))), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif tipo in ("p", "li", "ol"):
            pdf.set_font(fuente, "", 11)
            texto = str(cont)
            if tipo == "li":
                pdf.set_x(pdf.l_margin + 4)
                pdf.multi_cell(ancho - 4, 6, md_fpdf("- " + texto), markdown=True, new_x="LMARGIN", new_y="NEXT")
            else:
                pdf.multi_cell(ancho, 6, md_fpdf(texto), markdown=True, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1 if tipo != "p" else 2)
        elif tipo == "hr":
            pdf.ln(2)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + ancho, pdf.get_y())
            pdf.ln(3)
        elif tipo == "tabla":
            filas = [[t(re.sub(r"\*\*|`", "", c)) for c in f] for f in cont]  # type: ignore[union-attr]
            cols = max(len(f) for f in filas)
            filas = [f + [""] * (cols - len(f)) for f in filas]
            pdf.set_font(fuente, "", 10)
            with pdf.table(headings_style=FontFace(emphasis="BOLD"), line_height=5.5, padding=1.5) as tabla:
                for f in filas:
                    r = tabla.row()
                    for c in f:
                        r.cell(c)
            pdf.ln(3)
    return bytes(pdf.output())

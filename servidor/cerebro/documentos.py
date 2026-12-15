"""Documentos: entender lo que subes (PDF, Word, Excel, texto) y crear PDF o Word cuando lo pides.

- Leer: se saca el texto. Un PDF escaneado (sin texto) se convierte en imagen para que el modelo lo "vea".
- Crear: el modelo escribe el documento en markdown sencillo (# titulos, listas, tablas |...|, **negritas**)
  y aqui se convierte en .pdf o .docx. Asi funciona con cualquier modelo, incluido Claude Pro.
- Los archivos quedan en ~/HaloStack/documentos (creados) y ~/HaloStack/adjuntos (los que subes).
"""
from __future__ import annotations

import io
import re
import time
import unicodedata
from pathlib import Path

MAX_TEXTO = 60_000  # caracteres de un adjunto que se le pasan al modelo
EXT_IMAGEN = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic"}
EXT_TEXTO = {".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm", ".log", ".tsv"}

# "hazme un pdf...", "en word", "genera un documento .docx"
PIDE_PDF = re.compile(r"\b(pdf)\b", re.I)
PIDE_WORD = re.compile(r"\b(word|docx|\.docx|documento de word)\b", re.I)
PIDE_CREAR = re.compile(r"\b(haz|hazme|crea|creame|genera|generame|prepara|preparame|redacta|redactame|escribe|"
                        r"escribeme|pasa|pasalo|pasame|convierte|conviertelo|exporta|exportalo|dame|quiero|necesito|"
                        r"guarda|guardalo|ponlo|en)\b", re.I)


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def formato_pedido(pregunta: str) -> str | None:
    """'pdf' o 'docx' si la pregunta pide crear un archivo; si no, None."""
    p = _plano(pregunta)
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
def leer(nombre: str, datos: bytes) -> tuple[str, bytes | None]:
    """Devuelve (texto, imagen). La imagen es para PDFs escaneados (primera pagina) o fotos."""
    ext = Path(nombre).suffix.lower()
    if ext in EXT_IMAGEN:
        return "", datos
    if ext == ".pdf":
        return _leer_pdf(datos)
    if ext == ".docx":
        return _leer_docx(datos), None
    if ext in (".xlsx", ".xlsm"):
        return _leer_xlsx(datos), None
    if ext in EXT_TEXTO or not ext:
        for cod in ("utf-8", "utf-16", "latin-1"):
            try:
                return datos.decode(cod)[:MAX_TEXTO], None
            except UnicodeDecodeError:
                continue
    raise ValueError(f"No se leer archivos {ext or 'sin extension'} (si: PDF, Word, Excel, texto o fotos).")


def _leer_pdf(datos: bytes) -> tuple[str, bytes | None]:
    from pypdf import PdfReader
    lector = PdfReader(io.BytesIO(datos))
    paginas = []
    for i, pag in enumerate(lector.pages):
        try:
            paginas.append(f"--- Pagina {i + 1} ---\n{(pag.extract_text() or '').strip()}")
        except Exception:
            paginas.append(f"--- Pagina {i + 1} --- (no se pudo leer)")
        if sum(len(p) for p in paginas) > MAX_TEXTO:
            paginas.append("(... el documento sigue; se leyo solo el principio)")
            break
    texto = "\n\n".join(paginas)
    util = len(re.sub(r"--- Pagina \d+ ---|\s", "", texto))
    if util < 40 * max(1, min(len(lector.pages), 3)):  # escaneado: se "ve" como imagen
        return texto if util else "", pdf_a_imagen(datos)
    return texto[:MAX_TEXTO], None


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

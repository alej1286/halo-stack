"""Grafo de conocimiento: la otra mitad de la memoria.

Los vectores son buenos para "algo parecido a esto" (temas, frases, resumenes de dias).
El grafo es bueno para lo exacto y lo encadenado: quien es quien, donde vive, en que
trabaja, y saltos de varios pasos ("¿donde vive el hermano de mi esposa?").

- entidades: personas, lugares, organizaciones, mascotas, objetos, eventos, temas.
- relaciones: (origen) -tipo-> (destino), cada una con el recuerdo que la origino.
- menciones: que recuerdos hablan de que entidad (une el grafo con los vectores).

Las entidades y relaciones las saca el modelo local en segundo plano, cuando no estas
preguntando nada. Todo vive en la misma base SQLite (un solo archivo).
"""
from __future__ import annotations

import contextlib

import json
import logging
import re
import time
import unicodedata

ESQUEMA = """
CREATE TABLE IF NOT EXISTS entidades (
    id INTEGER PRIMARY KEY,
    clave TEXT NOT NULL UNIQUE,         -- nombre normalizado (sin acentos ni mayusculas)
    nombre TEXT NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'otro',
    creado REAL NOT NULL,
    usado REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS relaciones (
    id INTEGER PRIMARY KEY,
    origen INTEGER NOT NULL,
    tipo TEXT NOT NULL,
    destino INTEGER NOT NULL,
    recuerdo INTEGER NOT NULL,          -- de que recuerdo salio (si se borra el recuerdo, se va)
    creado REAL NOT NULL,
    UNIQUE (origen, tipo, destino, recuerdo)
);
CREATE INDEX IF NOT EXISTS rel_origen ON relaciones(origen);
CREATE INDEX IF NOT EXISTS rel_destino ON relaciones(destino);
CREATE INDEX IF NOT EXISTS rel_recuerdo ON relaciones(recuerdo);
CREATE TABLE IF NOT EXISTS menciones (
    recuerdo INTEGER NOT NULL,
    entidad INTEGER NOT NULL,
    PRIMARY KEY (recuerdo, entidad)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS men_entidad ON menciones(entidad);
CREATE TABLE IF NOT EXISTS relaciones_descartadas (  -- el usuario aprobo quitarla: no se vuelve a crear
    a INTEGER NOT NULL,                 -- las dos entidades (a < b, sin importar la direccion)
    b INTEGER NOT NULL,
    recuerdo INTEGER NOT NULL,          -- con ese recuerdo de evidencia
    creado REAL NOT NULL,
    PRIMARY KEY (a, b, recuerdo)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS dudas (        -- un nombre que puede ser de dos personas (el usuario y su hijo...)
    recuerdo INTEGER NOT NULL,
    nombre TEXT NOT NULL,
    candidatos TEXT NOT NULL,             -- JSON: ["usuario", "hijo"]
    decision TEXT,                        -- a quien se refiere, cuando se averiguo (o "no_se")
    creado REAL NOT NULL,
    PRIMARY KEY (recuerdo, nombre)
);
CREATE TRIGGER IF NOT EXISTS dudas_au AFTER UPDATE OF texto ON recuerdos BEGIN
    DELETE FROM dudas WHERE recuerdo = old.id; END;
CREATE TRIGGER IF NOT EXISTS dudas_ad AFTER DELETE ON recuerdos BEGIN
    DELETE FROM dudas WHERE recuerdo = old.id; END;
CREATE TRIGGER IF NOT EXISTS g_ad AFTER DELETE ON recuerdos BEGIN
    DELETE FROM menciones WHERE recuerdo = old.id;
    DELETE FROM relaciones WHERE recuerdo = old.id; END;
CREATE TRIGGER IF NOT EXISTS g_au AFTER UPDATE OF texto ON recuerdos BEGIN
    DELETE FROM menciones WHERE recuerdo = old.id;
    DELETE FROM relaciones WHERE recuerdo = old.id;
    UPDATE recuerdos SET enlazado = 0 WHERE id = new.id; END;
"""

log = logging.getLogger("cerebro")

TIPOS = ("persona", "lugar", "organizacion", "mascota", "objeto", "evento", "tema", "documento", "norma",
         "medicamento", "cuenta", "otro")

# ---- fase 3: vocabulario cerrado de relaciones. El tipo libre que diga el modelo se guarda en "etiqueta" (no se
# pierde el matiz) y la relacion queda con uno de estos tipos; "relacionado_con" solo si ninguno encaja.
CANONICOS = {
    "esposa_de", "esposo_de", "pareja_de", "fue_esposa_de", "fue_esposo_de", "hijo_de", "hija_de", "padre_de",
    "madre_de", "hermano_de", "hermana_de", "pariente_de",
    "medico_de", "seguro_medico_de",
    "trabaja_en", "trabajo_en", "trabaja_como", "trabajo_como", "jefe_de", "cliente_de", "abogado_de", "abogada_de",
    "fue_abogado_de", "fue_abogada_de", "paralegal_de", "fue_paralegal_de",
    "vive_en", "vivio_en", "nacio_en", "ubicado_en", "estuvo_en", "arrendador_de", "estudia_en", "estudio_en",
    "documento_de", "tramite_de", "emitido_por", "presento", "enviado_a", "recibio", "firmado_por",
    "pago_a", "envio_dinero_a", "tiene_cuenta_en",
    "tiene", "tiene_carro", "tuvo_carro", "tiene_mascota", "es_parte_de", "contacto_de", "compra_en", "le_gusta",
    "participo_en", "consulto_datos_de", "relacionado_con"}
# tipos viejos con otro nombre que ya se usaban (doctor_de, pediatra_de... siguen siendo validos como medico_de)
_SINONIMOS = {"doctor_de": "medico_de", "doctora_de": "medico_de", "pediatra_de": "medico_de",
              "medica_de": "medico_de", "medica_de_cabecera": "medico_de", "especialista_de": "medico_de",
              "jefa_de": "jefe_de",
              "casado_con": "esposo_de", "casada_con": "esposa_de", "trabaja_para": "trabaja_en",
              "trabajo_para": "trabajo_en", "residencia_en": "vive_en", "reside_en": "vive_en",
              "estudiante_de": "estudia_en"}
_REGLAS_CANON = [  # en orden: la primera que encaja
    (r"^(es_|fue_)?(esposa|esposo|pareja|hijo|hija|padre|madre|hermano|hermana)_de$", None),
    (r"suegr|prim[oa]_|tio_|tia_|sobrin|abuel|cunad|pariente", "pariente_de"),
    (r"^(pediatra|medic[oa]|doctor|doctora|enfermer[oa]|especialista)_en$", "trabaja_en"),  # "pediatra_en Clinica"
    (r"medic|doctor|pediatra|especialista|cabecera", "medico_de"),
    (r"seguro|cobertura", "seguro_medico_de"),
    (r"^fue_(abogad|represent)", "fue_abogado_de"),
    (r"abogad|represent", "abogado_de"),
    (r"paralegal", "paralegal_de"),
    (r"^(jefe|jefa|presidente)", "jefe_de"),
    (r"^trabajo_como", "trabajo_como"), (r"^trabaja_como", "trabaja_como"),
    (r"^trabajo_(en|para)|^fue_empleado", "trabajo_en"),
    (r"^(trabaja|es_empleado|empleado|contratado_por)", "trabaja_en"),
    (r"cliente", "cliente_de"),
    (r"^(vivio|alojo)", "vivio_en"),
    (r"^(vive|vivir|reside|domicilio|tiene_direccion|direccion)", "vive_en"),
    (r"nacio|nacimiento", "nacio_en"),
    (r"arrendador|inquilino", "arrendador_de"),
    (r"^(estudio_en|graduo|graduacion|titulo_de)", "estudio_en"),
    (r"^estudi|inscrito_en", "estudia_en"),
    (r"envio_dinero|deposito", "envio_dinero_a"),
    (r"cuenta|banco|ahorros|tarjeta", "tiene_cuenta_en"),
    (r"carro", "tiene_carro"),
    (r"mascota", "tiene_mascota"),
    (r"^(pag|tuvo_gasto|recibio_pago|documenta_pago|cobro)", "pago_a"),
    (r"firm", "firmado_por"),
    (r"emitido|emitio|preparado_por|regulado_por|notificado_por|cerrado_por|reparado_por|recibido_por", "emitido_por"),
    (r"tramite|solicit|caso_de|aplic|aprob|en_revision|determino", "tramite_de"),
    (r"documento|documenta|contiene|certifica|indico|indica|identifica|declaro|anot|^de$|captura|estado_de", "documento_de"),
    (r"^present|^ante|entrego", "presento"),
    (r"enviado|dirigid|avisos|envio|notific|informo|refirio|cita_a", "enviado_a"),
    (r"^recib", "recibio"),
    (r"ubicad|^esta_en$|^estan_en$|^es_en$|celebra_en|ocurrio_en|^en$|registrado_en", "ubicado_en"),
    (r"estuvo|estaba|paso_por|viaj|asisti|asiste", "estuvo_en"),
    (r"compra", "compra_en"),
    (r"gusta|quiere|desea", "le_gusta"),
    (r"parte_de|pertenece|miembro|vinculado", "es_parte_de"),
    (r"contacto|consulta_con", "contacto_de"),
    (r"particip|^celebra", "participo_en"),
    (r"^(tiene|tuvo|usa|uso|toma|duen|propiet|guarda)", "tiene"),
    (r"^consult", "consulto_datos_de"), (r"se_caso_con", "pareja_de"), (r"se_caso_en", "participo_en"),
    (r"^contrato$", "tramite_de"), (r"realizo_", "participo_en"), (r"responsable_de", "jefe_de"),
]


def canon_relacion(tipo: str) -> tuple[str, str | None]:
    """(tipo canonico, etiqueta original si era otro). Ej.: "es_esposa_de" -> ("esposa_de", "es_esposa_de")."""
    t = "_".join(normalizar(tipo or "").split())[:40] or "relacionado_con"
    if t in CANONICOS:
        return t, None
    if t in _SINONIMOS:
        return _SINONIMOS[t], t
    for patron, destino in _REGLAS_CANON:
        m = re.search(patron, t)
        if m:
            if destino is None:  # familia con "es_"/"fue_" delante
                base = f"{m.group(2)}_de"
                destino = f"fue_{base}" if m.group(1) == "fue_" and f"fue_{base}" in CANONICOS else base
            return destino, t
    return "relacionado_con", t


_DOC = re.compile(r"\b(?:[inwg]|ds|ar|ss)-?\d{1,4}\b|formulario|\bform\b|certificad|carta\b|contrato|pasaporte|licencia|"
                  r"recibo|factura|estado de cuenta|declaraci|solicitud|aplicaci|\bpdf\b|documento|\bacta\b|p[oó]liza|"
                  r"permiso|1099|transcript|diploma|t[ií]tulo|expediente|notice|aviso|certificaci|escrito|respuesta a|"
                  r"acuerdo de|transcripci|autorizaci[oó]n|\.txt\b|\.pdf\b|b[uú]squeda de", re.I)
_NORMA = re.compile(r"\bley\b|art[ií]culo|\bina\b|secci[oó]n|\bcfr\b|\busc\b|c[oó]digo|reglamento|decreto|\bact\b", re.I)
_MEDICAMENTO = re.compile(r"\b\d+\s?mg\b|\bgotas\b|tableta|c[aá]psula|\bcrema\b|jarabe|colirio|pastilla|"
                          r"medicamento|\breceta\b|prescripci|inyecci", re.I)
_CUENTA = re.compile(r"\bcuenta\b|checking|savings|ahorro|tarjeta de cr[eé]dito|tarjeta de d[eé]bito|terminada en|"
                     r"\.{2,3}\s?\d{4}\b|…\s?\d{4}\b|^tarjeta( \w+)?$", re.I)


_EMAIL = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
_RANGO = re.compile(r"^(?i:sargento|sgto|oficial|agente|teniente|capit[aá]n|detective|dr|dra|doctor|doctora|lic|"
                    r"licenciad[oa]|ing|prof|profesor|profesora|sr|sra|srta)\.?\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+")
_MARCA_CARRO = re.compile(r"^(toyota|honda|ford|chevrolet|chevy|nissan|hyundai|kia|mazda|tesla|bmw|mercedes|audi|"
                          r"volkswagen|vw|jeep|dodge|gmc|subaru|lexus|acura|mitsubishi|buick|cadillac)\b", re.I)
# un codigo de tramite o de servicio: letras y 6+ cifras juntas, o varias partes con guiones y cifras
_CODIGO = re.compile(r"\b(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z\d]{8,}\b|\b[A-Z]{2,}(-[A-Z\d]+){2,}\b|"
                     r"\b(request|item|ticket|caso|case|n[uú]mero)\b.*\d{5,}", re.I)
_BANCO_NUM = re.compile(r"\b(?i:bank|banco|credit union)\b.*\b\d{4}\b|^(?i:tarjeta)\s+[A-ZÁÉÍÓÚÑ]")
_CERTIFICACION = re.compile(r"\bcertifi|\bcurso\b|\bcourse\b|bachelor|master'?s?\b|licenciatura|doctorado", re.I)


_PREGUNTA_VACIAS = {"donde", "queda", "cual", "cuales", "como", "cuando", "quien", "quienes", "cuanto", "cuantos",
                    "cuanta", "esta", "estan", "tengo", "tiene", "tienen", "hay", "para", "sobre", "dime", "sabes",
                    "eres", "puedes", "favor", "decir", "dice", "llama", "llamo"}


def memoria_contesta(pregunta: str, textos: list[str]) -> bool:
    """Algun recuerdo tiene las palabras de lo que se pregunta ("oficina" y "trabajo" en "El usuario trabaja en
    Acme, cuya oficina esta en..."): la respuesta ya esta en la memoria aunque la similitud de vectores sea baja."""
    claves = {w[:5] for w in normalizar(pregunta).split() if len(w) >= 4 and w not in _VACIAS
              and w not in _PREGUNTA_VACIAS}
    if not claves:
        return False
    hace_falta = min(2, len(claves))
    for t in textos:
        raices = {w[:5] for w in normalizar(t).split() if len(w) >= 4}
        if len(claves & raices) >= hace_falta:
            return True
    return False


def tipo_para_otro(nombre: str) -> str | None:
    """Lo que el modelo dejo sin tipo ("otro"), por la forma del nombre (reglas generales, no de casos): un correo
    es una cuenta, "Sargento Perez" una persona, una direccion un lugar, un carro un objeto, un codigo de tramite o
    un titulo un documento, un concepto en minusculas ("familia", "transferencia") un tema."""
    n = (nombre or "").strip()
    if not n:
        return None
    if (t := tipo_por_nombre(n) or tipo_por_nombre(n.replace("_", " "))):  # "carta_de_x" es "carta de x"
        return t
    if _EMAIL.match(n):
        return "cuenta"
    if clave_direccion(sin_prefijo_lugar(n)):
        return "lugar"
    if _RANGO.match(n):
        return "persona"
    if _MARCA_CARRO.match(n):
        return "objeto"
    if _BANCO_NUM.search(n):
        return "cuenta"
    if _CODIGO.search(n) or _CERTIFICACION.search(n) or ("_" in n and re.search(r"\d", n)):
        return "documento"
    plano = n.replace("_", " ")
    if plano == plano.lower() and not re.search(r"\d", plano) and 1 <= len(plano.split()) <= 4:
        return "tema"  # un concepto o una etiqueta del modelo, no un nombre propio
    return None


def tipo_por_nombre(nombre: str) -> str | None:
    """Tipo de entidad por el nombre, para lo que el modelo dejo en "otro": un formulario es un documento, una ley es
    una norma, unas gotas son un medicamento, "cuenta ...2979" es una cuenta. None si no se sabe."""
    n = nombre or ""
    if _CUENTA.search(n):
        return "cuenta"
    if _NORMA.search(n):
        return "norma"
    if _MEDICAMENTO.search(n):
        return "medicamento"
    if _DOC.search(n):
        return "documento"
    return None
USUARIO = "usuario"

PROMPT_ENLAZAR = """Extrae las entidades y relaciones de este recuerdo del usuario.
Entidades: personas, lugares, organizaciones, mascotas, objetos, eventos, temas (oficios, gustos, comidas),
documentos, normas, medicamentos, cuentas.
"El usuario" es la entidad "Usuario". Usa nombres propios cuando existan. Quien es quien (nombres exactos):
{quien}
Si un nombre puede ser de dos de ellos y el texto no lo aclara, escribelo con " (?)" al final; nunca adivines.
"su/sus" se refiere a la persona nombrada justo antes. Solo lo que dice el texto, sin inventar.
Relaciones de quien hacia quien, SOLO de esta lista (si ninguna encaja: relacionado_con):
esposa_de, esposo_de, pareja_de, hijo_de, hija_de, padre_de, madre_de, hermano_de, hermana_de, pariente_de,
medico_de, seguro_medico_de, trabaja_en, trabaja_como, jefe_de, cliente_de, abogado_de, paralegal_de,
vive_en, vivio_en, nacio_en, ubicado_en, estuvo_en, arrendador_de, estudia_en, estudio_en,
documento_de, tramite_de, emitido_por, presento, enviado_a, recibio, firmado_por,
pago_a, envio_dinero_a, tiene_cuenta_en, tiene, tiene_carro, tiene_mascota, es_parte_de, contacto_de,
compra_en, le_gusta, participo_en.
Tipos de entidad: persona, lugar, organizacion, mascota, objeto, evento, tema, documento (formularios, cartas,
certificados), norma (leyes, articulos), medicamento, cuenta (cuentas de banco, tarjetas).

Ejemplo 1
Recuerdo: La esposa del usuario se llama Ana y es estilista; tienen un perro llamado Max.
JSON: {{"entidades":[["Usuario","persona"],["Ana","persona"],["estilista","tema"],["Max","mascota"]],
"relaciones":[["Ana","esposa_de","Usuario"],["Ana","trabaja_como","estilista"],["Usuario","tiene_mascota","Max"]]}}

Ejemplo 2
Recuerdo: El usuario trabaja en Acme; sus jefes son Laura Perez y su madre Rosa Perez. Compra en Publix y la
doctora de su hija Sofia es Ana Diaz.
JSON: {{"entidades":[["Usuario","persona"],["Acme","organizacion"],["Laura Perez","persona"],["Rosa Perez","persona"],
["Publix","organizacion"],["Sofia","persona"],["Ana Diaz","persona"]],
"relaciones":[["Usuario","trabaja_en","Acme"],["Laura Perez","jefe_de","Usuario"],["Rosa Perez","jefe_de","Usuario"],
["Rosa Perez","madre_de","Laura Perez"],["Usuario","compra_en","Publix"],["Sofia","hijo_de","Usuario"],
["Ana Diaz","medico_de","Sofia"]]}}

Recuerdo: {texto}
Responde solo el JSON."""

_VACIAS = {"de", "del", "la", "el", "los", "las", "y", "en", "mi", "mis", "tu", "su", "un", "una", "que", "con",
           "por", "para", "como", "donde", "quien", "cual", "cuando", "esta", "este", "eso", "esa", "hoy"}


# quien es quien, sacado de lo que el usuario dijo ("El usuario se llama ... y le dicen ...",
# "El hijo del usuario se llama ..."): asi un nombre parecido no crea otra persona ni se confunde con un familiar
_PAT_USUARIO = re.compile(r"\b[Ee]l usuario se llama ([^,.;()]+?)(?:\s+y\s+le\s+dicen\s+([^,.;()]+?))?\s*(?:[,.;(]|$)")
_PAT_FAMILIA = re.compile(r"\b(?:[Ll]a|[Ee]l)\s+(esposa|esposo|pareja|hijo|hija|madre|padre|hermano|hermana)\s+del\s+"
                          r"usuario\s+se\s+llama\s+([^,.;()]+?)(?=\s+y\s|\s*[,.;(]|$)")
_ROL = re.compile(r"(?:el |la |su |mi )?(esposa|esposo|pareja|hijo|hija|madre|padre|hermano|hermana)"
                  r"(?: del usuario| de usuario)?")
# "padre_de" de un hijo hacia el usuario esta al reves: con el rol conocido se sabe cual es la relacion correcta
_ROL_DE = {"hijo": "hijo_de", "hija": "hija_de", "esposa": "esposa_de", "esposo": "esposo_de", "pareja": "pareja_de",
           "madre": "madre_de", "padre": "padre_de", "hermano": "hermano_de", "hermana": "hermana_de"}
_REL_FAMILIA = {"hijo_de", "hija_de", "padre_de", "madre_de", "esposa_de", "esposo_de", "pareja_de", "hermano_de",
                "hermana_de"}
# prefijos que no cambian de que se habla ("Grupo de WhatsApp VECINOS UNIDOS" = "VECINOS UNIDOS")
_PREFIJOS = ("grupo de whatsapp ", "grupo de discord ", "grupo ", "el ", "la ", "los ", "las ")


# ---------------------------------------------------------------- que es una entidad y que relacion tiene sentido
# Una fecha, un monto, un telefono o un numero de caso suelto no es una cosa ni una persona: es un dato DE algo.
# Si se vuelve nodo, el modelo lo cuelga de cualquiera ("Tu tiene_mascota +1 786-..."). El dato sigue en el recuerdo.
_MARCA_B = re.compile(r"‹B\d+›|\bB\d{1,3}(?:-\d+)?\b")
_FECHA_SOLA = re.compile(r"^\s*(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}|(?:19|20)\d{2}|\d{1,2} de [a-záéíóú]+"
                         r"(?: de \d{4})?|[a-záéíóú]+ de (?:19|20)\d{2})\s*$", re.I)
_MONTO_SOLO = re.compile(r"^\s*(?:US)?\$\s?[\d.,]+(?:\s*d[oó]lares)?\s*$|^\s*[\d.,]+\s*d[oó]lares\s*$", re.I)
_TELEFONO_SOLO = re.compile(r"^\s*(?:tel(?:efono|éfono)?:?\s*)?\+?[\d\s().‑-]{7,}\s*$", re.I)
_ID_SUELTO = re.compile(r"(?<![\w])(?=[A-Za-z0-9-]*\d)(?:[A-Za-z]{0,4}-?\d{5,}[A-Za-z0-9]*|[A-Za-z0-9]*\d[A-Za-z0-9]*[A-Za-z]"
                        r"[A-Za-z0-9]*\d[A-Za-z0-9]{3,}|\d{3}-\d{3}-\d{3,4})(?![\w])")
_FECHA_EN = re.compile(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}")
_SOLO_ETIQUETA = {"numero", "num", "no", "de", "del", "la", "el", "id", "cliente", "cuenta", "a", "file", "number",
                  "expediente", "ucn", "fin", "recibo", "caso", "card", "shots", "sujeto", "evento", "tel",
                  "telefono", "validacion", "control"}
_GENERICAS = {"nombre", "hijos", "hijo", "hija", "esposa", "esposo", "direccion", "correo", "cita", "corte", "pdf",
              "telefono", "documento", "formulario", "fecha", "dinero", "persona", "cosa", "dato", "datos"}


def no_es_entidad(nombre: str) -> bool:
    """True si el nombre es solo una fecha, un monto, un telefono, un numero de caso o una palabra generica."""
    n = _MARCA_B.sub(" ", str(nombre or "")).strip()
    if not n or _FECHA_SOLA.match(n) or _MONTO_SOLO.match(n) or _TELEFONO_SOLO.match(n):
        return True
    resto = _FECHA_EN.sub(" ", _ID_SUELTO.sub(" ", n))
    toks = normalizar(resto).split()
    if not toks or all(t in _SOLO_ETIQUETA or t.isdigit() for t in toks):
        return True
    return len(toks) == 1 and toks[0] in _GENERICAS and n == n.lower()


# relaciones que tienen significado propio: entre que tipos pueden ir y que palabra tiene que decir el recuerdo para
# que sea verdad (si el recuerdo no habla de trabajo, "trabaja_en" es invento del modelo)
_REGLAS_REL = [
    (("tiene_mascota",), {"persona"}, {"mascota"}, r"mascota|perr|gat[oa]|\bpet"),
    (("esposa_de", "esposo_de", "casado_con", "casada_con", "pareja_de", "fue_esposa_de", "fue_esposo_de"),
     {"persona"}, {"persona"}, r"espos|casad|se cas|casaron|matrimoni|marido|c[oó]nyuge|pareja|spouse|wife|husband"),
    (("hijo_de", "hija_de", "padre_de", "madre_de"), {"persona"}, {"persona"},
     r"hij|padre|madre|mam[aá]|pap[aá]|naci|mother|father|son\b|daughter"),
    (("hermano_de", "hermana_de"), {"persona"}, {"persona"}, r"herman|sister|brother"),
    (("doctor_de", "doctora_de", "pediatra_de", "medico_de", "medica_de", "medica_de_cabecera", "especialista_de",
      "dermatologa_de", "urologo_de"), {"persona", "organizacion"}, {"persona"},
     r"m[eé]dic|doctor|\bdr\b|pediatra|especialista|cabecera|dermat|ur[oó]log|cirujan|cirug|surgeon"),
    (("jefe_de", "jefa_de"), {"persona"}, {"persona"}, r"jef[ea]|dirig|boss"),
    (("trabaja_en", "trabajo_en", "trabaja_para", "trabajo_para"), {"persona"}, {"organizacion", "lugar"},
     r"trabaj|emplead|emple[oó]|empleo|labor|jef[ea]|desarrollador|t[eé]cnico|work|reclutador|oficial|abogad|"
     r"paralegal|due[nñ]|atiende|pediatra|m[eé]dic|doctor|enfermer|maestr|profesor|gerente|cajer|chofer|estilista"),
    (("vive_en", "vivio_en", "residencia_en", "reside_en"), {"persona", "organizacion"}, {"lugar"},
     r"viv[ieo]|domicilio|direcci|resid|mud[oóa]|address"),
    (("nacio_en",), {"persona"}, {"lugar"}, r"naci|born|nacimiento"),
    (("estudia_en", "estudio_en", "estudiante_de"), {"persona"}, {"organizacion", "lugar"},
     r"estudi|escuela|colegio|universidad|college|daycare|credencial|curs"),
]


def _regla_de(tipo: str):
    for nombres, de, a, palabra in _REGLAS_REL:
        if any(tipo == x or tipo.startswith(x + "_") for x in nombres):
            return de, a, palabra
    return None


_COSA = re.compile(r"\d|formulario|declaraci|aviso|tarjeta|carta|certificad|documento|solicitud|cuenta|pr[eé]stamo|"
                   r"contrato|recibo|licencia|pasaporte|permiso|orden|examen|informe|historial|\bead\b|\bi-\d", re.I)


def relacion_valida(tipo: str, tipo_a: str, tipo_b: str, texto: str, nombre_a: str = "", nombre_b: str = "") -> bool:
    """La relacion encaja con lo que son las dos entidades y el recuerdo la dice."""
    regla = _regla_de(tipo)
    if not regla:
        return True
    # sin tipo pero con nombre de papel o tramite ("I-765", "Declaracion personal"): es una cosa, no una persona
    if tipo_a == "otro" and nombre_a and _COSA.search(nombre_a) and not clave_direccion(nombre_a):
        tipo_a = "objeto"
    if tipo_b == "otro" and nombre_b and clave_direccion(nombre_b):
        tipo_b = "lugar"
    elif tipo_b == "otro" and nombre_b and _COSA.search(nombre_b):
        tipo_b = "objeto"
    de, a, palabra = regla
    if (tipo_a not in de and tipo_a != "otro") or (tipo_b not in a and tipo_b != "otro"):
        return False
    if (tipo_b == "otro" and a == {"mascota"}) or (tipo_a == "otro" and de == {"persona"} and tipo_b == "otro"):
        return False
    return re.search(palabra, normalizar(texto) + " " + (texto or "").lower()) is not None


# ---- direccion de las relaciones: de que tipo es cada lado. Si encaja al reves, se guarda al reves; si no encaja
# de ninguna forma, no se guarda. "otro" (sin tipo) encaja en cualquier lado. Un evento no es un lugar: "estuvo_en"
# va a lugares u organizaciones (lo que paso en un evento es "participo_en").
_P, _O, _L = frozenset({"persona"}), frozenset({"organizacion"}), frozenset({"lugar"})
FIRMAS: dict[str, tuple[frozenset, frozenset]] = {
    "trabaja_en": (_P, _O | _L), "trabajo_en": (_P, _O | _L),
    "vive_en": (_P | _O, _L), "vivio_en": (_P | _O, _L), "nacio_en": (_P, _L),
    "estuvo_en": (_P, _L | _O), "estudia_en": (_P, _O | _L), "estudio_en": (_P, _O | _L),
    "medico_de": (_P | _O, _P | _O), "seguro_medico_de": (_O, _P), "arrendador_de": (_P | _O, _P),
    "tiene_cuenta_en": (_P | _O, _O | {"cuenta"}), "cliente_de": (_P | _O, _P | _O),
    "tiene_mascota": (_P, frozenset({"mascota"})), "tiene_carro": (_P | _O, frozenset({"objeto"})),
    "tuvo_carro": (_P | _O, frozenset({"objeto"})), "pariente_de": (_P, _P),
    **{t: (_P | _O, _P | _O | {"documento", "evento", "tema"}) for t in (
        "abogado_de", "abogada_de", "fue_abogado_de", "fue_abogada_de", "paralegal_de", "fue_paralegal_de")},
    **{t: (_P, _P) for t in ("esposa_de", "esposo_de", "pareja_de", "fue_esposa_de", "fue_esposo_de", "hijo_de",
                             "hija_de", "padre_de", "madre_de", "hermano_de", "hermana_de")},
}
# si su recuerdo dice que es tu carro, es un objeto aunque se leyera en un documento: (que lado, que es, que tipos se corrigen)
_TIPO_POR_RELACION = {
    "tiene_carro": ("destino", "objeto", ("otro", "documento")), "tuvo_carro": ("destino", "objeto", ("otro", "documento")),
    "tiene_mascota": ("destino", "mascota", ("otro",)), "seguro_medico_de": ("origen", "organizacion", ("otro",)),
}
# una organizacion no tiene cuenta, ni es cliente, ni trabaja en una persona: es al reves
_NUNCA_DESDE_ORG = {"tiene_cuenta_en", "cliente_de", "trabaja_en", "trabajo_en"}
# al reves no se sabe que quiso decir ("Clinica medico_de Teresa" no es "Teresa medico_de Clinica"): si no encaja, fuera
_SIN_INVERTIR = {"medico_de"}
_PADRE_HIJO = {"padre_de", "madre_de", "hijo_de", "hija_de"}
_ROL_FAMILIA = re.compile(r"\b(padres|padre|madre|hijos|hijo|hija)\s+del\s+usuario\b")
# alguien de la familia es el sujeto de la frase ("su esposa nacio en...", "la madre del usuario vivio en...")
_OTRO_SUJETO = re.compile(r"\b(esposa|esposo|hijos|hijo|hija|madre|padres|padre|hermano|hermana|suegro|suegra|"
                          r"pareja|novia|novio)\b")
_SUJETO_USUARIO = re.compile(r"(?<!\bdel )(?<!\bde )(?<!\bal )\busuario\s+(?:\S+\s+){0,3}?(?:vive|vivi|vivio|naci|nacio|estuvo|estaba|llego|resid|"
                             r"se mud|paso|viaj|entro|fue|salio|volvio|regreso|trabaj|estudi|se gradu)")
_LUGAR_DEL_SUJETO = {"vive_en", "vivio_en", "nacio_en", "estuvo_en", "trabaja_en", "trabajo_en", "estudia_en",
                     "estudio_en"}
# un titulo no es una escuela: "Tu estudio_en <Bachelor of Science...>" no tiene sentido
_TITULO = re.compile(r"\b(bachelor|master|licenciatur|t[ií]tulo|diploma|graduaci[oó]n|degree|doctorado)", re.I)


def _tipo_efectivo(tipo: str, nombre: str) -> str:
    """Sin tipo pero con forma de direccion es un lugar; con nombre de papel o tramite es una cosa."""
    if tipo == "otro" and nombre:
        if clave_direccion(nombre):
            return "lugar"
        if _COSA.search(nombre) or "_" in nombre or _COSA_MAS.search(nombre) or _TITULO.search(nombre):
            return "objeto"  # "Acme_Plan_X" es un nombre de archivo; una receta es una cosa
    return tipo


_COSA_MAS = re.compile(r"prescripci|receta", re.I)


def _primera_palabra(nombre: str) -> str:
    return next((w for w in normalizar(nombre).split() if len(w) >= 3 and w not in _VACIAS), "")


def _rol_en_texto(nombre: str, texto: str) -> str | None:
    """Que es esa persona del usuario segun el recuerdo ("La madre del usuario es X" -> "madre"); el rol mas cercano
    al nombre, para no mezclar "la madre ... es X; el padre ... es Y"."""
    t, w = normalizar(texto), _primera_palabra(nombre)
    if not w:
        return None
    pos = next((m.start() for m in re.finditer(rf"\b{re.escape(w)}\b", t)), -1)
    if pos < 0:
        return None
    mejor = None
    for m in _ROL_FAMILIA.finditer(t):
        d = pos - m.end() if pos >= m.end() else (m.start() - pos) + 20  # antes del nombre cuenta un poco mas
        if d <= 120 and (mejor is None or d < mejor[0]):
            mejor = (d, m.group(1))
    return mejor[1] if mejor else None


_ROL_PAREJA = re.compile(r"\b(?:su|sus)\s+(esposa|esposo)\b|\b(esposa|esposo)\s+del\s+usuario\b")


def _pareja_en_texto(nombre: str, texto: str) -> str | None:
    """"su esposa, X" / "X, esposa del usuario" -> "esposa": el rol que el recuerdo le da a esa persona (el mas
    cercano a su nombre)."""
    t, w = normalizar(texto), _primera_palabra(nombre)
    pos = next((m.start() for m in re.finditer(rf"\b{re.escape(w)}\b", t)), -1) if w else -1
    if pos < 0:
        return None
    mejor = None
    for m in _ROL_PAREJA.finditer(t):
        d = pos - m.end() if pos >= m.end() else (m.start() - pos) + 20
        if d <= 80 and (mejor is None or d < mejor[0]):
            mejor = (d, m.group(1) or m.group(2))
    return mejor[1] if mejor else None


# "y su esposa", "con su hijo", "(su hijo)", "de su madre": acompana al usuario o lo aclara, no es el sujeto
_ACOMPANA = re.compile(r"(?:\b(?:y|con|para|de|a)|\()\s*(?:su|sus|el|la|los|las)?\s*$")


def _sin_acentos(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _habla_de_otra_persona(texto: str, nombre_lugar: str) -> bool:
    """La frase que nombra el lugar tiene como sujeto a otra persona de la familia, no al usuario."""
    frases = re.split(r"(?<=[a-záéíóúñ]{3})\.\s+|;\s*|\n", texto or "")
    w = _primera_palabra(nombre_lugar)
    frase = next((f for f in frases if w and re.search(rf"\b{re.escape(w)}", normalizar(f))), texto or "")
    f = _sin_acentos(frase)
    if _SUJETO_USUARIO.search(normalizar(frase)):
        return False
    return any(not _ACOMPANA.search(f[max(0, m.start() - 12):m.start()]) for m in _OTRO_SUJETO.finditer(f))


def orientar_relacion(tipo: str, tipo_a: str, tipo_b: str, texto: str, nombre_a: str = "", nombre_b: str = "",
                      a_usuario: bool = False, b_usuario: bool = False) -> tuple[str, str]:
    """Antes de guardar "A tipo B": ("bien" | "invertir" | "mala", tipo). "invertir" = se guarda "B tipo A";
    "mala" = no se guarda. El tipo puede cambiar de genero en padre/madre si el recuerdo lo dice."""
    ta, tb = _tipo_efectivo(tipo_a, nombre_a), _tipo_efectivo(tipo_b, nombre_b)
    acc = "bien"
    if tipo in FIRMAS:
        de, a = FIRMAS[tipo]
        cabe = lambda x, s: x in s or x == "otro"  # noqa: E731
        if not (cabe(ta, de) and cabe(tb, a)):
            acc = "invertir" if cabe(tb, de) and cabe(ta, a) and tipo not in _SIN_INVERTIR else "mala"
    if acc == "bien" and tipo in _NUNCA_DESDE_ORG and ta == "organizacion" and tb == "persona":
        acc = "invertir"
    if acc == "mala":
        return acc, tipo
    # una organizacion no "vive" en una direccion: esta ubicada ahi (su sede)
    org = ta if acc == "bien" else tb
    if tipo in ("vive_en", "vivio_en") and org == "organizacion":
        tipo = "ubicado_en"
    # padre/madre/hijo con el usuario: manda lo que dice el recuerdo ("El padre del usuario es X" -> X padre_de Tu)
    if tipo in _PADRE_HIJO and a_usuario != b_usuario:
        rol = _rol_en_texto(nombre_b if a_usuario else nombre_a, texto)
        if rol:
            x_mayor = rol.startswith(("padre", "madre"))
            tipo_mayor = tipo in ("padre_de", "madre_de")  # el origen es el padre o la madre
            x_origen = b_usuario
            if (x_origen == x_mayor) != tipo_mayor:
                acc = "invertir"
            if rol in ("padre", "madre", "hijo", "hija") and tipo_mayor == x_mayor:
                tipo = rol + "_de"
    # esposa/esposo con el usuario: "su esposa X" -> X esposa_de Tu (no "Tu esposa_de X")
    if tipo in ("esposa_de", "esposo_de") and a_usuario != b_usuario:
        rol = _pareja_en_texto(nombre_b if a_usuario else nombre_a, texto)
        if rol:
            if (a_usuario if acc == "bien" else b_usuario):  # el usuario quedaria de origen
                acc = "invertir" if acc == "bien" else "bien"
            tipo = rol + "_de"
    # "Tu nacio_en X" solo si la frase habla del usuario y no de su esposa, su hijo...
    usuario_origen = a_usuario if acc == "bien" else b_usuario
    if tipo in _LUGAR_DEL_SUJETO and usuario_origen:
        if _habla_de_otra_persona(texto, nombre_b if acc == "bien" else nombre_a):
            return "mala", tipo
    return acc, tipo


def relaciones_sospechosas(db) -> list[dict]:
    """Las relaciones guardadas que la regla de direccion no dejaria pasar: [{"id", "accion", "tipo"}]. Sin
    nombres (va a la armonia de cada noche). No cambia nada."""
    out = []
    if not {"tipo", "clave"} <= {c[1] for c in db.execute("PRAGMA table_info(entidades)")}:
        return out
    for f in db.execute(
            "SELECT r.id, r.tipo, a.tipo, a.nombre, a.clave, b.tipo, b.nombre, b.clave, x.texto FROM relaciones r "
            "JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino "
            "JOIN recuerdos x ON x.id=r.recuerdo").fetchall():
        acc, tipo = orientar_relacion(f[1], f[2], f[5], f[8] or "", f[3], f[6], f[4] == USUARIO, f[7] == USUARIO)
        if acc != "bien" or tipo != f[1]:
            out.append({"id": f[0], "accion": acc, "tipo": tipo})
    return out


# ---- lugares escritos de varias formas ("Shelbyville, TX" = "Shelbyville, Texas"; "Shelbyville" = "Shelbyville,
# Springfield, Acmelandia"; "Direccion fisica 742 Evergreen Ter" = "742 Evergreen Terrace"; "EE. UU." = "Estados Unidos")
_ESTADOS = {"al": "alabama", "az": "arizona", "ca": "california", "co": "colorado", "ct": "connecticut",
            "fl": "florida", "ga": "georgia", "il": "illinois", "ma": "massachusetts", "md": "maryland",
            "mi": "michigan", "mn": "minnesota", "mo": "missouri", "nc": "north carolina", "nj": "new jersey",
            "nm": "new mexico", "nv": "nevada", "ny": "new york", "oh": "ohio", "pa": "pennsylvania",
            "tn": "tennessee", "tx": "texas", "va": "virginia", "wa": "washington"}
_PAISES = {"ee uu": "estados unidos", "eeuu": "estados unidos", "eua": "estados unidos", "usa": "estados unidos",
           "us": "estados unidos", "united states": "estados unidos", "estados unidos de america": "estados unidos"}
_PREFIJO_LUGAR = re.compile(r"^\s*(direcci[oó]n\s+(f[ií]sica|postal|actual|de\s+residencia)|domicilio(\s+en)?|"
                            r"residencia\s+en)\s*:?\s+", re.I)


def sin_prefijo_lugar(nombre: str) -> str:
    return _PREFIJO_LUGAR.sub("", nombre or "").strip()


def _segmento(t: str) -> str:
    t = " ".join(w for w in normalizar(t).split() if not w.isdigit())
    return _PAISES.get(t, _ESTADOS.get(t, t))


def clave_lugar(nombre: str) -> tuple[str, frozenset] | None:
    """(lo principal, lo que lo ubica): dos nombres son el mismo lugar si lo principal es igual y lo que ubica a
    uno esta dentro de lo del otro ("Shelbyville" y "Shelbyville, Springfield"; no "Springfield, IL" y
    "Springfield, MA")."""
    n = sin_prefijo_lugar(nombre)
    if not n:
        return None
    if (k := clave_direccion(n)):
        return ("dir:" + k, frozenset())
    partes = [x for x in re.split(r",", re.sub(r"\([^)]*\)", " ", n)) if x.strip()]
    if not partes:
        return None
    principal = (lambda t: _PAISES.get(t, t))(normalizar(partes[0]))  # el numero de lo principal cuenta
    return (principal, frozenset(x for x in (_segmento(p) for p in partes[1:]) if x)) if principal else None


def palabras_con_alias(texto: str) -> set[str]:
    """Las palabras del texto, mas la forma completa de lo abreviado ("EE. UU." -> estados unidos, "TX" -> texas):
    asi un nodo con el nombre completo sigue teniendo evidencia en un recuerdo que lo escribio abreviado."""
    t = normalizar(texto)
    palabras = set(t.split())
    for corto, largo in _PAISES.items():
        if corto != "us" and re.search(rf"(?<![a-z0-9]){re.escape(corto)}(?![a-z0-9])", t):
            palabras |= set(largo.split())
    for corto, largo in _ESTADOS.items():  # solo en mayusculas ("al", "va", "mi" son palabras en espanol)
        if re.search(rf"(?<![A-Za-z]){corto.upper()}(?![A-Za-z])", texto or ""):
            palabras |= set(largo.split())
    return palabras


def mismo_lugar(a: str, b: str) -> bool:
    ka, kb = clave_lugar(a), clave_lugar(b)
    return bool(ka and kb) and ka[0] == kb[0] and (ka[1] <= kb[1] or kb[1] <= ka[1])


def es_generica(nombre: str) -> bool:
    """Una sola palabra comun ("Banco", "Empresa") no es un nodo: no dice cual."""
    toks = normalizar(nombre).split()
    return len(toks) == 1 and toks[0] in _GENERICAS_SIEMPRE


_GENERICAS_SIEMPRE = {"banco", "empresa", "compania", "seguro", "aseguradora", "oficina", "tarjeta", "cuenta",
                      "agencia"}


def completar_nombre(nombre: str, texto: str) -> str:
    """El modelo a veces corta el nombre ("Acme Trading S"): si la ultima palabra es una o dos letras y el recuerdo
    sigue esa palabra ("Acme Trading Services"), queda el nombre completo."""
    nom = (nombre or "").strip()
    toks = nom.split()
    if len(toks) < 2 or len(toks[-1]) > 2 or not texto:
        return nombre
    if re.search(rf"(?<!\w){re.escape(nom)}(?!\w)", texto, re.I):
        return nombre  # esta escrito asi: no esta cortado
    m = re.search(rf"(?<!\w){re.escape(nom)}(\w+)", texto, re.I)
    return texto[m.start():m.end()] if m else nombre


_CALLE = {"street": "st", "st": "st", "avenue": "ave", "ave": "ave", "av": "ave", "terrace": "ter", "terr": "ter",
          "ter": "ter", "court": "ct", "ct": "ct", "drive": "dr", "dr": "dr", "boulevard": "blvd", "blvd": "blvd",
          "road": "rd", "rd": "rd", "place": "pl", "pl": "pl", "lane": "ln", "ln": "ln", "ocho": "8"}


def clave_direccion(nombre: str) -> str | None:
    """'742 Evergreen Terrace, Springfield, IL 62704' y '742 Evergreen Ter' son la misma direccion: numero + calle."""
    m = re.match(r"^\s*(\d{1,6})\s+(.+)$", nombre or "")
    if not m:
        return None
    calle = re.split(r",|\b(?:apt|apto|unit|ste|suite|local)\b|#", m.group(2), maxsplit=1, flags=re.I)[0]
    toks = []
    for t in normalizar(calle).split():
        t = re.sub(r"^(\d+)(st|nd|rd|th)$", r"\1", t)
        toks.append(_CALLE.get(t, t))
    # tiene que ser una calle de verdad ("3 hermanos" no es una direccion)
    if not toks or not (set(toks) & (set(_CALLE.values()) | {"sw", "nw", "ne", "se", "way", "hwy", "broadway"})):
        return None
    return m.group(1) + " " + " ".join(toks)


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower().strip())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", t))


def _tipo_relacion(t: str) -> str:
    return canon_relacion(t)[0]


def _etiqueta(t: str) -> str | None:
    return canon_relacion(t)[1]


_MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
          "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12, "january": 1, "february": 2,
          "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
          "november": 11, "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
          "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12}


def fechas_en(texto: str) -> list[str]:
    """Fechas escritas en un texto, como AAAA-MM-DD. La memoria escribe dd/mm/aaaa; si no es valida asi, mm/dd."""
    import datetime as _dt
    out = []

    def poner(a, m, d):
        try:
            out.append(_dt.date(int(a), int(m), int(d)).isoformat())
            return True
        except ValueError:
            return False
    for d, m, a in re.findall(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", texto):
        poner(a, m, d) or poner(a, d, m)
    for a, m, d in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", texto):
        poner(a, m, d)
    plano = normalizar(texto)
    for d, mes, a in re.findall(r"\b(\d{1,2}) de ([a-z]+) de (\d{4})\b", plano):
        if mes in _MESES:
            poner(a, _MESES[mes], d)
    for mes, d, a in re.findall(r"\b([a-z]+) (\d{1,2}) (\d{4})\b", plano):
        if mes in _MESES:
            poner(a, _MESES[mes], d)
    return sorted(set(out))


def leer_json(texto: str) -> dict:
    a, b = texto.find("{"), texto.rfind("}")
    if a == -1 or b <= a:
        return {}
    try:
        d = json.loads(texto[a:b + 1])
        return d if isinstance(d, dict) else {}
    except json.JSONDecodeError:
        return {}


class Conocimiento:
    def __init__(self, mem):
        self.mem = mem
        self._nombres: dict[str, int] = {}          # clave completa -> id
        self._palabras: dict[str, set[int]] = {}    # palabra de un nombre -> ids
        self.preparar_esquema()

    # ------------------------------------------------------------ esquema e indice
    def preparar_esquema(self):
        db = self.mem.db
        cols = {f[1] for f in db.execute("PRAGMA table_info(recuerdos)")}
        if "enlazado" not in cols:
            db.execute("ALTER TABLE recuerdos ADD COLUMN enlazado INTEGER NOT NULL DEFAULT 0")
        db.executescript(ESQUEMA)
        rcols = {f[1] for f in db.execute("PRAGMA table_info(relaciones)")}
        if "vigente" not in rcols:  # una relacion vieja no se borra: queda como historia (vigente=0)
            db.execute("ALTER TABLE relaciones ADD COLUMN vigente INTEGER NOT NULL DEFAULT 1")
            marcas = ",".join("?" * len(self.PASADOS))
            db.execute(f"UPDATE relaciones SET vigente=0 WHERE tipo IN ({marcas})", sorted(self.PASADOS))
        if "hasta" not in rcols:
            db.execute("ALTER TABLE relaciones ADD COLUMN hasta TEXT")
        if "etiqueta" not in rcols:  # lo que dijo el modelo, cuando el tipo se llevo al vocabulario cerrado
            db.execute("ALTER TABLE relaciones ADD COLUMN etiqueta TEXT")
        if "desde" not in rcols:  # fecha del hecho (del recuerdo), AAAA-MM-DD
            db.execute("ALTER TABLE relaciones ADD COLUMN desde TEXT")
        if "revisada" not in rcols:  # una "relacionado_con" que ya se intento precisar con su evidencia
            db.execute("ALTER TABLE relaciones ADD COLUMN revisada INTEGER NOT NULL DEFAULT 0")
        ahora = time.time()
        db.execute("INSERT OR IGNORE INTO entidades (clave, nombre, tipo, creado, usado) VALUES (?,?,?,?,?)",
                   (USUARIO, "Tú", "persona", ahora, ahora))
        self.recargar()

    def recargar(self):
        with self.mem._lock:
            filas = self.mem.db.execute("SELECT id, clave FROM entidades").fetchall()
        nombres, palabras = {}, {}
        for f in filas:
            nombres[f["clave"]] = f["id"]
            for p in f["clave"].split():
                if len(p) > 3 and p not in _VACIAS:
                    palabras.setdefault(p, set()).add(f["id"])
        self._nombres, self._palabras = nombres, palabras

    def id_usuario(self) -> int:
        return self._nombres.get(USUARIO, 0)

    # ------------------------------------------------------------ quien es quien
    def identidades(self) -> dict:
        """{"usuario": {"nombre", "tokens"}, "familia": {rol: {"nombre", "clave", "tokens"}}} con lo que el usuario
        dijo de su nombre y el de su familia."""
        with self.mem._lock:
            textos = [f[0] for f in self.mem.db.execute(
                "SELECT texto FROM recuerdos WHERE (origen='usuario' OR fijo=1) AND texto LIKE '%se llama%' "
                "ORDER BY fijo DESC, id")]
        usuario = {"nombre": "", "tokens": set(), "nombres": set()}
        familia: dict[str, dict] = {}
        for t in textos:
            for m in _PAT_USUARIO.finditer(t):
                usuario["nombre"] = usuario["nombre"] or m.group(1).strip()
                for n in (m.group(1), m.group(2)):
                    if n:
                        usuario["nombres"].add(normalizar(n))
                        usuario["tokens"] |= {w for w in normalizar(n).split() if w not in _VACIAS}
            for m in _PAT_FAMILIA.finditer(t):
                rol, nombre = m.group(1).lower(), m.group(2).strip()
                if rol not in familia and len(normalizar(nombre).split()) >= 1:
                    familia[rol] = {"nombre": nombre, "clave": normalizar(nombre),
                                    "tokens": {w for w in normalizar(nombre).split() if w not in _VACIAS}}
        return {"usuario": usuario, "familia": familia}

    @staticmethod
    def _esta_en(nombre: str, tipo: str, texto: str) -> bool:
        """Una persona, lugar u organizacion solo entra al grafo si su nombre esta escrito en el recuerdo (cada
        palabra importante del nombre). Los nombres de eventos, tramites y temas los pone el modelo para describir,
        no son datos, y no se revisan asi."""
        if normalizar(str(tipo)) not in ("persona", "lugar", "organizacion", "mascota"):
            return True
        palabras = set(normalizar(texto).split())
        importantes = [w for w in normalizar(nombre).split() if len(w) >= 3 and w not in _VACIAS]
        return all(w in palabras for w in importantes)

    @staticmethod
    def _cabe(toks: set[str], de: set[str]) -> bool:
        """Todas las palabras del nombre estan en el nombre completo (una inicial vale: "J. Pedro")."""
        return bool(toks) and bool(de) and all(t in de or (len(t) == 1 and any(d.startswith(t) for d in de))
                                               for t in toks)

    def resolver(self, nombre: str, texto: str = "", ident: dict | None = None):
        """A quien se refiere un nombre de persona. Devuelve:
        (USUARIO, "Tú") | (clave, nombre completo del familiar) | ("?", [candidatos]) si puede ser de varios y el
        recuerdo no deja claro de quien | None si no tiene que ver con el usuario ni su familia."""
        ident = ident or self.identidades()
        u, fam = ident["usuario"], ident["familia"]
        clave = normalizar(re.sub(r"\(\s*\?\s*\)\s*$", "", str(nombre)))
        if clave in ("usuario", "el usuario", "yo", "tu"):
            return (USUARIO, "Tú")
        m = _ROL.fullmatch(clave)
        if m and m.group(1) in fam:  # "Hijo", "su esposa", "el hijo del usuario": el familiar con su nombre
            f = fam[m.group(1)]
            return (f["clave"], f["nombre"])
        toks = {w for w in clave.split() if w not in _VACIAS}
        if not toks:
            return None
        cands = (["usuario"] if (self._cabe(toks, u["tokens"]) or clave in u["nombres"]) else []) + [
            r for r, f in fam.items() if self._cabe(toks, f["tokens"])]
        if not cands:
            return None
        def final(c):
            return (USUARIO, "Tú") if c == "usuario" else (fam[c]["clave"], fam[c]["nombre"])
        # un solo nombre suelto que no es como lo llaman ("Juan", "Ruiz") puede ser otra persona: no se adivina
        fuerte = clave in u["nombres"] or any(clave == f["clave"] for f in fam.values()) or len(toks) >= 2
        if len(cands) == 1 and fuerte:
            return final(cands[0])
        # varios se llaman parecido: el recuerdo lo aclara con una palabra que solo tiene uno de los nombres
        # ("Lopez", "Gomez"), o con el rol pegado al nombre ("el hijo Pedro", "Pedro, su hijo")
        plano = normalizar(texto or "")
        palabras = set(plano.split())
        tokens = {c: (u["tokens"] if c == "usuario" else fam[c]["tokens"]) for c in cands}
        # (una palabra del nombre de uno que no esta en el de los otros ni en el nombre mismo que se busca)
        propios = [c for c in cands
                   if (tokens[c] - toks - set().union(*(tokens[o] for o in cands if o != c))) & palabras]
        if len(propios) == 1:
            return final(propios[0])
        base = re.escape(" ".join(clave.split()))
        por_rol = [c for c in cands if c != "usuario" and re.search(
            rf"\b{c}\s+(?:del usuario\s+)?{base}\b|\b{base}\s+(?:su|el|la)\s+{c}\b", plano)]
        if len(por_rol) == 1:
            return final(por_rol[0])
        if "usuario" in cands and re.search(rf"\b(?:el usuario|usuario)\s+{base}\b|\b{base}\s+(?:el usuario)\b",
                                            plano):
            return final("usuario")
        return ("?", cands + ([] if fuerte else ["otra"]))

    # ------------------------------------------------------------ escribir
    def _nombre_limpio(self, nombre: str) -> str:
        """Sin valores de la boveda: un nombre de nodo nunca lleva un numero secreto (ni su marcador)."""
        nombre = " ".join(str(nombre).split())
        if (b := getattr(self.mem, "boveda", None)) is not None:
            with __import__("contextlib").suppress(Exception):
                nombre = b.tapar(nombre)
        nombre = re.sub(r"\s*‹B\d+›(?:-\d+)?", "", nombre)
        return re.sub(r"\s+([,)])", r"\1", re.sub(r"\(\s*\)", "", nombre)).strip(" ,;:-")

    def _entidad(self, nombre: str, tipo: str, ahora: float) -> int | None:
        nombre = self._nombre_limpio(nombre)[:80]
        clave = normalizar(nombre)
        if not clave:
            return None
        if clave in ("usuario", "el usuario", "yo", "tu"):
            clave = USUARIO
        elif no_es_entidad(nombre):
            return None  # una fecha, un monto, un telefono o un numero suelto: queda en el recuerdo, no es un nodo
        tipo = normalizar(str(tipo)).replace(" ", "_")
        tipo = tipo if tipo in TIPOS else ("organizacion" if tipo.startswith("organiz") else "otro")
        if tipo == "otro":  # sin tipo: por la forma del nombre (formulario, correo, direccion, concepto...)
            tipo = tipo_para_otro(nombre) or tipo
        elif tipo == "objeto":  # un formulario es un documento, una ley una norma, "cuenta ...2979" una cuenta
            tipo = tipo_por_nombre(nombre) or tipo
        db = self.mem.db
        fila = db.execute("SELECT id, tipo FROM entidades WHERE clave=?", (clave,)).fetchone()
        if not fila and tipo == "lugar" and clave_lugar(nombre):
            # el mismo lugar escrito de otra forma: el mismo nodo, con el nombre mas completo
            principal = clave_lugar(nombre)[0]
            for f in db.execute("SELECT id, tipo, nombre FROM entidades WHERE tipo='lugar'").fetchall():
                kf = clave_lugar(f["nombre"])
                if kf and kf[0] == principal and mismo_lugar(nombre, f["nombre"]):
                    limpio = sin_prefijo_lugar(nombre)
                    if limpio.count(",") > sin_prefijo_lugar(f["nombre"]).count(",") and not db.execute(
                            "SELECT 1 FROM entidades WHERE clave=?", (normalizar(limpio),)).fetchone():
                        db.execute("UPDATE entidades SET nombre=?, clave=? WHERE id=?",
                                   (limpio, normalizar(limpio), f["id"]))
                    fila = f
                    break
        if not fila and tipo == "lugar" and sin_prefijo_lugar(nombre) != nombre:
            nombre = sin_prefijo_lugar(nombre)[:80]  # "Direccion fisica 742 ..." -> "742 ..."
            clave = normalizar(nombre)
            fila = db.execute("SELECT id, tipo FROM entidades WHERE clave=?", (clave,)).fetchone()
        if fila:
            if fila["tipo"] in ("otro", "objeto") and tipo not in ("otro", fila["tipo"]):
                db.execute("UPDATE entidades SET tipo=?, usado=? WHERE id=?", (tipo, ahora, fila["id"]))
            else:
                db.execute("UPDATE entidades SET usado=? WHERE id=?", (ahora, fila["id"]))
            return fila["id"]
        return db.execute("INSERT INTO entidades (clave, nombre, tipo, creado, usado) VALUES (?,?,?,?,?)",
                          (clave, nombre, tipo, ahora, ahora)).lastrowid

    def guardar(self, recuerdo: int, datos: dict) -> dict:
        """Escribe lo extraido de un recuerdo (reemplaza lo anterior de ese recuerdo)."""
        ahora = time.time()
        tipos = {}
        for e in datos.get("entidades") or []:
            if isinstance(e, (list, tuple)) and e:
                tipos[normalizar(str(e[0]))] = (str(e[0]), str(e[1]) if len(e) > 1 else "otro")
            elif isinstance(e, dict) and e.get("nombre"):
                tipos[normalizar(str(e["nombre"]))] = (str(e["nombre"]), str(e.get("tipo", "otro")))
        n_rel = 0
        ident = self.identidades()
        dudas: list[tuple[str, list[str]]] = []
        with self.mem._lock:
            db = self.mem.db
            existe = db.execute("SELECT texto FROM recuerdos WHERE id=?", (recuerdo,)).fetchone()
            if not existe:
                return {"entidades": 0, "relaciones": 0}
            texto = existe[0] or ""
            decididas = {normalizar(f[0]): f[1] for f in db.execute(
                "SELECT nombre, decision FROM dudas WHERE recuerdo=? AND decision IS NOT NULL", (recuerdo,))}
            db.execute("BEGIN")
            try:
                db.execute("DELETE FROM menciones WHERE recuerdo=?", (recuerdo,))
                db.execute("DELETE FROM relaciones WHERE recuerdo=?", (recuerdo,))
                db.execute("DELETE FROM dudas WHERE recuerdo=? AND decision IS NULL", (recuerdo,))
                ids: dict[str, int | None] = {}

                def ent(nombre: str) -> int | None:
                    clave = normalizar(nombre)
                    if clave not in ids:
                        nom, tipo = tipos.get(clave, (nombre, "otro"))
                        nom = completar_nombre(nom, texto)  # "Acme Trading S" -> el nombre como esta escrito
                        if es_generica(nom):
                            ids[clave] = None  # "Banco" solo no dice cual: no es un nodo
                            return None
                        res = None
                        if normalizar(str(tipo)) in ("persona", "otro", ""):
                            res = self.resolver(nom, texto, ident)
                            limpio = normalizar(re.sub(r"\(\s*\?\s*\)\s*$", "", nom))
                            if res and res[0] == "?" and limpio in decididas:  # ya se averiguo de quien es
                                d = decididas[limpio]
                                fam = ident["familia"]
                                res = ((USUARIO, "Tú") if d == "usuario" else
                                       (fam[d]["clave"], fam[d]["nombre"]) if d in fam else
                                       ("otra", "") if d == "otra" else None)
                                if res and res[0] == "otra":  # es otra persona: su propio nodo
                                    res = None
                                    nom = re.sub(r"\s*\(\s*\?\s*\)\s*$", "", nom).strip()
                                elif res is None:
                                    ids[clave] = None  # no se sabe de quien es: no se inventa otra persona
                                    return None
                        if res and res[0] == "?":
                            dudas.append((re.sub(r"\s*\(\s*\?\s*\)\s*$", "", nom).strip(), res[1]))
                            ids[clave] = None
                            return None
                        if res:
                            nom, tipo = (("usuario", "persona") if res[0] == USUARIO else (res[1], "persona"))
                        elif not self._esta_en(nom, tipo, texto):
                            ids[clave] = None  # una persona, lugar o empresa que no esta en el recuerdo: inventada
                            return None
                        i = self._entidad(nom, tipo, ahora)
                        if i is None:
                            return None
                        ids[clave] = i
                    return ids[clave]

                for nombre, _ in tipos.values():
                    ent(nombre)
                for r in datos.get("relaciones") or []:
                    if isinstance(r, dict):
                        r = [r.get("de"), r.get("rel") or r.get("tipo"), r.get("a")]
                    if not isinstance(r, (list, tuple)) or len(r) < 3 or not all(r[:3]):
                        continue
                    a, b = ent(str(r[0])), ent(str(r[2]))
                    tipo_r, etiqueta_r = canon_relacion(str(r[1]))
                    if a and b and a != b and self._descartada(a, b, recuerdo):
                        continue  # el usuario aprobo quitarla
                    if a and b and a != b:
                        acc, tipo_r = self._orientar(tipo_r, a, b, texto)
                        if acc == "mala":
                            log.info("[grafo] relacion descartada (no encaja ni al reves): recuerdo %s, %s",
                                     recuerdo, tipo_r)
                            continue
                        if acc == "invertir":
                            a, b = b, a
                    if a and b and a != b and not self._relacion_valida(tipo_r, a, b, texto):
                        continue  # no encaja (Tu tiene_mascota <un telefono>) o el recuerdo no la dice
                    if a and b and a != b:
                        fechas_r = fechas_en(texto)
                        db.execute("INSERT OR IGNORE INTO relaciones (origen, tipo, destino, recuerdo, creado, "
                                   "etiqueta, desde) VALUES (?,?,?,?,?,?,?)",
                                   (a, tipo_r, b, recuerdo, ahora, etiqueta_r, fechas_r[0] if fechas_r else None))
                        n_rel += 1
                for i in set(ids.values()) - {None}:
                    db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)", (recuerdo, i))
                for nombre_d, cands in dudas:
                    db.execute("INSERT OR IGNORE INTO dudas (recuerdo, nombre, candidatos, creado) VALUES (?,?,?,?)",
                               (recuerdo, nombre_d, json.dumps(cands), ahora))
                db.execute("UPDATE recuerdos SET enlazado=1 WHERE id=?", (recuerdo,))
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        self.recargar()
        return {"entidades": len([i for i in ids.values() if i]), "relaciones": n_rel, "dudas": len(dudas)}

    def pendientes(self, limite: int = 1) -> list[tuple[int, str]]:
        with self.mem._lock:
            return [(f["id"], f["texto"]) for f in self.mem.db.execute(
                "SELECT id, texto FROM recuerdos WHERE enlazado=0 ORDER BY fijo DESC, usado DESC LIMIT ?",
                (limite,))]

    async def enlazar(self, recuerdo: int, texto: str, completar) -> dict:
        """Pide al modelo local las entidades y relaciones de un recuerdo y las guarda."""
        salida = await completar(PROMPT_ENLAZAR.format(texto=texto[:600], quien=self.quien_es_quien() or "-"),
                                 300, formato="json")
        return self.guardar(recuerdo, leer_json(salida))

    # ------------------------------------------------------------ mantenimiento del grafo
    def lista(self, maximo: int = 400) -> list[dict]:
        """Entidades con su grado (relaciones) y menciones, las mas conectadas primero."""
        with self.mem._lock:
            return [dict(f) for f in self.mem.db.execute(
                "SELECT e.id, e.nombre, e.tipo, "
                "(SELECT count(*) FROM relaciones r WHERE r.origen=e.id OR r.destino=e.id) AS grado, "
                "(SELECT count(*) FROM menciones m WHERE m.entidad=e.id) AS menciones "
                "FROM entidades e ORDER BY grado DESC, menciones DESC LIMIT ?", (int(maximo),))]

    def unir(self, queda: int, otras: list[int]) -> int:
        """Une entidades que son la misma (Ana = Ana Perez Gomez): todo pasa a 'queda'."""
        n = 0
        with self.mem._lock:
            db = self.mem.db
            if not db.execute("SELECT 1 FROM entidades WHERE id=?", (queda,)).fetchone():
                return 0
            for o in otras:
                if o == queda or o == self.id_usuario():
                    continue
                db.execute("UPDATE OR IGNORE relaciones SET origen=? WHERE origen=?", (queda, o))
                db.execute("UPDATE OR IGNORE relaciones SET destino=? WHERE destino=?", (queda, o))
                db.execute("DELETE FROM relaciones WHERE origen=? OR destino=?", (o, o))
                db.execute("DELETE FROM relaciones WHERE origen=destino")
                db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) "
                           "SELECT recuerdo, ? FROM menciones WHERE entidad=?", (queda, o))
                db.execute("DELETE FROM menciones WHERE entidad=?", (o,))
                # lo que el usuario aprobo quitar sigue quitado con el nodo que queda
                for a_, b_, rec in db.execute("SELECT a, b, recuerdo FROM relaciones_descartadas WHERE a=? OR b=?",
                                              (o, o)).fetchall():
                    x, y = (queda if a_ == o else a_), (queda if b_ == o else b_)
                    db.execute("DELETE FROM relaciones_descartadas WHERE a=? AND b=? AND recuerdo=?", (a_, b_, rec))
                    if x != y:
                        self._descartar(x, y, rec)
                n += db.execute("DELETE FROM entidades WHERE id=?", (o,)).rowcount
            # al juntar, un "relacionado_con" entre dos que ya tienen una relacion precisa con el mismo recuerdo
            # sobra (con otro recuerdo se queda: es otra evidencia)
            db.execute(
                "DELETE FROM relaciones WHERE tipo='relacionado_con' AND (origen=? OR destino=?) AND EXISTS ("
                "SELECT 1 FROM relaciones r2 WHERE r2.tipo<>'relacionado_con' AND r2.id<>relaciones.id AND "
                "r2.recuerdo=relaciones.recuerdo AND ("
                "(r2.origen=relaciones.origen AND r2.destino=relaciones.destino) OR "
                "(r2.origen=relaciones.destino AND r2.destino=relaciones.origen)))", (queda, queda))
        self.recargar()
        return n

    def no_unir(self) -> set[frozenset]:
        """Pares de nombres que el usuario dijo que son distintos (no se juntan nunca solos)."""
        try:
            return {frozenset(p) for p in json.loads(self.mem.meta("grafo_no_unir") or "[]") if len(p) == 2}
        except (ValueError, TypeError):
            return set()

    def marcar_distintos(self, pares: list[list[str]]) -> int:
        actuales = self.no_unir() | {frozenset((normalizar(a), normalizar(b))) for a, b in pares
                                     if normalizar(a) != normalizar(b)}
        self.mem.meta("grafo_no_unir", json.dumps(sorted(sorted(p) for p in actuales), ensure_ascii=False))
        return len(actuales)

    def se_pueden_unir(self, a: int, b: int) -> bool:
        """Dos nodos se juntan solos solo si son lo mismo por su nombre (todas las palabras del corto estan en el
        largo; en lugares, el mismo lugar), del mismo tipo, y el usuario no dijo que son distintos."""
        if a == b:
            return False
        with self.mem._lock:
            fa = self.mem.db.execute("SELECT nombre, tipo, clave FROM entidades WHERE id=?", (a,)).fetchone()
            fb = self.mem.db.execute("SELECT nombre, tipo, clave FROM entidades WHERE id=?", (b,)).fetchone()
        if not fa or not fb or USUARIO in (fa[2], fb[2]):
            return False
        if frozenset((fa[2], fb[2])) in self.no_unir():
            return False
        if fa[1] != fb[1] and "otro" not in (fa[1], fb[1]):
            return False
        if "lugar" in (fa[1], fb[1]):
            return mismo_lugar(fa[0], fb[0])
        ta = {w for w in normalizar(fa[0]).split() if w not in _VACIAS}
        tb = {w for w in normalizar(fb[0]).split() if w not in _VACIAS}
        corto, largo = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        return self._cabe(corto, largo)

    def restaurar_grafo(self, zip_ruta, desde_ts: float) -> dict:
        """Vuelve el grafo (entidades, relaciones, menciones, descartadas) al del respaldo. Los recuerdos no se
        tocan; los creados o cambiados despues del respaldo se vuelven a leer (enlazado=0), y lo que apunta a un
        recuerdo que ya no existe se quita."""
        import tempfile as _tf
        import zipfile as _zf
        from pathlib import Path as _P
        tablas = ("entidades", "relaciones", "menciones", "relaciones_descartadas", "dudas")
        rep = {}
        with _tf.TemporaryDirectory() as tmp:
            with _zf.ZipFile(zip_ruta) as z:
                z.extract("memoria.db", tmp)
            ruta = str(_P(tmp) / "memoria.db")
            with self.mem._lock:
                db = self.mem.db
                db.execute("ATTACH DATABASE ? AS viejo", (ruta,))
                try:
                    db.execute("BEGIN")
                    for t in tablas:
                        if not db.execute("SELECT 1 FROM viejo.sqlite_master WHERE type='table' AND name=?",
                                          (t,)).fetchone():
                            continue
                        cols = [c[1] for c in db.execute(f"PRAGMA table_info({t})")]
                        viejas = {c[1] for c in db.execute(f"PRAGMA viejo.table_info({t})")}
                        comunes = ",".join(c for c in cols if c in viejas)
                        db.execute(f"DELETE FROM main.{t}")
                        db.execute(f"INSERT INTO main.{t} ({comunes}) SELECT {comunes} FROM viejo.{t}")
                        rep[t] = db.execute(f"SELECT count(*) FROM main.{t}").fetchone()[0]
                    rep["sin_recuerdo_quitadas"] = db.execute(
                        "DELETE FROM relaciones WHERE recuerdo NOT IN (SELECT id FROM recuerdos)").rowcount
                    db.execute("DELETE FROM menciones WHERE recuerdo NOT IN (SELECT id FROM recuerdos)")
                    # lo nuevo o cambiado despues del respaldo: el grafo lo vuelve a leer
                    rep["a_releer"] = db.execute(
                        "UPDATE recuerdos SET enlazado=0 WHERE creado > ? OR id IN (SELECT recuerdo FROM bitacora "
                        "WHERE ts > ? AND accion IN ('actualizado', 'creado', 'restaurado'))",
                        (desde_ts, desde_ts)).rowcount
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise
                finally:
                    db.execute("DETACH DATABASE viejo")
        self.recargar()
        return rep

    def palabra_suelta(self, entidad: int) -> bool:
        """Una sola palabra en minusculas ("rapido", "familia"): no es un nombre propio."""
        with self.mem._lock:
            f = self.mem.db.execute("SELECT nombre FROM entidades WHERE id=?", (entidad,)).fetchone()
        n = (f[0] if f else "").strip()
        return bool(n) and len(n.split()) == 1 and n == n.lower()

    def nombrada_en_recuerdos(self, entidad: int) -> bool:
        """Algun recuerdo que la menciona tiene su nombre escrito: no se borra sola aunque este suelta."""
        with self.mem._lock:
            db = self.mem.db
            f = db.execute("SELECT nombre FROM entidades WHERE id=?", (entidad,)).fetchone()
            if not f:
                return False
            textos = [x[0] for x in db.execute(
                "SELECT r.texto FROM menciones m JOIN recuerdos r ON r.id=m.recuerdo WHERE m.entidad=?", (entidad,))]
        return any(self.nombre_en(f[0], t) for t in textos)

    def borrar_entidad(self, entidad: int) -> bool:
        """Quita una entidad sin valor (una palabra suelta como 'rapido' o 'persona')."""
        if entidad == self.id_usuario():
            return False
        with self.mem._lock:
            db = self.mem.db
            db.execute("DELETE FROM relaciones WHERE origen=? OR destino=?", (entidad, entidad))
            db.execute("DELETE FROM menciones WHERE entidad=?", (entidad,))
            ok = db.execute("DELETE FROM entidades WHERE id=?", (entidad,)).rowcount > 0
        self.recargar()
        return ok

    def unir_nombre_del_usuario(self) -> int:
        """Si el usuario dijo su nombre ("El usuario se llama Juan ..."), la entidad con ese nombre es el mismo
        usuario: se une a su nodo (asi no quedan dos 'yo' en el grafo)."""
        with self.mem._lock:
            filas = [f[0] for f in self.mem.db.execute(
                "SELECT texto FROM recuerdos WHERE (origen='usuario' OR fijo=1) AND texto LIKE '%se llama%'")]
        nombres = set()
        for t in filas:
            m = re.search(r"\b[Ee]l usuario se llama ([^,.;]+?)(?:\s+y\s|,|\.|;|$)", t)
            if m:
                nombres.add(normalizar(m.group(1)))
        if not nombres:
            return 0
        with self.mem._lock:
            otras = [f[0] for f in self.mem.db.execute("SELECT id, clave FROM entidades WHERE clave != ?", (USUARIO,))
                     if f[1] in nombres]
        return self.unir(self.id_usuario(), otras) if otras else 0

    def reparar_identidades(self) -> dict:
        """Revisa las personas que ya estan en el grafo con lo que el usuario dijo de quien es quien:
        - el mismo usuario con otro nombre ("Pedro", "Juan Pedro") se une a su nodo;
        - un familiar con nombre generico ("Hijo") o incompleto pasa a su nombre completo;
        - un nombre que puede ser de dos (el usuario y su hijo se llaman igual) y cuyo recuerdo no lo aclara se
          quita y sus recuerdos se vuelven a enlazar (si sigue sin saberse, queda como duda para averiguarla);
        - relaciones de familia al reves ("el hijo padre_de el usuario") se corrigen;
        - duplicados que solo cambian por un prefijo ("Grupo de WhatsApp X" y "X") se unen."""
        ident = self.identidades()
        rep = {"al_usuario": 0, "familia": 0, "dudas": 0, "parentesco": 0, "duplicados": 0}
        yo = self.id_usuario()
        with self.mem._lock:
            ents = [dict(f) for f in self.mem.db.execute(
                "SELECT id, clave, nombre, tipo FROM entidades WHERE clave != ? AND tipo IN ('persona', 'otro')",
                (USUARIO,))]
        for e in ents:
            with self.mem._lock:
                recs = [tuple(f) for f in self.mem.db.execute(
                    "SELECT r.id, r.texto FROM menciones m JOIN recuerdos r ON r.id=m.recuerdo WHERE m.entidad=?",
                    (e["id"],))]
            res = self.resolver(e["nombre"], " ".join(t for _, t in recs), ident)
            if res is None:
                continue
            if res[0] == "?":
                # no se sabe de quien es: fuera del grafo, y sus recuerdos se vuelven a leer con quien es quien
                self.borrar_entidad(e["id"])
                with self.mem._lock:
                    for rid, _ in recs:
                        self.mem.db.execute("UPDATE recuerdos SET enlazado=0 WHERE id=?", (rid,))
                rep["dudas"] += 1
                continue
            if res[0] == USUARIO:
                rep["al_usuario"] += self.unir(yo, [e["id"]])
                continue
            if e["clave"] == res[0]:
                continue
            with self.mem._lock:
                canon = self.mem.db.execute("SELECT id FROM entidades WHERE clave=?", (res[0],)).fetchone()
                if not canon:  # se le pone su nombre completo
                    self.mem.db.execute("UPDATE entidades SET clave=?, nombre=?, tipo='persona' WHERE id=?",
                                        (res[0], res[1], e["id"]))
                    rep["familia"] += 1
            if canon:
                rep["familia"] += self.unir(canon[0], [e["id"]])
        self.recargar()
        rep["parentesco"] = self.corregir_parentesco(ident)
        rep["duplicados"] = self.unir_duplicados()
        return rep

    def corregir_parentesco(self, ident: dict | None = None) -> int:
        """Con el rol que dijo el usuario (su hijo se llama X), la relacion entre X y el usuario es una sola:
        "X hijo_de Tu". Las que contradicen eso (X padre_de Tu, Tu hijo_de X...) se corrigen."""
        ident = ident or self.identidades()
        yo, n = self.id_usuario(), 0
        with self.mem._lock:
            db = self.mem.db
            for rol, f in ident["familia"].items():
                fila = db.execute("SELECT id FROM entidades WHERE clave=?", (f["clave"],)).fetchone()
                if not fila:
                    continue
                el, bien = fila[0], _ROL_DE.get(rol)
                if not bien:
                    continue
                malas = [dict(x) for x in db.execute(
                    "SELECT id, origen, tipo, destino, recuerdo FROM relaciones WHERE "
                    "((origen=? AND destino=?) OR (origen=? AND destino=?))", (el, yo, yo, el))]
                for r in malas:
                    if r["tipo"] not in _REL_FAMILIA or (r["origen"] == el and r["tipo"] == bien):
                        continue
                    # "Tu padre_de X" dice lo mismo que "X hijo_de Tu": se deja una sola, la del rol
                    db.execute("DELETE FROM relaciones WHERE id=?", (r["id"],))
                    db.execute("INSERT OR IGNORE INTO relaciones (origen, tipo, destino, recuerdo, creado) "
                               "VALUES (?,?,?,?,?)", (el, bien, yo, r["recuerdo"], time.time()))
                    n += 1
        return n

    def unir_duplicados(self) -> int:
        """"Grupo de WhatsApp VECINOS UNIDOS" y "VECINOS UNIDOS" son lo mismo: queda la mas conectada, con el
        nombre mas completo."""
        def base(clave: str) -> str:
            for p in _PREFIJOS:
                if clave.startswith(p):
                    clave = clave[len(p):]
                    break
            # "SPRINGFIELD TOOLS INC" y "Springfield Tools": la misma empresa
            return re.sub(r"(?: (?:inc|llc|corp|corporation|co|ltd|pa|pllc|sa))+$", "", clave)
        grupos: dict[str, list[dict]] = {}
        for e in self.lista(5000):
            if e["id"] == self.id_usuario():
                continue
            b = base(normalizar(e["nombre"]))
            if len(b) >= 4:
                grupos.setdefault(b, []).append(e)
        # "Asistente Nube (Nubi)" y "Nubi": el nombre entre parentesis es el mismo. Solo si una sola entidad lo dice entre
        # parentesis (dos seguros "(HMO)" no se unen con "HMO") y el parentesis no es una fecha o un numero
        todas = {e["id"]: e for e in self.lista(5000)}
        por_nombre = {normalizar(e["nombre"]): e for e in todas.values()}
        reclamos: dict[str, list[dict]] = {}
        for e in todas.values():
            m = re.search(r"\(([^)]+)\)\s*$", e["nombre"])
            # solo nombres de algo o alguien ("Asistente Nube (Nubi)"); en un evento el parentesis es un lugar o una fecha
            # ("Amenazas (Cuba)" no es otro nombre de Cuba)
            if (m and e["tipo"] in ("persona", "organizacion", "mascota")
                    and re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]", m.group(1)) and not re.search(r"\d", m.group(1))):
                reclamos.setdefault(normalizar(m.group(1)), []).append(e)
        n = 0
        for alias, duenos in reclamos.items():
            otra = por_nombre.get(alias)
            if (len(duenos) == 1 and otra and otra["id"] != duenos[0]["id"] and otra["id"] != self.id_usuario()
                    and otra["tipo"] not in ("lugar", "evento")):
                n += self.unir(duenos[0]["id"], [otra["id"]])
        vivos = {x["id"] for x in self.lista(5000)} if n else set(todas)
        for g in grupos.values():
            g = [e for e in g if e["id"] in vivos]
            if len(g) < 2:
                continue
            g.sort(key=lambda e: (e["grado"] + e["menciones"], len(e["nombre"])), reverse=True)
            queda = g[0]
            largo = max(g, key=lambda e: len(e["nombre"]))
            n += self.unir(queda["id"], [e["id"] for e in g[1:]])
            if largo["id"] != queda["id"]:
                with self.mem._lock:
                    self.mem.db.execute("UPDATE entidades SET nombre=? WHERE id=?", (largo["nombre"], queda["id"]))
        if n:
            self.recargar()
        return n

    def dudas_pendientes(self, limite: int = 30) -> list[dict]:
        with self.mem._lock:
            return [dict(f) | {"candidatos": json.loads(f["candidatos"])} for f in self.mem.db.execute(
                "SELECT d.recuerdo, d.nombre, d.candidatos, r.texto, r.origen, r.confianza FROM dudas d "
                "JOIN recuerdos r ON r.id=d.recuerdo WHERE d.decision IS NULL ORDER BY d.creado LIMIT ?",
                (int(limite),))]

    def decidir_duda(self, recuerdo: int, nombre: str, decision: str) -> bool:
        """Ya se sabe de quien habla (o "no_se"): el recuerdo se vuelve a enlazar con eso."""
        with self.mem._lock:
            ok = self.mem.db.execute("UPDATE dudas SET decision=? WHERE recuerdo=? AND nombre=?",
                                     (decision, recuerdo, nombre)).rowcount > 0
            if ok and decision != "no_se":
                self.mem.db.execute("UPDATE recuerdos SET enlazado=0 WHERE id=?", (recuerdo,))
        return ok

    def quien_es_quien(self, ident: dict | None = None) -> str:
        """Para los modelos que arman el grafo: los nombres exactos del usuario y su familia."""
        ident = ident or self.identidades()
        lineas = []
        if ident["usuario"]["nombre"]:
            otros = sorted(n for n in ident["usuario"]["nombres"] if n != normalizar(ident["usuario"]["nombre"]))
            lineas.append(f'- "Usuario" = {ident["usuario"]["nombre"]}' +
                          (f" (tambien le dicen: {', '.join(otros)})" if otros else ""))
        for rol, f in ident["familia"].items():
            lineas.append(f'- {rol} del usuario = "{f["nombre"]}"')
        return "\n".join(lineas)

    # relaciones que solo pueden tener UN valor actual (una direccion, un empleo, una abogada...)
    UNICAS = {"vive_en": "vivio_en", "trabaja_en": "trabajo_en", "trabaja_como": "trabajo_como",
              "abogada_de": "fue_abogada_de", "abogado_de": "fue_abogado_de", "paralegal_de": "fue_paralegal_de",
              "esposa_de": "fue_esposa_de", "esposo_de": "fue_esposo_de", "tiene_carro": "tuvo_carro",
              "estudia_en": "estudio_en"}

    PASADOS = set(UNICAS.values()) | {"fue_abogada_de", "fue_abogado_de", "fue_esposa_de", "fue_esposo_de",
                                      "fue_paralegal_de", "vivio_en", "trabajo_en", "trabajo_como", "estudio_en"}

    # "X abogada_de Tu": varias personas apuntan al mismo (su abogado actual es uno solo; los demas fueron)
    VARIOS_ACTUALES = {"trabaja_en"}  # (el pasado "trabajo_en" se sigue poniendo a mano o por fecha)
    HACIA = {"abogada_de": "abogado", "abogado_de": "abogado", "esposa_de": "pareja", "esposo_de": "pareja"}

    def conflictos(self) -> list[dict]:
        """La misma persona con dos 'vive_en' (o dos empleos, dos abogadas...): solo uno puede ser el actual."""
        with self.mem._lock:
            db = self.mem.db
            marcas = ",".join("?" * len(self.UNICAS))
            grupos = []
            hacia = ",".join("?" * len(self.HACIA))
            for f in db.execute(
                    f"SELECT destino FROM relaciones WHERE tipo IN ({hacia}) GROUP BY destino "
                    f"HAVING count(DISTINCT origen) > 1", list(self.HACIA)):
                quien = db.execute("SELECT nombre FROM entidades WHERE id=?", (f["destino"],)).fetchone()
                destinos = [dict(d) for d in db.execute(
                    f"SELECT DISTINCT r.origen AS id, e.nombre, r.tipo, (SELECT group_concat(substr(x.texto,1,220), "
                    f"' | ') FROM recuerdos x WHERE x.id IN (SELECT recuerdo FROM relaciones r2 WHERE "
                    f"r2.origen=r.origen AND r2.destino=r.destino AND r2.tipo=r.tipo)) AS fuentes FROM relaciones r "
                    f"JOIN entidades e ON e.id=r.origen WHERE r.destino=? AND r.tipo IN ({hacia})",
                    (f["destino"], *self.HACIA))]
                grupos.append({"destino": f["destino"], "quien": quien[0] if quien else "?", "tipo": "abogado/pareja",
                               "hacia": True, "destinos": destinos})
            for f in db.execute(
                    f"SELECT origen, tipo FROM relaciones WHERE tipo IN ({marcas}) GROUP BY origen, tipo "
                    f"HAVING count(DISTINCT destino) > 1", list(self.UNICAS)):
                if f["tipo"] in self.VARIOS_ACTUALES:
                    continue  # se puede trabajar en dos sitios a la vez: no se pasa ninguno a historia
                quien = db.execute("SELECT nombre FROM entidades WHERE id=?", (f["origen"],)).fetchone()
                destinos = [dict(d) for d in db.execute(
                    "SELECT DISTINCT r.destino AS id, e.nombre, (SELECT group_concat(substr(x.texto,1,220), ' | ') "
                    "FROM recuerdos x WHERE x.id IN (SELECT recuerdo FROM relaciones r2 WHERE r2.origen=r.origen "
                    "AND r2.tipo=r.tipo AND r2.destino=r.destino)) AS fuentes FROM relaciones r JOIN entidades e "
                    "ON e.id=r.destino WHERE r.origen=? AND r.tipo=?", (f["origen"], f["tipo"]))]
                grupos.append({"origen": f["origen"], "quien": quien[0] if quien else "?", "tipo": f["tipo"],
                               "destinos": destinos})
        return grupos

    def retipar(self, origen: int, tipo: str, destino: int, nuevo: str) -> int:
        """Corrige el tipo de una relacion ('Rosa abogada_de Tu' -> 'paralegal_de')."""
        nuevo = _tipo_relacion(nuevo)
        if not nuevo or nuevo == tipo:
            return 0
        with self.mem._lock:
            db = self.mem.db
            n = db.execute("UPDATE OR IGNORE relaciones SET tipo=?, vigente=? WHERE origen=? AND tipo=? AND destino=?",
                           (nuevo, 0 if nuevo in self.PASADOS else 1, origen, tipo, destino)).rowcount
            db.execute("DELETE FROM relaciones WHERE origen=? AND tipo=? AND destino=?", (origen, tipo, destino))
        return n

    def corregir_direcciones(self, cambios: list[dict], aplicar: bool = False) -> dict:
        """Arreglos de direccion que el usuario aprobo, uno por uno: {"id", "accion": "invertir"|"quitar"|"cambiar",
        "antes": [origen, tipo, destino], "despues": [origen, tipo, destino] (solo "cambiar")}; o {"accion": "crear",
        "despues": [origen, tipo, destino], "recuerdo"} para volver a poner, ya corregida, una aprobada que se borro
        antes de aplicarla (solo si encaja y su recuerdo la dice); o {"accion": "descartar", "antes", "recuerdo"} para
        anotar que una que ya se quito no vuelva. Lo que se quita queda anotado y ningun proceso lo vuelve a crear
        con ese recuerdo. Solo se toca una
        relacion si sigue igual que cuando se reviso; si el arreglo ya existe con el mismo recuerdo, se quita la
        repetida. Nunca toca recuerdos ni entidades. Sin "aplicar" solo dice que haria."""
        rep = {"invertidas": 0, "cambiadas": 0, "quitadas": 0, "creadas": 0, "descartadas": 0, "permitidas": 0, "repetidas_quitadas": 0,
               "no_coinciden": [],
               "aplicado": bool(aplicar)}
        with self.mem._lock:
            db = self.mem.db
            rep["relaciones_antes"] = db.execute("SELECT count(*) FROM relaciones").fetchone()[0]
            db.execute("BEGIN")
            try:
                for c in cambios:
                    rid, acc = int(c.get("id") or 0), str(c.get("accion") or "")
                    if acc == "permitir":  # el usuario cambio de idea (o el motivo ya no existe): puede volver
                        par, rec = list(c.get("antes") or []), int(c.get("recuerdo") or 0)
                        if len(par) != 3 or not db.execute(
                                "DELETE FROM relaciones_descartadas WHERE a=? AND b=? AND recuerdo=?",
                                (min(int(par[0]), int(par[2])), max(int(par[0]), int(par[2])), rec)).rowcount:
                            rep["no_coinciden"].append(rid)
                            continue
                        rep["permitidas"] += 1
                        continue
                    if acc == "descartar":  # ya no esta (se quito antes): solo que no vuelva
                        par, rec = list(c.get("antes") or []), int(c.get("recuerdo") or 0)
                        if len(par) != 3 or not rec:
                            rep["no_coinciden"].append(rid)
                            continue
                        self._descartar(int(par[0]), int(par[2]), rec)
                        rep["descartadas"] += 1
                        continue
                    if acc == "crear":
                        desp, rec = list(c.get("despues") or []), int(c.get("recuerdo") or 0)
                        x = db.execute("SELECT texto FROM recuerdos WHERE id=?", (rec,)).fetchone()
                        if len(desp) != 3 or not x:
                            rep["no_coinciden"].append(rid)
                            continue
                        # una entidad que se borro sola: {"nombre", "tipo"}, solo si su recuerdo la nombra
                        for j in (0, 2):
                            if isinstance(desp[j], dict):
                                nom, tip = str(desp[j].get("nombre") or ""), str(desp[j].get("tipo") or "otro")
                                eid = self._entidad(nom, tip if tip in TIPOS else "otro", time.time()) \
                                    if nom and self.nombre_en(nom, x[0]) else None
                                if eid:
                                    db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)",
                                               (rec, eid))
                                desp[j] = eid or 0
                        o, t, d = int(desp[0]), canon_relacion(str(desp[1]))[0], int(desp[2])
                        if self._orientar(t, o, d, x[0])[0] != "bien" or not self._relacion_valida(t, o, d, x[0]):
                            rep["no_coinciden"].append(rid)
                            continue
                        rep["creadas"] += db.execute(
                            "INSERT OR IGNORE INTO relaciones (origen, tipo, destino, recuerdo, creado, revisada) "
                            "VALUES (?,?,?,?,?,1)", (o, t, d, rec, time.time())).rowcount
                        familia = self._familia_nombrada(x[0])
                        for e in (o, d):  # su recuerdo la menciona: que la verificacion de cada hora no la quite
                            n = db.execute("SELECT nombre FROM entidades WHERE id=?", (e,)).fetchone()
                            if e != self.id_usuario() and n and (self.nombre_en(n[0], x[0]) or e in familia):
                                db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)", (rec, e))
                        continue
                    f = db.execute("SELECT origen, tipo, destino, recuerdo FROM relaciones WHERE id=?",
                                   (rid,)).fetchone()
                    antes = list(c.get("antes") or [])
                    igual = bool(f) and len(antes) == 3 and [f[0], f[1], f[2]] == [int(antes[0]), str(antes[1]),
                                                                                   int(antes[2])]
                    if not igual or acc not in ("invertir", "quitar", "cambiar"):
                        rep["no_coinciden"].append(rid)  # cambio desde que se reviso: no se toca
                        continue
                    if acc == "quitar":
                        db.execute("DELETE FROM relaciones WHERE id=?", (rid,))
                        self._descartar(f[0], f[2], f[3])  # que ningun proceso la vuelva a crear
                        rep["quitadas"] += 1
                        continue
                    if acc == "invertir":
                        o, t, d = f[2], f[1], f[0]
                    else:
                        desp = list(c.get("despues") or [])
                        if len(desp) != 3 or not all(db.execute("SELECT 1 FROM entidades WHERE id=?", (int(x),))
                                                     .fetchone() for x in (desp[0], desp[2])):
                            rep["no_coinciden"].append(rid)
                            continue
                        o, t, d = int(desp[0]), canon_relacion(str(desp[1]))[0], int(desp[2])
                        if {o, d} != {f[0], f[2]}:
                            self._descartar(f[0], f[2], f[3])  # la relacion era entre otras dos: esa no vuelve
                    if db.execute("SELECT 1 FROM relaciones WHERE origen=? AND tipo=? AND destino=? AND recuerdo=? "
                                  "AND id<>?", (o, t, d, f[3], rid)).fetchone():
                        db.execute("DELETE FROM relaciones WHERE id=?", (rid,))  # ya estaba bien: sobra
                        rep["repetidas_quitadas"] += 1
                        continue
                    db.execute("UPDATE relaciones SET origen=?, tipo=?, destino=?, revisada=1 WHERE id=?",
                               (o, t, d, rid))
                    if acc == "cambiar" and t != f[1]:  # el tipo nuevo dice si es actual o historia
                        pasado = t in self.PASADOS
                        db.execute("UPDATE relaciones SET vigente=?, hasta=CASE WHEN ? THEN hasta ELSE NULL END "
                                   "WHERE id=?", (0 if pasado else 1, int(pasado), rid))
                    rep["invertidas" if acc == "invertir" else "cambiadas"] += 1
                rep["relaciones_despues"] = db.execute("SELECT count(*) FROM relaciones").fetchone()[0]
                rep["sospechosas_despues"] = len(relaciones_sospechosas(db))
                db.execute("COMMIT" if aplicar else "ROLLBACK")
            except Exception:
                db.execute("ROLLBACK")
                raise
        if aplicar:
            self.recargar()
        return rep

    def migrar_vocabulario(self, aplicar: bool = False) -> dict:
        """Fase 3: lleva los tipos de relacion libres al vocabulario cerrado (el original queda en "etiqueta"), pone
        tipo a las entidades "otro"/"objeto" que por su nombre son documento, norma, medicamento o cuenta, y llena
        "desde" con la fecha del recuerdo. No borra ninguna relacion ni entidad. Sin aplicar: solo cuenta."""
        with self.mem._lock:
            db = self.mem.db
            rels = db.execute("SELECT r.id, r.tipo, r.etiqueta, r.desde, x.texto FROM relaciones r "
                              "LEFT JOIN recuerdos x ON x.id = r.recuerdo").fetchall()
            ents = db.execute("SELECT id, nombre, tipo FROM entidades WHERE tipo IN ('otro', 'objeto')").fetchall()
            cambios_rel, cambios_ent, fechas = [], [], 0
            for r in rels:
                nuevo, etq = canon_relacion(r["tipo"])
                if nuevo != r["tipo"]:
                    cambios_rel.append((r["id"], r["tipo"], nuevo, r["etiqueta"] or etq))
                if not r["desde"] and r["texto"] and fechas_en(r["texto"]):
                    fechas += 1
            for e in ents:
                t = tipo_para_otro(e["nombre"]) if e["tipo"] == "otro" else tipo_por_nombre(e["nombre"])
                if t and t != e["tipo"]:
                    cambios_ent.append((e["id"], e["nombre"], e["tipo"], t))
            antes = {"tipos_en_uso": len({r["tipo"] for r in rels}), "relaciones": len(rels)}
            if aplicar:
                db.execute("BEGIN")
                for id_, _viejo, nuevo, etq in cambios_rel:
                    # si ya existe la misma relacion con el tipo nuevo (mismo recuerdo), queda esa y esta se une
                    if db.execute("UPDATE OR IGNORE relaciones SET tipo=?, etiqueta=coalesce(etiqueta, ?) WHERE id=?",
                                  (nuevo, etq, id_)).rowcount == 0:
                        db.execute("UPDATE relaciones SET etiqueta=coalesce(etiqueta, ?) WHERE id=?", (etq, id_))
                for id_, _n, _v, t in cambios_ent:
                    db.execute("UPDATE entidades SET tipo=? WHERE id=?", (t, id_))
                for r in rels:
                    if not r["desde"] and r["texto"] and (fs := fechas_en(r["texto"])):
                        db.execute("UPDATE relaciones SET desde=? WHERE id=?", (fs[0], r["id"]))
                # las "relacionado_con" se vuelven a intentar precisar, ahora con la lista cerrada (en el orden del
                # grafo de cada noche, con la cita del recuerdo como prueba)
                db.execute("UPDATE relaciones SET revisada=0 WHERE tipo='relacionado_con'")
                db.execute("COMMIT")
            tipos = [f[0] for f in db.execute("SELECT tipo FROM relaciones")]
            ents_t = [f[0] for f in db.execute("SELECT tipo FROM entidades")]
        return {"aplicado": aplicar, "antes": antes, "relaciones_a_cambiar": len(cambios_rel),
                "entidades_a_cambiar": len(cambios_ent), "fechas_a_poner": fechas,
                "ejemplos_rel": [f"{v} -> {n}" for _, v, n, _ in cambios_rel[:15]],
                "ejemplos_ent": [f"{n} ({v} -> {t})" for _, n, v, t in cambios_ent[:15]],
                "ahora": {"tipos_en_uso": len(set(tipos)),
                          "relacionado_con_pct": round(100 * tipos.count("relacionado_con") / max(1, len(tipos)), 1),
                          "otro_pct": round(100 * ents_t.count("otro") / max(1, len(ents_t)), 1)}}

    def pasar_a_pasado_hacia(self, origen: int, tipo: str, destino: int) -> int:
        """'Pedro abogado_de Tu' (un abogado anterior) -> 'fue_abogado_de'."""
        pasados = {"abogada_de": "fue_abogada_de", "abogado_de": "fue_abogado_de", "esposa_de": "fue_esposa_de",
                   "esposo_de": "fue_esposo_de"}
        return self.retipar(origen, tipo, destino, pasados[tipo]) if tipo in pasados else 0

    def pasar_a_pasado(self, origen: int, tipo: str, destino: int) -> int:
        """'vive_en' viejo -> 'vivio_en' (se conserva la historia, pero ya no es lo actual)."""
        pasado = self.UNICAS.get(tipo)
        if not pasado:
            return 0
        with self.mem._lock:
            db = self.mem.db
            n = db.execute("UPDATE OR IGNORE relaciones SET tipo=?, vigente=0, hasta=coalesce(hasta, date('now')) "
                           "WHERE origen=? AND tipo=? AND destino=?", (pasado, origen, tipo, destino)).rowcount
            db.execute("DELETE FROM relaciones WHERE origen=? AND tipo=? AND destino=?", (origen, tipo, destino))
        return n

    def alcanzables(self) -> set[int]:
        """Entidades que llegan al usuario por algun camino de relaciones (todo lo que esta en su memoria llego por
        algo que tiene que ver con el, directo o indirecto: eso tiene que verse en el grafo)."""
        yo = self.id_usuario()
        with self.mem._lock:
            filas = self.mem.db.execute("SELECT origen, destino FROM relaciones").fetchall()
        ady: dict[int, set[int]] = {}
        for a, b in filas:
            ady.setdefault(a, set()).add(b)
            ady.setdefault(b, set()).add(a)
        vistos, pila = {yo}, [yo]
        while pila:
            for y in ady.get(pila.pop(), ()):
                if y not in vistos:
                    vistos.add(y)
                    pila.append(y)
        return vistos

    def aisladas(self, maximo: int = 60) -> list[dict]:
        """Entidades SIN CAMINO al usuario (sueltas o en un grupo aparte), con los recuerdos que las mencionan, para
        conectarlas con una relacion que digan esos recuerdos."""
        llegan = self.alcanzables()
        with self.mem._lock:
            db = self.mem.db
            ents = [dict(f) for f in db.execute("SELECT id, nombre, tipo FROM entidades WHERE clave != ?", (USUARIO,))
                    if f["id"] not in llegan][:int(maximo)]
            for e in ents:
                e["recuerdos"] = [dict(f) for f in db.execute(
                    "SELECT r.id, r.texto FROM menciones m JOIN recuerdos r ON r.id=m.recuerdo "
                    "WHERE m.entidad=? ORDER BY r.usado DESC LIMIT 3", (e["id"],))]
        return ents

    @staticmethod
    def nombre_en(nombre: str, texto: str) -> bool:
        """El nombre esta escrito en el texto (completo, sin lo de entre parentesis, o solo lo de entre parentesis):
        asi se comprueba que un recuerdo de verdad habla de esa entidad."""
        dentro = re.findall(r"\(([^)]*)\)", nombre)
        variantes = [nombre, re.sub(r"\([^)]*\)", " ", nombre), *dentro]
        palabras = palabras_con_alias(texto)
        for v in variantes:
            toks = [t for t in normalizar(v).split() if len(t) >= 3 and t not in _VACIAS]
            if toks and all(t in palabras for t in toks):
                return True
        return False

    def verificar_relaciones(self) -> dict:
        """Cada relacion tiene que estar respaldada por su recuerdo: los dos extremos tienen que aparecer en el (el
        usuario esta implicito: todo recuerdo es de su vida). Si el nombre esta escrito pero faltaba la mencion, se
        agrega; si no esta, la relacion no se puede comprobar y se quita."""
        yo = self.id_usuario()
        rep = {"menciones": 0, "quitadas": 0}
        with self.mem._lock:
            db = self.mem.db
            men = set(map(tuple, db.execute("SELECT recuerdo, entidad FROM menciones").fetchall()))
            filas = db.execute(
                "SELECT r.id, r.origen, r.destino, r.recuerdo, a.nombre AS na, b.nombre AS nb, x.texto "
                "FROM relaciones r JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino "
                "JOIN recuerdos x ON x.id=r.recuerdo").fetchall()
            familia: dict[int, set[int]] = {}
            for f in filas:
                for e, nombre in ((f["origen"], f["na"]), (f["destino"], f["nb"])):
                    if e == yo or (f["recuerdo"], e) in men:
                        continue
                    if f["recuerdo"] not in familia:  # "su esposa Marta" nombra a la esposa aunque no diga apellidos
                        familia[f["recuerdo"]] = self._familia_nombrada(f["texto"])
                    if self.nombre_en(nombre, f["texto"]) or e in familia[f["recuerdo"]]:
                        db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)", (f["recuerdo"], e))
                        men.add((f["recuerdo"], e))
                        rep["menciones"] += 1
                    else:
                        rep["quitadas"] += db.execute("DELETE FROM relaciones WHERE id=?", (f["id"],)).rowcount
                        break
            # un recuerdo ya enlazado que no nombra a nadie es de la vida del usuario: se une a el (asi ningun vector
            # queda sin relacion con el grafo)
            rep["recuerdos_al_usuario"] = db.execute(
                "INSERT OR IGNORE INTO menciones (recuerdo, entidad) SELECT r.id, ? FROM recuerdos r WHERE r.enlazado=1 "
                "AND NOT EXISTS (SELECT 1 FROM menciones m WHERE m.recuerdo=r.id)", (yo,)).rowcount
            # relaciones cuyo recuerdo ya no existe (no deberia pasar: el disparador las borra)
            rep["quitadas"] += db.execute(
                "DELETE FROM relaciones WHERE recuerdo NOT IN (SELECT id FROM recuerdos)").rowcount
        return rep

    def conectar_verificada(self, a: int | None, tipo: str, b: int | None, recuerdo: int) -> bool:
        """Como conectar, pero solo si el recuerdo nombra a los dos (o uno es el usuario)."""
        if not a or not b:
            return False
        yo = self.id_usuario()
        with self.mem._lock:
            db = self.mem.db
            f = db.execute("SELECT texto FROM recuerdos WHERE id=?", (recuerdo,)).fetchone()
            if not f:
                return False
            por_rol = self._familia_nombrada(f[0])
            for e in (a, b):
                if e == yo or e in por_rol or db.execute("SELECT 1 FROM menciones WHERE recuerdo=? AND entidad=?",
                                                         (recuerdo, e)).fetchone():
                    continue
                n = db.execute("SELECT nombre FROM entidades WHERE id=?", (e,)).fetchone()
                if not n or not self.nombre_en(n[0], f[0]):
                    return False
                db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)", (recuerdo, e))
        return self.conectar(a, tipo, b, recuerdo)

    def _familia_nombrada(self, texto: str) -> set[int]:
        """Familiares que el texto nombra por su rol ("el hijo", "su esposa"): ids de sus entidades."""
        ident = self.identidades()
        palabras = set(normalizar(texto).split())
        out = set()
        for rol, f in ident["familia"].items():
            if rol in palabras and (eid := self._nombres.get(f["clave"])):
                out.add(eid)
        # familia que ya esta en el grafo ("X esposa_de Tu"): la nombra su rol ("su esposa", si hay una sola con ese
        # rol) o su primer nombre ("su esposa Marta trabaja..." habla de "Marta Ruiz Pino")
        yo = self.id_usuario()
        if yo:
            por_rol: dict[str, set[int]] = {}
            with self.mem._lock:
                filas = self.mem.db.execute(
                    f"SELECT r.origen, r.tipo, e.nombre FROM relaciones r JOIN entidades e ON e.id=r.origen "
                    f"WHERE r.destino=? AND r.tipo IN ({','.join('?' * len(_REL_FAMILIA))})",
                    (yo, *_REL_FAMILIA)).fetchall()
            for eid, tipo, nombre in filas:
                rol = tipo.removesuffix("_de")
                por_rol.setdefault(rol, set()).add(eid)
                if _primera_palabra(nombre) in palabras:
                    out.add(eid)
            for rol, ids in por_rol.items():
                if rol in palabras and len(ids) == 1:
                    out |= ids
        return out

    def redirigir_a_familia(self) -> int:
        """'Marta pediatra_de_hijo Tu' -> 'Marta pediatra_de <el hijo>': si se sabe quien es el hijo y el
        recuerdo habla del hijo, la relacion va a el (es lo que dice la evidencia)."""
        ident = self.identidades()
        yo = self.id_usuario()
        n = 0
        with self.mem._lock:
            db = self.mem.db
            for rol, f in ident["familia"].items():
                fid = self._nombres.get(f["clave"])
                if not fid:
                    continue
                for r in db.execute(
                        "SELECT r.id, r.tipo, r.etiqueta, x.texto FROM relaciones r JOIN recuerdos x ON x.id=r.recuerdo "
                        "WHERE r.destino=? AND (r.tipo LIKE ? OR r.etiqueta LIKE ?)",
                        (yo, f"%{rol}", f"%{rol}")).fetchall():
                    # con el vocabulario cerrado, "pediatra_de_hijo" queda como medico_de y el detalle en la etiqueta
                    libre = r["etiqueta"] or r["tipo"]
                    if not re.search(rf"_de_(su_)?{rol}$", libre) or rol not in set(normalizar(r["texto"]).split()):
                        continue
                    etq = re.sub(rf"_de_(su_)?{rol}$", "_de", libre)
                    nuevo = canon_relacion(etq)[0]
                    n += db.execute("UPDATE OR IGNORE relaciones SET tipo=?, etiqueta=?, destino=? WHERE id=?",
                                    (nuevo, etq if etq != nuevo else None, fid, r["id"])).rowcount
        return n

    def relaciones_genericas(self, limite: int = 30) -> list[dict]:
        """"relacionado_con" que todavia no se intentaron precisar, con el texto de su recuerdo (la evidencia)."""
        with self.mem._lock:
            return [dict(f) for f in self.mem.db.execute(
                "SELECT r.id, a.nombre AS de, b.nombre AS a, r.recuerdo, x.texto FROM relaciones r "
                "JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino JOIN recuerdos x ON x.id=r.recuerdo "
                "WHERE r.tipo IN ('relacionado_con', 'relacionada_con') AND r.revisada=0 ORDER BY r.id LIMIT ?",
                (int(limite),))]

    # lo que el recuerdo dice con todas sus letras entre el usuario (o una organizacion) y la otra cosa: sin modelo
    _VERBO_LUGAR = (("nacio_en", r"naci[oó]"), ("vivio_en", r"vivi[oó]|resid[ií][oó]"), ("vive_en", r"vive|reside"),
                    ("estudio_en", r"estudi[oó]|se gradu[oó]"), ("trabajo_en", r"trabaj[oó]"),
                    ("trabaja_en", r"trabaja|labora"), ("estuvo_en", r"estuvo|viaj[oó] a|lleg[oó] a|fue a"))

    def precisar_por_reglas(self, maximo: int = 200) -> int:
        """Las "relacionado_con" donde la frase del recuerdo dice la relacion ("el usuario trabaja en <org>", "<org>
        esta en <direccion>") se precisan sin gastar un modelo; pasan por la misma revision de direccion y validez
        que todo lo demas."""
        n = 0
        with self.mem._lock:
            filas = self.mem.db.execute(
                "SELECT r.id, r.origen, r.destino, a.nombre na, a.tipo ta, a.clave ca, b.nombre nb, b.tipo tb, "
                "b.clave cb, x.texto FROM relaciones r JOIN entidades a ON a.id=r.origen JOIN entidades b "
                "ON b.id=r.destino JOIN recuerdos x ON x.id=r.recuerdo WHERE r.tipo IN ('relacionado_con', "
                "'relacionada_con') LIMIT ?", (int(maximo),)).fetchall()
        for f in filas:
            tipo = self._tipo_por_frase(f)
            if tipo and self.precisar(f["id"], tipo):
                n += 1
        return n

    def _tipo_por_frase(self, f) -> str | None:
        t = _sin_acentos(f["texto"])
        usuario_a, usuario_b = f["ca"] == USUARIO, f["cb"] == USUARIO
        otro_nombre, otro_tipo = (f["nb"], f["tb"]) if usuario_a else (f["na"], f["ta"])
        w = _primera_palabra(otro_nombre)
        if not w:
            return None
        if usuario_a or usuario_b:
            if otro_tipo in ("lugar", "organizacion"):
                for tipo, verbo in self._VERBO_LUGAR:
                    if re.search(rf"(?<!del )\busuario\s+(?:[^\s.;]+\s+){{0,10}}?(?:{verbo})\b[^.;]{{0,90}}?\b{re.escape(w)}",
                                 t):
                        return tipo
            return None
        # una organizacion y un lugar: "<org> esta en / ubicada en / queda en <lugar>" o la direccion de la org
        if {f["ta"], f["tb"]} == {"organizacion", "lugar"}:
            org = f["na"] if f["ta"] == "organizacion" else f["nb"]
            lug = f["nb"] if f["ta"] == "organizacion" else f["na"]
            wo, wl = _primera_palabra(org), _primera_palabra(lug)
            if wo and wl and re.search(rf"\b{re.escape(wo)}\b[^.;]{{0,80}}\b(esta|queda|ubicad[ao]|con sede|"
                                       rf"oficina[s]?|direccion)\b[^.;]{{0,60}}\b{re.escape(wl)}", t):
                return "ubicado_en"
        return None

    def precisar(self, rid: int, nuevo: str) -> bool:
        with self.mem._lock:
            nuevo, etq = canon_relacion(nuevo)
            db = self.mem.db
            f = db.execute("SELECT r.origen, r.destino, x.texto, r.recuerdo FROM relaciones r JOIN recuerdos x "
                           "ON x.id=r.recuerdo WHERE r.id=?", (rid,)).fetchone()
            if not f:
                return False
            if self._descartada(f[0], f[1], f[3]):
                db.execute("UPDATE relaciones SET revisada=1 WHERE id=?", (rid,))
                return False
            acc, nuevo = self._orientar(nuevo, f[0], f[1], f[2] or "")
            o, d = (f[1], f[0]) if acc == "invertir" else (f[0], f[1])
            # el tipo nuevo no encaja con lo que son, o el orden de cada noche lo quitaria: queda como estaba
            if acc == "mala" or not self._relacion_valida(nuevo, o, d, f[2] or ""):
                db.execute("UPDATE relaciones SET revisada=1 WHERE id=?", (rid,))
                return False
            return db.execute(
                "UPDATE OR IGNORE relaciones SET origen=?, destino=?, tipo=?, etiqueta=coalesce(?, etiqueta), "
                "revisada=1, vigente=? WHERE id=?", (o, d, nuevo, etq, 0 if nuevo in self.PASADOS else 1, rid)
            ).rowcount > 0

    def marcar_revisadas(self, ids: list[int]):
        if ids:
            with self.mem._lock:
                self.mem.db.execute(f"UPDATE relaciones SET revisada=1 WHERE id IN ({','.join('?' * len(ids))})", ids)

    def conectar(self, a: int, tipo: str, b: int, recuerdo: int) -> bool:
        if not a or not b or a == b:
            return False
        with self.mem._lock:
            db = self.mem.db
            f = db.execute("SELECT texto FROM recuerdos WHERE id=?", (recuerdo,)).fetchone()
            if not f or self._descartada(a, b, recuerdo):
                return False
            acc, tipo_c = self._orientar(_tipo_relacion(tipo), a, b, f[0])
            if acc == "mala":
                return False
            if acc == "invertir":
                a, b = b, a
            if tipo_c != _tipo_relacion(tipo):
                tipo = tipo_c
            if not self._relacion_valida(_tipo_relacion(tipo), a, b, f[0]):
                return False
            fechas_r = fechas_en(f[0])
            return db.execute("INSERT OR IGNORE INTO relaciones (origen, tipo, destino, recuerdo, creado, etiqueta, "
                              "desde) VALUES (?,?,?,?,?,?,?)", (a, _tipo_relacion(tipo), b, recuerdo, time.time(),
                                                               _etiqueta(tipo), fechas_r[0] if fechas_r else None)
                              ).rowcount > 0

    def _descartada(self, a: int, b: int, recuerdo: int) -> bool:
        """El usuario aprobo quitar la relacion entre esas dos con ese recuerdo: no se vuelve a crear."""
        return self.mem.db.execute("SELECT 1 FROM relaciones_descartadas WHERE a=? AND b=? AND recuerdo=?",
                                   (min(a, b), max(a, b), recuerdo)).fetchone() is not None

    def _descartar(self, a: int, b: int, recuerdo: int):
        self.mem.db.execute("INSERT OR IGNORE INTO relaciones_descartadas (a, b, recuerdo, creado) VALUES (?,?,?,?)",
                            (min(a, b), max(a, b), recuerdo, time.time()))

    def _orientar(self, tipo: str, a: int, b: int, texto: str) -> tuple[str, str]:
        """orientar_relacion con las entidades de la base (quien es el usuario sale de su clave)."""
        db = self.mem.db
        ta = db.execute("SELECT tipo, nombre, clave FROM entidades WHERE id=?", (a,)).fetchone()
        tb = db.execute("SELECT tipo, nombre, clave FROM entidades WHERE id=?", (b,)).fetchone()
        if not (ta and tb):
            return "mala", tipo
        return orientar_relacion(tipo, ta[0], tb[0], texto, ta[1], tb[1], ta[2] == USUARIO, tb[2] == USUARIO)

    def _relacion_valida(self, tipo: str, a: int, b: int, texto: str) -> bool:
        db = self.mem.db
        ta = db.execute("SELECT tipo, nombre FROM entidades WHERE id=?", (a,)).fetchone()
        tb = db.execute("SELECT tipo, nombre FROM entidades WHERE id=?", (b,)).fetchone()
        return bool(ta and tb) and relacion_valida(tipo, ta[0], tb[0], texto, ta[1], tb[1])

    def _asegurar_familia(self) -> int:
        """Lo que el usuario dijo de su familia ("El hijo del usuario se llama X") esta en el grafo como relacion,
        con ese recuerdo como evidencia."""
        ident, yo, n = self.identidades(), self.id_usuario(), 0
        for rol, f in ident["familia"].items():
            bien = _ROL_DE.get(rol)
            if not bien or not yo:
                continue
            with self.mem._lock:
                db = self.mem.db
                ev = next((x for x in db.execute(
                    "SELECT id, texto FROM recuerdos WHERE (origen='usuario' OR fijo=1) AND texto LIKE ? "
                    "ORDER BY fijo DESC, id", (f"%{rol} del usuario se llama%",))
                    if normalizar(f["nombre"]) in normalizar(x["texto"])), None)
                if not ev:
                    continue
                eid = self._entidad(f["nombre"], "persona", time.time())
                if not eid:
                    continue
                db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)", (ev["id"], eid))
                hay = db.execute("SELECT 1 FROM relaciones WHERE origen=? AND destino=? AND tipo=?",
                                 (eid, yo, bien)).fetchone()
                if not hay:
                    n += db.execute("INSERT OR IGNORE INTO relaciones (origen, tipo, destino, recuerdo, creado) "
                                    "VALUES (?,?,?,?,?)", (eid, bien, yo, ev["id"], time.time())).rowcount
        return n

    def depurar(self) -> dict:
        """Orden del grafo con reglas fijas (no depende de ningun modelo), cada noche y despues de una revision:
        - nodos que son solo una fecha, un monto, un telefono o un numero de caso: fuera (el dato sigue en su recuerdo);
        - nombres con un valor de la boveda: se le quita el numero;
        - relaciones que no encajan con lo que son las entidades o que su recuerdo no dice: fuera;
        - "fue esposa de" cuando siguen casados, parentescos al reves, direcciones repetidas: se corrigen."""
        rep = {"nodos_sin_sentido": 0, "nombres_limpiados": 0, "relaciones_quitadas": 0, "direcciones_unidas": 0,
               "tipos_corregidos": 0}
        yo = self.id_usuario()
        with self.mem._lock:  # antes que nada: con el tipo equivocado, abajo se quitaria una relacion verdadera
            for rel, (lado, tipo, de) in _TIPO_POR_RELACION.items():
                rep["tipos_corregidos"] += self.mem.db.execute(
                    f"UPDATE entidades SET tipo=? WHERE id<>? AND tipo IN ({','.join('?' * len(de))}) AND id IN "
                    f"(SELECT {lado} FROM relaciones WHERE tipo=? AND vigente=1)", (tipo, yo, *de, rel)).rowcount
            ents = [dict(f) for f in self.mem.db.execute("SELECT id, clave, nombre, tipo FROM entidades")]
        for e in ents:
            if e["id"] == yo or e["clave"] == USUARIO:
                continue
            limpio = self._nombre_limpio(e["nombre"])[:80]
            if no_es_entidad(limpio):
                rep["nodos_sin_sentido"] += int(self.borrar_entidad(e["id"]))
                continue
            if limpio != e["nombre"]:
                clave = normalizar(limpio)
                with self.mem._lock:
                    otra = self.mem.db.execute("SELECT id FROM entidades WHERE clave=? AND id<>?",
                                               (clave, e["id"])).fetchone()
                    if not otra:
                        self.mem.db.execute("UPDATE entidades SET nombre=?, clave=? WHERE id=?",
                                            (limpio, clave, e["id"]))
                if otra:
                    self.unir(otra[0], [e["id"]])
                rep["nombres_limpiados"] += 1
        # una mencion sin evidencia: el recuerdo no tiene ni una palabra del nombre (un nodo inventado que se pego a
        # recuerdos que no hablan de el); se quita la mencion y lo que ese recuerdo decia de el
        rep["menciones_sin_evidencia"] = 0
        with self.mem._lock:
            db = self.mem.db
            for f in db.execute("SELECT m.recuerdo, m.entidad, e.nombre, x.texto FROM menciones m "
                                "JOIN entidades e ON e.id=m.entidad JOIN recuerdos x ON x.id=m.recuerdo "
                                "WHERE m.entidad<>?", (yo,)).fetchall():
                toks = [t for t in normalizar(f["nombre"]).split() if len(t) >= 3 and t not in _VACIAS]
                palabras = palabras_con_alias(f["texto"])
                # "cubano" habla de Cuba: una palabra del texto que empieza con la del nombre tambien cuenta
                if not toks or any(t in palabras or (len(t) >= 4 and any(p.startswith(t) for p in palabras))
                                   for t in toks) or f["entidad"] in self._familia_nombrada(f["texto"]):
                    continue
                db.execute("DELETE FROM menciones WHERE recuerdo=? AND entidad=?", (f["recuerdo"], f["entidad"]))
                db.execute("DELETE FROM relaciones WHERE recuerdo=? AND (origen=? OR destino=?)",
                           (f["recuerdo"], f["entidad"], f["entidad"]))
                rep["menciones_sin_evidencia"] += 1
        with self.mem._lock:
            db = self.mem.db
            filas = db.execute(
                "SELECT r.id, r.tipo, r.origen, r.destino, a.tipo AS ta, b.tipo AS tb, a.nombre AS na, b.nombre AS nb, "
                "x.texto FROM relaciones r "
                "JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino "
                "JOIN recuerdos x ON x.id=r.recuerdo").fetchall()
            casados = {(f["origen"], f["destino"]) for f in filas
                       if re.match(r"^(esposa|esposo|casado|casada|pareja)_(de|con)$", f["tipo"])}
            for f in filas:
                mala = not relacion_valida(f["tipo"], f["ta"], f["tb"], f["texto"], f["na"], f["nb"])
                if f["tipo"].startswith("fue_espos") and (
                        (f["origen"], f["destino"]) in casados or (f["destino"], f["origen"]) in casados):
                    mala = True  # se casaron (pasado del evento), no se divorciaron
                if mala:
                    rep["relaciones_quitadas"] += db.execute("DELETE FROM relaciones WHERE id=?", (f["id"],)).rowcount
        # la misma direccion escrita de varias formas: un solo nodo, con el nombre mas completo
        grupos: dict[str, list[dict]] = {}
        for e in self.lista(5000):
            if e["tipo"] in ("lugar", "otro") and (k := clave_direccion(e["nombre"])):
                grupos.setdefault(k, []).append(e)
        for g in grupos.values():
            if len(g) < 2:
                continue
            largo = max(g, key=lambda e: len(e["nombre"]))
            rep["direcciones_unidas"] += self.unir(largo["id"], [e["id"] for e in g if e["id"] != largo["id"]])
            with self.mem._lock:
                self.mem.db.execute("UPDATE entidades SET tipo='lugar' WHERE id=?", (largo["id"],))
        rep["familia"] = self._asegurar_familia()
        rep["parentesco"] = self.corregir_parentesco()
        rep["duplicados"] = self.unir_duplicados()
        rep["sueltas"] = self.limpiar_huerfanas()
        self.recargar()
        return rep

    def conectar_por_menciones(self, entidad: int) -> bool:
        """Ultimo recurso para no dejarla sin camino al usuario: se une, con el recuerdo que las nombra a las dos, a
        la entidad mas conectada que aparece en el mismo recuerdo Y que ya llega al usuario; si no hay ninguna, al
        usuario (todo lo que esta en su memoria tiene que ver con el, y el recuerdo es la evidencia)."""
        llegan = self.alcanzables()
        self.buscar_evidencia(entidad)
        with self.mem._lock:
            db = self.mem.db
            filas = db.execute(
                "SELECT m2.entidad, m.recuerdo, (SELECT count(*) FROM relaciones r WHERE r.origen=m2.entidad OR "
                "r.destino=m2.entidad) AS grado FROM menciones m JOIN menciones m2 ON m2.recuerdo=m.recuerdo "
                "AND m2.entidad<>m.entidad WHERE m.entidad=? ORDER BY grado DESC", (entidad,)).fetchall()
            candidatos = [(x["entidad"], x["recuerdo"]) for x in filas if x["entidad"] in llegan]
            candidatos += [(self.id_usuario(), x[0]) for x in db.execute(
                "SELECT recuerdo FROM menciones WHERE entidad=?", (entidad,))]
        # el primero que se pueda (una que el usuario aprobo quitar no se vuelve a crear: se prueba la siguiente)
        return any(self.conectar(entidad, "relacionado_con", otro, rec) for otro, rec in candidatos[:20])

    def buscar_evidencia(self, entidad: int, maximo: int = 5) -> int:
        """Una entidad sin ningun recuerdo que la mencione (se edito el recuerdo y quedo por volver a enlazar): se
        buscan los recuerdos que tienen su nombre escrito y se anotan como evidencia. Sin evidencia no se queda."""
        with self.mem._lock:
            db = self.mem.db
            if db.execute("SELECT 1 FROM menciones WHERE entidad=?", (entidad,)).fetchone():
                return 0
            f = db.execute("SELECT nombre FROM entidades WHERE id=?", (entidad,)).fetchone()
            if not f:
                return 0
            n = 0
            for r in db.execute("SELECT id, texto FROM recuerdos ORDER BY fijo DESC, usado DESC").fetchall():
                if self.nombre_en(f[0], r["texto"]):
                    n += db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)",
                                    (r["id"], entidad)).rowcount
                    if n >= maximo:
                        break
        return n

    def limpiar_huerfanas(self) -> int:
        with self.mem._lock:
            return self.mem.db.execute(
                "DELETE FROM entidades WHERE clave != ? AND id NOT IN (SELECT entidad FROM menciones) "
                "AND id NOT IN (SELECT origen FROM relaciones) AND id NOT IN (SELECT destino FROM relaciones)",
                (USUARIO,)).rowcount

    # ------------------------------------------------------------ leer (busqueda)
    def en_texto(self, texto: str, parciales: bool = True) -> list[int]:
        """Entidades nombradas en un texto (busqueda en diccionario en RAM: microsegundos)."""
        palabras = normalizar(texto).split()
        halladas: list[int] = []
        vistos: set[int] = set()
        usadas: set[int] = set()  # posiciones de palabras ya cubiertas por un nombre completo
        for n in (4, 3, 2, 1):
            for i in range(len(palabras) - n + 1):
                trozo = " ".join(palabras[i:i + n])
                eid = self._nombres.get(trozo)
                if eid and eid not in vistos and trozo != USUARIO:
                    vistos.add(eid)
                    halladas.append(eid)
                    usadas.update(range(i, i + n))
        for i, p in enumerate(palabras if parciales else ()):  # "Roberto" encuentra a "Roberto Diaz"
            ids = self._palabras.get(p, ())
            if i in usadas or not ids or len(ids) > 3:  # palabra comun a muchos: no distingue
                continue
            for eid in ids:
                if eid not in vistos:
                    vistos.add(eid)
                    halladas.append(eid)
        return halladas

    def consultar(self, consulta: str, ids_cercanos: list[int], limite: int = 12,
                  db=None) -> tuple[list[int], list[str]]:
        """Parte grafo de la busqueda hibrida.
        Semillas: entidades nombradas en la pregunta, relaciones cuyo tipo aparece en la
        pregunta ("esposa", "hermano", "trabaja"...) y entidades de los recuerdos que hallaron
        los vectores. Desde lo nombrado se dan 2 saltos; desde lo demas, 1.
        Devuelve (recuerdos ordenados por cercania en el grafo, hechos 'A relacion B')."""
        nombradas = self.en_texto(consulta)
        # nombre completo en la pregunta: punto de partida; una sola palabra comun que coincide con parte de un nombre
        # ("oficina" -> "Oficina del Sheriff") queda un paso mas lejos, detras de lo que de verdad se pregunta
        completas = set(self.en_texto(consulta, parciales=False))
        # como suele llamar a alguien sin su nombre ("la doctora del nino"), aprendido de noche: tambien punto de partida
        with contextlib.suppress(Exception):
            from . import automejora
            por_alias = automejora.entidades_por_alias(self.mem, consulta)
            nombradas += [e for e in por_alias if e not in nombradas]
            completas.update(por_alias)
        palabras = [p for p in normalizar(consulta).split() if len(p) > 3 and p not in _VACIAS][:8]
        # raiz de cada palabra para el tipo de relacion: "trabajo" tambien halla trabaja_en (no solo trabajo_en)
        raices = [p[:-1] if len(p) > 5 else p for p in palabras]
        usuario = self.id_usuario()
        lectura = db is not None and db is not self.mem.db  # la conexion de solo lectura de la busqueda
        db = db or self.mem.db
        sel = ("SELECT r.id, r.origen, r.tipo, r.destino, r.recuerdo, r.vigente, r.etiqueta, a.nombre AS na, "
               "b.nombre AS nb "
               "FROM relaciones r JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino ")
        with (self.mem._lock_lectura if lectura else self.mem._lock):
            de_vectores = [f[0] for f in db.execute(
                f"SELECT DISTINCT entidad FROM menciones WHERE recuerdo IN ({','.join('?' * len(ids_cercanos))})",
                ids_cercanos)] if ids_cercanos else []
            dist: dict[int, int] = {e: (0 if e in completas else 1) for e in nombradas}
            relaciones: dict[int, tuple] = {}
            # relaciones nombradas por su tipo ("mi esposa" -> esposa_de), solo alrededor de ti
            # o de lo que nombraste (asi "hermano" no trae a todos los hermanos del mundo)
            anclas = [usuario, *nombradas]
            if raices:
                marcas = ",".join("?" * len(anclas))
                for f in db.execute(sel + f"WHERE (r.origen IN ({marcas}) OR r.destino IN ({marcas})) AND ("
                                    + " OR ".join("r.tipo LIKE ?" for _ in raices)
                                    + ") ORDER BY r.creado DESC LIMIT 40",
                                    [*anclas, *anclas, *[f"%{p}%" for p in raices]]):
                    relaciones[f["id"]] = (0, f)
                    for e in (f["origen"], f["destino"]):
                        if e != usuario:
                            dist.setdefault(e, 0)
            for e in de_vectores:
                if e != usuario:
                    dist.setdefault(e, 1)
            if not dist and not relaciones:
                return [], []
            frontera = list(dist)
            for _ in range(2):
                if not frontera:
                    break
                marcas = ",".join("?" * len(frontera))
                nueva = []
                for f in db.execute(sel + f"WHERE r.origen IN ({marcas}) OR r.destino IN ({marcas}) "
                                          f"ORDER BY r.creado DESC LIMIT 200", frontera + frontera):
                    d = min(dist.get(f["origen"], 9), dist.get(f["destino"], 9))
                    if f["id"] not in relaciones or relaciones[f["id"]][0] > d:
                        relaciones[f["id"]] = (d, f)
                    for otro in (f["origen"], f["destino"]):
                        if otro not in dist:
                            dist[otro] = d + 1
                            if otro != usuario and d == 0:  # el usuario conecta con todo: no se expande
                                nueva.append(otro)
                frontera = nueva
            orden = sorted(relaciones.values(), key=lambda x: (x[0], -x[1]["recuerdo"]))
            hechos, recuerdos, vistos = [], [], set()
            # si sigue vigente una relacion entre los dos (trabaja_en), la misma en pasado (trabajo_en) es historia
            # del mismo hecho: decirla como "ya no es actual" confundia ("una nota dice que ya no trabajas ahi")
            actuales = {(f["origen"], f["destino"]) for _, f in orden if f["vigente"]}
            for _, f in orden:
                if not f["vigente"] and (f["origen"], f["destino"]) in actuales:
                    if f["recuerdo"] not in recuerdos:
                        recuerdos.append(f["recuerdo"])
                    continue
                # lo que ya no es actual se dice como historia (asi el modelo no lo da por vigente)
                # al modelo, la palabra mas precisa: la etiqueta original ("pediatra de") si la hay, si no el tipo
                rel_txt = (f["etiqueta"] or f["tipo"]).replace("_", " ")
                texto = f"{f['na']} {rel_txt} {f['nb']}" + ("" if f["vigente"] else " (ya no es actual)")
                # "X relacionado con Y" no le dice nada al modelo y lo invitaba a inventar una conexion: su recuerdo
                # si cuenta (abajo), el hecho no se le muestra
                if f["tipo"] != "relacionado_con" and texto not in vistos and len(hechos) < limite:
                    vistos.add(texto)
                    hechos.append(texto)
                if f["recuerdo"] not in recuerdos:
                    recuerdos.append(f["recuerdo"])
            if nombradas:  # recuerdos que mencionan lo que nombraste
                marcas = ",".join("?" * len(nombradas))
                for f in db.execute(f"SELECT recuerdo FROM menciones WHERE entidad IN ({marcas}) "
                                    f"ORDER BY recuerdo DESC LIMIT 30", nombradas):
                    if f[0] not in recuerdos:
                        recuerdos.append(f[0])
                db.execute(f"UPDATE entidades SET usado=? WHERE id IN ({marcas})", [time.time(), *nombradas])
        return recuerdos, hechos

    # ------------------------------------------------------------ para la app
    def mapa(self, maximo: int = 150) -> dict:
        with self.mem._lock:
            db = self.mem.db
            ents = [dict(f) for f in db.execute(
                "SELECT e.id, e.nombre, e.tipo, e.clave = ? AS es_usuario, "
                "(SELECT count(*) FROM menciones m WHERE m.entidad=e.id) AS menciones, "
                "(SELECT count(*) FROM relaciones r WHERE r.origen=e.id OR r.destino=e.id) AS grado "
                "FROM entidades e ORDER BY es_usuario DESC, grado DESC, menciones DESC, e.usado DESC LIMIT ?",
                (USUARIO, int(maximo)))]
            ids = {e["id"] for e in ents}
            rels = {}
            if ids:
                marcas = ",".join("?" * len(ids))
                for f in db.execute(
                        f"SELECT origen, tipo, destino, count(*) AS n FROM relaciones "
                        f"WHERE origen IN ({marcas}) AND destino IN ({marcas}) GROUP BY origen, tipo, destino",
                        [*ids, *ids]):
                    rels[(f["origen"], f["tipo"], f["destino"])] = f["n"]
        ents = [e for e in ents if e["grado"] or e["menciones"] or e["es_usuario"]]
        indice = {e["id"]: i for i, e in enumerate(ents)}
        aristas = {(indice[a], indice[b]): 1.0 for (a, _, b) in rels if a in indice and b in indice}
        aristas = {(min(k), max(k)): v for k, v in aristas.items()}
        pos = self.mem._acomodar(None, aristas, n=len(ents)) if ents else []
        for i, e in enumerate(ents):
            e["x"], e["y"] = round(float(pos[i][0]), 4), round(float(pos[i][1]), 4)
            e["es_usuario"] = bool(e["es_usuario"])
        return {"entidades": ents,
                "relaciones": [{"a": a, "tipo": t, "b": b, "n": n} for (a, t, b), n in rels.items()
                               if a in indice and b in indice]}

    def detalle(self, entidad: int) -> dict | None:
        with self.mem._lock:
            db = self.mem.db
            e = db.execute("SELECT id, nombre, tipo, creado FROM entidades WHERE id=?", (entidad,)).fetchone()
            if not e:
                return None
            rels = [dict(f) for f in db.execute(
                "SELECT r.origen, a.nombre AS de, r.tipo, r.destino, b.nombre AS a, count(*) AS n "
                "FROM relaciones r JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino "
                "WHERE r.origen=? OR r.destino=? GROUP BY r.origen, r.tipo, r.destino ORDER BY n DESC LIMIT 100",
                (entidad, entidad))]
            recs = [dict(f) for f in db.execute(
                "SELECT r.id, r.texto, r.tipo, r.creado FROM menciones m JOIN recuerdos r ON r.id=m.recuerdo "
                "WHERE m.entidad=? ORDER BY r.usado DESC LIMIT 50", (entidad,))]
        return {"entidad": dict(e), "relaciones": rels, "recuerdos": recs}

    # ------------------------------------------------------------ explorar (pantalla del grafo)
    def explorar(self, maximo: int = 400) -> dict:
        """Todo el grafo para filtrar en la app: entidades con sus fechas (de su nombre o de sus recuerdos), si
        tienen evidencia por confirmar y si llegan al usuario; relaciones con id, vigencia y recuerdo."""
        llegan = self.alcanzables()
        hoy = time.strftime("%Y-%m-%d")
        base = self.mapa(maximo)
        ids = [e["id"] for e in base["entidades"]]
        if not ids:
            return base | {"hoy": hoy}
        marcas = ",".join("?" * len(ids))
        with self.mem._lock:
            db = self.mem.db
            textos: dict[int, list[tuple[str, str]]] = {}
            for f in db.execute(f"SELECT m.entidad, r.texto, r.confianza FROM menciones m JOIN recuerdos r "
                                f"ON r.id=m.recuerdo WHERE m.entidad IN ({marcas})", ids):
                textos.setdefault(f[0], []).append((f[1], f[2]))
            rels = [dict(f) for f in db.execute(
                f"SELECT id, origen AS a, tipo, destino AS b, vigente, hasta, recuerdo FROM relaciones "
                f"WHERE origen IN ({marcas}) AND destino IN ({marcas})", [*ids, *ids])]
        for e in base["entidades"]:
            propias = fechas_en(e["nombre"])
            e["fechas"] = sorted({d for d in propias} if propias else
                                 {d for t, _ in textos.get(e["id"], []) for d in fechas_en(t)})[:20]
            e["por_confirmar"] = any(c == "por_confirmar" for _, c in textos.get(e["id"], []))
            e["llega"] = e["id"] in llegan
        return {"entidades": base["entidades"], "relaciones": rels, "hoy": hoy,
                "por_enlazar": self.estadisticas()["por_enlazar"]}

    def ficha(self, entidad: int) -> dict | None:
        """Inspector: la entidad, cada relacion con el texto exacto de su recuerdo (la evidencia) y los recuerdos."""
        with self.mem._lock:
            db = self.mem.db
            e = db.execute("SELECT id, nombre, tipo, creado FROM entidades WHERE id=?", (entidad,)).fetchone()
            if not e:
                return None
            rels = [dict(f) for f in db.execute(
                "SELECT r.id, r.origen, a.nombre AS de, r.tipo, r.destino, b.nombre AS a, r.vigente, r.hasta, "
                "r.recuerdo, x.texto AS evidencia, x.origen AS fuente, x.confianza, x.creado AS fecha "
                "FROM relaciones r JOIN entidades a ON a.id=r.origen JOIN entidades b ON b.id=r.destino "
                "JOIN recuerdos x ON x.id=r.recuerdo WHERE r.origen=? OR r.destino=? ORDER BY r.vigente DESC, r.id DESC "
                "LIMIT 200", (entidad, entidad))]
            recs = [dict(f) for f in db.execute(
                "SELECT r.id, r.texto, r.tipo, r.origen, r.confianza, r.creado FROM menciones m JOIN recuerdos r "
                "ON r.id=m.recuerdo WHERE m.entidad=? ORDER BY r.usado DESC LIMIT 60", (entidad,))]
        d = dict(e)
        d["fechas"] = sorted(set(fechas_en(d["nombre"])) or {x for r in recs for x in fechas_en(r["texto"])})
        d["llega"] = entidad in self.alcanzables()
        return {"entidad": d, "relaciones": rels, "recuerdos": recs}

    def buscar_nombre(self, texto: str, limite: int = 12) -> list[dict]:
        """Autocompletar: entidades cuyo nombre empieza o contiene lo escrito (sin acentos ni mayusculas)."""
        q = normalizar(texto)
        if not q:
            return []
        with self.mem._lock:
            filas = self.mem.db.execute("SELECT id, nombre, tipo, clave FROM entidades").fetchall()
        hall = [(0 if f["clave"].startswith(q) else 1 if f" {q}" in f" {f['clave']}" else 2, len(f["clave"]), dict(f))
                for f in filas if q in f["clave"]]
        return [x[2] | {"clave": None} for x in sorted(hall, key=lambda x: (x[0], x[1]))[:limite]]

    def camino(self, a: int, b: int, max_saltos: int = 6) -> list[dict]:
        """El camino mas corto entre dos entidades (sin pasar por el usuario, que conecta con todo, salvo que sea
        uno de los extremos o no haya otro), con cada relacion y su recuerdo."""
        yo = self.id_usuario()
        with self.mem._lock:
            filas = [dict(f) for f in self.mem.db.execute(
                "SELECT r.id, r.origen, r.tipo, r.destino, r.recuerdo, r.vigente, x.texto AS evidencia, "
                "ea.nombre AS de, eb.nombre AS a FROM relaciones r JOIN recuerdos x ON x.id=r.recuerdo "
                "JOIN entidades ea ON ea.id=r.origen JOIN entidades eb ON eb.id=r.destino")]

        def bfs(evitar_usuario: bool):
            ady: dict[int, list[dict]] = {}
            for f in filas:
                ady.setdefault(f["origen"], []).append(f)
                ady.setdefault(f["destino"], []).append(f)
            previo: dict[int, tuple[int, dict] | None] = {a: None}
            frontera = [a]
            for _ in range(max_saltos):
                nueva = []
                for x in frontera:
                    if evitar_usuario and x == yo and x != a:
                        continue
                    for f in ady.get(x, ()):
                        y = f["destino"] if f["origen"] == x else f["origen"]
                        if y not in previo:
                            previo[y] = (x, f)
                            if y == b:
                                pasos, z = [], b
                                while previo[z] is not None:
                                    z0, rel = previo[z]
                                    pasos.append(rel)
                                    z = z0
                                return list(reversed(pasos))
                            nueva.append(y)
                frontera = nueva
            return None
        return bfs(True) or bfs(False) or []

    def editar_entidad(self, entidad: int, nombre: str | None = None, tipo: str | None = None) -> bool:
        if entidad == self.id_usuario() and nombre:
            return False  # "Tú" no se renombra (es el centro del grafo)
        with self.mem._lock:
            db = self.mem.db
            if nombre and nombre.strip():
                clave = normalizar(nombre)
                otro = db.execute("SELECT id FROM entidades WHERE clave=? AND id<>?", (clave, entidad)).fetchone()
                if otro:
                    raise ValueError("Ya hay otra entidad con ese nombre: usa Combinar")
                db.execute("UPDATE entidades SET nombre=?, clave=? WHERE id=?", (nombre.strip()[:120], clave, entidad))
            if tipo and tipo in TIPOS:
                db.execute("UPDATE entidades SET tipo=? WHERE id=?", (tipo, entidad))
        self.recargar()
        return True

    def editar_relacion(self, rid: int, tipo: str | None = None, vigente: bool | None = None,
                        hasta: str | None = None) -> bool:
        with self.mem._lock:
            db = self.mem.db
            if not db.execute("SELECT 1 FROM relaciones WHERE id=?", (rid,)).fetchone():
                return False
            if tipo:
                db.execute("UPDATE OR IGNORE relaciones SET tipo=?, revisada=1 WHERE id=?", (_tipo_relacion(tipo), rid))
            if vigente is not None:
                db.execute("UPDATE relaciones SET vigente=? WHERE id=?", (int(bool(vigente)), rid))
            if hasta is not None:
                db.execute("UPDATE relaciones SET hasta=? WHERE id=?", (hasta[:10] or None, rid))
        return True

    def borrar_relacion(self, rid: int) -> bool:
        """La borra el usuario (desde la app o la web): queda anotada para que ningun proceso la vuelva a crear."""
        with self.mem._lock:
            f = self.mem.db.execute("SELECT origen, destino, recuerdo FROM relaciones WHERE id=?", (rid,)).fetchone()
            if not f:
                return False
            self._descartar(f[0], f[1], f[2])
            return self.mem.db.execute("DELETE FROM relaciones WHERE id=?", (rid,)).rowcount > 0

    def por_enlazar(self, limite: int = 30) -> list[dict]:
        with self.mem._lock:
            return [dict(f) for f in self.mem.db.execute(
                "SELECT id, texto, origen, confianza, creado FROM recuerdos WHERE enlazado=0 ORDER BY id DESC LIMIT ?",
                (int(limite),))]

    def enlazar_a(self, recuerdo: int, entidad: int) -> bool:
        """Bandeja: el usuario dice que este recuerdo habla de esta entidad. Queda mencionada y, si la entidad no
        tenia camino hasta el usuario, se une por este recuerdo."""
        with self.mem._lock:
            db = self.mem.db
            if not db.execute("SELECT 1 FROM recuerdos WHERE id=?", (recuerdo,)).fetchone() or \
                    not db.execute("SELECT 1 FROM entidades WHERE id=?", (entidad,)).fetchone():
                return False
            db.execute("INSERT OR IGNORE INTO menciones (recuerdo, entidad) VALUES (?,?)", (recuerdo, entidad))
            db.execute("UPDATE recuerdos SET enlazado=1 WHERE id=?", (recuerdo,))
        if entidad != self.id_usuario() and entidad not in self.alcanzables():
            self.conectar(entidad, "relacionado_con", self.id_usuario(), recuerdo)
        return True

    def crear_y_enlazar(self, recuerdo: int, nombre: str, tipo: str) -> int | None:
        with self.mem._lock:
            if not self.mem.db.execute("SELECT 1 FROM recuerdos WHERE id=?", (recuerdo,)).fetchone():
                return None
        eid = self._entidad(nombre.strip()[:120], tipo if tipo in TIPOS else "otro", time.time())
        if eid:
            self.recargar()
            self.enlazar_a(recuerdo, eid)
        return eid

    def quien_es(self, relacion: str) -> str | None:
        """'esposa' -> el nombre de la persona que es tu esposa (segun lo que sabe el grafo)."""
        usuario = self.id_usuario()
        rel = normalizar(relacion).strip()
        if not rel or usuario is None:
            return None
        with self.mem._lock:
            f = self.mem.db.execute(
                "SELECT a.nombre FROM relaciones r JOIN entidades a ON a.id=r.origen "
                "WHERE r.destino=? AND r.origen<>? AND r.tipo LIKE ? ORDER BY r.creado DESC LIMIT 1",
                (usuario, usuario, f"{rel}%")).fetchone()
        return f[0] if f else None

    def nombres_conocidos(self, n: int = 40) -> list[str]:
        """Nombres propios guardados (para que el reconocimiento de voz los escriba bien)."""
        with self.mem._lock:
            return [f[0] for f in self.mem.db.execute(
                "SELECT nombre FROM entidades WHERE clave != ? AND tipo IN "
                "('persona','lugar','organizacion','mascota','evento') ORDER BY usado DESC LIMIT ?",
                (USUARIO, n))]

    def vocabulario_voz(self, n: int = 40) -> list[str]:
        """Palabras que Whisper debe conocer: tu nombre y tu familia primero, despues las personas, lugares y
        organizaciones que mas usas, y los nombres propios que mas escribes en el chat."""
        out: list[str] = []
        with contextlib.suppress(Exception):
            ident = self.identidades()
            nombre = ident.get("usuario", {}).get("nombre") or ""
            out += [nombre] if nombre else []
            out += [str(f.get("nombre") or f.get("clave") or "").title() for f in ident.get("familia", {}).values()]
        out += self.nombres_conocidos(n)
        with contextlib.suppress(Exception), self.mem._lock:
            conteo: dict[str, int] = {}
            for (t,) in self.mem.db.execute(
                    "SELECT pregunta FROM conversaciones WHERE origen IN ('telefono','web','reloj') "
                    "ORDER BY id DESC LIMIT 600"):
                for m in re.finditer(r"(?<=[a-záéíóúñ,] )([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{2,}(?: [A-ZÁÉÍÓÚÑ][a-záéíóúñ]{2,})?)",
                                     t or ""):
                    conteo[m.group(1)] = conteo.get(m.group(1), 0) + 1
            out += [w for w, c in sorted(conteo.items(), key=lambda x: -x[1]) if c >= 2][:20]
        vistas, limpio = set(), []
        for w in out:
            w = (w or "").strip()
            # sin direcciones, fechas ni descripciones largas: gastan la pista de Whisper y no se dicen asi
            if w and w[0].isupper() and "‹" not in w and w.lower() not in vistas \
                    and not re.search(r"[\d(),/#@]", w) and len(w) <= 35 and len(w.split()) <= 4:
                vistas.add(w.lower())
                limpio.append(w)
        return limpio[:60]

    def estadisticas(self) -> dict:
        with self.mem._lock:
            db = self.mem.db
            return {"entidades": db.execute("SELECT count(*) FROM entidades").fetchone()[0],
                    "relaciones": db.execute("SELECT count(*) FROM relaciones").fetchone()[0],
                    "por_enlazar": db.execute("SELECT count(*) FROM recuerdos WHERE enlazado=0").fetchone()[0]}

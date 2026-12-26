"""Lo que Halo ya reviso en tus cuentas (banco, correo, Drive, documentos) para contestar algo: si al rato vuelves
a preguntar lo mismo, contesta al instante con eso y dice de cuando es, en vez de revisar todo otra vez (20-30 s).

- Solo preguntas de consulta (no ordenes: mandar, borrar, agendar...) y sin "hoy", "ahora", "ultimo", "nuevo".
- Dura 12 horas. Si dices "revisalo de nuevo", "otra vez" o "actualiza", revisa de verdad.
- Se guarda en esta PC (HaloStack/ya_revisado.json), como mucho 200 respuestas."""
from __future__ import annotations

import json
import re
import time
import unicodedata
from pathlib import Path

DURA = 12 * 3600
ARCHIVO = "ya_revisado.json"
NO_GUARDAR = re.compile(r"\b(manda|mandale|envia|enviale|escribe|escribele|responde|contesta|borra|elimina|agenda|"
                        r"agendame|ponme|pon|crea|cambia|llama|llamame|paga|compra|recuerdame|avisame|guarda|anota|"
                        r"hoy|ahora|ahorita|ya llego|ultimo|ultima|nuevo|nueva|nuevos|reciente|todavia|aun|"
                        r"esta semana|este mes|manana|ayer)\b")
DE_NUEVO = re.compile(r"\b(de nuevo|otra vez|nuevamente|actualiza|actualizado|revisa(?:lo)? bien|vuelve a)\b")
RELLENO = re.compile(r"^(?:oye|halo|hola|por favor|porfa|dime|me dices|sabes)\s+|\s+(?:por favor|porfa)$")


def clave(pregunta: str) -> str:
    t = unicodedata.normalize("NFKD", pregunta or "").encode("ascii", "ignore").decode().lower()
    t = " ".join(re.findall(r"[a-z0-9]+", t))
    for _ in range(3):
        t = RELLENO.sub("", t).strip()
    return t


def _ruta(carpeta) -> Path:
    return Path(carpeta) / ARCHIVO


def _leer(carpeta) -> dict:
    try:
        return json.loads(_ruta(carpeta).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def se_puede(pregunta: str) -> bool:
    k = clave(pregunta)
    return 8 <= len(k) <= 160 and not NO_GUARDAR.search(k)


def buscar(carpeta, pregunta: str) -> dict | None:
    """{"texto", "ts", "proveedor"} si ya se reviso hace menos de 12 h; None si no (o si pide revisar de nuevo)."""
    k = clave(pregunta)
    if DE_NUEVO.search(k) or not se_puede(pregunta):
        return None
    d = _leer(carpeta).get(k)
    if d and time.time() - d.get("ts", 0) < DURA:
        return d
    return None


def guardar(carpeta, pregunta: str, texto: str, proveedor: str):
    if not se_puede(pregunta) or not texto.strip():
        return
    d = {k: v for k, v in _leer(carpeta).items() if time.time() - v.get("ts", 0) < DURA}
    d[clave(pregunta)] = {"texto": texto, "ts": time.time(), "proveedor": proveedor}
    if len(d) > 200:
        d = dict(sorted(d.items(), key=lambda x: x[1]["ts"])[-200:])
    _ruta(carpeta).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def olvidar(carpeta):
    """Al corregir algo de tu memoria, lo revisado antes puede quedar viejo: se borra todo."""
    _ruta(carpeta).unlink(missing_ok=True)


def hace(ts: float) -> str:
    m = int((time.time() - ts) / 60)
    if m < 2:
        return "hace un momento"
    if m < 60:
        return f"hace {m} minutos"
    h = round(m / 60)
    return "hace 1 hora" if h == 1 else f"hace {h} horas"

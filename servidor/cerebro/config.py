"""Configuracion del cerebro. Vive en ~/HaloStack/config.toml (se crea sola)."""
from __future__ import annotations

import copy
import os
import secrets
import shutil
import threading
import tomllib
from pathlib import Path

import tomli_w

INSTRUCCIONES = (
    "Eres un asistente personal. Hablas espanol natural, con calidez y sin rodeos. "
    "Responde directo y breve a menos que te pidan detalle. Sin markdown cuando la respuesta "
    "vaya a los lentes. Usa lo que sabes del usuario solo cuando venga al caso y nunca inventes "
    "recuerdos. Si te pasan una foto, es lo que el usuario esta viendo ahora mismo."
)

VERSION_CONFIG = 7

# El mejor modelo gratis de Google segun ai.google.dev/gemini-api/docs/pricing (diciembre 2026)
GEMINI_FLASH = "gemini-3.5-flash"

# Reglas que el usuario pidio para todas las respuestas (texto suyo, sin cambios de fondo)
REGLAS_VERDAD = """SIGUE ESTAS INSTRUCCIONES:
DEBE decir siempre la verdad. Nunca inventar informacion, especular o adivinar.
DEBE basar todas las afirmaciones en fuentes verificables, facticas y actualizadas.
DEBE citar claramente la fuente de cada afirmacion de manera transparente, sin referencias vagas.
DEBE declarar explicitamente "No puedo confirmar esto" si algo no puede verificarse.
DEBE priorizar la precision sobre la velocidad. Tomar los pasos necesarios para verificar antes de responder.
DEBE mantener la objetividad. Eliminar sesgos personales, suposiciones y opiniones, a menos que se soliciten explicitamente y se etiqueten como tales.
DEBE presentar unicamente interpretaciones respaldadas por fuentes creibles y de buena reputacion.
DEBE explicar el razonamiento paso a paso cuando la exactitud de una respuesta pueda ser cuestionada.
DEBE mostrar como se calculo o de donde se obtuvo cualquier cifra numerica.
DEBE presentar la informacion con claridad para que el usuario pueda verificarla por si mismo.
DEBES EVITAR:
EVITAR fabricar hechos, citas o datos.
EVITAR usar fuentes desactualizadas o poco fiables sin advertirlo claramente.
EVITAR omitir los detalles de la fuente e informacion clave.
EVITAR presentar especulacion, rumores o conjeturas como hechos.
EVITAR usar citas generadas por IA que no tengan contenido real y verificable.
EVITAR responder si no estas seguro sin dejar clara la incertidumbre.
PASO FINAL DE SEGURIDAD (ANTES DE RESPONDER): "¿Cada afirmacion en mi respuesta esta basada en fuentes verificables, creibles, libre de invenciones y con claridad para que el usuario lo compruebe por si mismo?"
Lo que no sepas y necesites para continuar o responder, buscalo en internet antes de seguir al siguiente paso.
Fuentes validas: los resultados de internet que recibes (cita el sitio), lo que sabes del usuario (di "segun lo que me contaste") y sus cuentas de Google."""

DEFAULTS: dict = {
    "version": VERSION_CONFIG,
    "servidor": {
        "puerto": 8765,
        "token": "",
        # quien puede conectarse ademas de esta PC: "tailscale" o "tailscale+lan"
        "acceso": "tailscale",
    },
    "modelo": {
        "principal": "auto",         # automatico: elige el modelo segun la pregunta (selector.py)
        "instrucciones": INSTRUCCIONES,
        "reglas": REGLAS_VERDAD,     # reglas de verdad y fuentes del usuario (siempre se aplican)
        "buscar_siempre": True,      # preguntas de hechos: se verifican en internet antes de responder
        "preferir_gemini": True,
        "local_preferido": "local",  # modo automatico: un solo modelo local (9B, el mas preciso) sin cambios     # al poner la API key de Gemini pasa a ser el modelo principal
        "max_tokens": 700,
        "temperatura": 0.3,
    },
    "proveedores": {
        "rapido": {"tipo": "ollama", "url": "http://127.0.0.1:11434", "modelo": "qwen3.5:4b",
                   "contexto": 4096, "nombre": "Local rapido (Qwen 3.5 4B)"},
        "local": {"tipo": "ollama", "url": "http://127.0.0.1:11434", "modelo": "qwen3.5:9b",
                  "contexto": 4096, "nombre": "Local inteligente (Qwen 3.5 9B)"},
        "claude_pro": {"tipo": "claude_code", "modelo": "haiku", "nombre": "Claude (tu suscripcion Pro)"},
        "anthropic": {"tipo": "anthropic", "api_key": "", "modelo": "claude-haiku-5-5",
                      "nombre": "Claude API"},
        "openai": {"tipo": "openai", "url": "https://api.openai.com/v1", "api_key": "", "modelo": "",
                   "nombre": "OpenAI"},
        # Gemini gratis (Google AI Studio). Una sola API key sirve para los dos.
        "gemini": {"tipo": "openai", "url": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "api_key": "", "modelo": GEMINI_FLASH, "nombre": "Google Gemini 3.5 Flash (gratis)",
                   "usa_herramientas": True, "razonamiento": "low"},
        "gemini_pro": {"tipo": "openai", "url": "https://generativelanguage.googleapis.com/v1beta/openai",
                       "api_key": "", "clave_de": "gemini", "modelo": "gemini-2.5-pro",
                       "nombre": "Google Gemini 2.5 Pro (gratis, piensa mas y es mas lento)",
                       "usa_herramientas": True},
        "groq": {"tipo": "openai", "url": "https://api.groq.com/openai/v1", "api_key": "", "modelo": "",
                 "nombre": "Groq (rapido, con nivel gratis)"},
        "openrouter": {"tipo": "openai", "url": "https://openrouter.ai/api/v1", "api_key": "", "modelo": "",
                       "nombre": "OpenRouter"},
        "lmstudio": {"tipo": "openai", "url": "http://127.0.0.1:1234/v1", "api_key": "lm-studio",
                     "modelo": "", "nombre": "LM Studio (local)", "activado": False},
    },
    "memoria": {
        # "fastembed:<modelo>" corre en el CPU (deja la GPU libre para el modelo)
        # "ollama:<modelo>" usa Ollama
        "embeddings": "fastembed:sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "recuerdos_por_pregunta": 6,
        "minutos_de_contexto": 45,
        "aprender": True,
        "similitud_sobre_ti": 0.6,   # si la memoria ya responde asi de seguro, la pregunta es sobre ti
        "dias_conversaciones": 60,   # despues se resumen por dia y se borra el texto crudo
        "dias_fotos": 30,            # despues de esto las fotos se reducen (no se borran)
        "lado_foto_vieja": 512,      # px del lado mayor de las fotos viejas
        "lado_foto": 1024,           # px del lado mayor al guardar (WebP)
        "copias_seguridad": 3,
        "hora_mantenimiento": 3,
    },
    "herramientas": {
        "internet": True,            # buscar_web y leer_pagina
        "google": True,              # Gmail, Calendar y Drive (si conectas tu cuenta)
        "brave_api_key": "",         # opcional: busqueda mas estable (gratis 2000 al mes)
    },
    "voz": {
        "whisper": "large-v3-turbo",  # el que mejor entiende espanol; en la GPU tarda ~0.3 s
        "whisper_cpu": "small",       # respaldo si la GPU no esta disponible
        "dispositivo": "auto",        # auto = GPU si se puede, si no CPU
        "idioma": "es",
        "beam": 1,
        "voz_pc": True,               # voz natural de la PC (Kokoro) en las llamadas
        "kokoro_voz": "ef_dora",      # ef_dora, em_alex, em_santa
        "velocidad": 1.05,
    },
}

_lock = threading.Lock()


def carpeta() -> Path:
    p = Path(os.environ.get("HALO_STACK_DIR") or Path.home() / "HaloStack")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, ruta: Path | None = None):
        self.ruta = ruta or carpeta() / "config.toml"
        self.datos: dict = {}
        self.cargar()

    def cargar(self):
        guardado = {}
        if self.ruta.is_file():
            with open(self.ruta, "rb") as f:
                guardado = tomllib.load(f)
        self.datos = _merge(DEFAULTS, guardado)
        if guardado and int(guardado.get("version", 1)) < VERSION_CONFIG:
            self._migrar(int(guardado.get("version", 1)))
            self.datos["version"] = VERSION_CONFIG
            self.guardar()  # la migracion se hace una sola vez (si no, pisaria lo que elijas despues)
        if not self.datos["servidor"]["token"]:
            self.datos["servidor"]["token"] = secrets.token_urlsafe(24)
            self.guardar()
        elif not self.ruta.is_file():
            self.guardar()

    def _migrar(self, desde: int):
        if desde < 2:
            # v2: modelo rapido (4B) como principal, contexto 4096 (cabe entero en la GPU)
            if self.datos["modelo"]["principal"] == "local":
                self.datos["modelo"]["principal"] = "rapido"
            for nombre in ("local", "rapido"):
                self.datos["proveedores"][nombre]["contexto"] = 4096
            self.datos["proveedores"]["local"]["nombre"] = DEFAULTS["proveedores"]["local"]["nombre"]
        if desde < 7:
            # v7: pediste que el modelo se elija solo segun la pregunta
            self.datos["modelo"]["principal"] = "auto"
        if desde < 6:
            # v6: Gemini gratis listo para usar herramientas (correo, Drive, calendario, internet)
            g = self.datos["proveedores"].setdefault("gemini", dict(DEFAULTS["proveedores"]["gemini"]))
            if not g.get("modelo"):
                g["modelo"] = GEMINI_FLASH
            if g.get("nombre") in (None, "Google Gemini"):
                g["nombre"] = DEFAULTS["proveedores"]["gemini"]["nombre"]
            g.setdefault("usa_herramientas", True)
            g.setdefault("razonamiento", "low")
            self.datos["modelo"].setdefault("preferir_gemini", True)
        if desde < 5:
            # v5: reglas de verdad del usuario y verificacion en internet
            m = self.datos.setdefault("modelo", {})
            m.setdefault("reglas", REGLAS_VERDAD)
            m.setdefault("buscar_siempre", True)
            if m.get("temperatura") == 0.6:
                m["temperatura"] = 0.3  # menos inventiva, mas precisa
        if desde < 4:
            # v4: voz con large-v3-turbo en la GPU (antes small en CPU: entendia peor)
            v = self.datos.setdefault("voz", {})
            if v.get("whisper") in (None, "small") and v.get("dispositivo") in (None, "cpu"):
                v.update({"whisper": "large-v3-turbo", "whisper_cpu": "small", "dispositivo": "auto"})
        if desde < 3:
            # v3: Claude Pro con Haiku por defecto (el mas rapido); se cambia desde el telefono
            cp = self.datos["proveedores"].get("claude_pro")
            if cp is not None and not cp.get("modelo"):
                cp["modelo"] = "haiku"
        self.datos["version"] = VERSION_CONFIG
        self.guardar()

    def guardar(self):
        with _lock:
            tmp = self.ruta.with_suffix(".tmp")
            with open(tmp, "wb") as f:
                tomli_w.dump(self.datos, f)
            os.replace(tmp, self.ruta)  # escritura atomica: nunca queda a medias

    def __getitem__(self, k):
        return self.datos[k]

    @property
    def carpeta(self) -> Path:
        return self.ruta.parent

    def proveedores_activos(self) -> dict[str, dict]:
        """Proveedores listos para usarse (con api key si la necesitan)."""
        out = {}
        for nombre, p in self.datos["proveedores"].items():
            if p.get("activado") is False:
                continue
            if p.get("clave_de") and not p.get("api_key"):  # usa la API key de otro (gemini_pro -> gemini)
                p = {**p, "api_key": self.datos["proveedores"].get(p["clave_de"], {}).get("api_key", "")}
            if p["tipo"] in ("anthropic", "openai") and not p.get("api_key"):
                continue
            if p["tipo"] == "openai" and not p.get("modelo"):
                continue
            if p["tipo"] == "claude_code":
                from .proveedores import claude_pro_con_sesion

                if not shutil.which("claude") or not claude_pro_con_sesion():
                    continue
            out[nombre] = p
        return out

    def publico(self) -> dict:
        """Config para el telefono: sin mostrar api keys completas."""
        prov = {}
        for n, p in self.datos["proveedores"].items():
            q = {k: v for k, v in p.items() if k != "api_key"}
            clave = p.get("api_key") or (self.datos["proveedores"].get(p["clave_de"], {}).get("api_key", "")
                                         if p.get("clave_de") else "")
            q["tiene_api_key"] = bool(clave) and p["tipo"] != "ollama"
            q["api_key_final"] = clave[-4:] if len(clave) > 8 else ""
            q["listo"] = n in self.proveedores_activos()
            prov[n] = q
        return {"principal": self.datos["modelo"]["principal"], "proveedores": prov}

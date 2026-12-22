"""Orden de los modelos: el que eligio el usuario, o uno calculado por credito gratis o por inteligencia.

- Credito gratis que queda HOY: lo que dice el propio servicio cuando lo informa (OpenRouter /api/v1/key, el plan de
  Claude Pro), y si no, el limite diario publicado menos lo que Halo ya uso hoy. Si el servicio no publica un limite
  (Google AI Studio, Z.ai) se marca "sin dato oficial" y va en el medio. Los modelos locales no tienen limite.
- Inteligencia: una estimacion por generacion y tamano del modelo que esta usando cada perfil (no es una prueba
  propia): sirve para poner primero los que resuelven mejor problemas dificiles.
"""
from __future__ import annotations

import re
import time

import httpx

from . import catalogo, proveedores, uso_modelos

# limites diarios publicados (pedidos por dia) - fuentes:
# Groq: console.groq.com/docs/rate-limits (100 al dia por modelo en el plan gratis, revisado 22/12/2026)
# OpenRouter: openrouter.ai/docs/api-reference/limits (50 al dia; 1000 con 10 creditos comprados)
# Cloudflare: 10.000 neuronas al dia (developers.cloudflare.com/workers-ai/platform/pricing); se pasa a pedidos con
# su precio en neuronas por millon de tokens, para un pedido tipico de ~2.000 tokens de entrada y ~300 de salida
_NEURONAS = {"glm-4.7-flash": (5500, 36400), "gemma-4-26b": (9091, 27273), "gpt-oss-120b": (31818, 68182),
             "gpt-oss-20b": (18182, 27273), "nemotron-3-120b": (45455, 136364)}
SIN_DATO = 200  # supuesto para ordenar los que no publican limite (no se muestra como cifra)
_cache_or: dict = {}


def _pedido_cloudflare(modelo: str) -> int:
    for k, (ent, sal) in _NEURONAS.items():
        if k in modelo:
            return max(1, int(10000 / (ent * 2000 / 1e6 + sal * 300 / 1e6)))
    return 100


async def _openrouter_restante(clave: str) -> int | None:
    """Pedidos gratis que le quedan hoy a la clave, segun OpenRouter (se guarda 10 minutos)."""
    c = _cache_or.get(clave)
    if c and time.time() - c[0] < 600:
        return c[1]
    try:
        async with httpx.AsyncClient(timeout=10) as h:
            r = await h.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {clave}"})
            r.raise_for_status()
            d = (r.json().get("data") or {}).get("free_model_daily_requests") or {}
            n = d.get("remaining")
            n = int(n) if n is not None else None
    except Exception:
        n = None
    _cache_or[clave] = (time.time(), n)
    return n


async def credito(nombre: str, p: dict, cuota=None) -> tuple[float, str]:
    """(pedidos que quedan hoy, texto para la app). inf = sin limite (modelo local)."""
    if proveedores.en_pausa(nombre):
        return (0, "en pausa ahora (sin cupo o sin respuesta)")
    tipo, url, modelo = p.get("tipo"), p.get("url") or "", p.get("modelo") or ""
    if tipo == "ollama" or p.get("motor") == "llamacpp" or "127.0.0.1" in url or "localhost" in url:
        return (float("inf"), "local: sin limite")
    if tipo == "claude_code":
        if cuota is None:
            return (SIN_DATO, "tu plan de Claude Pro")
        cuenta = p.get("cuenta") or "claude-pro"
        plan = cuota.plan(cuenta) or {}
        usado = max(float((plan.get("cinco_horas") or {}).get("porcentaje") or 0),
                    float((plan.get("semana") or {}).get("porcentaje") or 0))
        if not cuota.cuenta_disponible(cuenta):
            return (0, "sin cupo del plan ahora")
        return (round(100 - usado), f"plan de Claude: queda ~{round(100 - usado)} %")
    usados = uso_modelos.estado(url, modelo)["solicitudes"] if url and modelo else 0
    if "groq.com" in url:
        return (max(0, 100 - usados), f"quedan ~{max(0, 100 - usados)} de 100 hoy")
    if "openrouter.ai" in url:
        n = await _openrouter_restante(p.get("api_key") or "")
        if n is not None:
            return (n, f"quedan {n} pedidos gratis hoy (lo dice OpenRouter)")
        return (max(0, 50 - usados), f"quedan ~{max(0, 50 - usados)} de 50 hoy")
    if "cloudflare.com" in url:
        tope = _pedido_cloudflare(modelo)
        return (max(0, tope - usados), f"quedan ~{max(0, tope - usados)} de ~{tope} hoy (estimado por neuronas)")
    if "api.openai.com" in url and p.get("tope_tokens_dia"):
        restan = int(p["tope_tokens_dia"]) - int(uso_modelos.estado(url, modelo)["tokens_hoy"] or 0)
        return (max(0, restan // 3000), f"quedan ~{max(0, restan // 1000)} mil tokens hoy (tu tope)")
    return (SIN_DATO - min(usados, SIN_DATO - 1), f"usado {usados} veces hoy (el servicio no publica su limite)")


def inteligencia(nombre: str, p: dict) -> int:
    """0-100: estimacion de capacidad para problemas dificiles segun el modelo que usa el perfil."""
    m = catalogo._sin_prefijo((p.get("modelo") or "").lower())
    tipo = p.get("tipo")
    if tipo == "claude_code":
        return 97 if "opus" in m else 95  # usa Sonnet para lo dificil (selector.MODELO_CLAUDE)
    if tipo == "anthropic":
        return 96 if ("opus" in m or "sonnet" in m) else 85
    if "gemini" in m:
        v = catalogo.version(m)
        base = 78 if "lite" in m else 84 if "flash" in m else 92
        return min(94, base + int(v[0] >= 4) * 3 + (v[1] // 3 if v[0] == 3 else 0))
    if "nemotron" in m:
        return 88 if ("ultra" in m or "550b" in m) else 80 if "super" in m else 68
    if "glm" in m:
        return 74 if "flash" in m else 88
    if "deepseek" in m or "kimi" in m:
        return 86
    if "gpt-oss-120b" in m:
        return 83
    if "gpt-oss-20b" in m:
        return 70
    if re.search(r"gpt-5|o4-mini|o3", m):
        return 84 if "mini" in m else 90
    if "qwen" in m:
        return 76 if re.search(r"\b(2[0-9]|3[0-9])b", m) else 70
    if "gemma" in m:
        return 66 if re.search(r"2[6-9]b|3[0-9]b", m) else 58
    if "mistral" in m:
        return 80 if "large" in m else 74 if "medium" in m else 66
    if tipo == "ollama":
        return 52 if "9b" in m else 44 if "4b" in m else 50
    return 60


async def ordenar(criterio: str, activos: dict, cuota=None) -> tuple[list[str], dict]:
    """Ids de los modelos listos ordenados por el criterio, y un detalle por id para mostrar."""
    detalle = {}
    for n, p in activos.items():
        c, texto = await credito(n, p, cuota)
        detalle[n] = {"credito": c, "credito_texto": texto, "inteligencia": inteligencia(n, p)}
    if criterio == "credito":
        orden = sorted(activos, key=lambda n: (-detalle[n]["credito"], -detalle[n]["inteligencia"]))
    else:
        # inteligencia; a igual capacidad, el que tiene mas credito
        orden = sorted(activos, key=lambda n: (-detalle[n]["inteligencia"], -min(detalle[n]["credito"], 1e9)))
    for d in detalle.values():  # para JSON
        if d["credito"] == float("inf"):
            d["credito"] = -1
    return orden, detalle

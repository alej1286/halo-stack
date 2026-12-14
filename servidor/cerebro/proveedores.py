"""Router de modelos: local (Ollama), cualquier API compatible con OpenAI
(OpenAI, Gemini, Groq, OpenRouter, LM Studio...), Anthropic y Claude Code
(tu suscripcion, solo en esta PC). Todos devuelven el texto en streaming."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import tempfile
from typing import AsyncIterator

import httpx

_http = httpx.AsyncClient(timeout=httpx.Timeout(180, connect=10))


class ErrorProveedor(Exception):
    pass


async def responder(p: dict, mensajes: list[dict], foto: bytes | None, max_tokens: int,
                    temperatura: float) -> AsyncIterator[str]:
    """mensajes: [{"role": "system"|"user"|"assistant", "content": str}]"""
    tipo = p["tipo"]
    if tipo == "ollama":
        gen = _ollama(p, mensajes, foto, max_tokens, temperatura)
    elif tipo == "openai":
        gen = _openai(p, mensajes, foto, max_tokens, temperatura)
    elif tipo == "anthropic":
        gen = _anthropic(p, mensajes, foto, max_tokens, temperatura)
    elif tipo == "claude_code":
        gen = _claude_code(p, mensajes, foto)
    else:
        raise ErrorProveedor(f"tipo de proveedor desconocido: {tipo}")
    async for trozo in gen:
        yield trozo


class _SinPensamiento:
    """Filtro en streaming que quita <think>...</think> (qwen, deepseek)."""

    def __init__(self):
        self.dentro = False
        self.buf = ""

    def __call__(self, t: str) -> str:
        self.buf += t
        out = ""
        while True:
            if self.dentro:
                i = self.buf.find("</think>")
                if i == -1:
                    self.buf = self.buf[-7:]
                    return out
                self.buf, self.dentro = self.buf[i + 8:].lstrip(), False
            else:
                i = self.buf.find("<think>")
                if i != -1:
                    out += self.buf[:i]
                    self.buf, self.dentro = self.buf[i + 7:], True
                    continue
                j = self.buf.rfind("<")
                if j != -1 and "<think>".startswith(self.buf[j:]):
                    out, self.buf = out + self.buf[:j], self.buf[j:]
                else:
                    out, self.buf = out + self.buf, ""
                return out

    def resto(self) -> str:
        r = "" if self.dentro else self.buf
        self.buf = ""
        return r


def _opciones_ollama(p: dict) -> dict:
    # SIEMPRE las mismas opciones de carga: si cambian, Ollama recarga el modelo (segundos perdidos)
    return {"num_ctx": int(p.get("contexto", 4096)), "num_batch": 512}


async def _ollama(p, mensajes, foto, max_tokens, temperatura):
    msgs = [dict(m) for m in mensajes]
    if foto:
        msgs[-1]["images"] = [base64.b64encode(foto).decode()]
    cuerpo = {
        "model": p["modelo"], "messages": msgs, "stream": True, "think": False,
        "keep_alive": -1,  # el modelo se queda cargado en la GPU: respuestas al instante
        "options": {**_opciones_ollama(p), "num_predict": max_tokens, "temperature": temperatura},
    }
    limpiar = _SinPensamiento()
    async with _http.stream("POST", f"{p['url'].rstrip('/')}/api/chat", json=cuerpo) as r:
        if r.status_code >= 400:
            raise ErrorProveedor(f"Ollama {r.status_code}: {(await r.aread()).decode()[:200]}")
        async for linea in r.aiter_lines():
            if not linea:
                continue
            d = json.loads(linea)
            if d.get("error"):
                raise ErrorProveedor(d["error"])
            t = limpiar(d.get("message", {}).get("content", ""))
            if t:
                yield t
    if r := limpiar.resto():
        yield r


async def _openai(p, mensajes, foto, max_tokens, temperatura):
    msgs = [dict(m) for m in mensajes]
    if foto:
        b64 = base64.b64encode(foto).decode()
        msgs[-1]["content"] = [
            {"type": "text", "text": msgs[-1]["content"]},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]
    cuerpo = {"model": p["modelo"], "messages": msgs, "stream": True,
              "max_tokens": max_tokens, "temperature": temperatura}
    headers = {"Authorization": f"Bearer {p.get('api_key') or 'local'}"}
    limpiar = _SinPensamiento()
    async with _http.stream("POST", f"{p['url'].rstrip('/')}/chat/completions", json=cuerpo, headers=headers) as r:
        if r.status_code >= 400:
            raise ErrorProveedor(f"{p.get('nombre', 'API')} {r.status_code}: {(await r.aread()).decode()[:300]}")
        async for linea in r.aiter_lines():
            if not linea.startswith("data:"):
                continue
            dato = linea[5:].strip()
            if dato == "[DONE]":
                break
            try:
                d = json.loads(dato)
            except json.JSONDecodeError:
                continue
            for ch in d.get("choices") or []:
                t = limpiar((ch.get("delta") or {}).get("content") or "")
                if t:
                    yield t
    if r := limpiar.resto():
        yield r


async def _anthropic(p, mensajes, foto, max_tokens, temperatura):
    sistema = "\n\n".join(m["content"] for m in mensajes if m["role"] == "system")
    msgs = [{"role": m["role"], "content": m["content"]} for m in mensajes if m["role"] != "system"]
    if foto:
        msgs[-1]["content"] = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.b64encode(foto).decode()}},
            {"type": "text", "text": msgs[-1]["content"]},
        ]
    cuerpo = {"model": p["modelo"], "system": sistema, "messages": msgs, "max_tokens": max_tokens,
              "temperature": temperatura, "stream": True}
    headers = {"x-api-key": p["api_key"], "anthropic-version": "2023-06-01"}
    async with _http.stream("POST", "https://api.anthropic.com/v1/messages", json=cuerpo, headers=headers) as r:
        if r.status_code >= 400:
            raise ErrorProveedor(f"Anthropic {r.status_code}: {(await r.aread()).decode()[:300]}")
        async for linea in r.aiter_lines():
            if not linea.startswith("data:"):
                continue
            d = json.loads(linea[5:])
            if d.get("type") == "content_block_delta" and d["delta"].get("type") == "text_delta":
                yield d["delta"]["text"]
            elif d.get("type") == "error":
                raise ErrorProveedor(d["error"].get("message", "error"))


# Variables que desvian Claude Code a otra cuenta o a otro proveedor (por ejemplo GLM de z.ai)
_VARS_AJENAS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
                "ANTHROPIC_SMALL_FAST_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                "ANTHROPIC_DEFAULT_HAIKU_MODEL", "API_TIMEOUT_MS", "CLAUDE_CODE_USE_BEDROCK",
                "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CONFIG_DIR")


def carpeta_claude_pro() -> str:
    """Configuracion propia de Claude Code para el cerebro, separada de la tuya,
    asi la sesion de Claude Pro no se mezcla con otras cuentas o proveedores."""
    from .config import carpeta

    c = carpeta() / "claude-pro"
    c.mkdir(exist_ok=True)
    return str(c)


def entorno_claude_pro() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in _VARS_AJENAS}
    env["CLAUDE_CONFIG_DIR"] = carpeta_claude_pro()
    return env


def claude_pro_con_sesion() -> bool:
    return os.path.exists(os.path.join(carpeta_claude_pro(), ".credentials.json"))


async def _claude_code(p, mensajes, foto):
    """Usa Claude Code oficial instalado en esta PC con tu sesion de Claude Pro.
    Solo para ti y en tu PC; consume tus limites de la suscripcion."""
    exe = shutil.which("claude")
    if not exe:
        raise ErrorProveedor("Claude Code no esta instalado en la PC")
    if not claude_pro_con_sesion():
        raise ErrorProveedor("Falta iniciar sesion con tu Claude Pro: en la PC abre conectar-claude-pro.bat")
    sistema = "\n\n".join(m["content"] for m in mensajes if m["role"] == "system")
    charla = "\n".join(
        f"{'Usuario' if m['role'] == 'user' else 'Asistente'}: {m['content']}"
        for m in mensajes[:-1] if m["role"] != "system")
    prompt = (f"{sistema}\n\n" + (f"Conversacion reciente:\n{charla}\n\n" if charla else "")
              + f"Responde al ultimo mensaje del usuario, sin usar herramientas.\nUsuario: {mensajes[-1]['content']}")
    with tempfile.TemporaryDirectory() as carpeta:
        args = [exe, "-p", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--max-turns", "2"]
        if p.get("modelo"):
            args += ["--model", p["modelo"]]
        if foto:
            ruta = os.path.join(carpeta, "foto.jpg")
            with open(ruta, "wb") as f:
                f.write(foto)
            prompt += f"\n(La foto esta en {ruta}; puedes leerla.)"
            args += ["--allowedTools", "Read"]
        env = entorno_claude_pro()
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=carpeta, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        proc.stdin.write(prompt.encode())
        await proc.stdin.drain()
        proc.stdin.close()
        dio_texto = False
        final = ""
        try:
            while True:
                linea = await asyncio.wait_for(proc.stdout.readline(), timeout=60)
                if not linea:
                    break
                try:
                    d = json.loads(linea)
                except json.JSONDecodeError:
                    continue
                if d.get("type") == "stream_event":
                    ev = d.get("event") or {}
                    delta = ev.get("delta") or {}
                    if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                        dio_texto = True
                        yield delta.get("text", "")
                elif d.get("type") == "result":
                    final = d.get("result") or ""
                    if d.get("is_error"):
                        raise ErrorProveedor(f"Claude: {final or d.get('subtype')}")
        except asyncio.TimeoutError:
            proc.kill()
            raise ErrorProveedor("Claude Code no respondio en 60 s (revisa la sesion con conectar-claude-pro.bat)")
        await proc.wait()
        if proc.returncode not in (0, None) and not dio_texto and not final:
            err = (await proc.stderr.read()).decode(errors="ignore")
            raise ErrorProveedor(f"Claude Code fallo: {err[:300] or 'sin detalle'}")
    if not dio_texto and final:
        yield final.strip()


async def modelos(p: dict) -> list[str]:
    """Modelos que ofrece un proveedor (para elegir desde el telefono)."""
    if p["tipo"] == "ollama":
        r = await _http.get(f"{p['url'].rstrip('/')}/api/tags")
        r.raise_for_status()
        return sorted(m["name"] for m in r.json().get("models", []))
    if p["tipo"] == "openai":
        r = await _http.get(f"{p['url'].rstrip('/')}/models",
                            headers={"Authorization": f"Bearer {p.get('api_key') or 'local'}"})
        r.raise_for_status()
        return sorted(m["id"] for m in r.json().get("data", []))
    if p["tipo"] == "anthropic":
        r = await _http.get("https://api.anthropic.com/v1/models?limit=100",
                            headers={"x-api-key": p["api_key"], "anthropic-version": "2023-06-01"})
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]
    if p["tipo"] == "claude_code":
        return ["", "sonnet", "opus", "haiku"]
    return []


async def precalentar(p: dict):
    """Carga el modelo local en la GPU al arrancar para que la primera respuesta sea rapida."""
    if p["tipo"] == "ollama":
        try:
            await _http.post(f"{p['url'].rstrip('/')}/api/generate",
                             json={"model": p["modelo"], "prompt": "", "keep_alive": -1,
                                   "options": _opciones_ollama(p)}, timeout=300)
        except Exception as e:
            print(f"[modelo] no pude precargar {p['modelo']}: {e}")

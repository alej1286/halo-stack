"""Servidor MCP (stdio) que le da a Claude Code -tu Claude Pro- las mismas herramientas de Halo
(Gmail, Calendar, Drive, WhatsApp, Discord, celular, internet...).

Claude Code lo arranca solo (ver proveedores._config_mcp). Cada llamada se reenvia al cerebro que ya
esta corriendo en esta PC (http://127.0.0.1:8765/interno/...), asi se usan las mismas sesiones de Google,
WhatsApp y Discord, y las mismas confirmaciones ("¿lo mando?" -> "si").

MCP es el estandar abierto para conectar herramientas a modelos: el dia que cambies de modelo, este mismo
servidor le sirve a cualquier cliente que hable MCP.
"""
from __future__ import annotations

import json
import os
import sys

import httpx

VERSION_PROTOCOLO = "2025-06-18"


def _cliente() -> httpx.Client:
    return httpx.Client(base_url=os.environ.get("HALO_URL", "http://127.0.0.1:8765"), timeout=120,
                        headers={"Authorization": f"Bearer {os.environ.get('HALO_TOKEN', '')}"})


def _herramientas(c: httpx.Client) -> list[dict]:
    salida = []
    for e in c.get("/interno/herramientas").json():
        f = e.get("function", e)
        salida.append({"name": f["name"], "description": f.get("description", ""),
                       "inputSchema": f.get("parameters") or {"type": "object", "properties": {}}})
    return salida


def responder(msg: dict, c: httpx.Client) -> dict | None:
    """Atiende un mensaje JSON-RPC de MCP. Devuelve la respuesta, o None si era una notificacion."""
    metodo, id_ = msg.get("method"), msg.get("id")
    if id_ is None:
        return None  # notificaciones (initialized, cancelled...): no llevan respuesta
    try:
        if metodo == "initialize":
            pedido = (msg.get("params") or {}).get("protocolVersion") or VERSION_PROTOCOLO
            res = {"protocolVersion": pedido, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "halo", "version": "1.0"}}
        elif metodo == "tools/list":
            res = {"tools": _herramientas(c)}
        elif metodo == "tools/call":
            p = msg.get("params") or {}
            r = c.post("/interno/herramienta", json={"nombre": p.get("name"), "args": p.get("arguments") or {}})
            r.raise_for_status()
            res = {"content": [{"type": "text", "text": r.json().get("texto", "")}]}
        elif metodo == "ping":
            res = {}
        else:
            return {"jsonrpc": "2.0", "id": id_, "error": {"code": -32601, "message": f"metodo desconocido: {metodo}"}}
        return {"jsonrpc": "2.0", "id": id_, "result": res}
    except Exception as e:  # la herramienta falla: Claude recibe el error como texto y puede explicarlo
        if metodo == "tools/call":
            return {"jsonrpc": "2.0", "id": id_,
                    "result": {"content": [{"type": "text", "text": f"No se pudo: {e}"}], "isError": True}}
        return {"jsonrpc": "2.0", "id": id_, "error": {"code": -32000, "message": str(e)}}


def main():
    entrada = sys.stdin.buffer
    salida = sys.stdout.buffer
    with _cliente() as c:
        for linea in entrada:
            linea = linea.strip()
            if not linea:
                continue
            try:
                msg = json.loads(linea)
            except json.JSONDecodeError:
                continue
            r = responder(msg, c)
            if r is not None:
                salida.write((json.dumps(r, ensure_ascii=False) + "\n").encode("utf-8"))
                salida.flush()


if __name__ == "__main__":
    main()

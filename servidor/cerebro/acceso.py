"""Quien puede llamar al cerebro: esta PC y los dispositivos de Tailscale del usuario, nunca una pagina ajena."""
from __future__ import annotations

import ipaddress

REDES_TAILSCALE = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]


def pagina_ajena(cabeceras) -> bool:
    """Una pagina de internet abierta en esta PC tambien puede llamar a 127.0.0.1 (y hacerse pasar por ella con su DNS). El
    navegador siempre dice de donde viene: se rechaza si no es de aqui. Las paginas locales no piden token, asi que sin esto
    una web cualquiera podia desconectar Google o Plaid, o mirar la camara por el simulador."""
    host = (cabeceras.get("host") or "").rsplit("@", 1)[-1].lower()
    nombre = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if nombre not in ("localhost", "testserver", "") and not nombre.endswith((".ts.net", ".local")):
        try:
            ipaddress.ip_address(nombre)
        except ValueError:
            if "." in nombre:  # un dominio de internet que apunta a esta PC (un nombre sin puntos es de la red propia)
                return True
    origen = (cabeceras.get("origin") or "").lower()
    if origen:
        return origen.split("://", 1)[-1] != host
    return cabeceras.get("sec-fetch-site") == "cross-site" and cabeceras.get("sec-fetch-mode") != "navigate"


def ip_permitida(ip: str, acceso: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip in ("testclient",)
    if a.is_loopback or any(a in r for r in REDES_TAILSCALE):
        return True
    return "lan" in acceso and a.is_private

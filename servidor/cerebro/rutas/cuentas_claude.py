"""Las cuentas de Claude (trabajo y personal): cupo, horario y conexion."""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException

from .. import cuentas, proveedores
from ..charla.cupos import HORARIO_TRABAJO, RESERVA_PERSONAL

log = logging.getLogger("cerebro")


def montar(estado) -> APIRouter:
    r = APIRouter()
    cfg = estado.cfg

    @r.get("/claude/cuota")
    async def claude_cuota():
        return estado.asistente.cuota.estado()

    @r.put("/claude/cuota")
    async def claude_cuota_modo(datos: dict = Body(...)):
        try:
            estado.asistente.cuota.poner_modo(str(datos.get("modo", "")))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return estado.asistente.cuota.estado()

    # ------------------------------------------------------------------ varias cuentas Claude Pro
    def _cuentas_claude() -> list[dict]:
        provs = cfg.datos["proveedores"]
        estado_cuota = estado.asistente.cuota
        out, vistas = [], {}
        for i, (k, p) in enumerate((k, p) for k, p in provs.items() if p.get("tipo") == "claude_code"):
            cuenta = p.get("cuenta") or "claude-pro"
            sesion = proveedores.claude_pro_con_sesion(cuenta)
            ident = proveedores.identidad_claude(cuenta) if sesion else ""
            misma = vistas.get(ident) if ident else None  # entro con la misma cuenta que otra: no suma cupo
            if ident and misma is None:
                vistas[ident] = i + 1
            # conectada con token no se sabe que cuenta es: dos cuentas distintas no comparten la hora exacta
            # en que se renueva su limite (5 horas y semana)
            pl0 = (estado_cuota.plan(cuenta) or {}) if sesion else {}
            r5, r7 = (pl0.get("cinco_horas") or {}).get("renueva"), (pl0.get("semana") or {}).get("renueva")
            if r5 and r7:
                firma = f"renueva|{r5}|{r7}"
                if misma is None and firma in vistas and vistas[firma] != i + 1:
                    misma = vistas[firma]
                vistas.setdefault(firma, i + 1)
            out.append({"proveedor": k, "cuenta": cuenta, "numero": i + 1, "nombre": p.get("nombre", k),
                        "con_sesion": sesion, "misma_que": misma, "correo": cuentas.nombre_cuenta(p),
                        "cuenta_detalle": (p.get("cuenta_detectada") or {}).get("detalle") or "",
                        "rol": p.get("rol") or "", "horario": p.get("horario") or HORARIO_TRABAJO,
                        "reserva": p.get("reserva") or RESERVA_PERSONAL,
                        "plan": estado_cuota.plan(cuenta), "disponible": estado_cuota.cuenta_disponible(cuenta),
                        "conectar": f"conectar-{cuenta}.bat"})
        # se muestra con el mismo nombre que ves; "misma_que" pasa de numero a nombre
        nombres = {c["numero"]: c["nombre"] for c in out}
        en_uso = set(estado.asistente._activos_sin_pausa())
        for c in out:
            if c["misma_que"]:
                c["misma_que"] = nombres.get(c["misma_que"], c["misma_que"])
            c["en_uso_ahora"] = c["proveedor"] in en_uso
        # tu cuenta personal siempre arriba
        return sorted(out, key=lambda c: (c["rol"] != "personal", c["numero"]))

    def _bat_claude(cuenta: str) -> Path:
        """Conectar otra cuenta Claude Pro SIN cerrar la tuya: se crea un token de un ano (claude setup-token)
        abriendo el enlace en el navegador donde ya esta esa otra cuenta (otra PC, el telefono o incognito).
        El token se guarda solo en esta PC, en la carpeta de esa cuenta."""
        ruta = cfg.carpeta / f"conectar-{cuenta}.bat"
        guardar = ("powershell -NoProfile -Command \"$s=Read-Host 'Pega aqui el token (no se ve al pegar) y Enter' "
                   "-AsSecureString; $t=[Runtime.InteropServices.Marshal]::PtrToStringAuto("
                   "[Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)).Trim(); "
                   "if($t -match '^sk-ant-oat'){Set-Content -NoNewline -Encoding ascii -Path "
                   "(Join-Path $env:CLAUDE_CONFIG_DIR 'oauth_token.txt') -Value $t; "
                   "'Listo: token guardado solo en esta PC. Ya puedes cerrar esta ventana.'} "
                   "else {'Eso no parece el token (empieza con sk-ant-oat). Vuelve a abrir este archivo.'}\"\r\n")
        ruta.write_text(
            "@echo off\r\nrem Conecta OTRA cuenta Claude Pro a Halo Stack sin cerrar la tuya.\r\n"
            + "".join(f"set {v}=\r\n" for v in proveedores._VARS_AJENAS if v != "CLAUDE_CONFIG_DIR")
            + f"set CLAUDE_CONFIG_DIR=%USERPROFILE%\\HaloStack\\{cuenta}\r\n"
            "if not exist \"%CLAUDE_CONFIG_DIR%\" mkdir \"%CLAUDE_CONFIG_DIR%\"\r\ncd /d \"%CLAUDE_CONFIG_DIR%\"\r\n"
            "echo.\r\necho  ==== Halo Stack: conectar otra cuenta Claude Pro (sin cerrar la tuya) ====\r\n"
            "echo  1. Abajo aparece un enlace largo. Si se abre el navegador de esta PC con tu cuenta de siempre,\r\n"
            "echo     cierralo: NO apruebes ahi.\r\n"
            "echo  2. Copia el enlace y abrelo donde ya tienes abierta la OTRA cuenta (tu otra PC, el telefono,\r\n"
            "echo     o una ventana de incognito). Aprueba ahi.\r\n"
            "echo  3. Te da un codigo: pegalo en esta ventana. Luego aparece el token (sk-ant-oat...): copialo.\r\n"
            "echo  4. Despues pegalo abajo cuando lo pida. No se guarda en ningun otro lado.\r\necho.\r\n"
            "call claude setup-token\r\necho.\r\n" + guardar + "pause\r\n",
            encoding="utf-8")
        return ruta

    @r.post("/claude/cuentas/{proveedor}/token")
    async def claude_cuentas_token(proveedor: str, datos: dict = Body(...)):
        """El token de un ano de otra cuenta (claude setup-token, hecho en cualquier equipo). Queda solo en
        esta PC; nunca se escribe en los registros ni se devuelve."""
        p = cfg.datos["proveedores"].get(proveedor)
        if not p or p.get("tipo") != "claude_code":
            raise HTTPException(404, "no existe")
        cuenta = p.get("cuenta") or "claude-pro"
        if cuenta == "claude-pro":
            raise HTTPException(400, "la cuenta principal usa su propia sesion")
        token = str(datos.get("token") or "").strip()
        if not re.fullmatch(r"sk-ant-oat\d+-[A-Za-z0-9_\-]{20,}", token):
            raise HTTPException(400, "Eso no parece el token: empieza con sk-ant-oat y es largo.")
        proveedores.guardar_token_claude(cuenta, token)
        await proveedores.caliente_de(cuenta).soltar()  # el que estaba arrancado usaba la sesion vieja
        log.info("[claude] token guardado para %s", cuenta)
        return {"ok": True, "cuentas": _cuentas_claude()}

    @r.patch("/claude/cuentas/{proveedor}")
    async def claude_cuentas_ajustar(proveedor: str, datos: dict = Body(...)):
        """Personal o trabajo, el horario de trabajo y la reserva de tu cuenta personal."""
        p = cfg.datos["proveedores"].get(proveedor)
        if not p or p.get("tipo") != "claude_code":
            raise HTTPException(404, "no existe")
        if "rol" in datos:
            rol = str(datos["rol"] or "")
            if rol not in ("", "personal", "trabajo"):
                raise HTTPException(400, "rol: personal o trabajo")
            if rol == "personal":  # una sola personal
                for k, otro in cfg.datos["proveedores"].items():
                    if k != proveedor and otro.get("rol") == "personal":
                        otro["rol"] = ""
            p["rol"] = rol
            if rol:
                p["nombre"] = "Claude Pro (personal)" if rol == "personal" else "Claude Pro (trabajo)"
        if "horario" in datos:
            h = datos["horario"] or {}
            ok = (isinstance(h.get("dias"), list) and all(isinstance(d, int) and 0 <= d <= 6 for d in h["dias"])
                  and all(re.fullmatch(r"\d\d:\d\d", str(h.get(x, ""))) for x in ("desde", "hasta")))
            if not ok:
                raise HTTPException(400, "horario: dias 0-6, desde y hasta HH:MM")
            p["horario"] = {"dias": sorted(set(h["dias"])), "desde": h["desde"], "hasta": h["hasta"]}
        if "reserva" in datos:
            p["reserva"] = max(0, min(100, int(datos["reserva"])))
        cfg.guardar()
        return {"ok": True, "cuentas": _cuentas_claude()}

    @r.get("/claude/cuentas/comprobar")
    async def claude_cuentas_comprobar():
        """Pregunta a Anthropic que cuenta es cada una (correo tapado) y su uso real."""
        out = []
        for cu in _cuentas_claude():
            out.append({"proveedor": cu["proveedor"], "numero": cu["numero"],
                        **(await proveedores.perfil_claude(cu["cuenta"]) if cu["con_sesion"] else {"error": "sin sesion"})})
        return {"cuentas": out}

    @r.get("/claude/cuentas")
    async def claude_cuentas():
        return {"cuentas": _cuentas_claude()}

    @r.post("/claude/cuentas")
    async def claude_cuentas_agregar():
        provs = cfg.datos["proveedores"]
        n = 2
        while f"claude_pro_{n}" in provs:
            n += 1
        cuenta = f"claude-pro-{n}"
        base = provs.get("claude_pro") or {"tipo": "claude_code", "modelo": "haiku", "usa_herramientas": True}
        provs[f"claude_pro_{n}"] = {**base, "cuenta": cuenta, "nombre": f"Claude Pro (cuenta {n})"}
        proveedores.carpeta_claude_pro(cuenta)
        _bat_claude(cuenta)
        cfg.guardar()
        log.info("[claude] cuenta %d agregada: falta iniciar sesion (%s)", n, f"conectar-{cuenta}.bat")
        return {"ok": True, "cuentas": _cuentas_claude()}

    @r.post("/claude/cuentas/{proveedor}/conectar")
    async def claude_cuentas_conectar(proveedor: str):
        """Abre en la PC la ventana para iniciar sesion con esa cuenta (el navegador se abre ahi)."""
        p = cfg.datos["proveedores"].get(proveedor)
        if not p or p.get("tipo") != "claude_code":
            raise HTTPException(404, "no existe")
        cuenta = p.get("cuenta") or "claude-pro"
        ruta = _bat_claude(cuenta) if cuenta != "claude-pro" else cfg.carpeta / "conectar-claude-pro.bat"
        if not ruta.exists():
            raise HTTPException(404, "falta el archivo para conectar")
        try:
            os.startfile(str(ruta))  # type: ignore[attr-defined]  (solo Windows)
        except Exception as e:
            return {"ok": False, "error": f"Abrelo a mano en la PC: {ruta} ({e})"}
        return {"ok": True}

    @r.delete("/claude/cuentas/{proveedor}")
    async def claude_cuentas_quitar(proveedor: str):
        if proveedor == "claude_pro":
            raise HTTPException(400, "la cuenta principal no se quita")
        p = cfg.datos["proveedores"].get(proveedor)
        if not p or p.get("tipo") != "claude_code":
            raise HTTPException(404, "no existe")
        del cfg.datos["proveedores"][proveedor]
        cfg.guardar()
        return {"ok": True, "cuentas": _cuentas_claude()}

    return r

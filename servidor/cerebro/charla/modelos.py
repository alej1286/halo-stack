"""Que modelo contesta: cupo, horario, rapidez medida y orden."""
from __future__ import annotations

import contextlib
import json
import time

from .. import costo_cero, proveedores, selector
from ..config import entrena_con_datos
from ..memoria import SIN_PERSONAL
from .cupos import cuentas_claude_en_orden
from .textos import DE_FONDO


class Modelos:
    def _con_telefono(self) -> bool:
        t = getattr(self.herramientas, "telefono", None)
        return bool(t is not None and t.conectado)

    def _activos_sin_pausa(self) -> dict:
        """Los modelos listos, sin los que estan en pausa (ocupados o sin cuota hace poco). Los locales
        nunca se pausan: siempre queda uno para responder."""
        activos = self.cfg.proveedores_activos()
        cuota = getattr(self, "cuota", None)
        sin_claude = cuota is not None and not cuota.disponible()  # tope de Halo o limite del plan
        if cuota is not None:
            cuota.otras_cuentas = sum(1 for v in activos.values() if v["tipo"] == "claude_code") > 1
        listos = {k: v for k, v in activos.items() if v["tipo"] == "ollama" or (
            not proveedores.en_pausa(k) and not (v["tipo"] == "claude_code" and (
                sin_claude or (cuota is not None and not cuota.cuenta_disponible(v.get("cuenta") or "claude-pro")))))}
        # cuentas de trabajo solo en su horario; la personal, la mas cuidada (ver cuentas_claude_en_orden)
        claude = {k: v for k, v in listos.items() if v["tipo"] == "claude_code"}
        orden = cuentas_claude_en_orden(claude, activos, cuota.plan if cuota is not None else (lambda c: None))
        return {k: v for k, v in listos.items() if v["tipo"] != "claude_code"} | {k: listos[k] for k in orden}

    def _finanzas(self):
        """Los bancos conectados (solo lectura), o None."""
        fin = getattr(self.herramientas, "finanzas", None) if self.herramientas is not None else None
        return fin if fin is not None and getattr(fin, "conectado", False) else None

    # ------------------------------------------------------------------ rapidez medida de cada modelo
    def _rapidez(self) -> dict:
        if getattr(self, "_rapidez_cache", None) is None:
            try:
                self._rapidez_cache = json.loads((self.mem.carpeta / "rapidez.json").read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                self._rapidez_cache = {}
        return self._rapidez_cache

    def _anotar_rapidez(self, nombre: str, ms: int):
        """Promedio movil de cuanto tarda cada modelo en decir la primera palabra (sin contar buscar ni leer)."""
        if not nombre or ms is None or ms < 0:
            return
        d = self._rapidez()
        ewma, n = d.get(nombre, [float(ms), 0])
        d[nombre] = [round(ewma * 0.7 + ms * 0.3 if n else float(ms), 1), n + 1]
        with contextlib.suppress(OSError):
            (self.mem.carpeta / "rapidez.json").write_text(json.dumps(d), encoding="utf-8")
        # las ultimas 30 primeras palabras de cada modelo: con eso se decide cuanto esperarlo (espera_de)
        m = self._muestras_primera()
        m[nombre] = (m.get(nombre, []) + [int(ms)])[-30:]
        with contextlib.suppress(OSError):
            (self.mem.carpeta / "primera_palabra.json").write_text(json.dumps(m), encoding="utf-8")

    def _muestras_primera(self) -> dict:
        if getattr(self, "_primera_cache", None) is None:
            try:
                self._primera_cache = json.loads((self.mem.carpeta / "primera_palabra.json").read_text(encoding="utf-8"))
            except (OSError, ValueError, AttributeError):  # sin memoria todavia: sin mediciones
                self._primera_cache = {}
        return self._primera_cache

    def espera_de(self, nombre: str, maximo: float = 6.0) -> float:
        """Cuanto esperar la primera palabra de un modelo de la nube antes de pasar al siguiente: 1.5 veces su p95
        medido mas 1 s, entre 3 y 6 s. Con menos de 8 mediciones, los 6 s de siempre (no se corta a nadie a ciegas)."""
        v = sorted(self._muestras_primera().get(nombre, []))
        if len(v) < 8:
            return maximo
        p95 = v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))] / 1000
        return round(max(3.0, min(maximo, p95 * 1.5 + 1)), 1)

    @staticmethod
    def _fiables_primero(lista: list[str], activos: dict) -> list[str]:
        """Un modelo gratis que fallo 2 o mas veces en la ultima media hora (Z.ai saturado, Gemini sin contestar) pasa
        detras de los que si contestan: cada intento fallido costaba ~6 s antes de pasar al siguiente. Vuelve a su
        lugar solo cuando contesta bien (sus fallos se borran) o pasa la media hora."""
        ahora = time.monotonic()
        malos = {k for k in lista if activos.get(k, {}).get("tipo") not in ("claude_code", "ollama")
                 and len([x for x in proveedores._FALLOS.get(k, []) if ahora - x < 1800]) >= 2}
        if not malos:
            return lista
        buenos = [k for k in lista if k not in malos]
        i = next((n for n, k in enumerate(buenos) if activos.get(k, {}).get("tipo") == "ollama"), len(buenos))
        return buenos[:i] + [k for k in lista if k in malos] + buenos[i:]

    def _mas_rapidos_primero(self, lista: list[str], origen: str) -> list[str]:
        """Cuando esperas la respuesta (chat, voz, llamada, lentes), entre los modelos gratis o de pago por uso va
        primero el que de verdad contesta mas rapido (medido). No toca el orden de tus cuentas Claude (trabajo y
        personal, por horario y cupo) ni el local, que sigue de ultimo respaldo."""
        if origen not in ("telefono", "voz", "llamada", "halo", "reloj"):
            return lista
        activos = self.cfg.proveedores_activos()
        lista = self._fiables_primero(lista, activos)
        d = self._rapidez()
        movibles = [i for i, k in enumerate(lista)
                    if activos.get(k, {}).get("tipo") not in ("claude_code", "ollama") and (d.get(k) or [0, 0])[1] >= 3]
        if len(movibles) < 2:
            return lista
        ordenados = sorted((lista[i] for i in movibles), key=lambda k: d[k][0])
        out = list(lista)
        for i, k in zip(movibles, ordenados):
            out[i] = k
        return out

    def _orden_con_cuota(self, tipo: str, origen: str, de_ti: bool = False) -> list[str]:
        """El orden de abajo, y si el usuario eligio su propio orden en Ajustes (a mano, por credito o por
        inteligencia), ese manda. Solo cambia el orden: los que no sirven para esta pregunta (tus datos no van a
        los que entrenan con lo que reciben), los que estan sin cupo o en pausa siguen fuera.
        de_ti: la respuesta esta en tu memoria. Un modelo que entrena con lo que recibe no la ve (se le quita) y contestaba "no
        tengo información" de algo que si sabes: se salta, aunque la pregunta sea de las dificiles."""
        lista = self._mas_rapidos_primero(self._orden_base(tipo, origen), origen)
        suyo = self.cfg["modelo"].get("orden_usuario") or []
        if suyo:
            pos = {n: i for i, n in enumerate(suyo)}
            lista = sorted(lista, key=lambda n: (pos.get(n, len(pos)), lista.index(n)))
        if de_ti:
            lista = [k for k in lista if not self._entrena(k)] or lista
        return lista

    def _orden_privado(self, tipo: str, origen: str) -> list[str]:
        """Para mandar recuerdos tal cual (corregir, auditar, escribir por ti): nunca un modelo que entrena con ellos, ni aunque
        no quede otro. Quien arma su propio mensaje usa esta lista; _sin_datos_personales solo protege las respuestas."""
        return [k for k in self._orden_con_cuota(tipo, origen) if not self._entrena(k)]

    def _orden_base(self, tipo: str, origen: str) -> list[str]:
        """Los modelos para este tipo de pregunta, con tu Claude Pro donde lo pone el modo de cuota:
        primero (lo que vale la pena) o de respaldo justo antes del local."""
        local = self.cfg["modelo"].get("local_preferido", "local")
        activos = self._activos_sin_pausa()
        # varias cuentas Claude Pro: donde la ruta dice "claude_pro" van todas, en orden (la 1, luego la 2...);
        # las que se quedaron sin cupo ya no estan en 'activos', asi salta sola a la siguiente
        cuentas = [k for k, v in activos.items() if v["tipo"] == "claude_code"]  # ya en orden: trabajo, luego personal
        para_ruta = activos if "claude_pro" in activos or not cuentas else {**activos, "claude_pro": activos[cuentas[0]]}
        lista = selector.alternativas(tipo, para_ruta, origen, local)
        if "claude_pro" in lista or any(k in lista for k in cuentas):
            pos = min(lista.index(k) for k in lista if k in cuentas or k == "claude_pro")
            lista = [k for k in lista if k not in cuentas and k != "claude_pro"]
            lista[pos:pos] = cuentas
        claude = [k for k in lista if k in cuentas]
        if SIN_PERSONAL.get() or origen in DE_FONDO:
            lista = [k for k in lista if activos.get(k, {}).get("rol") != "personal"]
            claude = [k for k in claude if activos.get(k, {}).get("rol") != "personal"]
        if not claude or origen == "llamada":
            return lista  # en llamada manda la rapidez (la ruta de llamada ya lo decide)
        resto = [k for k in lista if k not in claude]
        if origen in ("fondo", "examen"):
            # el trabajo de fondo (archivero, grafo, memoria, el examen nocturno) va primero con los gratis: tu
            # Claude queda para ti
            locales = [i for i, k in enumerate(resto) if activos.get(k, {}).get("tipo") == "ollama"]
            pos = locales[0] if locales else len(resto)
            return resto[:pos] + claude + resto[pos:]
        if self.cuota.claude_primero(tipo):
            return claude + resto
        locales = [i for i, k in enumerate(resto) if self.cfg.proveedores_activos().get(k, {}).get("tipo") == "ollama"]
        pos = locales[0] if locales else len(resto)
        return resto[:pos] + claude + resto[pos:]

    def _entrena(self, nombre: str) -> bool:
        """¿Ese perfil usa lo que recibe para entrenar? (entonces no recibe tus datos)"""
        try:
            provs = self.cfg["proveedores"]
        except (KeyError, TypeError):
            provs = self.cfg.proveedores_activos()
        return entrena_con_datos(nombre, provs)

    def proveedor(self, nombre: str | None) -> tuple[str, dict]:
        activos = self.cfg.proveedores_activos()
        nombre = nombre or self.cfg["modelo"]["principal"]
        if nombre == "auto":
            nombre = selector.elegir("", activos)[0] or ""
        if nombre not in activos:
            if not activos:
                raise proveedores.ErrorProveedor("No hay ningun modelo configurado.")
            if costo_cero.activo(self.cfg) and (otro := selector.elegir("", activos)[0]) in activos:
                return otro, activos[otro]
            nombre = self.cfg["modelo"]["principal"] if self.cfg["modelo"]["principal"] in activos else next(iter(activos))
        return nombre, activos[nombre]

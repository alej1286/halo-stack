"""El cuidado de lo que Halo aprende de la casa: que nada entre como cierto sin que alguien lo confirme, y que lo malo que ya
entro salga solo.

Reglas (las mismas para la camara en vivo, los videos y las fotos):
1. El nombre que da el reconocedor es una idea, no un hecho: hasta que Claude o el usuario lo confirmen es "por confirmar".
2. No se aprende de una foto que no se entiende (LADO_MIN).
3. El nombre vive en un solo sitio, el perfil de la cosa: donde quedo cada cosa lo toma de ahi, y si el perfil se corrige, cambia solo.
4. Lo que dijo el usuario manda y ninguna revision lo toca.
5. Antes de quitar algo se guarda una copia.
"""
from __future__ import annotations

import json
import logging
import time
import zipfile
from pathlib import Path

from .aprender import CON_FOTO_BUENA, CON_FOTO_MALA, IGUAL, SIN_REVISAR
from .base import compactar, copiar

log = logging.getLogger("cerebro")
ESPERA_NOMBRE = 7 * 86400   # lo que nadie confirmo en una semana, o nunca se vio bien, sale
COPIAS = 7


class Revision:
    def __init__(self, carpeta: Path, aprender, objetos, casa):
        self.carpeta, self.aprender, self.objetos, self.casa = Path(carpeta), aprender, objetos, casa
        self.archivo = self.carpeta / "vision" / "revision.json"

    def ultima(self) -> dict:
        try:
            return json.loads(self.archivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def toca(self) -> bool:
        return time.time() - float(self.ultima().get("ts") or 0) > 20 * 3600

    def copia(self) -> Path:
        """Las tres bases y las fotos, en un .zip. Se guardan las ultimas."""
        d = self.carpeta / "respaldos"
        d.mkdir(parents=True, exist_ok=True)
        salida = d / f"lo-aprendido-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
            for quien, ruta in ((self.aprender, self.aprender.raiz / "aprender.db"), (self.objetos, self.carpeta / "objetos.db"), (self.casa, self.casa.raiz / "casa.db")):
                if ruta.is_file():
                    tmp = d / f"_{ruta.name}"
                    with quien._candado:
                        quien._base().commit()  # con algo a medio escribir la copia se queda esperando para siempre
                        copiar(ruta, tmp)
                    z.write(tmp, ruta.name)
                    tmp.unlink()
            for sub in (self.aprender.raiz / "recortes", self.objetos.fotos):
                for f in sub.glob("*.jpg") if sub.is_dir() else ():
                    z.write(f, f"{sub.name}/{f.name}")
        for viejo in sorted(d.glob("lo-aprendido-*.zip"))[:-COPIAS]:
            viejo.unlink()
        return salida

    def revisar(self, a_fondo: bool = False) -> dict:
        """a_fondo: la limpieza que pide el usuario; no espera la semana de gracia."""
        r = {"ts": time.time(), "a_fondo": a_fondo, "copia": self.copia().name}
        if (self.aprender.raiz / "aprender.db").exists():
            r.update(self._perfiles(a_fondo))
        if (self.carpeta / "objetos.db").exists():
            r.update(self.objetos.revisar(a_fondo))
        if a_fondo:
            self.aprender.organizar_pendiente = True  # lo que quedo, a que Claude lo confirme
            self.aprender._guardar_ajustes()
        self.archivo.parent.mkdir(parents=True, exist_ok=True)
        self.archivo.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        log.info("[revision] %s", {k: v for k, v in r.items() if k != "ts"})
        return r

    def _perfiles(self, a_fondo: bool) -> dict:
        import numpy as np
        a, r = self.aprender, {"sin_foto_clara": 0, "vistas_ajenas": 0, "sueltos": 0, "por_verificar": 0}
        with a._candado:
            bd = a._base()
            carpeta = a.raiz / "recortes"
            # fotos que ya no estan, y archivos que no son de nadie
            for v in bd.execute("select id, archivo from vistas where archivo!=''").fetchall():
                if not (carpeta / v["archivo"]).is_file():
                    bd.execute("update vistas set archivo='', lado=0 where id=?", (v["id"],))
                    r["sueltos"] += 1
            de_alguien = {v["archivo"] for v in bd.execute("select archivo from vistas where archivo!=''")}
            for f in carpeta.glob("*.jpg"):
                if f.name not in de_alguien:
                    f.unlink()
                    r["sueltos"] += 1
            # Claude lo miro y no lo confirmo: sigue siendo una suposicion
            r["dudosas"] = bd.execute("update grupos set estado='tuya', idea=nombre, nombre='', quien='', completo=0 "
                                      "where estado='identificada' and quien='reconocedor' and visto_claude=1").rowcount
            # un nombre que Claude le puso a una foto que no se entiende vale lo mismo que una suposicion
            if a_fondo:
                bd.execute("update grupos set estado='tuya', idea=nombre, nombre='', quien='', completo=0 where estado='identificada' and quien='claude' "
                           f"and entrenado=0 and exists (select 1 from vistas v where v.grupo=grupos.id and v.archivo!='') and not {CON_FOTO_BUENA} and not {CON_FOTO_MALA}")
            # sola, la revision no borra lo que tiene una foto grande pero movida: espera a verse mejor (y caduca al mes, como lo demas)
            esperan = "0" if a_fondo else f"(estado in ('nueva','tuya') and {CON_FOTO_MALA})"
            limite = time.time() - (0 if a_fondo else ESPERA_NOMBRE)
            malos = [g["id"] for g in bd.execute(f"select id from grupos where quien!='tu' and (estado='apartada' or not exists (select 1 from vistas v where v.grupo=grupos.id) "
                                                 "or (estado='nueva' and not exists (select 1 from vistas v where v.grupo=grupos.id and v.archivo!='')) "
                                                 f"or ((estado in ('nueva','tuya') or (estado='identificada' and {SIN_REVISAR})) and ultima<=? and not {CON_FOTO_BUENA} and not {esperan}))", (limite,))]
            for g in malos:
                self._quitar(bd, g)
            r["sin_foto_clara"] = len(malos)
            # vistas que Halo se agrego solo y se parecen mas a otra cosa que a la suya: asi se contamina un perfil
            f = bd.execute(f"select v.id, v.grupo, v.archivo, v.huella, v.solo from vistas v join grupos g on g.id=v.grupo where g.estado='identificada' and not {SIN_REVISAR}").fetchall()
            if f:
                m = np.array([np.frombuffer(x["huella"], np.float32) for x in f], np.float32)
                de, solo = np.array([x["grupo"] for x in f]), np.array([bool(x["solo"]) for x in f])
                for i in np.flatnonzero(solo):
                    s = m[~solo] @ m[i]
                    suyo, ajeno = s[de[~solo] == de[i]], s[de[~solo] != de[i]]
                    if len(suyo) and (suyo.max() < IGUAL - .1 or (len(ajeno) and ajeno.max() > suyo.max())):
                        a._borrar_recorte(f[i]["archivo"])
                        bd.execute("delete from vistas where id=?", (f[i]["id"],))
                        r["vistas_ajenas"] += 1
            r["por_verificar"] = bd.execute(f"select count(*) from grupos where (estado in ('nueva','tuya') and {CON_FOTO_BUENA}) or (estado='identificada' and {SIN_REVISAR})").fetchone()[0]
            r["confirmadas"] = bd.execute(f"select count(*) from grupos where estado='identificada' and not {SIN_REVISAR}").fetchone()[0]
            bd.commit()
            a._memo = None
            r["compactada"] = compactar(bd)
        return r

    def _quitar(self, bd, g: int):
        for v in bd.execute("select archivo from vistas where grupo=?", (g,)).fetchall():
            self.aprender._borrar_recorte(v["archivo"])
        bd.execute("delete from vistas where grupo=?", (g,))
        bd.execute("delete from grupos where id=?", (g,))
        bd.execute("delete from comparadas where a=? or b=?", (g, g))

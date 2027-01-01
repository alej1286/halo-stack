"""Cuando falla la tarjeta de video: la sesion caida se suelta, se carga otra y el procesador cubre un rato."""
import asyncio
import io
import time

import numpy as np
import onnxruntime as ort
import pytest
from onnxruntime.capi.onnxruntime_pybind11_state import EPFail
from PIL import Image

from cerebro import documentos, tarjeta
from cerebro import objetos as ob
from cerebro.aprender import Huellas

CUDA, CPU = "CUDAExecutionProvider", "CPUExecutionProvider"


@pytest.fixture(autouse=True)
def sin_reposo(monkeypatch):
    monkeypatch.setattr(tarjeta, "_hasta", 0.0)
    monkeypatch.setattr(ob, "_ram_libre_gb", lambda: 99.0)


def foto() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 90, 90)).save(b, "JPEG")
    return b.getvalue()


class Nodo:
    def __init__(self, name, type="tensor(float)"):
        self.name, self.type = name, type


class Sesion:
    """Una InferenceSession de mentira; las de la tarjeta fallan mientras `rota`."""
    rota = True
    creadas: list = []

    def __init__(self, ruta="", sess_options=None, providers=(CPU,)):
        self.gpu = CUDA in [p if isinstance(p, str) else p[0] for p in providers]
        self.respaldo = True
        Sesion.creadas.append(self)

    def disable_fallback(self):
        self.respaldo = False

    def get_providers(self):
        return [CUDA, CPU] if self.gpu else [CPU]

    def get_inputs(self):
        return [Nodo("pixel_values")]

    def get_outputs(self):
        return [Nodo("logits"), Nodo("pred_boxes")]

    def run(self, nombres, entradas):
        if self.gpu and Sesion.rota:
            raise EPFail("CUDNN_BACKEND_API_FAILED")
        x = entradas["pixel_values"]
        if x.shape[-1] == 224:  # las huellas
            return [np.ones((len(x), 3, 4), np.float32)]
        return [np.full((1, 1, 1), -50, np.float32), np.zeros((1, 1, 4), np.float32)]


@pytest.fixture
def onnx_falso(monkeypatch):
    monkeypatch.setattr(ort, "InferenceSession", Sesion)
    monkeypatch.setattr(ort, "get_available_providers", lambda: [CUDA, CPU])
    Sesion.rota, Sesion.creadas = True, []


class Detector:
    sesion, aviso, en_gpu, _bajar = object(), "", False, None

    async def preparar(self, gpu=False):
        self.sesion = object()

    def mirar(self, jpeg, piso=0):
        return []

    def soltar(self):
        self.sesion = None


class Buscador(ob.Buscador):
    """El de verdad, salvo bajar y cargar el modelo."""

    def __init__(self, carpeta):
        super().__init__(carpeta)
        self.pedidos = []

    async def preparar(self, bajar, libre_mb):
        self.pedidos.append(libre_mb)
        self.en_gpu = libre_mb >= 2000
        self.sesion = Sesion(providers=[CUDA, CPU] if self.en_gpu else [CPU])


def con_camara(tmp_path):
    o = ob.Objetos(tmp_path, detector=Detector(), buscador=Buscador(tmp_path))
    o.activa = True

    async def libres():
        return 8000
    o.vram_libre = libres
    return o


class DetectorEnTarjeta(Detector):
    def __init__(self):
        self.pedidos = []
        self.sesion = None

    async def preparar(self, gpu=False):
        if self.sesion is None:
            self.pedidos.append(gpu)
            self.en_gpu, self.sesion = gpu, Sesion(providers=[CUDA, CPU] if gpu else [CPU])

    def mirar(self, jpeg, piso=0):
        x = np.zeros((1, 3, 8, 8), np.float32)
        ob._correr(self, lambda s: s.run(None, {"pixel_values": x}))
        return [{"n": "cup", "p": .9, "caja": [.1, .1, .2, .2]}]


def test_si_falla_la_tarjeta_esa_misma_imagen_se_mira_con_el_procesador(tmp_path, onnx_falso):
    """Los dos modelos estaban en la tarjeta y caian de uno en uno: mas de un minuto sin reconocer nada."""
    o = con_camara(tmp_path)
    o.detector, dichos = DetectorEnTarjeta(), []

    class Emulador:
        async def difundir(self, d):
            dichos.append(d)
    o.emulador = Emulador()
    asyncio.run(o._mirar(foto(), True))
    assert o.detector.pedidos == [True, False] and o.buscador.pedidos == [8000, 0]
    assert o.error == "" and o._fallo_en == 0.0 and not o._ocupado and tarjeta.en_reposo()
    assert [x["nombre"] for d in dichos if d["t"] == "obj_vistos" for x in d["objetos"]] == ["taza"]


def test_si_el_procesador_tambien_falla_no_se_queda_dando_vueltas(tmp_path, onnx_falso, monkeypatch):
    o = con_camara(tmp_path)

    def falla(*_):
        raise EPFail("nada sirve")
    monkeypatch.setattr(Sesion, "run", falla)
    asyncio.run(o._mirar(foto(), True))
    assert o.buscador.pedidos == [8000, 0] and "nada sirve" in o.error and not o._ocupado
    assert o._fallo_en - time.monotonic() > 30


def test_la_cudnn_de_halo_se_carga_antes_que_el_oido(tmp_path, monkeypatch):
    """La vista tomaba la cuDNN de otro programa y el oido cambiaba las carpetas a mitad: fallaba o se colgaba."""
    import os
    import sys
    from types import ModuleType

    from cerebro import voz
    orden, bin_ = [], tmp_path / "nvidia" / "cudnn" / "bin"
    bin_.mkdir(parents=True)
    (bin_ / "cudnn64_9.dll").write_bytes(b"x")
    monkeypatch.setattr(tarjeta, "_cudnn", None)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    monkeypatch.setattr(os, "add_dll_directory", lambda c: None, raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(tarjeta.ctypes, "CDLL", lambda f: orden.append(os.path.relpath(f, tmp_path).replace(os.sep, "/")) or object())

    class Oido(ModuleType):
        def __getattr__(self, n):
            if n == "WhisperModel":
                orden.append("oido")
                return object
            raise AttributeError(n)
    monkeypatch.setitem(sys.modules, "faster_whisper", Oido("faster_whisper"))
    w = voz.Whisper({})
    monkeypatch.setattr(w, "_cargar_de_verdad", lambda M: None)
    w._cargar()
    tarjeta.preparar()  # las demas veces no hace nada
    assert orden == ["nvidia/cudnn/bin/cudnn64_9.dll", "oido"]
    assert str(bin_) in os.environ["PATH"]


def test_pasado_el_reposo_vuelve_a_probar_la_tarjeta(tmp_path, onnx_falso, monkeypatch):
    o = con_camara(tmp_path)

    async def pasos():
        await o._mirar(foto(), True)
        await o._mirar(foto(), True)
        await o._mirar(foto(), True)
        assert o.buscador.pedidos == [8000, 0]  # durante el reposo no se toca
        Sesion.rota = False
        monkeypatch.setattr(tarjeta, "_hasta", time.monotonic() - 1)
        await o._mirar(foto(), True)
        assert o.buscador.pedidos == [8000, 0, 8000] and o.buscador.en_gpu and o.error == ""
    asyncio.run(pasos())


def test_si_no_carga_en_la_tarjeta_el_siguiente_usa_el_procesador(tmp_path, onnx_falso):
    o = con_camara(tmp_path)
    real = o.buscador.preparar

    async def preparar(bajar, libre):
        if libre >= 2000:
            o.buscador.pedidos.append(libre)
            raise EPFail("no cabe")
        await real(bajar, libre)
    o.buscador.preparar = preparar

    async def pasos():
        await o._mirar(foto(), True)
        await o._mirar(foto(), True)
        assert o.buscador.pedidos == [8000, 0] and o.error == ""
    asyncio.run(pasos())


def test_un_video_repite_la_imagen_con_el_modelo_cargado_de_nuevo(tmp_path, onnx_falso):
    """videos.py y "esto es X" no pasan por _mirar."""
    o = con_camara(tmp_path)

    async def pasos():
        assert await o.con_sesion(o.buscador.mirar, foto()) == []
        assert o.buscador.pedidos == [8000, 0]
        o.buscador.soltar()  # otro hilo lo solto a mitad del video
        assert await o.con_sesion(o.buscador.mirar, foto()) == []
    asyncio.run(pasos())


def test_soltar_mientras_otro_hilo_mira_no_rompe(tmp_path):
    b = ob.Buscador(tmp_path)

    class SeSuelta(Sesion):
        def get_inputs(self):
            b.soltar()
            return super().get_inputs()
    b.sesion = SeSuelta()
    assert b.mirar(foto()) == []


def test_las_huellas_siguen_en_el_procesador_y_luego_vuelven(tmp_path, onnx_falso, monkeypatch):
    (tmp_path / "dinov2-small.onnx").write_bytes(b"x")
    h = Huellas(tmp_path)
    h.gpu = True
    assert h.calcular([Image.new("RGB", (10, 10))]).shape == (1, 8)
    assert [s.gpu for s in Sesion.creadas] == [True, False] and tarjeta.en_reposo()
    assert not any(s.respaldo for s in Sesion.creadas)  # sin el respaldo interno de onnxruntime
    Sesion.rota = False
    monkeypatch.setattr(tarjeta, "_hasta", time.monotonic() - 1)
    h.calcular([Image.new("RGB", (10, 10))])
    assert Sesion.creadas[-1].gpu


def test_los_dos_reconocedores_apagan_el_respaldo_interno(tmp_path, onnx_falso, monkeypatch):
    import json

    import tokenizers

    class Palabras:
        ids: list = [1]

        @staticmethod
        def from_file(ruta):
            return Palabras()

        def encode(self, frase):
            return self
    monkeypatch.setattr(tokenizers, "Tokenizer", Palabras)
    config = tmp_path / "c.json"
    config.write_text(json.dumps({"id2label": {str(i): "key" for i in range(80)}}), encoding="utf-8")
    d, b = ob.Detector(tmp_path), ob.Buscador(tmp_path)
    d._cargar(tmp_path / "m.onnx", config, True)
    b._cargar(tmp_path / "m.onnx", tmp_path / "t.json", True)
    assert not d.sesion.respaldo and not b.sesion.respaldo


def test_la_voz_local_se_carga_de_nuevo_en_el_procesador(tmp_path, onnx_falso, monkeypatch):
    import kokoro_onnx

    from cerebro import habla

    class Kokoro:
        def __init__(self, sesion):
            self.sesion = sesion

        @staticmethod
        def from_session(sesion, voces):
            return Kokoro(sesion)

        def create(self, texto, **k):
            if self.sesion.gpu and Sesion.rota and texto == "adiós":
                raise EPFail("CUDNN_BACKEND_API_FAILED")
            return np.zeros(240, np.float32), habla.TASA
    monkeypatch.setattr(kokoro_onnx, "Kokoro", Kokoro)
    monkeypatch.setattr(ort, "preload_dlls", lambda: None, raising=False)
    monkeypatch.delenv("HALO_HABLA_FALSA", raising=False)
    monkeypatch.setattr(tarjeta, "preparar", lambda: orden.append(len(Sesion.creadas)))
    orden: list = []
    h = habla.Habla({}, tmp_path)
    assert len(h._sintetizar_aqui("adiós")) == 480
    assert orden == [0]  # antes de abrir la primera, la de la tarjeta
    assert [s.gpu for s in Sesion.creadas] == [True, False] and h.dispositivo == "CPU"
    assert not any(s.respaldo for s in Sesion.creadas) and tarjeta.en_reposo()


def test_el_ocr_caido_se_cambia_por_otro(monkeypatch):
    import sys

    import rapidocr_onnxruntime

    motores = []

    class RapidOCR:
        def __init__(self, **k):
            self.gpu = bool(k)
            motores.append(self)

        def __call__(self, imagen, **k):
            if self.gpu:
                raise EPFail("CUDNN_BACKEND_API_FAILED")
            return [([[0, 0], [9, 0], [9, 9], [0, 9]], "hola", .9)], None
    monkeypatch.setattr(rapidocr_onnxruntime, "RapidOCR", RapidOCR)
    orden: list = []
    monkeypatch.setattr(tarjeta, "preparar", lambda: orden.append(len(motores)))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(documentos, "_OCR", None)
    monkeypatch.setattr(documentos, "_OCR_POR_FALLO", False, raising=False)
    assert "hola" in documentos.ocr(Image.new("RGB", (20, 20)))
    assert orden == [0]  # antes de crear el primero
    assert [m.gpu for m in motores] == [True, False] and tarjeta.en_reposo()


def test_durante_el_reposo_no_se_recarga_aunque_haya_sitio(tmp_path, onnx_falso):
    o = con_camara(tmp_path)

    async def pasos():
        await o._mirar(foto(), True)
        await o._mirar(foto(), True)
        o._reviso = time.monotonic() - 121  # ya toca mirar si hay sitio
        await o._mirar(foto(), True)
        assert o.buscador.pedidos == [8000, 0]
    asyncio.run(pasos())


def test_si_tampoco_anda_en_el_procesador_vuelve_a_esperar_un_minuto(tmp_path, onnx_falso):
    o = con_camara(tmp_path)

    def nunca(jpeg, piso=0):
        raise tarjeta.FalloSesion("tampoco")
    o.detector.mirar = nunca

    async def pasos():
        esperas = []
        for _ in range(3):
            await o._mirar(foto(), True)
            esperas.append(round(o._fallo_en - time.monotonic()))
        assert esperas == [5, 60, 60]
    asyncio.run(pasos())


def kokoro_falso(monkeypatch, al_crear):
    import kokoro_onnx

    from cerebro import habla

    class Kokoro:
        def __init__(self, sesion):
            self.sesion = sesion

        @staticmethod
        def from_session(sesion, voces):
            return Kokoro(sesion)

        def create(self, texto, **k):
            al_crear(self.sesion, texto)
            return np.zeros(240, np.float32), habla.TASA
    monkeypatch.setattr(kokoro_onnx, "Kokoro", Kokoro)
    monkeypatch.setattr(ort, "preload_dlls", lambda: None, raising=False)
    monkeypatch.delenv("HALO_HABLA_FALSA", raising=False)
    return habla


def test_la_voz_no_se_pierde_si_la_tarjeta_falla_al_calentar(tmp_path, onnx_falso, monkeypatch):
    def al_crear(sesion, texto):
        if sesion.gpu:
            raise EPFail("CUDNN_BACKEND_API_FAILED")
    h = kokoro_falso(monkeypatch, al_crear).Habla({}, tmp_path)
    assert len(h._sintetizar_aqui("buenas")) == 480
    assert [s.gpu for s in Sesion.creadas] == [True, False] and h.dispositivo == "CPU" and tarjeta.en_reposo()


def test_un_kokoro_sin_calentar_no_se_queda_puesto(tmp_path, onnx_falso, monkeypatch):
    def al_crear(sesion, texto):
        raise EPFail("roto")
    h = kokoro_falso(monkeypatch, al_crear).Habla({}, tmp_path)
    with pytest.raises(EPFail):
        h._cargar()
    assert h._k is None


def test_el_proceso_de_voz_se_vuelve_a_probar(tmp_path, monkeypatch):
    from cerebro import habla

    h = habla.Habla({"habla_proceso": True}, tmp_path)
    arranques = []

    def arrancar():
        arranques.append(1)
        if len(arranques) == 1:
            raise RuntimeError("no arranco")
    monkeypatch.setattr(h, "_iniciar_proceso", arrancar)
    monkeypatch.setattr(h, "_pedir_al_proceso", lambda texto: b"proceso")
    monkeypatch.setattr(h, "_sintetizar_aqui", lambda texto: b"aqui")
    assert h._sintetizar("uno") == b"aqui" and h._sintetizar("dos") == b"aqui" and len(arranques) == 1
    monkeypatch.setattr(h, "_proc_no_antes", time.monotonic() - 1, raising=False)
    assert h._sintetizar("tres") == b"proceso"


def test_la_vista_prepara_la_tarjeta_antes_de_abrir_sus_modelos(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    import tokenizers
    orden = []

    class Alto(Exception):
        pass

    def abrir(*a, **k):
        orden.append("sesion")
        raise Alto
    monkeypatch.setattr(ort, "get_available_providers", lambda: [CUDA, CPU])
    monkeypatch.setattr(ort, "InferenceSession", abrir)
    monkeypatch.setattr(tarjeta, "preparar", lambda: orden.append("preparar"))
    lector = SimpleNamespace(encode=lambda t: SimpleNamespace(ids=[1, 2]))
    monkeypatch.setattr(tokenizers, "Tokenizer", SimpleNamespace(from_file=lambda f: lector))
    (tmp_path / "d.json").write_text(json.dumps({"id2label": {str(i): f"c{i}" for i in range(400)}}))
    huellas = Huellas(tmp_path)
    huellas.gpu = True
    (tmp_path / f"{huellas.modelo}.onnx").write_bytes(b"x")
    for abre in (lambda: ob.Detector(tmp_path)._cargar(tmp_path / "x.onnx", tmp_path / "d.json", True),
                 lambda: ob.Buscador(tmp_path)._cargar(tmp_path / "x.onnx", tmp_path / "d.json", True),
                 huellas._cargar):
        orden.clear()
        with pytest.raises(Alto):
            abre()
        assert orden == ["preparar", "sesion"]


def test_si_el_buscador_no_carga_en_la_tarjeta_tambien_se_sigue_con_el_procesador(tmp_path, onnx_falso, monkeypatch):
    o = con_camara(tmp_path)
    o.detector, cargar = DetectorEnTarjeta(), o.buscador.preparar
    Sesion.rota = False

    async def no_cabe(bajar, libre_mb):
        if libre_mb >= 2000:
            o.buscador.pedidos.append(libre_mb)
            raise EPFail("no cabe")
        await cargar(bajar, libre_mb)
    o.buscador.preparar = no_cabe
    asyncio.run(o._mirar(foto(), True))
    assert o.detector.pedidos == [True, False] and o.buscador.pedidos == [8000, 0]
    assert o.error == "" and o._fallo_en == 0.0 and not o._ocupado
    # y lo mismo al ver un video o al decirle "esto es..."
    monkeypatch.setattr(tarjeta, "_hasta", 0.0)
    o.buscador.sesion = None
    assert asyncio.run(o.con_sesion(o.buscador.mirar, foto())) == []
    assert o.buscador.pedidos == [8000, 0, 8000, 0]


def test_si_avisar_falla_la_camara_no_se_queda_ocupada(tmp_path, onnx_falso, monkeypatch):
    o = con_camara(tmp_path)
    o.buscador.sesion, o.buscador.en_gpu, o._ocupado = Sesion(providers=[CUDA]), True, True

    async def no_hay_a_quien():
        raise OSError("se fue")
    monkeypatch.setattr(o, "_avisar", no_hay_a_quien)
    with pytest.raises(OSError):
        asyncio.run(o._mirar(foto(), True))
    assert not o._ocupado

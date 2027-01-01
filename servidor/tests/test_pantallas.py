"""El recorrido por las pantallas: que no falte ninguna, que cace lo roto y que no cambie nada."""
import asyncio
import json
import re
from pathlib import Path

import pytest

from cerebro import pantallas as p

APP = Path(__file__).resolve().parents[2] / "app" / "lib" / "pantallas"


def _todas():
    return [q for qs in p.RECORRIDO.values() for q in qs]


def test_toda_pantalla_de_la_app_esta_en_el_recorrido():
    """Una pantalla nueva que nadie recorre se puede romper sin que nadie lo note."""
    clases = {c for f in APP.glob("*.dart") for c in re.findall(r"^class ((?:[A-Z]\w*Pantalla|Explorar\w+)) extends", f.read_text("utf-8"), re.M)}
    assert len(clases) > 15
    miradas = {q.clase for q in _todas() if q.clase}
    assert clases == miradas | set(p.SIN_RECORRER), "falta en RECORRIDO (o decir por que no, en SIN_RECORRER)"
    assert not miradas & set(p.SIN_RECORRER)


def test_toda_seccion_de_ajustes_esta_en_el_recorrido():
    secciones = set(re.findall(r"_seccion\(Icons\.\w+, '([^']+)'", (APP / "ajustes_pantalla.dart").read_text("utf-8")))
    solo_celular = {"Versión de la app", "Uso de la PC", "Celular (mensajes, llamadas, Waze)"}
    assert solo_celular < secciones
    assert secciones - solo_celular == {q.nombre for q in p.RECORRIDO["Ajustes"] if not q.clase}


PAGINA = """<!doctype html><body><flt-semantics-placeholder></flt-semantics-placeholder><div id=z></div><script>
const z = document.getElementById('z');
const pieza = (t, f) => { const e = document.createElement('flt-semantics'); e.textContent = t;
  if (f) { e.setAttribute('flt-tappable', ''); e.onclick = f; } z.append(e); };
const inicio = () => { z.textContent = ''; pieza('PC conectada'); pieza('Ajustes', () => {});
  pieza('Sana', () => otra('todo bien')); pieza('Gris', () => otra('')); pieza('Rota', () => {
    fetch('/sistema/fallo-app', {method: 'POST', body: JSON.stringify({que: 'RenderBox sin tamaño'})}); otra('todo bien'); });
  pieza('Con error', () => { otra('todo bien'); pieza("type 'Null' is not a subtype of type 'String'"); });
  pieza('Sin datos', () => { fetch('/roto'); otra('todo bien'); });
  pieza('12\\nCon numerito', () => otra('todo bien')); pieza('Notas de un recuerdo', () => otra('')); pieza('Notas', () => otra('todo bien'));
  pieza('Con prefijo', () => { otra('todo bien'); pieza("Objetos: type 'Null' is not a subtype of type 'int'"); });
  pieza('Habla de errores', () => { otra('todo bien'); pieza('- Fichas: Null check operator, no se pudo mostrar (RangeError)'); });
  pieza('Marca', () => { fetch('/novedades/visto', {method: 'POST', body: '{}'}); otra('todo bien'); });
  pieza('A la segunda', () => otra(localStorage.v ? 'todo bien' : '', localStorage.v = 1)); };
const otra = (t) => { z.textContent = ''; pieza('Back', inicio); if (t) pieza(t); };
document.querySelector('flt-semantics-placeholder').onclick = inicio;
</script>"""


@pytest.fixture
def pagina():
    """Un servidor con una app de mentira. Da la direccion y los pedidos que SI le llegaron."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    llegaron = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            llegaron.append(("GET", self.path))
            self.send_response(500 if self.path == "/roto" else 200)
            self.send_header("content-type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(PAGINA.encode())

        def do_POST(self):  # noqa: N802
            llegaron.append(("POST", self.path))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", llegaron
    s.shutdown()


def _correr(url, *nombres):
    return asyncio.run(p.recorrer(url, 1.5, {"Ajustes": tuple(p.Pantalla(n, (n,), "todo bien") for n in nombres)}))


def test_caza_cada_forma_de_romperse_y_la_siguiente_no_paga(pagina):
    r = _correr(pagina[0], "Gris", "Sana", "Rota", "Con error", "Sin datos", "No existe", "Con prefijo", "Sana")
    por = {f["pantalla"]: f["por_que"] for f in r["fallos"]}
    assert r["vistas"] == 8 and set(por) == {"Gris", "Rota", "Con error", "Sin datos", "No existe", "Con prefijo"}
    assert "sin mostrar" in por["Gris"] and "no se pudo dibujar" in por["Rota"] and "error en medio" in por["Con error"]
    assert "RenderBox" not in por["Rota"]  # con datos de verdad, el mensaje del error no se copia
    assert "500 a /roto" in por["Sin datos"] and "no apareció" in por["No existe"]


def test_un_tropiezo_no_es_un_fallo(pagina):
    assert _correr(pagina[0], "A la segunda", "Sana")["fallos"] == []


def test_lo_nuevo_sin_ver_y_los_nombres_parecidos_no_confunden(pagina):
    """Con datos de verdad hay numeritos rojos ("12 Notas") y recuerdos que empiezan igual que un boton."""
    assert _correr(pagina[0], "Con numerito", "Notas", "Habla de errores")["fallos"] == []


def test_mirar_no_cambia_nada(pagina):
    url, llegaron = pagina
    assert _correr(url, "Marca", "Rota")["vistas"] == 2
    assert [x for x in llegaron if x[0] != "GET"] == []


def test_si_la_app_no_abre_lo_dice(pagina, monkeypatch):
    monkeypatch.setattr(p, "ESPERA_ABRIR", 1500)
    with pytest.raises(p.NoAbre):
        asyncio.run(p.recorrer("http://127.0.0.1:9", 1, {}))


def test_el_canal_solo_deja_pasar_el_latido():
    """Por el WebSocket iria una pregunta o un "ya lo vi": a la PC solo le llega que la pagina sigue abierta."""
    enviados, oir = [], []

    class Pc:
        send = staticmethod(enviados.append)

    class Ws:
        connect_to_server = staticmethod(lambda: Pc)
        on_message = staticmethod(oir.append)

    class Pagina:
        async def route(self, *_): pass
        async def route_web_socket(self, _, f): f(Ws)
        def on(self, *_): pass
    asyncio.run(p.Recorrido(Pagina(), "http://x").preparar())
    for d in ({"t": "ping", "id": "latido"}, {"t": "pregunta", "texto": "hola"}, {"t": "telefono"}):
        oir[0](json.dumps(d))
    assert [json.loads(x)["t"] for x in enviados] == ["ping"]

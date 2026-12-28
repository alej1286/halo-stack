"""Lo que Halo tiene en mente de tus correos. Datos inventados."""
import time
from datetime import date, datetime

from cerebro import seguimiento, vigia

HOY = date(2031, 3, 10)
CORREOS = [{"id": "c1", "de": "Lucia Prado", "asunto": "Fwd: Service Appointment Confirmation", "fecha": "2031-03-09 22:10",
            "texto": "Your appointment at Taller Sol, 100 Calle Luna, is on 03/10/2031 at 11:00 AM with advisor Marco "
                     "Rey for check engine light."},
           {"id": "c2", "de": "Seguros Faro", "asunto": "Signature needed", "fecha": "2031-03-01 09:00",
            "texto": "Please sign the removal form by 03/10/2031 or call us at (305) 555-0101."}]


def test_validar_y_lineas():
    d = {"asuntos": [
        {"n": 1, "tipo": "cita", "que": "Cita en Taller Sol por la luz del motor", "fecha": "2031-03-10",
         "hora": "11:00", "quien": "Taller Sol", "detalles": "100 Calle Luna, asesor Marco Rey"},
        {"n": 2, "tipo": "plazo", "que": "Firmar el formulario de Seguros Faro", "fecha": "2031-03-10", "hora": "",
         "quien": "Seguros Faro", "detalles": "o llamar al (305) 555-0101"},
        {"n": 2, "tipo": "plazo", "que": "Pagar 900 a Banco Lejano", "fecha": "2031-03-12"},  # inventado
        {"n": 9, "tipo": "cita", "que": "No existe"}, {"n": 1, "tipo": "otro", "que": "x"}]}
    asuntos = seguimiento.validar(d, CORREOS, HOY)
    assert [a["tipo"] for a in asuntos] == ["cita", "plazo"]
    lineas = seguimiento.lineas({"asuntos": asuntos}, HOY)
    assert lineas[0].startswith("[seguimiento cita, HOY 11:00]") and "Marco Rey" in lineas[0]
    assert "555-0101" in lineas[1]
    assert vigia._fuente(lineas[0]) == "seguimiento"


def test_se_cierra_solo_y_esperas_caducan():
    viejo = {"id": "a", "tipo": "plazo", "que": "x", "fecha": "2031-03-01", "estado": "abierto", "creado": time.time()}
    espera = {"id": "b", "tipo": "espera", "que": "y", "fecha": "", "estado": "abierto",
              "creado": time.time() - 40 * 86400}
    nuevo = {"id": "c", "tipo": "espera", "que": "z", "fecha": "", "estado": "abierto", "creado": time.time()}
    assert [a["id"] for a in seguimiento.abiertos({"asuntos": [viejo, espera, nuevo]}, HOY)] == ["c"]


def test_recordar_cita_dos_horas_antes():
    a = {"id": "a", "tipo": "cita", "que": "Taller", "fecha": "2031-03-10", "hora": "11:00", "estado": "abierto",
         "creado": time.time()}
    d = {"asuntos": [a]}
    assert seguimiento.por_recordar(d, datetime(2031, 3, 10, 9, 30)) == [a]
    assert seguimiento.por_recordar(d, datetime(2031, 3, 10, 7, 0)) == []
    a["recordado"] = 1
    assert seguimiento.por_recordar(d, datetime(2031, 3, 10, 9, 30)) == []


def test_cerrar(tmp_path):
    d = {"asuntos": [{"id": "a", "tipo": "tarea", "que": "x", "fecha": "", "estado": "abierto", "creado": time.time()}],
         "vistos": []}
    seguimiento.guardar(tmp_path, d)
    assert seguimiento.cerrar(tmp_path, "a")
    assert seguimiento.abiertos(seguimiento.leer(tmp_path)) == []


def test_ruido_no_deja_asuntos():
    ruido = [{"id": "r1", "de": "LinkedIn Job Alerts", "asunto": "Software Engineer jobs", "fecha": "2031-03-09 08:00",
              "texto": "Apply now to Software Engineer"}]
    d = {"asuntos": [{"n": 1, "tipo": "tarea", "que": "Revisar vacantes de Software Engineer"}]}
    assert seguimiento.validar(d, ruido, HOY) == []

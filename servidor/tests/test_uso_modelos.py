import tempfile
import unittest
from pathlib import Path

from cerebro import uso_modelos as uso


class UsoModelosTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        uso.configurar(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_limite_y_persistencia(self):
        url, modelo = "https://example.com/v1", "modelo"
        uso.limite(url, modelo, 2)
        uso.intentar(url, modelo)
        uso.intentar(url, modelo)
        with self.assertRaises(uso.LimiteLocal):
            uso.intentar(url, modelo)
        uso.configurar(Path(self.tmp.name))
        self.assertEqual(uso.estado(url, modelo)["solicitudes"], 2)
        self.assertEqual(uso.estado(url, modelo)["limite_local"], 2)
        uso.limite(url, modelo, None)
        uso.intentar(url, modelo)
        self.assertEqual(uso.estado(url, modelo)["solicitudes"], 3)

    def test_local_no_cuenta_y_cabeceras_reales(self):
        uso.intentar("http://127.0.0.1:8090/v1", "local")
        self.assertEqual(uso.estado("http://127.0.0.1:8090/v1", "local")["solicitudes"], 0)
        url = "https://example.com/v1"
        uso.observar(url, "m", {"x-ratelimit-limit-tokens": "100",
                                 "x-ratelimit-remaining-tokens": "40"})
        self.assertEqual(uso.estado(url, "m")["tokens_proveedor"]["restantes"], 40)
        uso.observar(url, "otro", {})
        self.assertIsNone(uso.estado(url, "otro")["tokens_proveedor"])

    def test_limites_invalidos(self):
        for valor in (-1, 0, True, "5", 1000001):
            with self.assertRaises(ValueError):
                uso.limite("https://example.com", "m", valor)


if __name__ == "__main__":
    unittest.main()

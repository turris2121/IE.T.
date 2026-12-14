"""Run with: python3 -m unittest discover barcos/tests"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import boats as B  # noqa: E402

P = B.load_ports()
SEEN = "2026-12-09T13:30"


def visit(ship="HMM NARU", state="programado", date="2026-12-08T12:00", **k):
    return B.call("ALTAMIRA", ship, state, ports=P, **({"date": date} | k))


class Cargo(unittest.TestCase):
    def test_altamira_cells(self):
        self.assertEqual(B.altamira_cargo("carga", "FLUORITA--14000"), [{"operacion": "carga", "producto": "Fluorita", "cantidad": 14000.0, "unidad": "t"}])
        self.assertEqual(B.altamira_cargo("carga", "AUTOMOVILES--2816")[0]["unidad"], "vehículos")
        self.assertEqual([(c["producto"], c["cantidad"]) for c in B.altamira_cargo("descarga", "TOLUENO/XILENO--1200/1800")], [("Tolueno", 1200), ("Xileno", 1800)])
        self.assertEqual(B.altamira_cargo("descarga", "CAMBIO DE TRIPULANTES--0"), [])
        self.assertEqual(B.altamira_cargo("carga", "0"), [])

    def test_unclear_units_stay_empty(self):
        self.assertEqual(B.altamira_cargo("carga", "460--450")[0], {"operacion": "carga", "producto": "", "cantidad": 450.0, "unidad": ""})
        self.assertEqual(B.altamira_cargo("carga", "TORRES EOLICAS--12")[0]["unidad"], "")

    def test_wrapped_tampico_amounts(self):
        self.assertEqual([c["cantidad"] for c in B.cargo("descarga", "GASOLINA PREMIUM/TURBOSINA", "17,395/7,76 3", "t")], [17395, 7763])


class Places(unittest.TestCase):
    def test_places(self):
        self.assertEqual(B.place("HIBIKINADA", P), ("Hibikinada", "JP"))
        self.assertEqual(B.place("FREEPORT, U.S.A.", P), ("Freeport", "US"))
        self.assertEqual(B.place("FREEPORT", P), ("Freeport", ""))      # Texas or Bahamas
        self.assertEqual(B.place("ESTADO", P), ("", "US"))               # how Tampico writes Estados Unidos
        self.assertEqual(B.place("NO DEFINIDO.", P), ("", ""))
        self.assertEqual(B.place("A LA MAR", P)[1], "MX")


class Visits(unittest.TestCase):
    load = B.altamira_cargo("carga", "FLUORITA--14000")

    def test_plan_then_berth_is_one_export(self):
        v = B.merge([], [visit(cargas=self.load)], SEEN)
        v = B.merge(v, [visit(state="en puerto", date="", berth="2026-12-08T12:33", dest="HIBIKINADA")], SEEN)
        rows = B.table(v)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["sentido"], rows[0]["destino_pais"], rows[0]["cantidad"], rows[0]["estado"]), ("exportación", "JP", 14000, "en puerto"))

    def test_newer_plan_replaces_the_cargo(self):
        v = B.merge([], [visit(cargas=self.load)], SEEN)
        v = B.merge(v, [visit(cargas=B.altamira_cargo("carga", "FLUORITA--15000"))], SEEN)
        self.assertEqual([c["cantidad"] for x in v for c in x["cargas"]], [15000])

    def test_two_lines_of_one_plan_are_two_cargos(self):
        lines = [visit(cargas=B.altamira_cargo("descarga", x)) for x in ("METANOL--4100", "MONOMERO DE ESTIRENO--7000")]
        self.assertEqual(len(B.merge([], lines, SEEN)[0]["cargas"]), 2)

    def test_delayed_plan_is_not_counted_twice(self):
        v = B.merge([], [visit(date="2026-11-27T12:00", cargas=self.load), visit(date="2026-12-08T12:00", cargas=self.load)], SEEN)
        self.assertEqual([x["fecha"] for x in v], ["2026-12-08T12:00"])

    def test_later_trip_is_another_visit(self):
        self.assertEqual(len(B.merge([], [visit(date="2026-11-01T12:00", cargas=self.load), visit(cargas=self.load)], SEEN)), 2)

    def test_next_port_in_mexico_or_unknown_is_not_called_an_export(self):
        for dest in ("VERACRUZ", "NULL", "CARTAGENA"):
            self.assertEqual(B.table([visit(dest=dest, cargas=self.load)])[0]["sentido"], "por confirmar")

    def test_old_plan_is_marked(self):
        v = [visit(date="2026-11-01T12:00", cargas=self.load)]
        self.assertEqual(B.past_plans(v, {"altamira": {"publicado": SEEN}})[0]["estado"], "sin confirmar")

    def test_implausible_containers_are_flagged(self):
        self.assertTrue(B.table([visit(cargas=B.altamira_cargo("carga", "CONTENEDORES--6662"))])[0]["nota"])


class Value(unittest.TestCase):
    def rows(self, operation, cell):
        return B.table([visit(cargas=B.altamira_cargo(operation, cell))])[0]["valor_usd"]

    def test_known_products_have_a_value(self):
        prices = B.load_prices()
        self.assertEqual(self.rows("carga", "FLUORITA--14000"), round(14000 * prices[("FLUORITA", "carga")], -3))
        self.assertGreater(self.rows("carga", "AUTOMOVILES--1000"), 10_000_000)

    def test_unknown_products_and_containers_have_none(self):
        for cell in ("CONTENEDORES--500", "CARGA PROYECTO--1200", "460--450"):
            self.assertEqual(self.rows("carga", cell), "")


class Run(unittest.TestCase):
    def test_a_port_that_fails_keeps_its_rows_and_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(B.time, "sleep"):
                problems = B.run(Path(d), get=lambda url: b"not a schedule")
            self.assertEqual(len(problems), 3)
            self.assertTrue((Path(d) / "barcos.json").exists())

    def test_a_file_cut_without_warning_is_tried_again(self):
        good = b"%PDF-1.7 ... %%EOF\n"
        answers = iter([good[:9], good])
        with mock.patch.object(B.time, "sleep"):
            self.assertEqual(B.schedule(lambda url: next(answers), "x", ".pdf"), good)
        with self.assertRaisesRegex(ValueError, "web page: Busy"):
            B.schedule(lambda url: b"<html><script>x</script><h1>Busy</h1></html>", "x", ".xlsx")
        self.assertFalse(B.whole(b"PK\x03\x04 half a file", ".xlsx"))

    def test_a_cut_download_is_tried_again(self):
        def answer(size):
            r = mock.MagicMock()
            r.__enter__.return_value = mock.Mock(read=lambda n: b"12345", headers={"Content-Length": size})
            return r
        with mock.patch.object(B.urllib.request, "urlopen", side_effect=[answer("9"), B.http.client.IncompleteRead(b"1"), answer("5")]), mock.patch.object(B.time, "sleep"):
            self.assertEqual(B.fetch("https://example.org/x"), b"12345")


if __name__ == "__main__":
    unittest.main()

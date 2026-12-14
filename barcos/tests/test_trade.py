"""Official report and PortWatch. Run with: python3 -m unittest discover barcos/tests"""
import json
import sys
import tempfile
import unittest
import urllib.parse
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import oficial as O  # noqa: E402
import portwatch as W  # noqa: E402

LINK = '<a href="https://www.gob.mx/cms/uploads/attachment/file/{}.pdf">x</a>'


def line(name, n):
    return f"{name}      " + "    ".join("-" if x == 0 else f"{x:,}" for x in n) + "    (4.0)"


def page(title="EXPORTACION", ports=None, total=None):
    ports = ports or {"MANZANILLO, COL.": [1, 2, 4000, 5000, 0, 0, 10, 20, 0, 0, 0, 0, 4011, 5022], "VERACRUZ, VER.": [7, 8] + [0] * 10 + [7, 8]}
    pacific, gulf = ports.values()
    whole = total or [a + b for a, b in zip(pacific, gulf)]
    return "\n".join([f"{title} POR TIPO DE CARGA", "enero – octubre", "Toneladas", "   2025    2026   2025   2026 %", line("PACIFICO", pacific), line("MANZANILLO, COL.", pacific),
                      "ACAPULCO, GRO.    -   -   -   -   -   -   -   -   -   -   -   -   -   -   N/C", line("GOLFO - CARIBE", gulf), line("VERACRUZ, VER.", gulf), line("   TOTAL", whole)])


class Official(unittest.TestCase):
    def test_takes_the_newest_report(self):
        links = "".join(LINK.format(x) for x in ("1037907/10_OCTUBRE_25", "1116939/10_OCT_26", "1084329/5_N_MAYO_26", "1116937/Informe_grafico_OCT"))
        self.assertTrue(O.newest(links).endswith("/10_OCT_26.pdf"))
        with self.assertRaises(ValueError):
            O.newest("<p>nothing</p>")

    def test_reads_ports_and_years(self):
        month, rows = O.read_report(["INDICE", page(), page("IMPORTACION")])
        self.assertEqual(month, "2026-10")
        r = next(r for r in rows if r["flujo"] == "exportacion" and r["puerto"] == "MANZANILLO, COL." and r["anio"] == 2026)
        self.assertEqual((r["contenedores"], r["mineral"], r["petroleo"], r["total"]), (5000, 20, 0, 5022))
        self.assertFalse([r for r in rows if "ACAPULCO" in r["puerto"]])

    def test_a_report_that_does_not_add_up_is_refused(self):
        with self.assertRaises(ValueError):
            O.read_table(page(total=[9] * 14))

    def test_percent_stuck_to_a_number(self):
        self.assertEqual(O.row("  TOTAL      34,890,243      (12.0)25,576,597")[1], [34890243, 25576597])

    def test_failure_keeps_the_last_report(self):
        with tempfile.TemporaryDirectory() as d:
            get = lambda url, limit=0: LINK.format("1/10_OCT_26").encode()
            self.assertEqual(O.run(Path(d), get, lambda p: ("2026-10", O.read_report([page(), page("IMPORTACION")])[1])), [])
            self.assertEqual(len(O.run(Path(d), lambda url, limit=0: b"blocked")), 1)
            saved = json.loads((Path(d) / "oficial.json").read_text())
            self.assertEqual((saved["hasta"], saved["informes"]["2026-10"]["exportacion"]["total"]), ("2026-10", 5030))


class PortWatch(unittest.TestCase):
    def test_reads_past_the_limit_of_one_reply(self):
        data = [{"n": i} for i in range(2500)]

        def get(url):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            a = int(q["resultOffset"])
            part = data[a:a + 1000]
            return json.dumps({"features": [{"attributes": x} for x in part], "exceededTransferLimit": a + 1000 < len(data)}).encode()
        self.assertEqual(W.rows(get, "T"), data)

    def test_error_dressed_as_a_reply(self):
        answers = iter([b'{"error":{"message":"Invalid URL"}}', b'{"features":[]}'])
        with mock.patch.object(W.time, "sleep"):
            self.assertEqual(W.ask(lambda url: next(answers), "T")["features"], [])

    def test_revised_months_replace_old_ones_and_unfinished_ones_wait(self):
        new = [{"year": 2026, "month": m, "expo": e, "impo": 0, "petro_expo": 0, "petro_impo": None} for m, e in ((10, 5), (11, 7), (12, 1))]
        with mock.patch.object(W, "totals", return_value=new):
            got = W.months(None, {"2026-09": [3, 0, 0, 0], "2026-10": [4, 0, 0, 0]}, date(2026, 12, 4))
        self.assertEqual({k: v[0] for k, v in got.items()}, {"2026-09": 3, "2026-10": 5, "2026-11": 7})

    def test_mexican_ports_are_not_destinations(self):
        def some(get, table, where, **q):
            h, t = ("from", "to") if where.startswith("from") else ("to", "from")
            return [{f"{h}_portid": "p1", "daily_capacity_at_risk": s, f"{t}_portid": p, f"{t}_portname": p, f"{t}_iso3": c, f"{t}_lat": 1.0, f"{t}_lon": 2.0}
                    for p, c, s in (("p2", "MEX", 50), ("us", "USA", 30), ("jp", "JPN", 20), ("zz", "CHN", None))]
        with mock.patch.object(W, "rows", side_effect=some):
            r = W.routes(None)
        self.assertEqual(r["exportacion"]["p1"], {"mx": 0.5, "a": [["us", 0.6], ["jp", 0.4]]})
        self.assertNotIn("p2", r["lugares"])

    def test_leap_day(self):
        self.assertEqual(W.a_year_before(date(2028, 2, 29)), date(2027, 2, 28))

    def test_failure_keeps_old_data(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "portwatch.json").write_text('{"meses":{"2026-10":[1,1,1,1]},"ventana":{},"rutas":{},"rutas_fecha":""}')
            with mock.patch.object(W.time, "sleep"):
                self.assertEqual(len(W.run(Path(d), lambda url: b"{}")), 1)
            self.assertEqual(json.loads((Path(d) / "portwatch.json").read_text())["meses"], {"2026-10": [1, 1, 1, 1]})


if __name__ == "__main__":
    unittest.main()

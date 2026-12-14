"""Run with: python3 -m unittest discover tests"""
import gzip
import io
import json
import sys
import tarfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import archive as A
import flights as F

S = F.load_settings()
T0 = 1_797_100_000
NLU, GDL, LAX, MEM, MTY = (19.744, -99.015), (20.523, -103.31), (33.9425, -118.408), (35.044, -89.976), (25.7785, -100.107)
TIJ_AREA = (33.0, -117.5)


def pt(minute, pos, alt, flight=None, new=False):
    return [minute * 60, *pos, alt, 300, 0, 3 if new else 1, 0, {"flight": flight} if flight else None]


def track(points, model="A333", reg="N338QT", hexid="a3b4f7"):
    return {"icao": hexid, "r": reg, "t": model, "timestamp": T0, "trace": points}


class Cargo(unittest.TestCase):
    def test_same_model_passenger_or_cargo(self):
        self.assertEqual(F.cargo_status("UAE9917", "B77L", S), "sí")
        self.assertIsNone(F.cargo_status("UAE255", "B77L", S))   # passenger 777-200LR
        self.assertEqual(F.cargo_status("FDX12", "B763", S), "sí")
        self.assertIsNone(F.cargo_status("DAL192", "B763", S))
        self.assertIsNone(F.cargo_status("XAMAX", "C208", S))    # registration, not a flight number
        self.assertEqual(F.cargo_status("KAL257", "B77L", S), "sí")
        self.assertEqual(F.cargo_status("CMP410", "B738", S, "HP-1522CMP"), "sí")   # Copa freighter
        self.assertIsNone(F.cargo_status("CMP410", "B738", S, "HP-1850CMP"))
        self.assertEqual(F.cargo_status("HKC12", "A332", S), "por confirmar")       # "cargo" in the name


class Output(unittest.TestCase):
    def test_unlisted_airlines_are_kept_for_review(self):
        seen = {}
        for flight, model in (("XYZ12 ", "B763"), ("XYZ12 ", "B763"), ("FDX1", "B763"), ("AMX1", "E190"), ("XAABC", "C208")):
            F.note_unlisted(seen, {"flight": flight, "t": model}, S, T0)
        self.assertEqual([(k, v["times"]) for k, v in seen.items()], [("XYZ B763", 2)])

    def test_corrected_capacity_reaches_old_rows(self):
        row = {"modelo_icao": "B77L", "matricula": "", "vuelo": "GEC8225", "carga": "sí", "m3": "1", "toneladas": ""}
        F.refresh([row], S)
        self.assertEqual((row["m3"], row["toneladas"], row["aerolinea"]), (652.7, 107, "Lufthansa Cargo"))


class Page(unittest.TestCase):
    def test_airports_have_a_place_on_the_map(self):
        row = flight(salida_utc=F.iso(time.time()), fuentes=F.LOL)
        page = F.page_data([row], [], time.time(), {})
        self.assertEqual(set(page["aeropuertos"]), {"MMGL", "KLAX"})
        self.assertAlmostEqual(page["aeropuertos"]["KLAX"]["lat"], 33.94, places=1)
        self.assertAlmostEqual(page["aeropuertos"]["KLAX"]["lon"], -118.41, places=1)


class Area(unittest.TestCase):
    def test_near_mexico(self):
        for place in (NLU, GDL, MTY, (32.54, -116.97), (27.54, -99.46), (20.98, -89.66), (28.9, -111.0)):
            self.assertTrue(F.near_mexico(*place), place)
        for place in (LAX, MEM, (33.43, -112.0), (34.06, -117.6), (36.08, -115.15)):
            self.assertFalse(F.near_mexico(*place), place)


class Departures(unittest.TestCase):
    def test_confirmed_landing(self):
        rows = F.departures(track([pt(0, GDL, 6650, "TNO7084", True), pt(60, (28, -110), 40000), pt(200, LAX, "ground")]), S)
        self.assertEqual([(r["origen"], r["destino"], r["destino_estado"], r["m3"]) for r in rows], [("MMGL", "KLAX", "confirmado", 526)])

    def test_big_jet_on_approach_is_not_landing_at_the_small_airport(self):
        over_hawthorne = (33.925, -118.335)
        self.assertEqual(F.low_airport([0, *over_hawthorne, 600], "B744"), "KLAX")
        self.assertEqual(F.low_airport([0, *over_hawthorne, 600], "C208"), "KHHR")

    def test_us_flight_in_tijuana_circle(self):
        self.assertEqual(F.departures(track([pt(0, LAX, "ground", "FDX1", True), pt(5, TIJ_AREA, 12000), pt(200, MEM, "ground")], "B763"), S), [])

    def test_domestic(self):
        self.assertEqual(F.departures(track([pt(0, NLU, 8500, "ESF1", True), pt(60, MTY, "ground")], "B734"), S), [])

    def test_domestic_landing_known_from_next_takeoff(self):
        pts = [pt(0, NLU, 10700, "WIN961", True), pt(40, (20.2, -102.3), 18000), pt(170, GDL, 7150, "WIN961", True), pt(230, (22, -105), 40000)]
        rows = F.departures(track(pts, "A332"), S, lambda c: "")
        self.assertEqual([(r["origen"], r["destino"], r["destino_estado"]) for r in rows], [("MMGL", "", "por ver")])

    def test_just_took_off_is_not_a_landing(self):
        pts = [pt(0, GDL, 6650, "TNO7084", True), pt(1, (20.55, -103.37), 7200)]
        r, = F.departures(track(pts), S)
        self.assertEqual((r["origen"], r["destino"], r["destino_estado"]), ("MMGL", "", "por ver"))

    def test_maybe_domestic_until_it_leaves_or_lands(self):
        start = [pt(0, NLU, 8000, "VTM1", True), pt(30, (23, -100), 33000)]
        rows = F.departures(track(start, "B733"), S)
        self.assertEqual(rows[0]["destino_estado"], "por ver")
        self.assertEqual(F.drop_domestic(rows, track(start + [pt(80, MTY, "ground")], "B733")), [])
        gone = F.departures(track(start + [pt(80, (29.5, -97), 33000)], "B733"), S)
        self.assertEqual([r["destino_estado"] for r in F.merge(rows, gone)], ["desconocido"])
        for lat, lon, inside in ((19.8, -94, True), (25.8, -100.1, True), (32.5, -116.5, True), (29.5, -97, False), (24, -90, False), (33.9, -118, False)):
            self.assertEqual(F.in_mexico(lat, lon), inside, (lat, lon))

    def test_same_flight_number_continues(self):
        pts = [pt(0, NLU, 8000, "CKS5", True), pt(200, MEM, "ground"), pt(290, MEM, "ground", "CKS5", True), pt(300, MEM, 4000), pt(500, LAX, "ground")]
        r, = F.departures(track(pts, "B744"), S)
        self.assertEqual((r["siguiente"], r["destino"]), ("KMEM", "KLAX"))

    def test_route_is_only_a_fallback(self):
        pts = [pt(0, NLU, 8000, "CLX7", True), pt(30, (22, -97), 33000)]
        r, = F.departures(track(pts, "B748"), S, lambda c: "MMSM-KIAH-ELLX")
        self.assertEqual((r["siguiente"], r["destino"], r["destino_estado"]), ("KIAH", "ELLX", "ruta"))
        r, = F.departures(track(pts, "B748"), S, lambda c: "ELLX-KIAH")  # wrong route: never guess
        self.assertEqual((r["destino"], r["destino_estado"]), ("", "por ver"))

    def test_repeated_sighting_and_late_landing(self):
        start = [pt(0, NLU, 8000, "CLX7", True), pt(30, (22, -97), 33000)]
        rows = F.merge([], F.departures(track(start, "B748"), S))
        rows = F.merge(rows, F.departures(track(start, "B748"), S))
        self.assertEqual(len(rows), 1)
        late = [pt(300, (40, -60), 35000, "CLX7"), pt(700, (49.63, 6.21), "ground")]
        F.close_open(rows, track(late, "B748"))
        self.assertEqual((len(rows), rows[0]["destino"], rows[0]["destino_estado"]), (1, "ELLX", "confirmado"))


def flight(**more):
    return {**dict.fromkeys(F.FIELDS, ""), "salida_utc": F.iso(T0), "hex": "a3b4f7", "vuelo": "TNO7084", "carga": "sí", "origen": "MMGL",
            "origen_estado": "confirmado", "siguiente": "KLAX", "destino": "KLAX", "destino_estado": "confirmado",
            "llegada_utc": F.iso(T0 + 12000), **more}


def seen(minute, pos, alt, name="TNO7084", source=F.FI):
    return [T0 + minute * 60, source, name, *pos, alt]


class TwoSources(unittest.TestCase):
    def status(self, row, *sightings, now=T0 + 2 * F.DAY):
        F.assess([row], {"a3b4f7": list(sightings)}, now)
        return row["revision"]

    def test_verified_needs_both(self):
        self.assertEqual(self.status(flight()), "una fuente")
        self.assertEqual(self.status(flight(), seen(60, (28, -110), 40000)), "verificado")
        self.assertEqual(self.status(flight(), seen(60, (28, -110), 40000, name="TNO9")), "una fuente")      # another flight
        self.assertEqual(self.status(flight(carga="por confirmar"), seen(60, (28, -110), 40000)), "por revisar")

    def test_kept_after_sightings_are_deleted(self):
        r = flight()
        self.status(r, seen(60, (28, -110), 40000))
        self.assertEqual(self.status(r), "verificado")

    def test_landing_seen_only_by_the_second_source(self):
        r = flight(siguiente="", destino="", destino_estado="desconocido", llegada_utc="")
        self.assertEqual(self.status(r, seen(60, (28, -110), 40000), seen(210, LAX, "ground", name="")), "verificado")
        self.assertEqual(r["destino"], "KLAX")

    def test_stop_on_the_way_is_not_the_end(self):
        r = flight(siguiente="KLAX", destino="ZSPD", destino_estado="ruta", llegada_utc="")
        self.status(r, seen(60, (28, -110), 40000), seen(210, LAX, "ground"))
        self.assertEqual((r["destino"], r["sigue_a"], r["revision"]), ("KLAX", "ZSPD", "verificado"))
        r, = F.departures(track([pt(0, NLU, 8000, "CAO3054", True), pt(200, LAX, "ground")], "B77L"), S, lambda c: "MMSM-KLAX-ZSPD")
        self.assertEqual((r["destino"], r["sigue_a"]), ("KLAX", "ZSPD"))

    def test_sources_that_disagree(self):
        self.assertEqual(self.status(flight(), seen(60, (28, -110), 40000), seen(190, MEM, "ground")), "por revisar")

    def test_old_flight_without_landing(self):
        r = flight(destino="", destino_estado="desconocido", llegada_utc="")
        self.assertEqual(self.status(r, now=T0 + F.HOUR), "en curso")
        self.assertEqual(self.status(r), "por revisar")

    def test_departure_only_the_second_source_saw(self):
        s = {"a3b4f7": [seen(0, GDL, 6500), seen(20, (22, -105), 30000), seen(100, (32, -118.5), 38000)]}
        r, = F.second_source_takeoffs(s, {"a3b4f7": {"model": "A333", "reg": "N338QT"}}, [], S)
        self.assertEqual((r["origen"], r["fuentes"], r["m3"]), ("MMGL", F.FI, 526))
        self.assertEqual(F.second_source_takeoffs(s, {}, [flight()], S), [])
        over = {"a3b4f7": [seen(0, (20, -100), 36000), seen(100, (32, -118.5), 38000)]}
        self.assertEqual(F.second_source_takeoffs(over, {}, [], S), [])     # flew over


class UnseenTakeoff(unittest.TestCase):
    def rows(self, alt, route=""):
        pts = [pt(0, (21.2, -89.5), alt, "AJT815", True), pt(100, (25.79, -80.29), "ground")]
        return F.unseen_takeoffs(track(pts, "B763"), S, T0 - F.HOUR, lambda c: route)

    def test_kinds(self):
        self.assertEqual([r["origen_estado"] for r in self.rows(9000)], ["cerca"])
        r, = self.rows(34000)
        self.assertEqual((r["origen_estado"], F.counted(r)), ("posible", False))
        r, = self.rows(34000, "MMMD-KMIA")
        self.assertEqual((r["origen"], r["origen_estado"], r["destino"], F.counted(r)), ("MMMD", "ruta", "KMIA", True))
        self.assertEqual(self.rows(34000, "SKBO-KMIA"), [])     # known route that only flies over

    def test_track_window_moves_without_duplicates(self):
        a = self.rows(34000)
        b = [{**a[0], "salida_utc": F.iso(T0 + 3000)}]
        self.assertEqual(len(F.merge(a, b)), 1)
        real = flight(hex="a3b4f7", vuelo="AJT815", salida_utc=F.iso(T0 - 900), origen="MMMD", destino="KMIA")
        r, = F.merge(a, [real])
        self.assertEqual((r["origen"], r["origen_estado"]), ("MMMD", "confirmado"))
        r, = F.merge([real], b)
        self.assertEqual((r["origen"], r["origen_estado"], r["salida_utc"]), ("MMMD", "confirmado", F.iso(T0 - 900)))

    def test_next_stop_of_the_same_trip(self):
        r = flight(vuelo="CAO3054", siguiente="KLAX", destino="KLAX")
        onward = [pt(290, LAX, "ground", "CAO3054", True), pt(300, LAX, 4000), pt(1000, (31.143, 121.805), "ground")]
        F.close_open([r], track(onward, "B77L"))
        self.assertEqual((r["siguiente"], r["destino"]), ("KLAX", "ZSPD"))

    def test_cut_connection_is_tried_once_more_and_counted(self):
        class Web:
            def get(self, *a, **k):
                raise OSError("cut")
        c = F.Client(F.FI, [], 9, web=Web())
        with self.assertRaises(OSError):
            c.get("/x")
        self.assertEqual(len(c.used), 2)


class Live(unittest.TestCase):
    def test_live_list(self):
        now = T0 + 3600
        pos = lambda p, alt, name: [now - 60, F.FI, name, p[0], p[1], alt]
        planes = {"a3b4f7": {"pos": pos((29, -108), 30000, "TNO7084"), "model": "B763", "reg": "XA-1"},            # left, still over Mexico
                  "a00001": {"pos": pos(GDL, "ground", "FDX9"), "model": "B763", "ruta": ["FDX9", "MMGL-KMEM"]},   # parked
                  "a00002": {"pos": pos((36, -97), 30000, "FDX8"), "model": "B763"},                               # abroad, not our flight
                  "a00003": {"pos": [now - 3000, F.FI, "FDX7", *GDL, 9000], "model": "B763"}}                      # heard too long ago
        rows = [flight(salida_utc=F.iso(T0), destino_estado="ruta", llegada_utc="")]
        got = {a["hex"]: a for a in F.live_data(planes, rows, S, now)["aviones"]}
        self.assertEqual({h: a["estado"] for h, a in got.items()}, {"a3b4f7": "salio", "a00001": "tierra"})
        self.assertEqual((got["a00001"]["aeropuerto"], got["a00001"]["ruta"]), ("MMGL", ["MMGL", "KMEM"]))

    def test_opensky_alone_finds_a_departure(self):
        state = lambda lat, lon, meters, ground: ["a3b4f7", "TNO7084 ", "Mexico", 0, T0 - 5, lon, lat, meters, ground, 200, 10, 0, None, None, None, False, 0]
        planes, sightings = {}, {}
        for minute, v in ((0, state(*GDL, None, True)), (15, state(22, -104, 9000, False)), (120, state(33, -115, 10000, False))):
            now = T0 + minute * 60
            v[3] = now - 5
            F.note_sightings(F.sky_planes({"states": [v]}, {"a3b4f7": ("B763", "XA-1")}, now), F.SKY, sightings, planes, {}, S, now)
        rows = F.second_source_takeoffs(sightings, planes, [], S)
        self.assertEqual([(r["origen"], r["origen_estado"], r["fuentes"], r["modelo_icao"]) for r in rows], [("MMGL", F.SKY, F.SKY, "B763")])
        F.assess(rows, sightings, T0 + 3 * 3600)
        self.assertEqual((rows[0]["fuentes"], rows[0]["revision"]), (F.SKY, "en curso"))

    def test_only_useful_sightings_are_kept(self):
        base = [T0, F.FI, "FDX9", 20.5, -103.3, "ground"]
        self.assertTrue(F.repeated([base], [T0 + 300, *base[1:]]))
        self.assertFalse(F.repeated([base], [T0 + 300, *base[1:5], 2000]))      # took off
        self.assertFalse(F.repeated([base], [T0 + 900, *base[1:]]))
        self.assertFalse(F.repeated([base], [T0 + 300, F.FI, "FDX10", 20.5, -103.3, "ground"]))


class FullDay(unittest.TestCase):
    """archive.py: the whole day of all aircraft, compared with the live list."""

    def tar(self, *tracks, junk=b""):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as t:
            for d in tracks:
                body = gzip.compress(json.dumps(d).encode())
                info = tarfile.TarInfo(f"./traces/{d['icao'][-2:]}/trace_full_{d['icao']}.json")
                info.size = len(body)
                t.addfile(info, io.BytesIO(body))
            if junk:
                info = tarfile.TarInfo("./traces/00/trace_full_000000.json")
                info.size = len(junk)
                t.addfile(info, io.BytesIO(junk))
        return io.BytesIO(out.getvalue())

    def test_scan_keeps_cargo_planes_that_touched_mexico(self):
        left = track([pt(0, GDL, "ground", "TNO7084", True), pt(5, GDL, 9000), pt(200, LAX, "ground")])
        passenger = track([pt(0, GDL, "ground", "VOI7084", True), pt(5, GDL, 9000), pt(200, LAX, "ground")], "A321", hexid="a00001")
        elsewhere = track([pt(0, MEM, "ground", "FDX1", True), pt(5, MEM, 9000), pt(200, LAX, "ground")], "B763", hexid="a00002")
        found, info = A.scan(self.tar(left, passenger, elsewhere), S, set())
        self.assertEqual(([t["icao"] for t in found], info["planes"]), (["a3b4f7"], 3))
        self.assertEqual(len(F.departures(found[0], S)), 1)
        found, _ = A.scan(self.tar(left, elsewhere), S, {"a00002"})      # a plane whose landing is still missing
        self.assertEqual(len(found), 2)

    def test_passenger_flights_by_route(self):
        day = T0 - 3600
        seen_both = track([pt(0, GDL, "ground", "AAL10", True), pt(5, GDL, 9000), pt(200, LAX, "ground")], "B789", hexid="a00001")
        domestic = track([pt(0, GDL, "ground", "VOI7", True), pt(5, GDL, 9000), pt(80, MTY, "ground")], "A20N", hexid="a00002")
        lost = track([pt(0, GDL, "ground", "VOI9", True), pt(5, GDL, 9000), pt(30, (23, -103), 33000)], "A20N", hexid="a00003")
        private = track([pt(0, GDL, "ground", "N12AB", True), pt(5, GDL, 9000), pt(200, LAX, "ground")], "GLF5", hexid="a00004")
        found, info = A.scan(self.tar(seen_both, domestic, lost, private), S, set(), day)
        self.assertEqual(found, [])
        got = A.resolve(info["rest"], A.belly_models(), {"VOI9": "MMGL-KLAX"}.get)
        self.assertEqual(got["rutas"], [["MMGL", "KLAX", "A20N", 1], ["MMGL", "KLAX", "B789", 1]])
        self.assertEqual((got["info"], got["otros"]), ({"visto": 1, "ruta": 1}, {"sin aerolínea GLF5": 1}))
        got = A.resolve(info["rest"], A.belly_models(), lambda c: "")
        self.assertEqual(got["info"], {"visto": 1, "dudosos": 1})   # it may have been a domestic flight

    def test_damaged_archive_is_refused(self):
        with self.assertRaises(SystemExit):
            A.scan(self.tar(junk=b"\x1f\x8bnot really gzip"), S, set())

    def test_huge_member_is_not_unpacked(self):
        with self.assertRaises(ValueError):
            A.unpack(gzip.compress(b"0" * 5_000_000), limit=1_000_000)

    def test_compare_with_the_live_list(self):
        day = F.iso(T0)[:10]
        start = F.stamp(day + "T00:00:00Z")
        m = (T0 - start) / 60
        tracks = [track([pt(0, GDL, "ground", "TNO7084", True), pt(5, GDL, 9000), pt(200, LAX, "ground")]),
                  track([pt(10, NLU, "ground", "FDX9", True), pt(15, NLU, 12000), pt(200, MEM, "ground")], "B763", "N1", "a00003")]
        tracks = [{"icao": t["icao"], "r": t["r"], "t": t["t"], "legs": F.split_legs(t)} for t in tracks]
        live = [flight(destino="", destino_estado="por ver", llegada_utc="")]
        state = {}
        rows = A.compare(live, state, tracks, day, S, lambda c: "")
        self.assertEqual(F.full_day(rows, day), {"salidas": 2, "ya_estaban": 1})
        self.assertEqual([r["destino"] for r in rows], ["KLAX", "KMEM"])
        self.assertGreater(m, 0)

    def test_stop_in_mexico_is_not_a_second_flight(self):
        stop = flight(vuelo="CLX6697", siguiente="MMGL", destino="ELLX", destino_estado="ruta", llegada_utc="")
        onward = flight(vuelo="CLX6697", origen="MMMY", salida_utc=F.iso(F.stamp(stop["salida_utc"]) + 3.6 * F.HOUR), destino="ELLX")
        self.assertEqual(F.drop_stops([stop, onward]), [onward])
        self.assertFalse(F.counted(F.drop_stops([stop])[0]))

    def test_domestic_landing_after_midnight(self):
        row = flight(destino="", siguiente="", destino_estado="por ver", llegada_utc="")
        self.assertEqual(F.drop_domestic([row], track([pt(30, (23, -101), 30000, "TNO7084", True), pt(80, MTY, "ground")])), [])


class Replies(unittest.TestCase):
    def test_compressed_or_not(self):
        for body in (b'{"ac": []}', gzip.compress(b'{"ac": []}')):
            self.assertEqual(F.Reply(200, {}, body).json(), {"ac": []})


class Quota(unittest.TestCase):
    def client(self, reply, used=(), limit=5):
        class Web:
            calls = 0

            def get(self, *a, **k):
                Web.calls += 1
                return reply
        return F.Client(F.LOL, list(used), limit, web=Web()), Web

    def test_429_stops_and_waits(self):
        c, session = self.client(F.Reply(429, {"Retry-After": "120"}))
        for _ in range(2):
            with self.assertRaises(F.QuotaReached):
                c.get("/x")
        self.assertEqual(session.calls, 1)
        self.assertGreater(c.blocked_until, time.time() + 100)

    def test_own_limit(self):
        c, session = self.client(F.Reply(200, {}), [time.time()] * 5)
        with self.assertRaises(F.QuotaReached):
            c.get("/x")
        self.assertEqual(session.calls, 0)


if __name__ == "__main__":
    unittest.main()

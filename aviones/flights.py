"""Cargo planes leaving Mexico for another country. One pass per run; ops/vivo.sh runs it every 5 minutes.

1. Ask three live sources, adsb.lol, adsb.fi and OpenSky, which aircraft are over Mexico (circles in config/flights.toml).
2. Keep the cargo ones, using the airline code in the callsign.
3. Read each cargo plane's adsb.lol track for the last day. It shows where the plane took off and landed, so a late or
   skipped run loses little.
4. Compare the sources and give every flight a status (assess).
5. Write departures.csv (one row per flight), aviones.json and vivo.json (for the page; vivo.json has the planes heard right now)
   and state.json in the data folder.

Capacity is the model's maximum (config/freighters.toml), not what is on board.
Data: adsb.lol (ODbL) and adsb.fi and OpenSky (personal, non-commercial use). Airports: OurAirports (public domain).
Uses only Python's standard library (3.11 or newer). Run: python3 flights.py DATA_FOLDER
"""

from __future__ import annotations

import csv
import gzip
import http.client
import json
import math
import os
import re
import sys
import time
import tomllib
import urllib.error
import urllib.request
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOL, FI, SKY = "adsb.lol", "adsb.fi", "OpenSky"
LIVE = (FI, SKY)  # sources that only give live positions; adsb.lol also gives tracks
APIS = {LOL: "https://api.adsb.lol", FI: "https://opendata.adsb.fi/api", SKY: "https://opensky-network.org/api"}
ROUTES = "https://vrs-standing-data.adsb.lol/routes"
HOUR, DAY = 3600, 86400
TRIP = 20 * HOUR  # longest time between a takeoff in Mexico and the last landing of that flight
FIELDS = ["salida_utc", "hex", "matricula", "vuelo", "aerolinea", "carga", "modelo_icao", "modelo",
          "m3", "toneladas", "origen", "origen_estado", "siguiente", "destino", "destino_estado",
          "llegada_utc", "visto_utc", "fuentes", "revision", "motivo", "sigue_a", "hallado"]


class QuotaReached(Exception):
    """No more requests in this pass: our daily budget or one of the server's limits is used up."""


# ---------- configuration ----------

def load_settings(folder: Path = ROOT / "config") -> dict:
    s = tomllib.loads((folder / "flights.toml").read_text(encoding="utf-8"))
    s["models"] = tomllib.loads((folder / "freighters.toml").read_text(encoding="utf-8"))["models"]
    return s


@lru_cache(maxsize=1)
def airports() -> dict[str, dict]:
    with (ROOT / "config" / "airports.csv").open(encoding="utf-8", newline="") as f:
        return {r["icao"]: {**r, "lat": float(r["lat"]), "lon": float(r["lon"]), "elev": int(r["elev_ft"])}
                for r in csv.DictReader(f)}


def km(lat1, lon1, lat2, lon2) -> float:
    a, b = math.radians(lat1), math.radians(lat2)
    h = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1, h)))


# The northern border, west to east (lon, lat), roughly.
BORDER = [(-117.1, 32.5), (-114.8, 32.6), (-111.1, 31.3), (-108.2, 31.5), (-106.5, 31.8), (-104.5, 29.6),
          (-103.1, 29.0), (-102.3, 29.9), (-101.4, 29.8), (-100.3, 28.3), (-99.5, 27.5), (-99.0, 26.4), (-97.1, 25.9)]


def near_mexico(lat: float, lon: float) -> bool:
    """In Mexico or just past the border. Leaves out US flights around Los Angeles, which would use up
    the daily requests. The margin is wider in Texas, where flights from Monterrey cross within minutes."""
    if lon <= BORDER[0][0]:
        return lat < 33
    for (x1, y1), (x2, y2) in zip(BORDER, BORDER[1:]):
        if x1 <= lon <= x2:
            return lat < y1 + (y2 - y1) * (lon - x1) / (x2 - x1) + (2.5 if lon > -107 else 0.6)
    return lat < 28.4


# Mexico, roughly. The Bay of Campeche and the mouth of the Gulf of California are inside on purpose,
# because flights within Mexico cross them.
MEXICO = BORDER + [(-97.0, 22.5), (-90.4, 21.7), (-86.5, 21.8), (-86.6, 20.2), (-87.6, 18.1), (-89.1, 17.8), (-91.0, 17.8),
                   (-91.4, 16.1), (-92.2, 14.4), (-96.5, 15.5), (-101.5, 17.0), (-105.6, 19.0), (-110.1, 22.6),
                   (-112.5, 24.5), (-115.4, 27.8), (-116.5, 30.4)]


def in_mexico(lat: float, lon: float) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(MEXICO, MEXICO[1:] + MEXICO[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (x2 - x1) * (lat - y1) / (y2 - y1):
            inside = not inside
    return inside


def low_airport(point, model: str = "", max_km: float = 35, max_ft: float = 6000) -> str | None:
    """The airport this track point is using, if it is on the ground or low enough.

    The nearest one, but a big jet in the air prefers a large airport up to 15 km farther: on approach to
    Los Angeles it passes closer to Hawthorne, where it could not land.
    """
    bonus = 15 if point[3] != "ground" and re.match(r"A3|B7|MD|DC", model) else 0
    lat, lon, alt = point[1], point[2], point[3]
    if alt is None:
        return None
    best = None
    for code, a in airports().items():
        if abs(a["lat"] - lat) > 0.5:
            continue
        d = km(lat, lon, a["lat"], a["lon"])
        score = d - (bonus if a["grande"] == "1" else 0)
        if d <= (10 if alt == "ground" else max_km) and (best is None or score < best[0]):
            best = (score, code, a["elev"])
    if best and (alt == "ground" or alt - best[2] <= max_ft):
        return best[1]
    return None


# ---------- is it a cargo plane? ----------

def cargo_status(callsign: str, model: str, s: dict, reg: str = "") -> str | None:
    """'sí', 'por confirmar', or None when it is not a cargo flight."""
    m = re.fullmatch(r"([A-Z]{3})(\d[0-9A-Z]*)", callsign or "")
    if not m:
        return None
    code, number = m.groups()
    if code in s["cargo_airlines"]:
        return "sí"
    if code in s["unsure_airlines"] or code in s["cargo_by_name"]:
        return "por confirmar"
    rule = s["mixed_airlines"].get(code)
    if not rule or model not in rule["models"]:
        return None
    if rule.get("regs"):
        return "sí" if reg.replace("-", "") in rule["regs"] else None
    if rule.get("flights"):
        return "sí" if re.fullmatch(rule["flights"], number) else None
    return "por confirmar" if rule.get("unsure") else "sí"


def airline_name(callsign: str, s: dict) -> str:
    code = callsign[:3]
    return s["cargo_airlines"].get(code) or s["unsure_airlines"].get(code) or \
        s["cargo_by_name"].get(code) or s["mixed_airlines"].get(code, {}).get("name", code)


# ---------- tracks ----------

def split_legs(track: dict) -> list[dict]:
    """Flights in a readsb track. Bit 2 of a point's flags marks the start of a new flight."""
    if "legs" in track:  # already split (archive.py)
        return track["legs"]
    t0, legs, points, model = track["timestamp"], [], [], track.get("t") or ""
    for p in track["trace"]:
        if points and (p[6] or 0) & 2:
            legs.append(points)
            points = []
        points.append([t0 + p[0], p[1], p[2], p[3], (p[8] or {}).get("flight", "").strip() if len(p) > 8 else ""])
    if points:
        legs.append(points)
    out = []
    for pts in legs:
        air = [i for i, p in enumerate(pts) if p[3] != "ground"]
        if not air:
            continue
        names = [p[4] for p in pts if p[4]]
        # takeoff = last ground point before flying, or the first point if it was first heard in the air
        first = pts[max(0, air[0] - 1)]
        # It landed if it ends on the ground, or low after coming down (low while still climbing = just took off).
        top = max(pts[i][3] for i in air if pts[i][3] is not None) if any(pts[i][3] is not None for i in air) else 0
        end = pts[-1]
        landed = end[3] == "ground" or (end[3] is not None and end[3] < top - 1500)
        out.append({"start": first[0], "end": pts[-1][0], "origin": low_airport(first, model), "dest": low_airport(end, model) if landed else None,
                    "callsign": names[-1] if names else "", "first": first, "last": pts[-1]})
    for a, b in zip(out, out[1:]):
        # It took off from b's origin, so that is where the flight before it landed, unless a whole
        # flight in between was not heard (checked by distance).
        if not a["dest"] and b["origin"]:
            o = airports()[b["origin"]]
            if km(a["last"][1], a["last"][2], o["lat"], o["lon"]) < 400:
                a["dest"] = b["origin"]
    return out


def country(code: str | None) -> str | None:
    return airports()[code]["pais"] if code in airports() else None


def route_after(codes: str, origin: str) -> list[str]:
    """Airports after `origin` in a route such as 'LTFM-EBLG-MMSM'. Empty if origin is not on it."""
    stops = [c for c in codes.split("-") if c]
    return stops[stops.index(origin) + 1:] if origin in stops else []


def new_row(s: dict, hexid: str, reg: str, model: str, callsign: str, start: float, seen: float, **more) -> dict:
    info = s["models"].get(model, {})
    return {**dict.fromkeys(FIELDS, ""), "salida_utc": iso(start), "hex": hexid, "matricula": reg, "vuelo": callsign,
            "aerolinea": airline_name(callsign, s), "carga": cargo_status(callsign, model, s, reg) or "por confirmar",
            "modelo_icao": model, "modelo": info.get("name", model), "m3": info.get("m3") or "",
            "toneladas": info.get("tonnes") or "", "visto_utc": iso(seen), **more}


def departures(track: dict, s: dict, route=lambda callsign: "") -> list[dict]:
    """One row for each cargo flight in the track that left Mexico for another country."""
    legs, rows = split_legs(track), []
    model, reg = track.get("t") or "", track.get("r") or ""
    for i, leg in enumerate(legs):
        cargo = cargo_status(leg["callsign"], model, s, reg)
        if not cargo or country(leg["origin"]) != "MX" or country(leg["dest"]) == "MX":
            continue
        stops, arrival, onward = [], "", ""
        if leg["dest"]:
            stops, arrival = [leg["dest"]], iso(leg["end"])
            for prev, nxt in zip(legs[i:], legs[i + 1:]):  # same flight number = same trip, after a stop
                if nxt["callsign"] != leg["callsign"] or nxt["origin"] != prev["dest"] or nxt["start"] - prev["end"] > 6 * 3600:
                    break
                if not nxt["dest"]:
                    break
                stops.append(nxt["dest"])
                arrival = iso(nxt["end"])
            state = "confirmado"
            usual = route_after(route(leg["callsign"]), leg["origin"])
            if stops[-1] in usual[:-1]:
                onward = usual[-1]  # it landed at a usual stop on the way: say where this flight normally ends
        else:
            stops = route_after(route(leg["callsign"]), leg["origin"])
            # "por ver" = still over Mexico and no known route: it may be a domestic flight. Not counted yet.
            state = "ruta" if stops else "por ver" if in_mexico(*leg["last"][1:3]) else "desconocido"
            if stops and all(country(c) == "MX" for c in stops):
                continue  # a domestic flight
        rows.append(new_row(s, track["icao"], reg, model, leg["callsign"], leg["start"], leg["end"],
                            origen=leg["origin"], origen_estado="confirmado", siguiente=stops[0] if stops else "",
                            destino=stops[-1] if stops else "", destino_estado=state, llegada_utc=arrival, sigue_a=onward))
    return rows


def unseen_takeoffs(track: dict, s: dict, oldest: float, route=lambda callsign: "") -> list[dict]:
    """Cargo flights first heard in the air over Mexico that then left it. The takeoff was not heard, so:
    usual route from a Mexican airport -> that airport ("ruta"); low and climbing -> it did take off here ("cerca");
    otherwise it may have flown over Mexico from another country ("posible", not counted).
    Tracks are cut at one day: a first leg that starts before `oldest` took off before the cut, so it says nothing."""
    rows, model, reg = [], track.get("t") or "", track.get("r") or ""
    for i, leg in enumerate(split_legs(track)):
        first, last = leg["first"], leg["last"]
        if leg["origin"] or first[3] == "ground" or not in_mexico(first[1], first[2]) or not cargo_status(leg["callsign"], model, s, reg):
            continue
        if country(leg["dest"]) == "MX" or (not leg["dest"] and in_mexico(last[1], last[2])):
            continue
        if i == 0 and leg["start"] < oldest:
            continue
        stops = [c for c in route(leg["callsign"]).split("-") if c]
        home = [k for k, c in enumerate(stops[:-1]) if country(c) == "MX" and country(stops[k + 1]) != "MX"]
        if stops and not home:
            continue  # a known route that does not leave from Mexico: it flew over
        low = first[3] is not None and first[3] < 15000
        dest, after = leg["dest"] or "", stops[home[0] + 1:] if home else []
        rows.append(new_row(s, track["icao"], reg, model, leg["callsign"], leg["start"], leg["end"],
                            origen=stops[home[0]] if home else "", origen_estado="ruta" if home else "cerca" if low else "posible",
                            siguiente=dest or (after[0] if after else ""), destino=dest or (after[-1] if after else ""),
                            destino_estado="confirmado" if dest else "ruta" if after else "desconocido",
                            llegada_utc=iso(leg["end"]) if dest else ""))
    return rows


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def merge(old: list[dict], new: list[dict]) -> list[dict]:
    """Add rows, or update the same departure without losing facts. Same departure = same aircraft within 45 minutes,
    or, when one of the two takeoffs was not heard, same aircraft and flight number within one trip."""
    rank = {"por ver": 0, "desconocido": 1, "ruta": 2, "confirmado": 3}
    firm = lambda r: r["origen_estado"] == "confirmado"
    rows = [dict(r) for r in old]
    for n in new:
        def same(r):
            gap = abs(stamp(r["salida_utc"]) - stamp(n["salida_utc"]))
            return r["hex"] == n["hex"] and (gap < 2700 or (not (firm(r) and firm(n)) and r["vuelo"] == n["vuelo"] and gap < TRIP))
        r = next((r for r in rows if same(r)), None)
        if r is None:
            rows.append(n)
            continue
        keep = {k: r[k] for k in ("fuentes", "revision", "motivo") if r.get(k)}
        takeoff = ("salida_utc", "origen", "origen_estado")
        if firm(r) and not firm(n):
            keep.update({k: r[k] for k in takeoff})
        elif firm(r) == firm(n):
            keep["salida_utc"] = min(r["salida_utc"], n["salida_utc"])
        else:
            r.update({k: n[k] for k in takeoff})
        if rank[n["destino_estado"]] >= rank[r["destino_estado"]]:
            # The track is cut at one day, so a later landing of the same trip must not be lost
            if r["destino_estado"] == n["destino_estado"] == "confirmado" and (r["llegada_utc"] or "") > (n["llegada_utc"] or ""):
                continue
            r.update({**n, **keep})
    return sorted(rows, key=lambda r: r["salida_utc"])


def drop_domestic(rows: list[dict], track: dict) -> list[dict]:
    """Remove departures that turned out to land in Mexico."""
    home = [leg for leg in split_legs(track) if country(leg["dest"]) == "MX" and country(leg["origin"]) in (None, "MX")]

    def landed_here(r):
        t = stamp(r["salida_utc"])
        return any(abs(t - leg["start"]) < 2700 if leg["origin"] else  # or the takeoff is already off the track
                   leg["callsign"] == r["vuelo"] and r["destino_estado"] == "por ver" and 0 < leg["end"] - t < 8 * HOUR for leg in home)
    return [r for r in rows if r["hex"] != track["icao"] or r["destino_estado"] == "confirmado" or not landed_here(r)]


def drop_stops(rows: list[dict]) -> list[dict]:
    """A plane that leaves again from Mexico with the same flight number, and was not seen landing abroad, only made a stop in Mexico."""
    def stop(r):
        t = stamp(r["salida_utc"])
        return r["destino_estado"] != "confirmado" and any(
            n["hex"] == r["hex"] and n["vuelo"] == r["vuelo"] and country(n["origen"]) == "MX" and n["origen"] != r["origen"]
            and 2700 < stamp(n["salida_utc"]) - t < 12 * HOUR for n in rows)
    rows = [r for r in rows if not stop(r)]
    for r in rows:  # the usual route stops in Mexico first: it has not left yet
        if r["destino_estado"] == "ruta" and country(r["siguiente"]) == "MX":
            r.update(destino="", destino_estado="por ver")
    return rows


def close_open(rows: list[dict], track: dict) -> None:
    """Landings found later: long flights whose takeoff is already off the track, and later stops of the same trip."""
    for r in rows:
        if r["hex"] != track["icao"]:
            continue
        for leg in split_legs(track):
            t = leg["end"] - stamp(r["salida_utc"])
            if leg["callsign"] != r["vuelo"] or country(leg["dest"]) in (None, "MX") or not 0 < t < TRIP * 1.5:
                continue
            if r["destino_estado"] != "confirmado":
                if not leg["origin"] and t < TRIP:
                    r.update(siguiente=leg["dest"], destino=leg["dest"], destino_estado="confirmado",
                             llegada_utc=iso(leg["end"]), visto_utc=iso(leg["end"]))
            elif leg["origin"] == r["destino"] != leg["dest"] and -1800 < leg["start"] - stamp(r["llegada_utc"]) < 6 * HOUR:
                r.update(destino=leg["dest"], llegada_utc=iso(leg["end"]), visto_utc=iso(leg["end"]),
                         sigue_a="" if leg["dest"] == r["sigue_a"] else r["sigue_a"])


# ---------- two sources ----------
# A sighting is [time, source, callsign, lat, lon, altitude]; altitude is feet, "ground" or None.

def trip_sightings(r: dict, sightings: dict) -> list:
    """What the live sources heard of this flight."""
    start = stamp(r["salida_utc"]) - 600
    end = stamp(r["llegada_utc"]) + HOUR if r["llegada_utc"] else start + TRIP
    return [v for v in sightings.get(r["hex"], []) if v[1] in LIVE and start <= v[0] <= end]


def landings(seen: list, callsign: str) -> list[tuple]:
    """Foreign airports where it was seen on the ground during this trip: [(airport, time)]."""
    out = []
    for t, _, name, lat, lon, alt in seen:
        if name and name != callsign:
            break
        if alt != "ground" or (not name and out):
            continue
        code = low_airport([t, lat, lon, "ground"])
        if code and country(code) != "MX" and (not out or out[-1][0] != code):
            out.append((code, t))
    return out


def second_source_takeoffs(sightings: dict, planes: dict, rows: list[dict], s: dict) -> list[dict]:
    """Departures that only a live source saw: low at a Mexican airport, then outside Mexico with the same flight number."""
    out = []
    for h, seen in sightings.items():
        live = [v for v in seen if v[1] in LIVE and v[2]]
        for a, b in zip(live, live[1:]):
            if a[2] != b[2] or b[0] - a[0] > 4 * HOUR or in_mexico(b[3], b[4]) or not in_mexico(a[3], a[4]):
                continue
            same = [v for v in live if v[2] == a[2] and a[0] - 4 * HOUR < v[0] <= a[0]]
            model = planes.get(h, {}).get("model", "")
            first = next(((v, c) for v in same if (c := low_airport(v[:1] + v[3:], model))), None)
            if not first or country(first[1]) != "MX" or any(r["hex"] == h and -2700 < b[0] - stamp(r["salida_utc"]) < TRIP and r["vuelo"] == a[2] for r in [*rows, *out]):
                continue
            out.append(new_row(s, h, planes.get(h, {}).get("reg", ""), model, a[2], same[0][0], b[0], origen=first[1],
                               origen_estado=first[0][1], destino_estado="desconocido", fuentes=first[0][1]))
    return out


def counted(r: dict) -> bool:
    """Left Mexico for another country, as far as we know."""
    return r["destino_estado"] != "por ver" and r["origen_estado"] != "posible"


def assess(rows: list[dict], sightings: dict, now: float) -> None:
    """Which sources saw each flight, and its status:
    verificado   two or more sources saw it and its landing abroad was seen
    una fuente   its landing abroad was seen, by one source only
    en curso     left less than 20 hours ago, landing not seen yet
    por revisar  something is missing or does not match (motivo says what)"""
    for r in rows:
        sources = set(filter(None, (r.get("fuentes") or "").split("+")))
        if r["origen_estado"] not in LIVE:
            sources.add(LOL)
        seen = trip_sightings(r, sightings)
        sources |= {v[1] for v in seen if v[2] == r["vuelo"] and v[5] != "ground"}
        down, clash = landings(seen, r["vuelo"]), "no coinciden" in (r.get("motivo") or "")
        if down and r["destino_estado"] != "confirmado":
            code, t = down[-1]
            onward = r["destino"] if r["destino_estado"] == "ruta" and code == r["siguiente"] != r["destino"] else ""
            r.update(siguiente=down[0][0], destino=code, destino_estado="confirmado", llegada_utc=iso(t), visto_utc=iso(t), sigue_a=onward)
            sources |= {v[1] for v in seen if v[0] == t}
        elif down and down[0][0] not in (r["siguiente"], r["destino"]):
            clash = True
        r["fuentes"] = "+".join(x for x in (LOL, FI, SKY) if x in sources)
        why = []
        if r["carga"] != "sí":
            why.append("falta confirmar que sea de carga")
        if r["origen_estado"] == "posible":
            why.append("no se vio el despegue; puede ser un sobrevuelo")
        elif r["origen_estado"] in ("ruta", "cerca"):
            why.append("no se vio el despegue")
        if clash:
            why.append("las fuentes no coinciden en la llegada")
        if r["destino_estado"] == "confirmado":
            status = "por revisar" if why else "verificado" if len(sources) > 1 else "una fuente"
        elif now - stamp(r["salida_utc"]) < TRIP:
            status = "por revisar" if why else "en curso"
        else:
            why.append("puede ser un vuelo nacional" if r["destino_estado"] == "por ver" else "no se vio el aterrizaje")
            status = "por revisar"
        r["revision"], r["motivo"] = status, "; ".join(why)


def control(rows: list[dict], since: float) -> dict:
    """How many flights each source saw since all are in use. If one misses many that others saw, the count is low."""
    seen = [set(r["fuentes"].split("+")) for r in rows if counted(r) and stamp(r["salida_utc"]) >= since]
    return {"desde": iso(since), "vuelos": len(seen), "dos_o_mas": sum(len(x) > 1 for x in seen),
            "por_fuente": {n: sum(n in x for x in seen) for n in (LOL, FI, SKY)}}


# ---------- network ----------

class Reply:
    def __init__(self, status: int, headers, body: bytes = b""):
        self.status_code, self.headers, self.body = status, headers, body

    def json(self):
        return json.loads(gzip.decompress(self.body) if self.body[:2] == b"\x1f\x8b" else self.body)


class Web:
    def get(self, url: str, headers: dict | None = None, timeout: int = 40) -> Reply:
        request = urllib.request.Request(url, headers={"User-Agent": "cargo-flight-log/2.0", "Accept-Encoding": "gzip", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as r:
                return Reply(r.status, r.headers, r.read())
        except urllib.error.HTTPError as e:
            return Reply(e.code, e.headers)
        except (http.client.HTTPException, OSError) as e:
            raise OSError(type(e).__name__) from e


class Client:
    """One source, with a daily budget. `used` holds the times of the requests of the last 24 h."""

    def __init__(self, name: str, used: list[float], limit: int, blocked_until: float = 0, key: str = "", web=None):
        self.name, self.used = name, [t for t in used if t > time.time() - DAY]
        self.limit, self.blocked_until, self.key = limit, blocked_until, key
        self.web = web or Web()
        self.pause = 0 if web else 5 if name == LOL else 1.5  # adsb.lol: about 10 in 30 s; adsb.fi: 1 per second

    def get(self, path: str, retry: bool = True) -> dict | None:
        if len(self.used) >= self.limit:
            raise QuotaReached(f"{self.name}: own daily limit of {self.limit} requests")
        if time.time() < self.blocked_until:
            raise QuotaReached(f"{self.name} asked to wait until {iso(self.blocked_until)}")
        if self.used:
            time.sleep(max(0, min(self.pause, self.used[-1] + self.pause - time.time())))
        self.used.append(time.time())
        try:
            r = self.web.get(APIS[self.name] + path, {"x-api-key": self.key} if self.key else {})
        except OSError:  # cut connection or timeout: try once more
            if not retry:
                raise
            return self.get(path, retry=False)
        if r.status_code == 429:
            wait = r.headers.get("Retry-After") or ""
            seconds = int(wait) if wait.isdigit() else HOUR
            if retry and seconds <= 60:  # short limit: wait as asked, then try once more
                time.sleep(seconds + 1)
                return self.get(path, retry=False)
            self.blocked_until = time.time() + seconds
            raise QuotaReached(f"{self.name} asked to wait {seconds} s")
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise OSError(f"HTTP {r.status_code}")
        return r.json()

    def route(self, callsign: str) -> str:
        """Usual route for a callsign ('' when unknown). Free, but it can be out of date."""
        if not re.fullmatch(r"[A-Z]{3}[0-9A-Z]{1,5}", callsign):
            return ""
        try:
            r = self.web.get(f"{ROUTES}/{callsign[:2]}/{callsign}.json", timeout=20)
            return r.json().get("airport_codes", "") if r.status_code == 200 else ""
        except (OSError, ValueError):
            return ""


# ---------- one pass ----------

def due(planes: dict, now: float) -> list[str]:
    """Which tracks to read now: never read, still flying, or seen again since the last read."""
    out = []
    for h, p in planes.items():
        age = now - p.get("traced", 0)
        if not p.get("traced") or (p.get("open") and age > 3 * 3600) or (p["seen"] > p["traced"] and age > 5 * 3600):
            out.append(h)
    return sorted(out, key=lambda h: planes[h].get("traced", 0))


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def save_rows(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS, restval="")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def refresh(rows: list[dict], s: dict) -> None:
    """Use today's config for names and capacities, so a corrected number also fixes old rows."""
    for r in rows:
        info = s["models"].get(r["modelo_icao"], {})
        r.update(modelo=info.get("name", r["modelo_icao"]), m3=info.get("m3") or "", toneladas=info.get("tonnes") or "",
                 aerolinea=airline_name(r["vuelo"], s), carga=cargo_status(r["vuelo"], r["modelo_icao"], s, r["matricula"]) or r["carga"])


def note_unlisted(seen: dict, a: dict, s: dict, now: float) -> None:
    """Keep airlines that fly a model with a freighter version but are in none of our lists, for review."""
    m = re.fullmatch(r"([A-Z]{3})\d[0-9A-Z]*", (a.get("flight") or "").strip())
    model = a.get("t", "")
    if not m or model not in s["models"] or m[1] in s["passenger_airlines"]["codes"] \
            or any(m[1] in s[k] for k in ("cargo_airlines", "unsure_airlines", "cargo_by_name", "mixed_airlines")):
        return
    row = seen.setdefault(f"{m[1]} {model}", {"first": now, "times": 0})
    row.update(last=now, times=row["times"] + 1, example=m[0], reg=a.get("r", ""))


def save_unlisted(seen: dict, path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["codigo", "modelo_icao", "veces", "ejemplo", "matricula", "primera_utc", "ultima_utc"])
        for key, r in sorted(seen.items()):
            w.writerow([*key.split(" "), r["times"], r["example"], r["reg"], iso(r["first"]), iso(r["last"])])


def full_day(rows: list[dict], day: str) -> dict:
    """Flights that left that day (UTC), and how many the live runs had found before the full-day check."""
    left = [r for r in rows if r["salida_utc"][:10] == day and counted(r)]
    return {"salidas": len(left), "ya_estaban": sum(r["hallado"] != "archivo" for r in left)}


def page_data(rows: list[dict], runs: list[float], now: float, models: dict, state: dict | None = None) -> dict:
    state = state or {}
    recent = [r for r in rows if stamp(r["salida_utc"]) > now - 31 * DAY]
    codes = {c for r in recent for c in (r["origen"], r["siguiente"], r["destino"], r["sigue_a"]) if c in airports()}
    return {"actualizado": iso(now), "consultas": [int(t) for t in runs if t > now - 31 * DAY],
            "calidad": {m: i.get("quality", "") for m, i in models.items()},
            "aeropuertos": {c: {k: airports()[c][k] for k in ("iata", "nombre", "ciudad", "pais", "lat", "lon")} for c in sorted(codes)},
            "control": control(recent, state.get("since") or now),
            "dias_completos": {d: full_day(rows, d) for d in sorted(state.get("days", {}))[-31:]},
            "dias_pasajeros": state.get("pax_days", []),
            "aerolineas_por_revisar": sorted({k.split(" ")[0] for k in state.get("unlisted", {})}),
            "salidas": recent}


def note_sightings(found: list, source: str, sightings: dict, planes: dict, unlisted: dict, s: dict, now: float) -> None:
    """Keep the cargo planes of one answer."""
    for a in found:
        h, callsign, model, reg = a.get("hex", ""), (a.get("flight") or "").strip(), a.get("t", ""), a.get("r", "")
        if a.get("lat") is None or not re.fullmatch(r"[0-9a-f]{6}", h):
            continue
        near = near_mexico(a["lat"], a["lon"])
        if near:
            note_unlisted(unlisted, a, s, now)
        if near and cargo_status(callsign, model, s, reg):
            planes.setdefault(h, {}).update(seen=now, callsign=callsign, model=model or planes[h].get("model", ""), reg=reg or planes[h].get("reg", ""))
        if h in planes:
            age = a.get("seen_pos") or 0
            alt = a.get("alt_baro")
            new = [round(now - age), source, callsign, round(a["lat"], 3), round(a["lon"], 3), alt]
            if new[0] >= planes[h].get("pos", [0])[0]:
                planes[h].update(pos=new, rumbo=a.get("track"), nudos=a.get("gs"))
            if not repeated(sightings.setdefault(h, []), new):
                sightings[h].append(new)


def sky_planes(answer: dict, known: dict, now: float) -> list[dict]:
    """OpenSky's answer in the form of the other sources. It gives no model or registration: `known` has those seen before."""
    out = []
    for v in answer.get("states") or []:
        if v[5] is None or v[6] is None or not v[3]:
            continue
        model, reg = known.get(v[0], ("", ""))
        out.append({"hex": v[0], "flight": v[1], "lon": v[5], "lat": v[6], "t": model, "r": reg, "seen_pos": max(0, now - v[3]),
                    "alt_baro": "ground" if v[8] else None if v[7] is None else round(v[7] * 3.28084),
                    "gs": None if v[9] is None else v[9] * 1.94384, "track": v[10]})
    return out


def repeated(seen: list, new: list) -> bool:
    """Nothing to learn: same source and flight less than 14 minutes ago, still parked or still cruising."""
    last = next((v for v in reversed(seen) if v[1] == new[1]), None)
    phase = lambda v: "ground" if v[5] == "ground" else "high" if (v[5] or 0) > 10000 else "low"
    return bool(last and last[2] == new[2] and 0 <= new[0] - last[0] < 840 and phase(last) == phase(new) != "low"
                and in_mexico(last[3], last[4]) == in_mexico(new[3], new[4]))


def live_data(planes: dict, rows: list[dict], s: dict, now: float) -> dict:
    """Cargo planes heard in the last 20 minutes: in Mexico, or on their way out of it."""
    out = []
    for h, p in planes.items():
        if "pos" not in p or p["pos"][0] < now - 1200:
            continue
        t, _, callsign, lat, lon, alt = p["pos"]
        trip = next((r for r in reversed(rows) if r["hex"] == h and counted(r) and now - stamp(r["salida_utc"]) < TRIP
                     and (not callsign or r["vuelo"] == callsign)), None)
        if trip and trip["destino_estado"] == "confirmado":
            trip = None  # already landed abroad
        inside, model = in_mexico(lat, lon), p.get("model") or (trip or {}).get("modelo_icao", "")
        if not trip and not inside:
            continue
        info = s["models"].get(model, {})
        stops = [c for c in (p.get("ruta") or ["", ""])[1].split("-") if c] if (p.get("ruta") or [""])[0] == callsign else []
        out.append({"hex": h, "vuelo": callsign or p.get("callsign", ""), "aerolinea": airline_name(callsign or p.get("callsign", ""), s),
                    "matricula": p.get("reg", ""), "modelo": info.get("name", model), "m3": info.get("m3") or "", "toneladas": info.get("tonnes") or "",
                    "estado": "salio" if trip else "tierra" if alt == "ground" else "vuelo",
                    "origen": trip["origen"] if trip else "", "destino": trip["destino"] if trip else "", "salida_utc": trip["salida_utc"] if trip else "",
                    "aeropuerto": (low_airport([t, lat, lon, "ground"]) or "") if alt == "ground" else "", "ruta": stops,
                    "lat": lat, "lon": lon, "pies": alt if isinstance(alt, (int, float)) else None, "rumbo": p.get("rumbo"), "nudos": p.get("nudos"), "visto": t})
    codes = {c for a in out for c in [a["origen"], a["destino"], a["aeropuerto"], *a["ruta"]] if c in airports()}
    return {"actualizado": iso(now), "aviones": sorted(out, key=lambda a: (["salio", "vuelo", "tierra"].index(a["estado"]), a["aerolinea"])),
            "aeropuertos": {c: {k: airports()[c][k] for k in ("iata", "nombre", "ciudad", "pais", "lat", "lon")} for c in sorted(codes)}}


def load(out: Path) -> tuple[list[dict], dict]:
    out.mkdir(parents=True, exist_ok=True)
    state_file, table = out / "state.json", out / "departures.csv"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    if not table.exists():
        return [], state
    with table.open(encoding="utf-8", newline="") as f:
        return [{**dict.fromkeys(FIELDS, ""), **r} for r in csv.DictReader(f)], state


def save(out: Path, rows: list[dict], state: dict, s: dict, now: float) -> None:
    rows = drop_stops(rows)
    refresh(rows, s)
    assess(rows, state.get("sightings", {}), now)
    save_rows(rows, out / "departures.csv")
    save_unlisted(state.get("unlisted", {}), out / "sin_clasificar.csv")
    write_atomic(out / "aviones.json", json.dumps(page_data(rows, state.get("runs", []), now, s["models"], state), ensure_ascii=False))
    write_atomic(out / "state.json", json.dumps(state))


def run(out: Path) -> None:
    s, now = load_settings(), time.time()
    rows, state = load(out)
    planes = {h: p for h, p in state.get("planes", {}).items() if p["seen"] > now - 2 * DAY}
    sightings = {h: [v for v in seen if v[0] > now - 1.6 * DAY] for h, seen in state.get("sightings", {}).items() if h in planes}
    unlisted = state.get("unlisted", {})
    passes, since = state.get("passes", 0), state.get("since", 0)
    key = os.environ.get("ADSB_LOL_KEY", "").strip()
    used, blocked = state.get("used", {}), state.get("blocked", {})
    # Without a key the limit belongs to the address, and each GitHub run has another one: an old block says nothing
    lol = Client(LOL, used.get(LOL, []), s["daily_limit_key" if key else "daily_limit"], blocked.get(LOL, 0) if key else 0, key)
    fi = Client(FI, used.get(FI, []), 5000, blocked.get(FI, 0))
    sky = Client(SKY, [], 5)
    errors, counts, traced = [], {}, 0
    for client, path in ((fi, "/v3/lat/{lat}/lon/{lon}/dist/250"), (lol, "/v2/point/{lat}/{lon}/250")):
        if client is lol:  # fewer questions, to stay under its daily limit; tracks are still read
            if now - state.get("lol_asked", 0) < 60 * s["lol_every_key" if key else "lol_every"] - 60:
                continue
            state["lol_asked"] = now
        for c in s["circles"]:
            try:
                answer = client.get(path.format(**c)) or {}
            except QuotaReached as e:
                errors.append(str(e))
                break
            except (OSError, ValueError) as e:
                errors.append(f"{client.name} {c['name']}: {e}")
                continue
            found = answer.get("ac") or []
            counts[client.name] = counts.get(client.name, 0) + len(found)
            note_sightings(found, client.name, sightings, planes, unlisted, s, now)
    if now - state.get("sky_asked", 0) > 60 * s["opensky_every"] - 60:  # all of Mexico in one question, no account: 100 a day for each address
        state["sky_asked"] = now
        known = {r["hex"]: (r["modelo_icao"], r["matricula"]) for r in rows} | {h: (p["model"], p.get("reg", "")) for h, p in planes.items() if p.get("model")}
        try:
            found = sky_planes(sky.get("/states/all?lamin=14&lomin=-118&lamax=33&lomax=-86", retry=False) or {}, known, now)
            counts[SKY] = len(found)
            note_sightings(found, SKY, sightings, planes, unlisted, s, now)
            state["sky_since"] = state.get("sky_since") or now
        except (QuotaReached, OSError, ValueError) as e:
            errors.append(f"{SKY}: {e}")
    since = state.get("sky_since") or since or (now if FI in counts else 0)
    # Where are the planes whose landing is still missing? One question, anywhere in the world.
    missing = sorted({r["hex"] for r in rows if r["destino_estado"] != "confirmado" and stamp(r["salida_utc"]) > now - TRIP})
    for i in range(0, len(missing), 50):
        try:
            found = (fi.get("/v2/hex/" + ",".join(missing[i:i + 50])) or {}).get("ac") or []
        except (QuotaReached, OSError, ValueError) as e:
            errors.append(f"landings: {e}")
            break
        for h in missing[i:i + 50]:
            planes.setdefault(h, {"seen": now})
        note_sightings(found, FI, sightings, planes, unlisted, s, now)
    for h in due(planes, now):
        try:
            track = lol.get(f"/1/trace/full/{h}")
        except QuotaReached as e:
            errors.append(f"tracks left for the next run: {e}")
            break
        except (OSError, ValueError) as e:
            errors.append(f"track {h}: {e}")
            continue
        planes[h]["traced"], traced = now, traced + 1
        if not track or not track.get("trace"):
            continue
        rows = merge(drop_domestic(rows, track), departures(track, s, lol.route) + unseen_takeoffs(track, s, now - 22 * HOUR, lol.route))
        close_open(rows, track)
        last = split_legs(track)[-1:]
        trips = [r for r in rows if r["hex"] == h and stamp(r["salida_utc"]) > now - 1.25 * DAY]
        planes[h]["open"] = any(not leg["dest"] and (country(leg["origin"]) in (None, "MX") or leg["callsign"] in [r["vuelo"] for r in trips])
                                and leg["end"] > now - HOUR for leg in last) or any(r["destino_estado"] != "confirmado" for r in trips)
    for h, seen in sightings.items():  # the same position can come twice
        sightings[h] = [list(v) for v in sorted({tuple(v) for v in seen}, key=lambda v: (v[0], v[1]))]
    rows = merge(rows, second_source_takeoffs(sightings, planes, rows, s))
    runs = [round(t) for t in state.get("runs", []) if t > now - 31 * DAY]
    if counts and now - max(runs, default=0) > 840:  # one mark every 15 minutes is enough to show gaps
        runs.append(round(now))
    for p in planes.values():  # usual route of the flights on screen, asked once for each flight number
        name = p.get("pos", [0, "", ""])[2]
        if name and p["pos"][0] > now - 1200 and (p.get("ruta") or [""])[0] != name:
            p["ruta"] = [name, lol.route(name)]
    state.update(planes=planes, sightings=sightings, passes=passes + 1, since=since, runs=runs, unlisted=unlisted,
                 used={c.name: [round(t) for t in c.used] for c in (lol, fi)}, blocked={c.name: c.blocked_until for c in (lol, fi)})
    heard = state["heard"] = {**state.get("heard", {}), **{n: now for n, found in counts.items() if found}}
    save(out, rows, state, s, now)
    write_atomic(out / "vivo.json", json.dumps({**live_data(planes, rows, s, now), "fuentes": {n: iso(t) for n, t in heard.items()}, "problemas": errors[:5]}, ensure_ascii=False))
    status = [r["revision"] for r in rows if counted(r)]
    print(f"{iso(now)} aircraft {counts} | cargo planes followed {len(planes)} | tracks read {traced} | flights {len(status)} "
          f"{ {k: status.count(k) for k in sorted(set(status))} } | not counted {len(rows) - len(status)} | adsb.lol requests 24 h {len(lol.used)}/{lol.limit}"
          + (f" | problems: {'; '.join(errors)}" if errors else ""))
    if not counts:
        raise SystemExit("No source answered.")


if __name__ == "__main__":
    run(Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "data"))

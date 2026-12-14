"""Full-day check: every aircraft adsb.lol heard in one whole day (UTC), not only the ones the live runs happened to see.

  python3 archive.py scan FILE       read the oldest pending day from adsb.lol's daily archive (about 3.4 GB, never saved or
                                     unpacked to disk) and write to FILE the cargo planes that were in Mexico
  python3 archive.py merge DATA FILE add them to the list and record how many flights the live runs had missed

Archive: https://github.com/adsblol/globe_history_2026 (ODbL). Published around 03:30 UTC of the next day.
It shows what adsb.lol missed because of timing. It cannot show planes that no adsb.lol receiver heard.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import collections
import http.client
import tomllib
import json
import lzma
import os
import re
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

import flights as F

REPO = "adsblol/globe_history_{year}"
DATA = "https://raw.githubusercontent.com/{repo}/aviones-datos/{file}"
BACK = 7                     # how many past days are checked
MAX_PACKED, MAX_OPEN = 20_000_000, 100_000_000   # bytes of one aircraft; a normal one is under 0.4 MB packed and 3 MB open
MAX_TOTAL, MAX_MEMBERS = 200_000_000_000, 2_000_000


def fetch(url: str, headers: dict | None = None, timeout: int = 60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "cargo-flight-log/2.0", **(headers or {})}), timeout=timeout)


class Parts:
    """The pieces of an archive read as one stream. Continues after a cut, and checks each piece against GitHub's SHA-256."""

    def __init__(self, parts: list[dict]):
        self.parts, self.open, self.position, self.tries = list(parts), None, 0, 0
        self.hash = hashlib.sha256()

    def read(self, size: int) -> bytes:
        while self.parts:
            part = self.parts[0]
            try:
                if self.open is None:
                    self.open = fetch(part["url"], {"Range": f"bytes={self.position}-"} if self.position else {})
                    if self.position and self.open.status != 206:
                        raise SystemExit("The download cannot be continued.")
                block = self.open.read(size)
            except (http.client.HTTPException, OSError) as e:
                block = b""
                print(f"{part['name']} cut at {self.position}: {type(e).__name__}")
            if block:
                self.position += len(block)
                self.hash.update(block)
                return block
            self.open = None
            if self.position < part["size"]:
                self.tries += 1
                if self.tries > 10:
                    raise SystemExit("The download was cut too many times.")
                time.sleep(5 * self.tries)
                continue
            if "sha256:" + self.hash.hexdigest() != part["digest"]:
                raise SystemExit(f"{part['name']} does not match its SHA-256; nothing is used.")
            print(f"{part['name']}: {self.position} bytes, SHA-256 ok")
            self.parts.pop(0)
            self.position, self.hash = 0, hashlib.sha256()
        return b""


def unpack(body: bytes, limit: int = MAX_OPEN) -> bytes:
    if body[:2] != b"\x1f\x8b":
        return body
    z = zlib.decompressobj(31)
    out = z.decompress(body, limit)
    if z.unconsumed_tail or not z.eof:
        raise ValueError("too big or cut")
    return out


def touches_mexico(legs: list[dict]) -> bool:
    return any(F.country(leg["origin"]) == "MX" or (not leg["origin"] and F.in_mexico(leg["first"][1], leg["first"][2])) for leg in legs)


def belly_models() -> dict:
    return tomllib.loads((F.ROOT / "config/belly.toml").read_text(encoding="utf-8"))


def other_flights(icao_model: str, reg: str, legs: list[dict], s: dict, start: float) -> list[list]:
    """Flights of planes that are not cargo planes and may have left Mexico: [origin, destination, model, flight, where it was last heard].
    An empty origin or destination was not heard. `last` is "fuera", "dentro" (over Mexico) or "corte" (the day ended)."""
    out = []
    for i, leg in enumerate(legs):
        if F.cargo_status(leg["callsign"], icao_model, s, reg) or F.country(leg["dest"]) == "MX" or leg["start"] < start:
            continue
        if leg["origin"]:
            if F.country(leg["origin"]) != "MX":
                continue
        elif (i == 0 and leg["start"] < start + 600) or leg["first"][3] == "ground" or not F.in_mexico(*leg["first"][1:3]):
            continue
        last = "corte" if leg["end"] > start + F.DAY - 1200 else "dentro" if F.in_mexico(*leg["last"][1:3]) else "fuera"
        out.append([leg["origin"] or "", leg["dest"] or "", icao_model, leg["callsign"] or "", last])
    return out


def resolve(flights: list[list], models: dict, route) -> dict:
    """Passenger flights by route and model. What was not heard comes from the flight's usual route; without one, a flight last
    heard over Mexico may be a domestic one and a flight with no takeoff may have flown over: those are only counted as doubtful."""
    routes, others, info = collections.Counter(), collections.Counter(), collections.Counter()
    for origin, dest, model, name, last in flights:
        airline = re.fullmatch(r"([A-Z]{3})\d[0-9A-Z]*", name)
        if model not in models or not airline:
            if origin:  # neither cargo nor a passenger airline: private planes, or a cargo company missing from the lists
                others[f"{airline[1] if airline else 'sin aerolínea'} {model or '?'}"] += 1
            continue
        kind = "visto"
        if not origin or not dest:
            stops = [c for c in route(name).split("-") if c]
            k = next((k for k, c in enumerate(stops[:-1]) if F.country(c) == "MX" and (not origin or c == origin)
                      and (not dest or stops[k + 1] == dest)), None)
            if k is not None:
                origin, dest, kind = stops[k], stops[k + 1], "ruta"
            elif not origin or last != "fuera":
                info["dudosos"] += 1
                continue
            else:
                kind = "sin_destino"
        if F.country(dest) == "MX":
            continue
        info[kind] += 1
        routes[f"{origin} {dest or '?'} {model}"] += 1
    return {"rutas": [[*k.split(" "), n] for k, n in sorted(routes.items())], "info": dict(info), "otros": dict(others.most_common(80))}


def scan(stream, s: dict, wanted: set[str], start: float = 0) -> tuple[list[dict], dict]:
    """Cargo planes that took off in Mexico or were first heard over it, plus the `wanted` ones, with their flights."""
    codes = {c.encode() for k in ("cargo_airlines", "unsure_airlines", "cargo_by_name", "mixed_airlines") for c in s[k]}
    found, planes, bad, total, members, rest = [], 0, 0, 0, 0, []
    near = re.compile(rb", ?(?:1[3-9]|2\d|3[0-3])\.\d+, ?-(?:8[6-9]|9\d|1[01]\d)\.")  # latitude and longitude of Mexico and around
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for m in tar:
            members += 1
            if members > MAX_MEMBERS or total > MAX_TOTAL:
                raise SystemExit("The archive is far bigger than expected; nothing is used.")
            name = re.fullmatch(r"(?:\./)?traces/[0-9a-f]{2}/trace_full_([0-9a-f]{6})\.json", m.name)
            if not m.isreg() or not name:
                continue
            planes += 1
            try:
                if m.size > MAX_PACKED:
                    raise ValueError("too big")
                text = unpack(tar.extractfile(m).read())
                total += len(text)
                if name[1] not in wanted and not near.search(text):
                    continue
                track = json.loads(text)
                legs = F.split_legs(track)
                rest += other_flights(track.get("t") or "", track.get("r") or "", legs, s, start)
                if not codes.intersection(re.findall(rb'"flight": ?"([A-Z]{3})\d', text)):
                    continue
            except (ValueError, KeyError, TypeError, IndexError, zlib.error):
                bad += 1
                continue
            if name[1] in wanted or touches_mexico(legs):
                found.append({"icao": track["icao"], "r": track.get("r") or "", "t": track.get("t") or "", "legs": legs})
    if not planes or bad > planes / 100:
        raise SystemExit(f"{bad} of {planes} aircraft could not be read; nothing is used.")
    return found, {"planes": planes, "bad": bad, "rest": rest}


def release(day: str, now: float) -> list[dict] | None:
    """The files of that day. 'staging' is the spare copy: only when 'prod' is still missing at noon of the next day."""
    token = os.environ.get("GH_TOKEN", "")
    for kind in ("prod", "staging"):
        if kind == "staging" and now < F.stamp(day + "T00:00:00Z") + 36 * F.HOUR:
            break
        url = f"https://api.github.com/repos/{REPO.format(year=day[:4])}/releases/tags/v{day.replace('-', '.')}-planes-readsb-{kind}-0"
        try:
            with fetch(url, {"Authorization": f"Bearer {token}"} if token else {}) as r:
                assets = json.load(r)["assets"]
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            raise
        parts = [{"name": a["name"], "size": a["size"], "digest": a.get("digest"), "url": a["browser_download_url"]}
                 for a in sorted(assets, key=lambda a: a["name"]) if re.search(r"\.tar(\.a[a-z])?$", a["name"])]
        if parts and all(a["digest"] and a["url"].startswith(f"https://github.com/{REPO.format(year=day[:4])}/releases/download/") for a in parts):
            return parts
    return None


def pending(days: dict, now: float) -> list[str]:
    """Past days not checked yet, oldest first, so a landing after midnight finds its takeoff."""
    return [d for d in (F.iso(now - n * F.DAY)[:10] for n in range(BACK, 0, -1)) if d not in days]


def do_scan(path: Path) -> None:
    now, s = time.time(), F.load_settings()
    repo = os.environ["GITHUB_REPOSITORY"]
    with fetch(DATA.format(repo=repo, file="aviones.json")) as r:
        d = json.load(r)
        days = set(d.get("dias_completos", {})) & set(d.get("dias_pasajeros", []))
    for day in pending(days, now):
        parts = release(day, now)
        if not parts:
            print(f"{day}: not published yet")
            if now < F.stamp(day + "T00:00:00Z") + 3 * F.DAY:
                return  # wait for it: days are read in order
            continue
        with fetch(DATA.format(repo=repo, file="departures.csv")) as r:
            rows = list(F.csv.DictReader(r.read().decode().splitlines()))
        end = F.stamp(day + "T00:00:00Z")
        wanted = {r["hex"] for r in rows if end - 1.25 * F.DAY < F.stamp(r["salida_utc"]) < end + F.DAY}
        stream = Parts(parts)
        started = time.time()
        found, info = scan(stream, s, wanted, end)
        while stream.read(1 << 20):  # to the end, so the SHA-256 is complete
            pass
        print(f"{day}: {info['planes']} aircraft read in {time.time() - started:.0f} s ({info['bad']} unreadable), {len(found)} cargo planes kept")
        pax = resolve(info["rest"], belly_models(), functools.lru_cache(None)(F.Client(F.LOL, [], 0).route))
        print("passenger planes:", sum(r[3] for r in pax["rutas"]), pax["info"], "others:", pax["otros"])
        packed = base64.b64encode(lzma.compress(json.dumps({"day": day, "tracks": found, "pax": pax}).encode())).decode()
        print(f"result: {len(packed)} characters")
        if len(packed) > 125_000:  # it travels to the next job in a variable, which Linux limits to 128 KB
            raise SystemExit("The result is too big to pass on.")
        path.write_text(packed)
        return
    print("No day to check.")


def compare(rows: list[dict], state: dict, tracks: list[dict], day: str, s: dict, route) -> list[dict]:
    start = F.stamp(day + "T00:00:00Z")
    before = [(r["hex"], r["vuelo"], F.stamp(r["salida_utc"])) for r in rows]
    for t in tracks:
        rows = F.merge(F.drop_domestic(rows, t), F.departures(t, s, route) + F.unseen_takeoffs(t, s, start + 600, route))
        F.close_open(rows, t)
    for r in rows:
        t = F.stamp(r["salida_utc"])
        if r["salida_utc"][:10] == day and not any(h == r["hex"] and (abs(b - t) < 2700 or (v == r["vuelo"] and abs(b - t) < 6 * F.HOUR)) for h, v, b in before):
            r["hallado"] = "archivo"
    state.setdefault("days", {})[day] = 1
    return rows


def save_passengers(out: Path, state: dict, day: str, pax: dict) -> None:
    file = out / "pasajeros.json"
    days = json.loads(file.read_text())["dias"] if file.exists() else {}
    days[day] = pax
    days = dict(sorted(days.items())[-31:])
    codes = {c for d in days.values() for r in d["rutas"] for c in r[:2]}
    used = {r[2] for d in days.values() for r in d["rutas"]}
    places = {c: {k: F.airports()[c][k] for k in ("iata", "nombre", "ciudad", "pais", "lat", "lon")} for c in sorted(codes) if c in F.airports()}
    F.write_atomic(file, json.dumps({"dias": days, "modelos": {m: i for m, i in belly_models().items() if m in used}, "aeropuertos": places}, ensure_ascii=False))
    state["pax_days"] = sorted(days)


def do_merge(out: Path, path: Path) -> None:
    d, s = json.loads(lzma.decompress(base64.b64decode(path.read_text()))), F.load_settings()
    rows, state = F.load(out)
    if d["day"] not in state.get("days", {}):
        rows = compare(rows, state, d["tracks"], d["day"], s, F.Client(F.LOL, [], 0).route)
    save_passengers(out, state, d["day"], d["pax"])
    F.save(out, rows, state, s, time.time())
    r = F.full_day(F.load(out)[0], d["day"])
    print(f"{d['day']}: {r['salidas']} flights left Mexico in the full day; the live runs had {r['ya_estaban']} of them")


if __name__ == "__main__":
    if sys.argv[1] == "scan":
        do_scan(Path(sys.argv[2]))
    else:
        do_merge(Path(sys.argv[2]), Path(sys.argv[3]))

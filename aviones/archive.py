"""Full-day check: every aircraft adsb.lol heard in one whole day (UTC), not only the ones the live runs happened to see.

  python3 archive.py scan FILE       read the oldest pending day from adsb.lol's daily archive (about 3.4 GB, never saved or
                                     unpacked to disk) and write to FILE the cargo planes that were in Mexico
  python3 archive.py merge DATA FILE add them to the list and record how many flights the live runs had missed

Archive: https://github.com/adsblol/globe_history_2026 (ODbL). Published around 03:30 UTC of the next day.
It shows what adsb.lol missed because of timing. It cannot show planes that no adsb.lol receiver heard.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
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


def scan(stream, s: dict, wanted: set[str]) -> tuple[list[dict], dict]:
    """Cargo planes that took off in Mexico or were first heard over it, plus the `wanted` ones, with their flights."""
    codes = {c.encode() for k in ("cargo_airlines", "unsure_airlines", "cargo_by_name", "mixed_airlines") for c in s[k]}
    found, planes, bad, total, members = [], 0, 0, 0, 0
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
                if not codes.intersection(re.findall(rb'"flight": ?"([A-Z]{3})\d', text)):
                    continue
                track = json.loads(text)
                if name[1] not in wanted and not any(13 < p[1] < 33.5 and -118 < p[2] < -86 for p in track["trace"]):
                    continue
                legs = F.split_legs(track)
            except (ValueError, KeyError, TypeError, IndexError, zlib.error):
                bad += 1
                continue
            if name[1] in wanted or touches_mexico(legs):
                found.append({"icao": track["icao"], "r": track.get("r") or "", "t": track.get("t") or "", "legs": legs})
    if not planes or bad > planes / 100:
        raise SystemExit(f"{bad} of {planes} aircraft could not be read; nothing is used.")
    return found, {"planes": planes, "bad": bad}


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
    last = max(days, default="")
    return [d for d in (F.iso(now - n * F.DAY)[:10] for n in range(BACK, 0, -1)) if d not in days and d > last]


def do_scan(path: Path) -> None:
    now, s = time.time(), F.load_settings()
    repo = os.environ["GITHUB_REPOSITORY"]
    with fetch(DATA.format(repo=repo, file="aviones.json")) as r:
        days = json.load(r).get("dias_completos", {})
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
        found, info = scan(stream, s, wanted)
        while stream.read(1 << 20):  # to the end, so the SHA-256 is complete
            pass
        print(f"{day}: {info['planes']} aircraft read in {time.time() - started:.0f} s ({info['bad']} unreadable), {len(found)} cargo planes kept")
        packed = base64.b64encode(lzma.compress(json.dumps({"day": day, "tracks": found}).encode())).decode()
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
    today = [r for r in rows if r["salida_utc"][:10] == day and F.counted(r)]
    known = [r for r in today if any(h == r["hex"] and (abs(t - F.stamp(r["salida_utc"])) < 2700 or (v == r["vuelo"] and abs(t - F.stamp(r["salida_utc"])) < 6 * F.HOUR))
                                     for h, v, t in before)]
    state.setdefault("days", {})[day] = {"salidas": len(today), "ya_estaban": len(known)}
    return rows


def do_merge(out: Path, path: Path) -> None:
    d, s = json.loads(lzma.decompress(base64.b64decode(path.read_text()))), F.load_settings()
    rows, state = F.load(out)
    if d["day"] in state.get("days", {}):
        print(f"{d['day']} was already checked.")
        return
    rows = compare(rows, state, d["tracks"], d["day"], s, F.Client(F.LOL, [], 0).route)
    F.save(out, rows, state, s, time.time())
    r = state["days"][d["day"]]
    print(f"{d['day']}: {r['salidas']} flights left Mexico in the full day; the live runs had {r['ya_estaban']} of them")


if __name__ == "__main__":
    if sys.argv[1] == "scan":
        do_scan(Path(sys.argv[2]))
    else:
        do_merge(Path(sys.argv[2]), Path(sys.argv[3]))

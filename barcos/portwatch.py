"""Recent signal and usual routes of Mexican ports: IMF PortWatch, estimated from ships' position signals. No key.

  python3 barcos/portwatch.py OUT     one pass, updates OUT/portwatch.json

  ventana  the last 30 days PortWatch has, and the same days a year earlier, per port
  meses    tonnes per month for all of Mexico since 2019 (loaded once; the last months again each time, they are revised)
  puertos, paises: config/puertos.csv (names) and config/paises.csv (currencies), for the page
  comparacion  PortWatch's total for the months of the last official report, per port
  rutas    share of ship capacity between each Mexican port and each foreign one, from ship movements of 2019-2024

PortWatch counts cargo between Mexican ports too, and for single ports it can be far from the official figure, so
barcos.html uses it for change over time and for usual routes, never as the level of exports.
Standard library only. Few, small requests: the IMF does not allow bulk downloads by programs without permission.
"""

from __future__ import annotations

import csv
import json
import sys
import time
import urllib.parse
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from boats import LOCAL, fetch, iso, write  # noqa: E402

SERVICE = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
PAGE_ROWS = 1000
ROUTES_DAYS = 30  # the routes are a fixed study; look for a new edition once a month


def ask(get, table: str, **query) -> dict:
    """The service sometimes answers 'Invalid URL' or an error in a good-looking reply when it is busy."""
    url = f"{SERVICE}{table}/FeatureServer/0/query?" + urllib.parse.urlencode({"f": "json", "returnGeometry": "false", **query})
    for attempt in range(3):
        reply = json.loads(get(url))
        if "features" in reply:
            return reply
        time.sleep(4 * (attempt + 1))
    raise ValueError(f"PortWatch: {str(reply.get('error'))[:150]}")


def rows(get, table: str, **query) -> list[dict]:
    """All the rows, however many replies they take."""
    out = []
    while True:
        reply = ask(get, table, resultOffset=len(out), resultRecordCount=PAGE_ROWS, **query)
        out += [f["attributes"] for f in reply["features"]]
        if not reply.get("exceededTransferLimit") or not reply["features"]:
            return out


def totals(get, where: str, by: str) -> list[dict]:
    fields = [{"statisticType": "sum", "onStatisticField": c, "outStatisticFieldName": n}
              for n, c in (("expo", "export"), ("impo", "import"), ("petro_expo", "export_tanker"), ("petro_impo", "import_tanker"))]
    return rows(get, "Daily_Ports_Data", where=f"ISO3='MEX' AND {where}", groupByFieldsForStatistics=by, orderByFields=by, outStatistics=json.dumps(fields))


def last_day(get) -> date:
    d = ask(get, "Daily_Ports_Data", where="ISO3='MEX'", outStatistics=json.dumps(
        [{"statisticType": "max", "onStatisticField": "date", "outStatisticFieldName": "hasta"}]))
    return date.fromisoformat(str(d["features"][0]["attributes"]["hasta"])[:10])


def a_year_before(d: date) -> date:
    return d.replace(year=d.year - 1, day=28) if (d.month, d.day) == (2, 29) else d.replace(year=d.year - 1)


def window(get, last: date) -> dict:
    first, ports = last - timedelta(days=29), {}
    for name, a in (("ahora", first), ("antes", a_year_before(first))):
        b = a + timedelta(days=29)
        for r in totals(get, f"date>=DATE '{a}' AND date<=DATE '{b}'", "portid,portname"):
            ports.setdefault(r["portid"], {"nombre": r["portname"]})[name] = [r["expo"] or 0, r["impo"] or 0]
    return {"desde": str(first), "hasta": str(last), "puertos": ports}


def months(get, old: dict, last: date) -> dict:
    """{'2026-11': [exports, imports, of which tanker exports, tanker imports]}. Only complete months."""
    start = date(2019, 1, 1) if not old else (last.replace(day=1) - timedelta(days=62)).replace(day=1)
    new = {f"{r['year']}-{r['month']:02d}": [r[k] or 0 for k in ("expo", "impo", "petro_expo", "petro_impo")]
           for r in totals(get, f"date>=DATE '{start}'", "year,month")}
    if (last + timedelta(days=1)).month == last.month:
        new.pop(f"{last:%Y-%m}", None)
        old = {k: v for k, v in old.items() if k != f"{last:%Y-%m}"}
    return dict(sorted({**old, **new}.items()))


def routes(get) -> dict:
    """{'exportacion': {Mexican port: {'mx': share to Mexican ports, 'a': [[foreign port, share of the foreign part], ...]}}, ...}"""
    out, places = {"exportacion": {}, "importacion": {}}, {}
    for flow, here, there in (("exportacion", "from", "to"), ("importacion", "to", "from")):
        found = rows(get, "spillovers_port_level_impact", where=f"{here}_iso3='MEX'", orderByFields="ObjectId",
                     outFields=",".join([f"{here}_portid", "daily_capacity_at_risk", *(f"{there}_{k}" for k in ("portid", "portname", "iso3", "lat", "lon"))]))
        if not found:
            raise ValueError("PortWatch: no routes")
        by = {}
        for r in found:
            size = r["daily_capacity_at_risk"] or 0
            if size > 0 and r[f"{there}_portid"] != r[f"{here}_portid"]:
                by.setdefault(r[f"{here}_portid"], []).append((r[f"{there}_portid"], r[f"{there}_iso3"], size))
                if r[f"{there}_iso3"] != "MEX":
                    places[r[f"{there}_portid"]] = [r[f"{there}_portname"], r[f"{there}_iso3"], round(r[f"{there}_lat"], 3), round(r[f"{there}_lon"], 3)]
        for port, list_ in by.items():
            whole, abroad = sum(x[2] for x in list_), sum(x[2] for x in list_ if x[1] != "MEX")
            out[flow][port] = {"mx": round(1 - abroad / whole, 4),
                               "a": [[p, round(s / abroad, 5)] for p, c, s in sorted(list_, key=lambda x: -x[2]) if c != "MEX" and s / abroad >= 1e-5]}
    return {**out, "lugares": places}


def compare(get, month: str) -> dict:
    """PortWatch's own total for the months of the last official report, to show how far it is from the official figure."""
    year, last = int(month[:4]), int(month[5:])
    return {"hasta": month, "puertos": {r["portid"]: [r["expo"] or 0, r["impo"] or 0] for r in totals(get, f"year={year} AND month<={last}", "portid")}}


def config(name: str) -> list[dict]:
    with (Path(__file__).resolve().parent / "config" / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def run(out: Path, get=fetch) -> list[str]:
    now, file = datetime.now(LOCAL), out / "portwatch.json"
    state = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {"meses": {}, "ventana": {}, "rutas": {}, "rutas_fecha": ""}
    try:
        last = last_day(get)
        state["ventana"], state["meses"] = window(get, last), months(get, state["meses"], last)
        if not state["rutas_fecha"] or now.date() - date.fromisoformat(state["rutas_fecha"]) >= timedelta(days=ROUTES_DAYS):
            state["rutas"], state["rutas_fecha"] = routes(get), str(now.date())
        official = out / "oficial.json"
        if official.exists() and (month := json.loads(official.read_text(encoding="utf-8"))["hasta"]):
            state["comparacion"] = compare(get, month)
        state.update(revisado=iso(now), problema="")
    except Exception as e:  # keep what there was
        state["problema"] = f"{type(e).__name__}: {e}"[:200]
    state["puertos"] = {p["oficial"]: [p["nombre"], p["portwatch"], float(p["lat"]), float(p["lon"])] for p in config("puertos.csv")}
    state["paises"] = {p["iso3"]: [p["iso2"], p["moneda"]] for p in config("paises.csv")}
    write(file, json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode())
    print(f"{iso(now)} PortWatch up to {state['ventana'].get('hasta', 'none')}, {len(state['meses'])} months" + (f" | problem: {state['problema']}" if state["problema"] else ""))
    return [state["problema"]] if state["problema"] else []


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(1 if run(Path(sys.argv[1])) else 0)

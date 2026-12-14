"""Cargo ships in Altamira, Tuxpan and Tampico, with what each one loads and unloads, from the ports' own schedules.

  python3 barcos/boats.py OUT     one pass (GitHub runs it every day)

Updates OUT/barcos.csv (the history), OUT/barcos.json (for barcos.html) and OUT/estado.json. The schedules themselves are not kept.

The amounts are what the port planned, not a customs record. The destination is the ship's next port,
not where the goods end up. Nothing is guessed: what a schedule does not say stays empty.
The value in dollars is an estimate: amount x Mexico's average price for that product (config/precios.csv).
Needs only pypdf, for the two PDF schedules.
"""

from __future__ import annotations

import csv
import hashlib
import http.client
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOCAL = timezone(timedelta(hours=-6))  # central Mexico, the local time of the three ports
MAX_BYTES = 5_000_000
OLD_DAYS = 200  # ignore boats parked in port for longer than this
MAX_CONTAINERS = 3000  # more than this in one visit is probably a typing error in the schedule
SAME_CALL_DAYS = 10  # the same ship in the same port within this many days is one visit
TUXPAN_PAGE = "https://puertotuxpan.com.mx/programacion-de-buques/"
FIELDS = ["puerto", "buque", "bandera", "estado", "fecha", "atraque", "salida", "procedencia", "procedencia_pais", "destino",
          "destino_pais", "operacion", "producto", "cantidad", "unidad", "sentido", "valor_usd", "nota", "primera_vez", "ultima_vez"]


# ---------- small helpers ----------

def clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def key(text: str) -> str:
    """Upper case without accents or punctuation, to compare names."""
    t = unicodedata.normalize("NFKD", clean(text).upper())
    return re.sub(r"[^A-Z0-9 ]", "", "".join(c for c in t if not unicodedata.combining(c))).strip()


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M")


def when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M")


def excel_date(value: str | None) -> str:
    """Excel stores dates as days since 1899-12-30. '' when the cell is not a plausible date."""
    try:
        days = float(value or "")
    except ValueError:
        return ""
    return iso(datetime(1899, 12, 30) + timedelta(minutes=round(days * 1440))) if 43000 < days < 60000 else ""


def written_date(text: str) -> str:
    m = re.fullmatch(r"(\d\d)/(\d\d)/(\d{4}|\d\d) (\d\d):(\d\d)", clean(text))
    if not m:
        return ""
    d, mo, y, h, mi = map(int, m.groups())
    try:
        return iso(datetime(y + 2000 if y < 100 else y, mo, d, h, mi))
    except ValueError:
        return ""


def amount(text: str) -> float | None:
    t = clean(text).replace(",", "")
    return float(t) if re.fullmatch(r"\d+(\.\d+)?", t) else None


# ---------- places ----------

# How the schedules write countries. Tampico cuts them to six letters.
COUNTRIES = {"MEXICO": "MX", "USA": "US", "ESTADO": "US", "EEUU": "US", "ESTADOS UNIDOS": "US", "JAMAIC": "JM", "JAMAICA": "JM",
             "ESPANA": "ES", "BARBAD": "BB", "BARBADOS": "BB", "COLOMB": "CO", "COLOMBIA": "CO", "PANAMA": "PA", "CUBA": "CU",
             "GUATEM": "GT", "GUATEMALA": "GT", "HONDUR": "HN", "HONDURAS": "HN", "BRASIL": "BR", "CHINA": "CN", "JAPON": "JP",
             "COREA": "KR", "ALEMAN": "DE", "ALEMANIA": "DE", "HOLAND": "NL", "HOLANDA": "NL", "BELGIC": "BE", "BELGICA": "BE",
             "ITALIA": "IT", "FRANCI": "FR", "FRANCIA": "FR", "CANADA": "CA", "VENEZU": "VE", "VENEZUELA": "VE", "PERU": "PE",
             "CHILE": "CL", "TRINID": "TT", "BAHAMA": "BS", "BAHAMAS": "BS", "TURQUI": "TR", "TURQUIA": "TR", "INDIA": "IN"}
NOWHERE = {"", "NULL", "NA", "NO DEFINIDO", "NINGUNO", "ORDENES", "POR DEFINIR"}


def load_ports() -> dict[str, dict]:
    with (ROOT / "config" / "ports.csv").open(encoding="utf-8", newline="") as f:
        return {r["nombre"]: r for r in csv.DictReader(f)}


def place(text: str, ports: dict) -> tuple[str, str]:
    """(port as written, country code). The country is '' when it is not certain, e.g. Cartagena or Freeport."""
    text = clean(text).rstrip(".")
    if key(text) in NOWHERE:
        return "", ""
    if key(text) in COUNTRIES and key(text) not in ports:
        return "", COUNTRIES[key(text)]
    name, _, land = (p.strip() for p in text.rpartition(",")) if "," in text else (text, "", "")
    known = ports.get(key(name))
    if re.search(r"COSTA AFUERA|A LA MAR", key(text)):
        return "Costa afuera", "MX"
    return (known["ciudad"] if known else name.title()), (COUNTRIES.get(key(land)) or (known["pais"] if known else ""))


# ---------- cargo ----------

def unit(product: str) -> str:
    k = key(product)
    if re.search(r"CONTENEDOR|CONT (LLENO|VACIO)", k):
        return "contenedores"
    if re.search(r"AUTOMOVIL|VEHICULO", k):
        return "vehículos"
    if "EOLIC" in k or not re.search(r"[A-Z]{3}", k):
        return ""  # the schedule mixes pieces and tonnes here, or the product is missing
    return "t"


def cargo(operation: str, product: str, quantity: str, measure: str | None = None) -> list[dict]:
    """Cargo lines. 'TOLUENO/XILENO' with '1200/1800' is two products."""
    product, quantity = clean(product), re.sub(r"\s", "", str(quantity or ""))
    names, sizes = [p.strip() for p in product.split("/")], [amount(q) for q in quantity.split("/")]
    if None in sizes or not any(sizes):
        return []
    pairs = list(zip(names, sizes)) if len(names) == len(sizes) else [(product, sum(sizes))]
    return [{"operacion": operation, "producto": p.capitalize() if re.search(r"[A-Z]{3}", key(p)) else "", "cantidad": q,
             "unidad": unit(p) if measure is None else measure} for p, q in pairs if q]


def altamira_cargo(operation: str, cell: str) -> list[dict]:
    product, _, quantity = clean(cell).rpartition("--")
    return cargo(operation, product, quantity)


# ---------- Altamira (Excel) ----------

def sheet_rows(data: bytes) -> list[tuple[int, dict[str, str]]]:
    """First sheet as (row number, {column letter: text}), with the standard library only."""
    z = zipfile.ZipFile(io.BytesIO(data))
    if sum(i.file_size for i in z.infolist()) > 60_000_000 or any("vbaProject" in n for n in z.namelist()):
        raise ValueError("unexpected Excel contents")
    parts = {n: z.read(n) for n in ("xl/sharedStrings.xml", "xl/worksheets/sheet1.xml")}
    if any(b"<!DOCTYPE" in p or b"<!ENTITY" in p for p in parts.values()):
        raise ValueError("unexpected Excel contents")
    n = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    strings = ["".join(t.text or "" for t in s.iter(n + "t")) for s in ET.fromstring(parts["xl/sharedStrings.xml"])]
    out = []
    for row in ET.fromstring(parts["xl/worksheets/sheet1.xml"]).iter(n + "row"):
        cells = {}
        for c in row:
            v = c.find(n + "v")
            if v is not None and v.text:
                text = clean(strings[int(v.text)] if c.get("t") == "s" else v.text)
                if text and not re.fullmatch(r"-+|#N/A", text):
                    cells[re.sub(r"\d", "", c.get("r"))] = text
        if cells:
            out.append((int(row.get("r")), cells))
    return out


def read_altamira(data: bytes, ports: dict) -> tuple[str, list[dict]]:
    """Ships at berth, at anchor, departed and scheduled. Old plans left at the bottom of the sheet come first."""
    rows, section, updated = sheet_rows(data), "", ""
    berth, gone, blocks, last = [], [], [], None
    for number, c in rows:
        head = key(c.get("A", ""))
        if not section and not updated:
            updated = excel_date(c.get("K"))
        if head.startswith("BM ATRACADOS"):
            section = "berth"
        elif head.startswith("FONDEOS"):
            section = "anchor"
        elif head == "FOLIO":
            section = "plan" if key(c.get("B", "")) == "OPERA" else section
        elif section == "berth" and c.get("D"):
            berth.append(call("ALTAMIRA", c["D"], "en puerto", c.get("E"), berth=excel_date(c.get("H")), origin=c.get("K"), dest=c.get("M"), ports=ports))
        elif section == "anchor" and c.get("K") and excel_date(c.get("N")):
            gone.append(call("ALTAMIRA", c["K"], "salió", left=excel_date(c["N"]), dest=c.get("L"), ports=ports))
        elif section == "plan" and c.get("D") and amount(c.get("A", "")) is not None:
            if last is None or number != last + 1:
                blocks.append([])
            last = number
            waiting = key(c.get("G", "")) == "FONDEADO"
            eta = excel_date(c.get("G")) or (updated if waiting else "")
            if eta:
                blocks[-1].append({"plan": len(blocks)} | call("ALTAMIRA", c["D"], "fondeado" if waiting else "programado", c.get("E"), date=eta, ports=ports,
                                       cargas=altamira_cargo("descarga", c.get("H")) + altamira_cargo("carga", c.get("J"))))
    if not updated or not blocks:
        raise ValueError("the Altamira schedule changed its layout")
    return updated, [x for b in reversed(blocks) for x in b] + berth + gone


# ---------- the two PDFs ----------

def pdf_words(data: bytes) -> list[list[tuple[float, float, str]]]:
    """Per page, the pieces of text as (x, y from the top, text)."""
    from pypdf import PdfReader

    if not data.startswith(b"%PDF"):
        raise ValueError("not a PDF")
    reader = PdfReader(io.BytesIO(data))
    if len(reader.pages) > 20:
        raise ValueError("too many pages")
    pages = []
    for page in reader.pages:
        words, top = [], float(page.mediabox.height)

        def visit(text, cm, tm, font, size):
            if text.strip():
                x, y = tm[4] * cm[0] + tm[5] * cm[2] + cm[4], tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                words.append((x, top - y, text.strip()))

        page.extract_text(visitor_text=visit)
        pages.append(words)
    return pages


def between(words, x0, x1, y0, y1) -> str:
    """Text of the cells in a column (x0..x1) and a band of lines (y0..y1), top to bottom."""
    found = [w for w in words if x0 <= w[0] < x1 and y0 <= w[1] < y1]
    return " ".join(w[2] for w in sorted(found, key=lambda w: (round(w[1]), w[0])))


def title_at(words, text: str) -> float:
    return next((y for _, y, t in words if key(t) == text), float("inf"))


MONTHS = ["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"]


def read_tuxpan(pages, ports: dict) -> tuple[str, list[dict]]:
    """The schedule gives tonnes but not whether they are loaded or unloaded, so the operation stays empty."""
    words, visits = pages[0], []
    m = re.search(r"EL DIA (\d+) DE ([A-Z]+) DE (\d{4}) A LAS (\d\d)(\d\d)", key(between(words, 340, 460, 70, 78)))
    if not m or m[2] not in MONTHS:
        raise ValueError("the Tuxpan schedule changed its layout")
    updated = iso(datetime(int(m[3]), MONTHS.index(m[2]) + 1, int(m[1]), int(m[4]), int(m[5])))
    anchored, planned = title_at(words, "BUQUES FONDEADOS"), title_at(words, "BUQUES PROGRAMADOS")
    if anchored == planned:
        raise ValueError("the Tuxpan schedule changed its layout")
    for x, y, text in words:
        date = written_date(text) if 188 <= x < 215 else ""
        kind = re.match(r"B/[TMR]\s+(.+)", between(words, 25, 80, y - 2, y + 2))  # tankers, cargo and car ships
        if not date or not kind:
            continue
        sizes = [w for w in sorted(words) if 455 <= w[0] < 499 and abs(w[1] - y) < 2 and amount(w[2]) is not None]
        product = between(words, 335, 384, y - 6, y + 2) or between(words, 408, 462, y - 6, y + 2)
        state = "programado" if y > planned else "fondeado" if y > anchored else "en puerto"
        visits.append(call("TUXPAN", kind[1], state, between(words, 118, 160, y - 2, y + 2), date=date,
                           origin=between(words, 219, 284, y - 2, y + 2), dest=between(words, 284, 335, y - 2, y + 2), ports=ports,
                           cargas=cargo("", product.replace("/", "y"), sizes[0][2] if sizes else "", "t")))
    return updated, [v for v in visits if v["cargas"]]


# Tampico: x of the ship's name, its flag, the date, and the cells of "descarga" and "carga" (tonnes, product, end)
BERTH = ((54, 125), (146, 180), (200, 235), (276, 307, 390), (374, 395, 464))
COMING = ((80, 145), (176, 208), (243, 280), (296, 320, 400), (404, 428, 505))
ANCHOR = ((49, 128), None, (209, 245), (268, 292, 395), (396, 420, 500))


def read_tampico(pages, ports: dict) -> tuple[str, list[dict]]:
    m = re.search(r"(\d\d/\d\d/\d{4}) (\d\d:\d\d)", between(pages[0], 300, 420, 50, 62))
    updated = written_date(f"{m[1]} {m[2]}") if m else ""
    if not updated or not any(key(t) == "BUQUES PROXIMOS A ARRIBAR" for p in pages for _, _, t in p):
        raise ValueError("the Tampico schedule changed its layout")
    visits, part = [], "berth"
    for words in pages:
        coming, anchor, gone = (title_at(words, f"BUQUES {t}") for t in ("PROXIMOS A ARRIBAR", "FONDEADOS", "ZARPADOS"))
        for x, y, text in sorted(words, key=lambda w: w[1]):
            part = "gone" if y > gone else "anchor" if y > anchor else "coming" if y > coming else part
            if not written_date(text):
                continue
            if part == "gone":
                if 236 <= x < 250:
                    visits.append(call("TAMPICO", between(words, -5, 84, y - 3, y + 3), "salió", between(words, 84, 195, y - 3, y + 3),
                                       left=written_date(text), ports=ports))
                continue
            name, flag, date, unload, load = {"berth": BERTH, "coming": COMING, "anchor": ANCHOR}[part]
            if not date[0] <= x < date[1]:
                continue
            cargas = []
            for operation, (a, b, c) in (("descarga", unload), ("carga", load)):
                size, product = between(words, a, b, y - 3, y + 11), between(words, b, c, y - 3, y + 11)
                cargas += cargo(operation, product, size, "t")
            where = between(words, 464, 523, y - 3, y + 3).split("/") if part == "berth" else []
            origin, dest = where if len(where) == 2 else ("", "")
            visits.append(call("TAMPICO", between(words, *name, y - 3, y + 11), {"berth": "en puerto", "coming": "programado", "anchor": "fondeado"}[part],
                               date="" if part == "berth" else written_date(text), berth=written_date(text) if part == "berth" else "",
                               origin=origin, dest=dest, ports=ports, cargas=cargas))
        part = "gone" if gone < float("inf") else part
    return updated, [v for v in visits if v["cargas"] or v["estado"] == "salió"]  # most boats there are tugs and barges without cargo


READERS = {"altamira": read_altamira, "tuxpan": lambda data, ports: read_tuxpan(pdf_words(data), ports),
           "tampico": lambda data, ports: read_tampico(pdf_words(data), ports)}


def read_apart(port: str, path: Path) -> tuple[str, list[dict]]:
    """Read a downloaded schedule in its own process, so that a broken or hostile file cannot hang or fill this one."""
    r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--read", port, str(path)], capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise ValueError((r.stderr.strip().splitlines() or ["could not read the schedule"])[-1][:200])
    updated, visits = json.loads(r.stdout)
    return updated, visits


def read_here(port: str, path: str) -> None:
    import resource

    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (1_000_000_000, 1_000_000_000))
    print(json.dumps(READERS[port](Path(path).read_bytes(), load_ports())))


# ---------- visits ----------

def call(port, ship, state, flag="", date="", berth="", left="", origin="", dest="", cargas=(), ports=None) -> dict:
    o, oc = place(origin, ports or {})
    d, dc = place(dest, ports or {})
    return {"puerto": port, "buque": clean(ship).upper(), "bandera": clean(flag).title(), "estado": state, "fecha": date or berth or left,
            "atraque": berth, "salida": left, "procedencia": o, "procedencia_pais": oc, "destino": d, "destino_pais": dc, "cargas": list(cargas)}


ORDER = {"programado": 0, "fondeado": 1, "en puerto": 2, "salió": 3}


def merge(old: list[dict], new: list[dict], seen: str) -> list[dict]:
    """Add visits, or update the same one (same ship and port, dates close together) without losing facts."""
    visits, touched = [dict(v) for v in old], {}
    for n in new:
        n = dict(n)
        plan = n.pop("plan", 0)
        if not n["fecha"] or when(n["fecha"]) < when(seen) - timedelta(days=OLD_DAYS):
            continue
        near = [v for v in visits if v["puerto"] == n["puerto"] and key(v["buque"]) == key(n["buque"])
                and abs(when(v["fecha"]) - when(n["fecha"])) <= timedelta(days=SAME_CALL_DAYS)]
        same = min(near, key=lambda v: abs(when(v["fecha"]) - when(n["fecha"])), default=None)
        if same is None:
            visits.append({**n, "primera_vez": seen, "ultima_vez": seen})
            touched[id(visits[-1])] = plan
            continue
        if n["cargas"]:
            # Two lines of one plan with the same ship are two cargos of one visit; a newer plan replaces the older one.
            again = touched.get(id(same)) == plan
            same["cargas"] = same["cargas"] + [c for c in n["cargas"] if c not in same["cargas"]] if again else n["cargas"]
            touched[id(same)] = plan
        for k in ("bandera", "atraque", "salida", "procedencia", "procedencia_pais", "destino", "destino_pais"):
            same[k] = n[k] or same[k]
        if ORDER[n["estado"]] >= ORDER[same["estado"]]:
            same["estado"] = n["estado"]
            same["fecha"] = same["salida"] if n["estado"] == "salió" and not same["atraque"] else same["atraque"] or n["fecha"]
        same["ultima_vez"] = max(same["ultima_vez"], seen)
    return drop_delayed(sorted(visits, key=lambda v: (v["fecha"], v["puerto"], v["buque"])))


def drop_delayed(visits: list[dict]) -> list[dict]:
    """A ship that never arrived and is planned again with the same cargo a few days later is one delayed visit."""
    out = []
    for v in visits:
        before = next((o for o in reversed(out) if (o["puerto"], key(o["buque"])) == (v["puerto"], key(v["buque"]))), None)
        if (before and before["estado"] == "programado" and v["cargas"] and before["cargas"] == v["cargas"]
                and when(v["fecha"]) - when(before["fecha"]) <= timedelta(days=SAME_CALL_DAYS + 2)):
            out.remove(before)
            v = {**v, "primera_vez": min(before["primera_vez"], v["primera_vez"])}
        out.append(v)
    return out


def load_prices() -> dict[tuple[str, str], float]:
    with (ROOT / "config" / "precios.csv").open(encoding="utf-8", newline="") as f:
        return {(key(p), r["operacion"]): float(r["usd"]) for r in csv.DictReader(f) for p in r["productos"].split("|")}


def value(c: dict, prices: dict) -> int | str:
    """Estimated dollars, rounded to thousands. '' when the product, its price or its unit is not known: never zero."""
    price = prices.get((key(c["producto"]), c["operacion"]))
    return round(price * c["cantidad"], -3) if price and c["unidad"] in ("t", "vehículos") else ""


def direction(v: dict, c: dict) -> str:
    """exportación / importación only when the other port is known to be abroad."""
    if "CABOTAJE" in key(c["producto"]):
        return "nacional"
    if c["operacion"] == "carga":
        return "exportación" if v["destino_pais"] not in ("", "MX") else "por confirmar"
    if c["operacion"] == "descarga":
        return "importación" if v["procedencia_pais"] not in ("", "MX") else "por confirmar"
    return "por confirmar"


def table(visits: list[dict]) -> list[dict]:
    prices = load_prices()
    blank = {"operacion": "", "producto": "", "cantidad": "", "unidad": ""}
    return [{**{k: v[k] for k in FIELDS if k in v}, **c, "sentido": direction(v, c) if v["cargas"] else "",
             "valor_usd": value(c, prices) if v["cargas"] else "",
             "nota": "cantidad por revisar" if c["unidad"] == "contenedores" and c["cantidad"] > MAX_CONTAINERS else ""}
            for v in visits for c in (v["cargas"] or [blank])]


def past_plans(visits: list[dict], sources: dict) -> list[dict]:
    """A plan whose date passed without the port showing the ship is marked, so it is not read as a fact."""
    out = []
    for v in visits:
        published = sources.get(v["puerto"].lower(), {}).get("publicado")
        late = v["estado"] == "programado" and published and when(v["fecha"]) < when(published) - timedelta(days=3)
        out.append({**v, "estado": "sin confirmar"} if late else v)
    return out


# ---------- network and files ----------

def fetch(url: str, limit: int = MAX_BYTES) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data, size = r.read(limit + 1), r.headers.get("Content-Length")
            if len(data) > limit:
                raise ValueError("file too large")
            if size and len(data) != int(size):  # the connection was cut; read() does not say so
                raise OSError(f"incomplete download, {len(data)} of {size} bytes")
            return data
        except (OSError, http.client.HTTPException):
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def whole(data: bytes, suffix: str) -> bool:
    """A schedule that arrived complete. Altamira's server sometimes stops halfway without giving the size."""
    return zipfile.is_zipfile(io.BytesIO(data)) if suffix == ".xlsx" else data.startswith(b"%PDF") and b"%%EOF" in data[-2048:]


def schedule(get, url: str, suffix: str) -> bytes:
    for attempt in range(5):
        data = get(url)
        if whole(data, suffix):
            return data
        if re.match(rb"\s*<", data):  # a web page, perhaps a block: do not insist, say what it is
            text = re.sub(r"(?s)<(script|style).*?</\1>|<[^>]+>", " ", data.decode("utf-8", "replace"))
            raise ValueError(f"the port sent a web page: {clean(text)[:120]}")
        time.sleep(10 * (attempt + 1))
    raise ValueError(f"the port sent {len(data)} bytes that are not a complete file")


def tuxpan_url(get) -> str:
    """The weekly PDF changes its address; take the one the port's page links as the weekly schedule."""
    page = get(TUXPAN_PAGE).decode("utf-8", "replace")
    for href, label in re.findall(r'(?s)<a[^>]+href="([^"]+\.pdf)"[^>]*>(.*?)</a>', page):
        if "SEMANAL" in key(re.sub(r"<[^>]+>", " ", label)):
            url = urllib.parse.urljoin(TUXPAN_PAGE, href)
            if urllib.parse.urlsplit(url)[:2] == ("https", "puertotuxpan.com.mx"):
                return url
    raise ValueError("no weekly schedule on the Tuxpan page")


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def page_data(visits: list[dict], sources: dict, now: str) -> dict:
    recent = [v for v in visits if when(v["fecha"]) > when(now) - timedelta(days=400)]
    used = {c for v in recent for c in (v["procedencia"], v["destino"], v["puerto"].title())}
    places = {p["ciudad"]: {"pais": p["pais"], "lat": float(p["lat"]), "lon": float(p["lon"])} for p in load_ports().values() if p["ciudad"] in used}
    return {"actualizado": now, "fuentes": sources, "lugares": places, "filas": table(past_plans(recent, sources))}


SOURCES = {"altamira": (lambda get: "https://puertoaltamira.com.mx/upl/sec/PROGRAMACION.xlsx", ".xlsx"),
           "tuxpan": (tuxpan_url, ".pdf"),
           "tampico": (lambda get: "http://consultarf.puertodetampico.com.mx/buques/rpProgBuq.pdf", ".pdf")}  # has no https


def run(out: Path, get=fetch) -> list[str]:
    """One pass. Returns the problems; a port that fails keeps its old rows."""
    now, problems = iso(datetime.now(LOCAL)), []
    state_file = out / "estado.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {"visitas": [], "fuentes": {}}
    visits = state["visitas"]
    for port, (address, suffix) in SOURCES.items():
        info = state["fuentes"].setdefault(port, {"publicado": "", "revisado": "", "sha256": "", "problema": ""})
        try:
            data = schedule(get, address(get), suffix)
            digest = hashlib.sha256(data).hexdigest()
            if digest != info["sha256"] or info["problema"]:
                with tempfile.TemporaryDirectory() as d:
                    download = Path(d) / f"programa{suffix}"
                    download.write_bytes(data)
                    updated, new = read_apart(port, download)
                visits = merge(visits, new, updated)
                info.update(publicado=updated, sha256=digest)
            info.update(revisado=now, problema="")
        except Exception as e:  # one port must not stop the others
            info["problema"] = f"{type(e).__name__}: {e}"[:200]
            problems.append(f"{port}: {info['problema']}")
    text = io.StringIO()
    w = csv.DictWriter(text, FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(table(past_plans(visits, state["fuentes"])))
    write(out / "barcos.csv", text.getvalue().encode())
    write(out / "barcos.json", json.dumps(page_data(visits, state["fuentes"], now), ensure_ascii=False).encode())
    write(state_file, json.dumps({"visitas": visits, "fuentes": state["fuentes"]}, ensure_ascii=False, indent=0).encode())
    print(f"{now} visits {len(visits)}" + (f" | problems: {'; '.join(problems)}" if problems else ""))
    return problems


if __name__ == "__main__":
    if sys.argv[1:2] == ["--read"]:
        read_here(*sys.argv[2:4])
    elif len(sys.argv) == 2:
        sys.exit(1 if run(Path(sys.argv[1])) else 0)
    else:
        sys.exit(__doc__)

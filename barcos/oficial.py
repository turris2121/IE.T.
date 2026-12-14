"""Official sea trade of every Mexican port, in tonnes: SEMAR, Dirección General de Puertos, monthly report (PDF).

  python3 barcos/oficial.py OUT     looks for a new report and updates OUT/oficial.json and OUT/oficial.csv

"Exportación" and "importación" here are trade with other countries (altura). Each report gives January to its
month, for that year and the year before, by port and kind of cargo. It comes out about six weeks later.
A report is used only if its columns add up to its own totals.
"""

from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from boats import LOCAL, MONTHS, fetch, iso, key, write  # noqa: E402

PAGE = "https://www.gob.mx/asuntosmaritimosyportuarios/es/acciones-y-programas/direccion-general-de-puertos-345903"
REPORT = re.compile(r'href="(https://www\.gob\.mx/cms/uploads/attachment/file/(\d+)/(\d{1,2})_[A-Z_]+_?(\d\d)\.pdf)"', re.I)
KINDS = ["general", "contenedores", "agricola", "mineral", "petroleo", "otros_fluidos"]
LIMIT = 25_000_000
NUMBER = re.compile(r"\(?\d[\d,]*\.\d+\)?|N/C|\d{1,3}(?:,\d{3})+|\d+|-(?=\s|$)")


def newest(page: str) -> str:
    """Address of the newest report linked on the page, e.g. .../1116939/10_OCT_26.pdf"""
    found = [(int(m[4]), int(m[3]), int(m[2]), m[1]) for m in REPORT.finditer(page) if 1 <= int(m[3]) <= 12]
    if not found:
        raise ValueError("no monthly report on the official page")
    return max(found)[3]


def row(line: str) -> tuple[str, list[int]] | None:
    """('MANZANILLO, COL.', [2025, 2026, 2025, 2026...]) without the column of changes in percent."""
    m = re.match(r"\s*([A-ZÁÉÍÓÚÑ][^\d]*?)(?:\s{2,})(?=[\d(-])", line)
    if not m:
        return None
    cells = [c for c in NUMBER.findall(line[m.end():]) if "." not in c and c != "N/C"]
    return re.sub(r"\s+", " ", m[1]).strip(), [0 if c == "-" else int(c.replace(",", "")) for c in cells]


def read_table(text: str) -> tuple[str, list[dict]]:
    """One page 'EXPORTACION POR TIPO DE CARGA' -> (last month, rows per port and year), checked against its totals."""
    month = re.search(r"enero(?:\s*[–-]\s*([a-z]+))?\s*\n", text, re.I)
    years = re.search(r"\b(20\d\d)\s+(20\d\d)\b", text)
    if not month or not years or int(years[2]) != int(years[1]) + 1:
        raise ValueError("the official report changed its layout")
    last = MONTHS.index(key(month[1] or "enero")) + 1
    sums, ports = {}, {}
    for line in text.splitlines():
        r = row(line)
        if not r or len(r[1]) != 14:
            continue
        name, n = r
        for i in (0, 1):
            if sum(n[i:12:2]) != n[12 + i] and name != "TOTAL":
                raise ValueError(f"the official report does not add up: {name}")
        (sums if name in ("PACIFICO", "GOLFO - CARIBE", "TOTAL") else ports)[name] = n
    for coast in ("PACIFICO", "GOLFO - CARIBE", "TOTAL"):
        if coast not in sums:
            raise ValueError("the official report changed its layout")
    for i in range(14):
        a = sum(n[i] for n in ports.values())
        if not a == sums["PACIFICO"][i] + sums["GOLFO - CARIBE"][i] == sums["TOTAL"][i]:
            raise ValueError("the ports do not add up to the official total")
    rows = [{"puerto": p, "anio": int(years[1 + i]), **dict(zip(KINDS, n[i:12:2])), "total": n[12 + i]}
            for p, n in ports.items() for i in (0, 1)]
    return f"{years[2]}-{last:02d}", [r for r in rows if r["total"]]


def read_report(pages: list[str]) -> tuple[str, list[dict]]:
    months, out = set(), []
    for flow, title in (("exportacion", "EXPORTACION POR TIPO DE CARGA"), ("importacion", "IMPORTACION POR TIPO DE CARGA")):
        found = [p for p in pages if any(key(line) == title for line in p.splitlines())]
        if len(found) != 1:
            raise ValueError("the official report changed its layout")
        month, rows = read_table(found[0])
        months.add(month)
        out += [{"flujo": flow, **r} for r in rows]
    if len(months) != 1:
        raise ValueError("the official report mixes months")
    return months.pop(), out


def read_here(path: str) -> None:
    import resource

    from pypdf import PdfReader
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (1_500_000_000, 1_500_000_000))
    data = Path(path).read_bytes()
    if not data.startswith(b"%PDF"):
        raise ValueError("not a PDF")
    reader = PdfReader(io.BytesIO(data))
    if len(reader.pages) > 120:
        raise ValueError("too many pages")
    pages = [p.extract_text(extraction_mode="layout") for p in reader.pages[:25]]  # the two tables are in the first ten
    print(json.dumps(read_report(pages)))


def read_apart(path: Path) -> tuple[str, list[dict]]:
    r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--read", str(path)], capture_output=True, text=True, timeout=240)
    if r.returncode:
        raise ValueError((r.stderr.strip().splitlines() or ["could not read the report"])[-1][:200])
    return tuple(json.loads(r.stdout))


def run(out: Path, get=fetch, read=read_apart) -> list[str]:
    now, file = iso(datetime.now(LOCAL)), out / "oficial.json"
    state = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {"hasta": "", "url": "", "filas": [], "informes": {}}
    try:
        url = newest(get(PAGE).decode("utf-8", "replace"))
        if url != state["url"]:
            with tempfile.TemporaryDirectory() as d:
                download = Path(d) / "informe.pdf"
                download.write_bytes(get(url, LIMIT))
                month, rows = read(download)
            if month >= state["hasta"]:
                state.update(hasta=month, url=url, filas=rows)
                # Totals of each report, to see month by month as they come out
                state["informes"][month] = {f: {k: sum(r[k] for r in rows if r["flujo"] == f and r["anio"] == int(month[:4])) for k in [*KINDS, "total"]}
                                            for f in ("exportacion", "importacion")}
        state.update(revisado=now, problema="")
    except Exception as e:  # keep the last good report
        state["problema"] = f"{type(e).__name__}: {e}"[:200]
    text = io.StringIO()
    w = csv.DictWriter(text, ["flujo", "puerto", "anio", *KINDS, "total"], lineterminator="\n")
    w.writeheader()
    w.writerows(state["filas"])
    write(out / "oficial.csv", text.getvalue().encode())
    write(file, json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode())
    print(f"{now} official report up to {state['hasta'] or 'none'}, {len(state['filas'])} rows" + (f" | problem: {state['problema']}" if state["problema"] else ""))
    return [state["problema"]] if state["problema"] else []


if __name__ == "__main__":
    if sys.argv[1:2] == ["--read"]:
        read_here(sys.argv[2])
    elif len(sys.argv) == 2:
        sys.exit(1 if run(Path(sys.argv[1])) else 0)
    else:
        sys.exit(__doc__)

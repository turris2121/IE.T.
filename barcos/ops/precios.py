"""Writes config/precios.csv: Mexico's average price per tonne or per car, from UN Comtrade. Run by hand once a year.

  python3 barcos/ops/precios.py 2025

Price = value / weight (or / cars) of all Mexico's trade in that customs code that year, by any transport.
Only products whose customs code is narrow enough are here. The rest have no price on purpose.
"""
import csv
import json
import sys
import time
import urllib.request
from pathlib import Path

CARS = "870321 870322 870323 870324 870331 870332 870333 870340 870350 870360 870370 870380 870390"
# products as the schedules write them | customs codes | X export, M import | note
LIST = [
    ("Fluorita", "252921 252922", "X", ""),
    ("Combustoleo pesado", "271019", "X", "código que mezcla combustóleo y otros petrolíferos no ligeros"),
    ("Cemento gris", "252329", "X", ""),
    ("Silicomanganeso", "720230", "X", ""),
    ("Automoviles", CARS, "X", "por vehículo"),
    ("Automoviles", CARS, "M", "por vehículo"),
    ("Maiz amarillo", "100590", "M", ""),
    ("Paraxileno", "290243", "M", ""),
    ("Monomero de estireno", "290250", "M", ""),
    ("Cloruro de vinilo|Cloruro de vinilo (vcm)", "290321", "M", ""),
    ("M.t.b.e.", "290919", "M", "código de éteres, en su mayoría MTBE"),
    ("Propileno", "290122", "M", ""),
    ("Mono etil glicol|Meg|Ethylene glycol", "290531", "M", ""),
    ("Petcoke", "271311", "M", "sin calcinar"),
    ("Chatarra", "720449", "M", ""),
    ("Metanol", "290511", "M", ""),
    ("Acetona", "291411", "M", ""),
    ("Xileno", "290244", "M", "mezcla de xilenos"),
    ("Tolueno", "290230", "M", ""),
    ("Acrilonitrilo", "292610", "M", ""),
    ("Etileno", "290121", "M", ""),
    ("Acido acetico", "291521", "M", ""),
    ("Asfalto", "271320", "M", ""),
    ("Alcohol isopropilico|Alcohol isopropilico (ipa)", "290512", "M", "incluye alcohol propílico"),
    ("Turbosina|Diesel", "271019", "M", "código que mezcla diésel, turbosina y otros"),
]


def ask(flow, codes, year):
    url = ("https://comtradeapi.un.org/public/v1/preview/C/A/HS?reporterCode=484&partnerCode=0&partner2Code=0&motCode=0&customsCode=C00"
           f"&period={year}&flowCode={flow}&cmdCode={','.join(codes)}")
    for attempt in range(8):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
                return {x["cmdCode"]: x for x in json.load(r)["data"]}
        except OSError:
            time.sleep(8)
    raise SystemExit("UN Comtrade does not answer")


year, got = sys.argv[1], {}
for flow in "XM":
    codes = sorted({c for _, cs, f, _ in LIST if f == flow for c in cs.split()})
    for i in range(0, len(codes), 12):
        got.update({(flow, k): v for k, v in ask(flow, codes[i:i + 12], year).items()})
        time.sleep(3)
with (Path(__file__).resolve().parents[1] / "config" / "precios.csv").open("w", encoding="utf-8", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["productos", "operacion", "usd", "por", "anio", "codigos_hs", "nota"])
    for names, codes, flow, note in LIST:
        cars = codes == CARS
        use = [r for c in codes.split() if (r := got.get((flow, c)))
               and (r["qty"] and r["qtyUnitCode"] == 5 and not r["isQtyEstimated"] if cars else r["netWgt"] and not r["isNetWgtEstimated"])]
        if not use:
            print("no reported weight:", names)
            continue
        price = sum(r["primaryValue"] for r in use) / (sum(r["qty"] for r in use) if cars else sum(r["netWgt"] for r in use) / 1000)
        w.writerow([names, "carga" if flow == "X" else "descarga", round(price, -2 if cars else 0), "vehículo" if cars else "t", year,
                    "8703" if cars else codes, note])

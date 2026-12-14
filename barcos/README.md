# Barcos de carga

What Mexico sends and receives by sea, for [barcos.html](https://turris2121.github.io/IE.T./barcos.html). GitHub runs it once a day; no key is needed.

| Program | Source | Gives | Delay |
|---|---|---|---|
| `oficial.py` | SEMAR monthly report (PDF) | Official tonnes to and from other countries, by port and kind of cargo | About six weeks |
| `portwatch.py` | IMF PortWatch | Recent change, months since 2019, usual routes of each port | About ten days |
| `boats.py` | Schedules of Altamira, Tuxpan and Tampico | Ships, products, planned amounts, estimated value | Days |
| W.E.D. (`scripts/seaimports.py` there) | US Census Bureau | Check: value and weight of what reached the US from Mexico by ship | About six weeks |

The results are in the branch [`barcos-datos`](../../../tree/barcos-datos). A source that fails keeps its old data, the page says so, and the run is marked as failed.

## Read this before using the numbers
- **The official figure is the level.** PortWatch is only a signal of change: for January to October 2026 it gives Manzanillo 3 times the official exports and Altamira 0.4 times. It also counts cargo between Mexican ports. The page shows the comparison per port.
- **Countries are an estimate**: official tonnes of each port, shared out by where its ships usually went in 2019-2024. It is the next port, not the final destination. About a quarter of the exports have no known route.
- **Value is an estimate**: planned amount x Mexico's average price for that product (`config/precios.csv`). No price means "sin estimar", never zero.
- Official reports are used only if their ports add up exactly to their own totals.

## Upkeep
- Once a year: `python3 barcos/ops/precios.py 2026` writes the new average prices.
- The lines on the globe are drawn by `barcos/ops/rutas.py` into `rutas-mar.js`: the shortest way by water, not real tracks. Run it again if PortWatch changes its usual routes.
- A port without a nice name or place on the globe: add it to `config/puertos.csv`.
- Tests: `python3 -m unittest discover barcos/tests`

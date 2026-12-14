# Aviones de carga

Cargo planes that leave Mexico for another country: how much each aircraft model can hold and where it lands.
GitHub runs the checker every 5 minutes, without stopping: each run lasts about 5 and a half hours and starts the next one. The map is at https://turris2121.github.io/IE.T./aviones.html

This is a personal, non-commercial project. It is not an official count.

## How a flight is checked
Three live sources are asked: adsb.fi every 5 minutes, OpenSky every 15 (no account) and adsb.lol every 45 (without a key). Each flight gets a status (`revision`):

| Status | Meaning |
|---|---|
| `verificado` | both sources saw the flight and its landing abroad was seen |
| `una fuente` | its landing abroad was seen, but by one source only |
| `en curso` | it left less than 20 hours ago and its landing has not been seen yet |
| `por revisar` | something is missing or does not match; `motivo` says what |

Not counted: `destino_estado` = `por ver` (it may be a domestic flight) and `origen_estado` = `posible` (nobody heard the takeoff; it may
only have flown over Mexico).

## Is the list complete?
Every night `archive.py` reads adsb.lol's whole archive of the day before (every aircraft it heard, about 3.4 GB, checked against its
SHA-256) and adds the flights that the live runs missed. `dias_completos` in `aviones.json` keeps the result of each day (UTC):
`salidas` = flights that left Mexico in the full day, `ya_estaban` = how many of them the live runs already had.
This finds flights missed because of timing. It cannot find planes that no adsb.lol receiver heard; adsb.fi and OpenSky help with those.

## Limits
- Planes that no receiver hears are missed by both sources. Both depend on volunteers, and the Yucatán peninsula has few receivers.
- Capacity (`m3`, `toneladas`) is the most the model can hold, not what is on board.
- The destination is the last landing seen, not where the goods end up. `sigue_a` is where that flight number normally goes next.
- Passenger flights are counted apart, once a day, in `pasajeros.json`: routes by airport pair and model. `config/belly.toml` has the cargo space
  left in their belly with every seat taken. Narrow-body planes have no figure with the same method, so their flights are counted without capacity.
- Capacity is never what was exported. It is only what fits.
- GitHub can start a run late or skip it. Each adsb.lol track covers about one day, so a short delay loses little.

## Files
- `flights.py`: the checker. Python 3.11 or newer, no other packages. Run: `python3 flights.py data`
- `archive.py`: the full-day check
- `config/`: airlines, freighter capacities (with sources) and airports
- `ops/vivo.sh`: the live loop; `ops/run.sh`: adds a full day; `ops/guardar.sh`: saves in the `aviones-datos` branch; `../.github/workflows/aviones-*.yml`
- To stop it: Actions > Aviones en vivo > Disable workflow, and cancel the run in progress
- Branch [`aviones-datos`](../../tree/aviones-datos): `departures.csv` (one row per flight), `aviones.json` (for the map), `sin_clasificar.csv`
  (airlines to review) and `state.json`. One commit per day.
- Tests: `python3 -m unittest discover tests`

The secret `ADSB_LOL_KEY` (Settings > Secrets and variables > Actions) holds a free adsb.lol key. Without it the checker asks
adsb.lol less often and some requests may be refused, because GitHub's addresses are shared.

## Sources
- Full days: [adsblol/globe_history_2026](https://github.com/adsblol/globe_history_2026) (ODbL)
- Flights: [adsb.lol](https://www.adsb.lol) ([ODbL](https://opendatacommons.org/licenses/odbl/1-0/)) [adsb.fi](https://adsb.fi) and [The OpenSky Network](https://opensky-network.org) (personal, non-commercial use only)
- Airports: [OurAirports](https://ourairports.com/data/) (public domain)
- Airline codes and usual routes: [Virtual Radar Server standing data](https://github.com/vradarserver/standing-data) (CC0)

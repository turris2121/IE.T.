# Puertos fronterizos de México

Live page: https://turris2121.github.io/IE.T./

- Map of the 61 crossings, with camera links for trucks going to the US and to Mexico. Cameras marked "por confirmar" or "?" have not been checked yet.
- The same map has the 10 crossings with Guatemala and Belize (S1 to S10). Only a strip along each border is drawn. The trade values there are for 2025 and all transport; no monthly truck count was found for that border.
- "Trenes": trains entering the US at the 8 rail crossings, per month. The page reads them from BTS when it opens; `trenes.json` is a saved copy in case BTS does not answer.
- "Aviones de carga": cargo planes leaving Mexico, checked every 5 minutes by [aviones/](aviones/). The flight list is in the branch [`aviones-datos`](../../tree/aviones-datos).
- "Barcos de carga": what leaves and enters Mexico by sea, updated once a day by [barcos/](barcos/). The data is in the branch [`barcos-datos`](../../tree/barcos-datos).
- [LISTA.md](LISTA.md): the list of crossings with links. [cruces.pdf](cruces.pdf): printable map (older, full map; trucks to the US only).

This is a copy of the pages. It is not an official CILA, CBP or government map.

## Sources
- Numbers, names and status: CILA/IBWC, "Puertos Fronterizos México-Estados Unidos", March 2024.
- Guatemala and Belize: crossings from [SRE](https://www.gob.mx/sre/acciones-y-programas/cruces-fronterizos-entre-mexico-y-guatemala), export hours from RGCE 2026 (Anexo 4), trade from [Banxico](https://www.banxico.org.mx/SieInternet/consultarDirectorioInternetAction.do?accion=consultarCuadroAnalitico&idCuadro=CA7&sector=1&locale=es) and the [WTO](https://ttd.wto.org/en/profiles/belize), trucks in 2018 from [AMF](https://amf.org.mx/wp-content/uploads/2026/02/GUATEMALA.pdf).
- Trucks per month: BTS Border Crossing/Entry Data; bridge shares: TxDOT HB 4422 study.
- Hours and lanes: CBP Border Wait Times and the National Park Service.
- Crossing notes: [Wikipedia](https://en.wikipedia.org/wiki/List_of_Mexico%E2%80%93United_States_border_crossings) (CC BY-SA 4.0).
- Crossing locations and border line: © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL).
- Aerial photos: USGS The National Map. Coast, states and rivers: Natural Earth. Both public domain.
- Flights: [adsb.lol](https://www.adsb.lol) ([ODbL](https://opendatacommons.org/licenses/odbl/1-0/)), compared with [adsb.fi](https://adsb.fi) and [The OpenSky Network](https://opensky-network.org) (personal, non-commercial use). Airports: OurAirports.
- Sea trade: official tonnes from SEMAR, Dirección General de Puertos. Recent signal and usual routes: International Monetary Fund, [PortWatch](https://portwatch.imf.org/), added up here. Average prices: UN Comtrade, calculated here. Ships: schedules of the ports of Altamira, Tuxpan and Tampico. See [barcos/README.md](barcos/README.md).

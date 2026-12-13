# EV Infra Map India — Scalability Roadmap (D8)

## 1. State-Agnostic Pipeline Design
Every script in `pipeline/` reads state bounding boxes, district targets, vehicle-class shares, and policy norms from `config/parameters.yaml` (`--state <state_key>`). Replicating the full end-to-end pipeline from Maharashtra to Karnataka required only adding the `karnataka` entry in `config/parameters.yaml`, its RTO/ADM2 mapping, and running `01_ingest_chargers` through `09_site_optimiser`.

## 2. Scaling to All 36 States & Union Territories
1. **Batch Ingestion:** Parameterize `01_ingest_chargers.py` across all India ADM1 state bounding boxes and parse the complete `EV_PCS_Data_29277.pdf` (`1,159` pages) once into a national MHI GeoParquet table.
2. **RTO-to-District Master Registry:** Extend `01c_vahan_rto_to_district.py` using `EV_OOP_Project/Know Your RTO.pdf` (`669` pages of official RTO codes and district mappings across India) + `LightGBM` dasymetric disaggregation using WorldPop `100 m` and VIIRS night-lights rasters.
3. **Managed Spatial Database & Vector Tiles:** Move from local GeoParquet files (`data/processed/`) to managed **PostGIS + pg_tileserv / Martin** vector tiles so H3 res-8 national grids (`~4.5M` cells across India) stream smoothly in MapLibre GL without downloading multi-megabyte GeoJSONs.
4. **Automated Refresh Cadence:**
   - **Weekly:** OCM + OSM Overpass incremental charger ingestion + entity resolution.
   - **Monthly:** VAHAN registration refresh + rolling diffusion curve recalibration.
   - **Policy Events:** One-line updates to `config/parameters.yaml` whenever MoP / BEE / PM E-DRIVE norms tighten.
5. **Future Integrations:**
   - **National Unified EV Charging Hub (NUECH)** live OCPP availability feeds (replacing static 18% non-operational discount with observed uptime).
   - **Battery Swapping Layer** for E2W/E3W commercial fleets.
   - **DISCOM Feeder Capacity Feeds & Ward-Level ULB Views** replacing synthetic substation-distance proxies with real transformer headroom.

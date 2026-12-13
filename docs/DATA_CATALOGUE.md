# EV Infra Map India — Data Catalogue (Auto-Generated)

All sources, retrieval dates, licences, versions, and documented fallbacks.
Synthetic or modelled values carry explicit `data_origin` tags and are never mixed silently with observed records.

| Dataset | Source / URL | Granularity | Count & Status (MH / KA) | Licence & Version | Fallback Used (if offline/unavailable) |
| --- | --- | --- | --- | --- | --- |
| EV registrations (MH) | VAHAN Dashboard (MoRTH / Parivahan) | 58 RTOs → 35 districts | `682,537` EVs (`observed`) | Public govt data (`2026-12-07`) | District class mix (`e2w..egoods`) uses bounded non-charger RAS covariate model (`modelled`) |
| EV registrations (KA transfer) | VAHAN / JMK Research state profile | 29 ADM2 districts | `860,000` EVs (`modelled`) | Public reports (`2026-12-09`) | Area/hub ADM2 disaggregation + bounded class mix (`modelled`) |
| Open Charge Map (OCM v3) | `https://api.openchargemap.io/v3/poi/` | station | MH: 167 (observed_cached_or_live) / KA: 0 (unavailable_no_ocm_key_or_offline) | CC BY 4.0 | Cached parquet / MHI consolidated PDF fallback |
| OpenStreetMap Overpass | `https://overpass-api.de/api/interpreter` | station | MH: 91 (observed_cached_or_live) / KA: 93 (observed_cached_or_live) | ODbL | Cached parquet / MHI consolidated PDF fallback |
| Official MHI / BEE Consolidated List (EV_PCS_Data_29277.pdf) | `EV_OOP_Project/EV_PCS_Data_29277.pdf` | station / connector | MH: 4,177 (observed_pdf) / KA: 6,141 (observed_pdf) | Public Govt PDF | Cached parquet / MHI consolidated PDF fallback |
| BEE EV Yatra Portal | `https://evyatra.beeindia.gov.in/` | station | MH: 0 (unavailable_offline_fallback_mhi_pdf) / KA: 0 (unavailable_offline_fallback_mhi_pdf) | Public Govt Portal (MoP/BEE) | Cached parquet / MHI consolidated PDF fallback |
| data.gov.in EV PCS Open Data API | `https://www.data.gov.in/` | station | MH: 0 (unavailable_no_api_key_fallback_mhi) / KA: 0 (unavailable_no_api_key_fallback_mhi) | NDSAP Open Govt Data | Cached parquet / MHI consolidated PDF fallback |
| BHEL EV Charging Network List | `https://www.bhel.com/` | station | MH: 0 (unavailable_offline_fallback_mhi_psu) / KA: 0 (unavailable_offline_fallback_mhi_psu) | Public PSU Disclosure | Cached parquet / MHI consolidated PDF fallback |
| Tata EZ Charge Benchmark | `tata_ev_stations.csv` | 2,573 India rows (`248` MH public) | Isolated validation benchmark | Validation only (`2026-12-07`) | Isolated validation layer — never merged into master |
| Admin boundaries | geoBoundaries India ADM2 | District polygons (MH 35, KA 29) | Single vintage across all joins | Open (`CC BY 4.0`) | Stored in `data/raw/geoBoundaries-IND-ADM2_simplified.geojson` |
| National Highways (Corridors) | OSM Overpass / MoRTH-NHAI | 15 MH + 10 KA NH/NE routes | `856` MH / `659` KA audited segments | ODbL / Public | MoRTH/NHAI NH alignment waypoints (`modelled`) when Overpass is unreachable |
| Urban extent & Grid readiness | GHSL / WorldCover / OSM substations | District & H3 res-8/res-7 | `13,205` MH / `10,725` KA cells | Modelled / Synthetic | Urban extent area proxy (`modelled`) & substation-distance proxy (`synthetic`) |
| Policy & energy parameters | MoP (2022 & 2024), BEE, PM E-DRIVE | Versioned YAML | `config/parameters.yaml` | Public (`v1.0.0`) | Auto-exported to `docs/PARAMETERS.md` |

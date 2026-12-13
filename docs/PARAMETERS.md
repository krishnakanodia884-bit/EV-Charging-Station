# EV Infra Map India — Parameter Table (Auto-Generated)

- **Schema Version:** `1.0.0`
- **Updated:** `2026-12-09`

## Policy Norms

| Norm | Urban Grid (km) | Corridor Spacing (km) | HDV Corridor (km) | H3 Res | Source | Origin |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| `mop_2022` | 3.0x3.0 | 25.0 | 100.0 | 7 | Ministry of Power Revised Consolidated Guidelines, 14 Jan 2022 | `observed` |
| `mop_2024` | 1.0x1.0 | 20.0 | 100.0 | 8 | Ministry of Power / BEE Revised Guidelines, June 2024 | `observed` |

## Vehicle Class Energy & PCDE Parameters

| Class | Label | MH Share | KA Share | Daily kWh | Public Share | Charger kW | Hours/Day | Target Util | Origin |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `e2w` | Electric 2-Wheeler | 0.62 | 0.64 | 2.0 | 0.15 | 3.3 | 12.0 | 0.35 | `assumed` |
| `e3w` | Electric 3-Wheeler | 0.135 | 0.115 | 6.5 | 0.35 | 7.4 | 12.0 | 0.4 | `assumed` |
| `e4w_personal` | Electric 4-Wheeler (Personal) | 0.185 | 0.18 | 8.5 | 0.3 | 22.0 | 12.0 | 0.4 | `assumed` |
| `e4w_fleet` | Electric 4-Wheeler (Fleet / Cab) | 0.04 | 0.045 | 28.0 | 0.75 | 50.0 | 14.0 | 0.45 | `assumed` |
| `ebus` | Electric Bus | 0.005 | 0.007 | 160.0 | 0.85 | 120.0 | 12.0 | 0.5 | `assumed` |
| `egoods` | Electric Goods / LCV | 0.015 | 0.013 | 22.0 | 0.55 | 30.0 | 12.0 | 0.4 | `assumed` |

## Forecast Scenarios

| Scenario | Label | Saturation K Mult | Logistic Rate r | Policy Uplift |
| --- | --- | ---: | ---: | ---: |
| `conservative` | Conservative | 3.4 | 0.42 | 0.9 |
| `baseline` | Baseline | 4.8 | 0.52 | 1.0 |
| `accelerated` | Accelerated (PM E-DRIVE) | 6.5 | 0.62 | 1.15 |

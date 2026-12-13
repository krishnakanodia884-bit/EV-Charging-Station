"""Generate docs/PARAMETERS.md directly from config/parameters.yaml."""

from __future__ import annotations

from pipeline.config import DOCS_DIR, load_parameters


def main() -> None:
    p = load_parameters()
    lines = [
        "# EV Infra Map India — Parameter Table (Auto-Generated)",
        "",
        f"- **Schema Version:** `{p['meta']['schema_version']}`",
        f"- **Updated:** `{p['meta']['updated_at']}`",
        "",
        "## Policy Norms",
        "",
        "| Norm | Urban Grid (km) | Corridor Spacing (km) | HDV Corridor (km) | H3 Res | Source | Origin |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    for k, v in p["norms"].items():
        lines.append(
            f"| `{k}` | {v['urban_grid_km']}x{v['urban_grid_km']} | {v['corridor_spacing_km']} | "
            f"{v['hdv_corridor_spacing_km']} | {v['h3_resolution']} | {v['source']} | `{v['data_origin']}` |"
        )
    lines.extend([
        "",
        "## Vehicle Class Energy & PCDE Parameters",
        "",
        "| Class | Label | MH Share | KA Share | Daily kWh | Public Share | Charger kW | Hours/Day | Target Util | Origin |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ])
    for k, v in p["vehicle_classes"]["classes"].items():
        lines.append(
            f"| `{k}` | {v['label']} | {v['fleet_share_mh']} | {v['fleet_share_ka']} | {v['daily_energy_kwh']} | "
            f"{v['public_charging_share']} | {v['charger_power_kw']} | {v['usable_hours']} | {v['target_utilisation']} | `{v['data_origin']}` |"
        )
    lines.extend([
        "",
        "## Forecast Scenarios",
        "",
        "| Scenario | Label | Saturation K Mult | Logistic Rate r | Policy Uplift |",
        "| --- | --- | ---: | ---: | ---: |",
    ])
    for k, v in p["forecast"]["scenarios"].items():
        lines.append(f"| `{k}` | {v['label']} | {v['saturation_k_mult']} | {v['logistic_r']} | {v['policy_uplift']} |")

    out = DOCS_DIR / "PARAMETERS.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"Generated {out}")


if __name__ == "__main__":
    main()

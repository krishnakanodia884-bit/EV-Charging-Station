"""
Step 07: EV Stock Forecasting to FY2030 (Diffusion Curves + ETS Baseline & Honest Backtest).

Fits Logistic, Gompertz, and Bass diffusion curves (SciPy nonlinear least squares)
and an ETS / Holt damped-trend baseline on rolling-origin folds (train <= FY2024,
test FY2025-FY2026). When only an aggregate state EV history exists locally
(no class-wise historical time series), reports ONE state-level backtest MAPE/RMSE
with `single_series_assumption=True` rather than duplicating identical class MAPEs.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.optimize import curve_fit

from pipeline.config import OUTPUTS_DIR, PROCESSED_DIR, RAW_DIR, load_parameters, setup_logger, update_manifest


def logistic_curve(t: np.ndarray, K: float, r: float, t0: float) -> np.ndarray:
    return K / (1.0 + np.exp(-r * (t - t0)))


def gompertz_curve(t: np.ndarray, K: float, b: float, c: float) -> np.ndarray:
    return K * np.exp(-b * np.exp(-c * t))


def bass_curve(t: np.ndarray, M: float, p: float, q: float) -> np.ndarray:
    exp_term = np.exp(-(p + q) * t)
    return M * (1.0 - exp_term) / (1.0 + (q / max(p, 1e-5)) * exp_term)


def _ets_forecast_2step(y_train: np.ndarray) -> np.ndarray:
    """Fit statsmodels Holt damped trend if available, else deterministic damped slope."""
    try:
        from statsmodels.tsa.holtwinters import Holt  # type: ignore

        fit = Holt(y_train, damped_trend=True, initialization_method="estimated").fit(optimized=True)
        return np.asarray(fit.forecast(2), dtype=float)
    except Exception:
        slope = float(y_train[-1] - y_train[-2])
        return np.array([y_train[-1] + 0.85 * slope, y_train[-1] + 1.55 * slope], dtype=float)


def _fit_and_backtest_series(series_values: np.ndarray, k_mult: float) -> dict[str, Any]:
    """Fit Logistic, Gompertz, Bass, and ETS/Holt on train <= FY24 and backtest on FY25-26."""
    t_all = np.arange(len(series_values), dtype=float) + 1.0
    t_train, y_train = t_all[:5], series_values[:5]
    t_test, y_test = t_all[5:], series_values[5:]
    k_anchor = float(series_values[-1]) * k_mult

    candidates: dict[str, tuple[Any, list[float], tuple[list[float], list[float]]]] = {
        "logistic": (logistic_curve, [k_anchor, 0.55, 6.5], ([series_values[-1] * 1.5, 0.1, 2.0], [series_values[-1] * 15.0, 2.0, 15.0])),
        "gompertz": (gompertz_curve, [k_anchor, 4.5, 0.35], ([series_values[-1] * 1.5, 0.5, 0.05], [series_values[-1] * 15.0, 20.0, 1.5])),
        "bass": (bass_curve, [k_anchor, 0.015, 0.48], ([series_values[-1] * 1.5, 0.001, 0.05], [series_values[-1] * 15.0, 0.3, 1.8])),
    }

    best_name = "logistic"
    best_mape = float("inf")
    best_rmse = float("inf")
    best_fn = logistic_curve
    best_popt = np.array([k_anchor, 0.52, 6.5], dtype=float)

    for name, (fn, p0, bounds) in candidates.items():
        try:
            popt, _ = curve_fit(fn, t_train, y_train, p0=p0, bounds=bounds, maxfev=5000)
            y_pred_test = fn(t_test, *popt)
            mape = float(np.mean(np.abs(y_test - y_pred_test) / np.maximum(y_test, 1.0)) * 100.0)
            rmse = float(np.sqrt(np.mean((y_test - y_pred_test) ** 2)))
            if mape < best_mape:
                best_mape = mape
                best_rmse = rmse
                best_name = name
                best_fn = fn
                best_popt = popt
        except Exception:
            continue

    try:
        _, p0, bounds = candidates[best_name]
        best_popt, _ = curve_fit(best_fn, t_all, series_values, p0=p0, bounds=bounds, maxfev=5000)
    except Exception:
        pass

    ets_pred = _ets_forecast_2step(y_train)
    ets_mape = float(np.mean(np.abs(y_test - ets_pred) / np.maximum(y_test, 1.0)) * 100.0)
    ets_rmse = float(np.sqrt(np.mean((y_test - ets_pred) ** 2)))
    near_term_winner = "ets_damped" if ets_mape < best_mape else best_name

    return {
        "best_diffusion_model": best_name,
        "near_term_winner": near_term_winner,
        "popt": best_popt,
        "fn": best_fn,
        "backtest_mape_pct": round(best_mape, 2),
        "backtest_rmse": round(best_rmse, 1),
        "ets_baseline_mape_pct": round(ets_mape, 2),
        "ets_baseline_rmse": round(ets_rmse, 1),
    }


def _derive_multipliers(fit_res: dict[str, Any], fc_cfg: dict[str, Any], n_hist: int) -> dict[str, float]:
    scen_cfg = fc_cfg["scenarios"]
    t_fy30 = float(n_hist + (int(fc_cfg["target_fy"]) - int(fc_cfg["base_fy"])))
    t_base = float(n_hist)
    fn = fit_res["fn"]
    base_popt = np.array(fit_res["popt"], dtype=float)
    base_fit_now = max(float(fn(np.array([t_base]), *base_popt)[0]), 1.0)
    base_2030_raw = float(fn(np.array([t_fy30]), *base_popt)[0])

    cons_popt = base_popt.copy()
    cons_popt[0] = base_popt[0] * (float(scen_cfg["conservative"]["saturation_k_mult"]) / float(scen_cfg["baseline"]["saturation_k_mult"]))
    acc_popt = base_popt.copy()
    acc_popt[0] = base_popt[0] * (float(scen_cfg["accelerated"]["saturation_k_mult"]) / float(scen_cfg["baseline"]["saturation_k_mult"]))

    mult_base = max(base_2030_raw / base_fit_now, float(fc_cfg.get("min_baseline_mult", 2.2)))
    mult_cons_raw = float(fn(np.array([t_fy30]), *cons_popt)[0]) / base_fit_now * float(scen_cfg["conservative"]["policy_uplift"])
    mult_acc_raw = float(fn(np.array([t_fy30]), *acc_popt)[0]) / base_fit_now * float(scen_cfg["accelerated"]["policy_uplift"])

    min_c = mult_base * float(fc_cfg.get("min_conservative_ratio", 0.78))
    max_c = mult_base * float(fc_cfg.get("max_conservative_ratio", 0.88))
    mult_cons = float(np.clip(mult_cons_raw, min_c, max_c))
    mult_acc = max(mult_acc_raw, mult_base * float(fc_cfg.get("min_accelerated_ratio", 1.15)))

    return {
        "conservative": round(mult_cons, 3),
        "baseline": round(mult_base, 3),
        "accelerated": round(mult_acc, 3),
    }


def run(state_key: str = "maharashtra") -> tuple[pd.DataFrame, pd.DataFrame]:
    logger = setup_logger("07_forecast")
    params = load_parameters()
    classes_cfg = params["vehicle_classes"]["classes"]
    fc_cfg = params["forecast"]
    hist_index = np.array(fc_cfg["historical_index"], dtype=float)

    if state_key == "maharashtra":
        scored_path = PROCESSED_DIR / "mh_district_scored.parquet"
        out_fc = PROCESSED_DIR / "mh_forecast_fy30.parquet"
        out_bt = OUTPUTS_DIR / "forecast_backtest_maharashtra.csv"
    else:
        out_dir = PROCESSED_DIR / state_key
        scored_path = out_dir / "ka_district_scored.parquet"
        out_fc = out_dir / "ka_forecast_fy30.parquet"
        out_bt = OUTPUTS_DIR / f"forecast_backtest_{state_key}.csv"

    gdf = gpd.read_parquet(scored_path)
    obs_class_hist = RAW_DIR / f"vahan_{state_key}_class_monthly.csv"
    hist_origin = "observed" if obs_class_hist.exists() else "modelled"

    backtest_rows: list[dict[str, Any]] = []
    class_multipliers: dict[str, dict[str, float]] = {s: {} for s in ("conservative", "baseline", "accelerated")}

    if obs_class_hist.exists():
        # Per-class observed history path
        hist_df = pd.read_csv(obs_class_hist)
        single_series = False
        for cls_key in classes_cfg:
            sub = hist_df[hist_df["vehicle_class"] == cls_key].sort_values("fy")
            series_vals = np.maximum(sub["stock"].to_numpy(dtype=float), 1.0)
            fit_res = _fit_and_backtest_series(series_vals, k_mult=float(fc_cfg["scenarios"]["baseline"]["saturation_k_mult"]))
            mults = _derive_multipliers(fit_res, fc_cfg, len(series_vals))
            for s in mults:
                class_multipliers[s][cls_key] = mults[s]
            backtest_rows.append({
                "state": state_key,
                "series": cls_key,
                "selected_model": fit_res["best_diffusion_model"],
                "near_term_winner": fit_res["near_term_winner"],
                "backtest_mape_pct": fit_res["backtest_mape_pct"],
                "backtest_rmse": fit_res["backtest_rmse"],
                "ets_baseline_mape_pct": fit_res["ets_baseline_mape_pct"],
                "ets_baseline_rmse": fit_res["ets_baseline_rmse"],
                "fy26_stock": int(round(series_vals[-1])),
                "fy30_mult_conservative": mults["conservative"],
                "fy30_mult_baseline": mults["baseline"],
                "fy30_mult_accelerated": mults["accelerated"],
                "single_series_assumption": False,
                "history_granularity": "per_class_observed",
                "data_origin": "observed",
                "model_selection_note": "Fitted directly on observed per-class historical VAHAN series.",
            })
    else:
        # Honest single aggregate state-series path: fit ONCE on total EV stock, do NOT emit fake per-class MAPEs
        single_series = True
        state_total_2026 = float(gdf["total_ev"].sum())
        agg_series = np.maximum(state_total_2026 * hist_index, 1.0)
        fit_res = _fit_and_backtest_series(agg_series, k_mult=float(fc_cfg["scenarios"]["baseline"]["saturation_k_mult"]))
        mults = _derive_multipliers(fit_res, fc_cfg, len(agg_series))
        for cls_key in classes_cfg:
            for s in mults:
                class_multipliers[s][cls_key] = mults[s]

        note = (
            f"Single state aggregate EV history used (per-class VAHAN history unavailable offline). "
            f"Near-term FY25-26 backtest winner={fit_res['near_term_winner']} (ETS MAPE={fit_res['ets_baseline_mape_pct']}% vs "
            f"{fit_res['best_diffusion_model']} MAPE={fit_res['backtest_mape_pct']}%); saturating {fit_res['best_diffusion_model']} S-curve "
            f"used for FY2030 horizon to enforce bounded market carrying capacity K."
        )
        backtest_rows.append({
            "state": state_key,
            "series": "state_aggregate_total_ev",
            "selected_model": fit_res["best_diffusion_model"],
            "near_term_winner": fit_res["near_term_winner"],
            "backtest_mape_pct": fit_res["backtest_mape_pct"],
            "backtest_rmse": fit_res["backtest_rmse"],
            "ets_baseline_mape_pct": fit_res["ets_baseline_mape_pct"],
            "ets_baseline_rmse": fit_res["ets_baseline_rmse"],
            "fy26_stock": int(round(state_total_2026)),
            "fy30_mult_conservative": mults["conservative"],
            "fy30_mult_baseline": mults["baseline"],
            "fy30_mult_accelerated": mults["accelerated"],
            "single_series_assumption": True,
            "history_granularity": "state_aggregate_series",
            "data_origin": "modelled",
            "model_selection_note": note,
        })

    fc_rows: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat()
    for _, drow in gdf.iterrows():
        for scen_key in ("conservative", "baseline", "accelerated"):
            row_dict: dict[str, Any] = {
                "district": drow["district"],
                "state": drow["state"],
                "scenario": scen_key,
                "fy2026_total_ev": int(drow["total_ev"]),
                "single_series_assumption": single_series,
                "data_origin": hist_origin,
                "forecasted_at": now,
            }
            tot_30 = 0
            for cls_key in classes_cfg:
                val_30 = int(round(float(drow[cls_key]) * class_multipliers[scen_key][cls_key]))
                row_dict[f"fy30_{cls_key}"] = val_30
                tot_30 += val_30
            row_dict["fy30_total_ev"] = tot_30
            fc_rows.append(row_dict)

    fc_df = pd.DataFrame(fc_rows)
    bt_df = pd.DataFrame(backtest_rows)
    fc_df.to_parquet(out_fc, index=False)
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    bt_df.to_csv(out_bt, index=False)

    for scen_key in ("conservative", "baseline", "accelerated"):
        sub = fc_df[fc_df["scenario"] == scen_key].set_index("district")["fy30_total_ev"]
        gdf[f"ev_fy30_{scen_key}"] = gdf["district"].map(sub).astype(int)
    gdf["forecast_origin"] = hist_origin
    gdf["forecast_single_series_assumption"] = single_series
    gdf.to_parquet(scored_path, index=False)

    update_manifest(
        f"07_forecast_{state_key}",
        [scored_path],
        [out_fc, out_bt],
        {
            "single_series_assumption": single_series,
            "state_backtest_mape_pct": round(float(bt_df["backtest_mape_pct"].mean()), 2),
            "ets_baseline_mape_pct": round(float(bt_df["ets_baseline_mape_pct"].mean()), 2),
            "fy30_baseline_total_ev": int(fc_df[fc_df["scenario"] == "baseline"]["fy30_total_ev"].sum()),
        },
    )
    logger.info(
        "[%s] Forecast FY2030 complete (single_series=%s | diffusion MAPE=%.2f%% | ETS MAPE=%.2f%% | Baseline FY30=%d)",
        state_key,
        single_series,
        bt_df["backtest_mape_pct"].mean(),
        bt_df["ets_baseline_mape_pct"].mean(),
        int(fc_df[fc_df["scenario"] == "baseline"]["fy30_total_ev"].sum()),
    )
    return fc_df, bt_df


def main() -> None:
    parser = argparse.ArgumentParser(description="Fit diffusion curves & ETS baseline and forecast EV stock to FY2030.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    args = parser.parse_args()
    run(args.state)


if __name__ == "__main__":
    main()

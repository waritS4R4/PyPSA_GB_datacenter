#!/usr/bin/env python3
"""
Compare solved PyPSA-GB datacenter scenarios with the same network setting.

This script is intended for scenario families such as:
  - HT30_zonal_dc_year
  - HT30_zonal_dc_temporal_year
  - HT30_zonal_dc_spatial_year
  - HT30_zonal_dc_both_year

It reports:
  - Total system cost
  - Network constraint metrics (line / transformer loading)
  - Headroom metrics
  - Peak load and peak load reduction relative to baseline

Outputs:
  - CSV summary table
  - PNG comparison plots
  - Simple HTML table for quick inspection
"""

from __future__ import annotations

import argparse
from pathlib import Path
import logging
from typing import Iterable

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pypsa

try:
    from logging_config import setup_logging
except Exception:
    try:
        from scripts.utilities.logging_config import setup_logging
    except Exception:
        def setup_logging(name_or_path: str):
            logging.basicConfig(
                level=logging.INFO,
                format="%(asctime)s - %(levelname)s - %(message)s",
            )
            return logging.getLogger(name_or_path)


DEFAULT_VARIANTS = ["year", "temporal_year", "spatial_year", "both_year"]


def resolve_repo_root(start: Path | None = None) -> Path:
    current = start or Path.cwd()
    for candidate in [current, *current.parents]:
        if (candidate / "config").exists() and (candidate / "resources").exists():
            return candidate
    return current


def load_network(network_path: Path) -> pypsa.Network:
    return pypsa.Network(network_path)


def _component_loading(n: pypsa.Network, component: str) -> pd.Series:
    if component == "line" and len(n.lines) > 0 and len(n.lines_t.p0) > 0:
        return (n.lines_t.p0.abs().max() / n.lines["s_nom"]).replace([np.inf, -np.inf], np.nan)
    if component == "transformer" and len(n.transformers) > 0 and len(n.transformers_t.p0) > 0:
        if "s_nom" in n.transformers.columns:
            return (n.transformers_t.p0.abs().max() / n.transformers["s_nom"]).replace([np.inf, -np.inf], np.nan)
    return pd.Series(dtype=float)


def _branch_headroom(n: pypsa.Network, component: str) -> pd.Series:
    loading = _component_loading(n, component)
    if loading.empty:
        return pd.Series(dtype=float)
    return 1.0 - loading


def _system_peak_load(n: pypsa.Network) -> tuple[float, str]:
    if len(n.loads_t.p_set) == 0:
        return 0.0, ""
    peak_series = n.loads_t.p_set.sum(axis=1)
    peak_hour = peak_series.idxmax()
    return float(peak_series.max()), str(peak_hour)


def _metric_summary(n: pypsa.Network, scenario_id: str) -> dict:
    line_loading = _component_loading(n, "line")
    trafo_loading = _component_loading(n, "transformer")
    line_headroom = _branch_headroom(n, "line")
    trafo_headroom = _branch_headroom(n, "transformer")

    peak_load_mw, peak_load_hour = _system_peak_load(n)
    congestion_threshold = 0.95
    overload_threshold = 1.0

    def loading_stats(series: pd.Series, label: str) -> dict:
        if series.empty:
            return {
                f"{label}_max_loading": np.nan,
                f"{label}_mean_loading": np.nan,
                f"{label}_n_over_95": 0,
                f"{label}_n_over_100": 0,
                f"{label}_min_headroom": np.nan,
                f"{label}_avg_headroom": np.nan,
                f"{label}_p10_headroom": np.nan,
            }

        headroom = 1.0 - series
        return {
            f"{label}_max_loading": float(series.max()),
            f"{label}_mean_loading": float(series.mean()),
            f"{label}_n_over_95": int((series >= congestion_threshold).sum()),
            f"{label}_n_over_100": int((series >= overload_threshold).sum()),
            f"{label}_min_headroom": float(headroom.min()),
            f"{label}_avg_headroom": float(headroom.mean()),
            f"{label}_p10_headroom": float(headroom.quantile(0.10)),
        }

    objective = getattr(n, "objective", np.nan)
    objective_meur = float(objective) / 1e6 if pd.notna(objective) else np.nan

    summary = {
        "scenario": scenario_id,
        "objective_meur": objective_meur,
        "snapshots": int(len(n.snapshots)),
        "buses": int(len(n.buses)),
        "loads": int(len(n.loads)),
        "peak_load_mw": peak_load_mw,
        "peak_load_hour": peak_load_hour,
    }
    summary.update(loading_stats(line_loading, "line"))
    summary.update(loading_stats(trafo_loading, "transformer"))
    summary["system_peak_load_mw"] = peak_load_mw
    summary["avg_line_headroom"] = float(line_headroom.mean()) if not line_headroom.empty else np.nan
    summary["avg_transformer_headroom"] = float(trafo_headroom.mean()) if not trafo_headroom.empty else np.nan
    return summary


def collect_scenario_paths(repo_root: Path, scenario_ids: Iterable[str]) -> dict[str, Path]:
    network_dir = repo_root / "resources" / "network"
    paths = {}
    for scenario in scenario_ids:
        candidate = network_dir / f"{scenario}_solved.nc"
        if candidate.exists():
            paths[scenario] = candidate
    return paths


def infer_scenario_ids(repo_root: Path, prefix: str | None, variants: list[str]) -> list[str]:
    network_dir = repo_root / "resources" / "network"
    solved = sorted(p.stem.replace("_solved", "") for p in network_dir.glob("*_solved.nc"))
    if prefix:
        expected = [f"{prefix}_{variant}" for variant in variants]
        return [scenario for scenario in expected if scenario in solved]
    return solved


def compare_scenarios(repo_root: Path, scenario_ids: list[str], output_dir: Path) -> pd.DataFrame:
    output_dir.mkdir(parents=True, exist_ok=True)

    network_paths = collect_scenario_paths(repo_root, scenario_ids)
    if not network_paths:
        raise FileNotFoundError("No matching solved networks were found for the requested scenarios.")

    summaries = []
    for scenario_id in scenario_ids:
        path = network_paths.get(scenario_id)
        if path is None:
            continue
        n = load_network(path)
        summaries.append(_metric_summary(n, scenario_id))

    results = pd.DataFrame(summaries).sort_values("scenario").reset_index(drop=True)
    if results.empty:
        raise RuntimeError("No scenario metrics could be computed.")

    baseline = results.iloc[0].copy()
    results["cost_delta_meur_vs_baseline"] = results["objective_meur"] - baseline["objective_meur"]
    results["cost_pct_vs_baseline"] = np.where(
        baseline["objective_meur"] != 0,
        results["cost_delta_meur_vs_baseline"] / baseline["objective_meur"] * 100.0,
        np.nan,
    )
    results["peak_load_reduction_mw_vs_baseline"] = baseline["peak_load_mw"] - results["peak_load_mw"]
    results["peak_load_reduction_pct_vs_baseline"] = np.where(
        baseline["peak_load_mw"] != 0,
        results["peak_load_reduction_mw_vs_baseline"] / baseline["peak_load_mw"] * 100.0,
        np.nan,
    )
    results["line_headroom_change_vs_baseline"] = results["avg_line_headroom"] - baseline["avg_line_headroom"]
    results["transformer_headroom_change_vs_baseline"] = results["avg_transformer_headroom"] - baseline["avg_transformer_headroom"]

    csv_path = output_dir / "scenario_comparison_summary.csv"
    results.to_csv(csv_path, index=False)

    fig, axes = plt.subplots(2, 1, figsize=(14, 9), constrained_layout=True)

    cost_vals = results.set_index("scenario")["objective_meur"]
    axes[0].bar(cost_vals.index, cost_vals.values, color="#4E79A7", alpha=0.9)
    axes[0].set_title("Total System Cost")
    axes[0].set_ylabel("MEUR")
    axes[0].tick_params(axis="x", rotation=20)
    for i, v in enumerate(cost_vals.values):
        axes[0].text(i, v, f"{v:.1f}", ha="center", va="bottom", fontsize=9)

    peak_reduction = results.set_index("scenario")["peak_load_reduction_mw_vs_baseline"]
    colors = ["#59A14F" if v >= 0 else "#E15759" for v in peak_reduction.values]
    axes[1].bar(peak_reduction.index, peak_reduction.values, color=colors, alpha=0.9)
    axes[1].axhline(0, color="black", linewidth=0.8)
    axes[1].set_title("Peak Load Reduction vs Baseline")
    axes[1].set_ylabel("MW")
    axes[1].tick_params(axis="x", rotation=20)
    for i, v in enumerate(peak_reduction.values):
        axes[1].text(i, v, f"{v:+.1f}", ha="center", va="bottom" if v >= 0 else "top", fontsize=9)

    fig.savefig(output_dir / "scenario_cost_peak_comparison.png", dpi=180)
    plt.close(fig)

    fig, axes = plt.subplots(2, 2, figsize=(16, 10), constrained_layout=True)
    axes = axes.flatten()

    plot_specs = [
        ("line_max_loading", "Max Line Loading", "Loading (p.u.)"),
        ("transformer_max_loading", "Max Transformer Loading", "Loading (p.u.)"),
        ("avg_line_headroom", "Average Line Headroom", "Headroom (1 - p.u.)"),
        ("avg_transformer_headroom", "Average Transformer Headroom", "Headroom (1 - p.u.)"),
    ]
    for ax, (metric, title, ylabel) in zip(axes, plot_specs):
        vals = results.set_index("scenario")[metric]
        ax.bar(vals.index, vals.values, color="#9C755F", alpha=0.9)
        ax.set_title(title)
        ax.set_ylabel(ylabel)
        ax.tick_params(axis="x", rotation=20)
        for i, v in enumerate(vals.values):
            if pd.notna(v):
                ax.text(i, v, f"{v:.2f}", ha="center", va="bottom", fontsize=8)

    fig.savefig(output_dir / "scenario_constraints_headroom_comparison.png", dpi=180)
    plt.close(fig)

    html_path = output_dir / "scenario_comparison_summary.html"
    html_path.write_text(results.to_html(index=False, float_format=lambda x: f"{x:,.3f}" if pd.notna(x) else ""), encoding="utf-8")

    return results


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Compare solved datacenter scenarios")
    parser.add_argument(
        "--prefix",
        default="HT30_zonal_dc",
        help="Scenario prefix to compare, e.g. HT30_zonal_dc",
    )
    parser.add_argument(
        "--variants",
        nargs="*",
        default=DEFAULT_VARIANTS,
        help="Scenario suffixes to compare in order. Default: none temporal spatial both",
    )
    parser.add_argument(
        "--output-dir",
        default="resources/analysis/scenario_comparison",
        help="Directory to write CSV and plots",
    )
    parser.add_argument(
        "--scenarios",
        nargs="*",
        default=None,
        help="Explicit scenario IDs to compare. Overrides --prefix/--variants.",
    )
    return parser


def main() -> None:
    args = build_arg_parser().parse_args()
    repo_root = resolve_repo_root(Path(__file__).resolve())
    output_dir = Path(args.output_dir)
    if not output_dir.is_absolute():
        output_dir = repo_root / output_dir

    output_dir.mkdir(parents=True, exist_ok=True)
    logger = setup_logging(str(output_dir / "scenario_comparison.log"))

    if args.scenarios:
        scenario_ids = args.scenarios
    else:
        scenario_ids = infer_scenario_ids(repo_root, args.prefix, args.variants)

    if len(scenario_ids) < 2:
        raise ValueError(f"Need at least two solved scenarios to compare. Found: {scenario_ids}")

    logger.info("Comparing scenarios: %s", ", ".join(scenario_ids))
    logger.info("Output directory: %s", output_dir)

    results = compare_scenarios(repo_root, scenario_ids, output_dir)

    logger.info("\n%s", results.round(3).to_string(index=False))
    logger.info("Wrote CSV and plots to %s", output_dir)


if __name__ == "__main__":
    main()
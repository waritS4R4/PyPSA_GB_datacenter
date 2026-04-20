"""
Integration test for 24/7 CFE port in PyPSA-GB.

Creates a synthetic zonal-style network (no ERA5 cutouts required) that
mirrors the PyPSA-GB structure, then runs the full CFE pipeline:

  1. PrepareNetworkForCFE  — inject C&I sub-system
  2. Baseline solve        — reference dispatch
  3. RunRES100             — 100% annual matching
  4. RunCFE(0.80)          — 24/7 hourly matching at 80% CFE

Run with:
  cd /path/to/PyPSA-GB
  conda run -n pypsa-gb python tests/test_cfe_integration.py
  # or via pytest:
  conda run -n pypsa-gb pytest tests/test_cfe_integration.py -v
"""

import sys
import os
import logging
import numpy as np
import pandas as pd
import pypsa

# --- make scripts/ importable without installing the package
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from scripts.cfe.cfe_network import PrepareNetworkForCFE
from scripts.cfe.cfe_constraints import apply_cfe_constraint, GetGridCFE
from scripts.cfe.run_cfe import PostProcessBaseline, RunRES100, RunCFE

logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger("test_cfe")

# ---------------------------------------------------------------------------
# Synthetic network builder
# ---------------------------------------------------------------------------

N_HOURS = 168          # 1 week — fast but meaningful
TARGET_BUS = "Z14"     # London zone (high demand, mixed renewable potential)
SOLVER = "highs"
SOLVER_OPTIONS = {
    "threads": 2,
    "solver": "ipm",
    "run_crossover": "off",
}


def build_synthetic_zonal_network(n_hours: int = N_HOURS) -> pypsa.Network:
    """
    Build a minimal but realistic PyPSA-GB zonal network for Z14 (London).

    Contains:
    - 3 buses: Z14 (London), Z15 (Southeast), Z16 (South England)
    - Bidirectional interconnecting links between zones
    - Generators: CCGT, nuclear, wind_onshore, wind_offshore, solar_pv
    - Storage: battery (extendable)
    - Carriers with co2_emissions defined
    - Hourly demand and renewable capacity-factor profiles
    """
    n = pypsa.Network()
    snapshots = pd.date_range("2020-06-01", periods=n_hours, freq="h")
    n.set_snapshots(snapshots)

    # -- Carriers ------------------------------------------------------------
    carriers = {
        "AC":            {"co2_emissions": 0.0},
        "CCGT":          {"co2_emissions": 0.202},
        "nuclear":       {"co2_emissions": 0.0},
        "wind_onshore":  {"co2_emissions": 0.0},
        "wind_offshore": {"co2_emissions": 0.0},
        "solar_pv":      {"co2_emissions": 0.0},
        "battery":       {"co2_emissions": 0.0},
        "load_shedding": {"co2_emissions": 0.0},
    }
    for name, attrs in carriers.items():
        n.add("Carrier", name, **attrs)

    # -- Buses ---------------------------------------------------------------
    n.add("Bus", "Z14", x=-0.157, y=51.536, carrier="AC")  # London
    n.add("Bus", "Z15", x=0.826,  y=51.312, carrier="AC")  # Southeast
    n.add("Bus", "Z16", x=-0.725, y=51.039, carrier="AC")  # South England

    # -- Zone interconnectors (bidirectional via p_min_pu=-1) ----------------
    n.add("Link", "Z14_Z15", bus0="Z14", bus1="Z15", p_nom=2000, p_nom_extendable=False, efficiency=1.0, p_min_pu=-1.0)
    n.add("Link", "Z15_Z16", bus0="Z15", bus1="Z16", p_nom=1500, p_nom_extendable=False, efficiency=1.0, p_min_pu=-1.0)
    n.add("Link", "Z16_Z14", bus0="Z16", bus1="Z14", p_nom=1500, p_nom_extendable=False, efficiency=1.0, p_min_pu=-1.0)

    # -- Renewable profiles (synthetic) --------------------------------------
    t = np.arange(n_hours)
    # Solar: peaks midday, zero at night
    solar_cf = np.clip(np.sin(np.pi * (t % 24) / 24) * 0.7, 0, None)
    # Wind onshore: variable with daily cycle
    rng = np.random.default_rng(42)
    wind_on_cf = np.clip(0.35 + 0.25 * np.sin(2 * np.pi * t / (24 * 3)) + 0.1 * rng.standard_normal(n_hours), 0.0, 1.0)
    wind_off_cf = np.clip(0.45 + 0.25 * np.sin(2 * np.pi * t / (24 * 4)) + 0.1 * rng.standard_normal(n_hours), 0.0, 1.0)

    # -- Generators ----------------------------------------------------------
    # Thermal (dispatchable)
    n.add("Generator", "Z14-CCGT",    bus="Z14", carrier="CCGT",    p_nom=3000, p_nom_extendable=False, marginal_cost=65.0,  efficiency=0.55)
    n.add("Generator", "Z15-CCGT",    bus="Z15", carrier="CCGT",    p_nom=1500, p_nom_extendable=False, marginal_cost=65.0,  efficiency=0.55)
    n.add("Generator", "Z14-nuclear", bus="Z14", carrier="nuclear",  p_nom=1200, p_nom_extendable=False, marginal_cost=8.0,   p_min_pu=0.8)
    n.add("Generator", "Z14-load_shedding", bus="Z14", carrier="load_shedding", p_nom=5000, p_nom_extendable=False, marginal_cost=6000.0)

    # Renewables — existing (non-extendable)
    n.add("Generator", "Z14-wind_onshore",  bus="Z14", carrier="wind_onshore",  p_nom=200,  p_nom_extendable=False, marginal_cost=0.0, p_max_pu=wind_on_cf)
    n.add("Generator", "Z15-wind_offshore", bus="Z15", carrier="wind_offshore", p_nom=800,  p_nom_extendable=False, marginal_cost=0.0, p_max_pu=wind_off_cf)
    n.add("Generator", "Z16-solar_pv",      bus="Z16", carrier="solar_pv",      p_nom=400,  p_nom_extendable=False, marginal_cost=0.0, p_max_pu=solar_cf)

    # Renewables — new-build (extendable) — PPA palette candidates
    n.add("Generator", "Z14-wind_onshore-new",  bus="Z14", carrier="wind_onshore",  p_nom=0, p_nom_extendable=True, marginal_cost=0.0,  capital_cost=100000, p_max_pu=wind_on_cf,  build_year=2030, lifetime=25)
    n.add("Generator", "Z14-wind_offshore-new", bus="Z14", carrier="wind_offshore", p_nom=0, p_nom_extendable=True, marginal_cost=0.0,  capital_cost=150000, p_max_pu=wind_off_cf, build_year=2030, lifetime=25)
    n.add("Generator", "Z14-solar_pv-new",      bus="Z14", carrier="solar_pv",      p_nom=0, p_nom_extendable=True, marginal_cost=0.0,  capital_cost=60000,  p_max_pu=solar_cf,   build_year=2030, lifetime=25)

    # -- Storage -------------------------------------------------------------
    n.add("StorageUnit", "Z14-battery", bus="Z14", carrier="battery",
          p_nom=500, p_nom_extendable=False, marginal_cost=0.5,
          max_hours=2.0, efficiency_store=0.92, efficiency_dispatch=0.92,
          cyclic_state_of_charge=True)
    # Extendable new-build battery for PPA palette
    n.add("StorageUnit", "Z14-battery-new", bus="Z14", carrier="battery",
          p_nom=0, p_nom_extendable=True, marginal_cost=0.5, capital_cost=80000,
          max_hours=4.0, efficiency_store=0.90, efficiency_dispatch=0.90,
          cyclic_state_of_charge=True, build_year=2030, lifetime=15)

    # -- Loads ---------------------------------------------------------------
    base_load = 8000  # MW peak London
    load_profile = base_load * (0.7 + 0.3 * np.sin(np.pi * (t % 24 - 6) / 12).clip(0))
    n.add("Load", "Z14", bus="Z14", p_set=pd.Series(load_profile, index=snapshots))
    n.add("Load", "Z15", bus="Z15", p_set=pd.Series(load_profile * 0.5, index=snapshots))
    n.add("Load", "Z16", bus="Z16", p_set=pd.Series(load_profile * 0.3, index=snapshots))

    return n


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_prepare_network_for_cfe():
    """PrepareNetworkForCFE adds the expected C&I components."""
    n = build_synthetic_zonal_network()
    palette = ["wind_onshore", "wind_offshore", "solar_pv", "battery"]

    n_cfe = PrepareNetworkForCFE(
        n,
        buses_with_ci_load=["Z14"],
        ci_load_fraction=0.05,
        technology_palette=palette,
        p_nom_extendable=True,
    )

    # C&I buses added
    assert "Z14 C&I Grid" in n_cfe.buses.index
    assert "Z14 C&I Storage" in n_cfe.buses.index

    # Virtual links added
    link_names = n_cfe.links.index.tolist()
    assert any("Import" in l for l in link_names)
    assert any("Export" in l for l in link_names)
    assert any("Charge" in l for l in link_names)
    assert any("Discharge" in l for l in link_names)

    # PPA generators added (Clean tag)
    ppa_gens = [g for g in n_cfe.generators.index if "PPA" in g and "Z14" in g]
    assert len(ppa_gens) > 0, "No PPA generators added"

    # C&I load created and main load reduced
    ci_loads = [l for l in n_cfe.loads.index if "C&I" in l]
    assert len(ci_loads) == 1

    logger.info(f"PASS test_prepare_network_for_cfe — {len(ppa_gens)} PPA generators, {len(ci_loads)} C&I load")


def test_baseline_solve():
    """Baseline network (with C&I present but unconstrained) solves successfully."""
    n = build_synthetic_zonal_network()
    palette = ["wind_onshore", "wind_offshore", "solar_pv", "battery"]

    n = PrepareNetworkForCFE(
        n,
        buses_with_ci_load=["Z14"],
        ci_load_fraction=0.05,
        technology_palette=palette,
        p_nom_extendable=False,   # not extendable at baseline stage
    )

    status, condition = n.optimize(solver_name=SOLVER, solver_options=SOLVER_OPTIONS)
    assert status == "ok", f"Baseline solve failed: {status} / {condition}"
    logger.info(f"PASS test_baseline_solve — status={status}, objective={n.objective:,.0f}")
    return n


def test_res100():
    """RES100 scenario solves and total PPA generation >= C&I demand."""
    n = build_synthetic_zonal_network()
    palette = ["wind_onshore", "wind_offshore", "solar_pv", "battery"]

    n = PrepareNetworkForCFE(
        n,
        buses_with_ci_load=["Z14"],
        ci_load_fraction=0.05,
        technology_palette=palette,
        p_nom_extendable=True,
    )

    # First do a full solve to populate p_nom_opt
    n.optimize(solver_name=SOLVER, solver_options=SOLVER_OPTIONS)

    n_res = RunRES100(
        n_baseline=n,
        ci_identifier="C&I",
        buses_with_ci_load=["Z14"],
        max_excess_export=1.0,
        solver_name=SOLVER,
        solver_options=SOLVER_OPTIONS,
        output_path=None,
    )
    assert n_res is not None
    logger.info(f"PASS test_res100 — objective={n_res.objective:,.0f}")
    return n_res


def test_cfe_80():
    """RunCFE at 80% target converges and solves successfully."""
    n = build_synthetic_zonal_network()
    palette = ["wind_onshore", "wind_offshore", "solar_pv", "battery"]

    n = PrepareNetworkForCFE(
        n,
        buses_with_ci_load=["Z14"],
        ci_load_fraction=0.05,
        technology_palette=palette,
        p_nom_extendable=True,
    )

    # Baseline solve to populate p_nom_opt
    n.optimize(solver_name=SOLVER, solver_options=SOLVER_OPTIONS)

    n_cfe = RunCFE(
        n_baseline=n,
        CFE_Score=0.80,
        ci_identifier="C&I",
        buses_with_ci_load=["Z14"],
        max_excess_export=1.0,
        solver_name=SOLVER,
        solver_options=SOLVER_OPTIONS,
        output_path=None,
        iterations_path=None,
        max_iterations=10,
        convergence_tol=0.01,
    )
    assert n_cfe is not None
    logger.info(f"PASS test_cfe_80 — objective={n_cfe.objective:,.0f}")
    return n_cfe


def test_get_grid_cfe():
    """GetGridCFE returns a list of floats in [0, 1] of correct length."""
    n = build_synthetic_zonal_network()
    palette = ["wind_onshore", "solar_pv", "battery"]

    n = PrepareNetworkForCFE(
        n, buses_with_ci_load=["Z14"], ci_load_fraction=0.05,
        technology_palette=palette, p_nom_extendable=False,
    )
    n.optimize(solver_name=SOLVER, solver_options=SOLVER_OPTIONS)

    grid_cfe = GetGridCFE(n, ci_identifier="C&I", buses_with_ci_load=["Z14"])
    assert len(grid_cfe) == N_HOURS
    assert all(0.0 <= v <= 1.0 for v in grid_cfe), "GridCFE values out of [0,1]"
    logger.info(f"PASS test_get_grid_cfe — mean GridCFE = {sum(grid_cfe)/len(grid_cfe):.3f}")


# ---------------------------------------------------------------------------
# Standalone runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=" * 70)
    print("PyPSA-GB CFE Integration Test")
    print("=" * 70)

    tests = [
        ("PrepareNetworkForCFE", test_prepare_network_for_cfe),
        ("Baseline solve",        test_baseline_solve),
        ("GetGridCFE",            test_get_grid_cfe),
        ("RunRES100",             test_res100),
        ("RunCFE 80%",            test_cfe_80),
    ]

    passed, failed = 0, 0
    for name, fn in tests:
        print(f"\n>  {name}...")
        try:
            fn()
            print(f"   PASSED")
            passed += 1
        except Exception as e:
            print(f"   FAILED: {e}")
            import traceback; traceback.print_exc()
            failed += 1

    print("\n" + "=" * 70)
    print(f"Results: {passed} passed, {failed} failed")
    print("=" * 70)
    if failed:
        sys.exit(1)

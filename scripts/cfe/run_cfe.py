"""
CFE Scenario Drivers for PyPSA-GB.

Provides three scenario functions:

PostProcessBaseline
    Fix all optimised capacities from the solved baseline, leaving only C&I
    PPA assets extendable (representing PPA "additionality").

RunRES100
    100% annual-matching scenario: C&I must source >=100% of its annual demand
    from PPA generation (sum constraint only, no hourly requirement).

RunCFE
    24/7 hourly-matching scenario at a given CFE score target.  Solves
    iteratively to handle the non-convex GridCFE term following
    Xu & Jenkins (2021).

Ported from tza-google-cfe/run/run_scenarios.py (TransitionZero).
Updated for PyPSA 1.0+: linopy variable dimensions use 'name'.

Usage (standalone)
------------------
::

    import pypsa
    from scripts.cfe.cfe_network import PrepareNetworkForCFE
    from scripts.cfe.run_cfe import PostProcessBaseline, RunRES100, RunCFE

    # 1. Load a solved PyPSA-GB baseline network
    n = pypsa.Network("resources/network/MyScenario_solved.nc")

    # 2. Add C&I sub-system
    n = PrepareNetworkForCFE(
        n,
        buses_with_ci_load=["South England"],
        ci_load_fraction=0.05,
        technology_palette=["wind_onshore", "wind_offshore", "solar_pv", "battery"],
    )

    # 3. Solve the baseline (with C&I present but unconstrained)
    n.optimize(solver_name="highs")
    n.export_to_netcdf("outputs/baseline.nc")

    # 4. Run 80% CFE scenario
    RunCFE(
        n,
        CFE_Score=0.80,
        ci_identifier="C&I",
        buses_with_ci_load=["South England"],
        solver_name="highs",
        solver_options={},
        output_path="outputs/cfe80.nc",
    )
"""

import os
import logging
import pandas as pd
import pypsa

from scripts.cfe.cfe_constraints import apply_cfe_constraint, GetGridCFE

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Post-processing baseline -> fix grid, free C&I only
# ---------------------------------------------------------------------------

def PostProcessBaseline(
    n: pypsa.Network,
    ci_identifier: str,
) -> pypsa.Network:
    """
    Lock the optimised grid capacities and leave only C&I assets extendable.

    After the baseline solve, all generator/link/storage ``p_nom`` values are
    set to their optimised values and ``p_nom_extendable`` is set to False —
    except for components whose name contains ``ci_identifier``.  This ensures
    that subsequent CFE scenarios can only invest in C&I PPA assets, not
    in the wider grid (representing "additionality").

    Parameters
    ----------
    n : pypsa.Network
        Solved baseline network (must have ``p_nom_opt`` populated).
    ci_identifier : str
        Tag identifying C&I components.

    Returns
    -------
    pypsa.Network
        Modified network.
    """
    for component in ("generators", "links", "storage_units"):
        df = getattr(n, component)
        if "p_nom_opt" not in df.columns:
            logger.warning(
                f"{component}: p_nom_opt not found — skipping capacity fixing. "
                "Run a baseline solve first."
            )
            continue
        # Only fix capacities for components that were extendable
        extendable_mask = df["p_nom_extendable"]
        df.loc[extendable_mask, "p_nom"] = df.loc[extendable_mask, "p_nom_opt"]
        df["p_nom_extendable"] = False
        df.loc[df.index.str.contains(ci_identifier), "p_nom_extendable"] = True

    return n


# ---------------------------------------------------------------------------
# 100% Annual matching (RES100)
# ---------------------------------------------------------------------------

def RunRES100(
    n_baseline: pypsa.Network,
    ci_identifier: str,
    buses_with_ci_load: list,
    max_excess_export: float,
    solver_name: str,
    solver_options: dict,
    output_path: str | None = None,
    res_target: float = 1.0,
) -> pypsa.Network:
    """
    Run the 100% annual-matching (RES100) scenario.

    Fixes the grid to its baseline-optimised capacities, then adds a single
    annual-sum constraint requiring C&I PPA generation >= ``res_target`` x annual
    C&I demand.  No hourly requirement is imposed.

    Parameters
    ----------
    n_baseline : pypsa.Network
        Solved baseline network with C&I sub-system already added.
    ci_identifier : str
        Tag identifying C&I components.
    buses_with_ci_load : list[str]
        Buses with C&I sub-systems.
    max_excess_export : float
        Maximum fraction of C&I demand that may be exported back to the grid.
    solver_name : str
        Solver name (e.g. ``"highs"``, ``"gurobi"``).
    solver_options : dict
        Solver-specific keyword arguments.
    output_path : str or None
        If provided, export the solved network to this path.
    res_target : float
        Annual matching fraction. Default 1.0 (= 100% RES).

    Returns
    -------
    pypsa.Network
        Solved RES100 network.
    """
    n = PostProcessBaseline(n_baseline, ci_identifier)
    n.optimize.create_model()

    for bus in buses_with_ci_load:
        # Total annual C&I demand (scalar)
        CI_Demand_annual = (
            n.loads_t.p_set
            .filter(regex=bus)
            .filter(regex=ci_identifier)
            .sum()
            .sum()
        )

        # All C&I PPA generators (on the C&I bus)
        ci_ppa_gens = n.generators.loc[
            n.generators.bus.str.contains(bus)
            & n.generators.bus.str.contains(ci_identifier)
        ].index.tolist()

        # NOTE: PyPSA 1.0+ uses 'name' as the linopy dimension
        CI_PPA = (
            n.model.variables["Generator-p"]
            .sel(name=ci_ppa_gens)
            .sum()
        )

        CI_GridExport = (
            n.model.variables["Link-p"]
            .sel(name=[
                i for i in n.links.index
                if ci_identifier in i and "Export" in i and bus in i
            ])
            .sum(dims="name")
        )

        # Constraint 1 — annual matching
        n.model.add_constraints(
            CI_PPA >= res_target * CI_Demand_annual,
            name=f"res100-constraint-annual-{bus}",
        )

        # Constraint 2 — excess export cap
        n.model.add_constraints(
            CI_GridExport.sum() <= CI_Demand_annual * max_excess_export,
            name=f"res100-constraint-excess-{bus}",
        )

    n.optimize.solve_model(
        solver_name=solver_name,
        solver_options=solver_options,
        io_api="direct",
    )

    if output_path:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        n.export_to_netcdf(output_path)
        logger.info(f"RES100 network saved to: {output_path}")

    return n


# ---------------------------------------------------------------------------
# 24/7 Hourly CFE matching (iterative)
# ---------------------------------------------------------------------------

def RunCFE(
    n_baseline: pypsa.Network,
    CFE_Score: float,
    ci_identifier: str,
    buses_with_ci_load: list,
    max_excess_export: float,
    solver_name: str,
    solver_options: dict,
    output_path: str | None = None,
    iterations_path: str | None = None,
    max_iterations: int = 100,
    convergence_tol: float = 0.01,
    use_clean_fraction: bool = False,
) -> pypsa.Network:
    """
    Run a 24/7 hourly-matching CFE scenario at a given CFE score target.

    Because the CFE constraint contains a product of two decision variables
    (grid supply volume x grid CFE fraction), the problem is non-convex.
    Following Xu & Jenkins (2021), this is resolved by iterative linearisation:

    1. Set GridCFE = 0 (conservative) and solve.
    2. Compute actual GridCFE from the solution.
    3. Re-solve with GridCFE fixed to the computed value.
    4. Repeat until ``|DeltaGridCFE.sum()| < convergence_tol``.

    Parameters
    ----------
    n_baseline : pypsa.Network
        Solved baseline network with C&I sub-system already added.
    CFE_Score : float
        Target hourly CFE fraction (e.g. 0.80 for 80%).
    ci_identifier : str
        Tag identifying C&I components.
    buses_with_ci_load : list[str]
        Buses with C&I sub-systems.
    max_excess_export : float
        Maximum fraction of C&I demand that may be exported to the grid.
    solver_name : str
        Solver name (e.g. ``"highs"``, ``"gurobi"``).
    solver_options : dict
        Solver-specific keyword arguments.
    output_path : str or None
        If provided, save the final solved network to this NetCDF path.
    iterations_path : str or None
        If provided, save the per-iteration GridCFE time series as CSV.
    max_iterations : int
        Safety cap on iterations. Default 100.
    convergence_tol : float
        Stop when ``|DeltaGridCFE.sum()| < convergence_tol``. Default 0.01.
    use_clean_fraction : bool
        Passed through to ``apply_cfe_constraint()``. See its docstring for
        details on per-generator clean fractions for CCS/blended H2 palettes.
        Default False (original behaviour).

    Returns
    -------
    pypsa.Network
        Final converged CFE network.
    """
    score_pct = int(CFE_Score * 100)
    logger.info(f"Running CFE-{score_pct} scenario (iterative)")

    n = PostProcessBaseline(n_baseline, ci_identifier)

    # -- Iteration bookkeeping ---------------------------------------------
    count = 1
    grid_supply_iterations = pd.DataFrame()

    # Iteration 1: start with GridCFE = 0
    GridCFE = [0.0] * len(n.snapshots)
    grid_supply_iterations[f"iteration_{count}"] = GridCFE

    # -- First solve -------------------------------------------------------
    n.optimize.create_model()
    apply_cfe_constraint(
        n, GridCFE, buses_with_ci_load, ci_identifier,
        CFE_Score, max_excess_export,
        use_clean_fraction=use_clean_fraction,
    )
    n.optimize.solve_model(
        solver_name=solver_name,
        solver_options=solver_options,
        io_api="direct",
    )

    GridCFE = GetGridCFE(n, ci_identifier, buses_with_ci_load)
    count += 1
    grid_supply_iterations[f"iteration_{count}"] = GridCFE
    logger.info(
        f"  Iteration {count}: GridCFE_mean = {sum(GridCFE)/len(GridCFE):.4f}"
    )

    # -- Iterative refinement ----------------------------------------------
    while count < max_iterations:
        delta = abs(
            grid_supply_iterations[f"iteration_{count}"].sum()
            - grid_supply_iterations[f"iteration_{count - 1}"].sum()
        )
        logger.info(f"  Convergence delta = {delta:.6f} (tol = {convergence_tol})")
        if delta <= convergence_tol:
            logger.info(f"  Converged after {count} iterations.")
            break

        # Remove previous CFE constraints before re-applying
        n.model.remove_constraints(
            [c for c in n.model.constraints if "cfe-constraint" in c]
        )
        apply_cfe_constraint(
            n, GridCFE, buses_with_ci_load, ci_identifier,
            CFE_Score, max_excess_export,
            use_clean_fraction=use_clean_fraction,
        )
        logger.info(f"  Solving iteration {count + 1}...")
        n.optimize.solve_model(
            solver_name=solver_name,
            solver_options=solver_options,
            io_api="direct",
        )

        GridCFE = GetGridCFE(n, ci_identifier, buses_with_ci_load)
        count += 1
        grid_supply_iterations[f"iteration_{count}"] = GridCFE
        logger.info(
            f"  Iteration {count}: GridCFE_mean = {sum(GridCFE)/len(GridCFE):.4f}"
        )
    else:
        logger.warning(
            f"CFE-{score_pct}: reached max_iterations ({max_iterations}) "
            "without convergence."
        )

    # -- Save iteration history --------------------------------------------
    if iterations_path:
        os.makedirs(os.path.dirname(iterations_path), exist_ok=True)
        grid_supply_iterations.to_csv(iterations_path)
        logger.info(f"GridCFE iterations saved to: {iterations_path}")

    # -- Export solved network ---------------------------------------------
    if output_path:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        n.export_to_netcdf(output_path)
        logger.info(f"CFE-{score_pct} network saved to: {output_path}")

    return n

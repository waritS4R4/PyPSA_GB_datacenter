"""
24/7 CFE Constraints for PyPSA-GB.

Implements the five linopy constraints that define hourly carbon-free energy
matching, and the iterative grid-CFE calculator used to handle the non-convex
GridCFE term.

Methodology follows:
  Xu & Jenkins (2021) — System-level Impacts of 24/7 Carbon-free Electricity
  Procurement, Princeton ZERO Lab.
  https://acee.princeton.edu/24-7/

Ported from tza-google-cfe/src/cfe.py (TransitionZero).
Updated for PyPSA 1.0+: linopy variable dimensions use 'name' (not
'Generator' or 'Link' as in PyPSA 0.x).
"""

import pandas as pd
import pypsa
import logging

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Grid CFE calculation
# ---------------------------------------------------------------------------

def GetGridCFE(
    n: pypsa.Network,
    ci_identifier: str,
    buses_with_ci_load: list,
) -> list:
    """
    Calculate the hourly carbon-free fraction of the grid at each snapshot.

    Following Xu & Jenkins (2021), the grid CFE score at each hour is:

        GridCFE(t) = sum(clean generation at t) / sum(all generation at t)

    C&I PPA assets are excluded — only brownfield (grid) generators count.

    Parameters
    ----------
    n : pypsa.Network
        Solved network (must have ``generators_t.p`` populated).
    ci_identifier : str
        Tag that identifies C&I components (default ``"C&I"``).
    buses_with_ci_load : list[str]
        Buses for which to compute GridCFE.

    Returns
    -------
    list[float]
        Hourly GridCFE fractions, one per snapshot. Length = len(n.snapshots).
    """
    if n.generators_t.p.empty:
        logger.warning("GetGridCFE: generators_t.p is empty (network not solved?). Returning zeros.")
        return [0.0] * len(n.snapshots)

    # Carriers with zero CO2 emissions in the network
    global_clean_carriers = [
        c for c in n.carriers.query("co2_emissions <= 0").index
        if c in n.generators.carrier.values
    ]

    total_clean = None
    total_all = None

    for bus in buses_with_ci_load:
        # Grid-only clean generators at this bus
        # Use the 'bus' column (not index name) because clustered networks
        # don't embed bus names in generator names.
        clean_gens = n.generators.loc[
            (n.generators.carrier.isin(global_clean_carriers))
            & (n.generators.bus == bus)
            & (~n.generators.index.str.contains(ci_identifier))
        ].index

        # All grid generators at this bus (no C&I)
        all_gens = n.generators.loc[
            (n.generators.bus == bus)
            & (~n.generators.index.str.contains(ci_identifier))
        ].index

        # Only include generators that appear in generators_t.p
        clean_gens = [g for g in clean_gens if g in n.generators_t.p.columns]
        all_gens = [g for g in all_gens if g in n.generators_t.p.columns]

        clean_gen = n.generators_t.p[clean_gens].sum(axis=1) if clean_gens else n.generators_t.p.iloc[:, 0] * 0
        all_gen = n.generators_t.p[all_gens].sum(axis=1) if all_gens else n.generators_t.p.iloc[:, 0] * 0

        total_clean = clean_gen if total_clean is None else total_clean + clean_gen
        total_all = all_gen if total_all is None else total_all + all_gen

    # Avoid division by zero: hours with zero total generation get GridCFE = 0
    grid_cfe = (total_clean / total_all.where(total_all > 0, other=1.0)).fillna(0.0)
    return grid_cfe.round(4).tolist()


# ---------------------------------------------------------------------------
# CFE constraint application
# ---------------------------------------------------------------------------

def apply_cfe_constraint(
    n: pypsa.Network,
    GridCFE: list,
    ci_buses: list,
    ci_identifier: str,
    CFE_Score: float,
    max_excess_export: float,
    use_clean_fraction: bool = False,
) -> pypsa.Network:
    """
    Apply the five 24/7 CFE constraints to the linopy model.

    Must be called *after* ``n.optimize.create_model()`` and *before*
    ``n.optimize.solve_model()``.  Equivalent usage:

    .. code-block:: python

        n.optimize.create_model()
        apply_cfe_constraint(n, GridCFE, ...)
        n.optimize.solve_model(solver_name=..., solver_options=...)

    The five constraints are:

    1. **Hourly energy balance** — every snapshot, the C&I bus must balance:
       ``Demand == PPA_Clean + PPA_Fossil - GridExport + GridImport
              + StorageDischarge - StorageCharge``

    2. **CFE annual target** — over the year, clean procurement >= CFE_Score x demand:
       ``(PPA_Clean - (GridExport - FossilDirtyExport)
          + GridImport x GridCFE).sum()
          >= (Demand + StorageCharge - StorageDischarge).sum() x CFE_Score``

    3. **Excess export cap** — limits sales back to grid:
       ``GridExport.sum() <= Demand.sum() x max_excess_export``

    4. **Battery charges only from clean PPA** (not dirty grid imports):
       ``PPA_Clean >= StorageCharge``

    5. **Dirty fraction of fossil PPA output must be exported:**
       ``GridExport >= FossilDirtyExport``

    Parameters
    ----------
    n : pypsa.Network
        Network with linopy model already created.
    GridCFE : list[float]
        Hourly grid CFE fractions (one per snapshot). Pass ``[0]*len(n.snapshots)``
        for the first iteration.
    ci_buses : list[str]
        Buses that have a C&I sub-system.
    ci_identifier : str
        Tag embedded in C&I component names (e.g. ``"C&I"``).
    CFE_Score : float
        Target hourly CFE fraction (e.g. 0.8 for 80% CFE).
    max_excess_export : float
        Maximum fraction of C&I annual demand that may be exported to the grid.
    use_clean_fraction : bool
        **Optional extension for partially-clean technologies (CCS, blended H2).**
        Default False — original behaviour where constraints 2 & 5 use
        ``CFE_Score`` as the fossil export factor (fossil PPA gets zero CFE credit).
        When True, each fossil PPA generator's ``clean_fraction`` attribute
        (set by ``PrepareNetworkForCFE(clean_fractions=...)``) is used to
        compute per-generator dirty fractions. A CCS plant with
        ``clean_fraction=0.90`` only has to export 10% of its output, and
        the remaining 90% counts as clean toward CFE matching.
        Has no effect if the palette is all-clean (no fossil PPA generators).

    Returns
    -------
    pypsa.Network
        Network with CFE constraints added to ``n.model``.
    """
    for bus in ci_buses:
        logger.info(
            f"Applying CFE constraints at bus '{bus}' "
            f"(CFE={CFE_Score:.0%}, GridCFE_mean={sum(GridCFE)/len(GridCFE):.3f}"
            f", use_clean_fraction={use_clean_fraction})"
        )

        # ------------------------------------------------------------------ #
        # Gather decision variable slices
        # NOTE: PyPSA 1.0+ uses 'name' as the component dimension (not
        #       'Generator' or 'Link' as in PyPSA 0.x).
        # ------------------------------------------------------------------ #
        CI_Demand = (
            n.loads_t.p_set
            .filter(regex=bus)
            .filter(regex=ci_identifier)
            .values.flatten()
        )

        CI_StorageCharge = (
            n.model.variables["Link-p"]
            .sel(name=[
                i for i in n.links.index
                if ci_identifier in i and "Charge" in i and bus in i
            ])
            .sum(dims="name")
        )

        CI_StorageDischarge = (
            n.model.variables["Link-p"]
            .sel(name=[
                i for i in n.links.index
                if ci_identifier in i and "Discharge" in i and bus in i
            ])
            .sum(dims="name")
        )

        CI_GridExport = (
            n.model.variables["Link-p"]
            .sel(name=[
                i for i in n.links.index
                if ci_identifier in i and "Export" in i and bus in i
            ])
            .sum(dims="name")
        )

        CI_GridImport = (
            n.model.variables["Link-p"]
            .sel(name=[
                i for i in n.links.index
                if ci_identifier in i and "Import" in i and bus in i
            ])
            .sum(dims="name")
        )

        # Clean PPA generators (zero CO2)
        CI_PPA_Clean = (
            n.model.variables["Generator-p"]
            .sel(name=[
                i for i in n.generators.index
                if ci_identifier in i and "PPA" in i and bus in i and "Clean" in i
            ])
            .sum(dims="name")
        )

        # Fossil PPA generators (non-zero CO2; e.g. CCS or H2 co-firing)
        fossil_ppa_gens = [
            i for i in n.generators.index
            if ci_identifier in i and "PPA" in i and bus in i and "Fossil" in i
        ]
        CI_PPA_Fossil = (
            n.model.variables["Generator-p"]
            .sel(name=fossil_ppa_gens)
            .sum(dims="name")
        ) if fossil_ppa_gens else _zero_like(CI_PPA_Clean)

        # ------------------------------------------------------------------ #
        # Compute the "dirty export" term for constraints 2 & 5.
        #
        # ORIGINAL BEHAVIOUR (use_clean_fraction=False):
        #   FossilDirtyExport = PPA_Fossil * CFE_Score
        #   All fossil output is treated as fully dirty; CFE_Score is used
        #   as a proxy export fraction. Fossil PPA gets zero net CFE credit.
        #
        # EXTENDED BEHAVIOUR (use_clean_fraction=True):
        #   FossilDirtyExport = sum_i( PPA_Fossil_i * dirty_fraction_i )
        #   where dirty_fraction_i = 1 - clean_fraction_i for each generator.
        #   A CCS plant with clean_fraction=0.90 only exports 10% of its
        #   output; the clean 90% counts toward CFE matching.
        # ------------------------------------------------------------------ #
        if use_clean_fraction and fossil_ppa_gens:
            # Per-generator weighted dirty export
            fossil_dirty_export = _zero_like(CI_PPA_Clean)
            for gen_name in fossil_ppa_gens:
                cf = n.generators.loc[gen_name, "clean_fraction"]
                if pd.isna(cf):
                    # No clean_fraction set — fall back to fully dirty
                    dirty_frac = 1.0
                    logger.warning(
                        f"  Generator '{gen_name}' has no clean_fraction; "
                        "treating as fully dirty (dirty_fraction=1.0)."
                    )
                else:
                    dirty_frac = 1.0 - float(cf)
                gen_var = (
                    n.model.variables["Generator-p"]
                    .sel(name=[gen_name])
                    .sum(dims="name")
                )
                fossil_dirty_export = fossil_dirty_export + gen_var * dirty_frac
            logger.info(
                f"  Using per-generator clean_fraction for {len(fossil_ppa_gens)} "
                f"fossil PPA generators."
            )
        else:
            # Original behaviour: uniform CFE_Score as export fraction
            fossil_dirty_export = CI_PPA_Fossil * CFE_Score

        # ------------------------------------------------------------------ #
        # Constraint 1 — Hourly energy balance
        # (unchanged by use_clean_fraction — this is just physical balance)
        # ------------------------------------------------------------------ #
        n.model.add_constraints(
            CI_Demand
            == CI_PPA_Clean + CI_PPA_Fossil
            - CI_GridExport + CI_GridImport
            + CI_StorageDischarge - CI_StorageCharge,
            name=f"cfe-constraint-hourly-matching-{bus}",
        )
        logger.debug(f"  [1] Hourly balance constraint added for {bus}")

        # ------------------------------------------------------------------ #
        # Constraint 2 — Annual CFE target
        # Uses fossil_dirty_export (= PPA_Fossil * CFE_Score or per-gen weighted)
        # ------------------------------------------------------------------ #
        n.model.add_constraints(
            (
                CI_PPA_Clean
                - (CI_GridExport - fossil_dirty_export)
                + CI_GridImport * list(GridCFE)
            ).sum()
            >= (
                (CI_StorageCharge - CI_StorageDischarge) + CI_Demand
            ).sum() * CFE_Score,
            name=f"cfe-constraint-target-{bus}",
        )
        logger.debug(f"  [2] CFE target constraint added for {bus} (score={CFE_Score})")

        # ------------------------------------------------------------------ #
        # Constraint 3 — Excess export cap
        # ------------------------------------------------------------------ #
        n.model.add_constraints(
            CI_GridExport.sum() <= sum(CI_Demand) * max_excess_export,
            name=f"cfe-constraint-excess-{bus}",
        )
        logger.debug(f"  [3] Excess export cap constraint added for {bus}")

        # ------------------------------------------------------------------ #
        # Constraint 4 — Storage charges only from clean PPA
        # ------------------------------------------------------------------ #
        n.model.add_constraints(
            CI_PPA_Clean >= CI_StorageCharge,
            name=f"cfe-constraint-storage-{bus}",
        )
        logger.debug(f"  [4] Clean-only storage charge constraint added for {bus}")

        # ------------------------------------------------------------------ #
        # Constraint 5 — Dirty fraction of fossil PPA must be exported
        # Uses fossil_dirty_export (= PPA_Fossil * CFE_Score or per-gen weighted)
        # ------------------------------------------------------------------ #
        n.model.add_constraints(
            CI_GridExport >= fossil_dirty_export,
            name=f"cfe-constraint-fossil-excess-{bus}",
        )
        logger.debug(f"  [5] Fossil export constraint added for {bus}")

    return n


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _zero_like(var):
    """Return a linopy expression that is identically zero, same shape as var."""
    return var * 0.0

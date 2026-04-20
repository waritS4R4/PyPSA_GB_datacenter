"""
CFE Network Preparation for PyPSA-GB.

Adds a virtual Commercial & Industrial (C&I) sub-system to an existing solved
PyPSA-GB network, representing a C&I customer procuring clean electricity via
Power Purchase Agreements (PPAs).

Ported from tza-google-cfe/src/cfe.py (TransitionZero).

Key differences from tza-google-cfe:
- Generator lookup is by `carrier` (PyPSA-GB convention) not `type` (tza-pypsa).
- tza-pypsa custom attributes (is_blend_or_ccs, generation_blend_share,
  min/max_utilisation_rate, start_up_cost, shut_down_cost, min_up_time,
  min_down_time) are not present in PyPSA-GB and are omitted.
- The GB palette contains only zero-emission technologies, so all PPA
  generators are tagged 'PPA-Clean'. The 'PPA-Fossil' path is preserved for
  future use (e.g. CCS or hydrogen co-firing palettes).
"""

import numpy as np
import pandas as pd
import pypsa
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Clean-carrier identification
# ---------------------------------------------------------------------------

CLEAN_CARRIERS = {
    # Renewables
    "wind_onshore", "wind_offshore", "Wind (Onshore)", "Wind (Offshore)",
    "onwind", "offwind",
    "solar_pv", "Solar", "solar",
    "small_hydro", "large_hydro", "Hydro", "hydro",
    "tidal_stream", "shoreline_wave", "tidal_lagoon", "marine",
    "geothermal",
    # Low-carbon firm
    "nuclear", "PWR", "AGR",
    # Biomass / biogas (carbon-neutral assumption, consistent with GB policy)
    "biomass", "Bioenergy", "biogas", "landfill_gas", "sewage_gas",
    "advanced_biofuel",
    # Hydrogen (green)
    "H2", "hydrogen", "H2_turbine", "fuel_cell",
    # Storage (zero direct emissions)
    "battery", "Battery", "LAES", "CAES", "pumped_hydro",
    "Pumped Storage", "Pumped_Storage_Hydroelectricity",
}


def _carrier_is_clean(network: pypsa.Network, carrier: str) -> bool:
    """
    Return True if a carrier has zero (or negative) CO2 emissions.

    Checks the network's carriers table first, then falls back to the
    hard-coded CLEAN_CARRIERS set so the function works even when not all
    carriers have been registered.
    """
    if carrier in network.carriers.index:
        return network.carriers.loc[carrier, "co2_emissions"] <= 0.0
    return carrier in CLEAN_CARRIERS


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def PrepareNetworkForCFE(
    network: pypsa.Network,
    buses_with_ci_load: list,
    ci_load_fraction: float,
    technology_palette: list,
    p_nom_extendable: bool = True,
    ci_identifier: str = "C&I",
    clean_fractions: dict | None = None,
    ppa_capital_costs: dict | None = None,
) -> pypsa.Network:
    """
    Prepare a PyPSA-GB network for 24/7 CFE modelling.

    Creates a virtual C&I sub-system for each requested bus, consisting of:
    - A dedicated C&I bus (``{bus} C&I Grid``)
    - A storage intermediate bus (``{bus} C&I Storage``)
    - Virtual import / export links connecting the C&I bus to the main grid
    - Virtual storage charge / discharge links
    - PPA generators and storage units drawn from ``technology_palette``

    The C&I load is peeled off the main bus load to avoid double-counting.

    Parameters
    ----------
    network : pypsa.Network
        Solved (or unsolved) PyPSA-GB baseline network.
    buses_with_ci_load : list[str]
        Names of buses that will host C&I sub-systems.
    ci_load_fraction : float
        Fraction of each bus's load assigned to the C&I customer (e.g. 0.05).
    technology_palette : list[str]
        Carrier names of technologies the C&I customer may procure via PPA.
        Each must match a carrier present in ``network.generators`` or
        ``network.storage_units`` at the target bus.
    p_nom_extendable : bool
        Whether PPA generator/link capacities are optimisable. Default True.
    ci_identifier : str
        String tag embedded in all C&I component names. Default ``"C&I"``.
    clean_fractions : dict or None
        Optional mapping of carrier name -> clean fraction (0.0 to 1.0) for
        partially-clean technologies like CCS or blended hydrogen.
        Example: ``{"gas_ccs": 0.90}`` means 90% of CCS output is clean.
        If None (default), clean carriers get 1.0 and fossil carriers get 0.0
        — the original behaviour where fossil PPA contributes zero CFE credit.
        Only takes effect when ``use_clean_fraction=True`` is passed to
        ``apply_cfe_constraint()``.
    ppa_capital_costs : dict or None
        Optional mapping of carrier name -> capital_cost (£/MW/year) for PPA
        generators. Overrides the capital_cost copied from existing generators,
        which is typically 0 for already-built assets. Without this, extendable
        PPA generators get zero capital cost and the optimizer builds unlimited
        capacity. Example: ``{"wind_onshore": 100000, "solar_pv": 60000}``.

    Returns
    -------
    pypsa.Network
        Modified network with C&I sub-systems integrated.

    Raises
    ------
    ValueError
        If a palette technology is not found in generators or storage_units.
    """
    # Ensure the custom clean_fraction column exists on generators
    if "clean_fraction" not in network.generators.columns:
        network.generators["clean_fraction"] = np.nan
    for bus in buses_with_ci_load:
        logger.info(f"Adding C&I sub-system to bus: {bus}")

        ci_bus_name = f"{bus} {ci_identifier} Grid"
        ci_load_name = f"{bus} {ci_identifier} Load"
        ci_storage_bus_name = f"{bus} {ci_identifier} Storage"

        # ------------------------------------------------------------------ #
        # STEP 1 — Add C&I buses
        # ------------------------------------------------------------------ #
        x0 = network.buses.loc[bus, "x"] if bus in network.buses.index else 0.0
        y0 = network.buses.loc[bus, "y"] if bus in network.buses.index else 0.0

        network.add("Bus", ci_bus_name, x=x0 + 0.5, y=y0 + 0.5)
        network.add("Bus", ci_storage_bus_name, x=x0 - 0.5, y=y0 - 0.5)

        # ------------------------------------------------------------------ #
        # STEP 2 — Peel C&I load off the main bus
        # ------------------------------------------------------------------ #
        main_load_col = bus  # p_set columns are named after the bus load
        if main_load_col in network.loads_t.p_set.columns:
            ci_p_set = network.loads_t.p_set[main_load_col] * ci_load_fraction
        else:
            # Fallback: find the first load attached to this bus
            bus_loads = network.loads.loc[network.loads.bus == bus].index
            if len(bus_loads) == 0:
                raise ValueError(f"No load found on bus '{bus}'.")
            main_load_col = bus_loads[0]
            ci_p_set = network.loads_t.p_set[main_load_col] * ci_load_fraction

        network.add("Load", ci_load_name, bus=ci_bus_name, p_set=ci_p_set)

        # Subtract C&I portion from the original bus to avoid double-counting
        network.loads_t.p_set[main_load_col] = (
            network.loads_t.p_set[main_load_col] - ci_p_set
        )

        # ------------------------------------------------------------------ #
        # STEP 3 — Virtual grid links (import / export)
        # ------------------------------------------------------------------ #
        _add_link(
            network,
            name=f"{bus} {ci_identifier} Grid Imports",
            bus0=bus,
            bus1=ci_bus_name,
            p_nom_extendable=True,   # always extendable to prevent infeasibility
        )
        _add_link(
            network,
            name=f"{bus} {ci_identifier} Grid Exports",
            bus0=ci_bus_name,
            bus1=bus,
            p_nom_extendable=p_nom_extendable,
        )

        # ------------------------------------------------------------------ #
        # STEP 4 — Virtual storage links (charge / discharge)
        # ------------------------------------------------------------------ #
        _add_link(
            network,
            name=f"{bus} {ci_identifier} Storage Charge",
            bus0=ci_bus_name,
            bus1=ci_storage_bus_name,
            p_nom_extendable=p_nom_extendable,
        )
        _add_link(
            network,
            name=f"{bus} {ci_identifier} Storage Discharge",
            bus0=ci_storage_bus_name,
            bus1=ci_bus_name,
            p_nom_extendable=p_nom_extendable,
        )

        # ------------------------------------------------------------------ #
        # STEP 5 — PPA generators and storage from the technology palette
        # ------------------------------------------------------------------ #
        for technology in technology_palette:
            if _is_generator_carrier(network, technology, bus):
                _add_ppa_generators(
                    network, bus, ci_bus_name, technology,
                    p_nom_extendable, ci_identifier,
                    clean_fractions=clean_fractions,
                    ppa_capital_costs=ppa_capital_costs,
                )
            elif _is_storage_carrier(network, technology, bus):
                _add_ppa_storage(
                    network, bus, ci_storage_bus_name, technology,
                    p_nom_extendable, ci_identifier,
                    ppa_capital_costs=ppa_capital_costs,
                )
            else:
                raise ValueError(
                    f"Technology '{technology}' not found as generator or "
                    f"storage carrier at bus '{bus}'. "
                    f"Available generator carriers: "
                    f"{sorted(network.generators.loc[network.generators.bus == bus, 'carrier'].unique())}. "
                    f"Available storage carriers: "
                    f"{sorted(network.storage_units.loc[network.storage_units.bus == bus, 'carrier'].unique())}."
                )

    return network


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _add_link(network, name, bus0, bus1, p_nom_extendable):
    """Add a virtual Link with small costs to prevent infeasibilities."""
    network.add(
        "Link",
        name,
        bus0=bus0,
        bus1=bus1,
        p_nom=0,
        p_nom_extendable=p_nom_extendable,
        marginal_cost=0.01,
        capital_cost=0.01,
    )


def _is_generator_carrier(network, carrier, bus):
    """True if ``carrier`` appears in generators attached to ``bus``."""
    mask = (network.generators.carrier == carrier) & (network.generators.bus == bus)
    return mask.any()


def _is_storage_carrier(network, carrier, bus):
    """True if ``carrier`` appears in storage_units attached to ``bus``."""
    mask = (
        (network.storage_units.carrier == carrier)
        & (network.storage_units.bus == bus)
    )
    return mask.any()


def _get_generator_params(network, carrier, bus):
    """
    Extract representative parameters for a generator carrier at a bus.

    Prefers extendable units (new-build); falls back to all units of that
    carrier if none are extendable.
    """
    mask_ext = (
        (network.generators.carrier == carrier)
        & (network.generators.bus == bus)
        & (network.generators.p_nom_extendable)
    )
    mask_all = (
        (network.generators.carrier == carrier)
        & (network.generators.bus == bus)
    )

    subset = network.generators.loc[mask_ext if mask_ext.any() else mask_all]
    if subset.empty:
        raise ValueError(
            f"No generator with carrier='{carrier}' found at bus='{bus}'."
        )

    # Take first representative unit
    row = subset.iloc[0]
    params = row.to_dict()
    generator_name = subset.index[0]
    return params, generator_name, subset.index.tolist()


def _get_capacity_factor(network, generator_names):
    """
    Return hourly capacity factors for a list of generators.

    If time-varying p_max_pu exists, returns the first column's values.
    Otherwise returns a scalar 1.0 (dispatchable unit, unconstrained).
    """
    available = [g for g in generator_names if g in network.generators_t.p_max_pu.columns]
    if available:
        return network.generators_t.p_max_pu[available[0]].values
    # Scalar p_max_pu from static table
    p_max_pu_static = network.generators.loc[generator_names[0], "p_max_pu"]
    if isinstance(p_max_pu_static, (int, float)):
        return float(p_max_pu_static)
    return 1.0


def _add_ppa_generators(network, bus, ci_bus_name, carrier,
                        p_nom_extendable, ci_identifier,
                        clean_fractions=None, ppa_capital_costs=None):
    """
    Add PPA generator(s) for a given carrier to the C&I bus.

    Each generator is tagged either 'PPA-Clean' or 'PPA-Fossil' based on the
    carrier's CO2 emissions, so the CFE constraints can distinguish them.

    A custom ``clean_fraction`` attribute is stored on each PPA generator:
    - 1.0 for fully clean carriers (wind, solar, nuclear, ...)
    - 0.0 for fully fossil carriers (unabated gas)
    - 0.0–1.0 for partially clean carriers (CCS, blended H2), taken from
      the ``clean_fractions`` dict if provided.
    This attribute is only used when ``use_clean_fraction=True`` is passed
    to ``apply_cfe_constraint()``.
    """
    params, _, generator_names = _get_generator_params(network, carrier, bus)
    cf = _get_capacity_factor(network, generator_names)

    # Override capital_cost if provided — existing generators typically have
    # capital_cost=0 (already built), which causes unbounded PPA capacity.
    if ppa_capital_costs and carrier in ppa_capital_costs:
        params["capital_cost"] = ppa_capital_costs[carrier]

    is_clean = _carrier_is_clean(network, carrier)
    tag = "PPA-Clean" if is_clean else "PPA-Fossil"
    name = f"{ci_bus_name}-{carrier}-PPA-{tag.split('-')[1]}"

    # Determine clean_fraction for this generator
    if clean_fractions and carrier in clean_fractions:
        # Explicitly provided (e.g. gas_ccs: 0.90)
        cf_value = float(clean_fractions[carrier])
    elif is_clean:
        cf_value = 1.0
    else:
        cf_value = 0.0

    # Core PyPSA generator attributes — only those present in standard PyPSA
    kwargs = dict(
        carrier=carrier,
        bus=ci_bus_name,
        p_nom=0,
        p_nom_min=0,
        p_nom_extendable=p_nom_extendable,
        p_max_pu=cf,
        p_min_pu=params.get("p_min_pu", 0.0),
        efficiency=params.get("efficiency", 1.0),
        ramp_limit_up=params.get("ramp_limit_up", np.nan),
        ramp_limit_down=params.get("ramp_limit_down", np.nan),
        capital_cost=params.get("capital_cost", 0.0),
        marginal_cost=params.get("marginal_cost", 0.0),
        build_year=int(params.get("build_year", 2030)),
        lifetime=params.get("lifetime", 25.0),
    )

    # Strip NaN ramp limits (PyPSA treats NaN as "no constraint")
    if np.isnan(kwargs["ramp_limit_up"]):
        kwargs.pop("ramp_limit_up")
    if np.isnan(kwargs["ramp_limit_down"]):
        kwargs.pop("ramp_limit_down")

    # Avoid duplicate names
    if name in network.generators.index:
        name = f"{name}-2"

    network.add("Generator", name, **kwargs)

    # Store clean_fraction as a custom attribute on the generators DataFrame.
    # This is a non-standard PyPSA column — used only by apply_cfe_constraint()
    # when use_clean_fraction=True.
    network.generators.loc[name, "clean_fraction"] = cf_value

    logger.info(f"  Added PPA generator: {name} ({tag}, clean_fraction={cf_value:.2f})")


def _add_ppa_storage(network, bus, ci_storage_bus_name, carrier,
                     p_nom_extendable, ci_identifier,
                     ppa_capital_costs=None):
    """
    Add a PPA storage unit for a given carrier to the C&I storage bus.
    """
    mask = (
        (network.storage_units.carrier == carrier)
        & (network.storage_units.bus == bus)
        & (network.storage_units.p_nom_extendable)
    )
    if not mask.any():
        mask = (
            (network.storage_units.carrier == carrier)
            & (network.storage_units.bus == bus)
        )

    subset = network.storage_units.loc[mask]
    if subset.empty:
        raise ValueError(
            f"No storage_unit with carrier='{carrier}' at bus='{bus}'."
        )

    row = subset.iloc[0]
    name = f"{ci_storage_bus_name}-{carrier}-PPA"

    # Override capital_cost if provided
    storage_capital_cost = row.get("capital_cost", 0.0)
    if ppa_capital_costs and carrier in ppa_capital_costs:
        storage_capital_cost = ppa_capital_costs[carrier]

    if name in network.storage_units.index:
        name = f"{name}-2"

    network.add(
        "StorageUnit",
        name,
        bus=ci_storage_bus_name,
        carrier=carrier,
        p_nom=0,
        p_nom_extendable=p_nom_extendable,
        cyclic_state_of_charge=True,
        max_hours=row.get("max_hours", 4.0),
        capital_cost=storage_capital_cost,
        marginal_cost=row.get("marginal_cost", 0.0),
        efficiency_store=row.get("efficiency_store", 0.9),
        efficiency_dispatch=row.get("efficiency_dispatch", 0.9),
        standing_loss=row.get("standing_loss", 0.0),
        lifetime=row.get("lifetime", 20.0),
        build_year=int(row.get("build_year", 2030)),
    )
    logger.info(f"  Added PPA storage: {name}")

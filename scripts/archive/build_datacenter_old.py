# scripts/datacenter/build_datacenter.py

import sys
from pathlib import Path

import pypsa
import pandas as pd

PROJECT_ROOT = Path("/localdisk/home/s2748442")
sys.path.insert(0, str(PROJECT_ROOT))

from pypsa_datacenter.components import (
    add_datacenter,
    add_virtual_links,
    add_dsm,
    revert_link_signs,
)

from scripts.datacenter.helpers import nearest_bus
from scripts.utilities.network_io import load_network


def get_value(row, key, default=None):
    """Return row value unless missing/NaN."""
    if key not in row or pd.isna(row[key]):
        return default
    return row[key]

# read res profiles for all data centers from CSV and return as a DataFrame
def _read_dc_res_profiles(dc_config, snapshots):
    """
    Read data center renewable availability profiles from CSV.

    Expected CSV format:
        datetime, datacenter_DC_SCT_solar, datacenter_DC_SCT_onwind, ...

    or:
        datacenter_DC_SCT_solar, datacenter_DC_SCT_onwind, ...

    Each column should contain p_max_pu values for the full year.
    """

    profile_file = dc_config.get("dc_res_profile", None)

    if profile_file is None:
        print("No dc_res_profile file provided. Using default RES profiles.")
        return None

    profile_path = Path(profile_file)

    if not profile_path.is_absolute():
        profile_path = PROJECT_ROOT / profile_path

    if not profile_path.exists():
        raise FileNotFoundError(f"Data center RES profile file not found: {profile_path}")

    print(f"Reading data center RES profiles from: {profile_path}")

    df = pd.read_csv(profile_path)

    # If CSV has a datetime column, use it as index
    datetime_cols = [
        c for c in df.columns
        if c.lower() in ["datetime", "snapshot", "time", "timestamp"]
    ]

    if datetime_cols:
        time_col = datetime_cols[0]
        df[time_col] = pd.to_datetime(df[time_col])
        df = df.set_index(time_col)

    # Align profile index to network snapshots
    if len(df) != len(snapshots):
        raise ValueError(
            f"RES profile length mismatch. "
            f"CSV has {len(df)} rows, but network has {len(snapshots)} snapshots."
        )

    df.index = snapshots

    return df

# insert RES profiles for a single data center into a dictionary keyed by carrier
def _get_dc_res_profiles_for_site(
    dc_res_profiles,
    dc_name,
    raw_dc_name,
    allowed_carriers=None,
):
    """
    Extract RES profiles for one data center.

    Supports columns like:
        datacenter_DC_SCT_solar
        datacenter_DC_SCT_onwind

    Also supports:
        DC_SCT_solar
        DC_SCT_onwind

    Returns
    -------
    site_res_profiles : dict
        Example:
            {
                "solar": pd.Series(...),
                "onwind": pd.Series(...)
            }

    site_clean_techs : list
        Example:
            ["solar", "onwind"]
    """

    if dc_res_profiles is None:
        return None, []

    site_res_profiles = {}

    prefixes = [
        f"{dc_name}_",
        f"{raw_dc_name}_",
    ]

    for col in dc_res_profiles.columns:
        matched_prefix = None

        for prefix in prefixes:
            if col.startswith(prefix):
                matched_prefix = prefix
                break

        if matched_prefix is None:
            continue

        carrier = col.replace(matched_prefix, "", 1)

        if allowed_carriers is not None and len(allowed_carriers) > 0:
            if carrier not in allowed_carriers:
                continue

        site_res_profiles[carrier] = dc_res_profiles[col].astype(float)

    site_clean_techs = list(site_res_profiles.keys())

    if site_clean_techs:
        print(f"Found RES profiles for {dc_name}: {site_clean_techs}")
    else:
        print(f"No RES profiles found for {dc_name}")

    return site_res_profiles, site_clean_techs


# Load input network (.pkl or .nc)
n = load_network(snakemake.input.network)

# Datacenter config must be passed by Snakemake rule through params
dc_config = snakemake.params.dc_config

if dc_config is None:
    raise ValueError(
        "Missing datacenter configuration. "
        "Pass it from the Snakemake rule using params: "
        "dc_config=lambda w: get_datacenter_config(w.scenario)"
    )

dc_names = []

# Check whether datacenters are enabled
if dc_config.get("enabled", False):

    dc_table = pd.read_csv(dc_config["sites_file"])
    defaults = dc_config.get("defaults", {})

    # ------------------------------------------------------------
    # Read data center renewable profiles
    # ------------------------------------------------------------
    dc_res_profiles = _read_dc_res_profiles(dc_config, n.snapshots)

    is_zonal = len(n.buses) < 50 and len(n.lines) == 0 and len(n.links) > 0

    for _, dc in dc_table.iterrows():

        raw_dc_name = str(dc["name"])
        dc_name = f"datacenter_{raw_dc_name}"

        # Check if zonal use the grid_bus or zonal_bus column, otherwise find nearest bus
        # if is_zonal:
        #     grid_bus = get_value(dc, "grid_bus", get_value(dc, "zonal_bus"))
        #     if grid_bus is None:
        #         raise KeyError(
        #             "Expected 'grid_bus' or legacy 'zonal_bus' "
        #             "in datacenter sites CSV for zonal networks"
        #         )
        # else:

        # Calculate connected grid bus based on lat/lon and carrier type (AC/DC)
        grid_bus = nearest_bus(
            n,
            lon=float(dc["lon"]),
            lat=float(dc["lat"]),
            carrier=dc_config.get("bus_mapping", {}).get("carrier", "AC"),
        )

        # ------------------------------------------------------------
        # Extract renewable profiles for this data center
        # ------------------------------------------------------------
        default_clean_techs = defaults.get("clean_techs", [])

        site_res_profiles, site_clean_techs = _get_dc_res_profiles_for_site(
            dc_res_profiles=dc_res_profiles,
            dc_name=dc_name,
            raw_dc_name=raw_dc_name,
            allowed_carriers=default_clean_techs,
        )

        # If profiles exist in dc_res_profile, use those carriers.
        # Otherwise fall back to defaults["clean_techs"].
        clean_techs = (
            site_clean_techs
            if len(site_clean_techs) > 0
            else default_clean_techs
        )

        add_datacenter(
            n,
            name=dc_name,
            grid_bus=grid_bus,
            load_mw=float(dc["load_mw"]),
            profile_shape=get_value(
                dc,
                "profile_shape",
                defaults.get("profile_shape", "baseload"),
            ),
            clean_techs=clean_techs,
            storage_techs=defaults.get("storage_techs", []),
            extendable=defaults.get("extendable", False),
            battery_params=defaults.get("battery_params", None),
            res_capital_costs=defaults.get("res_capital_costs", None),
            res_profiles=site_res_profiles,
            subtract_from_grid_load=defaults.get("subtract_from_grid_load", False),
        )

        dc_names.append(dc_name)

    flex = dc_config.get("flexibility", {})

    if flex.get("enabled", False):

        if flex.get("spatial_shifting", False):
            add_virtual_links(n, dc_names)

        if flex.get("temporal_shifting", False):
            add_dsm(n, dc_names)

        if flex.get("spatial_shifting", False) or flex.get("temporal_shifting", False):
            revert_link_signs(n)

n.export_to_netcdf(snakemake.output.network)
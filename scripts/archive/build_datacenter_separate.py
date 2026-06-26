# scripts/datacenter/build_datacenter.py

import sys
from pathlib import Path

import pandas as pd
import yaml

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


# ============================================================
# Standalone test paths
# ============================================================

INPUT_NETWORK = PROJECT_ROOT / "PyPSA_GB_datacenter/resources/network/HT30_zonal_no_flex.nc"
DC_CONFIG_FILE = PROJECT_ROOT / "PyPSA_GB_datacenter/config/defaults.yaml"
OUTPUT_NETWORK = PROJECT_ROOT / "PyPSA_GB_datacenter/resources/network/datacenter_test.nc"




def get_value(row, key, default=None):
    """Return row value unless missing/NaN."""
    if key not in row or pd.isna(row[key]):
        return default
    return row[key]


def resolve_path(path):
    """Resolve relative paths from the PyPSA_GB_datacenter repo."""
    path = Path(path)

    if path.is_absolute():
        return path

    return PROJECT_ROOT / "PyPSA_GB_datacenter" / path


def load_dc_config(config_file):
    """Load datacenter_config.yaml."""
    config_file = Path(config_file)

    if not config_file.exists():
        raise FileNotFoundError(f"Datacenter config not found: {config_file}")

    with open(config_file, "r") as f:
        config = yaml.safe_load(f)

    if "datacenters" in config:
        return config["datacenters"]

    return config


def _read_dc_res_profiles(dc_config, snapshots):
    """
    Read data center renewable availability profiles from CSV.

    Expected columns:
        datetime,
        datacenter_DC_SCT_solar,
        datacenter_DC_SCT_onwind,
        ...
    """

    profile_file = dc_config.get("dc_res_profile", None)

    if profile_file is None:
        print("No dc_res_profile file provided. Using default RES profiles.")
        return None

    profile_path = resolve_path(profile_file)

    if not profile_path.exists():
        raise FileNotFoundError(f"Data center RES profile file not found: {profile_path}")

    print(f"Reading data center RES profiles from: {profile_path}")

    df = pd.read_csv(profile_path)

    datetime_cols = [
        c for c in df.columns
        if c.lower() in ["datetime", "snapshot", "time", "timestamp"]
    ]

    if datetime_cols:
        time_col = datetime_cols[0]
        df[time_col] = pd.to_datetime(df[time_col])
        df = df.set_index(time_col)

    if len(df) != len(snapshots):
        raise ValueError(
            f"RES profile length mismatch. "
            f"CSV has {len(df)} rows, but network has {len(snapshots)} snapshots."
        )

    df.index = snapshots

    return df


def _get_dc_res_profiles_for_site(
    dc_res_profiles,
    dc_name,
    raw_dc_name,
    allowed_carriers=None,
):
    """
    Extract RES profiles for one data center.

    Supports:
        datacenter_DC_SCT_solar
        datacenter_DC_SCT_onwind

    Also supports:
        DC_SCT_solar
        DC_SCT_onwind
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


def print_datacenter_check(n):
    """
    Print components created for data centers.
    """

    print("\n" + "=" * 80)
    print("DATACENTER BUILD CHECK")
    print("=" * 80)

    print("\nDatacenter buses:")
    dc_buses = n.buses[n.buses.index.str.startswith("datacenter_")]
    print(dc_buses.index.tolist())

    print("\nDatacenter loads:")
    dc_loads = n.loads[n.loads.index.str.startswith("datacenter_")]
    print(dc_loads[["bus", "carrier"]])

    print("\nDatacenter generators:")
    dc_generators = n.generators[n.generators.index.str.startswith("datacenter_")]
    if len(dc_generators) > 0:
        print(dc_generators[["bus", "carrier", "p_nom_extendable", "capital_cost", "marginal_cost"]])
    else:
        print("No datacenter generators found.")

    print("\nDatacenter links:")
    dc_links = n.links[
        n.links.index.str.contains("datacenter_", regex=False)
        | n.links.bus0.astype(str).str.contains("datacenter_", regex=False)
        | n.links.bus1.astype(str).str.contains("datacenter_", regex=False)
    ]

    if len(dc_links) > 0:
        link_cols = [c for c in ["bus0", "bus1", "carrier", "p_nom", "p_nom_extendable", "efficiency"] if c in dc_links.columns]
        print(dc_links[link_cols])
    else:
        print("No datacenter links found.")

    print("\nSummary:")
    print(f"Number of datacenter buses:      {len(dc_buses)}")
    print(f"Number of datacenter loads:      {len(dc_loads)}")
    print(f"Number of datacenter generators: {len(dc_generators)}")
    print(f"Number of datacenter links:      {len(dc_links)}")

    print("=" * 80 + "\n")


def main():

    print(f"Input network: {INPUT_NETWORK}")
    print(f"Datacenter config: {DC_CONFIG_FILE}")
    print(f"Output network: {OUTPUT_NETWORK}")

    n = load_network(INPUT_NETWORK)
    dc_config = load_dc_config(DC_CONFIG_FILE)

    # debug
    defaults = dc_config.get("defaults", {})
    print("Loaded datacenter defaults:")
    print(defaults)

    print("Default clean techs:")
    print(defaults.get("clean_techs", []))

    dc_names = []

    if dc_config.get("enabled", False):

        dc_table_path = resolve_path(dc_config["sites_file"])
        dc_table = pd.read_csv(dc_table_path)

        print(f"Reading datacenter sites from: {dc_table_path}")

        defaults = dc_config.get("defaults", {})

        dc_res_profiles = _read_dc_res_profiles(dc_config, n.snapshots)

        print("Bus mapping mode: always using nearest_bus() based on lon/lat.")
        
        for _, dc in dc_table.iterrows():

            raw_dc_name = str(dc["name"])
            dc_name = f"datacenter_{raw_dc_name}"

            grid_bus = nearest_bus(
                n,
                lon=float(dc["lon"]),
                lat=float(dc["lat"]),
                carrier=dc_config.get("bus_mapping", {}).get("carrier", "AC"),
            )

            print(f"\nAdding {dc_name}")
            print(f"Connected grid bus: {grid_bus}")

            default_clean_techs = defaults.get("clean_techs", [])

            site_res_profiles, site_clean_techs = _get_dc_res_profiles_for_site(
                dc_res_profiles=dc_res_profiles,
                dc_name=dc_name,
                raw_dc_name=raw_dc_name,
                allowed_carriers=default_clean_techs,
            )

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
                print("\nAdding virtual links for spatial shifting.")
                add_virtual_links(n, dc_names)

            if flex.get("temporal_shifting", False):
                print("\nAdding DSM for temporal shifting.")
                add_dsm(n, dc_names)

            if flex.get("spatial_shifting", False) or flex.get("temporal_shifting", False):
                print("\nReverting link signs.")
                revert_link_signs(n)

    else:
        print("Datacenters disabled in config.")

    print_datacenter_check(n)

    print(f"Exporting test network to: {OUTPUT_NETWORK}")
    n.export_to_netcdf(OUTPUT_NETWORK)

    print("Done.")


if __name__ == "__main__":
    main()
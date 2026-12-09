# scripts/datacenter/build_datacenter.py

import sys
from pathlib import Path

import pandas as pd

USER_ROOT = Path("/localdisk/home/s2748442")
REPO_ROOT = USER_ROOT / "PyPSA_GB_datacenter"

sys.path.insert(0, str(USER_ROOT))

from pypsa_datacenter.components import (
    add_datacenter,
    add_virtual_links,
    add_dsm,
    revert_link_signs,
)
from scripts.datacenter.ukpn_profiles import ukpn_load_profile

# Profile shapes routed through ukpn_load_profile() instead of add_datacenter internals
UKPN_PROFILE_SHAPES = {"colocated", "enterprise", "all", "flat", "variable", "ukpn_standard"}

from scripts.datacenter.helpers import nearest_bus
from scripts.utilities.network_io import load_network

def get_value(row, key, default=None):
    """Return row value unless missing/NaN."""
    if key not in row or pd.isna(row[key]):
        return default
    return row[key]


def resolve_path(path):
    """
    Resolve relative paths from the PyPSA_GB_datacenter repository root.

    This is needed because config entries usually look like:
        resources/datacenters/dc_parameters.csv
        resources/datacenters/dc_res_profile.csv
    """
    path = Path(path)

    if path.is_absolute():
        return path

    return REPO_ROOT / path

def normalise_dc_config(dc_config):
    """
    Accept either the datacenters block directly or a full config containing
    a top-level 'datacenters' key.
    """
    if dc_config is None:
        raise ValueError(
            "Missing datacenter configuration. "
            "Pass it from the Snakemake rule using params: "
            "dc_config=lambda w: get_datacenter_config(w.scenario)"
        )

    if "datacenters" in dc_config:
        return dc_config["datacenters"]

    return dc_config


def _read_dc_res_profiles(dc_config, snapshots):
    """
    Read data center renewable availability profiles from CSV.

    Expected columns:
        datetime,
        datacenter_DC_SCT_solar,
        datacenter_DC_SCT_onwind,
        ...

    Each renewable profile column is interpreted as p_max_pu.
    """
    profile_file = dc_config.get("dc_res_profile", None)

    if profile_file is None:
        print("No dc_res_profile file provided. Using default RES profiles.")
        return None

    profile_path = resolve_path(profile_file)

    if not profile_path.exists():
        raise FileNotFoundError(
            f"Data center RES profile file not found: {profile_path}"
        )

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

    # Use the network snapshot index so PyPSA receives aligned time series.
    df.index = snapshots

    print(f"RES profile rows: {len(df)}")
    print(f"RES profile columns: {list(df.columns)}")

    return df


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


# def print_datacenter_check(n):
#     """Print components created for data centers."""
#     print("\n" + "=" * 80)
#     print("DATACENTER BUILD CHECK")
#     print("=" * 80)

#     print("\nDatacenter buses:")
#     dc_buses = n.buses[n.buses.index.str.startswith("datacenter_")]
#     print(dc_buses.index.tolist())

#     print("\nDatacenter loads:")
#     dc_loads = n.loads[n.loads.index.str.startswith("datacenter_")]
#     if len(dc_loads) > 0:
#         load_cols = [c for c in ["bus", "carrier"] if c in dc_loads.columns]
#         print(dc_loads[load_cols])
#     else:
#         print("No datacenter loads found.")

#     print("\nDatacenter generators:")
#     dc_generators = n.generators[n.generators.index.str.startswith("datacenter_")]
#     if len(dc_generators) > 0:
#         gen_cols = [
#             c for c in [
#                 "bus", "carrier", "p_nom", "p_nom_extendable",
#                 "capital_cost", "marginal_cost"
#             ]
#             if c in dc_generators.columns
#         ]
#         print(dc_generators[gen_cols])
#     else:
#         print("No datacenter generators found.")

#     print("\nDatacenter links:")
#     dc_links = n.links[
#         n.links.index.astype(str).str.contains("datacenter_", regex=False)
#         | n.links.bus0.astype(str).str.contains("datacenter_", regex=False)
#         | n.links.bus1.astype(str).str.contains("datacenter_", regex=False)
#     ]

#     if len(dc_links) > 0:
#         link_cols = [
#             c for c in [
#                 "bus0", "bus1", "carrier", "p_nom",
#                 "p_nom_extendable", "efficiency"
#             ]
#             if c in dc_links.columns
#         ]
#         print(dc_links[link_cols])
#     else:
#         print("No datacenter links found.")

#     print("\nSummary:")
#     print(f"Number of datacenter buses:      {len(dc_buses)}")
#     print(f"Number of datacenter loads:      {len(dc_loads)}")
#     print(f"Number of datacenter generators: {len(dc_generators)}")
#     print(f"Number of datacenter links:      {len(dc_links)}")
#     print("=" * 80 + "\n")

def print_datacenter_check(n):
    """Print components created for data centers, including connected grid buses."""
    print("\n" + "=" * 80)
    print("DATACENTER BUILD CHECK")
    print("=" * 80)

    print("\nDatacenter buses:")
    dc_buses = n.buses[n.buses.index.astype(str).str.startswith("datacenter_")]
    print(dc_buses.index.tolist())

    # -------------------------------------------------------------------------
    # Datacenter-to-grid bus mapping
    # -------------------------------------------------------------------------
    print("\nDatacenter grid-bus connections:")

    dc_links_for_mapping = n.links[
        n.links.index.astype(str).str.contains("datacenter_", regex=False)
        | n.links.bus0.astype(str).str.contains("datacenter_", regex=False)
        | n.links.bus1.astype(str).str.contains("datacenter_", regex=False)
    ]

    dc_grid_mapping = []

    for dc_bus in dc_buses.index:
        connected_links = dc_links_for_mapping[
            (dc_links_for_mapping.bus0.astype(str) == dc_bus)
            | (dc_links_for_mapping.bus1.astype(str) == dc_bus)
        ]

        grid_buses = set()

        for _, link in connected_links.iterrows():
            bus0 = str(link["bus0"])
            bus1 = str(link["bus1"])

            if bus0 == dc_bus and not bus1.startswith("datacenter_"):
                grid_buses.add(bus1)

            if bus1 == dc_bus and not bus0.startswith("datacenter_"):
                grid_buses.add(bus0)

        if len(grid_buses) == 0:
            grid_bus = "NOT FOUND"
        else:
            grid_bus = ", ".join(sorted(grid_buses))

        dc_grid_mapping.append(
            {
                "datacenter_bus": dc_bus,
                "connected_grid_bus": grid_bus,
                "number_of_links": len(connected_links),
            }
        )

    if len(dc_grid_mapping) > 0:
        print(pd.DataFrame(dc_grid_mapping).set_index("datacenter_bus"))
    else:
        print("No datacenter grid-bus connections found.")

    print("\nDatacenter loads:")
    dc_loads = n.loads[n.loads.index.astype(str).str.startswith("datacenter_")]
    if len(dc_loads) > 0:
        load_cols = [c for c in ["bus", "carrier"] if c in dc_loads.columns]
        print(dc_loads[load_cols])
    else:
        print("No datacenter loads found.")

    print("\nDatacenter generators:")
    dc_generators = n.generators[
        n.generators.index.astype(str).str.startswith("datacenter_")
    ]
    if len(dc_generators) > 0:
        gen_cols = [
            c for c in [
                "bus", "carrier", "p_nom", "p_nom_extendable",
                "capital_cost", "marginal_cost"
            ]
            if c in dc_generators.columns
        ]
        print(dc_generators[gen_cols])
    else:
        print("No datacenter generators found.")

    print("\nDatacenter links:")
    dc_links = n.links[
        n.links.index.astype(str).str.contains("datacenter_", regex=False)
        | n.links.bus0.astype(str).str.contains("datacenter_", regex=False)
        | n.links.bus1.astype(str).str.contains("datacenter_", regex=False)
    ]

    cols = [
        c for c in [
            "bus0", "bus1", "carrier", "p_nom",
            "p_nom_extendable", "p_min_pu", "p_max_pu",
            "efficiency", "marginal_cost", "capital_cost"
        ]
        if c in dc_links.columns
    ]

    print("\nDATACENTER LINKS DEBUG")
    print(dc_links[cols].to_string())

    if len(dc_links) > 0:
        link_cols = [
            c for c in [
                "bus0", "bus1", "carrier", "p_nom",
                "p_nom_extendable", "efficiency"
            ]
            if c in dc_links.columns
        ]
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
    input_network = snakemake.input.network
    output_network = snakemake.output.network

    dc_config = normalise_dc_config(snakemake.params.dc_config)

    print(f"Input network: {input_network}")
    print(f"Output network: {output_network}")
    print("Running data center build through Snakemake interface.")

    n = load_network(input_network)

    dc_names = []

    if dc_config.get("enabled", False):
        defaults = dc_config.get("defaults", {})

        print("Loaded datacenter defaults:")
        print(defaults)
        print("Default clean techs:")
        print(defaults.get("clean_techs", []))

        dc_table_path = resolve_path(dc_config["sites_file"])
        print(f"Reading datacenter sites from: {dc_table_path}")
        dc_table = pd.read_csv(dc_table_path)

        # Remove rows that are completely empty
        dc_table = dc_table.dropna(how="all")

        # Remove rows with missing, empty, or zero load
        if "load_mw" not in dc_table.columns:
            raise KeyError("No 'load_mw' column found in data centre table.")

        dc_table["load_mw"] = pd.to_numeric(dc_table["load_mw"], errors="coerce")

        before = len(dc_table)

        # remove dc that doesnt include load MW
        dc_table = dc_table[
            dc_table["load_mw"].notna()
            & (dc_table["load_mw"] > 0)
        ].copy()

        after = len(dc_table)

        print(f"Removed {before - after} data centre rows with missing/zero load_mw.")


        # Read RES profiles for all data centers, if provided
        dc_res_profiles = _read_dc_res_profiles(dc_config, n.snapshots)

        print("Bus mapping mode: always using nearest_bus() based on lon/lat.")

        for _, dc in dc_table.iterrows():
            raw_dc_name = str(dc["name"]).strip()  # remove white space
            dc_name = f"datacenter_{raw_dc_name}" 
            
            # check capacity column name
            if "capacity_mw" in dc_table.columns:
                capacity_col = "capacity_mw"
            elif "capacity_MW" in dc_table.columns:
                capacity_col = "capacity_MW"
            elif "capacity" in dc_table.columns:
                capacity_col = "capacity"
            else:
                raise KeyError(
                    "No capacity column found. Expected one of: "
                    "'capacity_mw', 'capacity_MW', or 'capacity'."
                )

            capacity_mw = float(dc[capacity_col])

            # Skipp dc that has no capacity (which impies that the DC does not exist in the scenario)
            if capacity_mw == 0:
                print(f"\nSkipping {dc_name}: {capacity_col} = 0 MW")
                continue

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
            
            # not iunlcuding clean techs for now, as they are not used in the current model
            # clean_techs = (
            #     site_clean_techs
            #     if len(site_clean_techs) > 0
            #     else default_clean_techs
            # )

            clean_techs = [] #get rid of clean techs for now, as they are not used in the current model
            print(f"Clean techs passed to add_datacenter for {dc_name}: {clean_techs}")
            print(
                f"RES profile keys for {dc_name}: "
                f"{None if site_res_profiles is None else list(site_res_profiles.keys())}"
            )

            resolved_profile_shape = get_value(
                dc,
                "profile_shape",
                defaults.get("profile_shape", "baseload"),
            )

            # Generate UKPN-shaped profile and inject via custom_profile when requested
            ukpn_custom_profile = None
            if resolved_profile_shape in UKPN_PROFILE_SHAPES:
                print(f"Generating UKPN '{resolved_profile_shape}' profile for {dc_name}")
                ukpn_custom_profile = ukpn_load_profile(
                    n,
                    load_mw=float(dc["load_mw"]),
                    profile=resolved_profile_shape,
                    seasonal=defaults.get("ukpn_seasonal", False),
                )

            connection_study = dc_config.get("connection_study", {})
            connection_enabled = connection_study.get("enabled", False)

            integrated_study = dc_config.get("integrated_study", {})
            integrated_enabled = integrated_study.get("enabled", False)

            # get dc min capacity from config file
            dc_min_cap = connection_study.get("min_capacity_mw", 0) # get min cap from defaul files otherwise zero
            dc_max_cap = connection_study.get("max_capacity_mw", 6000) # get min cap from defaul files otherwise zero
            
            add_datacenter(
                n,
                name=dc_name,
                grid_bus=grid_bus,
                load_mw=dc["load_mw"],
                profile_shape=(
                    "baseload"
                    if ukpn_custom_profile is not None
                    else resolved_profile_shape
                ),
                clean_techs=[],
                storage_techs=defaults.get("storage_techs", []),
                extendable=defaults.get("extendable", False),
                battery_params=defaults.get("battery_params", None),
                res_capital_costs=defaults.get("res_capital_costs", None),
                res_profiles=site_res_profiles,
                import_marginal_cost=defaults.get("import_marginal_cost", 0.001),
                export_marginal_cost=defaults.get("export_marginal_cost", 0.1),
                subtract_from_grid_load=(
                    defaults.get("subtract_from_grid_load", True)
                ),

                # check if under connection study mode, if so, then set the connection_allocation to True
                connection_allocation=connection_enabled,
                integrated_study = integrated_enabled,
                dc_min_capacity_mw = dc_min_cap,
                dc_max_capacity_mw = dc_max_cap,
            )
 
            expected_generators = [
                f"{dc_name} {carrier}"
                for carrier in clean_techs
            ]

            for gen in expected_generators:
                if gen in n.generators.index:
                    print(f"Created generator: {gen}")
                else:
                    print(f"Missing generator: {gen}")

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
        print("Datacenters disabled in config. Exporting network unchanged.")

    print_datacenter_check(n)

    # save dc names in metda data to be used in later steps (e.g. flexibility)
    n.meta["datacenter_names"] = dc_names

    print("Saved datacenter names to network.meta:")
    print(n.meta["datacenter_names"])

    output_network = resolve_path(output_network)
    print(f"Exporting network to: {output_network}")
    n.export_to_netcdf(output_network)

    print("Done.")


main()

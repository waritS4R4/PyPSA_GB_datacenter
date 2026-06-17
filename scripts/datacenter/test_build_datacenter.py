# scripts/datacenters/test_build_datacenter_subnetwork.py

import sys
from pathlib import Path
import yaml
import pypsa
import pandas as pd

# -------------------------------------------------------------------
# Paths
# -------------------------------------------------------------------

PROJECT_ROOT = Path("/localdisk/home/s2748442/PyPSA_GB_datacenter")
PACKAGE_ROOT = Path("/localdisk/home/s2748442")

sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PACKAGE_ROOT))

INPUT_NETWORK = PROJECT_ROOT / "resources/network/HT30_zonal_no_flex.nc"
DC_CONFIG = PROJECT_ROOT / "config/defaults.yaml"
OUTPUT_NETWORK = PROJECT_ROOT / "resources/network/datacenter.nc"

# -------------------------------------------------------------------
# Imports
# -------------------------------------------------------------------

from pypsa_datacenter.components import (
    add_datacenter,
    add_virtual_links,
    add_dsm,
    revert_link_signs,
)

from scripts.datacenter.helpers import nearest_bus
# or, if your folder is actually scripts/datacenter/helpers.py, use:
# from scripts.datacenter.helpers import nearest_bus

# -------------------------------------------------------------------
# Helper
# -------------------------------------------------------------------

def get_value(row, key, default=None):
    """Return row value unless missing/NaN."""
    if key not in row or pd.isna(row[key]):
        return default
    return row[key]

# -------------------------------------------------------------------
# Load network and config
# -------------------------------------------------------------------

print("Input network:", INPUT_NETWORK)
print("DC config:", DC_CONFIG)
print("Output network:", OUTPUT_NETWORK)

n = pypsa.Network(INPUT_NETWORK)

with open(DC_CONFIG, "r") as f:
    dc_config = yaml.safe_load(f)["datacenters"]

print("Datacenters enabled:", dc_config.get("enabled", False))

dc_names = []

# -------------------------------------------------------------------
# Build datacenters
# -------------------------------------------------------------------

if dc_config.get("enabled", False):

    dc_table = pd.read_csv(PROJECT_ROOT / dc_config["sites_file"])
    defaults = dc_config.get("defaults", {})

    is_zonal = len(n.buses) < 50 and len(n.lines) == 0 and len(n.links) > 0
    print("Detected zonal network:", is_zonal)

    for _, dc in dc_table.iterrows():

        dc_name = f"datacenter_{dc['name']}"

        if is_zonal:
            grid_bus = get_value(dc, "grid_bus", get_value(dc, "zonal_bus"))
            if grid_bus is None:
                raise KeyError("Expected 'grid_bus' (or legacy 'zonal_bus') in datacenter sites CSV for zonal networks")
        else:
            grid_bus = nearest_bus(
                n,
                lon=float(dc["lon"]),
                lat=float(dc["lat"]),
                carrier=dc_config.get("bus_mapping", {}).get("carrier", "AC"),
            )

        print(f"Adding {dc_name} at grid bus {grid_bus}")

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
            clean_techs=defaults.get("clean_techs", []),
            storage_techs=defaults.get("storage_techs", []),
            extendable=defaults.get("extendable", False),
            battery_params=defaults.get("battery_params", None),
            res_capital_costs=defaults.get("res_capital_costs", None),
            subtract_from_grid_load=defaults.get("subtract_from_grid_load", False),
        )

        dc_names.append(dc_name)

    flex = dc_config.get("flexibility", {})

    if flex.get("enabled", False):

        if flex.get("spatial_shifting", False):
            print("Adding spatial workload shifting links")
            add_virtual_links(n, dc_names)

        if flex.get("temporal_shifting", False):
            print("Adding temporal DSM links")
            add_dsm(n, dc_names)

        if flex.get("spatial_shifting", False) or flex.get("temporal_shifting", False):
            print("Reverting link signs")
            revert_link_signs(n)

# -------------------------------------------------------------------
# Verification
# -------------------------------------------------------------------

print("\nDatacenters added:")
print(dc_names)

for dc in dc_names:
    print(f"\n=== {dc} ===")
    print("Bus exists:", dc in n.buses.index)

    loads = n.loads[n.loads.bus == dc]
    links = n.links[(n.links.bus0 == dc) | (n.links.bus1 == dc)]
    gens = n.generators[n.generators.bus == dc]
    stores = n.stores[n.stores.bus == dc]

    print("Loads:", list(loads.index))
    print("Generators:", list(gens.index))
    print("Stores:", list(stores.index))
    print("Links:")
    print(links[["bus0", "bus1", "carrier", "p_nom", "p_nom_extendable"]])

# -------------------------------------------------------------------
# Export
# -------------------------------------------------------------------

n.export_to_netcdf(OUTPUT_NETWORK)
print("\nExported to:", OUTPUT_NETWORK)
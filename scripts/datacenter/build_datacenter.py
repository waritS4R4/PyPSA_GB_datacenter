# scripts/datacenters/build_datacenter_subnetwork.py

import sys
from pathlib import Path
import yaml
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

from helpers import nearest_bus


def get_value(row, key, default=None):
    """Return row value unless missing/NaN."""
    if key not in row or pd.isna(row[key]):
        return default
    return row[key]


n = pypsa.Network(snakemake.input.network)

with open(snakemake.input.dc_config, "r") as f:
    dc_config = yaml.safe_load(f)["datacenters"]

dc_names = []

if dc_config.get("enabled", False):

    dc_table = pd.read_csv(dc_config["sites_file"])
    defaults = dc_config.get("defaults", {})

    is_zonal = len(n.buses) < 50 and len(n.lines) == 0 and len(n.links) > 0

    for _, dc in dc_table.iterrows():

        dc_name = dc["name"]

        if is_zonal:
            grid_bus = dc["grid_bus"]
        else:
            grid_bus = nearest_bus(
                n,
                lon=float(dc["lon"]),
                lat=float(dc["lat"]),
                carrier=dc_config.get("bus_mapping", {}).get("carrier", "AC"),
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
            add_virtual_links(n, dc_names)

        if flex.get("temporal_shifting", False):
            add_dsm(n, dc_names)

        if flex.get("spatial_shifting", False) or flex.get("temporal_shifting", False):
            revert_link_signs(n)

n.export_to_netcdf(snakemake.output.network)
# This script should contain code for estimating demand profile of a dc from FES

import pandas as pd
import pypsa
import sys
from pathlib import Path

sys.path.insert(0, str(Path("/localdisk/home/s2748442")))
from scripts.datacenter.ukpn_profiles import ukpn_load_profile

# Snakemake injects these
dc_config = snakemake.params.dc_config["datacenters"]
network = pypsa.Network(snakemake.input.network)
sites_file = Path(dc_config["sites_file"])
dc_table = pd.read_csv(sites_file)

profiles = {}
for _, row in dc_table.iterrows():
    dc_name = row["name"]
    load_mw = float(row["load_mw"])
    dc_type = row.get("profile_shape", "colocated")  # colocated / enterprise / all

    p_set = ukpn_load_profile(
        network,
        load_mw=load_mw,
        profile=dc_type,   # "colocated", "enterprise", "all", "ukpn_standard"
        seasonal=True,     # adds monthly scaling from UKPN standard data
    )
    profiles[dc_name] = p_set

df_out = pd.DataFrame(profiles, index=network.snapshots)
df_out.to_csv(snakemake.output.profile)
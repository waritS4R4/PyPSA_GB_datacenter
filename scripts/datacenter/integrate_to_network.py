import pypsa
import yaml

from pathlib import Path
import sys

PROJECT_ROOT = Path("/localdisk/home/s2748442") 
sys.path.insert(0, str(PROJECT_ROOT))


from pypsa_datacenter import add_datacenter

n = pypsa.Network(snakemake.input.network)

with open(snakemake.input.config) as f:
    config = yaml.safe_load(f)

for dc in config["datacenters"]:
    add_datacenter(
        n,
        name=dc["name"],
        bus=dc["bus"],
        load_mw=dc["load_mw"],
    )

n.export_to_netcdf(snakemake.output.network)
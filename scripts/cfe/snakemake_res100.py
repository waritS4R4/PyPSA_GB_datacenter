"""
Snakemake entry point: cfe_res100 rule.

Runs the 100% annual-matching (RES100) scenario from a prepared baseline.
"""

import pypsa
from scripts.cfe.run_cfe import RunRES100

if __name__ == "__main__":
    cfg = snakemake.config.get("cfe", {})

    n = pypsa.Network(snakemake.input.network)

    RunRES100(
        n_baseline=n,
        ci_identifier=cfg.get("ci_identifier", "C&I"),
        buses_with_ci_load=cfg["buses_with_ci_load"],
        max_excess_export=cfg.get("max_excess_export", 1.0),
        solver_name=snakemake.config.get("solver", {}).get("name", "highs"),
        solver_options=snakemake.config.get("solver", {}).get("options", {}),
        output_path=snakemake.output.network,
    )

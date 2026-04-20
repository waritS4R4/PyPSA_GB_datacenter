"""
Snakemake entry point: cfe_prepare rule.

Loads a solved PyPSA-GB baseline network, adds the C&I sub-system, runs the
unconstrained baseline solve (with C&I present), and saves the result.
"""

import pypsa
from scripts.cfe.cfe_network import PrepareNetworkForCFE
from scripts.cfe.run_cfe import PostProcessBaseline

if __name__ == "__main__":
    # Snakemake injects snakemake.input, snakemake.output, snakemake.config
    cfg = snakemake.config.get("cfe", {})

    n = pypsa.Network(snakemake.input.network)

    n = PrepareNetworkForCFE(
        n,
        buses_with_ci_load=cfg["buses_with_ci_load"],
        ci_load_fraction=cfg.get("ci_load_fraction", 0.05),
        technology_palette=cfg["technology_palette"],
        p_nom_extendable=cfg.get("ppa_extendable", True),
        ci_identifier=cfg.get("ci_identifier", "C&I"),
        ppa_capital_costs=cfg.get("ppa_capital_costs"),
    )

    solver_name = snakemake.config.get("solver", {}).get("name", "highs")
    solver_options = snakemake.config.get("solver", {}).get("options", {})

    status, condition = n.optimize(
        solver_name=solver_name,
        solver_options=solver_options,
    )
    if status != "ok":
        raise RuntimeError(f"Baseline solve failed: {status} / {condition}")

    n.export_to_netcdf(snakemake.output.network)

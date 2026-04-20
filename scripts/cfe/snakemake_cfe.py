"""
Snakemake entry point: cfe_scenario rule.

Runs a 24/7 hourly-matching CFE scenario at a given target score.
The CFE score is taken from the wildcard {cfe_score} (e.g. "80" -> 0.80).
"""

import pypsa
from scripts.cfe.run_cfe import RunCFE

if __name__ == "__main__":
    cfg = snakemake.config.get("cfe", {})

    n = pypsa.Network(snakemake.input.network)

    cfe_score = int(snakemake.wildcards.cfe_score) / 100.0

    RunCFE(
        n_baseline=n,
        CFE_Score=cfe_score,
        ci_identifier=cfg.get("ci_identifier", "C&I"),
        buses_with_ci_load=cfg["buses_with_ci_load"],
        max_excess_export=cfg.get("max_excess_export", 1.0),
        solver_name=snakemake.config.get("solver", {}).get("name", "highs"),
        solver_options=snakemake.config.get("solver", {}).get("options", {}),
        output_path=snakemake.output.network,
        iterations_path=snakemake.output.get("iterations", None),
        max_iterations=cfg.get("max_iterations", 100),
        convergence_tol=cfg.get("convergence_tol", 0.01),
    )

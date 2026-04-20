"""
Snakemake rules for 24/7 CFE PPA modelling.

Three rules:
  cfe_prepare   — add C&I sub-system and solve unconstrained baseline
  cfe_res100    — 100% annual-matching scenario
  cfe_scenario  — 24/7 hourly-matching at {cfe_score}% CFE target

Usage:
  snakemake resources/cfe/{scenario}/baseline.nc --cores 4
  snakemake resources/cfe/{scenario}/res100.nc   --cores 4
  snakemake resources/cfe/{scenario}/cfe_80.nc   --cores 4
"""


rule cfe_prepare:
    input:
        network="resources/network/{scenario}_solved.nc",
    output:
        network="resources/cfe/{scenario}/baseline.nc",
    script:
        "../scripts/cfe/snakemake_prepare.py"


rule cfe_res100:
    input:
        network="resources/cfe/{scenario}/baseline.nc",
    output:
        network="resources/cfe/{scenario}/res100.nc",
    script:
        "../scripts/cfe/snakemake_res100.py"


rule cfe_scenario:
    input:
        network="resources/cfe/{scenario}/baseline.nc",
    output:
        network="resources/cfe/{scenario}/cfe_{cfe_score}.nc",
        iterations="resources/cfe/{scenario}/cfe_{cfe_score}_iterations.csv",
    script:
        "../scripts/cfe/snakemake_cfe.py"

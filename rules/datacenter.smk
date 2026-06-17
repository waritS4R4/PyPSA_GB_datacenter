# ══════════════════════════════════════════════════════════════════════════════
# DATA CENTRE RULES
# ══════════════════════════════════════════════════════════════════════════════

# This unified module combines all datacenter-related rules:
#   1. Base demand integration (build_base_demand)
#   2. Demand disaggregation ()
#   3. Demand-side flexibility (V1G/V2G, thermal storage, DR)

# ──────────────────────────────────────────────────────────────────────────────
# Datacenter Helper Functions
# ──────────────────────────────────────────────────────────────────────────────
# get data center configuration
def get_datacenter_config(scenario):
    return scenarios.get(scenario, {}).get("datacenters", config.get("datacenters", {}))


def is_datacenter_enabled(scenario):
    return get_datacenter_config(scenario).get("enabled", False)


def is_datacenter_flexibility_enabled(scenario):
    dc_config = get_datacenter_config(scenario)
    return dc_config.get("flexibility", {}).get("enabled", False)


def get_datacenter_names(scenario):
    dc_config = get_datacenter_config(scenario)
    if not dc_config.get("enabled", False):
        return []
    return [dc["name"] for dc in dc_config.get("sites", [])]


def is_clustering_enabled_for_datacenter(scenario):
    """Match clustering enablement logic used elsewhere in workflow."""
    clustering_config = scenarios.get(scenario, {}).get("clustering", None)
    if isinstance(clustering_config, str):
        return True
    if isinstance(clustering_config, dict):
        if "enabled" in clustering_config:
            return clustering_config["enabled"]
        return "method" in clustering_config or "preset" in clustering_config
    return False


def get_datacenter_input_network(wildcards):
    """Add datacenters to the complete network used before finalization/solve."""
    scenario = wildcards.scenario
    if is_clustering_enabled_for_datacenter(scenario):
        return (
            f"{resources_path}/network/"
            f"{scenario}_network_clustered_demand_renewables_thermal_generators_storage_hydrogen_interconnectors.nc"
        )
    return (
        f"{resources_path}/network/"
        f"{scenario}_network_demand_renewables_thermal_generators_storage_hydrogen_interconnectors.nc"
    )

# ──────────────────────────────────────────────────────────────────────────────
# First workflow for 
# 1. build load profile
# 2. integrate data center
# 3. buil dc flexibility
# 4. Finalized dc
# ──────────────────────────────────────────────────────────────────────────────

rule build_datacenter_profiles:
    """
    Build data centre demand profiles.

    Output:
      - time-varying DC demand profile by site
      - optional metadata/summary
    """
    input:
        network=f"{resources_path}/network/{{scenario}}_network_demand.pkl"
    output:
        profile=f"{resources_path}/datacenters/{{scenario}}_dc_profiles.csv",
        summary=f"{resources_path}/datacenters/{{scenario}}_dc_profile_summary.csv"
    params:
        dc_config=lambda w: get_datacenter_config(w.scenario),
        scenario=lambda w: w.scenario,
        modelled_year=lambda w: scenarios[w.scenario]["modelled_year"],
        timestep_minutes=lambda w: scenarios[w.scenario].get("timestep_minutes", 60)
    message:
        "Building data centre profiles for {wildcards.scenario}"
    benchmark:
        "benchmarks/datacenters/build_profiles_{scenario}.txt"
    conda:
        "../envs/pypsa-gb.yaml"
    log:
        "logs/datacenters/build_profiles_{scenario}.log"
    wildcard_constraints:
        scenario="[A-Za-z0-9_-]+"
    script:
        "../scripts/datacenters/build_profiles.py"


rule integrate_datacenters:
    """
    Add data centre components to the PyPSA-GB network.

    This rule should:
      1. Load network after demand integration
      2. Add DC loads at configured buses
      3. Optionally add UPS/BESS, cooling load, heat recovery, etc.
      4. Export network with DC components
    """
    input:
        network=f"{resources_path}/network/{{scenario}}_network_demand.pkl",
        dc_profile=f"{resources_path}/datacenters/{{scenario}}_dc_profiles.csv"
    output:
        network=f"{resources_path}/network/{{scenario}}_network_datacenters.pkl",
        summary=f"{resources_path}/datacenters/{{scenario}}_dc_integration_summary.csv"
    params:
        dc_config=lambda w: get_datacenter_config(w.scenario),
        scenario=lambda w: w.scenario,
        network_model=lambda w: scenarios[w.scenario]["network_model"]
    message:
        "Integrating data centres into network for {wildcards.scenario}"
    benchmark:
        "benchmarks/datacenters/integrate_datacenters_{scenario}.txt"
    conda:
        "../envs/pypsa-gb.yaml"
    log:
        "logs/datacenters/integrate_datacenters_{scenario}.log"
    wildcard_constraints:
        scenario="[A-Za-z0-9_-]+"
    script:
        "../scripts/datacenters/integrate.py"


rule build_datacenter_flexibility:
    """
    Build optional data centre flexibility inputs.

    This can include:
      - temporal workload shifting limits
      - spatial workload migration limits
      - UPS/BESS flexibility parameters
      - compute capacity limits
      - network/bandwidth limits
    """
    input:
        network=f"{resources_path}/network/{{scenario}}_network_datacenters.pkl",
        dc_profile=f"{resources_path}/datacenters/{{scenario}}_dc_profiles.csv"
    output:
        flexibility=f"{resources_path}/datacenters/{{scenario}}_dc_flexibility.csv",
        summary=f"{resources_path}/datacenters/{{scenario}}_dc_flexibility_summary.csv"
    params:
        dc_config=lambda w: get_datacenter_config(w.scenario),
        dc_names=lambda w: get_datacenter_names(w.scenario),
        scenario=lambda w: w.scenario
    message:
        "Building data centre flexibility inputs for {wildcards.scenario}"
    benchmark:
        "benchmarks/datacenters/build_flexibility_{scenario}.txt"
    conda:
        "../envs/pypsa-gb.yaml"
    log:
        "logs/datacenters/build_flexibility_{scenario}.log"
    wildcard_constraints:
        scenario="[A-Za-z0-9_-]+"
    script:
        "../scripts/datacenters/build_flexibility.py"


rule finalize_datacenters:
    """
    Finalize network with data centres.

    If flexibility is disabled:
        network_datacenters.pkl -> network_datacenters_final.pkl

    If flexibility is enabled:
        add DSM links / virtual links / UPS flexibility components.
        Custom constraints are usually attached later in the solve rule.
    """
    input:
        network=f"{resources_path}/network/{{scenario}}_network_datacenters.pkl",
        dc_profile=f"{resources_path}/datacenters/{{scenario}}_dc_profiles.csv",
        flexibility=lambda w: (
            f"{resources_path}/datacenters/{w.scenario}_dc_flexibility.csv"
            if is_datacenter_flexibility_enabled(w.scenario)
            else []
        )
    output:
        network=f"{resources_path}/network/{{scenario}}_network_datacenters_final.pkl",
        summary=f"{resources_path}/datacenters/{{scenario}}_dc_final_summary.csv"
    params:
        dc_config=lambda w: get_datacenter_config(w.scenario),
        flexibility_enabled=lambda w: is_datacenter_flexibility_enabled(w.scenario),
        scenario=lambda w: w.scenario
    message:
        "Finalizing data centre network for {wildcards.scenario}"
    benchmark:
        "benchmarks/datacenters/finalize_datacenters_{scenario}.txt"
    conda:
        "../envs/pypsa-gb.yaml"
    log:
        "logs/datacenters/finalize_datacenters_{scenario}.log"
    wildcard_constraints:
        scenario="[A-Za-z0-9_-]+"
    script:
        "../scripts/datacenters/finalize_datacenters.py"


# ──────────────────────────────────────────────────────────────────────────────
# Separate second workflow for build dc only
# ──────────────────────────────────────────────────────────────────────────────

# rule for creating DC subnetwork
rule build_datacenter_subnetwork:
    input:
        network=get_datacenter_input_network
    output:
        network=f"{resources_path}/network/{{scenario}}_network_datacenters.nc"
    params:
        dc_config=lambda w: get_datacenter_config(w.scenario)
    conda:
        "../envs/pypsa-gb.yaml"
    log:
        "logs/datacenters/build_datacenter_subnetwork_{scenario}.log"
    script:
        "../scripts/datacenter/build_datacenter.py"
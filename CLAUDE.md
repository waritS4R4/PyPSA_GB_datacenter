# PyPSA-GB — CFE Port Project Context

This file provides context for Claude Code sessions working on this repository.

## Who is working on this

Energy researcher/engineer porting 24/7 Carbon-Free Energy (CFE) PPA modelling
into PyPSA-GB. Comfortable with PyPSA, linopy, Snakemake, and energy system
optimisation. Goal: apply the TransitionZero 24/7 CFE methodology (originally
built for Taiwan, Japan, India etc.) to the GB power system.

---

## Project Status

The 24/7 CFE port is **tested and working** against a real PyPSA-GB network.
First test used `HT30_event_response_solved.nc` (2030, 20 clustered buses).
Three bugs were found and fixed during testing — see `docs/cfe_notes.md`
"Bugs Found During First Real-Network Test" for details.

The notebook `notebooks/cfe_first_test.ipynb` runs all three scenarios
(Baseline, RES100, CFE-80) end-to-end with plots and comparison tables.
Figures are saved to `notebooks/figures/`.

---

## What Was Ported

From `tza-google-cfe` (TransitionZero's open-source repo) into PyPSA-GB:

| File | Purpose |
|---|---|
| `scripts/cfe/cfe_network.py` | `PrepareNetworkForCFE()` — adds virtual C&I sub-system to a bus |
| `scripts/cfe/cfe_constraints.py` | `apply_cfe_constraint()` + `GetGridCFE()` — the 5 CFE linopy constraints |
| `scripts/cfe/run_cfe.py` | `PostProcessBaseline()`, `RunRES100()`, `RunCFE()` iterative solver |
| `scripts/cfe/snakemake_*.py` | Snakemake entry points for 3 rules |
| `rules/cfe.smk` | Snakemake rules: cfe_prepare, cfe_res100, cfe_scenario |
| `config/cfe_defaults.yaml` | All CFE config parameters with documentation |
| `docs/cfe_notes.md` | Detailed technical notes — READ THIS |

---

## Key Adaptations from tza-google-cfe

1. **Generator lookup**: `type` → `carrier` (PyPSA-GB uses `carrier`, not `type`)
2. **PyPSA 1.0+ API**: linopy variable dimension is `name` not `Generator`/`Link`
   — all `.sel(Generator=[...])` changed to `.sel(name=[...])`
3. **Custom attributes removed**: tza-pypsa had 14 custom attributes
   (is_blend_or_ccs, generation_blend_share, min_up_time, etc.) not in
   standard PyPSA — all stripped, clean/fossil logic rebuilt using `carrier`
4. **Optional CCS support**: `use_clean_fraction=True` flag in `apply_cfe_constraint()`
   allows per-generator clean fractions (e.g. CCS=70%). Off by default.

---

## How 24/7 CFE Works (brief)

A C&I customer at a bus gets a virtual sub-system:
- C&I bus connected to main bus via virtual Import/Export links
- PPA generators (wind, solar, battery etc.) added to the C&I bus
- 5 linopy constraints enforce hourly clean energy matching

The 5 constraints:
1. Hourly energy balance at C&I bus
2. Annual CFE target: clean procurement >= CFE_Score × demand
3. Export cap: GridExport <= max_excess_export × demand (annual)
4. Storage charges only from clean PPA (not dirty grid)
5. Fossil PPA output must be exported

GridCFE (the grid's own hourly clean fraction) appears inside constraint 2
but is also a result of the solve → non-convex. Fixed by iteration:
solve → compute GridCFE → re-solve → repeat until convergence (2-4 iterations).

The 3 scenario types: Brownfield (baseline), RES100 (annual matching), CFE-X (hourly).

---

## Quick Start: Test Against Real Network

```python
import pypsa
from scripts.cfe.cfe_network import PrepareNetworkForCFE
from scripts.cfe.run_cfe import RunRES100, RunCFE

# 1. Load a solved PyPSA-GB baseline
n = pypsa.Network("path/to/solved_2030.nc")

# 2. Check what buses and carriers exist
print(n.buses.index.tolist())
print(n.generators.groupby(['bus','carrier']).size())

# 3. Add C&I sub-system (adjust bus name and palette to match your network)
n = PrepareNetworkForCFE(
    n,
    buses_with_ci_load=["South England"],  # adjust to real bus name
    ci_load_fraction=0.05,
    technology_palette=["wind_onshore", "wind_offshore", "solar_pv", "battery"],
    p_nom_extendable=True,
)

# 4. Solve baseline (C&I present but unconstrained)
n.optimize(solver_name="highs")

# 5. Run 80% CFE
n_cfe = RunCFE(
    n, CFE_Score=0.80,
    ci_identifier="C&I",
    buses_with_ci_load=["South England"],
    max_excess_export=0.20,
    solver_name="highs",
    solver_options={},
)
```

---

## Important Technical Notes

See `docs/cfe_notes.md` for full details. Key points:

- **GridCFE simplification**: only counts local bus generators, ignores
  inter-zonal imports. The full formula should weight imports by the sending
  zone's clean fraction. This is a known simplification in the original code too.

- **Long-duration storage**: not in standard PyPSA-GB. Must add manually as
  StorageUnit before calling PrepareNetworkForCFE.

- **CCS clean fractions** (from TransitionZero report): CCS=70%, coal-ammonia=20%,
  gas-H2=10-30%, coal-biomass=15%. Use with `clean_fractions` param.

- **Export cap**: India=20%, Malaysia/Singapore=15%. Reflects grid absorption
  limits, not just accounting.

- **PostProcessBaseline**: fixes all grid p_nom to optimised values after
  brownfield solve. Only C&I assets remain extendable (additionality principle).

---

## Related Repos on This Server

- `/localdisk/home/shared/tza-google-cfe` — original TransitionZero CFE code
  (reference only, do not modify)
- `/localdisk/home/shared/PyPSA-GB` — older PyPSA-GB version
- `/localdisk/home/shared/PyPSA-GB-latest` — THIS repo, fully tested, target

---

## tza-google-cfe vs PyPSA-GB Key Differences

| Aspect | tza-google-cfe | PyPSA-GB |
|---|---|---|
| PyPSA version | tza-pypsa fork 0.0.7 | standard PyPSA ≥1.0 |
| Linopy dim name | `Generator`, `Link` | `name` (PyPSA 1.0 change) |
| Generator lookup | by `type` | by `carrier` |
| Workflow | Click CLI | Snakemake |
| Solver | HiGHS or Gurobi | HiGHS (on this server) |
| Geography | Taiwan, Japan, India etc. | Great Britain (14 zones) |

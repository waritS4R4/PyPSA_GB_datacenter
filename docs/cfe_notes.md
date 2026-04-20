# CFE Port — Technical Notes

---

## Technology Palette & Long-Duration Storage

### Palette size
No hard limit on the number of technologies in the palette — it is a plain Python list.
The only requirement is that each carrier exists as a `Generator` or `StorageUnit`
at the target bus in the network. If a carrier is missing, `PrepareNetworkForCFE`
raises a `ValueError`.

### Clean carriers recognised by the model
All of the following are treated as zero-emission by `_carrier_is_clean()`:

| Category | Carrier names |
|---|---|
| Wind | `wind_onshore`, `wind_offshore`, `onwind`, `offwind` |
| Solar | `solar_pv`, `solar`, `Solar` |
| Hydro | `small_hydro`, `large_hydro`, `hydro`, `tidal_stream`, `shoreline_wave`, `tidal_lagoon` |
| Firm low-carbon | `nuclear`, `PWR`, `AGR` |
| Biomass/biogas | `biomass`, `biogas`, `landfill_gas`, `sewage_gas`, `advanced_biofuel` |
| Green hydrogen | `H2`, `hydrogen`, `H2_turbine`, `fuel_cell` |
| Storage | `battery`, `LAES`, `CAES`, `pumped_hydro`, `Pumped Storage` |

### Long-duration storage — **important limitation**

Whether a technology can be added to the palette depends entirely on what is
already in the PyPSA-GB baseline network.

| Technology | In standard PyPSA-GB? | Notes |
|---|---|---|
| `battery` | Yes | 2–4 hour duration |
| `pumped_hydro` | Some scenarios | ~6–12 hour duration |
| `LAES` | **No** | Must be added manually |
| `CAES` | **No** | Must be added manually |
| Hydrogen storage | **No** | Must be added manually |

**To use long-duration storage in the CFE palette:**

1. Add the technology as a `StorageUnit` to the PyPSA-GB network *before* calling
   `PrepareNetworkForCFE`, with appropriate parameters:
   ```python
   n.add("StorageUnit", "Z14-LAES",
         bus="Z14",
         carrier="LAES",
         p_nom=0,
         p_nom_extendable=True,
         max_hours=50,          # long duration
         capital_cost=120000,   # £/MW
         efficiency_store=0.70,
         efficiency_dispatch=0.70,
         cyclic_state_of_charge=True,
         build_year=2030,
         lifetime=25)
   ```
2. Add `"LAES"` to `technology_palette` in the CFE config.
3. `PrepareNetworkForCFE` will then automatically create a PPA storage unit
   for the C&I sub-system via `_add_ppa_storage`.

No changes to `cfe_network.py` or `cfe_constraints.py` are needed — the code
handles any `StorageUnit` carrier generically.

---

## Other Notes

## Per-Generator Clean Fraction (CCS / Blended H2 Support)

### Problem

The original tza-google-cfe code uses `CFE_Score` as the fossil export fraction
in constraints 2 and 5. This means **all fossil PPA generators get zero net CFE
credit**, regardless of their actual clean fraction. A CCS plant capturing 90%
of CO2 is treated identically to an unabated gas plant.

The original code stores a `generation_blend_share` attribute on generators but
**never uses it in the constraints** — this is a known simplification in the
tza-google-cfe codebase itself, not something introduced in the port.

### Solution: `use_clean_fraction` flag

We added an **optional** extension that uses per-generator clean fractions
instead of the global `CFE_Score` for the fossil export terms. It is **off by
default** to preserve the original behaviour.

**How it works:**

1. At network preparation, pass `clean_fractions` dict to `PrepareNetworkForCFE`:
   ```python
   n = PrepareNetworkForCFE(
       n,
       buses_with_ci_load=["Z14"],
       ci_load_fraction=0.05,
       technology_palette=["wind_onshore", "solar_pv", "gas_ccs", "battery"],
       clean_fractions={"gas_ccs": 0.90},  # 90% clean, 10% dirty
   )
   ```
   This stores `clean_fraction` as a custom column on the generators DataFrame.

2. At constraint application, set `use_clean_fraction=True`:
   ```python
   RunCFE(
       n, CFE_Score=0.80, ...,
       use_clean_fraction=True,
   )
   ```

**Effect on constraints:**

| | `use_clean_fraction=False` (default) | `use_clean_fraction=True` |
|---|---|---|
| Constraint 5 | `Export >= Fossil * CFE_Score` | `Export >= sum(Fossil_i * dirty_frac_i)` |
| Constraint 2 | `... - (Export - Fossil * CFE_Score) + ...` | `... - (Export - sum(Fossil_i * dirty_frac_i)) + ...` |
| CCS (90% clean) net CFE credit | 0% | 90% of output counts as clean |
| Pure-clean palette (no fossil) | No effect | No effect (no fossil gens) |

**Files modified:**
- `cfe_network.py`: new `clean_fractions` parameter + `clean_fraction` column
- `cfe_constraints.py`: new `use_clean_fraction` parameter, per-gen dirty calc
- `run_cfe.py`: passes `use_clean_fraction` through to constraint function

**Risk assessment:**
- When `use_clean_fraction=False` (default), code paths are identical to original
- When True with an all-clean palette, fossil_ppa_gens is empty, so the new
  code path is never entered
- The flag only changes behaviour when there are fossil PPA generators AND
  `use_clean_fraction=True` — both conditions must hold

---

## Report Clean Fractions (from TransitionZero methodology PDF, page 23)

The report specifies these CFE shares for Palette 3 "innovative thermal" technologies:

| Technology | CFE share (clean fraction) |
|---|---|
| CCS | 70% |
| Coal-ammonia co-firing | 20% |
| Gas-hydrogen co-firing | 10–30% |
| Coal-biomass co-firing | 15% |

Use these values with `clean_fractions` dict when adding CCS/blended fuels to the palette.

---

## GridCFE — Report Methodology vs Code Implementation

### What the report says (page 25)

GridCFE should account for inter-zonal imports weighted by the sending zone's
clean fraction:

```
ImportCFE_t = A_t / (A_l + D_l)
CFE_l = (B_l + ImportCFE_l × import_l) / (B_t + E_t + import_t)
```

Where A = adjoining clean gen, D = adjoining dirty gen, B = local clean,
E = local dirty, import = inter-zonal flow.

### What the code actually does

`GetGridCFE()` only counts **generators physically at the bus** — it ignores
inter-zonal power flows entirely. This is a simplification present in the
original tza-google-cfe code, not introduced in the port.

### Impact

For single-bus models (Taiwan, Singapore): no impact.
For multi-bus models (India 5-zone, Japan 9-zone, GB 14-zone): GridCFE will
undercount the clean fraction at buses that are net importers of clean power,
and overcount at buses that export clean power to dirty neighbours.

### Future improvement

To implement the full formula, `GetGridCFE` would need to:
1. Compute each bus's local clean/dirty ratio
2. Read `n.links_t.p0` for inter-zonal flows
3. Weight imports by the sending bus's clean ratio
4. Account for transmission losses (link efficiency)
This creates a circular dependency (each bus's GridCFE depends on others),
requiring simultaneous solution or the same iterative approach already used.

---

## C&I Sub-system Design Decisions

### PPA location: same-bus only

PPAs are restricted to the same bus as the C&I load. The report confirms this
(page 21): "greenfield generators can only supply C&I consumers on the
brownfield bus they are directly connected to."

In practice, PPAs can be signed across zones. Modelling this would require
adding virtual transmission links from the PPA bus to the C&I bus, priced at
the inter-zonal marginal cost difference. Not implemented in tza-google-cfe
or this port.

### C&I load profile: proportional to host bus

Currently `ci_p_set = bus_load × ci_load_fraction` — same shape as the bus.
Real C&I profiles differ (data centres are flat 24/7, manufacturing peaks
during business hours). The code supports any `pd.Series` as `ci_p_set` by
modifying `cfe_network.py` line where `ci_p_set` is computed.

### Export cap values by country (from report page 22)

| Country | max_excess_export (hourly CFE) |
|---|---|
| India | 20% |
| Malaysia | 15% |
| Singapore | 15% |

The cap reflects grid technical constraints for absorbing intermittent
generation, not just accounting convenience. Unlimited export could cause
voltage/frequency issues (not modelled) or cannibalise grid renewables.

---

## System-Level Impacts of CFE

### Why excess export is structural (not optional)

To meet demand during low-renewable hours, C&I must overbuild PPA capacity
relative to average demand. During high-renewable hours, the oversized
capacity produces more than C&I needs. Hourly matching requires even more
overbuild than annual matching, creating more excess.

### System benefit chain

```
CFE constraint → overbuild PPA → excess clean energy
→ exported to grid at near-zero marginal cost → displaces fossil dispatch
→ reduces system opex + emissions
```

The benefit depends on the grid actually needing that energy. If the grid
already has plenty of cheap renewables at the same hours, the displaced
generation is already low-cost and the system benefit is small.

### System cost comparison

The `plot_system_costs_vs_benefits` function computes capex + opex delta for
ALL components (not just C&I) vs the reference scenario. The total system
cost change = ΔCapex (new PPA, paid by C&I) + ΔOpex (changed grid dispatch).
If new PPA displaces expensive fossil, ΔOpex is negative, partially or fully
offsetting ΔCapex.

### C&I private cost: two calculation methods in the codebase

1. **Optimisation-derived** (`get.py`): uses shadow price (dual variable) of
   bus energy balance as the import/export price — the true economic value.
2. **External tariff** (`postprocess.py _alt`): uses hardcoded retail tariffs
   (India: import 83.56 $/MWh, export 36.33 $/MWh). The "CFE saves money"
   finding depends heavily on which method is used.

### Annual vs hourly matching cost ordering

Annual matching (RES100) is a weaker constraint than hourly matching (CFE),
so its feasible space is larger and minimum cost is lower or equal. However,
hourly matching drives more PPA capacity and storage investment, which can
provide greater system benefits through more excess clean export.

---

## Study Limitations (from report page 26)

| Limitation | Status |
|---|---|
| Multi-period investment optimisation | Not included (single 2023→2030 step) |
| Energy Attribute Certificates trading | Not included |
| Demand shifting (time and space) | Not included |
| Asset age on additionality | Not explored |
| Storage discharge CFE status on brownfield | Not included |

These are all potential GB port enhancements. Demand shifting is particularly
impactful: if a C&I customer can shift load to high-renewable hours, PPA
overbuild reduces dramatically and the cost/benefit picture changes.

---

## Bugs Found During First Real-Network Test (April 2025)

Three bugs were found when running the CFE port against a real PyPSA-GB
solved network (`HT30_event_response_solved.nc`). All three stem from
differences between tza-google-cfe's custom PyPSA fork and standard
PyPSA-GB conventions.

### Bug 1: PPA generators/storage built with zero capital cost

**Symptom:** The optimizer builds 511 GW of wind_onshore PPA and 171 GW of
battery PPA in the baseline (unconstrained) scenario — physically absurd.

**Root cause:** `_get_generator_params()` copies attributes from an existing
generator at the bus. In PyPSA-GB, existing (already-built) generators have
`capital_cost=0` because they are fixed assets — the model only tracks their
operating costs. When this zero is copied to the new *extendable* PPA
generator, the optimizer sees free capacity and builds infinitely.

The same issue affects `_add_ppa_storage()` — battery PPA storage was copied
from existing `Battery` units which also have `capital_cost=0`.

**Fix:** Added `ppa_capital_costs` parameter to `PrepareNetworkForCFE()`.
This is a dict mapping carrier name to capital cost (£/MW/year) that
overrides the zero values copied from existing generators and storage.
Default values for 2030 GB new-build are in `config/cfe_defaults.yaml`:

```yaml
ppa_capital_costs:
  wind_onshore:  100000   # £100k/MW/yr
  wind_offshore: 150000   # £150k/MW/yr
  solar_pv:       60000   # £60k/MW/yr
  battery:        80000   # £80k/MW/yr (4h duration)
```

**Lesson:** In tza-google-cfe, the source generators were extendable
new-build units with non-zero capital costs, so this was never an issue.
PyPSA-GB uses mostly fixed (non-extendable) generators for existing capacity
— always check what `capital_cost` the source generator has before copying it.

**Where:** `scripts/cfe/cfe_network.py` lines ~339-340 (generators),
~422-424 (storage).

---

### Bug 2: GetGridCFE returns all zeros on clustered networks

**Symptom:** `GridCFE` is 0.0 at every snapshot, even though the grid has
significant wind and nuclear generation. The CFE-80 scenario converges
instantly (no clean grid credit to iterate on).

**Root cause:** `GetGridCFE()` used `n.generators.index.str.contains(bus)`
to find generators at a bus. This worked in tza-google-cfe because their
generator names followed a `{bus}_{type}` convention. In clustered PyPSA-GB
networks, generator names are like `FES_wind_onshore_Abernethy_2030__agg133`
— they do **not** contain the bus name `cluster_0`. Zero generators matched,
so GridCFE = 0/0 → 0.

**Fix:** Changed to `n.generators.bus == bus` — the standard PyPSA way to
find components at a bus.

**Lesson:** Never match PyPSA components by name substring when the `bus`
column is available. Name conventions vary between network versions, but the
`bus` column is always reliable.

**Where:** `scripts/cfe/cfe_constraints.py` lines ~73-82.

---

### Bug 3: Empty carrier color string crashes matplotlib

**Symptom:** `ValueError: Invalid color` when plotting dispatch by carrier.

**Root cause:** The `demand response` carrier has `color=''` (empty string)
in the carriers table. Matplotlib rejects empty strings as colors.

**Fix:** Added a `safe_color()` helper in the notebook that falls back to
`#999999` for empty or missing colors.

---

## First Test Results (HT30_event_response, cluster_0)

Network: HT30_event_response_solved.nc (2030, 20 clustered buses, 149 gens,
360 snapshots = 15 days in Feb–Mar 2030). Target bus: `cluster_0` (the
largest cluster, ~2.2 GW mean demand, dominated by wind_onshore 10.5 GW
installed + CCGT 3.7 GW + solar_pv 1.5 GW).

| Scenario | Wind PPA (MW) | Cost Delta (£) | Overbuild | GridCFE |
|----------|---------------|-----------------|-----------|---------|
| Baseline | 0             | —               | 0x        | 0.62    |
| CFE-80   | 57.5          | +5.7M           | 0.38x     | 0.62    |
| RES100   | 149.4         | +14.9M          | 1.00x     | 0.62    |

**Key observations:**
- Only wind_onshore PPA was built (cheapest at £100k/MW/yr). To force
  technology diversity, add minimum capacity constraints or adjust costs.
- CFE-80 costs less than RES100 because GridCFE ≈ 0.62 provides substantial
  credit — C&I only needs to procure the gap from 62% to 80%.
- CFE-80 converged in 3 iterations: GridCFE went 0 → 0.617 → 0.617 (stable).
- GridCFE is bimodal: either ~0 (calm periods) or ~1.0 (windy periods).
  This reflects the wind-dominated generation mix at cluster_0.

**Network size note:** `HT35_clustered_solved.nc` (306 buses, 4966 gens)
causes HiGHS to take >10 minutes per solve — impractical for iterative CFE.
Use clustered/reduced networks for development and testing.

---

## Quick Reference: Running the CFE Notebook

```bash
# Activate the conda environment
source /localdisk/home/shared/miniconda3/bin/activate PyPSA-GB

# Run the notebook non-interactively
jupyter nbconvert --to notebook --execute \
  --ExecutePreprocessor.timeout=1800 \
  --ExecutePreprocessor.kernel_name=PyPSA-GB \
  --output cfe_first_test.ipynb \
  notebooks/cfe_first_test.ipynb

# Or open interactively
jupyter notebook notebooks/cfe_first_test.ipynb
```

The notebook is self-contained: it loads the network, adds the C&I sub-system,
runs all three scenarios (Baseline, RES100, CFE-80), and generates comparison
plots. Edit `NETWORK_FILE`, `TARGET_BUS`, and `PPA_COSTS` at the top to try
different configurations.

---

## Extending This Work — Ideas for Students

### 1. Technology diversity
Currently the optimizer picks only wind_onshore (cheapest). Try:
- Adjusting relative costs to make offshore/solar competitive
- Adding minimum capacity constraints per technology
- Testing with different bus locations (solar-rich southern buses)

### 2. Vary CFE targets
Run a sweep from CFE-50 to CFE-100 in 10% steps and plot the cost curve.
The marginal cost of the last few % of hourly matching is theoretically steep.

### 3. Battery / storage impact
The current results show zero battery investment. This is because the grid
already provides 62% clean energy and the 80% target is easily met with
wind alone. Try:
- Higher CFE targets (90%, 95%, 100%) where storage becomes essential
- Buses with lower GridCFE (more fossil-heavy) where storage helps bridge gaps

### 4. Implement full GridCFE formula
Currently ignores inter-zonal imports (see GridCFE section above). A student
project could implement the weighted-import formula and measure how much it
changes results on the 14-zone GB network.

### 5. Custom C&I load profiles
Replace the proportional load (`bus_load × 0.05`) with realistic profiles:
- Data centre: flat 24/7
- Manufacturing: weekday peaks
- Retail: daytime only
See how profile shape affects PPA sizing and cost.

### 6. Multi-bus C&I deployment
`PrepareNetworkForCFE` already accepts a list of buses. Test what happens
when C&I sub-systems are deployed at multiple buses simultaneously — does
geographic diversity reduce total PPA cost?

---

*(append further notes here as the work progresses)*

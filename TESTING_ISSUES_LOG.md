# PyPSA-GB Testing Issues & Fixes Log

Date: 2026-03-25
Repo: /localdisk/home/shared/PyPSA-GB-latest (branch: master)
Goal: Fully working PyPSA-GB — all tests pass, all 15 tutorial notebooks execute successfully.

---

## Issue 1: Snakefile Not Found (Julien's reported error)

**Symptom**: `Error: Snakefile "Snakefile_cutouts" not found` and `Error: No Snakefile found`
**Root cause**: Snakemake was run from a directory other than the repo root. Common on Windows when the archive extracts into a nested subfolder.
**Fix**: `cd` into the folder containing both `Snakefile` and `Snakefile_cutouts` before running any snakemake command.
**Verification**: `dir Snakefile*` (Windows) or `ls Snakefile*` (Linux) — must show both files.

---

## Issue 2: Conda Environment Path Mismatch

**Symptom**: `conda activate pypsa-gb` fails with "Could not find conda environment".
**Root cause**: The environment was installed with `--prefix /localdisk/home/shared/PyPSA-GB/envs/pypsa-gb` (prefix-based), not as a named environment under the Miniconda `envs/` directory. Activation by name only works for named environments.
**Fix**: Recreated as a named environment:
```
conda env create -n PyPSA-GB -f envs/pypsa-gb.yaml
conda activate PyPSA-GB
```
**Note**: The old prefix-based environment at `/localdisk/home/shared/PyPSA-GB/envs/pypsa-gb` still exists but is not used.

---

## Issue 3: Solver License (Gurobi)

**Symptom**: Snakemake `solve_network` rule fails because Gurobi requires a commercial license file.
**Root cause**: `config/defaults.yaml` defaults to `solver: name: "gurobi"`.
**Fix**: Changed solver to HiGHS (open-source, bundled with the conda environment):
```yaml
solver:
  name: "highs"
```
**File modified**: `config/defaults.yaml` (line ~33)
**Note**: All Gurobi-specific parameters (BarHomogeneous, BarConvTol, etc.) in the same config block are ignored by HiGHS — they don't cause errors, just warnings.

---

## Issue 4: Missing Solved Network Files (Tutorial Notebooks)

**Symptom**: All 15 tutorial notebooks fail with `FileNotFoundError` — they try to load solved network files like `resources/network/Historical_2023_etys_solved.nc` that don't exist yet.
**Root cause**: These `.nc` files are outputs of the Snakemake workflow (the `solve_network` rule). They must be generated before notebooks can run.
**Fix**: Run the full Snakemake workflow to build all 6 scenario networks:
```bash
snakemake -j 4 -p
```
**Networks built** (6 total):
1. `Historical_2015_reduced_solved.nc` (3.1 MB)
2. `Historical_2023_etys_solved.nc` (8.7 MB)
3. `HT35_clustered_solved.nc` (8.0 MB)
4. `EE50_clustered_solved.nc` (7.0 MB)
5. `HT35_flex_solved.nc` (9.0 MB)
6. `HT30_event_response_solved.nc` (762 KB)
**Time**: ~1.5 hours total (LP mode with HiGHS, 4 threads)

---

## Issue 5: Stale Snakemake Lock After Interruption

**Symptom**: `LockException: Directory cannot be locked` when restarting Snakemake after a crash or sleep interrupt.
**Root cause**: Snakemake creates a lock file in `.snakemake/` that persists if the process is killed unexpectedly.
**Fix**: `snakemake --unlock` then re-run the build command.

---

## Issue 6: Jupyter Kernel Registration

**Symptom**: `jupyter nbconvert --execute` fails because the kernel name doesn't match.
**Root cause**: The conda environment needs to be registered as a Jupyter kernel.
**Fix**: 
```bash
python -m ipykernel install --user --name python3
```
Or run with `--ExecutePreprocessor.kernel_name=python3`.

---

## Final Validated State

| Test Suite          | Result                      |
|---------------------|-----------------------------|
| Smoke tests         | 23/23 passed                |
| Unit tests          | 431/431 passed (2 skipped)  |
| Workflow tests      | 75/75 passed (22 skipped)   |
| Tutorial notebooks  | 15/15 passed                |

**Environment**: Python 3.12.12, PyPSA 1.1.2, Snakemake 9.17.3, HiGHS solver
**Weather data**: 6 cutout files present (2013, 2015, 2018, 2019, 2020, 2023)
**Config change**: `config/defaults.yaml` solver switched from `gurobi` to `highs`

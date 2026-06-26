# scripts/datacenter/create_synthetic_dc_res_profile.py

from pathlib import Path
import numpy as np
import pandas as pd

PROJECT_ROOT = Path("/localdisk/home/s2748442/PyPSA_GB_datacenter")

output_file = PROJECT_ROOT / "resources/datacenters/dc_res_profile.csv"

# 8760 hourly snapshots = non-leap year
snapshots = pd.date_range(
    start="2025-01-01 00:00:00",
    periods=8760,
    freq="h",
)

datacenters = [
    "DC_SCT",
    "DC_LDN",
    "DC_MCR",
    "DC_WLS",
]

rng = np.random.default_rng(seed=42)

df = pd.DataFrame(index=snapshots)
df.index.name = "datetime"

hour = df.index.hour
dayofyear = df.index.dayofyear

# Synthetic solar profile:
# daily bell shape × seasonal factor
daily_solar = np.maximum(0, np.sin(np.pi * (hour - 6) / 12))
seasonal_solar = 0.35 + 0.65 * np.maximum(
    0,
    np.sin(2 * np.pi * (dayofyear - 80) / 365),
)

base_solar = daily_solar * seasonal_solar

# Synthetic wind profile:
# seasonal + random variation
seasonal_wind = 0.45 + 0.20 * np.cos(2 * np.pi * (dayofyear - 15) / 365)

for dc in datacenters:
    # Slight regional scaling
    if dc == "DC_SCT":
        solar_scale = 0.85
        wind_scale = 1.15
    elif dc == "DC_LDN":
        solar_scale = 1.10
        wind_scale = 0.75
    elif dc == "DC_MCR":
        solar_scale = 1.00
        wind_scale = 0.90
    elif dc == "DC_WLS":
        solar_scale = 0.95
        wind_scale = 1.05

    solar_noise = rng.normal(1.0, 0.08, len(df))
    wind_noise = rng.normal(1.0, 0.18, len(df))

    solar_profile = base_solar * solar_scale * solar_noise
    wind_profile = seasonal_wind * wind_scale * wind_noise

    solar_profile = np.clip(solar_profile, 0.0, 1.0)
    wind_profile = np.clip(wind_profile, 0.0, 1.0)

    df[f"datacenter_{dc}_solar"] = solar_profile
    df[f"datacenter_{dc}_onwind"] = wind_profile

output_file.parent.mkdir(parents=True, exist_ok=True)
df.to_csv(output_file)

print(f"Written synthetic RES profile to: {output_file}")
print(f"Rows: {len(df)}")
print(f"Columns: {list(df.columns)}")
import numpy as np
import pandas as pd


# ============================================================
# 0. Basic assumptions
# ============================================================

YEAR = 2030
HOURS_PER_YEAR = 8760

# Existing data centre demand
existing_dc_demand_twh = 10.0   # placeholder assumption

# Total data centre demand in 2030, X
# Option 1: Oxford Economics
oxford_it_power_gw = 6.2        # GW IT power in 2030
pue = 1.20                      # assumed Power Usage Effectiveness
oxford_facility_power_gw = oxford_it_power_gw * pue
oxford_demand_twh = oxford_facility_power_gw * HOURS_PER_YEAR / 1000

# Option 2: NESO
neso_low_twh = 22.0
neso_high_twh = 30.0
neso_mid_twh = (neso_low_twh + neso_high_twh) / 2

# Choose total demand source
total_demand_source = "neso_mid"   # options: "oxford", "neso_low", "neso_mid", "neso_high"

if total_demand_source == "oxford":
    total_dc_demand_twh = oxford_demand_twh
elif total_demand_source == "neso_low":
    total_dc_demand_twh = neso_low_twh
elif total_demand_source == "neso_mid":
    total_dc_demand_twh = neso_mid_twh
elif total_demand_source == "neso_high":
    total_dc_demand_twh = neso_high_twh
else:
    raise ValueError("Unknown total demand source")


# ============================================================
# 1. AI data centre demand, Y
# ============================================================

ai_share = 0.60  # assumption: 60% of 2030 DC demand belongs to AI DCs

# Option A: AI share of total 2030 demand
ai_dc_demand_twh = total_dc_demand_twh * ai_share

# Option B: AI share only of new additional demand
# Uncomment this instead if needed:
# incremental_dc_demand_twh = max(total_dc_demand_twh - existing_dc_demand_twh, 0)
# ai_dc_demand_twh = incremental_dc_demand_twh * ai_share

non_ai_dc_demand_twh = total_dc_demand_twh - ai_dc_demand_twh

total_dc_average_power_gw = total_dc_demand_twh * 1000 / HOURS_PER_YEAR
ai_dc_average_power_gw = ai_dc_demand_twh * 1000 / HOURS_PER_YEAR


# ============================================================
# 2. Location distribution, Y = sum(Z1, Z2, Z3, ...)
# ============================================================

locations = pd.DataFrame({
    "site": ["DC_SCT", "DC_LDN", "DC_MCR", "DC_WLS"],
    "region": ["Scotland", "London", "Manchester", "Wales"],
    "lat": [55.9533, 51.5072, 53.4808, 51.4816],
    "lon": [-3.1883, -0.1276, -2.2426, -3.1791],

    # Case 1: AI growth zone assumption
    "ai_growth_zone_weight": [0.30, 0.35, 0.20, 0.15],

    # Case 2: current/customer distribution assumption
    "customer_weight": [0.10, 0.55, 0.25, 0.10],

    # Case 3: RES curtailment / grid constraint assumption
    "res_curtailment_weight": [0.40, 0.10, 0.20, 0.30],
})

location_case = "case1_ai_growth_zone"
# options:
# "case0_even"
# "case1_ai_growth_zone"
# "case2_customer_distribution"
# "case3_res_curtailment"

if location_case == "case0_even":
    locations["weight"] = 1.0

elif location_case == "case1_ai_growth_zone":
    locations["weight"] = locations["ai_growth_zone_weight"]

elif location_case == "case2_customer_distribution":
    locations["weight"] = locations["customer_weight"]

elif location_case == "case3_res_curtailment":
    locations["weight"] = locations["res_curtailment_weight"]

else:
    raise ValueError("Unknown location case")

locations["allocation_fraction"] = locations["weight"] / locations["weight"].sum()

locations["ai_dc_demand_twh"] = (
    locations["allocation_fraction"] * ai_dc_demand_twh
)

locations["ai_dc_average_power_gw"] = (
    locations["allocation_fraction"] * ai_dc_average_power_gw
)

locations["ai_dc_average_power_mw"] = (
    locations["ai_dc_average_power_gw"] * 1000
)


# ============================================================
# 3. Demand pattern
# ============================================================

timestamps = pd.date_range(
    start=f"{YEAR}-01-01 00:00:00",
    periods=HOURS_PER_YEAR,
    freq="h"
)

pattern_type = "seasonal_daily"
# options:
# "flat"
# "daily"
# "seasonal_daily"

hour = timestamps.hour.values
dayofyear = timestamps.dayofyear.values

if pattern_type == "flat":
    profile = np.ones(HOURS_PER_YEAR)

elif pattern_type == "daily":
    profile = 1.0 + 0.05 * np.sin(2 * np.pi * (hour - 8) / 24)

elif pattern_type == "seasonal_daily":
    daily = 1.0 + 0.05 * np.sin(2 * np.pi * (hour - 8) / 24)
    seasonal = 1.0 + 0.10 * np.cos(2 * np.pi * (dayofyear - 15) / 365)
    profile = daily * seasonal

else:
    raise ValueError("Unknown pattern type")

# Normalize profile so that sum over the year is 1
normalized_profile = profile / profile.sum()


# ============================================================
# 4. Build hourly demand per location
# ============================================================

hourly_demands = []

for _, row in locations.iterrows():
    annual_demand_mwh = row["ai_dc_demand_twh"] * 1e6

    site_profile = pd.DataFrame({
        "timestamp": timestamps,
        "site": row["site"],
        "region": row["region"],
        "ai_dc_demand_mw": annual_demand_mwh * normalized_profile
    })

    hourly_demands.append(site_profile)

hourly_ai_dc_demand = pd.concat(hourly_demands, ignore_index=True)


# ============================================================
# 5. Print summary
# ============================================================

print("========== 2030 Data Centre Demand Estimate ==========")
print(f"Selected demand source: {total_demand_source}")
print(f"Total DC demand in 2030, X: {total_dc_demand_twh:.2f} TWh/year")
print(f"Total DC average power: {total_dc_average_power_gw:.2f} GW")
print()
print(f"AI share: {ai_share:.0%}")
print(f"AI DC demand, Y: {ai_dc_demand_twh:.2f} TWh/year")
print(f"AI DC average power: {ai_dc_average_power_gw:.2f} GW")
print(f"Non-AI DC demand: {non_ai_dc_demand_twh:.2f} TWh/year")
print()
print("========== Spatial Allocation ==========")
print(locations[
    [
        "site",
        "region",
        "allocation_fraction",
        "ai_dc_demand_twh",
        "ai_dc_average_power_mw",
    ]
])
print()
print("========== Hourly Demand Sample ==========")
print(hourly_ai_dc_demand.head())
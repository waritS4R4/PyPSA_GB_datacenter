from pyproj import Transformer
import numpy as np
import pandas as pd

def dc_buses_of(net):
    idx = net.buses.index.astype(str)
    return idx[idx.str.contains("datacenter", case=False, regex=False)].tolist()


def _looks_like_lonlat(x, y):
    x = pd.to_numeric(x, errors="coerce").dropna()
    y = pd.to_numeric(y, errors="coerce").dropna()

    if x.empty or y.empty:
        return False

    return x.between(-180, 180).all() and y.between(-90, 90).all()


def haversine_km(lon1, lat1, lon2, lat2):
    R = 6371.0

    lon1 = np.radians(lon1)
    lat1 = np.radians(lat1)
    lon2 = np.radians(lon2)
    lat2 = np.radians(lat2)

    dlon = lon2 - lon1
    dlat = lat2 - lat1

    a = (
        np.sin(dlat / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2) ** 2
    )

    return 2 * R * np.arcsin(np.sqrt(a))


def nearest_bus(n, lon, lat, carrier="AC"):
    """
    Find nearest grid bus to a lon/lat point.

    Input lon/lat is assumed to be WGS84 EPSG:4326.
    If network buses are OSGB36 / British National Grid, the point is converted
    to EPSG:27700 before distance calculation.
    """
    buses = n.buses.copy()

    if carrier and "carrier" in buses.columns:
        buses = buses[buses.carrier == carrier]

    # Avoid selecting external/interconnector placeholder buses
    bad_name_mask = buses.index.astype(str).str.contains(
        "External|HVDC_External|Interconnector|interconnector",
        case=False,
        regex=True,
    )
    buses = buses[~bad_name_mask]

    # Require valid coordinates
    buses["x"] = pd.to_numeric(buses["x"], errors="coerce")
    buses["y"] = pd.to_numeric(buses["y"], errors="coerce")
    buses = buses.dropna(subset=["x", "y"])

    if buses.empty:
        raise ValueError("No valid buses available after carrier/external filtering.")

    buses_are_lonlat = _looks_like_lonlat(buses["x"], buses["y"])

    if buses_are_lonlat:
        distances = buses.apply(
            lambda row: haversine_km(lon, lat, row["x"], row["y"]),
            axis=1,
        )
    else:
        # Network buses are projected, e.g. OSGB36 / British National Grid
        transformer = Transformer.from_crs(
            "EPSG:4326",
            "EPSG:27700",
            always_xy=True,
        )

        x_osgb, y_osgb = transformer.transform(float(lon), float(lat))

        distances = np.sqrt(
            (buses["x"] - x_osgb) ** 2
            + (buses["y"] - y_osgb) ** 2
        )

    return distances.idxmin()

"""
curtailment_utils.py

Utility functions for calculating renewable curtailment by bus and
generator in a solved PyPSA network.

Example
-------
>>> from curtailment_utils import calculate_curtailment_by_bus, get_top_curtailed_buses
>>> results = calculate_curtailment_by_bus(network, renewable_carriers=["wind_onshore", "solar_pv"])
>>> top_buses = get_top_curtailed_buses(results["curtailment_by_bus_mwh"], top_n=50)
"""

def calculate_curtailment_by_bus(n, renewable_carriers=None):
    """
    Calculate renewable curtailment by generator and bus.

    Curtailment is defined as:

        available generation - actual dispatch

    Parameters
    ----------
    n : pypsa.Network
        Solved PyPSA network.

    renewable_carriers : list of str, optional
        Renewable carriers to include, for example:
        ["onwind", "offwind-ac", "offwind-dc", "solar"]

        If None, all generators are included.

    Returns
    -------
    dict with the following keys:
        "curtailment_by_generator_mw" : pd.DataFrame
            Curtailment [MW] for each generator at each snapshot.
        "curtailment_by_bus_mw" : pd.DataFrame
            Curtailment [MW] at each bus and snapshot.
        "curtailment_by_bus_mwh" : pd.Series
            Total curtailment [MWh] at each bus over the whole simulation.
        "curtailment_by_generator_mwh" : pd.Series
            Total curtailment [MWh] for each generator.
        "p_available" : pd.DataFrame
            Available generation [MW] for each generator at each snapshot.
        "p_dispatch" : pd.DataFrame
            Actual dispatch [MW] for each generator at each snapshot.
        "generator_bus" : pd.Series
            Mapping of generator name to bus.
    """

    # ---------------------------------------------------------
    # 1. Select generators
    # ---------------------------------------------------------
    gens = n.generators.copy()

    if renewable_carriers is not None:
        gens = gens[gens["carrier"].isin(renewable_carriers)]

    gen_names = gens.index

    # ---------------------------------------------------------
    # 2. Available renewable generation
    #
    # available = p_max_pu * p_nom
    # ---------------------------------------------------------
    
    #p_max_pu = n.generators_t.p_max_pu[gen_names]

    p_max_pu = n.get_switchable_as_dense("Generator", "p_max_pu")[gen_names]
    p_nom = gens["p_nom_opt"].where(gens["p_nom_extendable"], gens["p_nom"])
    
    p_available = p_max_pu.multiply(p_nom, axis=1)

    # ---------------------------------------------------------
    # 3. Actual dispatch
    # ---------------------------------------------------------
    p_dispatch = n.generators_t.p[gen_names]

    # ---------------------------------------------------------
    # 4. Curtailment per generator
    #
    # Numerical tolerances can occasionally create very small
    # negative values, so clip at zero.
    # ---------------------------------------------------------
    # curtailment_by_generator_mw = (p_available - p_dispatch).clip(lower=0)
    curtailment_by_generator_mw = (p_available - p_dispatch) # check if it's zero becase of the cap

    # ---------------------------------------------------------
    # 5. Group generators by bus
    # ---------------------------------------------------------
    generator_bus = gens["bus"]

    curtailment_by_bus_mw = (
        curtailment_by_generator_mw.T.groupby(generator_bus).sum().T
    )

    # Include buses with zero renewable curtailment
    curtailment_by_bus_mw = curtailment_by_bus_mw.reindex(
        columns=n.buses.index, fill_value=0
    )

    # ---------------------------------------------------------
    # 6. Snapshot weights
    #
    # This converts MW at each snapshot into MWh.
    # ---------------------------------------------------------
    if "generators" in n.snapshot_weightings.columns:
        weights = n.snapshot_weightings["generators"]
    else:
        weights = pd.Series(1.0, index=n.snapshots)

    # ---------------------------------------------------------
    # 7. Total curtailment by bus [MWh]
    # ---------------------------------------------------------
    curtailment_by_bus_mwh = curtailment_by_bus_mw.multiply(
        weights, axis=0
    ).sum(axis=0)

    # ---------------------------------------------------------
    # 8. Total curtailment by generator [MWh]
    # ---------------------------------------------------------
    curtailment_by_generator_mwh = curtailment_by_generator_mw.multiply(
        weights, axis=0
    ).sum(axis=0)

    return {
        "curtailment_by_generator_mw": curtailment_by_generator_mw,
        "curtailment_by_bus_mw": curtailment_by_bus_mw,
        "curtailment_by_bus_mwh": curtailment_by_bus_mwh,
        "curtailment_by_generator_mwh": curtailment_by_generator_mwh,
        "p_available": p_available,
        "p_dispatch": p_dispatch,
        "generator_bus": generator_bus,
    }

def calculate_curtailment_by_bus_stats(n, renewable_carriers=None):
    """
    Calculate renewable curtailment by bus using PyPSA's statistics module.

    PyPSA defines curtailment as (p_max_pu * p_nom_opt - p).clip(lower=0),
    weighted by the snapshot weightings, which matches the manual version.

    Returns
    -------
    dict with:
        "curtailment_by_bus_carrier_mwh" : pd.Series  [MWh], MultiIndex (bus, carrier)
        "curtailment_by_bus_mwh"         : pd.Series  [MWh], index = bus
        "curtailment_by_carrier_mwh"     : pd.Series  [MWh], index = carrier
        "curtailment_by_bus_mw"          : pd.DataFrame [MW weighted by snapshot
                                           weights], snapshots x buses
    """

    # Total curtailment per (bus, carrier) over all snapshots
    by_bus_carrier = n.statistics.curtailment(
        comps="Generator",
        groupby=["bus", "carrier"],
        aggregate_time="sum",
        nice_names=False,          # keep raw carrier names so filtering works
    )

    # Time-resolved curtailment per (bus, carrier)
    by_bus_carrier_t = n.statistics.curtailment(
        comps="Generator",
        groupby=["bus", "carrier"],
        aggregate_time=False,
        nice_names=False,
    )

    # Newer PyPSA versions may return a DataFrame with a component level;
    # reduce to a Series / consistent frame
    if isinstance(by_bus_carrier, pd.DataFrame):
        by_bus_carrier = by_bus_carrier.squeeze(axis=1) if by_bus_carrier.shape[1] == 1 \
            else by_bus_carrier.sum(axis=1)
    if "Generator" in by_bus_carrier.index.names:
        by_bus_carrier = by_bus_carrier.droplevel("component")

    # Filter carriers (this also removes your "data_center load" generators)
    if renewable_carriers is not None:
        by_bus_carrier = by_bus_carrier[
            by_bus_carrier.index.get_level_values("carrier").isin(renewable_carriers)
        ]
        keep = by_bus_carrier_t.index.get_level_values("carrier").isin(renewable_carriers) \
            if by_bus_carrier_t.index.nlevels > 1 else slice(None)
        by_bus_carrier_t = by_bus_carrier_t[keep]

    # Aggregate
    by_bus = (
        by_bus_carrier.groupby(level="bus").sum()
        .reindex(n.buses.index, fill_value=0.0)
    )
    by_carrier = by_bus_carrier.groupby(level="carrier").sum()

    # Snapshots x buses time series
    ts = by_bus_carrier_t
    if "component" in ts.index.names:
        ts = ts.droplevel("component")
    by_bus_t = (
        ts.groupby(level="bus").sum().T
        .reindex(columns=n.buses.index, fill_value=0.0)
    )

    return {
        "curtailment_by_bus_carrier_mwh": by_bus_carrier,
        "curtailment_by_bus_mwh": by_bus,
        "curtailment_by_carrier_mwh": by_carrier,
        "curtailment_by_bus_mw": by_bus_t,
    }


def get_top_curtailed_buses(curtailment_by_bus_mwh, top_n=50):
    """
    Build a sorted DataFrame of the buses with the highest annual curtailment.

    Parameters
    ----------
    curtailment_by_bus_mwh : pd.Series
        Total curtailment [MWh] indexed by bus, as returned by
        `calculate_curtailment_by_bus`.

    top_n : int, optional
        Number of top buses to return (default 50).

    Returns
    -------
    pd.DataFrame
        Columns: "bus", "total annual curtailment_mwh", sorted descending.
    """
    df = pd.DataFrame(
        {
            "bus": curtailment_by_bus_mwh.index,
            "total annual curtailment_mwh": curtailment_by_bus_mwh.values,
        }
    ).sort_values(by="total annual curtailment_mwh", ascending=False)

    return df.head(top_n)

# if __name__ == "__main__":
#     # Example standalone usage.
#     # Replace this with code to load your own network, e.g.:
#     # import pypsa
#     # network = pypsa.Network("path/to/network.nc")

#     network = None  # placeholder - set this to a solved pypsa.Network

#     if network is None:
#         raise RuntimeError(
#             "Set 'network' to a solved pypsa.Network before running this script directly."
#         )

#     renewable_carriers = [
#         "wind_onshore",
#         "wind_offshore",
#         "solar_pv",
#     ]

#     results = calculate_curtailment_by_bus(
#         network, renewable_carriers=renewable_carriers
#     )

#     curtailment_by_bus_mwh_df = get_top_curtailed_buses(
#         results["curtailment_by_bus_mwh"], top_n=50
#     )

#     print(curtailment_by_bus_mwh_df)

from pyproj import Transformer
import numpy as np
import pandas as pd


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
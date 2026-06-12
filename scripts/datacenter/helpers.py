# Helper functions for data center integration in PyPSA-GB

from math import asin, cos, sin, sqrt
from turtle import radians


def haversine_km(lon1, lat1, lon2, lat2):
    from math import radians, sin, cos, asin, sqrt

    lon1, lat1, lon2, lat2 = map(radians, [lon1, lat1, lon2, lat2])
    dlon = lon2 - lon1
    dlat = lat2 - lat1

    a = sin(dlat / 2)**2 + cos(lat1) * cos(lat2) * sin(dlon / 2)**2
    return 2 * 6371 * asin(sqrt(a))


def nearest_bus(n, lon, lat, carrier="AC"):
    buses = n.buses.copy()

    if carrier and "carrier" in buses.columns:
        buses = buses[buses.carrier == carrier]

    distances = buses.apply(
        lambda row: haversine_km(lon, lat, row["x"], row["y"]),
        axis=1,
    )

    return distances.idxmin()

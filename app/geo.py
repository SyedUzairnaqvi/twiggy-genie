import math
from typing import Any

from app.data import RESTAURANTS


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius_km = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlng / 2) ** 2
    )
    return 2 * radius_km * math.asin(math.sqrt(a))


def estimate_travel_minutes(
    restaurant: dict[str, Any],
    address_lat: float | None = None,
    address_lng: float | None = None,
) -> int:
    """Estimate travel minutes from a restaurant to an address or city centroid.

    data/restaurants.json has no distance, radius, area, or user-location field;
    every record provides city, lat, and lng. Without address coordinates this
    computes the haversine distance to the mean lat/lng of restaurants in the
    same city at 20 km/h (3 min/km), rounded up with a 5-minute floor. When an
    address coordinate is supplied, distance is measured to that point instead.
    """
    if address_lat is not None and address_lng is not None:
        target_lat, target_lng = address_lat, address_lng
    else:
        city_restaurants = [
            entry
            for entry in RESTAURANTS.values()
            if entry["city"] == restaurant["city"]
        ]
        target_lat = sum(entry["lat"] for entry in city_restaurants) / len(
            city_restaurants
        )
        target_lng = sum(entry["lng"] for entry in city_restaurants) / len(
            city_restaurants
        )
    distance_km = haversine_km(
        restaurant["lat"],
        restaurant["lng"],
        target_lat,
        target_lng,
    )
    return max(5, math.ceil(distance_km * 3))

"""Postcode regions and rough travel-time estimates.

Used by the back office to show which region an inspection is in and to
warn when an inspector's day has long drives between jobs. Estimates are
deliberately rough: they come from a fixed table of region centres.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .validators import postcode_area

# Approximate centre (lat, lon) of a few postcode areas.
AREA_CENTRES = {
    "AB": (57.15, -2.11),
    "B": (52.48, -1.90),
    "BS": (51.45, -2.59),
    "CB": (52.21, 0.12),
    "CF": (51.48, -3.18),
    "E": (51.53, -0.05),
    "EC": (51.52, -0.09),
    "EH": (55.95, -3.19),
    "G": (55.86, -4.25),
    "L": (53.41, -2.98),
    "LS": (53.80, -1.55),
    "M": (53.48, -2.24),
    "N": (51.56, -0.10),
    "NE": (54.97, -1.61),
    "NW": (51.55, -0.17),
    "OX": (51.75, -1.26),
    "S": (53.38, -1.47),
    "SE": (51.47, -0.06),
    "SW": (51.46, -0.17),
    "W": (51.51, -0.20),
    "WC": (51.52, -0.12),
}

REGIONS = {
    "London": {"E", "EC", "N", "NW", "SE", "SW", "W", "WC"},
    "Midlands": {"B"},
    "North West": {"L", "M"},
    "North East": {"NE", "LS", "S"},
    "South West": {"BS"},
    "East": {"CB"},
    "South East": {"OX"},
    "Scotland": {"AB", "EH", "G"},
    "Wales": {"CF"},
}

AVERAGE_SPEED_KMH = {"London": 18, "default": 45}


@dataclass
class TravelEstimate:
    distance_km: float
    minutes: int


def region_for(postcode: str) -> str:
    area = postcode_area(postcode)
    for region, areas in REGIONS.items():
        if area in areas:
            return region
    return "Unknown"


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def estimate_travel(from_postcode: str, to_postcode: str) -> TravelEstimate | None:
    a = AREA_CENTRES.get(postcode_area(from_postcode))
    b = AREA_CENTRES.get(postcode_area(to_postcode))
    if a is None or b is None:
        return None
    distance = haversine_km(a, b) * 1.3  # roads are not straight lines
    region = region_for(to_postcode)
    speed = AVERAGE_SPEED_KMH.get(region, AVERAGE_SPEED_KMH["default"])
    minutes = max(10, round(distance / speed * 60))
    return TravelEstimate(round(distance, 1), minutes)


def long_drives(postcodes: list[str], threshold_minutes: int = 60) -> list[tuple[str, str, int]]:
    """Consecutive stops whose estimated drive is longer than the threshold."""
    warnings = []
    for here, there in zip(postcodes, postcodes[1:]):
        estimate = estimate_travel(here, there)
        if estimate and estimate.minutes > threshold_minutes:
            warnings.append((here, there, estimate.minutes))
    return warnings

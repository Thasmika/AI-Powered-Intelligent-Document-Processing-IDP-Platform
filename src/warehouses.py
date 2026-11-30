"""
EFL Global IDP — Warehouse Registry (v1.1.0 Multi-Warehouse Scaling)
====================================================================
Single source of truth for the 7 physical warehouses.  Used by:
  * the upload endpoint (to tag every scan with its origin warehouse),
  * the dashboard / folder explorer APIs (filtering),
  * the frontend (GET /api/v1/warehouses).

Legacy scans that arrive without a warehouse tag (old Bat servers, local
drops into scanner_input/, records recovered from disk) are labelled
DEFAULT_WAREHOUSE so nothing is ever dropped or null.
"""

from typing import Optional

DEFAULT_WAREHOUSE = "General"

WAREHOUSES = [
    {
        "page": 1, "slug": "orugodawatta", "name": "Orugodawatta",
        "display_name": "Orugodawatta Logistics Hub", "short_label": "Orugodawatta Hub",
        "terminal_id": "WH-01-ORU",
        "description": "Central Inland Container Depot & Multi-line Staging Hub",
    },
    {
        "page": 2, "slug": "indiya", "name": "Indiya",
        "display_name": "Indiya Facility", "short_label": "Indiya Facility",
        "terminal_id": "WH-02-IND",
        "description": "Cross-Border Regional Transshipment & Logistics Center",
    },
    {
        "page": 3, "slug": "peliyagoda", "name": "Peliyagoda",
        "display_name": "Peliyagoda Center", "short_label": "Peliyagoda Center",
        "terminal_id": "WH-03-PEL",
        "description": "Primary Dry Freight & Domestic Distribution Terminal",
    },
    {
        "page": 4, "slug": "kandana", "name": "Kandana",
        "display_name": "Kandana Depot", "short_label": "Kandana Depot",
        "terminal_id": "WH-04-KAN",
        "description": "North-Corridor Heavy Freight & Bonded Container Yard",
    },
    {
        "page": 5, "slug": "katunayake", "name": "Katunayake",
        "display_name": "Katunayake Terminal", "short_label": "Katunayake Terminal",
        "terminal_id": "WH-05-KAT",
        "description": "International Free-Trade Zone & Air/Sea Cargo Terminal",
    },
    {
        "page": 6, "slug": "batapotha", "name": "Batapotha",
        "display_name": "Batapotha Logistics", "short_label": "Batapotha Logistics",
        "terminal_id": "WH-06-BAT",
        "description": "Bulk Packaging, Consolidation & Regional Transit Facility",
    },
    {
        "page": 7, "slug": "ekala", "name": "Ekala",
        "display_name": "Ekala Facility", "short_label": "Ekala Warehouse",
        "terminal_id": "WH-07-EKA",
        "description": "Industrial Cluster Staging & Specialized Container Store",
    },
]

_BY_KEY = {}
for _w in WAREHOUSES:
    _BY_KEY[_w["slug"].lower()] = _w
    _BY_KEY[_w["name"].lower()] = _w


def find_warehouse(value: Optional[str]) -> Optional[dict]:
    """Case-insensitive lookup by name or slug ("Orugodawatta" / "orugodawatta")."""
    if not value:
        return None
    return _BY_KEY.get(str(value).strip().lower())


def normalize_warehouse(value: Optional[str]) -> str:
    """
    Returns the canonical warehouse name for storage in the DB.
    Unknown / empty values fall back to DEFAULT_WAREHOUSE.
    """
    wh = find_warehouse(value)
    return wh["name"] if wh else DEFAULT_WAREHOUSE


def warehouse_slug(value: Optional[str]) -> Optional[str]:
    wh = find_warehouse(value)
    return wh["slug"] if wh else None


def resolve_filter(value: Optional[str]) -> Optional[str]:
    """
    Converts a ?warehouse= query value into the DB value to filter on.
    Returns None for "no filter" (empty / ALL).  "General" is a valid filter
    for legacy / unassigned records.
    """
    if not value:
        return None
    v = str(value).strip()
    if v.upper() == "ALL":
        return None
    if v.lower() in ("general", "unassigned", "general / unassigned"):
        return DEFAULT_WAREHOUSE
    wh = find_warehouse(v)
    return wh["name"] if wh else v

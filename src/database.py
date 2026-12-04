"""Shared, lazy connection to the local OSM database."""

import os

from pymongo import MongoClient


_client = None
STATION_QUERY = {
    "tags.amenity": "charging_station",
    "tags.motorcar": {"$ne": "no"},
    "tags.motor_vehicle": {"$ne": "no"},
}
AMENITY_INDEX = [("tags.amenity", 1), ("lat", 1), ("lon", 1)]


def get_collection():
    """Return the amenities collection, creating the client on first use."""
    global _client
    if _client is None:
        _client = MongoClient(
            os.environ.get("MONGODB_URI", "mongodb://127.0.0.1:27017"),
            serverSelectionTimeoutMS=3000,
        )
    return _client["ev_charging"]["amenities"]

"""Small HTTP adapters for the prepared OSRM graph and Swiss address search."""

from collections import OrderedDict
from html.parser import HTMLParser
from http.client import HTTPException
import json
import math
from numbers import Real
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .download_osm import DEFAULT_BBOX, outer_bbox, validate_bbox


GEOCODE_URL = "https://api3.geo.admin.ch/rest/services/ech/SearchServer"
MAX_SNAP_DISTANCE_M = 250
HTTP_TIMEOUT_S = 5
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
GEOCODE_CACHE_SIZE = 256
GEOCODE_CACHE_TTL_S = 3600


class RoutingError(Exception):
    """An expected failure with a public message and stable API error code."""

    def __init__(self, message, code, status):
        super().__init__(message)
        self.code = code
        self.status = status


def _number(value):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError("Expected a finite number.")
    try:
        number = float(value)
    except (ValueError, OverflowError) as error:
        raise ValueError("Expected a finite number.") from error
    if not math.isfinite(number):
        raise ValueError("Expected a finite number.")
    return number


def _location(value):
    if not isinstance(value, dict):
        raise ValueError("Expected a location with lat and lon.")
    try:
        lat, lon = _number(value["lat"]), _number(value["lon"])
    except KeyError as error:
        raise ValueError("Expected a location with lat and lon.") from error
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Coordinates are outside the valid latitude/longitude range.")
    return {"lat": lat, "lon": lon}


def _coordinate(value):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("Expected longitude and latitude.")
    point = _location({"lon": value[0], "lat": value[1]})
    return [point["lon"], point["lat"]]


def _nonnegative(value):
    number = _number(value)
    if number < 0:
        raise ValueError("Expected a nonnegative number.")
    return number


def _unavailable(service):
    if service == "routing":
        return RoutingError(
            "Die Routenberechnung ist zurzeit nicht verfügbar.",
            "routing_unavailable", 503,
        )
    return RoutingError(
        "Die Adresssuche ist zurzeit nicht verfügbar. Bitte einen Punkt auf der Karte wählen.",
        "geocoding_unavailable", 503,
    )


def _get_json(url, service):
    request = Request(url, headers={
        "Accept": "application/json",
        "User-Agent": "Gruppe1-PM3/0.1 (routing and address search)",
    })
    try:
        try:
            response = urlopen(request, timeout=HTTP_TIMEOUT_S)
        except HTTPError as error:
            # OSRM reports an unsnappable input with HTTP 400 and a JSON code.
            if service != "routing" or error.code != 400:
                error.close()
                raise
            response = error
        with response:
            payload = response.read(MAX_RESPONSE_BYTES + 1)
        if len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("Response exceeded the size limit.")
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data
    except (OSError, URLError, HTTPException, ValueError) as error:
        raise _unavailable(service) from error


def _read_manifest(path):
    if path is None:
        return {}
    try:
        with Path(path).open(encoding="utf-8") as source:
            data = json.load(source)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class _PlainLabel(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _plain_label(value):
    if not isinstance(value, str):
        raise ValueError("Expected an address label.")
    parser = _PlainLabel()
    parser.feed(value)
    parser.close()
    label = " ".join(" ".join(parser.parts).split())
    if not label:
        raise ValueError("Expected a nonempty address label.")
    return label


class RoutingService:
    """Keep HTTP details, validation and the bounded address cache out of Flask."""

    def __init__(self, *, bbox=None, padding=None, osrm_url="http://127.0.0.1:5002",
                 manifest_path=None):
        manifest = _read_manifest(manifest_path)
        self.bbox = validate_bbox(bbox if bbox is not None else manifest.get("bbox", DEFAULT_BBOX))
        self.outer_bbox = outer_bbox(self.bbox, padding if padding is not None else manifest.get("padding", 0.1))
        self.osrm_url = osrm_url.rstrip("/")
        dataset = manifest.get("dataset", {})
        self.dataset = dataset if isinstance(dataset, dict) else {}
        self._cache = OrderedDict()
        self._cache_lock = Lock()

    def info(self):
        return {
            "bbox": list(self.bbox), "outer_bbox": list(self.outer_bbox),
            "max_snap_distance_m": MAX_SNAP_DISTANCE_M, "dataset": self.dataset,
        }

    def route(self, payload):
        try:
            if not isinstance(payload, dict):
                raise ValueError("Expected an object with origin and destination.")
            origin = _location(payload.get("origin"))
            destination = _location(payload.get("destination"))
        except ValueError as error:
            raise RoutingError(
                "Start und Ziel benötigen gültige numerische Breiten- und Längengrade.",
                "invalid_request", 400,
            ) from error
        south, west, north, east = self.bbox
        for point in (origin, destination):
            if not (south <= point["lat"] <= north and west <= point["lon"] <= east):
                raise RoutingError(
                    "Bitte Start und Ziel innerhalb des erfassten Routengebiets wählen.",
                    "outside_region", 422,
                )
        coordinates = ";".join(f"{point['lon']},{point['lat']}" for point in (origin, destination))
        query = urlencode({
            "overview": "full", "geometries": "geojson", "steps": "false",
            "alternatives": "false", "radiuses": f"{MAX_SNAP_DISTANCE_M};{MAX_SNAP_DISTANCE_M}",
        })
        data = _get_json(f"{self.osrm_url}/route/v1/driving/{coordinates}?{query}", "routing")
        if data.get("code") == "NoSegment":
            raise RoutingError(
                "Im Umkreis von 250 Metern um den gewählten Ort wurde keine befahrbare Strasse gefunden.",
                "no_segment", 422,
            )
        if data.get("code") == "NoRoute":
            raise RoutingError(
                "Im erfassten Strassennetz verbindet keine befahrbare Route diese Orte.",
                "no_route", 422,
            )
        try:
            if data.get("code") != "Ok":
                raise ValueError("OSRM did not return a route.")
            routes, waypoints = data["routes"], data["waypoints"]
            if not isinstance(routes, list) or not routes or not isinstance(routes[0], dict):
                raise ValueError("Expected a route.")
            if not isinstance(waypoints, list) or len(waypoints) != 2:
                raise ValueError("Expected two snapped waypoints.")
            route = routes[0]
            geometry = route["geometry"]
            if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
                raise ValueError("Expected a GeoJSON LineString.")
            points = geometry.get("coordinates")
            if not isinstance(points, list) or len(points) < 2:
                raise ValueError("Expected route coordinates.")
            result = {
                "geometry": {"type": "LineString", "coordinates": [_coordinate(point) for point in points]},
                "distance_m": _nonnegative(route["distance"]),
                "duration_s": _nonnegative(route["duration"]),
                "dataset": self.dataset,
            }
            for name, requested, waypoint in zip(("origin", "destination"), (origin, destination), waypoints):
                if not isinstance(waypoint, dict):
                    raise ValueError("Expected a snapped waypoint.")
                lon, lat = _coordinate(waypoint["location"])
                distance = _nonnegative(waypoint["distance"])
                if distance > MAX_SNAP_DISTANCE_M:
                    raise RoutingError(
                        "Im Umkreis von 250 Metern um den gewählten Ort wurde keine befahrbare Strasse gefunden.",
                        "no_segment", 422,
                    )
                result[name] = {
                    "requested": requested, "snapped": {"lat": lat, "lon": lon},
                    "snap_distance_m": distance,
                }
            return result
        except (KeyError, TypeError, ValueError) as error:
            raise _unavailable("routing") from error

    def geocode(self, query):
        query = " ".join(query.split()) if isinstance(query, str) else ""
        if not query or len(query) > 200 or len(query.split()) > 10:
            raise RoutingError(
                "Bitte eine Adresse mit höchstens 10 Wörtern und 200 Zeichen eingeben.",
                "invalid_request", 400,
            )
        with self._cache_lock:
            cached = self._cache.get(query)
            if cached is not None:
                expires, results = cached
                if monotonic() < expires:
                    self._cache.move_to_end(query)
                    return {"results": [dict(result) for result in results]}
                del self._cache[query]
        parameters = urlencode({
            "type": "locations", "origins": "address", "searchText": query,
            "sr": 4326, "limit": 5,
        })
        data = _get_json(f"{GEOCODE_URL}?{parameters}", "geocoding")
        try:
            entries = data["results"]
            if not isinstance(entries, list):
                raise ValueError("Expected an address result list.")
            results = []
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get("attrs"), dict):
                    raise ValueError("Expected address attributes.")
                attrs = entry["attrs"]
                if attrs.get("origin") != "address":
                    continue
                point = _location(attrs)
                results.append({"label": _plain_label(attrs.get("label")), **point})
                if len(results) == 5:
                    break
        except (KeyError, TypeError, ValueError) as error:
            raise _unavailable("geocoding") from error
        with self._cache_lock:
            self._cache[query] = (monotonic() + GEOCODE_CACHE_TTL_S, results)
            self._cache.move_to_end(query)
            while len(self._cache) > GEOCODE_CACHE_SIZE:
                self._cache.popitem(last=False)
        return {"results": [dict(result) for result in results]}

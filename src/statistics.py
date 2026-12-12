"""Geographic EV and amenity statistics for the imported point snapshot."""

from collections import Counter, OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass
from functools import lru_cache
from itertools import batched, chain
import hashlib
import json
import math
from pathlib import Path
from threading import Lock
from time import monotonic

from flask import Blueprint, Response, current_app, jsonify, request
import numpy as np
from pyproj import Geod, Transformer
from scipy.spatial import cKDTree
from pymongo.errors import PyMongoError
import shapely
from shapely.geometry import LineString, shape
from shapely.ops import polylabel

from .connectors import CONNECTOR_FAMILIES, charger_profile as _charger_profile, families_for_sockets
from .database import STATION_QUERY, get_collection
from .routing import RoutingError, _coordinate, _location


statistics_api = Blueprint("statistics", __name__)
AMENITIES = ("toilets", "drinking_water", "restaurant", "cafe", "parking", "pharmacy")
ROUTE_RADIUS_M = 1000
STATION_RADIUS_M = 500
POWER_BANDS_KW = (22, 50, 150)
AREA_CACHE_SIZE = 32
AMENITY_INDEXES = {kind: index for index, kind in enumerate(AMENITIES)}
FAMILY_BITS = {kind: 1 << index for index, kind in enumerate(CONNECTOR_FAMILIES)}
EARTH_CARTESIAN = Transformer.from_crs("EPSG:4326", "EPSG:4978", always_xy=True)
DISTANCE_BANDS_M = (2000, 5000, 10000, 25000)
CANTONS_PATH = Path(__file__).with_name("boundaries") / "swiss-cantons.geojson"
GEOD = Geod(ellps="WGS84")
SWISS_GRID = Transformer.from_crs("EPSG:4326", "EPSG:2056", always_xy=True)
WGS84 = Transformer.from_crs("EPSG:2056", "EPSG:4326", always_xy=True)


@lru_cache(maxsize=1)
def _boundaries():
    with CANTONS_PATH.open(encoding="utf-8") as source:
        features = json.load(source)["features"]
    cantons = {f["properties"]["canton"]: shape(f["geometry"]) for f in features}
    country = shapely.coverage_union_all(list(cantons.values()))
    for region in [country, *cantons.values()]:
        shapely.prepare(region)
    return country, cantons


@lru_cache(maxsize=1)
def _canton_lookup():
    _, cantons = _boundaries()
    return [(code, cantons[code].bounds, cantons[code]) for code in sorted(cantons)]


def _canton_at(lon, lat):
    # A point exactly on a shared border belongs to the first ISO code.
    for code, (west, south, east, north), region in _canton_lookup():
        if west <= lon <= east and south <= lat <= north and shapely.intersects_xy(region, lon, lat):
            return code
    return None


@lru_cache(maxsize=1)
def _overview_geojson():
    _, cantons = _boundaries()
    # Simplify adjacent polygons together so both sides of each border align.
    outlines = shapely.coverage_simplify(list(cantons.values()), 0.004)
    features = []
    for (code, _), outline in zip(cantons.items(), outlines):
        outline = shapely.set_precision(outline, 0.0001)
        main_polygon = max(shapely.get_parts(outline), key=lambda part: part.area)
        anchor = polylabel(main_polygon, tolerance=0.005)
        features.append({
            "type": "Feature",
            "properties": {"canton": code, "label": [round(anchor.x, 4), round(anchor.y, 4)]},
            "geometry": json.loads(shapely.to_geojson(outline)),
        })
    # Prioritize labels of larger cantons on a crowded overview map.
    features.sort(key=lambda f: cantons[f["properties"]["canton"]].area, reverse=True)
    return json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":"))


@statistics_api.get("/api/cantons")
def canton_outlines():
    response = Response(_overview_geojson(), mimetype="application/geo+json")
    response.cache_control.public = True
    response.cache_control.max_age = 86400
    response.add_etag()
    return response.make_conditional(request)


def _bbox_query(bounds):
    west, south, east, north = bounds
    return {"lat": {"$gte": south, "$lte": north}, "lon": {"$gte": west, "$lte": east}}


def _public_doc(doc):
    return {"id": str(doc["_id"]), "lat": doc["lat"], "lon": doc["lon"], "tags": doc["tags"]}


def _scope(payload):
    if not isinstance(payload, dict) or set(payload) - {"location", "geometry", "canton", "connector"}:
        raise ValueError("Invalid scope")
    if sum(key in payload for key in ("geometry", "location", "canton")) > 1:
        raise ValueError("Invalid scope")
    if "geometry" in payload:
        geometry = payload["geometry"]
        if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
            raise ValueError("Invalid route geometry")
        coords = geometry.get("coordinates")
        if not isinstance(coords, list) or not 2 <= len(coords) <= 100000:
            raise ValueError("Invalid route coordinates")
        return "route", LineString([_coordinate(point) for point in coords]), None, None
    country, cantons = _boundaries()
    if "canton" in payload:
        code = payload["canton"]
        if not isinstance(code, str) or code not in cantons:
            raise ValueError("Invalid canton")
        return "canton", cantons[code], code, None
    if "location" in payload:
        loc = _location(payload["location"])
        code = _canton_at(loc["lon"], loc["lat"])
        if code is not None:
            return "canton", cantons[code], code, loc
        raise RoutingError("Der gewählte Ort liegt ausserhalb der Schweiz.", "outside_switzerland", 422)
    return "switzerland", country, None, None


def _distance(location, doc):
    return GEOD.inv(location["lon"], location["lat"], doc["lon"], doc["lat"])[2]


def _canton_codes(lons, lats):
    # Vectorized for a complete station snapshot. At a shared boundary, the
    # first matching ISO code wins, using the same tie-break as a chosen address.
    codes = np.full(len(lons), "", dtype="U2")
    for code, (w, s, e, n), region in _canton_lookup():
        candidates = np.flatnonzero((codes == "") & (lons >= w) & (lons <= e)
                                    & (lats >= s) & (lats <= n))
        inside = shapely.intersects_xy(region, lons[candidates], lats[candidates])
        codes[candidates[inside]] = code
    return codes


def _members(ids, codes, selected):
    _, boundaries = _boundaries()
    members = {code: [] for code in boundaries}
    for idx in np.flatnonzero(selected):
        members[codes[idx]].append(ids[idx])
    return members


@dataclass
class AreaSample:
    stations: np.ndarray
    amenities: dict
    access: np.ndarray
    canton_totals: dict | None = None
    route: LineString | None = None


class StationCatalog:
    """One snapshot of charger profiles, memberships and reusable per-area results."""

    def __init__(self, collection):
        ids, lons, lats, profiles, masks = [], [], [], [], []
        for doc in collection.find(STATION_QUERY, {"lat": 1, "lon": 1, "tags": 1}):
            ids.append(str(doc["_id"]))
            lons.append(doc["lon"])
            lats.append(doc["lat"])
            profile = _charger_profile(doc["tags"])
            profiles.append(profile)
            masks.append(sum(FAMILY_BITS[key] for key in families_for_sockets(profile["connectors"])))
        self.ids = ids
        self.lons = np.asarray(lons, dtype=float)
        self.lats = np.asarray(lats, dtype=float)
        self.profiles = profiles
        self.masks = np.asarray(masks, dtype=np.uint8)
        self.cantons = _canton_codes(self.lons, self.lats)
        self.collection = collection
        self.areas = OrderedDict()
        self.lock = Lock()

    def members(self, connector):
        inside = self.cantons != ""
        if connector != "all":
            inside &= (self.masks & FAMILY_BITS[connector]) != 0
        return _members(self.ids, self.cantons, inside)

    def area(self, scope, geometry, canton):
        key = (scope, canton, hashlib.blake2b(geometry.wkb, digest_size=16).digest() if scope == "route" else None)
        with self.lock:
            if key in self.areas:
                pending = self.areas[key]
                self.areas.move_to_end(key)
                owner = False
            else:
                pending = self.areas[key] = Future()
                owner = True
                if len(self.areas) > AREA_CACHE_SIZE:
                    self.areas.popitem(last=False)
        if owner:
            try:
                pending.set_result(self._build_area(scope, geometry, canton))
            except Exception as exc:
                pending.set_exception(exc)
                with self.lock:
                    if self.areas.get(key) is pending:
                        del self.areas[key]
                raise
        return pending.result()

    def _build_area(self, scope, geometry, canton):
        if scope == "canton":
            with self.lock:
                swiss = self.areas.get(("switzerland", None, None))
            if swiss is not None and swiss.done() and swiss.exception() is None:
                national = swiss.result()
                mask = self.cantons[national.stations] == canton
                return AreaSample(national.stations[mask], national.canton_totals[canton], national.access[mask])
        region = geometry
        route = None
        if scope == "route":
            route = shapely.transform(geometry, SWISS_GRID.transform, interleaved=False)
            if not all(math.isfinite(v) for v in route.bounds):
                raise ValueError("Invalid projected coordinates")
            shapely.prepare(route)
            region = shapely.transform(route.buffer(ROUTE_RADIUS_M), WGS84.transform, interleaved=False)
            west, south, east, north = _expanded_bounds(region.bounds)
            candidates = np.flatnonzero((self.lons >= west) & (self.lons <= east)
                                        & (self.lats >= south) & (self.lats <= north))
            indices = candidates[_in_route_corridor(route, self.lons[candidates], self.lats[candidates])]
        elif scope == "canton":
            indices = np.flatnonzero(self.cantons == canton)
        else:
            indices = np.flatnonzero(self.cantons != "")
        return _amenity_observations(self, indices, scope, region, canton, route)


def _in_route_corridor(route, lons, lats):
    return shapely.dwithin(route, shapely.points(*SWISS_GRID.transform(lons, lats)), ROUTE_RADIUS_M)


def _expanded_bounds(bounds):
    west, south, east, north = bounds
    dlat = STATION_RADIUS_M / 110000
    pole = min(90, max(abs(south), abs(north)) + dlat)
    dlon = dlat / max(math.cos(math.radians(pole)), 1e-12)
    w, e = west - dlon, east + dlon
    if w < -180 or e > 180:
        w, e = -180, 180
    return w, south - dlat, e, north + dlat


def _ecef(lons, lats):
    # At zero elevation, the 3-D chord never exceeds the surface geodesic.
    return np.column_stack(EARTH_CARTESIAN.transform(lons, lats, np.zeros_like(lons)))


def _amenity_observations(catalog, indices, scope, region, canton, route):
    station_lons, station_lats = catalog.lons[indices], catalog.lats[indices]
    counts = np.zeros(len(AMENITIES), dtype=int)
    canton_counts = {}
    if scope == "switzerland":
        # The national read covers every canton. Save these six counts per
        # canton so that changing the selected address can reuse this pass.
        canton_counts = {code: np.zeros_like(counts) for code in _boundaries()[1]}
    access = np.zeros((len(station_lons), len(AMENITIES)), dtype=bool)
    tree = cKDTree(_ecef(station_lons, station_lats)) if len(station_lons) else None
    # Include facilities just outside the study area: an in-canton charger may
    # have a toilet across a canton border, or just beyond the route corridor.
    query = {"tags.amenity": {"$in": AMENITIES}, **_bbox_query(_expanded_bounds(region.bounds))}
    projection = {"_id": 0, "tags.amenity": 1, "lat": 1, "lon": 1}
    for batch in batched(catalog.collection.find(query, projection), 4096):
        lons = np.fromiter((d["lon"] for d in batch), dtype=float, count=len(batch))
        lats = np.fromiter((d["lat"] for d in batch), dtype=float, count=len(batch))
        kinds = np.fromiter((AMENITY_INDEXES[d["tags"]["amenity"]] for d in batch), dtype=np.intp, count=len(batch))
        if canton_counts:
            codes = _canton_codes(lons, lats)
            inside = codes != ""
            for code in np.unique(codes[inside]):
                canton_counts[code] += np.bincount(kinds[codes == code], minlength=len(AMENITIES))
        elif route is not None:
            inside = _in_route_corridor(route, lons, lats)
        else:
            inside = shapely.intersects_xy(region, lons, lats)
        if canton:
            # Only exact boundary points need the shared-border tie-break.
            boundary = np.flatnonzero(inside & ~shapely.contains_xy(region, lons, lats))
            for idx in boundary:
                inside[idx] = _canton_at(lons[idx], lats[idx]) == canton
        counts += np.bincount(kinds[inside], minlength=len(AMENITIES))
        if tree is None:
            continue
        neighbours = tree.query_ball_point(_ecef(lons, lats), STATION_RADIUS_M + 1e-6)
        sizes = np.fromiter(map(len, neighbours), dtype=np.intp, count=len(batch))
        if not sizes.any():
            continue
        sites = np.fromiter(chain.from_iterable(neighbours), dtype=np.intp, count=int(sizes.sum()))
        facilities = np.repeat(np.arange(len(batch)), sizes)
        distances = GEOD.inv(station_lons[sites], station_lats[sites], lons[facilities], lats[facilities])[2]
        within = distances <= STATION_RADIUS_M
        access[sites[within], kinds[facilities[within]]] = True
    totals = {code: dict(zip(AMENITIES, values.tolist())) for code, values in canton_counts.items()}
    return AreaSample(indices, dict(zip(AMENITIES, counts.tolist())), access, totals or None, route)


def _covered_intervals(starts, segments, lengths, offsets, chargers, tree):
    """Return covered chainage intervals for one batch of positive-length segments."""
    # Any charger within radius of a segment must be within radius + half its
    # length of the midpoint. Only these candidates need a circle intersection.
    neighbours = tree.query_ball_point(starts + segments / 2, ROUTE_RADIUS_M + lengths / 2)
    sizes = np.fromiter(map(len, neighbours), dtype=np.intp, count=len(starts))
    pairs = np.repeat(np.arange(len(starts)), sizes)
    if not len(pairs):
        return np.empty(0), np.empty(0)
    sites = np.fromiter(chain.from_iterable(neighbours), dtype=np.intp, count=len(pairs))
    relative = chargers[sites] - starts[pairs]
    direction = (segments / lengths[:, None])[pairs]
    along = (relative * direction).sum(axis=1)
    lateral = relative[:, 0] * direction[:, 1] - relative[:, 1] * direction[:, 0]
    half_width = np.sqrt(np.maximum(ROUTE_RADIUS_M ** 2 - lateral ** 2, 0))
    low = np.maximum(0, along - half_width)
    high = np.minimum(lengths[pairs], along + half_width)
    inside = high > low
    low = low[inside] + offsets[pairs[inside]]
    high = high[inside] + offsets[pairs[inside]]
    order = np.argsort(low)
    return low[order], high[order]


def _route_access(route, lons, lats):
    """Union charger coverage in travelled order, including overlapping road traversals."""
    coordinates = np.asarray(route.coords)
    segments = np.diff(coordinates, axis=0)
    distances = np.hypot(segments[:, 0], segments[:, 1])
    moving = distances > 0
    starts, segments, lengths = coordinates[:-1][moving], segments[moving], distances[moving]
    chainage = np.concatenate(([0.0], np.cumsum(lengths)))
    length = float(chainage[-1])
    covered = last_end = longest_gap = 0.0
    if length and len(lons):
        chargers = np.column_stack(SWISS_GRID.transform(lons, lats))
        tree = cKDTree(chargers)
        # Bound temporary memory even when a detailed route passes dense urban areas.
        for start in range(0, len(starts), 256):
            batch = slice(start, start + 256)
            low, high = _covered_intervals(starts[batch], segments[batch], lengths[batch],
                                          chainage[:-1][batch], chargers, tree)
            if not len(low):
                continue
            previous = np.maximum.accumulate(np.concatenate(([last_end], high[:-1])))
            longest_gap = max(longest_gap, float((low - previous).max()))
            covered += float(np.maximum(0, high - np.maximum(low, previous)).sum())
            last_end = max(float(previous[-1]), float(high[-1]))
    return {"length_m": length, "covered_m": min(length, covered),
            "longest_uncovered_m": max(longest_gap, length - last_end), "radius_m": ROUTE_RADIUS_M}


def _summarize(catalog, scope, region, canton, origin, connector):
    sample = catalog.area(scope, region, canton)
    indices, access = sample.stations, sample.access
    if connector != "all":
        selection = (catalog.masks[indices] & FAMILY_BITS[connector]) != 0
        indices, access = indices[selection], access[selection]
    connectors = Counter()
    capacities, powers = [], []
    for idx in indices:
        profile = catalog.profiles[idx]
        connectors.update(profile["connectors"].keys())
        if profile["capacity"] is not None:
            capacities.append(profile["capacity"])
        if profile["max_power_kw"] is not None:
            powers.append(profile["max_power_kw"])
    quartiles = np.percentile(powers, [25, 50, 75]).tolist() if powers else [None] * 3
    result = {
        "scope": scope, "canton": canton, "radius_m": ROUTE_RADIUS_M if scope == "route" else None,
        "stations": len(indices), "capacity": sum(capacities) if capacities else None,
        "capacity_known": len(capacities), "max_power_kw": max(powers, default=None),
        "power_known": len(powers), "connectors": connectors, "amenities": sample.amenities,
        "connector_families": {
            family: int(np.count_nonzero(catalog.masks[indices] & bit))
            for family, bit in FAMILY_BITS.items()
        },
        "amenity_access": {"radius_m": STATION_RADIUS_M, "stations_with": dict(zip(AMENITIES, access.sum(axis=0).tolist()))},
        "power_distribution": {"thresholds_kw": POWER_BANDS_KW, "counts": np.bincount(
            np.digitize(powers, POWER_BANDS_KW), minlength=len(POWER_BANDS_KW) + 1).tolist(),
            "q1_kw": quartiles[0], "median_kw": quartiles[1], "q3_kw": quartiles[2]},
    }
    if origin:
        lons, lats = catalog.lons[indices], catalog.lats[indices]
        distance = GEOD.inv(np.full(len(indices), origin["lon"]), np.full(len(indices), origin["lat"]), lons, lats)[2]
        result["distance_bands"] = np.bincount(np.digitize(distance, DISTANCE_BANDS_M),
                                               minlength=len(DISTANCE_BANDS_M) + 1).tolist()
    if sample.route is not None:
        result["route_access"] = _route_access(sample.route, catalog.lons[indices], catalog.lats[indices])
    return result


@statistics_api.record_once
def _init_cache(state):
    state.app.extensions["swiss_statistics"] = {
        "lock": Lock(), "expires": 0, "catalog": None,
        "overview_lock": Lock(), "overview_expires": 0, "overview_members": None,
    }


def _catalog():
    cache = current_app.extensions["swiss_statistics"]
    with cache["lock"]:
        if cache["catalog"] is None or monotonic() >= cache["expires"]:
            cache["catalog"] = StationCatalog(get_collection())
            cache["expires"] = monotonic() + 300
        return cache["catalog"]


def _overview_members():
    cache = current_app.extensions["swiss_statistics"]
    with cache["overview_lock"]:
        if cache["catalog"] is not None and monotonic() < cache["expires"]:
            return cache["catalog"].members("all")
        if cache["overview_members"] is None or monotonic() >= cache["overview_expires"]:
            # First paint needs only IDs and coordinates in the Swiss bounds.
            # Loading detailed tags and parsing socket metadata is deferred
            # until a filter or statistical view actually requires them.
            country, _ = _boundaries()
            cursor = get_collection().find({**STATION_QUERY, **_bbox_query(country.bounds)}, {"lat": 1, "lon": 1})
            ids, lons, lats = [], [], []
            for doc in cursor:
                ids.append(str(doc["_id"]))
                lons.append(doc["lon"])
                lats.append(doc["lat"])
            codes = _canton_codes(np.asarray(lons), np.asarray(lats))
            cache["overview_members"] = _members(ids, codes, codes != "")
            cache["overview_expires"] = monotonic() + 300
        return cache["overview_members"]


def _connector(value):
    if value != "all" and value not in CONNECTOR_FAMILIES:
        raise ValueError("Unknown connector family")
    return value


@statistics_api.get("/api/statistics/cantons")
def stations_by_canton():
    try:
        connector = _connector(request.args.get("connector", "all"))
    except ValueError:
        return jsonify(code="invalid_request", error="Ungültiger Steckertyp."), 400
    members = _overview_members() if connector == "all" else _catalog().members(connector)
    return jsonify(cantons={code: len(ids) for code, ids in members.items()}, members=members)


@statistics_api.errorhandler(PyMongoError)
def _statistics_unavailable(error):
    current_app.logger.exception("Unable to read statistics")
    return jsonify(code="statistics_unavailable", error="Die Statistik ist zurzeit nicht verfügbar."), 503


@statistics_api.post("/api/statistics")
def statistics():
    payload = request.get_json(silent=True)
    try:
        scope, region, canton, origin = _scope(payload)
        connector = _connector(payload.get("connector", "all"))
        return jsonify(_summarize(_catalog(), scope, region, canton, origin, connector))
    except ValueError:
        return jsonify(code="invalid_request", error="Ungültige Auswahl für die Statistik."), 400


def _nearby(collection, station):
    lat, lon = station["lat"], station["lon"]
    bounds = _bbox_query(_expanded_bounds((lon, lat, lon, lat)))
    counts = dict.fromkeys(AMENITIES, 0)
    nearest = {}
    for doc in collection.find({"tags.amenity": {"$in": AMENITIES}, **bounds}):
        kind = doc["tags"]["amenity"]
        distance = _distance(station, doc)
        if distance <= STATION_RADIUS_M:
            counts[kind] += 1
            if kind not in nearest or distance < nearest[kind][0]:
                nearest[kind] = (distance, doc)
    nearby = [{**_public_doc(doc), "distance_m": round(distance)}
              for distance, doc in sorted(nearest.values(), key=lambda item: item[0])]
    return counts, nearby


@statistics_api.get("/api/stations/<station_id>")
def station_detail(station_id):
    try:
        collection = get_collection()
        station = collection.find_one({"_id": station_id, **STATION_QUERY})
        if station is None:
            return jsonify(code="station_not_found", error="Diese Ladestation wurde nicht gefunden."), 404
        amenities, nearby = _nearby(collection, station)
        return jsonify(station=_public_doc(station), **_charger_profile(station["tags"]),
                       amenities=amenities, nearby=nearby, radius_m=STATION_RADIUS_M)
    except PyMongoError:
        current_app.logger.exception("Unable to read charging station details")
        return jsonify(code="station_unavailable", error="Die Ladestation ist zurzeit nicht verfügbar."), 503

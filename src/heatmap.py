"""Viewport-sized GeoJSON overlays on the offline street network."""

from collections import OrderedDict
from functools import lru_cache
import json
import math
from pathlib import Path
from threading import Lock

from flask import Blueprint, Response, current_app, request
import numpy as np

from .connectors import CONNECTOR_FAMILIES
from .download_osm import validate_bbox
from .routing import RoutingError


heatmap_api = Blueprint("heatmap", __name__)
DISTANCE_THRESHOLDS_KM = [1, 3, 5, 7]
# Larger viewports use the next coarser road class and fixed-cell geometry.
MAX_FEATURES = 3000
MAX_STREET_SECTIONS = 12_000
MAX_STREET_VERTICES = 45_000
MAX_LEVEL_BYTES = 1_500_000


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _inputs(body):
    if not isinstance(body, dict) or body.get("mode") not in ("charger_distance", "origin_energy"):
        raise ValueError
    bbox = body.get("bbox")
    if not isinstance(bbox, list) or not all(_number(n) for n in bbox):
        raise ValueError
    south, west, north, east = validate_bbox(bbox)
    zoom = body.get("zoom")
    if zoom is not None and (not _number(zoom) or not 0 <= zoom <= 24):
        raise ValueError
    connector = body.get("connector", "all")
    if connector not in ("all", *CONNECTOR_FAMILIES):
        raise ValueError
    origin = None
    if body["mode"] == "origin_energy":
        p = body.get("origin")
        if p is None:
            raise RoutingError("Für die Energieanalyse zuerst einen Startort wählen.", "origin_required", 422)
        if not isinstance(p, dict) or not all(_number(p.get(k)) for k in ("lat", "lon")):
            raise ValueError
        origin = p["lat"], p["lon"]
        if not (-90 <= origin[0] <= 90 and -180 <= origin[1] <= 180):
            raise ValueError
    consumption = body.get("consumption", 18)
    if not _number(consumption) or not 1 <= consumption <= 100:
        raise ValueError
    return body["mode"], (south, west, north, east), origin, consumption, zoom, connector


def _energy_thresholds(values):
    """Divide visible streets into up to five quantile bands, keeping ties together."""
    finite = [value for value in values if value is not None and math.isfinite(value)]
    levels, counts = np.unique(finite, return_counts=True)
    band_count = min(5, len(levels))
    if band_count < 2:
        return []

    # Each possible cut separates two genuinely different values. Pick the
    # nearest cumulative count for each desired quantile, then merge repeats.
    ranks = np.cumsum(counts)[:-1]
    cuts = {int(np.argmin(np.abs(ranks - len(finite) * i / band_count)))
            for i in range(1, band_count)}
    thresholds = []
    for cut in sorted(cuts):
        low, high = float(levels[cut]), float(levels[cut + 1])
        middle = (low + high) / 2
        # Round only as far as the < threshold rule preserves band membership.
        threshold = high
        for precision in range(5):
            rounded = round(middle, precision)
            if low < rounded <= high:
                threshold = rounded
                break
        thresholds.append(threshold)
    return thresholds


def _detail(bbox, zoom):
    south, west, north, east = bbox
    # Scope limits avoid a crafted/stale zoom querying all full-resolution edges.
    # A caller without Leaflet zoom can still request an appropriately scaled view.
    zoom = 24 if zoom is None else zoom
    if zoom >= 15 and north - south <= .25 and east - west <= .4:
        return "street"
    if zoom >= 14 and north - south <= .25 and east - west <= .4:
        return "neighbourhood"
    if zoom >= 11 and north - south <= .9 and east - west <= 1.6:
        return "district"
    if zoom >= 8.5 and north - south <= 2.8 and east - west <= 4.6:
        return "regional"
    return "national"


def _numbers(values):
    rounded = np.round(values.astype(np.float64), 4).astype(object)
    rounded[~np.isfinite(values)] = None
    return rounded.tolist()


class _Overlay:
    def __init__(self, directory):
        from .street_chargers import FAMILY_INDEX
        from .street_display import DISPLAY_INDEX, LEVELS, RoadLevel
        from .street_graph import StreetGraph

        self.graph = StreetGraph(directory)
        self.chargers = {}
        self.levels = {}
        try:
            self.chargers["all"] = np.load(directory / "chargers.npy", mmap_mode="r")
            for family in CONNECTOR_FAMILIES:
                self.chargers[family] = np.load(directory / FAMILY_INDEX / f"{family}.npy", mmap_mode="r")
            for name in LEVELS:
                self.levels[name] = RoadLevel(directory / DISPLAY_INDEX / name)
        except Exception:
            self.close()
            raise
        self.lock = Lock()
        self.origins = OrderedDict()

    def close(self):
        for level in self.levels.values():
            level.close()
        for mapped in self.chargers.values():
            mapped._mmap.close()
        self.graph.close()

    def energy(self, origin, ids, consumption):
        from .street_graph import distances_from_seeds

        # Keep two recent national fields, bounded to ~50 MiB on the Swiss graph.
        # They are independent of viewport, detail level and vehicle consumption.
        with self.lock:
            if origin not in self.origins:
                snap = self.graph.snap(*origin)
                if snap is None:
                    raise RoutingError("Im Umkreis von 250 m liegt keine befahrbare Strasse.", "no_segment", 422)
                seeds = {}
                for node, offset in self.graph.seeds(snap, reverse=False):
                    seeds[node] = min(seeds.get(node, np.inf), offset)
                distances = distances_from_seeds(self.graph.network, seeds).astype(np.float32)
                self.origins[origin] = snap, distances
                if len(self.origins) > 2:
                    self.origins.popitem(last=False)
            self.origins.move_to_end(origin)
            snap, distances = self.origins[origin]
        values = self.graph.midpoints(distances, ids, reverse=False)
        same = ids == snap[0]
        if np.any(same):
            values[same] = np.minimum(values[same], self.graph.direct(snap, reverse=False))
        return values * consumption / 100_000

    def values(self, mode, ids, origin, consumption, connector):
        if mode == "charger_distance":
            return self.chargers[connector][ids] / 1000
        return self.energy(origin, ids, consumption)

    def render(self, mode, bbox, origin, consumption, zoom, connector):
        from .street_display import street_features

        detail = _detail(bbox, zoom)
        if detail == "street":
            ids = self.graph.visible(bbox)
            vertices = (self.graph.end[ids] - self.graph.start[ids] + 1).sum()
            if len(ids) <= MAX_STREET_SECTIONS and vertices <= MAX_STREET_VERTICES:
                values = _numbers(self.values(mode, ids, origin, consumption, connector))
                return detail, values, street_features(self.graph, ids, values, round_coords=zoom is not None and zoom <= 16)
            detail = "neighbourhood"

        levels = ("neighbourhood", "district", "regional", "national")
        for detail in levels[levels.index(detail):]:
            level = self.levels[detail]
            rows = level.visible(bbox)
            size = (level.bytes[rows + 1] - level.bytes[rows]).sum()
            if detail == "national" or (len(rows) <= MAX_FEATURES and size <= MAX_LEVEL_BYTES):
                break
        if not len(rows):
            return detail, [], ()
        ids, offsets = level.member_ids(rows)
        lengths = self.graph.length[ids].astype(np.float64)
        field = self.values(mode, ids, origin, consumption, connector)
        valid = np.isfinite(field)
        reachable = np.add.reduceat(np.where(valid, lengths, 0), offsets)
        total = np.add.reduceat(lengths, offsets)
        cost = np.add.reduceat(np.where(valid, field, 0) * lengths, offsets)
        means = np.divide(cost, reachable, out=np.full(len(rows), np.nan), where=reachable > 0)
        coverage = np.divide(reachable, total, out=np.zeros(len(rows)), where=total > 0)
        values = _numbers(means)
        return detail, values, level.feature_bytes(rows, values, coverage)


@lru_cache(maxsize=1)
def _load(directory):
    return _Overlay(directory)


@heatmap_api.post("/api/heatmap")
def heatmap():
    try:
        mode, bbox, origin, consumption, zoom, connector = _inputs(request.get_json(silent=True))
    except (ValueError, OverflowError):
        raise RoutingError("Ungültige Eingabe für die Strassenanalyse.", "invalid_request", 400) from None
    try:
        from .street_graph import INDEX_NAME

        manifest = Path(current_app.config["ROUTING_MANIFEST"])
        dataset = json.loads(manifest.read_text(encoding="utf-8"))
        directory = manifest.parent / dataset["build_dir"] / INDEX_NAME
        detail, values, features = _load(directory).render(mode, bbox, origin, consumption, zoom, connector)
        encoded = b",".join(features)
    except (OSError, KeyError, TypeError, ValueError, ImportError) as error:
        current_app.logger.warning("Strassenanalyse nicht verfügbar: %s", error)
        raise RoutingError("Die Strassenanalyse ist nicht verfügbar.", "heatmap_unavailable", 503) from error
    metadata = {
        "type": "FeatureCollection", "mode": mode, "consumption": consumption,
        "unit": "km" if mode == "charger_distance" else "kWh", "detail": detail,
        "aggregation": "midpoint" if detail == "street" else "length_weighted_mean",
        "thresholds": DISTANCE_THRESHOLDS_KM if mode == "charger_distance" else _energy_thresholds(values),
    }
    if mode == "charger_distance":
        metadata["connector"] = connector
    header = json.dumps(metadata, separators=(",", ":")).encode("ascii")
    return Response(header[:-1] + b',"features":[' + encoded + b']}', mimetype="application/geo+json")

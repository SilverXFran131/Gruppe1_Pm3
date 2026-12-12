"""Pre-generalized road geometry from national to neighbourhood heatmaps.

Each feature contains the real road geometry assigned to a fixed geographic
cell. Member edge IDs retain the connection to full-resolution directed costs.
"""

from array import array
from contextlib import ExitStack, closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import osmium
import shapely


DISPLAY_INDEX = "road-display-v1"
# Maximum included highway rank, cell width/height and simplification tolerance in degrees.
LEVELS = {
    "national": (0, .15, .10, .0025),
    "regional": (1, .045, .030, .00065),
    "district": (3, .010, .0068, .00012),
    # All drivable roads, including residential streets, grouped in ~220 m cells.
    "neighbourhood": (None, .003, .002, .000045),
}
ROAD_RANKS = {
    "motorway": 0, "trunk": 0, "primary": 1, "secondary": 2, "tertiary": 3,
    "motorway_link": 3, "trunk_link": 3, "primary_link": 3, "secondary_link": 3, "tertiary_link": 3,
}


def road_rank(highway):
    return ROAD_RANKS.get(highway, 4)


def _read_classes(source, graph):
    from .street_graph import _direction

    # A v1 graph retains its complete geometry in OSM way order. Reading only
    # way tags and ref counts recovers its missing road classes, with no node
    # location index, shortest paths, or OSRM rebuild.
    starts, ranks, offset = array("I"), array("B"), 0
    reader = osmium.FileProcessor(str(source), osmium.osm.WAY).with_filter(osmium.filter.KeyFilter("highway"))
    for way in reader:
        if len(way.nodes) >= 2 and _direction(way.tags):
            starts.append(offset)
            ranks.append(road_rank(way.tags.get("highway")))
            offset += len(way.nodes)
    if offset != len(graph.xy):
        raise ValueError("OSM-Strassen und gespeicherter Analysegraph stimmen nicht überein.")
    return np.asarray(starts), np.asarray(ranks)


def _cell_geometries(graph, ids, offsets, tolerance):
    from .street_graph import SCALE

    # The edge IDs for each cell remain in OSM way order. Join consecutive
    # fragments of the same way before decoding vertices from the packed array.
    start, end = graph.start[ids], graph.end[ids]
    splits = np.r_[True, end[:-1] != start[1:]]
    splits[offsets[:-1]] = True
    run = np.flatnonzero(splits)
    per_cell = np.searchsorted(run, offsets)
    first = start[run]
    last = end[np.r_[run[1:] - 1, len(ids) - 1]]
    lengths = last - first + 1
    point_offsets = np.r_[0, np.cumsum(lengths)]
    indices = np.arange(point_offsets[-1]) + np.repeat(first - point_offsets[:-1], lengths)
    coords = np.round(graph.xy[indices] / SCALE, 5)
    geometries = shapely.from_ragged_array(shapely.GeometryType.MULTILINESTRING, coords,
                                          (point_offsets, per_cell))
    generalized = shapely.simplify(shapely.line_merge(geometries), tolerance, preserve_topology=False)
    # Very short links can collapse under rounding. Keep a line geometry for
    # those cells, as line_merge otherwise yields an empty GeometryCollection.
    return np.where(shapely.is_empty(generalized), geometries, generalized)


def _write_level(directory, graph, ranks, settings):
    from .street_graph import SCALE

    rank, width, height, tolerance = settings
    ids = (np.arange(len(graph.u), dtype=np.int32) if rank is None
           else np.flatnonzero(ranks <= rank).astype(np.int32))
    bounds = graph.bounds[ids]
    x = (bounds[:, 0].astype(float) + bounds[:, 1]) / (2 * SCALE * width)
    y = (bounds[:, 2].astype(float) + bounds[:, 3]) / (2 * SCALE * height)
    keys = np.floor(y).astype(np.int64) * 1_000_000 + np.floor(x).astype(np.int64)
    order = np.argsort(keys, kind="stable")
    keys, ids = keys[order], ids[order]
    if len(ids):
        offsets = np.r_[0, np.flatnonzero(keys[1:] != keys[:-1]) + 1, len(ids)].astype(np.int32)
        areas = bounds[order]
        extents = np.column_stack([
            op.reduceat(areas[:, col], offsets[:-1]) for col, op in
            enumerate((np.minimum, np.maximum, np.minimum, np.maximum))
        ])
    else:
        offsets = np.array([0], dtype=np.int32)
        extents = np.empty((0, 4), dtype=np.int32)
    directory.mkdir()
    np.save(directory / "members.npy", ids)
    np.save(directory / "offsets.npy", offsets)
    np.save(directory / "bounds.npy", extents)
    # Pre-encode once. Viewport requests can copy each selected geometry as
    # bytes without instantiating a Shapely or Python object per point.
    byte_offsets = [0]
    with (directory / "geometry.bin").open("wb") as output:
        left = 0
        while left < len(offsets) - 1:
            right = max(left + 1, np.searchsorted(offsets, int(offsets[left]) + 25_000, side="right") - 1)
            edges = ids[offsets[left]:offsets[right]]
            geometries = _cell_geometries(graph, edges, offsets[left:right + 1] - offsets[left], tolerance)
            for raw in shapely.to_geojson(geometries):
                encoded = raw.encode("ascii")
                output.write(encoded)
                byte_offsets.append(byte_offsets[-1] + len(encoded))
            left = right
    np.save(directory / "bytes.npy", np.array(byte_offsets, dtype=np.int64))


def valid_display(directory, *, levels=LEVELS):
    try:
        for name in levels:
            level = directory / name
            with ExitStack() as resources:
                arrays = []
                for key in ("offsets", "bytes", "bounds", "members"):
                    mapped = np.load(level / f"{key}.npy", mmap_mode="r")
                    resources.enter_context(closing(mapped._mmap))
                    arrays.append(mapped)
                offsets, positions, bounds, members = arrays
                if not (len(offsets) == len(positions) == len(bounds) + 1 and bounds.shape[1:] == (4,)
                        and offsets[-1] == len(members) and positions[-1] == (level / "geometry.bin").stat().st_size):
                    return False
        return True
    except (OSError, ValueError, IndexError, EOFError):
        return False


def prepare_display(directory, graph, source, *, ways=None):
    from .street_graph import publish_directory

    target = directory / DISPLAY_INDEX
    missing = [name for name in LEVELS if not valid_display(target, levels=(name,))]
    if not missing:
        return
    print("[OSMnx] Strassenebenen für die Landes- und Regionalansicht werden vorbereitet …", flush=True)
    ranks = None
    if any(LEVELS[name][0] is not None for name in missing):
        starts, way_ranks = ways if ways is not None else _read_classes(source, graph)
        ranks = way_ranks[np.searchsorted(starts, graph.start, side="right") - 1]
    target.mkdir(exist_ok=True)
    for name in missing:
        with TemporaryDirectory(prefix="display-", dir=directory) as work:
            staging = Path(work) / "index"
            _write_level(staging, graph, ranks, LEVELS[name])
            publish_directory(staging, target / name)


def street_features(graph, ids, values, *, round_coords=False):
    """Vectorize coordinate gathering and GeoJSON encoding at street scale."""
    from .street_graph import SCALE

    if not len(ids):
        return
    starts = graph.start[ids]
    counts = graph.end[ids] - starts + 1
    offsets = np.r_[0, np.cumsum(counts)]
    indices = np.arange(offsets[-1]) + np.repeat(starts - offsets[:-1], counts)
    coords = graph.xy[indices] / SCALE
    if round_coords:
        coords = np.round(coords, 5)  # About a metre, below pixel size at these zooms.
    lines = shapely.from_ragged_array(shapely.GeometryType.LINESTRING, coords, (offsets,))
    for geometry, value in zip(shapely.to_geojson(lines), values):
        number = str(value).encode("ascii") if value is not None else b"null"
        yield b'{"type":"Feature","geometry":' + geometry.encode("ascii") + b',"properties":{"value":' + number + b'}}'


class RoadLevel:
    def __init__(self, directory):
        try:
            for key in ("members", "offsets", "bounds", "bytes"):
                setattr(self, key, np.load(directory / f"{key}.npy", mmap_mode="r"))
            self.geometry = (np.memmap(directory / "geometry.bin", mode="r", dtype="u1")
                             if self.bytes[-1] else b"")
        except Exception:
            self.close()
            raise

    def close(self):
        for key in ("members", "offsets", "bounds", "bytes", "geometry"):
            mapped = getattr(self, key, None)
            if isinstance(mapped, np.memmap):
                mapped._mmap.close()

    def visible(self, bbox):
        from .street_graph import SCALE

        south, west, north, east = np.asarray(bbox) * SCALE
        xmin, xmax, ymin, ymax = self.bounds.T
        return np.flatnonzero((xmax >= west) & (xmin <= east) & (ymax >= south) & (ymin <= north))

    def member_ids(self, rows):
        starts = self.offsets[rows]
        counts = self.offsets[rows + 1] - starts
        offsets = np.r_[0, np.cumsum(counts)]
        indices = np.arange(offsets[-1]) + np.repeat(starts - offsets[:-1], counts)
        return self.members[indices], offsets[:-1]

    def feature_bytes(self, rows, values, coverage):
        for row, value, fraction in zip(rows, values, coverage):
            geometry = self.geometry[self.bytes[row]:self.bytes[row + 1]].tobytes()
            properties = json.dumps({"value": value, "reachable_fraction": round(float(fraction), 4)},
                                    separators=(",", ":")).encode("ascii")
            yield b'{"type":"Feature","geometry":' + geometry + b',"properties":' + properties + b'}'

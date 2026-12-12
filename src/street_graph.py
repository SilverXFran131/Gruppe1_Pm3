"""Build a compact, offline street graph from the same road extract as OSRM."""

from array import array
from contextlib import closing
from pathlib import Path
import tempfile
import subprocess
import sys

import numpy as np
import osmium
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra


# Published routing directories are immutable. Bump this when the index changes.
INDEX_NAME = "street-analysis-v1"
EDGE_ARRAYS = ("start", "end", "length", "u", "v", "direction", "order", "cells")
GRAPH_ARRAYS = (*EDGE_ARRAYS, "xy", "bounds", "long", "data", "indices", "indptr")
GRID = 0.025
SNAP_METRES = 250
SCALE = 10_000_000
FORWARD, BACKWARD = 1, 2
HIGHWAYS = {
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified",
    "residential", "living_street", "service", "motorway_link", "trunk_link",
    "primary_link", "secondary_link", "tertiary_link", "road",
}
ACCESS = {"yes", "permissive", "designated", "official", "destination", "customers"}


def _direction(tags):
    highway = tags.get("highway")
    if highway not in HIGHWAYS or tags.get("area") == "yes" or tags.get("hov") == "designated":
        return 0
    access = next((tags.get(k) for k in ("motorcar", "motor_vehicle", "vehicle", "access")
                   if tags.get(k)), None)
    if access and access not in ACCESS:
        return 0
    oneway = tags.get("oneway:motor_vehicle", tags.get("oneway"))
    if oneway in ("-1", "reverse"):
        return BACKWARD
    if oneway in ("yes", "1", "true") or (not oneway and (
        tags.get("junction") in ("roundabout", "circular") or highway == "motorway"
    )):
        return FORWARD
    return FORWARD | BACKWARD


def _read_ways(source, directory):
    from .street_display import road_rank

    refs, xy, starts, directions, ranks = array("q"), array("i"), array("I"), array("B"), array("B")
    location_index = directory / "locations.tmp"
    processor = osmium.FileProcessor(str(source)).with_locations(f"sparse_file_array,{location_index}")
    processor.with_filter(osmium.filter.EntityFilter(osmium.osm.WAY))
    processor.with_filter(osmium.filter.KeyFilter("highway"))
    try:
        with closing(iter(processor)) as reader:
            for way in reader:
                direction = _direction(way.tags)
                if not direction or len(way.nodes) < 2:
                    continue
                start = len(refs)
                for node in way.nodes:
                    if not node.location.valid():
                        raise ValueError(f"Strassenknoten {node.ref} fehlt im vorbereiteten OSM-Auszug.")
                    refs.append(node.ref)
                    xy.extend((node.location.x, node.location.y))
                starts.append(start)
                directions.append(direction)
                ranks.append(road_rank(way.tags.get("highway")))
                if len(starts) % 500_000 == 0:
                    print(f"[OSMnx] {len(starts):,} befahrbare OSM-Wege eingelesen.", flush=True)
    finally:
        processor.with_locations(None)
    return (np.frombuffer(refs, dtype=np.int64), np.frombuffer(xy, dtype=np.int32).reshape(-1, 2),
            np.frombuffer(starts, dtype=np.uint32), np.frombuffer(directions, dtype=np.uint8),
            np.frombuffer(ranks, dtype=np.uint8))


def _cumulative_lengths(xy, starts):
    """Apply OSMnx's geodesic edge metric to each unsimplified segment, in batches."""
    from osmnx.distance import great_circle

    cumulative = np.zeros(len(xy), dtype=np.float64)
    batch = 250_000
    for left in range(0, len(xy) - 1, batch):
        right = min(len(xy) - 1, left + batch)
        lon1, lat1 = xy[left:right].T / SCALE
        lon2, lat2 = xy[left + 1:right + 1].T / SCALE
        cumulative[left + 1:right + 1] = great_circle(lat1, lon1, lat2, lon2)
    cumulative[starts] = 0
    np.cumsum(cumulative, out=cumulative)
    return cumulative


def _write_network(source, directory):
    refs, xy, ways, way_directions, way_ranks = _read_ways(source, directory)
    np.save(directory / "xy.npy", xy)
    if not len(refs):
        raise ValueError("Der OSM-Auszug enthält keine befahrbaren Strassen.")
    # Keep every junction and every way endpoint. Also cut long shapes every
    # ~200 m so that one colour corresponds to a local part of the street.
    print("[OSMnx] Kreuzungen, Abschnittslängen und räumlicher Index werden berechnet …", flush=True)
    unique_refs, inverse, counts = np.unique(refs, return_inverse=True, return_counts=True)
    cuts = counts[inverse] > 1
    del unique_refs, inverse, counts
    last = np.r_[ways[1:], len(refs)].astype(np.int64) - 1
    cumulative = _cumulative_lengths(xy, ways)
    cuts[1:] |= (cumulative[1:] // 200) != (cumulative[:-1] // 200)
    cuts[ways] = cuts[last] = True
    cut = np.flatnonzero(cuts).astype(np.int32)
    del cuts
    keep = ~np.isin(cut[:-1], last)
    starts, ends = cut[:-1][keep], cut[1:][keep]
    lengths = (cumulative[ends] - cumulative[starts]).astype(np.float32)
    directions = way_directions[np.searchsorted(ways, starts, side="right") - 1]
    endpoints, endpoints_idx = np.unique(refs[cut], return_inverse=True)
    u = endpoints_idx[:-1][keep].astype(np.int32)
    v = endpoints_idx[1:][keep].astype(np.int32)
    del refs, cut, cumulative, endpoints_idx
    for name, values in (("start", starts), ("end", ends), ("length", lengths),
                         ("u", u), ("v", v), ("direction", directions)):
        np.save(directory / f"{name}.npy", values)

    _write_spatial_index(directory, xy, starts, ends)
    del xy, starts, ends, keep, last, way_directions
    forward, backward = directions & FORWARD != 0, directions & BACKWARD != 0
    a, b = np.r_[u[forward], v[backward]], np.r_[v[forward], u[backward]]
    weights = np.r_[lengths[forward], lengths[backward]]
    # CSR sums duplicate entries by default; parallel roads need the shortest.
    ordered = np.lexsort((weights, b, a))
    a, b, weights = a[ordered], b[ordered], weights[ordered]
    unique = np.r_[True, (a[1:] != a[:-1]) | (b[1:] != b[:-1])]
    network = csr_matrix((weights[unique], (a[unique], b[unique])),
                         shape=(len(endpoints), len(endpoints)))
    for name in ("data", "indices", "indptr"):
        np.save(directory / f"{name}.npy", getattr(network, name))
    return ways, way_ranks


def _write_spatial_index(directory, xy, starts, ends):
    # Adjacent links can share a geometry vertex. reduceat excludes the right
    # endpoint, so include it explicitly and exclude intervening way breaks.
    bounds = []
    for coord in xy.T:
        low = np.minimum(np.minimum.reduceat(coord, starts), coord[ends])
        high = np.maximum(np.maximum.reduceat(coord, starts), coord[ends])
        bounds.extend((low, high))
    bbox = np.column_stack(bounds)
    np.save(directory / "bounds.npy", bbox)
    xcell = np.floor((bounds[0].astype(float) + bounds[1]) / (2 * SCALE * GRID)).astype(np.int32)
    ycell = np.floor((bounds[2].astype(float) + bounds[3]) / (2 * SCALE * GRID)).astype(np.int32)
    cells = _cell_key(xcell, ycell)
    order = np.argsort(cells).astype(np.int32)
    np.save(directory / "order.npy", order)
    np.save(directory / "cells.npy", cells[order])
    # A candidate query expands one grid cell around centres. Longer links
    # remain discoverable even when only their tips enter the search window.
    long_edges = ((bounds[1] - bounds[0]) > SCALE * GRID) | ((bounds[3] - bounds[2]) > SCALE * GRID)
    np.save(directory / "long.npy", np.flatnonzero(long_edges).astype(np.int32))


def _cell_key(x, y):
    # 20,000 > number of GRID-wide columns on Earth.
    return y * 20_000 + x


class StreetGraph:
    def __init__(self, directory):
        directory = Path(directory)
        try:
            for name in GRAPH_ARRAYS:
                setattr(self, name, np.load(directory / f"{name}.npy", mmap_mode="r"))
            n = len(self.indptr) - 1
            self.network = csr_matrix((self.data, self.indices, self.indptr), shape=(n, n), copy=False)
        except Exception:
            self.close()
            raise

    def close(self):
        """Release mapped files before publishing or cleaning a preparation directory."""
        self.network = None
        for name in GRAPH_ARRAYS:
            mapped = getattr(self, name, None)
            if mapped is not None:
                mapped._mmap.close()

    def visible(self, bbox):
        south, west, north, east = bbox
        margin = GRID / 2  # Normal links extend at most half a cell from their stored centre.
        left, bottom, right, top = np.floor(
            np.array([west - margin, south - margin, east + margin, north + margin]) / GRID
        ).astype(int)
        parts = [self.long]
        for row in range(bottom, top + 1):
            # Matching dtypes lets searchsorted bisect the memory-mapped array
            # directly, without recasting millions of cell keys for each row.
            keys = np.array([_cell_key(left, row), _cell_key(right + 1, row)], dtype=self.cells.dtype)
            begin, end = self.cells.searchsorted(keys)
            parts.append(self.order[begin:end])
        ids = np.concatenate(parts)
        xmin, xmax, ymin, ymax = self.bounds[ids].T
        in_view = ((xmax >= west * SCALE) & (xmin <= east * SCALE)
                   & (ymax >= south * SCALE) & (ymin <= north * SCALE))
        return np.unique(ids[in_view])

    def coordinates(self, edge):
        return self.xy[self.start[edge]:self.end[edge] + 1] / SCALE

    def snap(self, lat, lon):
        """Find the nearest point on a road, keeping its along-road distance."""
        from osmnx.distance import great_circle

        lat_pad = SNAP_METRES / 110_000
        cosine = max(0.001, np.cos(np.deg2rad(lat)))
        lon_pad = lat_pad / cosine
        ids = self.visible((lat - lat_pad, lon - lon_pad, lat + lat_pad, lon + lon_pad))
        xmin, xmax, ymin, ymax = self.bounds[ids].T / SCALE
        dx = np.maximum(0, np.maximum(xmin - lon, lon - xmax)) * cosine
        dy = np.maximum(0, np.maximum(ymin - lat, lat - ymax))
        # A conservative lower bound avoids projecting onto every nearby geometry.
        lower = 110_000 * np.hypot(dx, dy)
        nearest, best = None, SNAP_METRES
        for candidate in np.argsort(lower):
            if lower[candidate] > best:
                break
            edge = ids[candidate]
            coords = self.coordinates(edge)
            local = (coords - [lon, lat]) * [cosine, 1]
            vec = np.diff(local, axis=0)
            squared = np.einsum("ij,ij->i", vec, vec)
            t = np.clip(-np.einsum("ij,ij->i", local[:-1], vec) / np.maximum(squared, 1e-30), 0, 1)
            projected = local[:-1] + vec * t[:, None]
            i = np.argmin(np.einsum("ij,ij->i", projected, projected))
            point = coords[i] + t[i] * (coords[i + 1] - coords[i])
            distance = float(great_circle(lat, lon, point[1], point[0]))
            if distance <= best:
                lons, lats = coords[:i + 2].T
                lengths = great_circle(lats[:-1], lons[:-1], lats[1:], lons[1:])
                along = min(float(self.length[edge]), float(lengths[:-1].sum() + t[i] * lengths[-1]))
                nearest, best = (int(edge), along), distance
        return nearest

    def seeds(self, snapped, reverse):
        edge, along = snapped
        if self.direction[edge] & FORWARD:
            yield (self.u[edge], along) if reverse else (self.v[edge], self.length[edge] - along)
        if self.direction[edge] & BACKWARD:
            yield (self.v[edge], self.length[edge] - along) if reverse else (self.u[edge], along)
        # A point snapped directly to a junction may use any incident road.
        if along < 0.01:
            yield self.u[edge], 0.0
        if self.length[edge] - along < 0.01:
            yield self.v[edge], 0.0

    def midpoints(self, distances, ids, reverse):
        near, far = (self.v, self.u) if reverse else (self.u, self.v)
        direction = self.direction[ids]
        return self.length[ids] / 2 + np.minimum(
            np.where(direction & FORWARD, distances[near[ids]], np.inf),
            np.where(direction & BACKWARD, distances[far[ids]], np.inf),
        )

    def direct(self, snapped, reverse):
        edge, along = snapped
        delta = (along - self.length[edge] / 2) * (1 if reverse else -1)
        required = FORWARD if delta >= 0 else BACKWARD
        return abs(delta) if self.direction[edge] & required else np.inf


def distances_from_seeds(network, seeds):
    """Minimise road distance plus the initial offset for every starting node."""
    n = network.shape[0]
    node_ids = np.fromiter(seeds, dtype=np.int32)
    offsets = np.fromiter(seeds.values(), dtype=network.data.dtype)
    extended = csr_matrix((
        np.r_[network.data, offsets],
        np.r_[network.indices, node_ids],
        np.r_[network.indptr, len(network.data) + len(seeds)],
    ), shape=(n + 1, n + 1))
    return dijkstra(extended, indices=n)[:n]


def publish_directory(staging, target):
    """Only replace a completed index after all of its files have been written."""
    previous = staging.parent / "previous"
    if target.exists():
        target.replace(previous)
    try:
        staging.replace(target)
    except OSError:
        if previous.exists():
            previous.replace(target)
        raise


def array_shape(path):
    """Validate the file extent without retaining a mapping or reading its data."""
    mapped = np.load(path, mmap_mode="r")
    try:
        return mapped.shape
    finally:
        mapped._mmap.close()


def valid_network(directory):
    """Check each NPY header, its on-disk extent, and shared dimensions without loading data."""
    try:
        shapes = {name: array_shape(directory / f"{name}.npy")
                  for name in (*GRAPH_ARRAYS, "chargers")}
        edges = shapes["length"]
        return (len(edges) == 1 and edges[0] > 0 and shapes["bounds"] == (edges[0], 4)
                and len(shapes["xy"]) == 2 and shapes["xy"][1] == 2
                and shapes["indices"] == shapes["data"]
                and all(shapes[name] == edges for name in (*EDGE_ARRAYS, "chargers")))
    except (OSError, ValueError, EOFError, AttributeError):
        return False


def valid_index(directory):
    from .street_chargers import FAMILY_INDEX, valid_families
    from .street_display import DISPLAY_INDEX, valid_display

    if not valid_network(directory):
        return False
    edges = array_shape(directory / "start.npy")[0]
    return valid_families(directory / FAMILY_INDEX, edges) and valid_display(directory / DISPLAY_INDEX)


def prepare_heatmap(build_dir, amenities, *, source=None):
    """Upgrade compatible caches in place, reusing the expensive network and distances."""
    from .street_chargers import prepare_families
    from .street_display import prepare_display

    build_dir = Path(build_dir)
    target = build_dir / INDEX_NAME
    source = source or build_dir / "roads.osm.pbf"
    if valid_index(target):
        return target
    if valid_network(target):
        with closing(StreetGraph(target)) as graph:
            prepare_display(target, graph, source)
            prepare_families(target, graph, amenities)
        return target
    with tempfile.TemporaryDirectory(prefix="street-analysis-", dir=build_dir) as temporary:
        directory = Path(temporary) / "index"
        directory.mkdir()
        print("[OSMnx] Strassennetz wird für die Analyse vorbereitet …", flush=True)
        # Libosmium retains the location index's file descriptor, which its Python
        # API cannot close. A worker keeps disk-backed preparation memory-efficient
        # and lets the OS release every handle before Windows publishes the files.
        subprocess.run(
            [sys.executable, "-m", "src.street_graph", str(Path(source).resolve()), str(directory.resolve())],
            cwd=Path(__file__).resolve().parents[1], check=True,
        )
        way_starts = np.load(directory / "way_starts.npy")
        way_ranks = np.load(directory / "way_ranks.npy")
        for filename in ("locations.tmp", "way_starts.npy", "way_ranks.npy"):
            (directory / filename).unlink(missing_ok=True)
        with closing(StreetGraph(directory)) as graph:
            prepare_display(directory, graph, source, ways=(way_starts, way_ranks))
            prepare_families(directory, graph, amenities, build_all=True)
        publish_directory(directory, target)
    return target


if __name__ == "__main__":
    source, directory = map(Path, sys.argv[1:])
    way_starts, way_ranks = _write_network(source, directory)
    np.save(directory / "way_starts.npy", way_starts)
    np.save(directory / "way_ranks.npy", way_ranks)

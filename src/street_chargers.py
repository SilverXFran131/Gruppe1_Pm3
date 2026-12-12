"""Prepare offline, directed accessibility fields by charger connector family."""

from functools import lru_cache
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from . import connectors
from .connectors import CONNECTOR_FAMILIES, connector_families


FAMILY_INDEX = "charger-families-v1"


@lru_cache(maxsize=1)
def _classifier_signature():
    # The regional distance fields and live station filters must use the same
    # OSM interpretation after upgrades, including changes to legacy aliases.
    source = Path(connectors.__file__).read_text(encoding="utf-8").encode("utf-8")
    return hashlib.sha256(source).hexdigest()


def valid_families(directory, edges):
    from .street_graph import array_shape

    try:
        if (directory / "classifier.sha256").read_text(encoding="ascii").strip() != _classifier_signature():
            return False
        return all(array_shape(directory / f"{family}.npy") == (edges,)
                   for family in CONNECTOR_FAMILIES)
    except (OSError, ValueError, EOFError):
        return False


def _snapped_chargers(graph, amenities):
    # Drop the large JSON document before projection or pathfinding starts.
    with Path(amenities).open(encoding="utf-8") as file:
        points = [(float(p["lat"]), float(p["lon"]), connector_families(p))
                  for p in json.load(file)["nodes"] if p.get("amenity") == "charging_station"
                  and p.get("motor_vehicle") != "no" and p.get("motorcar") != "no"]
    for lat, lon, families in points:
        snap = graph.snap(lat, lon)
        if snap is not None:
            yield snap, families


def _write_field(path, graph, network, snapped):
    from .street_graph import distances_from_seeds

    seeds, direct = {}, {}
    for snap in snapped:
        edge = snap[0]
        direct[edge] = min(direct.get(edge, np.inf), graph.direct(snap, reverse=True))
        for node, distance in graph.seeds(snap, reverse=True):
            seeds[node] = min(seeds.get(node, np.inf), distance)
    field = np.lib.format.open_memmap(path, mode="w+", dtype=np.float32, shape=(len(graph.u),))
    try:
        if not seeds:
            field[:] = np.inf
            return
        costs = distances_from_seeds(network, seeds)
        for start in range(0, len(field), 250_000):
            ids = np.arange(start, min(start + 250_000, len(field)))
            field[ids] = graph.midpoints(costs, ids, reverse=True)
        for edge, distance in direct.items():
            field[edge] = min(field[edge], distance)
    finally:
        try:
            field.flush()
        finally:
            field._mmap.close()


def prepare_families(directory, graph, amenities, *, build_all=False):
    from .street_graph import publish_directory

    target = directory / FAMILY_INDEX
    if not build_all and valid_families(target, len(graph.u)):
        return
    print("[OSMnx] Ladestationen werden einmalig nach Steckertyp dem Strassennetz zugeordnet …", flush=True)
    with TemporaryDirectory(prefix="families-", dir=directory) as work:
        staging = Path(work) / "index"
        staging.mkdir()
        snaps = list(_snapped_chargers(graph, amenities))
        network = graph.network.transpose().tocsr()
        if build_all:
            _write_field(directory / "chargers.npy", graph, network, (snap for snap, _ in snaps))
        for family in CONNECTOR_FAMILIES:
            _write_field(staging / f"{family}.npy", graph, network,
                         (snap for snap, families in snaps if family in families))
        (staging / "classifier.sha256").write_text(_classifier_signature(), encoding="ascii")
        publish_directory(staging, target)

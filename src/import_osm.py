"""Import every node in the supplied OSM JSON snapshot into MongoDB."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

from bson import BSON
from bson.errors import BSONError
from pymongo import ReplaceOne
from pymongo.errors import PyMongoError

from .database import AMENITY_INDEX, get_collection


def _coordinate(value, field, position):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"Node {position}: {field} must be a number.")
    try:
        coordinate = float(value)
    except (ValueError, OverflowError) as error:
        raise ValueError(f"Node {position}: {field} must be a number.") from error
    limit = 90 if field == "lat" else 180
    if not math.isfinite(coordinate) or not -limit <= coordinate <= limit:
        raise ValueError(f"Node {position}: {field} must be between {-limit} and {limit}.")
    return coordinate


def load_documents(path):
    """Validate the entire snapshot and return one MongoDB document per node.

    No database operations occur here. Invalid input therefore cannot leave a
    partially imported snapshot, and all original non-coordinate fields survive.
    """
    with Path(path).open(encoding="utf-8") as source:
        data = json.load(source)
    return _documents_from_data(data)


def _documents_from_data(data):
    """Validate already-read data, including the exact bytes used for caching."""
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
        raise ValueError("The OSM JSON must contain a 'nodes' array.")

    documents = []
    seen_ids = set()
    for position, node in enumerate(data["nodes"], start=1):
        if not isinstance(node, dict):
            raise ValueError(f"Node {position}: expected an object.")
        node_id = node.get("id")
        if isinstance(node_id, bool) or not isinstance(node_id, (str, int)):
            raise ValueError(f"Node {position}: id must be a non-empty string or integer.")
        node_id = str(node_id)
        if not node_id.strip():
            raise ValueError(f"Node {position}: id must not be empty.")
        if node_id in seen_ids:
            raise ValueError(f"Node {position}: duplicate id {node_id!r}.")

        document = {
            "_id": node_id,
            "lat": _coordinate(node.get("lat"), "lat", position),
            "lon": _coordinate(node.get("lon"), "lon", position),
            "tags": {
                key: value for key, value in node.items() if key not in {"id", "lat", "lon"}
            },
        }
        try:
            # MongoDB 8 accepts dotted OSM tag names; null-byte keys and
            # unsupported BSON values must fail before any batches are written.
            encoded = BSON.encode(document, check_keys=False)
        except (BSONError, OverflowError) as error:
            raise ValueError(f"Node {position}: cannot store this node in MongoDB: {error}") from error
        if len(encoded) > 16 * 1024 * 1024:
            raise ValueError(f"Node {position}: exceeds MongoDB's 16 MiB document limit.")
        seen_ids.add(node_id)
        documents.append(document)
    return documents


def import_documents(documents, collection, batch_size=1000):
    """Upsert validated documents in batches and index the amenity tag."""
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer.")
    for start in range(0, len(documents), batch_size):
        operations = [
            ReplaceOne({"_id": document["_id"]}, document, upsert=True)
            for document in documents[start : start + batch_size]
        ]
        collection.bulk_write(operations, ordered=False)
    collection.create_index(AMENITY_INDEX)
    return len(documents)


def import_snapshot(path, collection, force=False):
    """Import a changed snapshot and return ``(record_count, changed)``.

    The source filename identifies an input across generated build directories.
    A marker stores its most recently imported content hash, not every old hash,
    so changing a source and later reverting it still imports the reverted data.
    Callers importing overlapping sources must force the later source whenever
    an earlier source changed, to preserve their intended import precedence.
    """
    path = Path(path)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    markers = collection.database["imports"]
    source_key = f"{collection.name}:{path.name}"
    marker = markers.find_one({"_id": source_key})
    if not force and marker and marker.get("sha256") == digest:
        count = marker.get("count")
        if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            boundary_ids = {marker.get("first_id"), marker.get("last_id")}
            if count == 0 or all(
                isinstance(node_id, str) and node_id
                and collection.find_one({"_id": node_id}, {"_id": 1}) is not None
                for node_id in boundary_ids
            ):
                # Existing imports need the spatial query index on upgrade too.
                collection.create_index(AMENITY_INDEX)
                return count, False

    documents = _documents_from_data(json.loads(raw.decode("utf-8")))
    del raw
    # Remove a previous success marker before writes: a failed batch must not
    # leave a marker that could incorrectly validate a later reverted source.
    markers.delete_one({"_id": source_key})
    count = import_documents(documents, collection)
    markers.replace_one(
        {"_id": source_key},
        {
            "_id": source_key,
            "sha256": digest,
            "count": count,
            "first_id": documents[0]["_id"] if documents else None,
            "last_id": documents[-1]["_id"] if documents else None,
        },
        upsert=True,
    )
    return count, True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_path", help="Path to the supplied OSM JSON snapshot")
    args = parser.parse_args(argv)

    try:
        documents = load_documents(args.input_path)
    except (OSError, ValueError) as error:
        print(f"OSM input error: {error}", file=sys.stderr)
        return 1

    print(f"Validated {len(documents):,} OSM nodes. Importing into ev_charging.amenities...")
    try:
        count = import_documents(documents, get_collection())
    except PyMongoError as error:
        print(f"MongoDB import failed: {error}", file=sys.stderr)
        return 1
    print(f"Imported {count:,} OSM nodes. Repeating the import updates existing nodes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

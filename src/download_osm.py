"""Manually download charging nodes around Switzerland for later import."""

import argparse
import json
import math
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .import_osm import load_documents


DEFAULT_BBOX = (45.3, 5.5, 48.3, 11.0)
OVERPASS_URL = "https://overpass-api.de/api/interpreter"


def validate_bbox(bbox):
    """Validate south, west, north, east bounds without antimeridian crossing."""
    try:
        bounds = tuple(float(value) for value in bbox)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("The bounding box must contain four numeric coordinates.") from error
    if len(bounds) != 4 or not all(math.isfinite(value) for value in bounds):
        raise ValueError("The bounding box must contain four finite coordinates.")
    south, west, north, east = bounds
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError(
            "Use valid south < north latitudes and west < east longitudes. "
            "Bounding boxes crossing the antimeridian are not supported."
        )
    return bounds


def download_snapshot(bbox=DEFAULT_BBOX):
    """Download and flatten Overpass nodes into the existing import format."""
    bounds = validate_bbox(bbox)
    coordinates = ",".join(str(value) for value in bounds)
    query = (
        '[out:json][timeout:120];node["amenity"="charging_station"]'
        f"({coordinates});out body;"
    )
    request = Request(
        OVERPASS_URL,
        data=urlencode({"data": query}).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Gruppe1-PM3/0.1 (manual OSM snapshot download)",
        },
        method="POST",
    )
    with urlopen(request, timeout=150) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ValueError("Overpass did not return a JSON object.")
    if data.get("remark"):
        raise ValueError(f"Overpass reported an error: {data['remark']}")
    if not isinstance(data.get("elements"), list):
        raise ValueError("Overpass did not return an 'elements' array.")

    nodes = []
    for position, element in enumerate(data["elements"], start=1):
        if not isinstance(element, dict) or element.get("type") != "node":
            raise ValueError(f"Overpass element {position} is not a node.")
        node_id = element.get("id")
        if isinstance(node_id, bool) or not isinstance(node_id, (str, int)):
            raise ValueError(f"Overpass node {position} has no valid id.")
        if "lat" not in element or "lon" not in element:
            raise ValueError(f"Overpass node {position} is missing coordinates.")
        if not isinstance(element.get("tags"), dict):
            raise ValueError(f"Overpass node {position} is missing tags.")
        nodes.append(
            {
                **element["tags"],
                "id": str(node_id),
                "lat": element["lat"],
                "lon": element["lon"],
            }
        )
    return {"nodes": nodes}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_path", help="Destination JSON file for the import script")
    parser.add_argument(
        "--bbox",
        nargs=4,
        type=float,
        metavar=("SOUTH", "WEST", "NORTH", "EAST"),
        default=DEFAULT_BBOX,
        help="Download bounds (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    output = Path(args.output_path)
    temporary = None

    try:
        bounds = validate_bbox(args.bbox)
        print("Downloading OSM charging nodes for the selected region...")
        snapshot = download_snapshot(bounds)
        output.parent.mkdir(parents=True, exist_ok=True)
        # Close the temporary file before validation/replacement for Windows.
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as target:
            temporary = Path(target.name)
            json.dump(snapshot, target, ensure_ascii=False)
        documents = load_documents(temporary)
        temporary.replace(output)
    except (OSError, ValueError) as error:
        print(f"OSM download failed: {error}", file=sys.stderr)
        return 1
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    print(f"Downloaded {len(documents):,} charging nodes to {output}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

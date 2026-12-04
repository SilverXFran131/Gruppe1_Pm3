"""Prepare regional Geofabrik/OSRM data, or download a small Overpass snapshot."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sys
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from .import_osm import load_documents


DEFAULT_BBOX = (45.3, 5.5, 48.3, 11.0)
DEFAULT_PADDING = 0.1
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
GEOFABRIK_INDEX = "https://download.geofabrik.de/index-v1.json"
# Regional index polygons have sub-metre seams along shared borders.
GEOFABRIK_POLYGON_TOLERANCE = 1e-5
OSRM_VERSION = "26.10.0"
PROFILE_NAME = "public-car-duration-v1"
SOURCE_FILTERS = ("w/highway", "r/type=restriction", "n/amenity")
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def validate_bbox(bbox):
    """Validate south, west, north, east bounds without antimeridian crossing."""
    try:
        if any(isinstance(value, bool) for value in bbox):
            raise ValueError("Boolean coordinates are not supported.")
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


def outer_bbox(bbox=DEFAULT_BBOX, padding=DEFAULT_PADDING):
    """Expand each side by a fraction of the inner rectangle's dimensions."""
    south, west, north, east = validate_bbox(bbox)
    if isinstance(padding, bool) or not isinstance(padding, (int, float)) or not math.isfinite(padding) or padding <= 0:
        raise ValueError("padding must be a finite positive fraction, e.g. 0.1.")
    dy, dx = (north - south) * padding, (east - west) * padding
    return validate_bbox((south - dy, west - dx, north + dy, east + dx))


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


def write_json(path, value):
    """Publish a complete JSON file; interrupted writes keep the previous file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def file_digest(path, algorithm="sha256"):
    digest = hashlib.new(algorithm)
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch_bytes(url):
    request = Request(url, headers={"User-Agent": "EV-Charging-Explorer/1.0 (course project)"})
    with urlopen(request, timeout=60) as response:
        return response.read()


def select_extracts(index, bbox):
    """Choose country/subregion extracts intersecting a European rectangle.

    Shapely avoids hand-written polygon clipping, including border holes. Country
    roots exclude overlapping special extracts such as Alps and DACH. Descend
    only when the children cover the relevant part of their parent.
    """
    from shapely.geometry import box, shape
    from shapely.ops import unary_union

    south, west, north, east = validate_bbox(bbox)
    target = box(west, south, east, north)
    features = {item["properties"]["id"]: item for item in index["features"]}
    geometries = {key: shape(item["geometry"]).buffer(0) for key, item in features.items()}
    roots = [key for key, item in features.items()
             if item["properties"].get("parent") == "europe"
             and item["properties"].get("iso3166-1:alpha2")]
    if not roots or not unary_union([geometries[key] for key in roots]).buffer(GEOFABRIK_POLYGON_TOLERANCE).covers(target):
        raise ValueError("The padded rectangle must be covered by Geofabrik's European country extracts.")
    children = {}
    for key, item in features.items():
        children.setdefault(item["properties"].get("parent"), []).append(key)
    selected = []

    def visit(key):
        area = geometries[key].intersection(target)
        if area.is_empty or area.area == 0:
            return
        parts = [child for child in children.get(key, []) if geometries[child].intersects(area)]
        if parts and unary_union([geometries[child] for child in parts]).buffer(GEOFABRIK_POLYGON_TOLERANCE).covers(area):
            for child in parts:
                visit(child)
        else:
            properties = features[key]["properties"]
            url = properties["urls"]["pbf"]
            if not re.fullmatch(r"https://download\.geofabrik\.de/[a-z0-9/_-]+-latest\.osm\.pbf", url):
                raise ValueError("Unexpected Geofabrik download URL.")
            selected.append({"id": key, "url": url})

    for key in roots:
        visit(key)
    return sorted(selected, key=lambda item: item["id"])


def dated_sources(extracts, snapshot_date=None):
    """Resolve one common dated snapshot before downloading any large files."""
    if snapshot_date:
        dates = [datetime.strptime(snapshot_date, "%Y-%m-%d").date()]
    else:
        today = datetime.now(timezone.utc).date()
        dates = [today - timedelta(days=days) for days in (2, 3, 4)]
    for date in dates:
        sources = []
        try:
            for extract in extracts:
                url = extract["url"].replace("-latest.osm.pbf", f"-{date:%y%m%d}.osm.pbf")
                fields = fetch_bytes(url + ".md5").decode("ascii").split()
                checksum = fields[0].lower() if fields else ""
                if not re.fullmatch(r"[a-f0-9]{32}", checksum):
                    raise ValueError(f"Invalid checksum for {extract['id']}.")
                sources.append({"id": extract["id"], "url": url, "md5": checksum})
        except HTTPError as error:
            if error.code == 404:
                continue
            raise
        return sources
    raise ValueError("No common dated Geofabrik snapshot was available. Retry later or set --snapshot-date YYYY-MM-DD.")


def read_record(path):
    """A missing or damaged cache record triggers the real work again."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def file_fingerprint(path):
    """Cheap local change detection, not a replacement for an explicit hash check."""
    stat = Path(path).stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "ctime_ns": stat.st_ctime_ns}


def verified_record_path(path):
    return Path(str(path) + ".verified.json")


def verified_file(path, checksum, force=False):
    """Hash new/changed files once; reuse a successful check while unchanged."""
    path = Path(path)
    if not path.is_file():
        return False
    before = file_fingerprint(path)
    record_path = verified_record_path(path)
    record = read_record(record_path)
    if not force and record.get("md5") == checksum and record.get("fingerprint") == before:
        return True
    print(f"[Data] Verifying {path.name}; unchanged files will skip this full check next time...", flush=True)
    actual = file_digest(path, "md5")
    if file_fingerprint(path) != before:
        raise ValueError(f"{path.name} changed during verification. Retry when it is no longer being written.")
    if actual != checksum:
        return False
    saved = {"md5": checksum, "fingerprint": before}
    if record.get("md5") == checksum and isinstance(record.get("osm_timestamp"), str):
        saved["osm_timestamp"] = record["osm_timestamp"]
    write_json(record_path, saved)
    return True


def download_file(url, path, checksum, verify=False):
    """Verify downloads while streaming; reuse unchanged verified local files."""
    path = Path(path)
    if verified_file(path, checksum, force=verify):
        print(f"[Data] Using verified download: {path.name}", flush=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    print(f"Downloading {path.name}...", flush=True)
    try:
        request = Request(url, headers={"User-Agent": "EV-Charging-Explorer/1.0 (course project)"})
        with urlopen(request, timeout=120) as response, temporary.open("wb") as output:
            size = int(response.headers.get("Content-Length", "0"))
            if size and shutil.disk_usage(path.parent).free < size * 2:
                raise OSError(f"Not enough disk space for {path.name} and preprocessing.")
            downloaded = 0
            reported = 0
            digest = hashlib.md5()
            for block in iter(lambda: response.read(1024 * 1024), b""):
                output.write(block)
                digest.update(block)
                downloaded += len(block)
                if downloaded - reported >= 100 * 1024 * 1024:
                    print(f"  {downloaded // (1024 * 1024)} MiB" + (f" / {size // (1024 * 1024)} MiB" if size else ""), flush=True)
                    reported = downloaded
        if digest.hexdigest() != checksum:
            raise ValueError(f"Checksum mismatch for {path.name}; retry the download.")
        temporary.replace(path)
        write_json(verified_record_path(path), {"md5": checksum, "fingerprint": file_fingerprint(path)})
    finally:
        temporary.unlink(missing_ok=True)


def source_timestamp(path, checksum, run_tool, verify=False):
    """Cache the small header read, including its Docker startup overhead."""
    before = file_fingerprint(path)
    record_path = verified_record_path(path)
    record = read_record(record_path)
    if (not verify and record.get("md5") == checksum and record.get("fingerprint") == before
            and isinstance(record.get("osm_timestamp"), str)):
        return record["osm_timestamp"]
    timestamp = run_tool("osmium", "fileinfo", path, "-g", "header.option.osmosis_replication_timestamp", capture=True).strip()
    if file_fingerprint(path) != before:
        raise ValueError(f"{path.name} changed while its map date was being checked. Retry preparation.")
    write_json(record_path, {"md5": checksum, "fingerprint": before, "osm_timestamp": timestamp})
    return timestamp


def filter_source(path, checksum, routing_dir, run_tool):
    """Keep completed per-source filters across interrupted graph builds."""
    settings = {"source_md5": checksum, "schema": 1, "filters": list(SOURCE_FILTERS)}
    key = hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()[:12]
    directory = routing_dir / "filtered"
    directory.mkdir(exist_ok=True)
    stem = path.name.removesuffix(".osm.pbf") + "-" + key
    output = directory / (stem + ".osm.pbf")
    marker = directory / (stem + ".complete.json")
    saved = read_record(marker)
    if (output.is_file() and output.stat().st_size > 0 and saved.get("settings") == settings
            and saved.get("fingerprint") == file_fingerprint(output)):
        print(f"[Data] Using filtered roads and amenities: {path.name}", flush=True)
        return output
    temporary = directory / (stem + ".partial.osm.pbf")
    temporary.unlink(missing_ok=True)
    print(f"[Data] Filtering {path.name} before merging; keeping roads, turn rules and amenity points...", flush=True)
    try:
        run_tool("osmium", "tags-filter", path, *SOURCE_FILTERS, "--progress", "-o", temporary)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise ValueError(f"Filtering {path.name} did not produce a complete file.")
        temporary.replace(output)
        write_json(marker, {"settings": settings, "fingerprint": file_fingerprint(output)})
        print(f"[Data] Saved filtered {path.name}: {path.stat().st_size / 1024 ** 2:,.1f} → {output.stat().st_size / 1024 ** 2:,.1f} MiB.", flush=True)
        return output
    finally:
        # If Docker could not stop a writer, leave its files for safe recovery
        # under the launcher lock on the next invocation.
        if not getattr(sys.exception(), "preserve_working_files", False):
            temporary.unlink(missing_ok=True)


def resolve_sources(data_dir, outer, snapshot_date=None, refresh=False):
    """Remember source selection before preparation so failed builds keep it."""
    selection = {"outer_bbox": list(outer), "snapshot_date": snapshot_date}
    cache = data_dir / "routing" / "sources.json"
    if cache.is_file() and not refresh:
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            sources = saved.get("sources") if isinstance(saved, dict) else None
            if (saved.get("selection") == selection and isinstance(sources, list) and sources
                    and all(isinstance(item, dict)
                            and isinstance(item.get("id"), str)
                            and re.fullmatch(r"[a-f0-9]{32}", item.get("md5", ""))
                            and re.fullmatch(r"https://download\.geofabrik\.de/[a-z0-9/_-]+-[0-9]{6}\.osm\.pbf", item.get("url", ""))
                            for item in sources)):
                print("[Data] Reusing the saved source date, including downloads from the previous attempt.", flush=True)
                return sources
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    print("[Data] Finding the regional map files needed for the selected area...", flush=True)
    index = json.loads(fetch_bytes(GEOFABRIK_INDEX))
    extracts = select_extracts(index, outer)
    print("Road sources: " + ", ".join(item["id"] for item in extracts), flush=True)
    # Adopt complete downloads from launcher versions that did not save a source
    # manifest. Remote checksums still verify every file before it is reused.
    reuse_date = None
    if not refresh and not snapshot_date and extracts:
        common_dates = None
        for item in extracts:
            stem = item["url"].rsplit("/", 1)[1].removesuffix("-latest.osm.pbf")
            matches = [re.fullmatch(re.escape(stem) + r"-([0-9]{6})\.osm\.pbf", path.name)
                       for path in (data_dir / "sources").glob(stem + "-*.osm.pbf")]
            dates = {match.group(1) for match in matches if match}
            common_dates = dates if common_dates is None else common_dates & dates
        if common_dates:
            reuse_date = datetime.strptime(max(common_dates), "%y%m%d").strftime("%Y-%m-%d")
    try:
        sources = dated_sources(extracts, snapshot_date or reuse_date)
    except ValueError:
        if not reuse_date:
            raise
        print("[Data] The older download date is no longer available; selecting a recent snapshot.", flush=True)
        sources = dated_sources(extracts, snapshot_date)
    write_json(cache, {"selection": selection, "sources": sources})
    return sources


def export_amenities(sequence_path, output_path, bbox):
    """Convert Osmium's node-only GeoJSON sequence to the existing import format."""
    south, west, north, east = validate_bbox(bbox)
    nodes = []
    with Path(sequence_path).open(encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            feature = json.loads(line.lstrip("\x1e"))
            identifier = str(feature.get("id", ""))
            geometry = feature.get("geometry", {})
            if not re.fullmatch(r"n[0-9]+", identifier) or geometry.get("type") != "Point":
                raise ValueError("Expected an Osmium amenity node with its OSM ID.")
            lon, lat = geometry["coordinates"]
            if south <= lat <= north and west <= lon <= east:
                nodes.append({**feature["properties"], "id": identifier[1:], "lat": lat, "lon": lon})
    write_json(output_path, {"nodes": nodes})
    load_documents(output_path)
    return len(nodes)


def cleanup_incomplete_data(data_dir):
    """Called after launcher ownership recovery, while its project lock is held."""
    removed = 0
    for path in (data_dir / "routing" / "builds").glob("*.building"):
        if re.fullmatch(r"[a-f0-9]{16}\.building", path.name) and path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
            removed += 1
    for directory, pattern in [(data_dir / "sources", "*.osm.pbf.part"),
                               (data_dir / "routing" / "filtered", "*.partial.osm.pbf")]:
        for path in directory.glob(pattern):
            if path.is_file() and not path.is_symlink():
                path.unlink()
                removed += 1
    if removed:
        print(f"[Data] Removed {removed} unfinished outputs; downloaded and completed data are preserved.", flush=True)


def _can_prepare_street_analysis(directory):
    roads = directory / "roads.osm.pbf"
    if roads.is_file() and roads.stat().st_size:
        return True
    from .street_graph import INDEX_NAME, valid_network
    from .street_display import DISPLAY_INDEX, LEVELS, valid_display

    # Compatible-charger fields can be repaired from the amenities snapshot.
    # Recovering missing road classes needs the retained OSM way tags.
    index = directory / INDEX_NAME
    class_levels = [name for name, (rank, *_) in LEVELS.items() if rank is not None]
    return valid_network(index) and valid_display(index / DISPLAY_INDEX, levels=class_levels)


def prepare_data(data_dir, run_tool, bbox=DEFAULT_BBOX, padding=DEFAULT_PADDING,
                 refresh=False, snapshot_date=None, source_pbf=None, verify_data=False):
    """Download, filter each source, merge, crop and prepare MLD once per dataset.

    run_tool(tool, *arguments, capture=False) executes either native binaries or
    the project's Docker image. Path arguments are mapped by the launcher.
    source_pbf permits small offline integration fixtures or an existing extract.
    """
    data_dir = Path(data_dir).resolve()
    bbox = list(validate_bbox(bbox))
    outer = list(outer_bbox(bbox, padding))
    routing_dir = data_dir / "routing"
    routing_dir.mkdir(parents=True, exist_ok=True)
    cleanup_incomplete_data(data_dir)
    profile = PROJECT_ROOT / "profiles" / "car-duration.lua"
    settings = {"bbox": bbox, "outer_bbox": outer, "padding": padding,
                "engine_version": OSRM_VERSION, "profile_sha256": file_digest(profile),
                "schema": 3, "snapshot_date": snapshot_date}
    if source_pbf:
        source_pbf = Path(source_pbf).resolve()
        settings["local_source_sha256"] = file_digest(source_pbf)
    current = routing_dir / "manifest.json"
    cached_result = None
    if current.exists() and not refresh:
        try:
            previous = json.loads(current.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        build_dir = previous.get("build_dir")
        directory = routing_dir / build_dir if isinstance(build_dir, str) else routing_dir / "missing"
        graph_files = previous.get("graph_files")
        if (previous.get("settings") == settings and isinstance(graph_files, list) and graph_files
                and all(isinstance(name, str) and Path(name).name == name for name in graph_files)
                and all((directory / name).is_file() and (directory / name).stat().st_size > 0
                        for name in graph_files)
                and (directory / "amenities.json").is_file()
                and _can_prepare_street_analysis(directory)):
            cached_result = previous, directory / "roads.osrm", directory / "amenities.json"
            if not verify_data:
                print("Using the prepared road graph and amenity snapshot.", flush=True)
                return cached_result

    if source_pbf:
        sources = [{"id": source_pbf.stem, "url": "local", "md5": file_digest(source_pbf, "md5")}]
        cached = data_dir / "sources" / (sources[0]["md5"] + ".osm.pbf")
        cached.parent.mkdir(parents=True, exist_ok=True)
        if not verified_file(cached, sources[0]["md5"], force=verify_data):
            temporary = cached.with_suffix(cached.suffix + ".part")
            try:
                shutil.copyfile(source_pbf, temporary)
                if file_digest(temporary, "md5") != sources[0]["md5"]:
                    raise ValueError("The local PBF changed while it was being copied. Retry preparation.")
                temporary.replace(cached)
                write_json(verified_record_path(cached), {"md5": sources[0]["md5"], "fingerprint": file_fingerprint(cached)})
            finally:
                temporary.unlink(missing_ok=True)
        inputs = [cached]
    else:
        sources = resolve_sources(data_dir, outer, snapshot_date, refresh)
        print(f"[Data] Checking {len(sources)} source files; unchanged verified files use a quick metadata check.", flush=True)
        inputs = []
        for item in sources:
            path = data_dir / "sources" / item["url"].rsplit("/", 1)[1]
            try:
                download_file(item["url"], path, item["md5"], verify=verify_data)
            except HTTPError as error:
                if error.code != 404:
                    raise
                recovery = ("Choose an available --snapshot-date." if snapshot_date else
                            "Retry with --refresh to select a newer snapshot.")
                raise ValueError(f"The saved Geofabrik snapshot is no longer available for {item['id']}. {recovery}") from error
            inputs.append(path)

    print("[Data] Checking map dates (reusing saved headers for unchanged files)...", flush=True)
    timestamps = [source_timestamp(path, item["md5"], run_tool, verify=verify_data)
                  for path, item in zip(inputs, sources)]
    if not source_pbf and (not all(timestamps) or len(set(timestamps)) != 1):
        raise ValueError("Road extracts have different OSM timestamps. Use a common --snapshot-date; no graph was published.")
    if cached_result:
        print("[Data] Full source verification passed; using the prepared road graph and amenity snapshot.", flush=True)
        return cached_result
    build_key = hashlib.sha256(json.dumps({"settings": settings, "sources": sources}, sort_keys=True).encode()).hexdigest()[:16]
    directory = routing_dir / "builds" / build_key
    working = routing_dir / "builds" / (build_key + ".building")
    if working.exists():
        shutil.rmtree(working)
    working.mkdir(parents=True)
    try:
        print(f"[Data] Preparing {len(inputs)} smaller source files, one at a time. Completed filters are saved for retries.", flush=True)
        filtered = [filter_source(path, item["md5"], routing_dir, run_tool)
                    for path, item in zip(inputs, sources)]
        selected = working / "merged.osm.pbf"
        if len(filtered) == 1:
            selected = filtered[0]
        else:
            size = sum(path.stat().st_size for path in filtered) / 1024 ** 2
            print(f"[Data] Merging {len(filtered)} filtered files ({size:,.1f} MiB) into one map...", flush=True)
            run_tool("osmium", "merge", *filtered, "--progress", "-o", selected)
        print("[Data] Cutting this map to the routing area, including its border for detours...", flush=True)
        regional = working / "regional.osm.pbf"
        south, west, north, east = outer
        run_tool("osmium", "extract", selected, "-b", f"{west},{south},{east},{north}",
                 "-s", "smart", "-S", "types=restriction", "--progress", "-o", regional)
        if selected.parent == working:
            selected.unlink()
        print("[Data] Preparing amenity points for the database...", flush=True)
        amenities_pbf = working / "amenities.osm.pbf"
        sequence = working / "amenities.geojsonseq"
        run_tool("osmium", "tags-filter", regional, "n/amenity", "-o", amenities_pbf)
        run_tool("osmium", "export", amenities_pbf, "-u", "type_id", "-f", "geojsonseq", "-o", sequence)
        count = export_amenities(sequence, working / "amenities.json", bbox)
        print(f"[Data] Prepared {count:,} amenity points inside the selectable area.", flush=True)
        sequence.unlink()
        amenities_pbf.unlink()
        # OSRM needs road nodes and turn rules, not buildings, land use or
        # unrelated amenity nodes. Keep reference tags (barriers/access) intact.
        print("[Data] Preparing the smaller road-only file and checking its references...", flush=True)
        roads = working / "roads.osm.pbf"
        run_tool("osmium", "tags-filter", regional, "w/highway", "r/type=restriction", "-o", roads)
        regional.unlink()
        run_tool("osmium", "check-refs", "-r", roads)
        print(f"[Data] Building the driving graph from {roads.stat().st_size / (1024 * 1024):,.1f} MiB of road data. This is the most demanding step.", flush=True)
        run_tool("osrm-extract", "-p", profile, roads)
        graph = working / "roads.osrm"
        print("[Data] Dividing the graph into regions for fast route searches...", flush=True)
        run_tool("osrm-partition", graph)
        print("[Data] Calculating travel-time costs for the prepared graph...", flush=True)
        run_tool("osrm-customize", graph)
        graph_files = sorted(path.name for path in working.glob("roads.osrm.*"))
        if not graph_files or not (working / "roads.osrm.partition").is_file() or not (working / "roads.osrm.cell_metrics").is_file():
            raise ValueError("OSRM did not produce a complete MLD graph.")
        # Never remove a published build before its replacement manifest exists.
        if directory.exists():
            directory = directory.with_name(build_key + "-" + uuid4().hex[:8])
        manifest = {"schema": 3, "bbox": bbox, "outer_bbox": outer, "padding": padding,
                    "settings": settings, "build_key": build_key, "build_dir": f"builds/{directory.name}",
                    "graph_files": graph_files,
                    "dataset": {"osm_timestamp": timestamps[0] or "local fixture",
                                "prepared_at": datetime.now(timezone.utc).isoformat(),
                                "engine": f"OSRM {OSRM_VERSION} / MLD", "profile": PROFILE_NAME,
                                "sources": sources, "amenity_nodes": count}}
        # Publish only a finished build, then switch the manifest atomically.
        working.replace(directory)
        write_json(current, manifest)
        print("[Data] Road preparation is complete. The next unchanged launch will reuse this graph.", flush=True)
        return manifest, directory / "roads.osrm", directory / "amenities.json"
    finally:
        if working.exists() and not getattr(sys.exception(), "preserve_working_files", False):
            shutil.rmtree(working)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_path", nargs="?", help="Destination JSON file for a manual Overpass charging download")
    parser.add_argument("--prepare", action="store_true", help="Prepare Geofabrik roads and amenities using the same launcher tools")
    parser.add_argument(
        "--bbox",
        nargs=4,
        type=float,
        metavar=("SOUTH", "WEST", "NORTH", "EAST"),
        default=DEFAULT_BBOX,
        help="Download bounds (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    if args.prepare:
        # Import lazily so the legacy Overpass command stays lightweight.
        from run import main as launch
        return launch(["--prepare-only", "--bbox", *map(str, args.bbox)])
    if not args.output_path:
        parser.error("Provide an output_path for Overpass, or use --prepare / python run.py.")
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

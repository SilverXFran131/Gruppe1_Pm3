"""Opt-in real Osmium/OSRM check: OSRM_INTEGRATION=1 pytest this file.

Build Dockerfile.routing first; OSRM_IMAGE selects its tag (pm3-routing-test by
default). The synthetic graph avoids Geofabrik downloads and any MongoDB writes.
"""

from copy import deepcopy
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import uuid4
from xml.etree import ElementTree

import pytest

import src.download_osm as downloader


pytestmark = pytest.mark.skipif(
    os.environ.get("OSRM_INTEGRATION") != "1",
    reason="Set OSRM_INTEGRATION=1 with a built routing Docker image to run.",
)
ROOT = Path(__file__).resolve().parents[1]
BBOX = (46.99, 7.99, 47.03, 8.10)
TIMESTAMP = "2026-10-24T00:00:00Z"


def docker(*arguments):
    result = subprocess.run(
        ["docker", *map(str, arguments)], capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def prepare_overlapping_sources(data_dir, tool):
    """Complete a border restriction and resume two finished source filters."""
    source = ElementTree.parse(ROOT / "tests/fixtures/routing.osm").getroot()
    omitted = {("node", value) for value in ("23", "24", "25")}
    omitted.update({("way", "301"), ("way", "302")})
    eastern = {("node", value) for value in ("21", "22", "23", "24", "25", "701")}
    eastern.update({("way", "300"), ("way", "301"), ("way", "302")})
    sources, payloads = [], {}
    # The west source has relation 400 but lacks its to-way 301. The east
    # supplies that way and duplicates a road, two nodes and the amenity.
    for name, include in [("west", lambda key: key not in omitted),
                          ("east", lambda key: key in eastern)]:
        document = ElementTree.Element("osm", source.attrib)
        document.extend(deepcopy(item) for item in source
                        if include((item.tag, item.get("id"))))
        xml = data_dir / f"{name}.osm"
        ElementTree.ElementTree(document).write(xml, encoding="utf-8", xml_declaration=True)
        pbf = data_dir / f"{name}.osm.pbf"
        tool("osmium", "cat", xml, "-o", pbf,
             "--output-header=osmosis_replication_timestamp=" + TIMESTAMP)
        url = f"https://download.geofabrik.de/europe/{name}-261024.osm.pbf"
        payloads[url] = pbf.read_bytes()
        sources.append({"id": name, "url": url,
                        "md5": hashlib.md5(payloads[url]).hexdigest()})

    downloads, calls = [], []

    def response(request, timeout):
        downloads.append(request.full_url)
        result = BytesIO(payloads[request.full_url])
        result.headers = {"Content-Length": str(len(result.getvalue()))}
        return result

    interrupt_merge = True

    def recorded_tool(name, *arguments, **kwargs):
        nonlocal interrupt_merge
        calls.append((name, *arguments))
        if name == "osmium" and arguments[0] == "merge" and interrupt_merge:
            interrupt_merge = False
            raise RuntimeError("Simulated interruption before merge")
        return tool(name, *arguments, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(downloader, "fetch_bytes", lambda url: b"{}")
        patch.setattr(downloader, "select_extracts", lambda index, bbox: sources)
        patch.setattr(downloader, "dated_sources", lambda extracts, date: sources)
        patch.setattr(downloader, "urlopen", response)
        options = dict(bbox=BBOX, snapshot_date="2026-10-24")
        with pytest.raises(RuntimeError, match="Simulated interruption"):
            downloader.prepare_data(data_dir, recorded_tool, **options)

        filtered_dir = data_dir / "routing/filtered"
        filtered = sorted(filtered_dir.glob("*.osm.pbf"))
        assert len(filtered) == 2
        assert len(list(filtered_dir.glob("*.complete.json"))) == 2
        assert not list(filtered_dir.glob("*.partial.osm.pbf"))
        assert not list((data_dir / "routing/builds").glob("*.building"))
        fingerprints = {path: downloader.file_fingerprint(path) for path in filtered}
        records = list((data_dir / "sources").glob("*.verified.json"))
        assert len(records) == 2
        assert all(json.loads(path.read_text())["osm_timestamp"] == TIMESTAMP for path in records)
        assert sum(call[:2] == ("osmium", "tags-filter") for call in calls) == 2
        assert set(calls[-1][2:4]) == set(filtered)

        original_digest = downloader.file_digest

        def cached_digest(path, *args, **kwargs):
            assert Path(path).parent != data_dir / "sources", "Unchanged source was rehashed"
            return original_digest(path, *args, **kwargs)

        patch.setattr(downloader, "file_digest", cached_digest)
        calls.clear()
        manifest, graph, amenities = downloader.prepare_data(data_dir, recorded_tool, **options)
        assert len(downloads) == 2
        assert not any(call[:2] == ("osmium", "fileinfo") for call in calls)
        assert not any(call[:2] == ("osmium", "tags-filter") and call[2].parent == data_dir / "sources"
                       for call in calls)
        assert all(downloader.file_fingerprint(path) == before for path, before in fingerprints.items())

        def unexpected_tool(*args, **kwargs):
            pytest.fail("A cached preparation unexpectedly ran a data tool.")

        cached, _, _ = downloader.prepare_data(data_dir, unexpected_tool, **options)
        assert cached["build_key"] == manifest["build_key"]
        assert len(downloads) == 2
    assert manifest["dataset"]["osm_timestamp"] == TIMESTAMP
    return graph, amenities


@pytest.fixture(scope="module")
def prepared_router(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("osrm-integration")
    image = os.environ.get("OSRM_IMAGE", "pm3-routing-test")
    docker("info", "--format", "{{.ServerVersion}}")

    def tool(name, *arguments, capture=False):
        def mounted(value):
            if isinstance(value, Path):
                path = value.resolve()
                if path.is_relative_to(data_dir):
                    return "/data/" + path.relative_to(data_dir).as_posix()
                if path.is_relative_to(ROOT / "profiles"):
                    return "/profiles/" + path.relative_to(ROOT / "profiles").as_posix()
                raise AssertionError(f"Unmapped fixture path: {path}")
            return str(value)

        if name.startswith("osrm-"):
            arguments = ("--threads", "2", *arguments)
        limits = ["--cpus", "2"]
        if name == "osmium":
            for key in ("OSMIUM_POOL_THREADS", "OSMIUM_MAX_INPUT_QUEUE_SIZE",
                        "OSMIUM_MAX_OSMDATA_QUEUE_SIZE", "OSMIUM_MAX_OUTPUT_QUEUE_SIZE",
                        "OSMIUM_MAX_WORK_QUEUE_SIZE"):
                limits.extend(["-e", key + "=2"])
        return docker(
            "run", "--rm", *limits, "-v", f"{data_dir}:/data",
            "-v", f"{ROOT / 'profiles'}:/profiles:ro", image,
            name, *map(mounted, arguments),
        )

    graph, amenities = prepare_overlapping_sources(data_dir, tool)
    roads = ElementTree.fromstring(tool("osmium", "cat", graph.parent / "roads.osm.pbf", "-f", "osm"))

    name = "pm3-routing-test-" + uuid4().hex[:12]
    try:
        docker(
            "run", "--rm", "-d", "--name", name, "-p", "127.0.0.1::5000",
            "-v", f"{data_dir}:/data:ro", image, "osrm-routed", "--algorithm", "mld",
            "--threads", "2",
            "/data/" + graph.relative_to(data_dir).as_posix(),
        )
        port = docker("port", name, "5000/tcp").rsplit(":", 1)[1]
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 30
        while True:
            try:
                with urlopen(base + "/nearest/v1/driving/8,47", timeout=1) as response:
                    if json.load(response)["code"] == "Ok":
                        break
            except (OSError, URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("OSRM did not become ready: " + docker("logs", name))
                time.sleep(0.1)
        yield base, json.loads(amenities.read_text(encoding="utf-8")), roads
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=20)


def route(base, origin, destination):
    query = urlencode({"overview": "full", "geometries": "geojson", "radiuses": "10;10"})
    coordinates = ";".join(f"{lon},{lat}" for lon, lat in (origin, destination))
    try:
        response = urlopen(f"{base}/route/v1/driving/{coordinates}?{query}", timeout=10)
    except HTTPError as error:
        if error.code != 400:
            error.close()
            raise
        response = error  # OSRM uses HTTP 400 for expected NoRoute/NoSegment JSON.
    with response:
        return json.load(response)


def test_fastest_public_route_and_amenity_export(prepared_router):
    base, snapshot, roads = prepared_router
    for kind in ("node", "way", "relation"):
        identifiers = [item.attrib["id"] for item in roads.findall(kind)]
        assert len(identifiers) == len(set(identifiers))
    result = route(base, (8, 47), (8.01, 47))
    assert result["code"] == "Ok"
    fastest = result["routes"][0]
    assert fastest["weight_name"] == "duration"
    assert fastest["distance"] > 2500  # Longer than the ~760 m direct road.
    assert fastest["duration"] < 300  # The direct 5 km/h road needs >600 s.
    assert [8, 47.01] in fastest["geometry"]["coordinates"]
    assert [8.01, 47.01] in fastest["geometry"]["coordinates"]
    assert [node["id"] for node in snapshot["nodes"]] == ["701"]
    node_ids = {node.attrib["id"] for node in roads.findall("node")}
    way_ids = {way.attrib["id"] for way in roads.findall("way")}
    assert {str(identifier) for identifier in range(1001, 1009)}.isdisjoint(node_ids)
    assert {"701", "702", "7", "9"}.isdisjoint(node_ids)
    assert {"500", "501", "104", "106"}.isdisjoint(way_ids)
    road_node = roads.find("node[@id='3']")
    assert road_node is not None
    assert {tag.attrib["k"]: tag.attrib["v"] for tag in road_node.findall("tag")} == {
        "barrier": "cattle_grid", "access": "yes",
    }


def test_one_way_turn_restriction_and_disconnected_components(prepared_router):
    base, _, roads = prepared_router
    assert {relation.attrib["id"] for relation in roads.findall("relation")} == {"400"}
    restriction = roads.find("relation[@id='400']")
    assert {tag.attrib["k"]: tag.attrib["v"] for tag in restriction.findall("tag")} == {
        "type": "restriction", "restriction:motorcar": "no_straight_on",
    }
    assert [(member.attrib["type"], member.attrib["ref"], member.attrib["role"])
            for member in restriction.findall("member")] == [
        ("way", "300", "from"), ("node", "22", "via"), ("way", "301", "to"),
    ]
    forward = route(base, (8.03, 47), (8.04, 47))["routes"][0]
    reverse = route(base, (8.04, 47), (8.03, 47))["routes"][0]
    assert reverse["distance"] > forward["distance"] * 3
    restricted = route(base, (8.06, 47), (8.08, 47))["routes"][0]
    assert [8.07, 47.01] in restricted["geometry"]["coordinates"]
    assert [8.08, 47.01] in restricted["geometry"]["coordinates"]
    assert route(base, (8, 47), (8.03, 47))["code"] == "NoRoute"

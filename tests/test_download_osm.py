"""Offline checks for Overpass downloads and reproducible road preparation."""

from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs
from unittest.mock import Mock, patch

import pytest

from src import download_osm
from src.import_osm import load_documents


def overpass_response(elements):
    return {"elements": elements}


def charging_node(**changes):
    return {
        "type": "node",
        "id": 123,
        "lat": 47.5,
        "lon": 8.5,
        "tags": {"amenity": "charging_station", "name": "Border charger"},
        **changes,
    }


def response_stream(payload):
    return BytesIO(json.dumps(payload).encode("utf-8"))


def test_download_posts_bounded_node_query_and_preserves_tags():
    node = charging_node(
        tags={
            "amenity": "charging_station",
            "payment:post.ch": "yes",
            "name": "Borne électrique",
            "id": "tag id",
            "lat": "tag latitude",
            "lon": "tag longitude",
        }
    )
    with patch(
        "src.download_osm.urlopen", return_value=response_stream(overpass_response([node]))
    ) as opener:
        snapshot = download_osm.download_snapshot()

    request = opener.call_args.args[0]
    assert request.full_url == download_osm.OVERPASS_URL
    assert request.get_method() == "POST"
    query = parse_qs(request.data.decode())["data"][0]
    assert query == (
        '[out:json][timeout:120];node["amenity"="charging_station"]'
        "(45.3,5.5,48.3,11.0);out body;"
    )
    assert opener.call_args.kwargs["timeout"] == 150
    assert request.get_header("User-agent")
    assert snapshot == {
        "nodes": [
            {
                "amenity": "charging_station",
                "payment:post.ch": "yes",
                "name": "Borne électrique",
                "id": "123",
                "lat": 47.5,
                "lon": 8.5,
            }
        ]
    }
    assert node["tags"]["id"] == "tag id"


@pytest.mark.parametrize(
    "bbox",
    [
        (45, 5, 45, 11),
        (45, 11, 48, 5),
        (-91, 5, 48, 11),
        (45, -181, 48, 11),
        (45, 5, 91, 11),
        (45, 5, 48, 181),
        (45, 5, float("nan"), 11),
        (45, 5, 48, float("inf")),
        (45, 5, 48),
    ],
)
def test_invalid_bbox_never_calls_overpass(bbox):
    with patch("src.download_osm.urlopen") as opener:
        with pytest.raises(ValueError):
            download_osm.download_snapshot(bbox)
    opener.assert_not_called()


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"remark": "runtime error: timeout", "elements": []}, "Overpass reported an error"),
        ({}, "'elements' array"),
        ({"elements": {}}, "'elements' array"),
        ({"elements": [{"type": "way"}]}, "not a node"),
        ({"elements": [None]}, "not a node"),
        (overpass_response([charging_node(id=None)]), "no valid id"),
        (overpass_response([charging_node(tags=None)]), "missing tags"),
        (
            overpass_response([{key: value for key, value in charging_node().items() if key != "lat"}]),
            "missing coordinates",
        ),
    ],
)
def test_overpass_error_or_malformed_output_is_rejected(payload, message):
    with patch("src.download_osm.urlopen", return_value=response_stream(payload)):
        with pytest.raises(ValueError, match=message):
            download_osm.download_snapshot()


def test_cli_writes_import_ready_json_and_creates_parent_directory(tmp_path):
    destination = tmp_path / "data" / "charging-region.json"
    with patch(
        "src.download_osm.urlopen",
        return_value=response_stream(overpass_response([charging_node()])),
    ):
        assert download_osm.main([str(destination)]) == 0

    assert load_documents(destination) == [
        {
            "_id": "123",
            "lat": 47.5,
            "lon": 8.5,
            "tags": {"amenity": "charging_station", "name": "Border charger"},
        }
    ]
    assert list(destination.parent.iterdir()) == [destination]


@pytest.mark.parametrize("failure", ["network", "invalid_snapshot"])
def test_failed_cli_preserves_existing_output_and_cleans_temporary_files(tmp_path, failure):
    destination = tmp_path / "charging-region.json"
    original = '{"nodes": []}'
    destination.write_text(original, encoding="utf-8")
    if failure == "network":
        mock_options = {"side_effect": URLError("server unavailable")}
    else:
        mock_options = {
            "return_value": response_stream(overpass_response([charging_node(lat=100)]))
        }
    with patch("src.download_osm.urlopen", **mock_options):
        assert download_osm.main([str(destination)]) == 1

    assert destination.read_text(encoding="utf-8") == original
    assert list(tmp_path.iterdir()) == [destination]


def test_outer_bbox_uses_a_fraction_of_each_dimension_and_validates_padding():
    assert download_osm.outer_bbox() == pytest.approx((45, 4.95, 48.6, 11.55))
    assert download_osm.outer_bbox((46, 7, 48, 8), 0.2) == pytest.approx((45.6, 6.8, 48.4, 8.2))
    for padding in (0, -0.1, True, float("nan")):
        with pytest.raises(ValueError):
            download_osm.outer_bbox(padding=padding)
    with pytest.raises(ValueError):
        download_osm.outer_bbox((89, 7, 90, 8))


def extract_feature(identifier, parent, bounds, country=False):
    west, south, east, north = bounds
    properties = {
        "id": identifier, "parent": parent,
        "urls": {"pbf": f"https://download.geofabrik.de/europe/{identifier}-latest.osm.pbf"},
    }
    if country:
        properties["iso3166-1:alpha2"] = ["XX"]
    return {"type": "Feature", "properties": properties, "geometry": {
        "type": "Polygon", "coordinates": [[[west, south], [east, south],
        [east, north], [west, north], [west, south]]],
    }}


def test_extract_selection_descends_only_when_children_cover_and_ignores_special_regions():
    country = extract_feature("country", "europe", (0, 0, 4, 4), country=True)
    left = extract_feature("left", "country", (0, 0, 2, 4))
    right = extract_feature("right", "country", (2, 0, 4, 4))
    special = extract_feature("alps", "europe", (0, 0, 4, 4))
    index = {"features": [country, left, right, special]}
    selected = download_osm.select_extracts(index, (1, 0.5, 3, 1.5))
    assert [entry["id"] for entry in selected] == ["left"]
    assert [entry["id"] for entry in download_osm.select_extracts(index, (1, 1, 3, 3))] == ["left", "right"]
    index["features"].remove(right)
    assert [entry["id"] for entry in download_osm.select_extracts(index, (1, 1, 3, 3))] == ["country"]
    with pytest.raises(ValueError, match="covered"):
        download_osm.select_extracts(index, (1, 3, 3, 5))


def test_extract_selection_tolerates_tiny_seams_between_child_polygons():
    index = {"features": [
        extract_feature("country", "europe", (0, 0, 4, 4), country=True),
        extract_feature("left", "country", (0, 0, 2 - 4e-6, 4)),
        extract_feature("right", "country", (2 + 4e-6, 0, 4, 4)),
    ]}
    selected = download_osm.select_extracts(index, (1, 1, 3, 3))
    assert [entry["id"] for entry in selected] == ["left", "right"]


def test_dated_sources_retry_a_common_date_and_reject_empty_checksums(monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 10, 24, tzinfo=timezone.utc)

    monkeypatch.setattr(download_osm, "datetime", FixedDatetime)
    extracts = [{"id": name, "url": f"https://download.geofabrik.de/europe/{name}-latest.osm.pbf"}
                for name in ("one", "two")]

    def checksum(url):
        if "two-261022" in url:
            raise HTTPError(url, 404, "Snapshot not ready", {}, None)
        return ("a" * 32 + "  snapshot.osm.pbf\n").encode()

    fetch = Mock(side_effect=checksum)
    monkeypatch.setattr(download_osm, "fetch_bytes", fetch)
    sources = download_osm.dated_sources(extracts)
    assert len(sources) == 2
    assert all(source["url"].endswith("-261021.osm.pbf") for source in sources)
    assert fetch.call_count == 4
    fetch.side_effect = None
    fetch.return_value = b""
    with pytest.raises(ValueError, match="Invalid checksum"):
        download_osm.dated_sources(extracts, "2026-10-22")


def test_download_file_checks_cache_and_publishes_only_verified_content(monkeypatch, tmp_path):
    good = b"verified PBF bytes"
    checksum = hashlib.md5(good).hexdigest()
    path = tmp_path / "snapshot.osm.pbf"
    path.write_bytes(good)
    opener = Mock()
    monkeypatch.setattr(download_osm, "urlopen", opener)
    download_osm.download_file("https://example.test/data", path, checksum)
    opener.assert_not_called()

    def stream(content):
        response = BytesIO(content)
        response.headers = {"Content-Length": str(len(content))}
        return response

    path.write_bytes(b"old cache")
    opener.return_value = stream(b"truncated")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        download_osm.download_file("https://example.test/data", path, checksum)
    assert path.read_bytes() == b"old cache"
    assert not path.with_suffix(".pbf.part").exists()
    opener.return_value = stream(good)
    download_osm.download_file("https://example.test/data", path, checksum)
    assert path.read_bytes() == good
    assert not path.with_suffix(".pbf.part").exists()


def test_verified_download_skips_hash_until_changed_or_full_check_requested(monkeypatch, tmp_path):
    path = tmp_path / "source.osm.pbf"
    path.write_bytes(b"good")
    checksum = hashlib.md5(b"good").hexdigest()
    digest = Mock(wraps=download_osm.file_digest)
    monkeypatch.setattr(download_osm, "file_digest", digest)
    assert download_osm.verified_file(path, checksum)
    digest.reset_mock()
    assert download_osm.verified_file(path, checksum)
    digest.assert_not_called()
    assert download_osm.verified_file(path, checksum, force=True)
    assert digest.call_count == 1
    download_osm.verified_record_path(path).write_text("{broken")
    assert download_osm.verified_file(path, checksum)
    assert digest.call_count == 2
    old = path.stat()
    path.write_bytes(b"evil")  # Same size and restored mtime; ctime still changes on POSIX.
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert not download_osm.verified_file(path, checksum, force=os.name == "nt")
    assert digest.call_count == 3


def test_verification_rejects_a_file_modified_while_hashing(monkeypatch, tmp_path):
    path = tmp_path / "source.osm.pbf"
    path.write_bytes(b"good")
    checksum = hashlib.md5(b"good").hexdigest()

    def changed(*_):
        path.write_bytes(b"changed during verification")
        return checksum

    monkeypatch.setattr(download_osm, "file_digest", changed)
    with pytest.raises(ValueError, match="changed during verification"):
        download_osm.verified_file(path, checksum)
    assert not download_osm.verified_record_path(path).exists()


def test_source_selection_survives_a_failed_build_and_changes_only_when_requested(monkeypatch, tmp_path):
    sources = [{"id": "one", "url": "https://download.geofabrik.de/europe/one-261022.osm.pbf",
                "md5": "a" * 32}]
    fetch = Mock(return_value=b"{}")
    dated = Mock(return_value=sources)
    monkeypatch.setattr(download_osm, "fetch_bytes", fetch)
    monkeypatch.setattr(download_osm, "select_extracts", Mock(return_value=[]))
    monkeypatch.setattr(download_osm, "dated_sources", dated)
    bounds = download_osm.outer_bbox()
    assert download_osm.resolve_sources(tmp_path, bounds) == sources
    assert not (tmp_path / "routing" / "manifest.json").exists()

    # No completed build is needed to keep the chosen date on a later retry.
    fetch.reset_mock()
    dated.reset_mock()
    assert download_osm.resolve_sources(tmp_path, bounds) == sources
    fetch.assert_not_called()
    dated.assert_not_called()
    download_osm.resolve_sources(tmp_path, bounds, refresh=True)
    assert dated.call_count == 1
    download_osm.resolve_sources(tmp_path, download_osm.outer_bbox((46, 7, 48, 8)))
    assert dated.call_count == 2
    download_osm.resolve_sources(tmp_path, bounds, snapshot_date="2026-10-21")
    assert dated.call_args.args[1] == "2026-10-21"


def test_source_selection_adopts_a_complete_older_download_set(monkeypatch, tmp_path):
    extracts = [{"id": name, "url": f"https://download.geofabrik.de/europe/{name}-latest.osm.pbf"}
                for name in ("one", "two")]
    cache = tmp_path / "sources"
    cache.mkdir()
    for filename in ("one-261022.osm.pbf", "two-261022.osm.pbf", "one-261023.osm.pbf"):
        (cache / filename).write_bytes(b"cached extract")
    monkeypatch.setattr(download_osm, "fetch_bytes", Mock(return_value=b"{}"))
    monkeypatch.setattr(download_osm, "select_extracts", Mock(return_value=extracts))
    dated = Mock(return_value=[{"id": "one", "url": "cached", "md5": "a" * 32}])
    monkeypatch.setattr(download_osm, "dated_sources", dated)
    download_osm.resolve_sources(tmp_path, download_osm.outer_bbox())
    dated.assert_called_once_with(extracts, "2026-10-22")


@pytest.fixture
def preparation(monkeypatch, tmp_path):
    project = tmp_path / "project"
    (project / "profiles").mkdir(parents=True)
    (project / "profiles" / "car-duration.lua").write_text("-- test profile\n")
    monkeypatch.setattr(download_osm, "PROJECT_ROOT", project)
    source = tmp_path / "fixture.osm.pbf"
    source.write_bytes(b"tiny PBF fixture")

    def run_tool(tool, *args, capture=False):
        if tool == "osmium" and args[0] == "fileinfo":
            assert Path(args[1]).read_bytes() == source.read_bytes()
            return "2026-10-22T20:21:00Z\n"
        if tool == "osmium" and "-o" in args:
            output = Path(args[args.index("-o") + 1])
            if args[0] == "export":
                features = [{"type": "Feature", "id": f"n{identifier}",
                             "geometry": {"type": "Point", "coordinates": [8, lat]},
                             "properties": {"amenity": "cafe", "name.en": "Sample"}}
                            for identifier, lat in ((123, 47), (456, 45.1))]
                output.write_text("\n".join("\x1e" + json.dumps(feature) for feature in features))
            else:
                output.write_bytes(b"prepared OSM")
        if tool == "osrm-extract":
            (Path(args[-1]).parent / "roads.osrm.nodes").write_bytes(b"nodes")
        elif tool == "osrm-partition":
            Path(str(args[0]) + ".partition").write_bytes(b"partition")
        elif tool == "osrm-customize":
            Path(str(args[0]) + ".cell_metrics").write_bytes(b"metrics")
        return ""

    return tmp_path / "data", source, Mock(side_effect=run_tool)


@pytest.mark.parametrize("remote", [False, True])
def test_prepare_pipeline_crops_complete_roads_and_caches_the_graph(monkeypatch, preparation, remote):
    data, source, tool = preparation
    options = {"source_pbf": source}
    if remote:
        options = {"snapshot_date": "2026-10-22"}
        monkeypatch.setattr(download_osm, "fetch_bytes", Mock(return_value=b"{}"))
        monkeypatch.setattr(download_osm, "select_extracts", Mock(return_value=[]))
        monkeypatch.setattr(download_osm, "dated_sources", Mock(return_value=[
            {"id": identifier, "url": f"https://download.geofabrik.de/europe/{identifier}-261022.osm.pbf",
             "md5": hashlib.md5(source.read_bytes()).hexdigest()} for identifier in ("one", "two")
        ]))

        def download(url, path, checksum, verify=False):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source.read_bytes())

        monkeypatch.setattr(download_osm, "download_file", download)
    manifest, graph, amenities = download_osm.prepare_data(data, tool, **options)
    assert manifest["outer_bbox"] == pytest.approx([45, 4.95, 48.6, 11.55])
    assert manifest["dataset"]["amenity_nodes"] == 1
    assert manifest["dataset"]["osm_timestamp"] == "2026-10-22T20:21:00Z"
    assert load_documents(amenities)[0]["tags"] == {"amenity": "cafe", "name.en": "Sample"}
    calls = [call.args for call in tool.call_args_list]
    extract = next(args for args in calls if args[:2] == ("osmium", "extract"))
    assert [
        float(value) for value in extract[extract.index("-b") + 1].split(",")
    ] == pytest.approx([4.95, 45, 11.55, 48.6])
    assert extract[extract.index("-s") + 1] == "smart"
    assert extract[extract.index("-S") + 1] == "types=restriction"
    filters = [args for args in calls if args[:2] == ("osmium", "tags-filter")]
    assert filters[0][3:6] == ("w/highway", "r/type=restriction", "n/amenity")
    source_filters = [args for args in filters if args[3:6] == download_osm.SOURCE_FILTERS]
    assert len(source_filters) == (2 if remote else 1)
    prepared_inputs = [args[-1].with_name(args[-1].name.replace(".partial.osm.pbf", ".osm.pbf"))
                       for args in source_filters]
    if remote:
        merge = next(args for args in calls if args[:2] == ("osmium", "merge"))
        assert all(path in merge for path in prepared_inputs)
        assert all(calls.index(args) < calls.index(merge) for args in source_filters)
        assert extract[2] == merge[-1]
    else:
        assert extract[2] == prepared_inputs[0]
    assert filters[-1][3:5] == ("w/highway", "r/type=restriction")
    assert all("-R" not in args and "-t" not in args for args in filters)
    assert ("osmium", "check-refs", "-r", filters[-1][-1]) in calls
    assert next(args[-1] for args in calls if args[0] == "osrm-extract") == filters[-1][-1]
    assert any(args[:2] == ("osmium", "merge") for args in calls) is remote
    assert [args[0] for args in calls if args[0].startswith("osrm-")] == [
        "osrm-extract", "osrm-partition", "osrm-customize",
    ]
    assert all((graph.parent / name).stat().st_size for name in manifest["graph_files"])
    tool.reset_mock()
    assert download_osm.prepare_data(data, tool, **options) == (manifest, graph, amenities)
    tool.assert_not_called()


@pytest.mark.parametrize("damage", ["missing_graph", "empty_graph", "invalid_manifest", "missing_roads"])
def test_prepare_rebuilds_missing_or_invalid_cache(preparation, damage):
    data, source, tool = preparation
    _, graph, _ = download_osm.prepare_data(data, tool, source_pbf=source)
    metrics = Path(str(graph) + ".cell_metrics")
    if damage == "missing_graph":
        metrics.unlink()
    elif damage == "empty_graph":
        metrics.write_bytes(b"")
    elif damage == "missing_roads":
        (graph.parent / "roads.osm.pbf").unlink()
    else:
        (data / "routing" / "manifest.json").write_text("{invalid")
    tool.reset_mock()
    manifest, graph, _ = download_osm.prepare_data(data, tool, source_pbf=source)
    assert tool.called
    assert Path(str(graph) + ".cell_metrics").read_bytes() == b"metrics"
    assert json.loads((data / "routing" / "manifest.json").read_text()) == manifest


def test_prepare_repairs_corrupt_local_source_cache(preparation):
    data, source, tool = preparation
    _, graph, _ = download_osm.prepare_data(data, tool, source_pbf=source)
    cached = next((data / "sources").glob("*.osm.pbf"))
    cached.write_bytes(b"damaged")
    Path(str(graph) + ".cell_metrics").unlink()
    download_osm.prepare_data(data, tool, source_pbf=source)
    assert cached.read_bytes() == source.read_bytes()
    assert not list(cached.parent.glob("*.part"))


@pytest.mark.parametrize("snapshot_date, recovery", [(None, "--refresh"), ("2026-10-22", "--snapshot-date")])
def test_expired_uncached_download_explains_how_to_retry(monkeypatch, preparation, snapshot_date, recovery):
    data, _, tool = preparation
    url = "https://download.geofabrik.de/europe/one-261022.osm.pbf"
    monkeypatch.setattr(download_osm, "resolve_sources", Mock(return_value=[
        {"id": "one", "url": url, "md5": "a" * 32},
    ]))
    monkeypatch.setattr(download_osm, "download_file", Mock(side_effect=HTTPError(url, 404, "Gone", {}, None)))
    with pytest.raises(ValueError, match=recovery):
        download_osm.prepare_data(data, tool, snapshot_date=snapshot_date)
    tool.assert_not_called()


def test_failed_preparation_preserves_last_published_build(preparation):
    data, source, tool = preparation
    _, graph, amenities = download_osm.prepare_data(data, tool, source_pbf=source)
    manifest_path = data / "routing" / "manifest.json"
    original = manifest_path.read_bytes()
    normal_tool = tool.side_effect

    def fail(tool, *args, **kwargs):
        if tool == "osrm-customize":
            raise RuntimeError("Preparation failed")
        return normal_tool(tool, *args, **kwargs)

    tool.side_effect = fail
    with pytest.raises(RuntimeError, match="Preparation failed"):
        download_osm.prepare_data(data, tool, source_pbf=source, refresh=True)
    assert manifest_path.read_bytes() == original
    assert Path(str(graph) + ".cell_metrics").read_bytes() == b"metrics"
    assert amenities.is_file()
    assert not list((data / "routing" / "builds").glob("*.building"))


@pytest.mark.parametrize("damage", [None, "marker", "output"])
def test_retry_reuses_completed_filters_and_headers_but_rebuilds_invalid_cache(preparation, damage):
    data, source, tool = preparation
    normal_tool = tool.side_effect

    def fail(tool, *args, **kwargs):
        if tool == "osrm-extract":
            raise RuntimeError("Interrupted before building graph")
        return normal_tool(tool, *args, **kwargs)

    tool.side_effect = fail
    with pytest.raises(RuntimeError, match="Interrupted"):
        download_osm.prepare_data(data, tool, source_pbf=source)
    filtered_dir = data / "routing" / "filtered"
    assert len(list(filtered_dir.glob("*.osm.pbf"))) == 1
    if damage == "marker":
        next(filtered_dir.glob("*.complete.json")).unlink()
    elif damage == "output":
        next(filtered_dir.glob("*.osm.pbf")).write_bytes(b"damaged")
    tool.reset_mock()
    tool.side_effect = normal_tool
    download_osm.prepare_data(data, tool, source_pbf=source)
    calls = [call.args for call in tool.call_args_list]
    assert not any(args[:2] == ("osmium", "fileinfo") for args in calls)
    assert any(args[3:6] == download_osm.SOURCE_FILTERS for args in calls) is (damage is not None)


def test_full_verification_checks_sources_even_when_graph_is_cached(monkeypatch, preparation):
    data, source, tool = preparation
    original = download_osm.prepare_data(data, tool, source_pbf=source)
    tool.reset_mock()
    digest = Mock(wraps=download_osm.file_digest)
    monkeypatch.setattr(download_osm, "file_digest", digest)
    assert download_osm.prepare_data(data, tool, source_pbf=source, verify_data=True) == original
    cached = next((data / "sources").glob("*.osm.pbf"))
    assert any(call.args == (cached, "md5") for call in digest.call_args_list)
    assert [call.args[:2] for call in tool.call_args_list] == [("osmium", "fileinfo")]


def test_failed_manifest_publication_keeps_previous_completed_graph(monkeypatch, preparation):
    data, source, tool = preparation
    previous, graph, _ = download_osm.prepare_data(data, tool, source_pbf=source)
    write = download_osm.write_json

    def fail_manifest(path, value):
        if Path(path).name == "manifest.json":
            raise OSError("Publication interrupted")
        return write(path, value)

    monkeypatch.setattr(download_osm, "write_json", fail_manifest)
    with pytest.raises(OSError, match="Publication interrupted"):
        download_osm.prepare_data(data, tool, source_pbf=source, refresh=True)
    assert json.loads((data / "routing" / "manifest.json").read_text()) == previous
    assert Path(str(graph) + ".cell_metrics").is_file()


def test_failed_tool_cleanup_preserves_possible_writer_files_until_next_recovery(preparation):
    data, source, tool = preparation
    normal_tool = tool.side_effect

    class CleanupIncomplete(RuntimeError):
        preserve_working_files = True

    def fail(tool, *args, **kwargs):
        result = normal_tool(tool, *args, **kwargs)
        if args[2:5] == download_osm.SOURCE_FILTERS:
            raise CleanupIncomplete("Writer could not stop")
        return result

    tool.side_effect = fail
    with pytest.raises(CleanupIncomplete):
        download_osm.prepare_data(data, tool, source_pbf=source)
    assert list((data / "routing" / "filtered").glob("*.partial.osm.pbf"))
    assert list((data / "routing" / "builds").glob("*.building"))
    tool.side_effect = normal_tool
    download_osm.prepare_data(data, tool, source_pbf=source)
    assert not list((data / "routing" / "filtered").glob("*.partial.osm.pbf"))
    assert not list((data / "routing" / "builds").glob("*.building"))
    assert list((data / "sources").glob("*.osm.pbf"))

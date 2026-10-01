"""Offline checks for the manual regional Overpass downloader."""

from io import BytesIO
import json
from urllib.error import URLError
from urllib.parse import parse_qs
from unittest.mock import patch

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

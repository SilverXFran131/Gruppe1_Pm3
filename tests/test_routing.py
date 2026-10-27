"""Routing contracts tested against isolated HTTP responses, without road downloads."""

from copy import deepcopy
from io import BytesIO
import json
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from src.app import create_app
import src.routing as routing


POINTS = {"origin": {"lat": 47, "lon": 8}, "destination": {"lat": 47.1, "lon": 8.1}}
ROUTE = {
    "code": "Ok",
    "routes": [{
        "geometry": {"type": "LineString", "coordinates": [[8.0001, 47], [8.1, 47.1]]},
        "distance": 1200.5, "duration": 130.2,
    }],
    "waypoints": [{"location": [8.0001, 47], "distance": 7.6},
                  {"location": [8.1, 47.1], "distance": 0}],
}


def mock_http(monkeypatch, data):
    opener = Mock(side_effect=lambda *args, **kwargs: BytesIO(json.dumps(data).encode()))
    monkeypatch.setattr(routing, "urlopen", opener)
    return opener


def test_route_uses_lon_lat_radius_and_preserves_totals_and_snaps(monkeypatch):
    opener = mock_http(monkeypatch, ROUTE)
    result = routing.RoutingService().route(POINTS)

    request = opener.call_args.args[0]
    url = urlsplit(request.full_url)
    assert url.path == "/route/v1/driving/8.0,47.0;8.1,47.1"
    assert parse_qs(url.query) == {
        "geometries": ["geojson"], "overview": ["full"], "steps": ["false"],
        "alternatives": ["false"], "radiuses": ["250;250"],
    }
    assert opener.call_args.kwargs["timeout"] == 5
    assert result["geometry"] == ROUTE["routes"][0]["geometry"]
    assert result["distance_m"] == 1200.5
    assert result["duration_s"] == 130.2
    assert result["origin"] == {
        "requested": POINTS["origin"], "snapped": {"lat": 47, "lon": 8.0001},
        "snap_distance_m": 7.6,
    }
    assert result["dataset"] == {}


@pytest.mark.parametrize(("point", "status", "code"), [
    ({"lat": True, "lon": 8}, 400, "invalid_request"),
    ({"lat": "47", "lon": 8}, 400, "invalid_request"),
    ({"lat": float("nan"), "lon": 8}, 400, "invalid_request"),
    ({"lat": 91, "lon": 8}, 400, "invalid_request"),
    ({"lat": 44, "lon": 8}, 422, "outside_region"),
])
def test_invalid_inputs_never_call_osrm(monkeypatch, point, status, code):
    opener = mock_http(monkeypatch, ROUTE)
    with pytest.raises(routing.RoutingError) as caught:
        routing.RoutingService().route({**POINTS, "origin": point})
    assert (caught.value.status, caught.value.code) == (status, code)
    opener.assert_not_called()


@pytest.mark.parametrize("code", ["NoSegment", "NoRoute"])
def test_osrm_expected_failures_are_422(monkeypatch, code):
    if code == "NoSegment":
        failure = HTTPError("http://localhost", 400, "Bad Request", {},
                            BytesIO(json.dumps({"code": code}).encode()))
        monkeypatch.setattr(routing, "urlopen", Mock(side_effect=failure))
    else:
        mock_http(monkeypatch, {"code": code})
    with pytest.raises(routing.RoutingError) as caught:
        routing.RoutingService().route(POINTS)
    assert caught.value.status == 422
    assert caught.value.code == {"NoSegment": "no_segment", "NoRoute": "no_route"}[code]


@pytest.mark.parametrize(("field", "value"), [
    ("distance", -1), ("duration", float("inf")), ("duration", True),
    ("geometry", {"type": "LineString", "coordinates": [[8, 47], [8, 100]]}),
    ("geometry", {"type": "Point", "coordinates": [8, 47]}),
])
def test_malformed_route_is_unavailable(monkeypatch, field, value):
    data = deepcopy(ROUTE)
    data["routes"][0][field] = value
    mock_http(monkeypatch, data)
    with pytest.raises(routing.RoutingError) as caught:
        routing.RoutingService().route(POINTS)
    assert (caught.value.status, caught.value.code) == (503, "routing_unavailable")


def test_missing_waypoint_and_excessive_snap_are_rejected(monkeypatch):
    data = deepcopy(ROUTE)
    data["waypoints"][0]["distance"] = 251
    mock_http(monkeypatch, data)
    service = routing.RoutingService()
    with pytest.raises(routing.RoutingError, match="250 metres") as caught:
        service.route(POINTS)
    assert caught.value.code == "no_segment"
    data["waypoints"] = []
    with pytest.raises(routing.RoutingError) as caught:
        service.route(POINTS)
    assert caught.value.code == "routing_unavailable"


@pytest.mark.parametrize("failure", [URLError("offline"), TimeoutError("timeout")])
def test_transport_errors_are_unavailable_for_both_services(monkeypatch, failure):
    monkeypatch.setattr(routing, "urlopen", Mock(side_effect=failure))
    service = routing.RoutingService()
    for call, code in [(lambda: service.route(POINTS), "routing_unavailable"),
                       (lambda: service.geocode("Bahnhofstrasse 1 Zürich"), "geocoding_unavailable")]:
        with pytest.raises(routing.RoutingError) as caught:
            call()
        assert (caught.value.status, caught.value.code) == (503, code)


@pytest.mark.parametrize("body", [b"<html>Service unavailable</html>", b"[]"])
def test_invalid_json_response_is_unavailable(monkeypatch, body):
    monkeypatch.setattr(routing, "urlopen", Mock(return_value=BytesIO(body)))
    with pytest.raises(routing.RoutingError) as caught:
        routing.RoutingService().route(POINTS)
    assert caught.value.code == "routing_unavailable"


def test_geocode_is_address_only_plain_text_and_cached(monkeypatch):
    data = {"results": [
        {"attrs": {"origin": "gazetteer", "label": "Town", "lat": 47, "lon": 8}},
        {"attrs": {"origin": "address", "label": "<b>Bahnhofstrasse</b> 1 &amp; 3, Zürich",
                   "lat": 47.37, "lon": 8.54}},
    ]}
    opener = mock_http(monkeypatch, data)
    service = routing.RoutingService()
    result = service.geocode("  Bahnhofstrasse  1 Zürich ")
    assert result == {"results": [{"label": "Bahnhofstrasse 1 & 3, Zürich", "lat": 47.37, "lon": 8.54}]}
    parameters = parse_qs(urlsplit(opener.call_args.args[0].full_url).query)
    assert parameters == {
        "type": ["locations"], "origins": ["address"], "sr": ["4326"],
        "limit": ["5"], "searchText": ["Bahnhofstrasse 1 Zürich"],
    }
    result["results"][0]["label"] = "changed by caller"
    assert service.geocode("Bahnhofstrasse 1 Zürich")["results"][0]["label"].startswith("Bahnhofstrasse")
    assert opener.call_count == 1


def test_geocode_cache_is_bounded_and_expires(monkeypatch):
    opener = mock_http(monkeypatch, {"results": []})
    monkeypatch.setattr(routing, "GEOCODE_CACHE_SIZE", 2)
    clock = Mock(return_value=0)
    monkeypatch.setattr(routing, "monotonic", clock)
    service = routing.RoutingService()
    for query in ("a", "b", "c", "a"):
        assert service.geocode(query) == {"results": []}
    assert opener.call_count == 4
    assert len(service._cache) == 2
    clock.return_value = routing.GEOCODE_CACHE_TTL_S + 1
    service.geocode("a")
    assert opener.call_count == 5


def test_geocode_rejects_invalid_query_and_invalid_provider_coordinates(monkeypatch):
    opener = mock_http(monkeypatch, {"results": [{"attrs": {
        "origin": "address", "label": "Address", "lat": 400, "lon": 8,
    }}]})
    service = routing.RoutingService()
    for query in ("", "a " * 11, "a" * 201):
        with pytest.raises(routing.RoutingError) as caught:
            service.geocode(query)
        assert caught.value.status == 400
    opener.assert_not_called()
    with pytest.raises(routing.RoutingError) as caught:
        service.geocode("Address")
    assert (caught.value.status, caught.value.code) == (503, "geocoding_unavailable")


def test_flask_endpoints_and_manifest_metadata(monkeypatch, tmp_path):
    manifest = tmp_path / "manifest.json"
    metadata = {"engine": "OSRM", "osm_timestamp": "2026-10-23T00:00:00Z"}
    manifest.write_text(json.dumps({
        "bbox": [46, 7, 48, 9], "padding": 0.2, "dataset": metadata, "build_key": "private detail",
    }))
    app = create_app({"TESTING": True, "ROUTING_MANIFEST": manifest})
    client = app.test_client()
    info = client.get("/api/routing-info")
    assert info.status_code == 200
    assert info.json == {
        "bbox": [46, 7, 48, 9], "outer_bbox": [45.6, 6.6, 48.4, 9.4],
        "max_snap_distance_m": 250, "dataset": metadata,
    }
    configured = create_app({
        "ROUTING_MANIFEST": manifest, "ROUTING_BBOX": [46.5, 7.5, 47.5, 8.5],
        "ROUTING_PADDING": 0.1,
    }).test_client().get("/api/routing-info").json
    assert configured["bbox"] == [46.5, 7.5, 47.5, 8.5]
    assert configured["outer_bbox"] == [46.4, 7.4, 47.6, 8.6]
    mock_http(monkeypatch, ROUTE)
    response = client.post("/api/routes", json=POINTS)
    assert response.status_code == 200
    assert response.json["dataset"] == metadata
    assert response.json["duration_s"] == 130.2
    for kwargs in ({"json": {"origin": POINTS["origin"]}},
                   {"data": "{broken", "content_type": "application/json"}):
        response = client.post("/api/routes", **kwargs)
        assert response.status_code == 400
        assert response.json["code"] == "invalid_request"
    mock_http(monkeypatch, {"results": []})
    assert client.get("/api/geocode?q=Unknown").json == {"results": []}
    response = client.get("/api/geocode")
    assert response.status_code == 400
    assert set(response.json) == {"error", "code"}

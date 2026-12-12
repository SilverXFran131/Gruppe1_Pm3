"""Scoped statistics at real canton borders and along a synthetic bent route."""

from unittest.mock import Mock

import pytest
from pymongo.errors import PyMongoError

from src.app import create_app
from src import statistics as stats


def point(node_id, amenity, lon, lat, **tags):
    return {"_id": node_id, "lon": lon, "lat": lat, "tags": {"amenity": amenity, **tags}}


class Points:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, projection=None):
        kinds = query["tags.amenity"]
        for doc in self.docs:
            tags = doc["tags"]
            if isinstance(kinds, dict):
                if tags["amenity"] not in kinds["$in"]:
                    continue
            elif tags["amenity"] != kinds:
                continue
            if any(tags.get(field[5:]) == query[field]["$ne"] for field in
                   ("tags.motorcar", "tags.motor_vehicle") if field in query):
                continue
            if all(query[key]["$gte"] <= doc[key] <= query[key]["$lte"] for key in ("lon", "lat") if key in query):
                yield doc

    def find_one(self, query):
        assert {k: v for k, v in query.items() if k != "_id"} == stats.STATION_QUERY
        return next((doc for doc in self.docs if doc["_id"] == query["_id"] and
                     doc["tags"]["amenity"] == "charging_station"), None)


@pytest.fixture
def client():
    app = create_app({"TESTING": True})
    return app.test_client()


@pytest.fixture
def data(monkeypatch):
    points = Points([
        point("zh", "charging_station", 8.54, 47.375, capacity="4",
              **{"socket:type2": "2", "socket:type2:output": "22 kW", "name.fr": "Une borne",
                 "socket:type2_combo": "yes", "socket:type2_combo:output": "80 kW;150 kW"}),
        point("bicycle", "charging_station", 8.54, 47.375, motor_vehicle="no"),
        point("park", "parking", 8.542, 47.376),
        point("one", "toilets", 8.541, 47.375, wheelchair="yes"),
        point("two", "toilets", 8.543, 47.375),
        point("outside_radius", "cafe", 8.546, 47.379),
        point("second", "charging_station", 8.57, 47.375, **{"socket:type2": "1"}),
        point("ge", "charging_station", 6.15, 46.2),
        # German enclave within the country's bounding rectangle.
        point("de", "charging_station", 8.691, 47.696),
        point("de-toilet", "toilets", 8.691, 47.696),
    ])
    monkeypatch.setattr(stats, "get_collection", lambda: points)
    return points


def test_national_canton_and_station_neighbourhoods(client, data):
    swiss = client.post("/api/statistics", json={}).get_json()
    assert swiss["scope"] == "switzerland" and swiss["canton"] is None
    assert "route_access" not in swiss
    assert swiss["stations"] == 3
    assert swiss["amenities"]["toilets"] == 2
    assert swiss["capacity"] == 4 and swiss["capacity_known"] == 1
    assert swiss["max_power_kw"] == 150 and swiss["power_known"] == 1
    assert swiss["connectors"] == {"type2": 2, "type2_combo": 1}

    canton = client.post("/api/statistics", json={"location": {"lon": 8.54, "lat": 47.375}}).get_json()
    assert canton["scope"] == "canton" and canton["canton"] == "ZH"
    assert canton["stations"] == 2
    assert canton["distance_bands"] == [1, 1, 0, 0, 0]

    selected = client.get("/api/stations/zh").get_json()
    assert selected["station"]["tags"]["name.fr"] == "Une borne"
    assert selected["max_power_kw"] == 150 and selected["capacity"] == 4
    assert selected["connectors"] == {"type2": 2, "type2_combo": None}
    assert selected["radius_m"] == 500 and selected["amenities"]["toilets"] == 2
    assert selected["amenities"]["cafe"] == 0
    assert [doc["id"] for doc in selected["nearby"]] == ["one", "park"]
    assert selected["nearby"][0]["tags"]["wheelchair"] == "yes"
    assert 72 < selected["nearby"][0]["distance_m"] < 80


def test_route_corridor_follows_line_instead_of_endpoints_or_rectangle(client, data):
    data.docs.extend([
        point("middle", "pharmacy", 8.621, 47.461),
        point("off-road", "pharmacy", 8.62, 47.415),
    ])
    result = client.post("/api/statistics", json={"geometry": {"type": "LineString", "coordinates": [
        [8.54, 47.375], [8.62, 47.46], [8.70, 47.375],
    ]}}).get_json()
    assert result["scope"] == "route" and result["radius_m"] == 1000
    assert result["amenities"]["pharmacy"] == 1
    assert result["stations"] == 1


def test_missing_profile_is_unknown_and_nonpositive_sockets_are_excluded():
    result = stats._charger_profile({
        "socket:chademo:output": "50000 W", "socket:type2:output": "43",
        "socket:type2_combo": "0", "socket:type2_combo:output": "150 kW",
        "socket:type1": "no", "output": "0,12 MW", "capacity": "unspecified",
        "socket:cee_red": "yes",
    })
    assert result == {"connectors": {"chademo": None, "cee_red": None},
                      "capacity": None, "max_power_kw": 120}
    assert stats._charger_profile({}) == {"connectors": {}, "capacity": None, "max_power_kw": None}


@pytest.mark.parametrize("payload", [
    None, [], {"origin": {}}, {"location": None, "geometry": {}},
    {"location": {"lat": False, "lon": 7}},
    {"geometry": {"type": "Polygon", "coordinates": [[8, 47], [8.2, 47.5]]}},
    {"geometry": {"type": "LineString", "coordinates": [[7, 47]]}},
])
def test_invalid_requests(client, payload):
    result = client.post("/api/statistics", json=payload)
    assert result.status_code == 400 and result.get_json()["code"] == "invalid_request"


def test_missing_station_and_non_swiss_address(client, data):
    missing = client.get("/api/stations/no-such-station")
    assert missing.status_code == 404 and missing.get_json()["code"] == "station_not_found"
    foreign = client.post("/api/statistics", json={"location": {"lon": 8.691, "lat": 47.696}})
    assert foreign.status_code == 422 and foreign.get_json()["code"] == "outside_switzerland"


def test_database_errors_do_not_become_zero_counts(client, monkeypatch):
    monkeypatch.setattr(stats, "get_collection", Mock(side_effect=PyMongoError("offline")))
    failed = client.post("/api/statistics", json={})
    assert failed.status_code == 503 and failed.get_json()["code"] == "statistics_unavailable"
    groups = client.get("/api/statistics/cantons")
    assert groups.status_code == 503 and groups.get_json()["code"] == "statistics_unavailable"
    detail = client.get("/api/stations/123")
    assert detail.status_code == 503 and detail.get_json()["code"] == "station_unavailable"


def test_canton_overview_is_local_lightweight_and_cacheable(client):
    response = client.get("/api/cantons")
    assert response.status_code == 200 and response.mimetype == "application/geo+json"
    assert len(response.data) < 150_000
    features = response.get_json()["features"]
    assert len(features) == 26 and len({f["properties"]["canton"] for f in features}) == 26
    for f in features:
        lon, lat = f["properties"]["label"]
        assert stats.shapely.intersects_xy(stats.shape(f["geometry"]), lon, lat)
    assert client.get("/api/cantons", headers={"If-None-Match": response.headers["ETag"]}).status_code == 304


def test_canton_groups_match_national_and_canton_counts_at_borders(client, data):
    border = {"lon": 8.408019, "lat": 47.25042}
    data.docs.extend([
        point("border", "charging_station", **border),
        point("exclave", "charging_station", 6.195, 46.350),  # Céligny (GE), surrounded by Vaud
    ])
    _, polygons = stats._boundaries()
    assert all(stats.shapely.intersects_xy(polygons[code], border["lon"], border["lat"])
               for code in ("AG", "ZH"))
    grouped = client.get("/api/statistics/cantons").get_json()
    national = client.post("/api/statistics", json={}).get_json()
    counts, members = grouped["cantons"], grouped["members"]
    assert len(counts) == len(members) == 26
    assert sum(counts.values()) == national["stations"] == 5
    assert "members" not in national
    assert set(members["GE"]) == {"ge", "exclave"} and members["AG"] == ["border"]
    assert set(members["ZH"]) == {"zh", "second"}
    assert counts["VD"] == 0 and members["VD"] == []
    for code, expected in {"AG": 1, "GE": 2, "ZH": 2}.items():
        anchor = polygons[code].representative_point()
        scoped = client.post("/api/statistics", json={"location": {"lon": anchor.x, "lat": anchor.y}}).get_json()
        assert scoped["stations"] == counts[code] == len(members[code]) == expected
    assert client.post("/api/statistics", json={"location": border}).get_json()["canton"] == "AG"


def test_canton_cache_is_shared_with_national_and_expires(client, data, monkeypatch):
    clock = Mock(return_value=1000)
    monkeypatch.setattr(stats, "monotonic", clock)
    assert client.post("/api/statistics", json={}).get_json()["stations"] == 3
    data.docs.clear()
    assert sum(client.get("/api/statistics/cantons").get_json()["cantons"].values()) == 3
    clock.return_value = 1301
    groups = client.get("/api/statistics/cantons").get_json()
    assert not any(groups["cantons"].values()) and not any(groups["members"].values())
    assert client.post("/api/statistics", json={}).get_json()["stations"] == 0


def test_access_uses_distinct_chargers_and_an_ellipsoidal_500m_limit(client, monkeypatch):
    lon, lat = 8.54, 47.375
    west = stats.GEOD.fwd(lon, lat, 270, 499.99)
    east = stats.GEOD.fwd(lon, lat, 90, 500.01)
    points = Points([
        point("ccs", "charging_station", lon, lat, **{"socket:type2_combo": "yes", "output": "150 kW"}),
        point("type2", "charging_station", lon, lat + 0.02, **{"socket:type2_cable": "2"}),
        point("toilet1", "toilets", *west[:2]), point("toilet2", "toilets", lon, lat),
        point("pharmacy", "pharmacy", *east[:2]),
    ])
    monkeypatch.setattr(stats, "get_collection", lambda: points)
    all_sites = client.post("/api/statistics", json={}).get_json()
    access = all_sites["amenity_access"]
    assert access["radius_m"] == 500 and access["stations_with"]["toilets"] == 1
    assert all_sites["amenities"]["toilets"] == 2 and all_sites["stations"] == 2
    assert access["stations_with"]["pharmacy"] == 0 and all_sites["amenities"]["pharmacy"] == 1

    # Switching filters reuses the same geographic observations. Region-wide
    # facility counts remain meaningful even when there are no matching chargers.
    points.find = Mock(side_effect=AssertionError("Unexpected repeated MongoDB scan"))
    canton = client.post("/api/statistics", json={"location": {"lon": lon, "lat": lat}}).get_json()
    assert canton["amenities"] == all_sites["amenities"] and canton["amenity_access"] == access
    scoped = client.post("/api/statistics", json={"connector": "ccs"}).get_json()
    assert scoped["stations"] == 1 and scoped["amenities"] == all_sites["amenities"]
    assert scoped["amenity_access"]["stations_with"]["toilets"] == 1
    assert client.get("/api/statistics/cantons?connector=ccs").get_json()["members"]["ZH"] == ["ccs"]
    empty = client.post("/api/statistics", json={"connector": "chademo"}).get_json()
    assert empty["stations"] == empty["power_known"] == 0 and empty["amenities"]["toilets"] == 2
    assert not any(empty["amenity_access"]["stations_with"].values())
    assert empty["power_distribution"]["median_kw"] is None


def test_nearby_facility_outside_corridor_counts_for_its_charger(client, monkeypatch):
    lon, lat = 8.54, 47.375
    charger = stats.GEOD.fwd(lon, lat, 0, 900)
    facility = stats.GEOD.fwd(lon, lat, 0, 1300)
    points = Points([point("c", "charging_station", *charger[:2]),
                     point("t", "toilets", *facility[:2])])
    monkeypatch.setattr(stats, "get_collection", lambda: points)
    payload = {"geometry": {"type": "LineString", "coordinates": [[lon-0.01, lat], [lon+0.01, lat]]}}
    route = client.post("/api/statistics", json=payload).get_json()
    assert route["stations"] == 1 and route["amenities"]["toilets"] == 0
    assert route["amenity_access"]["stations_with"]["toilets"] == 1


def test_route_coverage_overlapping_circles_end_gaps_and_filters(client, monkeypatch):
    def coordinates(east, north=0):
        return stats.WGS84.transform(2680000 + east, 1240000 + north)

    points = Points([point(str(east), "charging_station", *coordinates(east),
                           **{"socket:" + socket: "yes"})
                     for east, socket in [(0, "type2"), (3000, "type2_combo"),
                                          (4500, "type2_combo"), (8000, "type2")]])
    monkeypatch.setattr(stats, "get_collection", lambda: points)
    route = {"geometry": {"type": "LineString", "coordinates": [coordinates(0), coordinates(8000)]}}
    all_chargers = client.post("/api/statistics", json=route).get_json()["route_access"]
    assert all_chargers == pytest.approx({"length_m": 8000, "covered_m": 5500,
                                          "longest_uncovered_m": 1500, "radius_m": 1000}, abs=0.05)
    points.find = Mock(side_effect=AssertionError("Unexpected repeated MongoDB scan"))
    for family, covered, longest_gap in [("ccs", 3500, 2500), ("type2", 2000, 6000), ("other", 0, 8000)]:
        result = client.post("/api/statistics", json={**route, "connector": family}).get_json()
        assert result["route_access"]["covered_m"] == pytest.approx(covered, abs=0.05)
        assert result["route_access"]["longest_uncovered_m"] == pytest.approx(longest_gap, abs=0.05)


def test_route_coverage_retraced_road_lateral_distance_and_zero_length(client, monkeypatch):
    def coordinates(east, north=0):
        return stats.WGS84.transform(2680000 + east, 1240000 + north)

    points = Points([point("site", "charging_station", *coordinates(0, 600)),
                     point("outside", "charging_station", *coordinates(1000, 1001))])
    monkeypatch.setattr(stats, "get_collection", lambda: points)
    # At 600 m lateral distance, the 1,000 m circle reaches 800 m along
    # the road. Retracing it counts twice, with a single gap around the turn.
    outward = [coordinates(east) for east in range(0, 3001, 10)]
    route = {"geometry": {"type": "LineString", "coordinates": outward + outward[::-1]}}
    result = client.post("/api/statistics", json=route).get_json()
    assert result["stations"] == 1
    assert result["route_access"] == pytest.approx({"length_m": 6000, "covered_m": 1600,
                                                   "longest_uncovered_m": 4400, "radius_m": 1000}, abs=0.05)
    duplicate = {"geometry": {"type": "LineString", "coordinates": [outward[0], outward[0]]}}
    stationary = client.post("/api/statistics", json=duplicate).get_json()
    assert stationary["route_access"] == {"length_m": 0, "covered_m": 0, "longest_uncovered_m": 0,
                                          "radius_m": 1000}


def test_power_bands_quartiles_and_missing_reports(client, monkeypatch):
    tags = [{"output": "7 kW"}, {"output": "22kW"}, {"socket:type2_combo:output": "50000 W"},
            {"socket:type2_combo:output": "150 kW", "socket:type2:output": "7 kW"}, {"output": "150"}]
    points = Points([point(str(i), "charging_station", 8.54, 47.375, **p) for i, p in enumerate(tags)])
    monkeypatch.setattr(stats, "get_collection", lambda: points)
    scoped = client.post("/api/statistics", json={"location": {"lon": 8.54, "lat": 47.375}}).get_json()
    assert scoped["stations"] == 5 and scoped["power_known"] == 4
    assert scoped["power_distribution"] == {
        "thresholds_kw": [22, 50, 150], "counts": [1, 1, 1, 1],
        "q1_kw": 18.25, "median_kw": 36, "q3_kw": 75,
    }
    # Same canton, different address: charger-to-address distances still change.
    points.find = Mock(side_effect=AssertionError("Unexpected repeated MongoDB scan"))
    elsewhere = client.post("/api/statistics", json={"location": {"lon": 8.55, "lat": 47.415}}).get_json()
    assert scoped["distance_bands"] != elsewhere["distance_bands"]
    assert scoped["power_distribution"] == elsewhere["power_distribution"]


def test_connector_families_and_invalid_filters(client, data):
    from src.connectors import connector_families

    assert connector_families({"socket:type2_cable": "1", "socket:type2_combo:output": "150 kW",
                               "socket:tesla_supercharger_ccs": "yes", "socket:schuko": "yes",
                               "socket:type1": "no", "socket:type1:output": "20 kW"}) == {"type2", "ccs", "other"}
    assert connector_families({"socket:tesla_destination": "yes", "network": "Tesla"}) == {"type2"}
    assert connector_families({"network": "Tesla", "operator": "Tesla Motors"}) == {"unknown"}
    assert connector_families({"socket:nacs": "yes", "socket:tesla_supercharger_ccs": "yes"}) == {"tesla", "ccs"}
    assert connector_families({"socket:type1_combo": "0", "socket:unknown": "yes",
                               "socket:absent:output": "bad"}) == {"unknown"}
    assert connector_families({"socket:chademo": "1", "socket:tesla_supercharger": "yes",
                               "socket:type1": "yes"}) == {"chademo", "tesla", "type1"}
    for bad in ["invalid", None, []]:
        assert client.post("/api/statistics", json={"connector": bad}).status_code == 400
    assert client.get("/api/statistics/cantons?connector=bad").status_code == 400


def test_canton_selection_matches_address_scope_and_reuses_national_sample(client, data):
    national = client.post("/api/statistics", json={}).get_json()
    address = client.post("/api/statistics", json={"location": {"lat": 47.375, "lon": 8.54}}).get_json()
    data.find = Mock(side_effect=AssertionError("Repeated database scan"))
    canton = client.post("/api/statistics", json={"canton": "ZH"}).get_json()
    assert canton == {key: value for key, value in address.items() if key != "distance_bands"}
    geneva = client.post("/api/statistics", json={"canton": "GE"}).get_json()
    assert geneva["stations"] == 1 and geneva["canton"] == "GE"
    assert canton["stations"] + geneva["stations"] == national["stations"]
    filtered = client.post("/api/statistics", json={"canton": "ZH", "connector": "ccs"}).get_json()
    assert filtered["stations"] == 1
    assert filtered["amenities"] == canton["amenities"]
    for payload in ({"canton": "invalid"}, {"canton": []}, {"canton": None},
                    {"canton": "ZH", "location": {"lat": 47.375, "lon": 8.54}}):
        assert client.post("/api/statistics", json=payload).status_code == 400


def test_connector_chart_counts_each_family_once_per_station(client, data):
    data.docs[0]["tags"]["socket:type2_cable"] = "5"
    data.docs[0]["tags"]["socket:tesla_supercharger_ccs"] = "yes"
    result = client.post("/api/statistics", json={}).get_json()
    assert result["connector_families"] == {
        "type2": 2, "ccs": 1, "chademo": 0, "type1": 0, "tesla": 0, "other": 0, "unknown": 1,
    }
    # Multi-family stations contribute once to each family, so these counts
    # form station-family occurrences rather than a partition of all stations.
    assert sum(result["connector_families"].values()) == 4
    assert result["stations"] == 3

"""Exercise the real OSMnx lengths, prepared graph, and public GeoJSON endpoint."""

import json
import shutil
from pathlib import Path

from flask import Flask, jsonify
import pytest

from src.download_osm import _can_prepare_street_analysis
from src.heatmap import _energy_thresholds, heatmap_api
from src.routing import RoutingError
from src.street_graph import INDEX_NAME, prepare_heatmap, valid_index


@pytest.fixture(scope="module")
def index(tmp_path_factory):
    build = tmp_path_factory.mktemp("overlay") / "build"
    build.mkdir()
    road = build / "roads.osm"
    road.write_text("""<osm version="0.6">
      <node id="1" lat="47" lon="8"/>
      <node id="2" lat="47" lon="8.002"/>
      <node id="3" lat="47" lon="8.004"/>
      <node id="4" lat="47" lon="8.006"/>
      <node id="5" lat="47.001" lon="8.004"/>
      <node id="6" lat="47.001" lon="8.006"/>
      <node id="7" lat="47.01" lon="8"/>
      <node id="8" lat="47.01" lon="8.001"/>
      <way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="motorway"/>
        <tag k="oneway" v="yes"/></way>
      <way id="11"><nd ref="2"/><nd ref="3"/><tag k="highway" v="trunk"/>
        <tag k="oneway" v="yes"/></way>
      <way id="12"><nd ref="3"/><nd ref="4"/><tag k="highway" v="primary"/>
        <tag k="oneway" v="yes"/></way>
      <way id="13"><nd ref="5"/><nd ref="6"/><tag k="highway" v="secondary"/></way>
      <way id="14"><nd ref="3"/><nd ref="5"/><tag k="highway" v="service"/>
        <tag k="access" v="private"/></way>
      <way id="15"><nd ref="7"/><nd ref="8"/><tag k="highway" v="residential"/></way></osm>""")
    amenities = build / "amenities.json"
    amenities.write_text(json.dumps({"nodes": [
        {"amenity": "charging_station", "lat": 47, "lon": 8.0035, "socket:type2": 2},
        {"amenity": "charging_station", "lat": 47, "lon": 8.0038, "socket:type2_combo": "yes"},
        {"amenity": "charging_station", "lat": 47.001, "lon": 8.005, "motorcar": "no"},
    ]}))
    directory = prepare_heatmap(build, amenities, source=road)
    assert prepare_heatmap(build, amenities) == directory
    manifest = build.parent / "manifest.json"
    manifest.write_text(json.dumps({"build_dir": build.name}))
    return manifest


@pytest.fixture
def client(index):
    app = Flask(__name__)
    app.config["ROUTING_MANIFEST"] = index
    app.register_blueprint(heatmap_api)

    @app.errorhandler(RoutingError)
    def error(err):
        return jsonify(code=err.code), err.status

    return app.test_client()


AREA = [46.999, 7.999, 47.002, 8.007]


def overlay(client, **kwargs):
    response = client.post("/api/heatmap", json={"bbox": AREA, "mode": "charger_distance", **kwargs})
    assert response.status_code == 200
    return response.json


def test_distance_towards_charger_and_mid_edge_snap(client):
    data = overlay(client)
    features = data["features"]
    assert data["unit"] == "km"
    assert data["thresholds"] == [1, 3, 5, 7]
    assert [f["properties"]["value"] for f in features] == [
        pytest.approx(0.1896, abs=.001), pytest.approx(0.0379, abs=.001), None, None,
    ]
    # Selecting a viewport that excludes the charger gives the same road value.
    clipped = overlay(client, bbox=[46.9999, 8.0002, 47.0001, 8.0012])
    assert clipped["features"] == features[:1]


def test_origin_beyond_viewport_and_consumption_scaling(client):
    settings = {"mode": "origin_energy", "origin": {"lat": 47, "lon": 8.0015}}
    data = overlay(client, **settings, consumption=20)
    assert data["unit"] == "kWh"
    assert len(data["thresholds"]) == 1
    assert 0.0228 < data["thresholds"][0] <= 0.0531
    assert [f["properties"]["value"] for f in data["features"]] == [
        None, pytest.approx(0.02275, abs=.0001), pytest.approx(0.0531, abs=.0001), None,
    ]
    clipped = overlay(client, **settings, consumption=10, bbox=[46.9999, 8.0045, 47.0001, 8.005])
    assert clipped["features"][0]["properties"]["value"] == pytest.approx(0.02655, abs=.0001)
    assert clipped["thresholds"] == []


@pytest.mark.parametrize("offset", [0.1, 21.0])
def test_local_energy_bands_remain_distinct_at_different_distances(offset):
    values = [round(offset + i / 10_000, 4) for i in range(50)]
    cuts = _energy_thresholds([None, *values])
    assert len(cuts) == len(set(cuts)) == 4
    assert cuts == sorted(cuts)
    bins = [sum(value >= cut for cut in cuts) for value in values]
    assert [bins.count(i) for i in range(5)] == [10] * 5


@pytest.mark.parametrize("values", [[], [None, float("inf")], [0.1501] * 20 + [None]])
def test_uniform_or_missing_energy_has_no_artificial_thresholds(values):
    assert _energy_thresholds(values) == []


def test_quantiles_with_many_identical_streets_have_no_empty_bands():
    cuts = _energy_thresholds([0.1] * 95 + [0.1001] * 5)
    assert cuts == [0.1001]


@pytest.mark.parametrize(("changes", "expected"), [
    ({"zoom": -1}, "invalid_request"),
    ({"zoom": True}, "invalid_request"),
    ({"connector": "invalid"}, "invalid_request"),
    ({"bbox": [47, 8, 46, 9]}, "invalid_request"),
    ({"mode": "origin_energy"}, "origin_required"),
    ({"mode": "origin_energy", "origin": {"lat": True, "lon": 8}}, "invalid_request"),
    ({"mode": "origin_energy", "origin": {"lat": 47.5, "lon": 8}}, "no_segment"),
    ({"consumption": 0}, "invalid_request"),
])
def test_heatmap_validation(client, changes, expected):
    response = client.post("/api/heatmap", json={"mode": "charger_distance", "bbox": AREA, **changes})
    assert response.status_code in (400, 422)
    assert response.json["code"] == expected


def test_unprepared_build_returns_structured_error(client):
    client.application.config["ROUTING_MANIFEST"] = Path("missing.json")
    response = client.post("/api/heatmap", json={"bbox": AREA, "mode": "charger_distance"})
    assert response.status_code == 503
    assert response.json["code"] == "heatmap_unavailable"


def test_partial_index_is_rebuilt_without_changing_existing_osrm_build(index, tmp_path):
    build = tmp_path / "repair"
    shutil.copytree(index.parent / "build", build)
    index_dir = build / INDEX_NAME
    (index_dir / "xy.npy").write_bytes(b"truncated")
    assert not valid_index(index_dir)
    assert prepare_heatmap(build, build / "amenities.json", source=build / "roads.osm") == index_dir
    assert valid_index(index_dir)
    # A complete analysis cache can serve a legacy build with no retained PBF.
    assert _can_prepare_street_analysis(build)


def test_country_view_uses_only_major_roads_and_real_reachable_distances(client):
    wide = [45.5, 5.7, 47.9, 10.7]
    result = overlay(client, bbox=wide, zoom=7)
    assert result["detail"] == "national"
    assert result["aggregation"] == "length_weighted_mean"
    assert result["unit"] == "km"
    assert len(result["features"]) == 1  # The two equal-length motorway/trunk links share a cell.
    feature = result["features"][0]
    assert feature["properties"]["value"] == pytest.approx((.1896 + .0379) / 2, abs=.001)
    assert feature["properties"]["reachable_fraction"] == 1
    assert feature["geometry"]["type"] == "LineString"
    assert feature["geometry"]["coordinates"][0] == [8.0, 47.0]
    assert feature["geometry"]["coordinates"][-1] == [8.004, 47.0]
    # The spatial safety limit coarsens an enormous viewport even if the supplied zoom is wrong.
    assert overlay(client, bbox=[-85, -178, 85, 178], zoom=19)["features"] == result["features"]


def test_regional_aggregation_includes_primary_and_tracks_missing_road_length(client):
    result = overlay(client, zoom=10)
    assert result["detail"] == "regional"
    feature, = result["features"]
    assert feature["properties"]["reachable_fraction"] == pytest.approx(2 / 3, abs=.001)
    assert feature["properties"]["value"] == pytest.approx(.11375, abs=.001)
    assert feature["geometry"]["coordinates"][-1] == [8.006, 47.0]
    district = overlay(client, zoom=12)
    assert district["detail"] == "district"
    # The disconnected secondary road appears only at district or street level.
    assert district["features"] != result["features"]
    expected = overlay(client, zoom=16)
    assert expected["detail"] == "street"
    assert expected["aggregation"] == "midpoint"


@pytest.mark.parametrize("zoom", [7, 10, 12, 14, 16])
def test_nearest_compatible_uses_directed_costs_at_all_levels(client, zoom):
    all_sites = overlay(client, zoom=zoom)
    type2 = overlay(client, zoom=zoom, connector="type2")
    ccs = overlay(client, zoom=zoom, connector="ccs")
    missing = overlay(client, zoom=zoom, connector="chademo")
    assert all_sites["features"] == type2["features"]
    assert ccs["connector"] == "ccs"
    nearest = next(f["properties"]["value"] for f in type2["features"] if f["properties"]["value"] is not None)
    compatible = next(f["properties"]["value"] for f in ccs["features"] if f["properties"]["value"] is not None)
    assert compatible - nearest == pytest.approx(.02275, abs=.0002)
    assert all(f["properties"]["value"] is None for f in missing["features"])


def test_dense_streets_fall_back_to_neighbourhood_without_losing_local_roads(client, monkeypatch):
    from src import heatmap

    local = overlay(client, zoom=14)
    assert local["detail"] == "neighbourhood"
    assert local["aggregation"] == "length_weighted_mean"
    assert len(local["features"]) > len(overlay(client, zoom=12)["features"])
    street = overlay(client, zoom=15)
    assert street["detail"] == "street"
    monkeypatch.setattr(heatmap, "MAX_STREET_SECTIONS", len(street["features"]) - 1)
    assert overlay(client, zoom=15)["features"] == local["features"]
    residential = [47.0098, 7.9995, 47.0102, 8.0015]
    assert not overlay(client, zoom=12, bbox=residential)["features"]
    assert overlay(client, zoom=14, bbox=residential)["features"]


def test_submetre_road_always_has_line_coordinates_after_generalization():
    from types import SimpleNamespace
    import numpy as np
    import shapely
    from src.street_display import _cell_geometries

    graph = SimpleNamespace(start=np.array([0]), end=np.array([1]),
                            xy=np.array([[80_000_000, 470_000_000], [80_000_001, 470_000_001]]))
    geometry, = _cell_geometries(graph, np.array([0]), np.array([0, 1]), .000045)
    feature = json.loads(shapely.to_geojson(geometry))
    assert feature["type"] == "MultiLineString"
    assert feature["coordinates"][0] == [[8.0, 47.0], [8.0, 47.0]]


def test_country_energy_retains_origin_direction_and_consumption(client):
    body = dict(mode="origin_energy", zoom=7, origin={"lat": 47, "lon": 8.0015})
    result = overlay(client, consumption=20, **body)
    value = result["features"][0]["properties"]["value"]
    assert value == pytest.approx(.02275, abs=.0002)
    assert result["features"][0]["properties"]["reachable_fraction"] == pytest.approx(.5)
    assert overlay(client, consumption=10, connector="chademo", **body)["features"][0]["properties"]["value"] == pytest.approx(value / 2, abs=.0001)


def test_upgrade_adds_road_classes_without_rebuilding_valid_routing(index, tmp_path, monkeypatch):
    import src.street_graph as street_graph
    from src.street_display import DISPLAY_INDEX

    build = tmp_path / "upgrade"
    shutil.copytree(index.parent / "build", build)
    graph = build / INDEX_NAME
    shutil.rmtree(graph / DISPLAY_INDEX)
    assert not valid_index(graph)
    assert not _can_prepare_street_analysis(build)  # A v1 graph alone has no highway classes.
    def unexpected_rebuild(*args):
        pytest.fail("The original graph was rebuilt during a display upgrade.")
    monkeypatch.setattr(street_graph, "_write_network", unexpected_rebuild)
    assert prepare_heatmap(build, build / "amenities.json", source=build / "roads.osm") == graph
    assert valid_index(graph)


def test_missing_connector_field_repairs_without_road_source(index, tmp_path):
    from src.street_chargers import FAMILY_INDEX

    build = tmp_path / "sources"
    shutil.copytree(index.parent / "build", build)
    directory = build / INDEX_NAME
    (directory / FAMILY_INDEX / "ccs.npy").unlink()
    assert not valid_index(directory)
    assert _can_prepare_street_analysis(build)
    assert prepare_heatmap(build, build / "amenities.json") == directory
    assert valid_index(directory)


def test_neighbourhood_upgrade_reuses_existing_classes_and_network_without_pbf(index, tmp_path):
    from src.street_display import DISPLAY_INDEX

    build = tmp_path / "neighbourhood"
    shutil.copytree(index.parent / "build", build)
    directory = build / INDEX_NAME
    display = directory / DISPLAY_INDEX
    national_before = (display / "national" / "members.npy").stat().st_mtime_ns
    shutil.rmtree(display / "neighbourhood")
    assert not valid_index(directory) and _can_prepare_street_analysis(build)
    prepare_heatmap(build, build / "amenities.json")
    assert valid_index(directory)
    assert (display / "national" / "members.npy").stat().st_mtime_ns == national_before



def test_connector_classifier_change_invalidates_only_family_fields(index, tmp_path):
    from src.street_chargers import FAMILY_INDEX
    from src.street_graph import valid_network

    build = tmp_path / "classifier"
    shutil.copytree(index.parent / "build", build)
    directory = build / INDEX_NAME
    signature = directory / FAMILY_INDEX / "classifier.sha256"
    signature.write_text("outdated")
    assert valid_network(directory) and not valid_index(directory)
    prepare_heatmap(build, build / "amenities.json")
    assert valid_index(directory)
    assert signature.read_text() != "outdated"


def test_preparation_releases_files_before_publication(index, tmp_path, monkeypatch):
    """Keep Python references alive to catch cleanup that relies on garbage collection."""
    import numpy as np
    import src.street_graph as street_graph

    build = tmp_path / "publish"
    build.mkdir()
    original = index.parent / "build"
    shutil.copy(original / "roads.osm", build)
    shutil.copy(original / "amenities.json", build)
    mapped_arrays = []
    open_memmap = np.lib.format.open_memmap
    publish = street_graph.publish_directory

    def record_memmap(*args, **kwargs):
        mapped = open_memmap(*args, **kwargs)
        mapped_arrays.append(mapped)
        return mapped

    def check_publication(staging, target):
        assert all(mapped._mmap.closed for mapped in mapped_arrays
                   if Path(mapped.filename).is_relative_to(staging))
        publish(staging, target)

    monkeypatch.setattr(np.lib.format, "open_memmap", record_memmap)
    monkeypatch.setattr(street_graph, "publish_directory", check_publication)
    directory = prepare_heatmap(build, build / "amenities.json", source=build / "roads.osm")
    assert valid_index(directory)
    assert mapped_arrays and all(mapped._mmap.closed for mapped in mapped_arrays)
    assert list(build.glob("street-analysis-*")) == [directory]
    assert not (directory / "locations.tmp").exists()


def test_failed_preparation_preserves_error_and_removes_working_files(tmp_path):
    import subprocess

    build = tmp_path / "missing-node"
    build.mkdir()
    source = build / "roads.osm"
    source.write_text('''<osm version="0.6">
      <node id="1" lat="47" lon="8"/>
      <way id="10"><nd ref="1"/><nd ref="999"/>
        <tag k="highway" v="residential"/></way></osm>''')
    with pytest.raises(subprocess.CalledProcessError):
        prepare_heatmap(build, build / "amenities.json", source=source)
    assert not list(build.glob("street-analysis-*"))
    assert not (build / INDEX_NAME).exists()

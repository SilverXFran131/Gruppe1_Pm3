"""Snapshot validation and repeat-safe import without a running MongoDB."""

from copy import deepcopy
import json
from unittest.mock import Mock

import pytest
from pymongo.errors import PyMongoError

import src.import_osm as import_module


@pytest.fixture
def write_json(tmp_path):
    def write(data):
        path = tmp_path / "osm.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    return write


def test_all_amenities_and_original_tags_are_retained(write_json):
    nodes = [
        {
            "id": "1", "lat": "47.5", "lon": "8.7",
            "amenity": "charging_station", "motorcar": "no",
            "socket:type2:output": "22 kW", "name.en": "Charging",
            "custom": {"nested": "value"},
        },
        {"id": 2, "lat": 47, "lon": 8, "amenity": "restaurant"},
        {"id": "3", "lat": 0, "lon": 0, "description": "No amenity tag"},
    ]
    path = write_json({"nodes": nodes})
    original_text = path.read_text(encoding="utf-8")

    documents = import_module.load_documents(path)

    assert len(documents) == 3
    assert [document["_id"] for document in documents] == ["1", "2", "3"]
    assert documents[0]["tags"] == {
        key: value for key, value in nodes[0].items()
        if key not in {"id", "lat", "lon"}
    }
    assert documents[1]["tags"] == {"amenity": "restaurant"}
    assert isinstance(documents[0]["lat"], float)
    assert isinstance(documents[0]["lon"], float)
    assert documents[0]["lat"] == 47.5
    assert path.read_text(encoding="utf-8") == original_text


@pytest.mark.parametrize("data", [
    pytest.param({}, id="missing-nodes"),
    pytest.param({"nodes": {}}, id="nodes-not-array"),
    pytest.param([], id="top-level-not-object"),
    pytest.param({"nodes": [None]}, id="node-not-object"),
])
def test_invalid_snapshot_structure_is_rejected(write_json, data):
    with pytest.raises(ValueError):
        import_module.load_documents(write_json(data))


@pytest.mark.parametrize("nodes", [
    pytest.param([{"lat": 47, "lon": 8}], id="missing-id"),
    pytest.param([{"id": "", "lat": 47, "lon": 8}], id="empty-id"),
    pytest.param([{"id": "  ", "lat": 47, "lon": 8}], id="blank-id"),
    pytest.param([
        {"id": "1", "lat": 47, "lon": 8},
        {"id": "1", "lat": 47, "lon": 8},
    ], id="duplicate-string-id"),
    pytest.param([
        {"id": "1", "lat": 47, "lon": 8},
        {"id": 1, "lat": 47, "lon": 8},
    ], id="duplicate-normalized-id"),
])
def test_missing_empty_and_duplicate_ids_are_rejected(write_json, nodes):
    with pytest.raises(ValueError):
        import_module.load_documents(write_json({"nodes": nodes}))


@pytest.mark.parametrize(("field", "value"), [
    pytest.param("lat", None, id="missing-latitude"),
    pytest.param("lat", True, id="boolean-latitude"),
    pytest.param("lat", "not-a-number", id="nonnumeric-latitude"),
    pytest.param("lat", "NaN", id="nan-latitude"),
    pytest.param("lat", "Infinity", id="infinite-latitude"),
    pytest.param("lat", 90.01, id="latitude-too-high"),
    pytest.param("lat", -90.01, id="latitude-too-low"),
    pytest.param("lon", 180.01, id="longitude-too-high"),
    pytest.param("lon", -180.01, id="longitude-too-low"),
])
def test_invalid_coordinates_are_rejected(write_json, field, value):
    node = {"id": "1", "lat": 47, "lon": 8, field: value}
    with pytest.raises(ValueError):
        import_module.load_documents(write_json({"nodes": [node]}))


def test_invalid_input_never_connects_to_database(write_json, monkeypatch, capsys):
    path = write_json({"nodes": [
        {"id": "1", "lat": 47, "lon": 8},
        {"id": "2", "lat": "invalid", "lon": 8},
    ]})
    get_collection = Mock()
    monkeypatch.setattr(import_module, "get_collection", get_collection)

    assert import_module.main([str(path)]) == 1
    get_collection.assert_not_called()
    assert "OSM input error:" in capsys.readouterr().err


def test_invalid_bson_tag_key_is_rejected_before_database_connection(
    write_json, monkeypatch, capsys,
):
    path = write_json({"nodes": [
        {"id": "1", "lat": 47, "lon": 8, "bad\u0000key": "value"},
    ]})
    with pytest.raises(ValueError):
        import_module.load_documents(path)

    get_collection = Mock()
    monkeypatch.setattr(import_module, "get_collection", get_collection)
    assert import_module.main([str(path)]) == 1
    get_collection.assert_not_called()
    assert "OSM input error:" in capsys.readouterr().err


def test_import_batches_upserts_and_adds_amenity_index():
    documents = [
        {"_id": str(number), "lat": 47.0, "lon": 8.0, "tags": {"name": "Original"}}
        for number in range(3)
    ]
    original = deepcopy(documents)
    persisted = {}
    collection = Mock()

    def apply_operations(operations, ordered):
        assert ordered is False
        for operation in operations:
            assert operation._upsert is True
            assert operation._filter == {"_id": operation._doc["_id"]}
            persisted[operation._doc["_id"]] = deepcopy(operation._doc)

    collection.bulk_write.side_effect = apply_operations
    assert import_module.import_documents(documents, collection, batch_size=2) == 3
    assert [len(call.args[0]) for call in collection.bulk_write.call_args_list] == [2, 1]
    collection.create_index.assert_called_once_with([("tags.amenity", 1), ("lat", 1), ("lon", 1)])
    assert documents == original

    updated = deepcopy(documents)
    updated[0]["tags"]["name"] = "Updated"
    assert import_module.import_documents(updated, collection, batch_size=2) == 3
    assert len(persisted) == 3
    assert persisted["0"]["tags"]["name"] == "Updated"
    assert import_module.import_documents(updated[:1], collection) == 1
    assert len(persisted) == 3


def test_empty_snapshot_does_not_make_an_empty_bulk_write(write_json):
    assert import_module.load_documents(write_json({"nodes": []})) == []
    collection = Mock()
    assert import_module.import_documents([], collection) == 0
    collection.bulk_write.assert_not_called()
    collection.create_index.assert_called_once_with([("tags.amenity", 1), ("lat", 1), ("lon", 1)])


@pytest.fixture
def import_store():
    documents = {}
    import_markers = {}
    markers = Mock()
    collection = Mock()
    collection.name = "amenities"
    collection.database = {"imports": markers}
    collection.find_one.side_effect = lambda query, projection=None: documents.get(query["_id"])
    markers.find_one.side_effect = lambda query: import_markers.get(query["_id"])
    markers.delete_one.side_effect = lambda query: import_markers.pop(query["_id"], None)

    def replace_marker(query, marker, upsert):
        assert upsert is True
        assert query["_id"] == marker["_id"]
        import_markers[marker["_id"]] = deepcopy(marker)

    def bulk_write(operations, ordered):
        assert ordered is False
        for operation in operations:
            documents[operation._doc["_id"]] = deepcopy(operation._doc)

    markers.replace_one.side_effect = replace_marker
    collection.bulk_write.side_effect = bulk_write
    return collection, markers, documents, import_markers


def test_unchanged_snapshot_skips_import_across_build_directories(write_json, import_store):
    path = write_json({"nodes": [{"id": 1, "lat": 47, "lon": 8}]})
    collection, markers, documents, _ = import_store
    assert import_module.import_snapshot(path, collection) == (1, True)
    collection.create_index.reset_mock()
    next_path = path.parent / "next-build" / path.name
    next_path.parent.mkdir()
    next_path.write_bytes(path.read_bytes())

    assert import_module.import_snapshot(next_path, collection) == (1, False)
    # Upgrade an existing database even if its input snapshot did not change.
    collection.create_index.assert_called_once_with(import_module.AMENITY_INDEX)
    assert documents["1"]["lat"] == 47
    collection.bulk_write.assert_called_once()
    markers.replace_one.assert_called_once()


def test_changed_and_reverted_snapshot_are_both_reimported(write_json, import_store):
    snapshot = {"nodes": [{"id": "1", "lat": 47, "lon": 8, "name": "First"}]}
    path = write_json(snapshot)
    original = path.read_bytes()
    collection, _, documents, _ = import_store
    assert import_module.import_snapshot(path, collection) == (1, True)
    snapshot["nodes"][0]["name"] = "Second"
    write_json(snapshot)
    assert import_module.import_snapshot(path, collection) == (1, True)
    assert documents["1"]["tags"]["name"] == "Second"
    path.write_bytes(original)
    assert import_module.import_snapshot(path, collection) == (1, True)
    assert documents["1"]["tags"]["name"] == "First"


def test_force_restores_later_snapshot_after_overlapping_import(write_json, import_store):
    path = write_json({"nodes": [{"id": "1", "lat": 47, "lon": 8, "name": "Regional"}]})
    collection, _, documents, _ = import_store
    assert import_module.import_snapshot(path, collection) == (1, True)
    documents["1"]["tags"]["name"] = "Course"
    assert import_module.import_snapshot(path, collection, force=True) == (1, True)
    assert documents["1"]["tags"]["name"] == "Regional"


@pytest.mark.parametrize("missing_id", ["1", "3"])
def test_missing_boundary_record_reimports_cached_snapshot(write_json, import_store, missing_id):
    path = write_json({"nodes": [{"id": str(i), "lat": 47, "lon": 8} for i in range(1, 4)]})
    collection, _, documents, _ = import_store
    assert import_module.import_snapshot(path, collection) == (3, True)
    del documents[missing_id]
    assert import_module.import_snapshot(path, collection) == (3, True)
    assert missing_id in documents


def test_empty_snapshot_caches_without_bulk_writes_or_deleting_existing_data(write_json, import_store):
    path = write_json({"nodes": []})
    collection, _, documents, _ = import_store
    documents["other-source"] = {"_id": "other-source"}
    assert import_module.import_snapshot(path, collection) == (0, True)
    assert import_module.import_snapshot(path, collection) == (0, False)
    collection.bulk_write.assert_not_called()
    assert "other-source" in documents


@pytest.mark.parametrize("failure_step", ["bulk_write", "create_index"])
def test_failed_import_leaves_no_success_marker(write_json, import_store, failure_step):
    path = write_json({"nodes": [{"id": "1", "lat": 47, "lon": 8}]})
    collection, markers, _, import_markers = import_store
    assert import_module.import_snapshot(path, collection) == (1, True)
    getattr(collection, failure_step).side_effect = PyMongoError("Import failed")
    with pytest.raises(PyMongoError, match="Import failed"):
        import_module.import_snapshot(path, collection, force=True)
    assert import_markers == {}
    markers.replace_one.assert_called_once()


def test_invalid_snapshot_does_not_change_data_or_marker(write_json, import_store):
    path = write_json({"nodes": [{"id": "1", "lat": "invalid", "lon": 8}]})
    collection, markers, _, _ = import_store
    with pytest.raises(ValueError):
        import_module.import_snapshot(path, collection)
    collection.bulk_write.assert_not_called()
    markers.delete_one.assert_not_called()
    markers.replace_one.assert_not_called()

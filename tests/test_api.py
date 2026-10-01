"""Flask routes and MongoDB failure behavior using isolated test clients."""

from unittest.mock import Mock

import pytest
from pymongo.errors import PyMongoError

import src.app as app_module


@pytest.fixture
def flask_app():
    application = app_module.create_app()
    application.config["TESTING"] = True
    return application


@pytest.fixture
def client(flask_app):
    with flask_app.test_client() as test_client:
        yield test_client


@pytest.fixture
def collection(monkeypatch):
    mocked_collection = Mock()
    monkeypatch.setattr(app_module, "get_collection", Mock(return_value=mocked_collection))
    return mocked_collection


def test_page_and_static_assets_are_served_from_any_working_directory(
    client, monkeypatch, tmp_path,
):
    monkeypatch.chdir(tmp_path)
    page = client.get("/")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'id="map"' in html
    assert "/static/app.js" in html
    assert "/static/style.css" in html
    for asset in ("/static/app.js", "/static/style.css"):
        with client.get(asset) as response:
            assert response.status_code == 200


def test_station_api_preserves_tags_and_has_no_geographic_filter(client, collection):
    documents = [
        {
            "_id": "123", "lat": 48.8566, "lon": 2.3522,
            "tags": {"amenity": "charging_station", "country": "FR", "name.en": "Paris"},
        },
        {
            "_id": "456", "lat": 52.52, "lon": 13.405,
            "tags": {"amenity": "charging_station", "country": "DE", "name": "Berlin"},
        },
    ]
    collection.find.return_value = documents

    response = client.get("/api/stations")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == {"stations": [
        {"id": document["_id"], "lat": document["lat"],
         "lon": document["lon"], "tags": document["tags"]}
        for document in documents
    ]}
    collection.find.assert_called_once_with({
        "tags.amenity": "charging_station",
        "tags.motorcar": {"$ne": "no"},
        "tags.motor_vehicle": {"$ne": "no"},
    })
    # This verifies the query and no extra Python geography filter. Mocked
    # results do not prove MongoDB's $ne behavior for absent vehicle tags.


def test_empty_database_returns_successful_empty_station_list(client, collection):
    collection.find.return_value = []
    response = client.get("/api/stations")
    assert response.status_code == 200
    assert response.get_json() == {"stations": []}


def test_database_unavailable_returns_json_503(client, flask_app, monkeypatch):
    monkeypatch.setattr(app_module, "get_collection", Mock(side_effect=PyMongoError("Unavailable")))
    monkeypatch.setattr(flask_app.logger, "exception", Mock())

    response = client.get("/api/stations")

    assert response.status_code == 503
    assert response.is_json
    assert isinstance(response.get_json()["error"], str)
    assert "stations" not in response.get_json()


def test_database_error_during_cursor_iteration_returns_json_503(
    client, collection, flask_app, monkeypatch,
):
    def broken_cursor():
        raise PyMongoError("Cursor failed")
        yield  # Keep this a generator: MongoDB cursors fail when iterated.

    collection.find.return_value = broken_cursor()
    monkeypatch.setattr(flask_app.logger, "exception", Mock())

    response = client.get("/api/stations")

    assert response.status_code == 503
    assert "error" in response.get_json()

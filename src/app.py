"""Flask page and read-only API for the imported OSM snapshot."""

from pathlib import Path

from flask import Flask, jsonify, render_template
from pymongo.errors import PyMongoError

from .database import get_collection


PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATION_QUERY = {
    "tags.amenity": "charging_station",
    "tags.motorcar": {"$ne": "no"},
    "tags.motor_vehicle": {"$ne": "no"},
}


def create_app():
    """Create the application while keeping its assets at repository root."""
    application = Flask(
        __name__,
        template_folder=str(PROJECT_ROOT / "templates"),
        static_folder=str(PROJECT_ROOT / "static"),
        static_url_path="/static",
    )

    @application.get("/")
    def index():
        return render_template("index.html")

    @application.get("/api/stations")
    def stations():
        try:
            documents = get_collection().find(STATION_QUERY)
            result = [
                {
                    "id": str(document["_id"]),
                    "lat": document["lat"],
                    "lon": document["lon"],
                    "tags": document["tags"],
                }
                for document in documents
            ]
        except PyMongoError:
            application.logger.exception("Unable to read charging stations from MongoDB")
            return jsonify(
                error="Charging stations are unavailable. Check that MongoDB is running."
            ), 503
        return jsonify(stations=result)

    return application


app = create_app()

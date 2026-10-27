"""Flask page and read-only API for the imported OSM snapshot."""

from pathlib import Path

from flask import Flask, jsonify, render_template, request
from pymongo.errors import PyMongoError

from .database import get_collection
from .routing import RoutingError, RoutingService


PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATION_QUERY = {
    "tags.amenity": "charging_station",
    "tags.motorcar": {"$ne": "no"},
    "tags.motor_vehicle": {"$ne": "no"},
}


def create_app(config=None):
    """Create the application while keeping its assets at repository root."""
    application = Flask(
        __name__,
        template_folder=str(PROJECT_ROOT / "templates"),
        static_folder=str(PROJECT_ROOT / "static"),
        static_url_path="/static",
    )
    application.config.from_mapping(
        ROUTING_BBOX=None,
        ROUTING_PADDING=None,
        OSRM_URL="http://127.0.0.1:5002",
        ROUTING_MANIFEST=PROJECT_ROOT / "data" / "routing" / "manifest.json",
    )
    if config is not None:
        application.config.update(config)
    routing = RoutingService(
        bbox=application.config["ROUTING_BBOX"],
        padding=application.config["ROUTING_PADDING"],
        osrm_url=application.config["OSRM_URL"],
        manifest_path=application.config["ROUTING_MANIFEST"],
    )
    application.extensions["routing"] = routing

    @application.errorhandler(RoutingError)
    def routing_error(error):
        return jsonify(error=str(error), code=error.code), error.status

    @application.get("/")
    def index():
        return render_template("index.html")

    @application.get("/api/routing-info")
    def routing_info():
        return jsonify(routing.info())

    @application.post("/api/routes")
    def routes():
        return jsonify(routing.route(request.get_json(silent=True)))

    @application.get("/api/geocode")
    def geocode():
        return jsonify(routing.geocode(request.args.get("q", "")))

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

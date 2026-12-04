"""Flask page and read-only API for the imported OSM snapshot."""

from pathlib import Path

from flask import Flask, jsonify, render_template, request
from pymongo.errors import PyMongoError

from .connectors import CONNECTOR_FAMILIES, connector_families
from .database import STATION_QUERY, get_collection
from .download_osm import validate_bbox
from .statistics import statistics_api
from .heatmap import heatmap_api
from .http_compression import compress_json
from .routing import RoutingError, RoutingService


PROJECT_ROOT = Path(__file__).resolve().parent.parent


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
    application.register_blueprint(statistics_api)
    application.register_blueprint(heatmap_api)
    application.after_request(compress_json)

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

    @application.get("/api/station-pins")
    def station_pins():
        """Compact records for the visible map; the detail endpoint serves the full tags."""
        try:
            south, west, north, east = validate_bbox(request.args.get("bbox", "").split(","))
        except ValueError:
            return jsonify(code="invalid_request", error="Der Kartenausschnitt ist ungültig."), 400
        family = request.args.get("connector", "all")
        if family != "all" and family not in CONNECTOR_FAMILIES:
            return jsonify(code="invalid_request", error="Unbekannter Steckertyp."), 400
        query = {**STATION_QUERY, "lat": {"$gte": south, "$lte": north},
                 "lon": {"$gte": west, "$lte": east}}
        name_keys = ("name", "name:de", "name:fr", "name:it", "operator")
        # The shared family classifier needs the various original socket:* tags.
        # Unfiltered requests only read the small projection needed by a pin.
        fields = {"lat": 1, "lon": 1}
        fields.update({f"tags.{key}": 1 for key in name_keys} if family == "all" else {"tags": 1})
        try:
            pins = []
            for doc in get_collection().find(query, fields):
                tags = doc.get("tags", {})
                if family != "all" and family not in connector_families(tags):
                    continue
                pins.append({"id": str(doc["_id"]), "lat": doc["lat"], "lon": doc["lon"],
                             "tags": {key: tags[key] for key in name_keys if key in tags}})
        except PyMongoError:
            application.logger.exception("Unable to read map pins from MongoDB")
            return jsonify(code="station_error", error="Die Ladestationen sind zurzeit nicht verfügbar."), 503
        response = jsonify(stations=pins)
        response.cache_control.private = True
        response.cache_control.max_age = 60
        return response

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
                code="station_error", error="Die Ladestationen sind zurzeit nicht verfügbar."
            ), 503
        return jsonify(stations=result)

    return application


app = create_app()

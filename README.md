# EV Charging Explorer

An application using Flask, MongoDB, plain JavaScript, jQuery,
Leaflet and Chart.js. It imports the complete course OSM snapshot and displays
charging-station candidates for electric vehicles.

## Setup

Install Git, Python 3.12 and MongoDB Community 8.0. Use the native MongoDB
installation for your operating system.

| Operating system | MongoDB setup |
| --- | --- |
| Windows | Follow the [official installer guide](https://www.mongodb.com/docs/v8.0/tutorial/install-mongodb-on-windows/). Select **Install MongoD as a Service**. Compass is optional. |
| Linux | Follow the [official guide for your distribution](https://www.mongodb.com/docs/v8.0/administration/install-on-linux/) and start the `mongod` service. |
| macOS | Follow the [official Homebrew guide](https://www.mongodb.com/docs/v8.0/tutorial/install-mongodb-on-os-x/), or use the [official archive](https://www.mongodb.com/docs/v8.0/tutorial/install-mongodb-on-os-x-tarball/) if Homebrew is unavailable or unsupported. |

MongoDB must be running locally on port 27017 before importing data or starting
the application. The project needs the server, `mongod`; the MongoDB shell,
Compass and database command-line tools are optional.

Clone the GitHub repository and run the remaining commands from its root:

```text
git clone https://github.com/SilverXFran131/Gruppe1_Pm3.git
cd Gruppe1_Pm3
```

If MongoDB is installed as a service, start that service using your operating
system's installation guide. For a manual archive installation extracted to
`.tools/mongodb`, run the following from the project root in a separate terminal
on Linux or macOS:

```bash
mkdir -p .local/mongodb
.tools/mongodb/bin/mongod --dbpath .local/mongodb --bind_ip 127.0.0.1 --port 27017
```

On Windows, create `.local/mongodb` and use
`.\.tools\mongodb\bin\mongod.exe` from the extracted archive with the same options.
If `mongod` is installed on your PATH, use `mongod` in place of the archive path.
Keep this terminal open while using the app. The server runs in the foreground;
press **Ctrl+C** in that terminal to stop it. An already imported database stays
saved in `.local/mongodb` between runs. Start Flask in a second terminal.

Create a project-local Python environment.

**Linux / macOS:**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

**Windows Command Prompt:**

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
```

If using PowerShell, activate with `.venv\Scripts\Activate.ps1`. If script
execution is restricted, use `.venv\Scripts\python.exe` in place of `python`
in the commands below.

Install dependencies, including pytest:

```text
python -m pip install -r requirements.txt
```

Place the supplied course export at `data/osm-output.json` (create the `data`
folder first), or substitute the path to your own copy:

```text
python -m src.import_osm data/osm-output.json
python -m flask --app src.app run --port 5001 --debug
```

Open [http://127.0.0.1:5001](http://127.0.0.1:5001). Activate `.venv` again in
each new terminal before running project commands. Map tiles and frontend CDN
libraries need internet access; station records come from MongoDB.

The default connection is `mongodb://127.0.0.1:27017`, database `ev_charging`,
collection `amenities`. To use another server, set `MONGODB_URI` before running
the importer or Flask:

```bash
# Linux / macOS
export MONGODB_URI='mongodb://127.0.0.1:27017'
```

```powershell
# Windows PowerShell
$env:MONGODB_URI='mongodb://127.0.0.1:27017'
```

```bat
rem Windows Command Prompt
set MONGODB_URI=mongodb://127.0.0.1:27017
```

## Cross-border station data

The Leaflet basemap already covers other countries and has no Swiss border
restriction. Markers depend on the imported snapshot.

For Switzerland and nearby border areas, download a small charging-node
snapshot and import it alongside the complete course dataset:

```text
python -m src.download_osm data/charging-region.json
python -m src.import_osm data/charging-region.json
```

The default rectangle is south 45.3, west 5.5, north 48.3, east 11.0. It includes
Switzerland, Liechtenstein and nearby parts of France, Germany, Italy and
Austria. It does not cover those larger
countries in full. Adjust the rectangle if needed, in **south, west, north,
east** order; for example, a smaller Basel area:

```text
python -m src.download_osm data/basel.json --bbox 47.4 7.3 47.9 8.0
python -m src.import_osm data/basel.json
```

This is a manual [Overpass](https://dev.overpass-api.de/overpass-doc/en/full_data/bbox.html)
download, not a service called by each browser request. If the public server is
busy, retry later. The downloader validates the response before replacing the
output file. The existing importer then imports **every node in that file**.
Overlapping OSM IDs are updated rather than duplicated.

The supplemental query requests charging nodes only. All amenities in the
original course export remain stored. Both datasets use OSM nodes; charging
facilities mapped only as ways or relations are not included.

The files have different purposes:

| Source file | Contents |
| --- | --- |
| Course `osm-output.json` | Amenity points, including charging stations, restaurants, parking, toilets and benches. |
| `charging-region.json` | Charging points downloaded for the selected rectangle, including nearby border areas. |

The rectangle also covers the course area, so some charging IDs appear in both
files. Import the course file first and the regional file second to update those
records. The regional file can supply the charging map by itself, but it cannot
replace the course file's other amenities for later analysis.

Importing the complete course file does not import the entire worldwide OSM
database. It contains point records, not road geometries or a routing network.
Roads visible on the map come from OSM map tiles fetched by the browser.

## Architecture and project structure

**Load data once, or refresh it manually:**

```mermaid
flowchart TB
    Course["Course JSON file<br/>Charging stations and other amenity points"]
    Download["download_osm.py<br/>Get charging points from OSM / Overpass<br/>Switzerland and nearby border areas"]
    Regional["data/charging-region.json<br/>Downloaded charging points"]
    Import["import_osm.py<br/>Check the file and save every point"]
    Database[("MongoDB<br/>Saved points and their tags")]

    Download -->|Write a JSON file| Regional
    Course --> Import
    Regional --> Import
    Import -->|Add new IDs and update matching IDs| Database
```

The JSON files are inputs to the importer. The download and import scripts stop
when they finish; they do not need to keep running while the app is open.

**Use the application:**

```mermaid
flowchart TB
    Browser["Browser<br/>Show the map, station markers and popups"]
    Flask["Flask - src/app.py<br/>Serve the webpage, files and station API"]
    Database[("MongoDB<br/>Saved points and their tags")]
    Tiles["OSM map tile service<br/>Map images showing roads and borders"]

    Browser -->|Open the page or request /api/stations| Flask
    Flask -->|Return HTML, CSS, JavaScript or station JSON| Browser
    Flask -->|Find charging points with no explicit car restriction| Database
    Database -->|Return matching station records| Flask
    Browser -->|Request map images| Tiles
    Tiles -->|Return map images| Browser
```

The browser first loads the page, then its JavaScript requests stations from
`GET /api/stations`. Flask reads the same MongoDB database shown above and sends
the matching records to the browser. The browser gets map images directly from
the OSM tile service; those images are separate from the saved station records.

MongoDB and Flask are the two running server processes. Flask handles both the
webpage and the API, so no additional API server is needed.

```text
Gruppe1_Pm3/
├── src/
│   ├── __init__.py
│   ├── app.py              # Page and station API
│   ├── database.py         # Shared MongoDB connection
│   ├── import_osm.py       # Full JSON snapshot import
│   └── download_osm.py     # Manual regional charging download
├── templates/index.html
├── static/
│   ├── app.js              # Fetch stations and render the map
│   └── style.css
├── tests/                  # Offline pytest tests
├── .github/workflows/tests.yml
├── requirements.txt        # Flask, PyMongo and pytest
└── README.md
```

The following folders are local and ignored by Git:

| Folder | Contents |
| --- | --- |
| `.venv/` | Python interpreter and installed project packages. |
| `data/` | Source JSON files used for importing or rebuilding the database. This is separate from MongoDB's own storage. |
| `.tools/` | Optional manually downloaded MongoDB programs and their license files. `mongod` runs the database; `mongos` is an unused cluster router supplied in the archive. These programs are specific to an operating system. |
| `.local/` | Optional MongoDB storage: imported records, indexes, recovery files and logs. These are database files, not the original JSON. |

A normal native MongoDB installation uses its own program and storage locations,
so teammates do not need `.tools/` or `.local/`. The application connects through
`MONGODB_URI` and does not depend on either folder. Keep any existing database
storage until its data has been backed up or moved. Do not commit database files,
downloaded binaries, raw datasets or credentials.

`data/` is simply a convenient place for import source files; they can also live
elsewhere. Flask reads MongoDB, so these JSON files are not needed to run the app
after importing. Keep a copy for rebuilding the database or repeating an import.

## Import and API behavior

The importer validates all IDs, coordinates and BSON documents before writing.
It stores numeric `lat`/`lon`, a string `_id`, and all remaining source fields
unchanged under `tags`, including literal dotted keys. Imports use batched
upserts and an index on `tags.amenity`. Repeating an import does not create
duplicates. Importing an overlapping ID replaces that record with the supplied
version; records absent from a later file are not automatically deleted.

`GET /api/stations` returns:

```json
{"stations": [{"id": "123", "lat": 47.5, "lon": 8.7, "tags": {"amenity": "charging_station"}}]}
```

The query selects `amenity=charging_station` and excludes explicit `motorcar=no`
or `motor_vehicle=no`. Missing vehicle tags remain included, without a country
filter. Empty results return HTTP 200 with `{"stations": []}`; an unavailable
MongoDB returns HTTP 503 with an error message. The map shows loading, empty
and error states, a retry action, and safely rendered station popups.

The original course snapshot contains **314,567 nodes** and yields **3,302
candidate charging nodes**. These baseline counts change when supplemental data
is imported. The loaded-record count always reflects the current API response.

## Tests and GitHub

```text
python -m pytest
```

Run from the repository root. Pytest discovers the `test_*.py` files in `tests/`
automatically.

Tests use pytest fixtures, parametrization and plain assertions. MongoDB and
network requests are mocked, so tests require neither a running database nor
a downloaded dataset. They cover import validation, tag preservation, upserts,
API behavior, page/assets and the regional downloader.

The GitHub Actions workflow runs these tests with Python 3.12 on Linux, Windows
and macOS when changes are pushed or a pull request is opened. It does not deploy
the application. For a manual integration check, import data, start Flask and
confirm that the API count matches the map and border-area markers appear.

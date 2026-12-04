# Ladeatlas

Ladeatlas is a full-screen map of Swiss EV charging infrastructure. The route
planner finds estimated fastest driving routes. The analysis panel compares
chargers, connector types and amenities across Switzerland, a canton or a route
corridor. The interface defaults to German and also supports French and Italian.
Language and light/dark preferences are saved in the browser.

## Project guide

```text
Gruppe1_Pm3/
├── run.py                       # Set up, start, monitor, and stop the application
├── README.md                    # Setup instructions and how the parts fit together
├── requirements.txt             # Python packages and their versions
├── Dockerfile.routing           # Build the image containing OSRM and Osmium
├── .dockerignore                # Keep local data out of Docker image builds
├── .gitignore                   # Keep generated files and local settings out of Git
├── src/
│   ├── __init__.py              # Mark src as a Python package
│   ├── app.py                   # Serve the page and expose the HTTP API
│   ├── database.py              # Create and reuse the MongoDB connection
│   ├── routing.py               # Validate routes, call OSRM, and search addresses
│   ├── statistics.py            # Canton boundaries, geographic counts, charger profiles
│   ├── connectors.py            # Charger hardware tags and connector families
│   ├── street_graph.py          # Prepare the offline directed street analysis graph
│   ├── street_display.py        # Prepare road geometry for each display scale
│   ├── street_chargers.py       # Precompute distances to each connector family
│   ├── heatmap.py               # Serve street distance and energy estimates
│   ├── http_compression.py      # Negotiate compressed map and statistics responses
│   ├── download_osm.py          # Download, filter, and prepare map data
│   └── import_osm.py            # Validate amenity snapshots and import them
├── profiles/car-duration.lua    # Driving rules and travel-time costs for OSRM
├── templates/index.html         # Page structure and controls
├── static/
│   ├── app.js                   # Map, address search, route drawing, and user actions
│   ├── analysis.js              # Statistics charts and selected station details
│   ├── stations.js              # Visible station pins and canton drill-down
│   ├── canton-pins.js           # Place and separate canton count markers
│   ├── cantons.js               # Display canton boundaries and labels
│   ├── streets.js               # Street overlays, legend and map inspection
│   ├── i18n.js                  # Language, number formatting and theme preferences
│   ├── ui-copy.js               # Translations for the HTML controls
│   └── style.css                # Page layout and appearance
├── tests/
│   ├── test_api.py              # Page and station API checks
│   ├── test_routing.py          # Route validation and address-search checks
│   ├── test_download_osm.py     # Data selection, preparation, and cache checks
│   ├── test_import.py           # Snapshot validation and database-import checks
│   ├── test_run.py              # Startup, shutdown, and recovery checks
│   ├── test_osrm_integration.py # Optional checks using real Osmium and OSRM
│   └── fixtures/routing.osm     # Tiny road network used by those checks
├── .github/workflows/tests.yml  # Configure automated tests on GitHub
├── data/                        # Local downloads, filtered data, and prepared graphs
├── .venv/                       # Local Python environment and installed packages
├── .local/                      # Launcher lock and native MongoDB storage
└── .tools/                      # Optional locally installed native tools
```

The last four directories are local and ignored by Git. They are created or
supplied as needed. Docker stores MongoDB's database in a named volume, separate
from `data/`; the road graph stays in files rather than in MongoDB.

## Start and stop

Install **Git**, **Python 3.12 or newer**, and the Docker software for your system.
Docker must be running, and `docker info` must succeed.

| System | Docker prerequisite | Start from the project directory |
| --- | --- | --- |
| macOS | [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/) | `python3 run.py` |
| Windows | [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) with Linux containers | `py run.py` |
| Linux | [Docker Engine](https://docs.docker.com/engine/install/) accessible to your user | `python3 run.py` |

Check your command's version with `python3 --version` or `py --version` first.
The command name depends on your installation: Windows can also use `python` or
`python3` when it selects a compatible interpreter. `py -3.12 run.py` explicitly
selects Python 3.12 when several versions are installed; the version flag is not
required if the default is suitable. On macOS/Linux, `python3.12` can similarly
select a specific installation.

```text
git clone https://github.com/SilverXFran131/Gruppe1_Pm3.git
cd Gruppe1_Pm3
```

Run the command for your system from that directory. There is no need to
activate `.venv` or open separate service terminals. Open
[http://127.0.0.1:5001](http://127.0.0.1:5001) after the terminal prints **App ready**.

**Keep the terminal open. Press Ctrl+C once and wait for cleanup to finish.**
Downloads, completed source filters, prepared graphs, and database storage are
kept. Closing the terminal or force-quitting the launcher can interrupt cleanup;
the next Docker launch recovers verified leftover containers owned by this
checkout. If cleanup cannot be confirmed, the launcher reports it and preserves
files that a process may still be writing. Restore Docker connectivity before
retrying.

| Service | Default local address | Override |
| --- | --- | --- |
| Flask web app | `http://127.0.0.1:5001` | `--port` |
| OSRM routing | `http://127.0.0.1:5002` | `--osrm-port` |
| MongoDB | `mongodb://127.0.0.1:27018` | `--mongo-port` |

The ports must be different and available. Services bind to localhost for local
development. If `MONGODB_URI` is set, the launcher uses that database and leaves
its server running on shutdown. Otherwise it starts its own MongoDB instance.

The first preparation downloads several gigabytes and builds the road graph;
subsequent launches reuse matching prepared data. Address search and background
map tiles use internet services. Leaflet, Chart.js and canton boundaries ship
with the application.

## What happens on startup

This diagram shows the normal `run.py` path. The expensive preparation branch
runs only when matching prepared data is missing or a refresh is requested.

```mermaid
flowchart TD
    Start["run.py: prepare Python<br/>Check tools and ports"] --> Cached{"Reuse saved<br/>data?"}
    Cached -->|Yes| Mongo["Connect to MongoDB<br/>Start it if needed"]
    Cached -->|No| Prepare["Prepare missing data<br/>Download, filter, build graph"]
    Prepare --> Mongo
    Mongo --> Import["Import changed snapshots"]
    Import --> Services["Start OSRM, then Flask"]
    Services --> Ready["Ready: localhost:5001"]
    Ready --> Stop["Ctrl+C stops services<br/>Saved data is kept"]
```

`--prepare-only` exits after data preparation/reuse, before MongoDB and the web
app start. Failures also enter cleanup. Progress messages name each stage and
report its elapsed time; the routing tools' Docker timestamps use UTC.

Preparation lives in `src/download_osm.py`:

1. Select dated Geofabrik extracts covering the routing area.
2. Reuse verified downloads or download missing files.
3. Use Osmium to keep roads, turn restrictions, and amenity points in each source,
   including their referenced objects and tags.
4. Merge those smaller files and crop them to the outer bounding box.
5. Export amenity points from the inner box, then check the road references.
6. Run `osrm-extract`, `osrm-partition`, and `osrm-customize` in sequence.
7. Publish a completed build and its manifest for later reuse.

The launcher then prepares the directed street graph, generalized display geometry
and seven connector-specific distance fields alongside the OSRM files. Existing
builds reuse the original road graph. The normal launcher and `--prepare-only`
both upgrade the index. On the default extract the generalized roads and connector
fields together use about 563 MiB of additional disk space.

Geofabrik supplies regional copies of OpenStreetMap data. Osmium processes those
files; OSRM turns the road network into a graph optimized for route queries.
These preparation commands finish before the application starts serving routes.

## How the running system connects

Arrows show which component requests data or reads a file; responses return to
the caller. `run.py` manages the local services' lifecycle. Preparation is shown
in the startup diagram above, rather than mixed into the request flow below.

```mermaid
flowchart TD
    Browser["Browser<br/>Leaflet map and controls"]
    Flask["Flask :5001<br/>Web page and API"]
    Mongo[("MongoDB :27018<br/>Amenity documents")]
    OSRM["OSRM :5002<br/>Driving routes"]
    Graph["Prepared graph files<br/>data/routing/builds/"]
    Search["geo.admin.ch<br/>External address search"]
    Web["External map tiles"]
    Browser -->|Page and API requests| Flask
    Browser -->|Map tiles| Web
    Flask -->|Station queries| Mongo
    Flask -->|Route requests| OSRM
    Flask -->|Address queries| Search
    OSRM -->|Reads| Graph
```

OSRM computes driving routes. The separate analysis graph uses OSMnx segment
lengths and directed shortest-distance searches to measure street accessibility.
Flask serves geographic aggregates from MongoDB for the Chart.js panel.

The page template loads the local browser modules with `defer`. Their entry
points are wired together in `static/app.js`.

| Browser module | Called by | Where its output appears |
| --- | --- | --- |
| `ui-copy.js` and `i18n.js` | The template loads the copy dictionary before language and theme initialization. The other modules use `Atlas.t` and locale formatters. | Controls, notices, numeric values, language picker and theme switch. |
| `cantons.js` | `app.js` calls `createCantons` and passes its features to the station map. | Canton outlines, two-letter labels and the highlight for a selected address. |
| `canton-pins.js` | `stations.js` calls `createCantonPins`. | Count markers on the national map, with leader lines where labels need to move. |
| `stations.js` | `app.js` calls `createStationMap` and forwards connector changes. | Canton drill-down, visible station pins and the station picker for shared coordinates. |
| `streets.js` | `app.js` calls `createStreetLayers` with the map and current start point. | Coloured roads, their units and legend, and values when pointing at a road. |
| `analysis.js` | `app.js` calls `createAnalysis` and supplies endpoint, route and station selections. | The statistics tab, Chart.js diagrams, accessible values and station details. Chart.js loads on first opening this tab. |
| `app.js` | Loaded last by `templates/index.html`. | Full-screen Leaflet map, address search, route planner, navigation and shared filter. |

## Processes, threads, and locks

A **process** is a running program. **Threads** are execution paths within a
process and can share its memory. The main application pieces are:

| Process | When it runs | Responsibility |
| --- | --- | --- |
| Python `run.py` | Setup through shutdown | Orchestrates preparation, imports data, and hosts Flask/Werkzeug in the same process. |
| Osmium and OSRM preparation tools | Only while preparing data, one command at a time | Filter maps and build the graph, then exit. |
| `osrm-routed` | While the app is running | Answer driving-route requests using the prepared graph. |
| `mongod` | While the managed database is running | Store and query amenity documents. An external database may outlive the app. |
| Browser | While the page is open | Display the map and send API requests. |

In Docker mode, each preparation command runs in a temporary container; OSRM
and MongoDB each run in their own service container. There are also host-side
Docker CLI processes and the Docker engine. Native mode starts the tool and
service executables directly. `download_osm.py` and `import_osm.py` are called as
Python functions by the launcher, not kept running as separate services.

Within the Python process, setup/importing run on the main thread. Once the app
is ready, that thread monitors services and handles shutdown. A server thread
runs Werkzeug's request loop, and request threads handle concurrent HTTP calls.
PyMongo and other libraries can create additional background threads, so there
is no fixed total thread count.

OSRM is configured with **two worker threads** by default; `--osrm-threads`
changes this for preparation and serving. Osmium uses a bounded worker pool and
small queues. Worker settings do not describe every internal thread a tool may
create. Docker also limits preparation CPU usage to two CPUs for Osmium and to
`--osrm-threads` CPUs for OSRM.

Two application locks protect shared work:

- `run.py` uses an OS file lock on `.local/app.lock` during environment setup and
  throughout the application session. Competing launchers in the same checkout
  fail instead of changing the same files or recovering each other's containers.
  Unix uses `fcntl.flock`; Windows uses `msvcrt.locking`. The file may remain after
  shutdown; its existence alone does not mean the OS lock is held.
- `routing.py` uses `threading.Lock` around the shared address-search cache.
  Request threads briefly wait while another thread reads/updates cache entries
  and their recency order. The geo.admin.ch network call happens outside the
  lock. This cache holds up to 256 queries for one hour and is lost on restart.

## Region, saved data, and refresh

A **bounding box** (`bbox`) is a rectangle in **south, west, north, east** order.
The inner box defines where users may choose route endpoints. Its default is
**45.3, 5.5, 48.3, 11.0**, covering Switzerland, Liechtenstein, and nearby parts
of France, Germany, Italy, and Austria.

```text
python3 run.py --bbox 47.4 7.3 47.9 8.0 --padding 0.2
```

Use your configured Python command on Windows, for example `py` instead of
`python3`. The outer road box is derived from the inner box. Default padding
`0.1` adds 10% of the inner height to both north and south, and 10% of its width
to both west and east. This permits driving detours outside the selectable area.
Changing the bounds or padding prepares the corresponding data; use the same
arguments on subsequent launches to reuse it.

| Saved item | Location | Reuse behavior |
| --- | --- | --- |
| Original downloads and verification records | `data/sources/` | Unchanged verified files avoid downloading and full checksum reads. |
| Selected source date and files | `data/routing/sources.json` | Retries keep the same dated sources after an interruption. |
| Completed per-source filters | `data/routing/filtered/` | Reused after a later merge or graph-building failure. |
| Finished graph and amenity snapshot | `data/routing/builds/<build-id>/` | `data/routing/manifest.json` selects a completed build matching the settings and profile. |
| Imported amenities and import markers | MongoDB | Matching snapshot hashes normally skip repeated database writes. |

Source downloads are checksum-checked while streaming to disk. Their verification
records include size and filesystem timestamps; matching metadata skips a full
reread. This is a cache check, not a fresh integrity scan. `--verify-data` forces
source checks again. Import checks still read the snapshot to calculate its
hash, even when database writes can be skipped.

Completed source filters survive retries, but unfinished merge/crop/graph work
may need to run again. Original source files are retained for future analysis.
All `data/` paths follow `--data-dir` when supplied.

| Option | Use |
| --- | --- |
| `--refresh` | Select newer OSM sources and rebuild the prepared network. |
| `--snapshot-date YYYY-MM-DD` | Select a common dated Geofabrik snapshot. |
| `--source-pbf /path/to/region.osm.pbf` | Use a local extract covering the outer box, with complete road references. |
| `--prepare-only` | Prepare data and exit without starting application services. |
| `--course-file /path/to/osm-output.json` | Import an optional course snapshot before regional amenities. Otherwise `data/osm-output.json` is used if present. |
| `--reimport` | Repeat imports even when snapshot hashes match. |
| `--verify-data` | Recheck source checksums and map-date headers. |
| `--data-dir /path/to/data` | Choose where downloads and prepared files are stored. |

The course snapshot is not downloaded automatically. Use `python3 run.py --help`
for all options.

## Using the map and API

Choose endpoints using address search, a map click, coordinates, or a charging
station detail panel. Selecting the second endpoint calculates a route. Swap the
endpoints or reset the planner to start again. The Swiss overview shows one count per canton. Select a canton to reveal its
individual stations, or zoom directly into any part of the imported region.
Only stations sharing the same mapped coordinates share a local pin.
geo.admin.ch address search covers **Switzerland and Liechtenstein**; elsewhere
in the configured box, use map clicks or coordinates.

OSRM connects each endpoint to a drivable road within **250 metres**. The map
shows these access points and any offsets; dashed connections are not driven
segments and are excluded from the displayed time and distance.

The `public-car-duration-v1` profile minimizes modeled driving time using OSRM's
Multi-Level Dijkstra routing. It uses speed tags, road-class estimates, and
modeled turn delays, respecting supported one-way and turn restrictions.
Private, destination-only, customer-only, and other explicitly restricted roads
are excluded. Toll roads are allowed; ferries and car trains are excluded.
Times do not include live traffic. Departure-time access restrictions, current
closures, charger availability, and charging prices are not evaluated.

### Statistics and street overlays

- With no endpoint, statistics cover mapped Swiss territory. With one endpoint,
  its canton defines the study area. A completed route uses a 1 km corridor on
  either side of the actual path. Counts refer to available records in the
  imported snapshot, including on custom regional builds.
- **Einrichtungen bei Ladestationen** measures the share of selected stations
  with a mapped toilet, drinking water point, restaurant, café, parking or
  pharmacy within 500 m straight-line distance. Each station counts once per
  category, including when the facility is just across the study-area boundary.
  Canton and route charts include a Swiss reference for the same connector
  selection. The chart's value list includes numerators and denominators.
- For a completed route, **Strecke in Stationsnähe** measures what share of its
  length comes within 1 km straight-line distance of a matching station, and
  the longest continuous gap. The calculation intersects the route with the
  stations’ 1 km circles in the Swiss LV95 grid, following the segments in
  travel order. Repeated traversals count each time. Reaching a station by road
  may require a longer detour.
- **Einrichtungen im Gebiet** counts all mapped amenities in the study area,
  regardless of their distance to a charger. The raw area totals stay the same
  when the connector selection changes. The canton distance histogram measures
  the straight-line distance from the selected address to each matching station.
- **Verteilung der Ladeleistung** groups each station's highest documented
  power into four bands split at 22, 50 and 150 kW. It reports the median,
  middle 50% and the number of stations with usable power data. Selecting a
  connector restricts the station population. Power still describes the
  highest rating reported for the whole station.
- Use **Ebenen und Filter → Steckertyp** to select Type 2 AC, CCS, CHAdeMO,
  Type 1 AC, legacy Tesla / NACS, other reported connectors or unknown hardware.
  A station offering multiple families qualifies under each. Type 2 includes
  European Tesla Destination tags. Explicit Tesla CCS tags belong to CCS.
  These classifications use the reported socket hardware, independent of operator.
- Select a station to see its recorded capacity, connector counts or presence,
  maximum reported output, original tags, and amenities within 500 m. The
  nearest example in each category includes its straight-line distance.
  Regional totals include the number of stations reporting capacity and power.
- Under **Ebenen und Filter → Strassennetz**, either overlay works at the
  national scale. The country view shows motorways and trunk roads. Regional
  views add primary roads, then secondary and tertiary roads and links. At
  neighbourhood scale the map includes side streets, and close views show
  individual sections. The server also considers the viewport size
  and road density when choosing detail. The legend identifies the current level.
  At overview scales, the colour represents the mean of the reachable section
  values in a geographic cell, weighted by road length. Pointing at a road
  shows the reachable share when only part of the cell is reachable. At street
  scale the value is the directed driving cost at that section's midpoint.
  Unreachable values use a dashed line.
- With a connector selected, the distance overlay measures driving distance
  to the nearest station reporting that family. The driving route and energy
  from the start are independent of the connector filter.
  The shortest-distance estimate may follow a different path from the fastest
  OSRM route. The charger layer considers regional snapshot chargers that can be
  matched to a street within 250 m. Coverage ends at the edge of the prepared
  extract. The overlays omit turn restrictions, slope and live traffic.
- The editable vehicle consumption defaults to **18 kWh/100 km**. The route
  estimate uses the displayed driving distance. The street energy overlay uses
  shortest driving distance from the start. Both compute kWh as km × consumption
  / 100, with no assumption about battery size or charging speed. The energy
  colour scale adapts to the visible streets; the legend gives the local kWh
  thresholds.

| Endpoint | Result |
| --- | --- |
| `GET /api/stations` | Charging nodes without explicit `motorcar=no` or `motor_vehicle=no`. |
| `GET /api/station-pins?bbox=s,w,n,e` | Compact station pins for the visible area. Accepts an optional `connector` family. |
| `GET /api/geocode?q=...` | Up to five address candidates with a label, latitude, and longitude. |
| `GET /api/stations/<id>` | Charger profile, original tags, amenities within 500 m and nearest examples. |
| `GET /api/statistics/cantons` | Per-canton counts and station IDs for map drill-down. Accepts an optional `connector` family. |
| `GET /api/cantons` | Simplified cantonal display boundaries. |
| `POST /api/statistics` | Send `{}`, `{"location":{"lat":…,"lon":…}}` or `{"geometry":<GeoJSON LineString>}` for Switzerland, a canton or a route. Each accepts an optional `connector` field. |
| `POST /api/heatmap` | Supply `mode` (`charger_distance` or `origin_energy`), `bbox` (south, west, north, east) and optional map `zoom`. Distance accepts `connector`. Energy takes `origin` and optional `consumption` in kWh/100 km. GeoJSON includes `detail`, `aggregation`, `unit` and legend thresholds. |
| `GET /api/routing-info` | Selectable/routing bounds, snapping limit, and dataset metadata. |
| `POST /api/routes` | Given `origin` and `destination` with numeric `lat`/`lon`, return route geometry, metres, seconds, and requested/snapped endpoints. |

GeoJSON route geometry uses **longitude, latitude** order. Request objects use
named `lat`/`lon` fields. Invalid input, unsupported locations, disconnected
roads, and unavailable services have distinct errors. Station, address-search,
and routing errors are displayed independently.

Imports validate IDs, coordinates, and BSON documents before writing. Documents
store string `_id`, numeric `lat`/`lon`, and original fields under `tags`, including
dotted OSM tag names. Batched upserts update matching IDs without duplicates;
records absent from a later snapshot are not deleted. Regional amenities take
precedence over the optional course snapshot for matching IDs. Amenities mapped
only as ways or relations are not included in this point-based import.

## Optional tools and native installation

The normal startup uses Geofabrik. The older Overpass downloader remains
available for small manual charging-node supplements. With `.venv` active:

```text
python -m src.download_osm data/charging-region.json --bbox 47.4 7.3 47.9 8.0
python -m src.import_osm data/charging-region.json
```

For imports into the launcher's database, set `MONGODB_URI` to
`mongodb://127.0.0.1:27018` first. Standalone scripts otherwise default to port
27017.

To use `--backend native`, install **MongoDB Community 8.0**, **Osmium Tool**, and
**OSRM 26.10.0**. Put `mongod`, `osmium`, `osrm-extract`, `osrm-partition`,
`osrm-customize`, and `osrm-routed` on `PATH`. The launcher also recognizes
`.tools/mongodb/bin/mongod` from the older macOS/Linux setup.

| System | Native installation guidance |
| --- | --- |
| macOS | Homebrew provides `osrm-backend` and `osmium-tool`; check that OSRM matches the pinned version. Follow the [MongoDB macOS guide](https://www.mongodb.com/docs/v8.0/tutorial/install-mongodb-on-os-x/). Package availability depends on OS and CPU; a source build may be needed. |
| Linux | Follow the [MongoDB distribution guide](https://www.mongodb.com/docs/v8.0/administration/install-on-linux/), install Osmium Tool, and build/install the pinned version using the [OSRM build instructions](https://github.com/Project-OSRM/osrm-backend/wiki/Building-OSRM). |
| Windows | Use WSL2 and follow the Linux instructions inside WSL. Direct Windows execution requires compatible native builds of all tools and their dependencies. |

Supply the matching upstream OSRM `profiles` directory containing `car.lua` and
`lib/`, not the project's custom profile file:

```text
python3 run.py --backend native --osrm-profile-dir /path/to/osrm-backend/profiles
```

On direct Windows installations, for example:

```text
py run.py --backend native --osrm-profile-dir "C:\tools\osrm-backend\profiles"
```

`OSRM_PROFILE_DIR` can supply the same directory. Native mode still manages
startup and Ctrl+C shutdown. Installing a Python OSRM HTTP client does not
install the command-line tools needed for graph preparation.

Docker MongoDB uses the named volume `pm3-<checkout hash>-mongo`; native MongoDB
uses `.local/mongodb-app`. Switching backends imports into separate database
storage. Keep downloaded data, generated graphs, database files, binaries, and
credentials out of Git.

## Tests and observed results

After the environment is created, run the offline tests:

```text
# macOS / Linux
.venv/bin/python -m pytest

# Windows
.venv\Scripts\python.exe -m pytest
```

To test before launching, create `.venv` with `python3 -m venv .venv` or
`py -m venv .venv`, then use that environment's Python with
`-m pip install -r requirements.txt`.

The optional integration checks build and query a tiny real road graph:

```text
docker build -t pm3-routing-test -f Dockerfile.routing .
```

Set `OSRM_INTEGRATION=1`, then run the environment's Python with
`-m pytest tests/test_osrm_integration.py`. `OSRM_IMAGE` can select an existing
routing image. These checks download no map data and write no MongoDB records.
GitHub Actions is configured to run offline tests on Linux, Windows, and macOS,
and the Docker integration checks on Linux.

### Map performance on the prepared Swiss snapshot

The following local Chromium comparison used the same snapshot and a 1440 × 900
viewport. It replaced external base-map tiles with fixed images. Transfer sizes
cover API response bodies. Times are medians across three page loads.

| Measurement | Before | After |
| --- | ---: | ---: |
| API data to show the initial canton pins | 3.26 MB | 59 kB |
| Page navigation to 26 visible canton pins | 541 ms | 288 ms |
| Small pan in Zürich, through the next animation frame | 36 ms | 7.9 ms |
| Zürich station marker elements retained during that pan | 0 of 375 | 375 of 375 |

The nationwide heatmap query for the Swiss bounding box returned 427 motorway
and trunk-road groups. In central Zürich the full-width, padded viewport
returned 1,186 groups containing neighbourhood roads at zoom 14 and 9,456
individual sections at zoom 15. A first energy request from a new Zürich
origin took about 3.3 s. The backend reuses a recent origin's distance field
when changing the viewport or vehicle consumption.

### Preparation and routing checks

| Observation | What it establishes |
| --- | --- |
| Offline tests and the two real Osmium/OSRM integration checks have passed locally. | Validation, routing rules, overlapping-source handling, cache reuse, and launcher cleanup are covered. |
| Default-region preparation has produced a published manifest, graph files, and amenity snapshot. | The regional preparation pipeline completed; this does not establish a portable RAM requirement or browser performance. |
| Keeping unrelated OSM data through processing made preparation expensive. | Filtering each source before merging reduced the data carried into later stages. |
| Earlier regional builds were killed for running out of memory, including after filtering and reducing worker threads. | Those optimizations alone do not guarantee a graph will fit; compressed file size is not a RAM estimate. |
| Cloud-only project/environment files caused failed reads and Python imports. | Source files and the Python environment must be locally available before startup. |

A confirmed Docker out-of-memory message concerns RAM, not the disk-image size
limit. Swap can provide slower extra memory; increasing disk capacity alone does
not resolve RAM exhaustion. Exit code 137 by itself only establishes that the
process was killed. Detailed RAM requirements and a budget for normal operation
have not yet been established. Silent periods during OSRM extraction can occur;
its last log line is not a progress percentage.

For a browser smoke check, start the app, find two addresses, calculate a route,
try map-selected endpoints, then verify Ctrl+C cleanup and reuse on the next
launch. This remains separate from the automated synthetic checks.

Map and road data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
Address data © swisstopo, subject to the
[geo.admin.ch terms of use](https://www.geo.admin.ch/en/general-terms-of-use-fsdi).

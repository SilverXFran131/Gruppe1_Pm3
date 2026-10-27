/* global L, jQuery */
"use strict";

(function () {
  const initialCenter = [46.8182, 8.2275];
  const initialZoom = 7;
  const status = document.getElementById("load-status");
  const count = document.getElementById("station-count");
  const countNote = document.getElementById("station-count-note");
  const retryButton = document.getElementById("retry-button");
  const tileStatus = document.getElementById("map-tile-status");
  const routeStatus = document.getElementById("route-status");
  const routeResult = document.getElementById("route-result");
  const calculateButton = document.getElementById("calculate-route");
  const selectionStatus = document.getElementById("map-selection-status");
  const endpoints = { origin: null, destination: null };
  const endpointNames = { origin: "Start", destination: "Destination" };
  const controls = {};
  Object.keys(endpoints).forEach(function (kind) {
    controls[kind] = {};
    ["search", "search-button", "search-status", "results", "selected", "pick", "coordinates", "lat", "lon"].forEach(function (name) {
      controls[kind][name] = document.getElementById(kind + "-" + name);
    });
    controls[kind].revision = 0;
    controls[kind].request = null;
  });
  let map;
  let stationLayer;
  let endpointLayer;
  let routeLayer;
  let snapLayer;
  let pickMode = null;
  let mapInteracted = false;
  let routeRevision = 0;
  let routeRequest = null;
  let loading = false;
  let reloadRequired = false;

  function validPoint(point) {
    return point && Number.isFinite(point.lat) && Number.isFinite(point.lon) &&
      point.lat >= -90 && point.lat <= 90 && point.lon >= -180 && point.lon <= 180;
  }

  function coordinateLabel(point) {
    return point.lat.toFixed(5) + ", " + point.lon.toFixed(5);
  }

  function setRouteStatus(message, state) {
    routeStatus.textContent = message;
    routeStatus.className = "route-status " + (state || "");
  }

  function errorMessage(xhr, fallback) {
    return xhr.responseJSON && typeof xhr.responseJSON.error === "string"
      ? xhr.responseJSON.error : fallback;
  }

  function invalidateRoute() {
    routeRevision += 1;
    if (routeRequest) {
      routeRequest.abort();
      routeRequest = null;
    }
    if (routeLayer) {
      routeLayer.clearLayers();
      snapLayer.clearLayers();
    }
    routeResult.hidden = true;
    calculateButton.disabled = false;
    calculateButton.textContent = "Calculate route";
  }

  function cancelSearch(kind) {
    const control = controls[kind];
    control.revision += 1;
    if (control.request) {
      control.request.abort();
      control.request = null;
    }
    control["search-button"].disabled = false;
    control.results.replaceChildren();
    control.results.hidden = true;
    control["search-status"].textContent = "";
  }

  function setPickMode(kind) {
    pickMode = kind;
    Object.keys(controls).forEach(function (key) {
      controls[key].pick.setAttribute("aria-pressed", String(key === kind));
    });
    selectionStatus.hidden = !kind;
    selectionStatus.textContent = kind ? "Click the map to choose your " + endpointNames[kind].toLowerCase() + ". Select the same button again to cancel." : "";
    document.getElementById("map").classList.toggle("selecting-point", Boolean(kind));
  }

  function renderEndpoints() {
    endpointLayer.clearLayers();
    Object.keys(endpoints).forEach(function (kind) {
      const point = endpoints[kind];
      controls[kind].selected.textContent = point
        ? (point.label || coordinateLabel(point))
        : "No " + endpointNames[kind].toLowerCase() + " selected.";
      if (point) {
        L.marker([point.lat, point.lon], {
          icon: L.divIcon({
            className: "endpoint-marker " + kind + "-marker",
            html: kind === "origin" ? "S" : "D",
            iconSize: [28, 28],
            iconAnchor: [14, 14]
          }),
          title: endpointNames[kind] + ": " + (point.label || coordinateLabel(point)),
          alt: endpointNames[kind],
          bubblingMouseEvents: false
        }).addTo(endpointLayer);
      }
    });
  }

  function setEndpoint(kind, point, label, pan) {
    cancelSearch(kind);
    invalidateRoute();
    endpoints[kind] = { lat: point.lat, lon: point.lon, label: label || coordinateLabel(point) };
    controls[kind].lat.value = String(point.lat);
    controls[kind].lon.value = String(point.lon);
    controls[kind].search.value = label || "";
    mapInteracted = true;
    renderEndpoints();
    setPickMode(null);
    setRouteStatus(endpoints.origin && endpoints.destination
      ? "Start and destination selected. Calculate your route."
      : endpointNames[kind] + " selected. Choose your " + (kind === "origin" ? "destination" : "start") + ".");
    if (pan) {
      map.setView([point.lat, point.lon], Math.max(map.getZoom(), 12));
    }
  }

  function readCoordinates(kind) {
    const control = controls[kind];
    if (!control.lat.value.trim() || !control.lon.value.trim()) {
      return null;
    }
    const point = { lat: Number(control.lat.value), lon: Number(control.lon.value) };
    return validPoint(point) ? point : null;
  }

  function searchAddress(kind) {
    const control = controls[kind];
    cancelSearch(kind);
    const query = control.search.value.trim();
    if (query.length < 3) {
      control["search-status"].textContent = "Enter at least three characters to search.";
      return;
    }
    const revision = control.revision;
    control["search-status"].textContent = "Searching addresses…";
    control["search-button"].disabled = true;
    control.request = jQuery.ajax({ url: "/api/geocode", data: { q: query }, dataType: "json", timeout: 15000 })
      .done(function (response) {
        if (revision !== control.revision) { return; }
        if (!response || !Array.isArray(response.results) || !response.results.every(function (point) {
          return validPoint(point) && typeof point.label === "string";
        })) {
          control["search-status"].textContent = "The address search returned an invalid response. Please retry.";
          return;
        }
        response.results.forEach(function (point) {
          const item = document.createElement("li");
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = point.label;
          button.addEventListener("click", function () {
            setEndpoint(kind, point, point.label, true);
            control.pick.focus();
          });
          item.appendChild(button);
          control.results.appendChild(item);
        });
        control.results.hidden = response.results.length === 0;
        control["search-status"].textContent = response.results.length
          ? "Select an address from the results."
          : "No addresses found. Try another search or choose a point on the map.";
      })
      .fail(function (xhr, textStatus) {
        if (revision !== control.revision || textStatus === "abort") { return; }
        control["search-status"].textContent = errorMessage(xhr, "Address search is unavailable. Choose a point on the map or enter coordinates.");
      })
      .always(function () {
        if (revision === control.revision) {
          control.request = null;
          control["search-button"].disabled = false;
        }
      });
  }

  function formatDistance(meters) {
    return meters >= 1000 ? (meters / 1000).toFixed(1) + " km" : Math.round(meters) + " m";
  }

  function formatDuration(seconds) {
    if (seconds > 0 && seconds < 60) { return "Less than 1 min"; }
    const minutes = Math.round(seconds / 60);
    return minutes >= 60 ? Math.floor(minutes / 60) + " h " + minutes % 60 + " min" : minutes + " min";
  }

  function validRoute(response) {
    return response && Number.isFinite(response.distance_m) && response.distance_m >= 0 &&
      Number.isFinite(response.duration_s) && response.duration_s >= 0 &&
      response.geometry && response.geometry.type === "LineString" &&
      Array.isArray(response.geometry.coordinates) && response.geometry.coordinates.length >= 2 &&
      response.geometry.coordinates.every(function (coordinate) {
        return Array.isArray(coordinate) && validPoint({ lon: coordinate[0], lat: coordinate[1] });
      }) && [response.origin, response.destination].every(function (point) {
        return point && validPoint(point.requested) && validPoint(point.snapped) &&
          Number.isFinite(point.snap_distance_m) && point.snap_distance_m >= 0;
      });
  }

  function renderRoute(response) {
    if (!validRoute(response)) {
      setRouteStatus("The routing service returned an invalid route. Please retry.", "error");
      return;
    }
    const route = L.geoJSON(response.geometry, { style: { color: "#c75a19", weight: 5, opacity: 0.9 } }).addTo(routeLayer);
    ["origin", "destination"].forEach(function (kind) {
      const point = response[kind];
      const requested = [point.requested.lat, point.requested.lon];
      const snapped = [point.snapped.lat, point.snapped.lon];
      L.circleMarker(snapped, { radius: 4, color: "#77330e", weight: 2, fillColor: "white", fillOpacity: 1 })
        .bindTooltip(endpointNames[kind] + " road access point").addTo(snapLayer);
      if (point.snap_distance_m > 1) {
        L.polyline([requested, snapped], { color: "#77330e", weight: 2, dashArray: "4 5" })
          .bindTooltip("Connection to road access point; not part of the calculated route").addTo(snapLayer);
      }
    });
    document.getElementById("route-duration").textContent = formatDuration(response.duration_s);
    document.getElementById("route-distance").textContent = formatDistance(response.distance_m);
    document.getElementById("route-snap-notice").textContent =
      "Road access points are " + Math.round(response.origin.snap_distance_m) + " m from the selected start and " +
      Math.round(response.destination.snap_distance_m) + " m from the destination. Time and distance cover the road route only; dashed connections are not routed.";
    routeResult.hidden = false;
    mapInteracted = true;
    map.fitBounds(route.getBounds().extend([response.origin.requested.lat, response.origin.requested.lon])
      .extend([response.destination.requested.lat, response.destination.requested.lon]), { padding: [35, 35], maxZoom: 15 });
    setRouteStatus("Route ready. The orange line shows your driving route.", "success");
  }

  function calculateRoute(event) {
    event.preventDefault();
    invalidateRoute();
    const origin = readCoordinates("origin");
    const destination = readCoordinates("destination");
    if (!origin || !destination) {
      const kind = origin ? "destination" : "origin";
      controls[kind].coordinates.open = true;
      controls[kind].lat.focus();
      setRouteStatus("Choose a valid " + endpointNames[kind].toLowerCase() + ". Latitude must be between −90 and 90 and longitude between −180 and 180.", "error");
      return;
    }
    setPickMode(null);
    const revision = routeRevision;
    calculateButton.disabled = true;
    calculateButton.textContent = "Calculating…";
    setRouteStatus("Finding your driving route…");
    routeRequest = jQuery.ajax({
      url: "/api/routes", method: "POST", contentType: "application/json", dataType: "json", timeout: 30000,
      data: JSON.stringify({ origin: origin, destination: destination })
    }).done(function (response) {
      if (revision !== routeRevision) { return; }
      try {
        renderRoute(response);
      } catch (error) {
        routeLayer.clearLayers();
        snapLayer.clearLayers();
        routeResult.hidden = true;
        setRouteStatus("The route could not be displayed. Please retry.", "error");
      }
    }).fail(function (xhr, textStatus) {
      if (revision !== routeRevision || textStatus === "abort") { return; }
      setRouteStatus(errorMessage(xhr, textStatus === "timeout" ? "Routing took too long. Please retry." : "The routing service is unavailable. Please retry."), "error");
    }).always(function () {
      if (revision === routeRevision) {
        routeRequest = null;
        calculateButton.disabled = false;
        calculateButton.textContent = "Calculate route";
      }
    });
  }

  function loadCoverage() {
    const coverageStatus = document.getElementById("routing-coverage-status");
    jQuery.ajax({ url: "/api/routing-info", dataType: "json", timeout: 15000 })
      .done(function (response) {
        const bounds = response && response.bbox;
        if (!Array.isArray(bounds) || bounds.length !== 4 ||
          !validPoint({ lat: bounds[0], lon: bounds[1] }) || !validPoint({ lat: bounds[2], lon: bounds[3] }) ||
          bounds[0] >= bounds[2] || bounds[1] >= bounds[3]) {
          coverageStatus.textContent = "Routing coverage could not be displayed. You can still select points and try a route.";
          return;
        }
        L.rectangle([[bounds[0], bounds[1]], [bounds[2], bounds[3]]], {
          color: "#697b89", weight: 2, dashArray: "6 6", fill: false, interactive: false
        }).addTo(map);
        coverageStatus.textContent = "The dashed grey outline marks routing coverage. Choose both endpoints inside it.";
      }).fail(function (xhr) {
        coverageStatus.textContent = errorMessage(xhr, "Routing coverage is unavailable. You can still select points and try a route.");
      });
  }

  function setStatus(message, state) {
    status.textContent = message;
    status.className = "load-status " + state;
  }

  function clearStations() {
    if (stationLayer) {
      stationLayer.clearLayers();
    }
    count.textContent = "—";
    countNote.textContent = "Snapshot not loaded.";
  }

  function showError(message, requiresReload) {
    clearStations();
    setStatus(message, "error");
    reloadRequired = Boolean(requiresReload);
    retryButton.textContent = reloadRequired ? "Reload page" : "Retry";
    retryButton.hidden = false;
    retryButton.disabled = false;
  }

  function tagValue(tags, key) {
    const value = tags[key];
    return typeof value === "string" && value.trim() ? value : "Unknown";
  }

  function stationPopup(station) {
    const popup = document.createElement("div");
    popup.className = "station-popup";
    const heading = document.createElement("h3");
    heading.textContent = tagValue(station.tags, "name");
    popup.appendChild(heading);

    const details = document.createElement("dl");
    ["operator", "access"].forEach(function (key) {
      const label = document.createElement("dt");
      label.textContent = key === "operator" ? "Operator" : "Access";
      const value = document.createElement("dd");
      value.textContent = tagValue(station.tags, key);
      details.append(label, value);
    });
    popup.appendChild(details);
    const actions = document.createElement("div");
    actions.className = "station-actions";
    ["origin", "destination"].forEach(function (kind) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = kind === "origin" ? "Use as start" : "Use as destination";
      button.addEventListener("click", function (event) {
        event.stopPropagation();
        const name = tagValue(station.tags, "name");
        setEndpoint(kind, station, name === "Unknown" ? "Charging station " + station.id : name, false);
        map.closePopup();
      });
      actions.appendChild(button);
    });
    popup.appendChild(actions);
    return popup;
  }

  function validStation(station) {
    return station && Number.isFinite(station.lat) && Number.isFinite(station.lon) &&
      station.lat >= -90 && station.lat <= 90 && station.lon >= -180 && station.lon <= 180 &&
      station.tags && typeof station.tags === "object" && !Array.isArray(station.tags);
  }

  function renderStations(response) {
    if (!response || !Array.isArray(response.stations) || !response.stations.every(validStation)) {
      showError("The server returned an invalid station snapshot. Please retry.", false);
      return;
    }

    const stations = response.stations;
    stations.forEach(function (station) {
      L.circleMarker([station.lat, station.lon], {
        radius: 5,
        color: "#075d6b",
        weight: 1,
        fillColor: "#158b99",
        fillOpacity: 0.8,
        bubblingMouseEvents: false
      }).bindPopup(stationPopup(station)).addTo(stationLayer);
    });

    count.textContent = stations.length.toLocaleString();
    if (stations.length === 0) {
      countNote.textContent = "No matching stations are present in this snapshot.";
      setStatus("The snapshot contains no car-compatible charging stations.", "empty");
      retryButton.textContent = "Reload stations";
      retryButton.hidden = false;
      return;
    }

    if (!mapInteracted && !endpoints.origin && !endpoints.destination) {
      map.fitBounds(L.latLngBounds(stations.map(function (station) {
        return [station.lat, station.lon];
      })), { padding: [24, 24], maxZoom: 14 });
    }
    countNote.textContent = "Station locations from the imported snapshot.";
    setStatus("Snapshot loaded. Select a station to view its recorded details.", "success");
    retryButton.hidden = true;
  }

  function loadStations() {
    if (loading) {
      return;
    }
    loading = true;
    clearStations();
    countNote.textContent = "Loading the imported OSM snapshot.";
    setStatus("Loading the station snapshot…", "loading");
    retryButton.hidden = true;
    retryButton.disabled = true;

    jQuery.ajax({ url: "/api/stations", method: "GET", dataType: "json", timeout: 15000 })
      .done(function (response) {
        try {
          renderStations(response);
        } catch (error) {
          showError("The charging map could not display the snapshot. Please retry.", false);
        }
      })
      .fail(function (xhr, textStatus) {
        const message = textStatus === "timeout"
          ? "Loading the station snapshot took too long. Please retry."
          : "The station snapshot could not be loaded. Please retry.";
        showError(message, false);
      })
      .always(function () {
        loading = false;
        retryButton.disabled = false;
      });
  }

  retryButton.addEventListener("click", function () {
    if (reloadRequired) {
      window.location.reload();
    } else {
      loadStations();
    }
  });

  if (!window.jQuery || !window.L || typeof window.L.map !== "function") {
    showError("The map libraries could not be loaded. Check your connection and reload the page.", true);
    setRouteStatus("The map libraries could not be loaded. Reload the page to use routing.", "error");
    calculateButton.disabled = true;
    return;
  }

  try {
    map = L.map("map", { preferCanvas: true }).setView(initialCenter, initialZoom);
    stationLayer = L.layerGroup().addTo(map);
    routeLayer = L.layerGroup().addTo(map);
    snapLayer = L.layerGroup().addTo(map);
    endpointLayer = L.layerGroup().addTo(map);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).on("tileerror", function () {
      tileStatus.textContent = "Base map tiles could not load. Station locations can still be displayed.";
      tileStatus.hidden = false;
    }).addTo(map);
  } catch (error) {
    showError("The map could not be initialized. Please reload the page.", true);
    setRouteStatus("The map could not be initialized. Reload the page to use routing.", "error");
    calculateButton.disabled = true;
    return;
  }

  Object.keys(controls).forEach(function (kind) {
    const control = controls[kind];
    control["search-button"].addEventListener("click", function () { searchAddress(kind); });
    control.search.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        searchAddress(kind);
      }
    });
    control.search.addEventListener("input", function () {
      cancelSearch(kind);
      invalidateRoute();
      endpoints[kind] = null;
      control.lat.value = "";
      control.lon.value = "";
      renderEndpoints();
      setRouteStatus("Search and select a " + endpointNames[kind].toLowerCase() + " address, or choose a point on the map.");
    });
    [control.lat, control.lon].forEach(function (input) {
      input.addEventListener("input", function () {
        cancelSearch(kind);
        invalidateRoute();
        control.search.value = "";
        endpoints[kind] = readCoordinates(kind);
        mapInteracted = true;
        renderEndpoints();
        setRouteStatus("Coordinates changed. Calculate the route when both endpoints are ready.");
      });
    });
    control.pick.addEventListener("click", function () {
      setPickMode(pickMode === kind ? null : kind);
      if (pickMode) { document.getElementById("map").focus({ preventScroll: false }); }
    });
  });
  map.on("click", function (event) {
    if (pickMode) { setEndpoint(pickMode, { lat: event.latlng.lat, lon: event.latlng.lng }, "", false); }
  });
  map.on("dragstart zoomstart", function () { mapInteracted = true; });
  document.getElementById("map").addEventListener("keydown", function (event) {
    if (event.key === "Escape") { setPickMode(null); }
  });
  document.getElementById("route-form").addEventListener("submit", calculateRoute);
  document.getElementById("clear-route").addEventListener("click", function () {
    invalidateRoute();
    Object.keys(controls).forEach(function (kind) {
      cancelSearch(kind);
      endpoints[kind] = null;
      controls[kind].search.value = "";
      controls[kind].lat.value = "";
      controls[kind].lon.value = "";
    });
    renderEndpoints();
    setPickMode(null);
    setRouteStatus("Choose a start and destination.");
  });
  document.getElementById("swap-route").addEventListener("click", function () {
    invalidateRoute();
    const previousOrigin = endpoints.origin;
    endpoints.origin = endpoints.destination;
    endpoints.destination = previousOrigin;
    Object.keys(controls).forEach(function (kind) {
      cancelSearch(kind);
      const point = endpoints[kind];
      controls[kind].search.value = point && point.label ? point.label : "";
      controls[kind].lat.value = point ? String(point.lat) : "";
      controls[kind].lon.value = point ? String(point.lon) : "";
    });
    renderEndpoints();
    setPickMode(null);
    setRouteStatus("Start and destination swapped. Calculate your route when both are selected.");
  });

  loadStations();
  loadCoverage();
}());

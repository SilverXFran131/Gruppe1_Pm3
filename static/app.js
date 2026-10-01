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
  let map;
  let stationLayer;
  let loading = false;
  let reloadRequired = false;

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
        fillOpacity: 0.8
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

    map.fitBounds(L.latLngBounds(stations.map(function (station) {
      return [station.lat, station.lon];
    })), { padding: [24, 24], maxZoom: 14 });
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
    map.setView(initialCenter, initialZoom);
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
    return;
  }

  try {
    map = L.map("map", { preferCanvas: true }).setView(initialCenter, initialZoom);
    stationLayer = L.layerGroup().addTo(map);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).on("tileerror", function () {
      tileStatus.textContent = "Base map tiles could not load. Station locations can still be displayed.";
      tileStatus.hidden = false;
    }).addTo(map);
  } catch (error) {
    showError("The map could not be initialized. Please reload the page.", true);
    return;
  }

  loadStations();
}());

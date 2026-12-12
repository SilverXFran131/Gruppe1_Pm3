/* global Atlas, L */
"use strict";

(() => {
  const {t, n, message, distance, RequestSlot, cancelled, stationName, element} = Atlas;
  const el = id => document.getElementById(id);
  const kinds = ["origin", "destination"];
  const endpoints = {origin: null, destination: null};
  const searches = {origin: new RequestSlot(), destination: new RequestSlot()};
  const routeRequest = new RequestSlot();
  let pick = null, route = null, routeTimer;
  let stationMap, map, routeLayer, endpointLayer, selectionLayer;
  let streets = () => {}, updateCanton = () => {}, zoomControl;
  const analysis = Atlas.createAnalysis({chooseEndpoint, showPanel, planFromStation, showCanton: code => updateCanton(code), clearSelected() {
    selectionLayer?.clearLayers();
  }});
  function showPanel(panel) {
    el("workbench").hidden = panel === "map";
    for (const name of ["map", "route", "statistics"]) {
      el("tab-" + name).setAttribute("aria-pressed", String(panel === name));
      if (name !== "map") el("panel-" + name).hidden = panel !== name;
    }
    el("workbench").scrollTop = 0;
    if (panel === "statistics") analysis.show();
    stationMap?.refreshOverview();
    if (panel !== "map") setPick(null);
  }
  document.querySelectorAll("[data-panel]").forEach(button => {
    button.addEventListener("click", () => { setPick(null); showPanel(button.dataset.panel); });
  });
  document.querySelector(".skip-link").onclick = () => showPanel("route");

  const coordLabel = p => p.lat.toFixed(5) + ", " + p.lon.toFixed(5);
  const valid = p => p && Number.isFinite(p.lat) && Math.abs(p.lat) <= 90 && Number.isFinite(p.lon) && Math.abs(p.lon) <= 180;
  function fit(bounds, maxZoom) {
    const panel = el("workbench").getBoundingClientRect();
    const mobile = window.matchMedia("(max-width: 650px)").matches;
    const top = document.querySelector(".masthead").offsetHeight;
    const left = mobile || !panel.width ? 16 : panel.right + 24;
    const bottom = mobile ? 70 + panel.height : 34;
    map.fitBounds(bounds, {paddingTopLeft: [left, top + 20], paddingBottomRight: [20, bottom], maxZoom, animate: false});
  }
  function setPick(kind) {
    if (kind) stationMap?.resetFocus();
    pick = kind;
    for (const key of kinds) el(key + "-pick").setAttribute("aria-pressed", String(key === kind));
    el("map").classList.toggle("selecting-point", Boolean(kind));
    el("map-selection-status").hidden = !kind;
    message(el("map-selection-status"), kind ? "pick_" + kind : "");
  }
  function cancelSearch(kind) {
    searches[kind].cancel();
    el(kind + "-search-button").disabled = false;
    el(kind + "-results").replaceChildren();
    el(kind + "-results").hidden = true;
    message(el(kind + "-search-status"), "");
  }
  async function search(kind) {
    cancelSearch(kind);
    const field = el(kind + "-search"), status = el(kind + "-search-status");
    const query = field.value.trim();
    if (query.length < 3) { message(status, "short_search"); return; }
    message(status, "searching");
    el(kind + "-search-button").disabled = true;
    try {
      const params = new URLSearchParams({q: query});
      const data = await searches[kind].load("/api/geocode?" + params);
      if (!Array.isArray(data.results) || !data.results.every(p => valid(p) && typeof p.label === "string")) throw new Error("address");
      const list = el(kind + "-results");
      for (const point of data.results) {
        const li = element("li"), button = element("button", point.label);
        button.type = "button";
        button.onclick = () => {
          chooseEndpoint(kind, point, point.label, true);
          el(kind + "-pick").focus();
        };
        li.append(button);
        list.append(li);
      }
      list.hidden = !data.results.length;
      message(status, data.results.length ? "select_address" : "no_addresses");
    } catch (error) {
      if (cancelled(error)) return;
      message(status, "geocoding_unavailable");
    } finally {
      if (!searches[kind].controller) el(kind + "-search-button").disabled = false;
    }
  }

  function drawEndpoints() {
    endpointLayer?.clearLayers();
    for (const kind of kinds) {
      const point = endpoints[kind];
      el(kind + "-selected").textContent = point ? coordLabel(point) : "";
      if (!point || !map) continue;
      const title = t(kind) + " · " + (point.label || coordLabel(point));
      L.marker([point.lat, point.lon], {title, alt: title, zIndexOffset: 900,
        icon: L.divIcon({className: "endpoint-marker " + kind + "-marker", html: kind === "origin" ? "A" : "B",
          iconSize: [28,28], iconAnchor: [14,14]})}).addTo(endpointLayer);
    }
  }
  function coordinate(kind) {
    const point = {lat: el(kind + "-lat").valueAsNumber, lon: el(kind + "-lon").valueAsNumber};
    return valid(point) ? point : null;
  }
  function resetRoute() {
    clearTimeout(routeTimer);
    routeRequest.cancel();
    route = null;
    routeLayer?.clearLayers();
    el("route-result").hidden = true;
    el("calculate-route").disabled = false;
    el("route-status").classList.remove("error");
  }
  function selectionChanged() {
    resetRoute();
    drawEndpoints();
    streets();
    const {origin, destination} = endpoints;
    if (origin && destination) {
      message(el("route-status"), "calculating");
      analysis.updateScope({pending:true});
      routeTimer = setTimeout(calculateRoute, 350);
    } else {
      const point = origin || destination;
      message(el("route-status"), origin ? "need_destination" : destination ? "need_origin" : "need_points");
      analysis.updateScope(point ? {location: {lat:point.lat, lon:point.lon}} : {});
    }
  }
  function writeEndpoint(kind, point) {
    cancelSearch(kind);
    endpoints[kind] = point;
    el(kind + "-search").value = point?.label || "";
    el(kind + "-lat").value = point?.lat ?? "";
    el(kind + "-lon").value = point?.lon ?? "";
  }
  function chooseEndpoint(kind, point, label, pan) {
    const {lat, lon} = point;
    writeEndpoint(kind, {lat, lon, label:label || coordLabel(point)});
    setPick(null);
    selectionChanged();
    if (pan && map) stationMap.resetFocus();
    if (pan && map) fit(L.latLngBounds([[lat, lon], [lat, lon]]), 14);
  }
  function updateTotals() {
    if (!route) return;
    const minutes = Math.round(route.duration_s / 60);
    let duration = n(minutes) + " min";
    if (route.duration_s > 0 && minutes === 0) duration = "< 1 min";
    if (minutes >= 60) duration = n(Math.floor(minutes / 60)) + " h " + n(minutes % 60) + " min";
    el("route-duration").textContent = duration;
    el("route-distance").textContent = distance(route.distance_m);
    const input = el("consumption");
    el("route-energy").textContent = input.value && input.validity.valid ? n(route.distance_m * input.valueAsNumber / 100000, 1) + " kWh" : "—";
    el("route-snap-notice").textContent = t("snap_notice", {start:distance(route.origin.snap_distance_m), end:distance(route.destination.snap_distance_m)});
  }
  async function calculateRoute(event) {
    event?.preventDefault();
    resetRoute();
    setPick(null);
    const origin = coordinate("origin"), destination = coordinate("destination");
    if (!origin || !destination) {
      const kind = origin ? "destination" : "origin";
      el(kind + "-coordinates").open = true;
      el(kind + "-lat").focus();
      message(el("route-status"), "bad_coordinates");
      return;
    }
    analysis.updateScope({pending:true});
    el("calculate-route").disabled = true;
    message(el("route-status"), "calculating");
    try {
      const data = await routeRequest.load("/api/routes", {origin, destination});
      if (data.geometry?.type !== "LineString" || !Number.isFinite(data.distance_m) || !Number.isFinite(data.duration_s)
          || !kinds.every(kind => valid(data[kind]?.snapped))) throw new Error("route");
      route = data;
      if (map) {
        stationMap.resetFocus();
        const line = L.geoJSON(data.geometry, {style:{color:"#b64d29", weight:5, opacity:0.95}, interactive:false}).addTo(routeLayer);
        for (const kind of kinds) {
          const p = data[kind], snapped = [p.snapped.lat,p.snapped.lon];
          if (p.snap_distance_m > 1) L.polyline([[p.requested.lat,p.requested.lon], snapped],
            {color:"#ac5435", weight:2, dashArray:"4 5", interactive:false}).addTo(routeLayer);
          L.circleMarker(snapped, {radius:3, color:"#914221", fillColor:"#fff", fillOpacity:1, interactive:false}).addTo(routeLayer);
        }
        fit(line.getBounds().extend([origin.lat,origin.lon]).extend([destination.lat,destination.lon]), 16);
      }
      updateTotals();
      el("route-result").hidden = false;
      message(el("route-status"), "route_ready");
      analysis.updateScope({geometry: data.geometry});
    } catch (error) {
      if (cancelled(error)) return;
      route = null;
      routeLayer?.clearLayers();
      const known = ["outside_region", "no_segment", "no_route"];
      const key = known.includes(error.code) ? error.code : "routing_unavailable";
      message(el("route-status"), key);
      el("route-status").classList.add("error");
      analysis.updateScope({pending:true, error:key});
    } finally {
      if (!routeRequest.controller) el("calculate-route").disabled = false;
    }
  }
  for (const kind of kinds) {
    const input = el(kind + "-search");
    el(kind + "-search-button").onclick = () => search(kind);
    input.onkeydown = event => {
      if (event.key === "Enter") { event.preventDefault(); search(kind); }
      if (event.key === "Escape") cancelSearch(kind);
    };
    input.oninput = () => {
      cancelSearch(kind);
      el(kind + "-lat").value = el(kind + "-lon").value = "";
      if (endpoints[kind]) { endpoints[kind] = null; selectionChanged(); }
    };
    for (const axis of ["lat", "lon"]) el(kind + "-" + axis).oninput = () => {
      cancelSearch(kind);
      input.value = "";
      endpoints[kind] = coordinate(kind);
      selectionChanged();
    };
    el(kind + "-pick").onclick = () => {
      if (!map) return;
      const next = pick === kind ? null : kind;
      if (next && window.matchMedia("(max-width: 650px)").matches) showPanel("map");
      setPick(next);
      if (next) el("map").focus({preventScroll:true});
    };
  }
  el("route-form").onsubmit = calculateRoute;
  el("clear-route").onclick = () => {
    kinds.forEach(kind => writeEndpoint(kind, null));
    setPick(null);
    selectionChanged();
  };
  el("swap-route").onclick = () => {
    const {origin, destination} = endpoints;
    writeEndpoint("origin", destination);
    writeEndpoint("destination", origin);
    setPick(null);
    selectionChanged();
  };

  function planFromStation(station) {
    writeEndpoint("destination", null);
    chooseEndpoint("origin", station, stationName(station), false);
    showPanel("map");
    setPick("destination");
    el("map").focus({preventScroll:true});
  }
  function selectMarker(station) {
    if (pick) {
      chooseEndpoint(pick, station, stationName(station), false);
      showPanel("route");
      return;
    }
    selectionLayer.clearLayers();
    L.circleMarker([station.lat,station.lon], {radius:14, color:"#d77546", fill:false, weight:3, interactive:false}).addTo(selectionLayer);
    analysis.selectStation(station);
  }
  function zoomLabels() {
    zoomControl?.remove();
    zoomControl = L.control.zoom({position:"bottomright", zoomInTitle:t("zoom_in_label"), zoomOutTitle:t("zoom_out_label")}).addTo(map);
  }
  async function loadCoverage() {
    try {
      const info = await new RequestSlot().load("/api/routing-info");
      const [s,w,north,e] = info.bbox;
      L.rectangle([[s,w],[north,e]], {color:"#727e78", weight:1, dashArray:"5 7", fill:false, interactive:false}).addTo(map);
      message(el("routing-coverage-status"), "coverage");
    } catch { message(el("routing-coverage-status"), "no_coverage"); }
  }
  function swissOverview() {
    fit(L.latLngBounds([[45.82,5.96],[47.81,10.49]]), 9);
  }
  function initMap() {
    map = L.map("map", {preferCanvas:true, zoomControl:false, zoomSnap:0.5, minZoom:5, maxZoom:19});
    swissOverview();
    map.attributionControl.setPrefix(false);
    zoomLabels();
    routeLayer = L.layerGroup().addTo(map);
    endpointLayer = L.layerGroup().addTo(map);
    selectionLayer = L.layerGroup().addTo(map);
    const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom:19, attribution:'© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    });
    let tileFailures = 0;
    tiles.on("loading", () => { tileFailures = 0; });
    tiles.on("tileerror", () => {
      tileFailures++;
      message(el("map-tile-status"), "tile_error");
      el("map-tile-status").hidden = false;
    }).on("load", () => { if (!tileFailures) el("map-tile-status").hidden = true; }).addTo(map);
    stationMap = Atlas.createStationMap(map, fit, selectMarker, swissOverview, code => {
      analysis.selectCanton(code);
    });
    updateCanton = Atlas.createCantons(map, data => stationMap.setFeatures(data));
    el("layers-control").addEventListener("toggle", () => stationMap.refreshOverview());
    streets = Atlas.createStreetLayers(map, () => endpoints.origin, updateTotals);
    map.on("click", event => {
      if (!pick) return;
      chooseEndpoint(pick, {lat:event.latlng.lat, lon:event.latlng.lng}, "", false);
      showPanel("route");
    });
    el("map").onkeydown = event => {
      if (event.key === "Escape" && pick) { const kind = pick; showPanel("route"); el(kind + "-pick").focus(); }
    };
    loadCoverage();
    window.addEventListener("atlas-language", () => {
      map.closePopup(); zoomLabels(); drawEndpoints(); updateTotals();
    });
  }
  const connector = el("connector-filter");
  function renderFilter() {
    const type = connector.selectedOptions[0].textContent;
    const indicator = el("filter-indicator");
    indicator.hidden = connector.value === "all";
    indicator.textContent = type;
    el("stats-connector").textContent = t("filter_summary", {type});
  }
  connector.addEventListener("change", () => {
    renderFilter();
    map?.closePopup();
    analysis.setConnector(connector.value);
    stationMap?.setConnector(connector.value);
    streets();
  });
  const layers = el("layers-control");
  const filterLink = el("stats-connector");
  let returnToStats = false;
  filterLink.onclick = () => {
    returnToStats = true;
    layers.open = true;
    layers.parentElement.scrollTop = 0;
    connector.focus({preventScroll:true});
  };
  layers.addEventListener("keydown", event => {
    if (event.key !== "Escape" || !layers.open) return;
    event.preventDefault();
    layers.open = false;
  });
  layers.addEventListener("toggle", () => {
    if (layers.open) return;
    if (returnToStats && !el("panel-statistics").hidden) filterLink.focus({preventScroll:true});
    else if (layers.contains(document.activeElement)) layers.querySelector("summary").focus({preventScroll:true});
    returnToStats = false;
  });
  window.addEventListener("atlas-language", renderFilter);
  renderFilter();
  if (window.L) initMap();
  else {
    message(el("load-status"), "map_error");
    el("load-status").classList.add("error");
    el("retry-button").hidden = false;
    el("retry-button").onclick = () => location.reload();
    for (const kind of kinds) el(kind + "-pick").disabled = true;
    el("heatmap-mode").disabled = true;
  }
  selectionChanged();
})();

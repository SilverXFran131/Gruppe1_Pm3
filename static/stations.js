/* global Atlas, L */
"use strict";

Atlas.createStationMap = function (map, fit, selectStation, swissOverview, onCantonSelected = () => {}) {
  const {t, n, message, element, stationName, RequestSlot, cancelled} = Atlas;
  const container = document.getElementById("map");
  const status = document.getElementById("load-status");
  const total = document.getElementById("station-count");
  const note = document.getElementById("station-count-note");
  const retry = document.getElementById("retry-button");
  const back = document.getElementById("canton-back");
  const clear = document.getElementById("canton-clear");
  const cantons = Atlas.createCantonPins(map, drillInto);
  const pinRequest = new RequestSlot();
  const groupRequest = new RequestSlot();
  const markers = new Map();
  const cachedViews = [];
  const detailZoom = 10;
  const world = L.latLngBounds([-90, -180], [90, 180]);
  let connector = "all";
  let features, groups, active, pendingArea, pinError;
  let groupError = false;
  let geometryError = false;
  let sites = new Map();
  let drawFrame, markerFrame, detailFloor;

  function drillInto(feature) {
    const code = feature.properties.canton;
    const bounds = L.geoJSON(feature).getBounds();
    detailFloor = null;
    active = {code, bounds, ids: new Set(groups.members[code]), zoom: 0};
    map.closePopup();
    fit(bounds, 14);
    active.zoom = map.getZoom();
    scheduleDraw();
    onCantonSelected(code);
    back.hidden = false;
    back.focus({preventScroll: true});
  }
  function resetFocus() {
    if (active) {
      // Keep individual pins at the current zoom when a large canton is cleared.
      detailFloor = Math.min(map.getZoom(), detailZoom);
      active = null;
      onCantonSelected(null);
    }
    scheduleDraw();
  }
  clear.onclick = () => { resetFocus(); container.focus({preventScroll: true}); };
  function returnToOverview() {
    active = detailFloor = null;
    map.closePopup();
    swissOverview();
    scheduleDraw();
    onCantonSelected(null);
    container.focus({preventScroll: true});
  }
  back.onclick = returnToOverview;

  function pinIcon(stations, compact) {
    const shared = stations.length > 1;
    const size = shared ? 23 : compact ? 12 : 18;
    const className = shared ? "map-cluster" : "map-charger" + (compact ? " compact" : "");
    return L.divIcon({
      className,
      html: shared ? element("span", n(stations.length)) : "", iconSize:[size,size], iconAnchor:[size/2,size/2]});
  }

  function pinTitle(stations) {
    return stations.length > 1 ? t("cluster_select", {n:n(stations.length)}) : stationName(stations[0]);
  }

  function locationPin(stations, compact) {
    const first = stations[0];
    const title = pinTitle(stations);
    const marker = L.marker([first.lat,first.lon], {title, alt:title, icon: pinIcon(stations, compact)
    }).addTo(map);
    function activate() {
      if (stations.length === 1) { selectStation(first); return; }
      const list = element("div", undefined, "station-choices");
      for (const station of stations) {
        const button = element("button", stationName(station) + " · #" + station.id);
        button.type = "button";
        button.onclick = () => { map.closePopup(); selectStation(station); };
        list.append(button);
      }
      L.popup({closeButton:false}).setLatLng(marker.getLatLng()).setContent(list).openOn(map);
    }
    marker.on("click", activate);
    const node = marker.getElement();
    node.setAttribute("aria-label", title);
    node.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        L.DomEvent.stop(event);
        activate();
      }
    });
    return marker;
  }
  function clearMarkers() {
    cancelAnimationFrame(markerFrame);
    for (const {marker} of markers.values()) marker.remove();
    markers.clear();
  }
  function setCount(value) {
    const text = value == null ? "—" : n(value);
    if (total.textContent !== text) total.textContent = text;
  }
  function setStatus(loading, count) {
    const error = pinError ? "station_error" : groupError || geometryError ? "canton_counts_error" : null;
    const state = loading ? "loading_stations" : count ? "loaded_stations" : "empty_stations";
    status.classList.toggle("error", Boolean(error));
    retry.hidden = !error;
    message(status, error || state, {n:n(count || 0)});
  }
  function queryBounds(bounds) {
    const limit = active?.bounds || world;
    const south = Math.max(bounds.getSouth(), limit.getSouth());
    const west = Math.max(bounds.getWest(), limit.getWest());
    const north = Math.min(bounds.getNorth(), limit.getNorth());
    const east = Math.min(bounds.getEast(), limit.getEast());
    if (south >= north || west >= east) return null;
    return L.latLngBounds([south, west], [north, east]);
  }
  async function fetchPins(area) {
    const box = [area.getSouth(),area.getWest(),area.getNorth(),area.getEast()];
    const params = new URLSearchParams({bbox:box.join(",")});
    if (connector !== "all") params.set("connector", connector);
    pendingArea = area;
    try {
      const response = await pinRequest.load("/api/station-pins?" + params);
      if (pendingArea !== area) return;
      const positions = new Map();
      for (const station of response.stations) {
        const key = station.lat + "," + station.lon;
        if (!positions.has(key)) positions.set(key, []);
        positions.get(key).push(station);
      }
      cachedViews.unshift({bounds: area, sites: positions});
      if (cachedViews.length > 3) cachedViews.pop();
      sites = positions;
    } catch (error) {
      if (cancelled(error) || pendingArea !== area) return;
      pinError = area;
    } finally {
      if (pendingArea === area) {
        pendingArea = null;
        scheduleDraw();
      }
    }
  }

  function loadVisible(visible) {
    const bounds = queryBounds(visible);
    const cached = cachedViews.find(view => !bounds || view.bounds.contains(bounds));
    if (cached) sites = cached.sites;
    if (pinError && bounds && !pinError.contains(bounds)) pinError = false;
    if (bounds && !cached && !pinError && !pendingArea?.contains(bounds)) {
      fetchPins(queryBounds(visible.pad(0.25)));
    }
    return {bounds, loaded: !bounds || Boolean(cached)};
  }

  function drawPins(bounds, compact, finished) {
    cancelAnimationFrame(markerFrame);
    const desired = new Map();
    let count = 0;
    for (const [position, site] of sites) {
      const {lat, lon} = site[0];
      if (!bounds?.contains([lat, lon])) continue;
      const matches = active ? site.filter(station => active.ids.has(station.id)) : site;
      if (!matches.length) continue;
      const key =
        position +
        "/" +
        matches
          .map(station => station.id)
          .sort()
          .join(",");
      desired.set(key, matches);
      count += matches.length;
    }
    for (const [key, {marker}] of markers) {
      if (!desired.has(key)) {
        marker.remove();
        markers.delete(key);
      }
    }

    const style = Atlas.lang + compact;
    const pending = [...desired].filter(([key]) => markers.get(key)?.style !== style);
    let next = 0;
    function batch() {
      const deadline = performance.now() + 5;
      while (next < pending.length && performance.now() < deadline) {
        const [key, stations] = pending[next++];
        const existing = markers.get(key);
        if (existing) {
          // Leaflet reuses the icon element, preserving focus and its listeners.
          existing.marker.setIcon(pinIcon(stations, compact));
          const node = existing.marker.getElement();
          node.title = pinTitle(stations);
          node.setAttribute("aria-label", node.title);
          existing.style = style;
        } else {
          markers.set(key, {marker: locationPin(stations, compact), style});
        }
      }
      if (next < pending.length) markerFrame = requestAnimationFrame(batch);
      else finished(count);
    }
    if (pending.length) markerFrame = requestAnimationFrame(batch);
    else finished(count);
    return count;
  }
  function draw() {
    const zoom = map.getZoom();
    const visible = map.getBounds();
    if (active && (zoom < Math.min(active.zoom, detailZoom) - 0.25 || !visible.intersects(active.bounds))) {
      active = null;
      onCantonSelected(null);
    }
    if (detailFloor != null && zoom < detailFloor - 0.25) detailFloor = null;
    const overview = !active && detailFloor == null && zoom < detailZoom;
    container.classList.toggle("canton-overview", overview && Boolean(groups && features));
    clear.hidden = !active;
    message(clear, "clear_canton", {code:active?.code});
    back.hidden = overview;
    message(back, active ? "leave_canton" : "all_cantons", {code:active?.code});

    if (overview) {
      clearMarkers();
      if (groups && features) cantons.render(features, groups.cantons);
      else cantons.clear();
      const count = groups ? Object.values(groups.cantons).reduce((sum, value) => sum + value, 0) : null;
      setCount(count);
      message(note, "overview_note");
      setStatus(!groups, count);
      // Fetch compact data before the next zoom crosses into individual pins.
      // Keep the latest three areas, so zooming back also reuses downloaded pins.
      if (zoom >= detailZoom - 1.5) loadVisible(visible);
      return;
    }

    const {bounds, loaded} = loadVisible(visible);
    if (active && !groups) {
      clearMarkers();
      setCount(null);
      setStatus(true, 0);
      return;
    }
    // Leave the previous canton view visible until station data has arrived.
    if (loaded || sites.size) cantons.clear();
    const count = drawPins(bounds, zoom < 13, renderedCount => {
      const displayed = active ? groups.cantons[active.code] : loaded ? renderedCount : null;
      setCount(displayed);
      setStatus(!loaded, displayed);
    });
    const displayed = active ? groups.cantons[active.code] : loaded ? count : null;
    setCount(displayed);
    message(note, active ? "canton_note" : "viewport_note", {code:active?.code});
    setStatus(!loaded, displayed);
  }

  function scheduleDraw() {
    cancelAnimationFrame(drawFrame);
    cancelAnimationFrame(markerFrame);
    drawFrame = requestAnimationFrame(draw);
  }

  async function loadGroups() {
    const family = connector;
    const suffix = family === "all" ? "" : "?connector=" + encodeURIComponent(family);
    try {
      const result = await groupRequest.load("/api/statistics/cantons" + suffix);
      if (family !== connector) return;
      groups = result;
      groupError = false;
      if (active) active.ids = new Set(groups.members[active.code]);
    } catch (error) {
      if (cancelled(error) || family !== connector) return;
      groupError = true;
    }
    scheduleDraw();
  }
  function setConnector(value) {
    const next = value || "all";
    if (next === connector) return;
    connector = next;
    pinRequest.cancel();
    groupRequest.cancel();
    pendingArea = groups = null;
    cachedViews.length = 0;
    sites.clear();
    clearMarkers();
    cantons.clear();
    map.closePopup();
    pinError = groupError = false;
    scheduleDraw();
    loadGroups();
  }
  map.on("movestart", () => cancelAnimationFrame(markerFrame));
  map.on("moveend", scheduleDraw);
  window.addEventListener("atlas-language", scheduleDraw);
  retry.onclick = () => {
    pinError = false;
    if (geometryError) { geometryError = false; window.dispatchEvent(new Event("atlas-retry-outlines")); }
    if (groupError) { groupError = false; loadGroups(); }
    scheduleDraw();
  };
  scheduleDraw();
  loadGroups();
  return {
    setConnector,
    setFeatures(data) { features = data; geometryError = !data;
      scheduleDraw(); },
    refreshOverview() {
      if (container.classList.contains("canton-overview")) scheduleDraw();
    },
    resetFocus
  };
};

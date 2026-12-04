/* global Atlas, L */
"use strict";

Atlas.createStationMap = function (map, fit, selectStation, swissOverview) {
  const {t, n, message, element, stationName, RequestSlot, cancelled} = Atlas;
  const status = document.getElementById("load-status");
  const total = document.getElementById("station-count");
  const note = document.getElementById("station-count-note");
  const retry = document.getElementById("retry-button");
  const back = document.getElementById("canton-back");
  const cantons = Atlas.createCantonPins(map, drillInto);
  const pinRequest = new RequestSlot(), groupRequest = new RequestSlot();
  const markers = new Map();
  const detailZoom = 10;
  let connector = "all", features, groups, active;
  let cachedArea, pendingArea, pinError = false, groupError = false, geometryError = false;
  let sites = new Map(), markerStyle;

  function drillInto(feature) {
    const code = feature.properties.canton;
    const bounds = L.geoJSON(feature).getBounds();
    active = {code, bounds, ids: new Set(groups.members[code]), zoom: 0};
    map.closePopup();
    fit(bounds, 14);
    active.zoom = map.getZoom();
    draw();
    back.focus({preventScroll: true});
  }
  function returnToOverview() {
    active = null;
    map.closePopup();
    swissOverview();
    draw();
    document.getElementById("map").focus({preventScroll: true});
  }
  back.onclick = returnToOverview;

  function locationPin(stations, compact) {
    const first = stations[0], shared = stations.length > 1;
    const title = shared ? t("cluster_select", {n:n(stations.length)}) : stationName(first);
    const size = shared ? 23 : compact ? 12 : 18;
    const icon = L.divIcon({className: shared ? "map-cluster" : "map-charger" + (compact ? " compact" : ""),
      html: shared ? element("span", n(stations.length)) : "", iconSize:[size,size], iconAnchor:[size/2,size/2]});
    const marker = L.marker([first.lat,first.lon], {title, alt:title, icon}).addTo(map);
    function activate() {
      if (!shared) { selectStation(first); return; }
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
    for (const marker of markers.values()) marker.remove();
    markers.clear();
  }
  function setCount(value) {
    const text = value == null ? "—" : n(value);
    if (total.textContent !== text) total.textContent = text;
  }
  function setStatus(loading, count) {
    const error = pinError ? "station_error" : groupError || geometryError ? "canton_counts_error" : null;
    status.classList.toggle("error", Boolean(error));
    retry.hidden = !error;
    message(status, error || (loading ? "loading_stations" : count ? "loaded_stations" : "empty_stations"), {n:n(count || 0)});
  }
  function intersect(a, b) {
    if (!a.intersects(b)) return null;
    const south = Math.max(a.getSouth(), b.getSouth()), west = Math.max(a.getWest(), b.getWest());
    const north = Math.min(a.getNorth(), b.getNorth()), east = Math.min(a.getEast(), b.getEast());
    return south < north && west < east ? L.latLngBounds([south, west], [north, east]) : null;
  }
  const world = L.latLngBounds([-90, -180], [90, 180]);
  function queryBounds(bounds) {
    return intersect(bounds, active?.bounds || world);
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
      sites = positions;
      cachedArea = area;
    } catch (error) {
      if (cancelled(error) || pendingArea !== area) return;
      pinError = area;
    } finally {
      if (pendingArea === area) {
        pendingArea = null;
        draw();
      }
    }
  }
  function draw() {
    const zoom = map.getZoom(), visible = map.getBounds();
    if (active && (zoom < Math.min(active.zoom, detailZoom) - 0.25 || !visible.intersects(active.bounds))) active = null;
    const overview = !active && zoom < detailZoom;
    document.getElementById("map").classList.toggle("canton-overview", overview && Boolean(groups && features));
    back.hidden = overview;
    message(back, active ? "leave_canton" : "all_cantons", {code:active?.code});

    if (overview) {
      if (pendingArea) { pendingArea = null; pinRequest.cancel(); }
      pinError = false;
      clearMarkers();
      if (groups && features) cantons.render(features, groups.cantons);
      else cantons.clear();
      const count = groups ? Object.values(groups.cantons).reduce((a,b) => a + b, 0) : null;
      setCount(count);
      message(note, "overview_note");
      setStatus(!groups, count);
      return;
    }
    cantons.clear();
    const bounds = queryBounds(visible);
    const loaded = !bounds || cachedArea?.contains(bounds);
    if (loaded && pendingArea && (!bounds || !pendingArea.contains(bounds))) {
      pendingArea = null;
      pinRequest.cancel();
    }
    if (pinError && bounds && !pinError.contains(bounds)) pinError = false;
    if (!loaded && !pinError && !pendingArea?.contains(bounds)) fetchPins(queryBounds(visible.pad(0.4)));
    if (active && !groups) {
      clearMarkers();
      setCount(null);
      setStatus(true, 0);
      return;
    }
    const compact = zoom < 13;
    const style = Atlas.lang + compact;
    if (markerStyle !== style) clearMarkers();
    markerStyle = style;
    let count = 0;
    const keep = new Set();
    for (const [position, site] of sites) {
      const {lat, lon} = site[0];
      if (!bounds || !bounds.contains([lat,lon])) continue;
      const matches = active ? site.filter(s => active.ids.has(s.id)) : site;
      if (!matches.length) continue;
      const key = position + "/" + matches.map(s => s.id).sort().join(",");
      keep.add(key);
      count += matches.length;
      if (!markers.has(key)) markers.set(key, locationPin(matches, compact));
    }
    for (const [key, marker] of markers) {
      if (!keep.has(key)) { marker.remove(); markers.delete(key); }
    }
    const displayed = active ? groups.cantons[active.code] : loaded ? count : null;
    setCount(displayed);
    message(note, active ? "canton_note" : "viewport_note", {code:active?.code});
    setStatus(!loaded, displayed);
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
    draw();
  }
  function setConnector(value) {
    const next = value || "all";
    if (next === connector) return;
    connector = next;
    pinRequest.cancel();
    groupRequest.cancel();
    pendingArea = cachedArea = groups = null;
    sites.clear();
    clearMarkers();
    cantons.clear();
    map.closePopup();
    pinError = groupError = false;
    draw();
    loadGroups();
  }
  map.on("moveend", draw);
  window.addEventListener("atlas-language", draw);
  retry.onclick = () => {
    pinError = false;
    if (geometryError) { geometryError = false; window.dispatchEvent(new Event("atlas-retry-outlines")); }
    if (groupError) { groupError = false; loadGroups(); }
    draw();
  };
  draw();
  loadGroups();
  return {
    setConnector,
    setFeatures(data) { features = data; geometryError = !data; draw(); },
    refreshOverview() {
      if (document.getElementById("map").classList.contains("canton-overview")) draw();
    },
    resetFocus() { active = null; draw(); }
  };
};

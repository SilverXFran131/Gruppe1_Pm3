/* global Atlas, L */
"use strict";

Atlas.createCantons = function (map, onFeatures) {
  const pane = map.createPane("cantons");
  pane.style.zIndex = 340;
  pane.style.pointerEvents = "none";
  const labelPane = map.createPane("cantonLabels");
  labelPane.style.zIndex = 345;
  labelPane.style.pointerEvents = "none";
  labelPane.setAttribute("aria-hidden", "true");

  const renderer = L.canvas({pane: "cantons", padding: 0.12});
  const labels = L.layerGroup().addTo(map);
  let features = [], outlines, selected = null, lastStyle, lastLabels;

  function render() {
    if (!outlines) return;
    const zoom = map.getZoom(), overview = zoom <= 10;
    const dark = document.documentElement.dataset.theme === "dark";
    const styleKey = [selected, overview, dark].join("/");
    if (lastStyle !== styleKey) {
      for (const [code, polygon] of outlines) {
        const active = code === selected;
        if (!active && !overview) { polygon.remove(); continue; }
        const color = active ? (dark ? "#a1d4af" : "#397458") : (dark ? "#95b7a9" : "#637d6f");
        polygon.setStyle({color, fillColor: color, weight: active ? 2 : 1, opacity: active ? 0.85 : 0.44,
          fillOpacity: active ? 0.15 : 0.07, lineCap: "round", lineJoin: "round"}).addTo(map);
      }
      lastStyle = styleKey;
    }
    const labelKey = overview ? selected + "/" + zoom : "hidden";
    if (labelKey === lastLabels) return;
    lastLabels = labelKey;
    labels.clearLayers();
    if (!overview) return;
    const occupied = [];
    const ordered = selected ? [...features].sort((a, b) =>
      Number(b.properties.canton === selected) - Number(a.properties.canton === selected)) : features;
    for (const {properties} of ordered) {
      const [lon, lat] = properties.label;
      const position = L.latLng(lat, lon);
      // Label overlap depends on scale, not on the map's current centre.
      const pixel = map.project(position, zoom);
      if (occupied.some(p => Math.abs(p.x - pixel.x) < 37 && Math.abs(p.y - pixel.y) < 20)) continue;
      occupied.push(pixel);
      const label = document.createElement("span");
      label.textContent = properties.canton;
      L.marker(position, {pane: "cantonLabels", interactive: false, keyboard: false,
        icon: L.divIcon({className: "canton-code", html: label, iconSize: [32, 16], iconAnchor: [16, 8]})
      }).addTo(labels);
    }
  }

  map.on("zoomend", render);
  window.addEventListener("atlas-theme", render);
  async function load() {
    try {
      const response = await fetch("/api/cantons");
      if (!response.ok) throw new Error("cantons");
      const geojson = await response.json();
      features = geojson.features;
      outlines = new Map(features.map(f => [f.properties.canton,
        L.geoJSON(f, {pane: "cantons", renderer, interactive: false})]));
      render();
      onFeatures(features);
    } catch {
      onFeatures(null);
    }
  }
  window.addEventListener("atlas-retry-outlines", () => { if (!outlines) load(); });
  load();

  return function update(canton) {
    if (canton === selected) return;
    selected = canton;
    render();
  };
};

/* global Atlas, L */
"use strict";

(() => {
  const colors = ["#26818c", "#64ad82", "#e0c351", "#e78a48", "#b54459"];
  const missing = "#818389";
  const cellSize = 64;

  function bandColor(index, thresholds) {
    return colors[thresholds.length ? Math.round(index * (colors.length - 1) / thresholds.length) : 0];
  }

  // One Leaflet path per colour. Keep the original section values for inspection.
  function paint(map, renderer, response) {
    const group = L.layerGroup();
    const bands = new Map();
    const sections = [];
    const {thresholds, detail} = response;
    for (const feature of response.features) {
      const {value} = feature.properties;
      const cut = thresholds.findIndex(limit => value < limit);
      const color = value === null ? missing : bandColor(cut < 0 ? thresholds.length : cut, thresholds);
      if (!bands.has(color)) bands.set(color, []);
      const lines = feature.geometry.type === "MultiLineString" ? feature.geometry.coordinates : [feature.geometry.coordinates];
      for (const line of lines) {
        const points = line.map(([lon, lat]) => L.latLng(lat, lon));
        bands.get(color).push(points);
        sections.push({points, properties: feature.properties});
      }
    }
    for (const [color, lines] of bands) {
      L.polyline(lines, {pane:"streetAnalysis", renderer, interactive:false, color,
        weight:detail === "street" ? 4 : 2.8, opacity:0.9, dashArray:color === missing ? "2 5" : null}).addTo(group);
    }

    // Index the loaded segments on first inspection, in the pixel grid of the original zoom.
    // Panning preserves that coordinate system. A pointer move only visits neighbouring cells.
    const zoom = map.getZoom();
    let cells;
    function hit(latlng) {
      if (!cells) {
        cells = new Map();
        for (const section of sections) {
          let a;
          for (const ll of section.points) {
            const b = map.project(ll, zoom);
            if (a) {
              const segment = {a, b, properties:section.properties};
              for (let x = Math.floor(Math.min(a.x,b.x)/cellSize); x <= Math.floor(Math.max(a.x,b.x)/cellSize); x++) {
                for (let y = Math.floor(Math.min(a.y,b.y)/cellSize); y <= Math.floor(Math.max(a.y,b.y)/cellSize); y++) {
                  const key = x + "," + y;
                  if (!cells.has(key)) cells.set(key, []);
                  cells.get(key).push(segment);
                }
              }
            }
            a = b;
          }
        }
      }
      const point = map.project(latlng, zoom);
      const tolerance = 6 / map.getZoomScale(map.getZoom(), zoom);
      let nearest = null, best = tolerance;
      for (let x = Math.floor((point.x-tolerance)/cellSize); x <= Math.floor((point.x+tolerance)/cellSize); x++) {
        for (let y = Math.floor((point.y-tolerance)/cellSize); y <= Math.floor((point.y+tolerance)/cellSize); y++) {
          for (const segment of cells.get(x + "," + y) || []) {
            const d = L.LineUtil.pointToSegmentDistance(point, segment.a, segment.b);
            if (d <= best) { nearest = segment.properties; best = d; }
          }
        }
      }
      return nearest;
    }
    return {group, hit};
  }

  Atlas.createStreetLayers = function (map, getOrigin, consumptionChanged) {
    const {t, n, message, element, RequestSlot, cancelled} = Atlas;
    const mode = document.getElementById("heatmap-mode");
    const input = document.getElementById("consumption");
    const connector = document.getElementById("connector-filter");
    const status = document.getElementById("heatmap-status");
    const legend = document.getElementById("heatmap-legend");
    const retry = document.getElementById("heatmap-retry");
    const request = new RequestSlot();
    const pane = map.createPane("streetAnalysis");
    pane.style.zIndex = 385;
    pane.style.pointerEvents = "none";
    const renderer = L.canvas({pane:"streetAnalysis", padding:0.12});
    const tooltip = L.tooltip({direction:"top", opacity:0.96});
    const cache = [];
    let pending, displayed, drawing, timer, inspected, revision = 0;

    function closeTooltip() { tooltip.remove(); inspected = null; }
    function inspect(event) {
      if (!drawing || displayed.zoom !== map.getZoom() || map.getContainer().classList.contains("selecting-point")) return;
      const reading = drawing.hit(event.latlng);
      if (!reading) { closeTooltip(); return; }
      if (inspected !== reading) {
        const data = displayed.data;
        const value = reading.value === null ? t("unreachable") : n(reading.value, 2) + " " + data.unit;
        const share = reading.reachable_fraction;
        const note = Number.isFinite(share) && share < 1 && share > 0 ? " · " + t("road_reachable", {pct:n(share*100,1)}) : "";
        tooltip.setContent(value + note);
        inspected = reading;
      }
      tooltip.setLatLng(event.latlng);
      if (!map.hasLayer(tooltip)) tooltip.addTo(map);
    }
    function clear() {
      closeTooltip();
      drawing?.group.remove();
      displayed = drawing = null;
      legend.hidden = true;
      legend.replaceChildren();
    }
    function renderLegend() {
      if (!displayed) return;
      const {data} = displayed;
      const isEnergy = data.mode === "origin_energy";
      const selected = !isEnergy && connector.value !== "all" ? " · " + connector.selectedOptions[0].textContent : "";
      legend.replaceChildren();
      legend.hidden = !data.features.length;
      if (legend.hidden) { message(status, "empty_streets"); return; }
      const level = t("road_" + data.detail);
      const method = t(data.aggregation === "length_weighted_mean" ? "road_mean" : "street_note");
      status.textContent = level + " · " + method + (isEnergy ? " " + t("scale_local") : "");
      legend.append(element("strong", t(isEnergy ? "energy_layer" : "distance_layer") + selected + " · " + data.unit));
      if (isEnergy) {
        const origin = getOrigin();
        const place = origin.label || n(origin.lat, 5) + ", " + n(origin.lon, 5);
        legend.append(element("p", t("energy_from", {place})));
        const explanation = element("details");
        explanation.append(
          element("summary", t("coverage_calculation")),
          element("p", t("energy_formula", {consumption: n(data.consumption, 1)}))
        );
        legend.append(explanation);
      }
      const list = element("div", undefined, "legend-bands");
      const cuts = data.thresholds;
      const entries = cuts.map((cut, i) => [i ? n(cuts[i-1],4) + "–" + n(cut,4) : "< " + n(cut,4), bandColor(i,cuts)]);
      if (cuts.length) entries.push(["≥ " + n(cuts.at(-1),4), bandColor(cuts.length,cuts)]);
      else {
        const first = data.features.find(f => Number.isFinite(f.properties.value));
        if (first) entries.push([n(first.properties.value,4), colors[0]]);
      }
      if (data.features.some(f => f.properties.value === null)) entries.push([t("unreachable"), missing]);
      for (const [label, color] of entries) {
        const row = element("span"), swatch = element("i");
        swatch.style.backgroundColor = color;
        swatch.setAttribute("aria-hidden","true");
        row.append(swatch,label);
        list.append(row);
      }
      legend.append(list);
    }
    function display(entry) {
      if (displayed !== entry) {
        const next = paint(map, renderer, entry.data);
        clear();
        displayed = entry;
        drawing = next;
        next.group.addTo(map);
      }
      renderLegend();
    }
    async function load(job) {
      message(status, "heatmap_loading");
      try {
        const data = await request.load("/api/heatmap", job.body);
        if (job.id !== revision) return;
        const entry = {key:job.key, bounds:job.bounds, zoom:job.body.zoom, data};
        cache.unshift(entry);
        if (cache.length > 4) cache.pop();
        display(entry);
      } catch (error) {
        if (job.id !== revision || cancelled(error)) return;
        message(status, ["no_segment","origin_required"].includes(error.code) ? error.code : "heatmap_unavailable");
        retry.hidden = false;
      } finally {
        if (job.id === revision) pending = null;
      }
    }
    function stop() {
      revision++;
      clearTimeout(timer);
      request.cancel();
      pending = null;
      retry.hidden = true;
    }
    function update() {
      const isEnergy = mode.value === "energy";
      const origin = isEnergy ? getOrigin() : null;
      let issue = "";
      if (isEnergy) {
        if (!input.value || !input.validity.valid) issue = "invalid_consumption";
        if (!origin) issue = "origin_required";
      }
      if (mode.value === "none" || issue) {
        stop(); clear(); message(status, issue); return;
      }
      const view = map.getBounds();
      const zoom = map.getZoom();
      const body = {zoom, mode:isEnergy ? "origin_energy" : "charger_distance"};
      if (isEnergy) {
        body.origin = {lat:origin.lat, lon:origin.lon};
        body.consumption = input.valueAsNumber;
      } else body.connector = connector.value;
      const key = JSON.stringify(body);
      const matches = entry => entry && entry.key === key && entry.bounds.contains(view);
      if (matches(pending)) return;
      const cached = cache.find(matches);
      stop();
      if (cached) { display(cached); return; }
      if (displayed && displayed.key !== key) clear();
      const bounds = view.pad(0.1);
      body.bbox = [Math.max(-85.1,bounds.getSouth()), Math.max(-180,bounds.getWest()),
        Math.min(85.1,bounds.getNorth()), Math.min(180,bounds.getEast())];
      if (body.bbox[0] >= body.bbox[2] || body.bbox[1] >= body.bbox[3]) { clear(); message(status,"empty_streets"); return; }
      pending = {key, bounds, body, id:revision};
      const job = pending;
      timer = setTimeout(() => load(job), 100);
    }
    mode.addEventListener("change", update);
    input.addEventListener("input", () => { consumptionChanged(); if (mode.value === "energy") update(); });
    retry.onclick = update;
    map.on("moveend", update);
    map.on("mousemove click", inspect);
    map.on("movestart mouseout", closeTooltip);
    window.addEventListener("atlas-language", () => { closeTooltip(); if (!pending && displayed) renderLegend(); });
    return update;
  };
})();

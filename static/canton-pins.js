/* global Atlas, L */
"use strict";

(() => {
  const height = 24;
  // Look for the nearest clear label position in screen pixels. Keeping the
  // search order fixed keeps labels stable when the map is panned.
  const offsets = [];
  for (let x = -160; x <= 160; x += 8) {
    for (let y = -144; y <= 144; y += 8) {
      offsets.push({x, y, distance: Math.hypot(x, y)});
    }
  }
  offsets.sort((a, b) => a.distance - b.distance || Math.abs(a.x) - Math.abs(b.x));

  // Share the displacement between neighbours before choosing the final
  // collision-free boxes. This keeps a small canton near its real location.
  function spread(items, gap) {
    for (let pass = 0; pass < 30; pass++) {
      for (const item of items) item.target = item.target.add(item.anchor.subtract(item.target).multiplyBy(0.09));
      for (const [i, a] of items.entries()) {
        for (const b of items.slice(i + 1)) {
          const delta = b.target.subtract(a.target);
          const x = (a.width + b.width) / 2 + 2 * gap - Math.abs(delta.x);
          const y = height + 2 * gap - Math.abs(delta.y);
          if (x <= 0 || y <= 0) continue;
          const shift = x < y ? L.point((Math.sign(delta.x) || 1) * x / 2, 0)
            : L.point(0, (Math.sign(delta.y) || 1) * y / 2);
          a.target = a.target.subtract(shift);
          b.target = b.target.add(shift);
        }
      }
    }
  }

  function controlBounds(map) {
    const {left, top} = map.getContainer().getBoundingClientRect();
    const controls = document.querySelectorAll(".masthead, .view-switch, #workbench, .map-source, #layers-control, .leaflet-control-zoom");
    return Array.from(controls).filter(el => el.offsetWidth && getComputedStyle(el).visibility !== "hidden").map(el => {
      const r = el.getBoundingClientRect();
      return L.bounds([r.left - left, r.top - top], [r.right - left, r.bottom - top]);
    });
  }

  function place(item, occupied, viewport, controls, gap) {
    let best;
    let score = Infinity;
    for (const offset of offsets) {
      if (offset.distance >= score) break;
      const center = item.target.add([offset.x, offset.y]).round();
      const bounds = L.bounds(center.subtract([item.width / 2 + gap, height / 2 + gap]),
        center.add([item.width / 2 + gap, height / 2 + gap]));
      if (occupied.some(box => box.overlaps(bounds))) continue;
      // Prefer keeping an on-screen canton's complete label on the map. A
      // penalty allows a placement even when the viewport is unusually small.
      let cost = offset.distance;
      if (viewport.contains(item.anchor) && (!viewport.contains(bounds) || controls.some(box => box.overlaps(bounds)))) cost += 200;
      if (cost < score) {
        best = {center, bounds};
        score = cost;
      }
    }
    occupied.push(best.bounds);
    return best.center;
  }

  Atlas.createCantonPins = function (map, onSelect) {
    const layers = L.layerGroup();
    const leaders = L.svg({padding: 0.15});
    let labels = [], previousFeatures, previousCounts, previousLang, previousCompact;
    let previousZoom, previousObstacles;

    function clear() {
      if (map.hasLayer(layers)) layers.remove();
    }
    function createLabel(feature, counts, compact) {
      const {canton, label: [lon, lat]} = feature.properties;
      const location = L.latLng(lat, lon);
      const count = Atlas.n(counts[canton] || 0);
      const width = (compact ? 25 : 30) + count.length * 7;
      const button = document.createElement("button");
      button.className = compact ? "canton-pin canton-pin-compact" : "canton-pin";
      button.type = "button";
      button.title = Atlas.t("canton_group", {name: Atlas.cantonName(canton), code: canton, n: count});
      button.setAttribute("aria-label", button.title);
      const code = document.createElement("strong");
      code.textContent = canton;
      const number = document.createElement("span");
      number.textContent = count;
      button.append(code, number);
      L.DomEvent.disableClickPropagation(button);
      button.addEventListener("click", () => onSelect(feature));
      const marker = L.marker(location, {
        keyboard: false, interactive: false,
        icon: L.divIcon({className: "canton-pin-wrap", html: button,
          iconSize: [width, height], iconAnchor: [width / 2, height / 2]})
      }).addTo(layers);
      return {location, width, marker};
    }
    function obstacles(viewport, controls) {
      // Leaflet translates existing markers when panning. Their layout only
      // needs another pass when a label enters/leaves a panel or the viewport.
      return labels.map(item => {
        const half = L.point(item.width / 2, height / 2);
        const blocked = center => {
          const box = L.bounds(center.subtract(half), center.add(half));
          if (!viewport.contains(box)) return -1;
          return controls.findIndex(control => control.overlaps(box)) + 1;
        };
        return blocked(item.anchor) + "/" + blocked(map.latLngToContainerPoint(item.marker.getLatLng()));
      }).join(",");
    }
    function render(features, counts) {
      const size = map.getSize();
      const compact = size.x < 365 && size.y < 680;
      if (features !== previousFeatures || counts !== previousCounts || Atlas.lang !== previousLang ||
          compact !== previousCompact) {
        layers.clearLayers();
        labels = (features.features || features).map(f => createLabel(f, counts, compact));
        previousFeatures = features;
        previousCounts = counts;
        previousLang = Atlas.lang;
        previousCompact = compact;
        previousZoom = null;
      }
      if (!map.hasLayer(layers)) layers.addTo(map);
      for (const item of labels) {
        item.anchor = map.latLngToContainerPoint(item.location);
        item.target = item.anchor;
      }
      const viewport = L.bounds([0, 0], size);
      const controls = controlBounds(map);
      if (previousZoom === map.getZoom() && obstacles(viewport, controls) === previousObstacles) return;
      const gap = compact ? 1 : 3;
      spread(labels, gap);
      const occupied = [];
      for (const item of labels) {
        const {width, location, anchor, marker} = item;
        const center = place(item, occupied, viewport, controls, gap);
        marker.setLatLng(map.containerPointToLatLng(center));
        const dx = Math.max(-width / 2, Math.min(width / 2, anchor.x - center.x));
        const dy = Math.max(-height / 2, Math.min(height / 2, anchor.y - center.y));
        const edge = center.add([dx, dy]);
        if (anchor.distanceTo(edge) > 2) {
          const path = [location, map.containerPointToLatLng(edge)];
          if (item.line) item.line.setLatLngs(path);
          else {
            item.line = L.polyline(path, {renderer: leaders, className: "canton-leader",
              interactive: false, weight: 1.5, opacity: 0.85}).addTo(layers);
            item.dot = L.circleMarker(location, {renderer: leaders, className: "canton-leader-anchor",
              interactive: false, radius: 2, weight: 1, fillOpacity: 1}).addTo(layers);
          }
        } else if (item.line) {
          layers.removeLayer(item.line).removeLayer(item.dot);
          item.line = item.dot = null;
        }
      }
      previousZoom = map.getZoom();
      previousObstacles = obstacles(viewport, controls);
    }
    return {render, clear};
  };
})();

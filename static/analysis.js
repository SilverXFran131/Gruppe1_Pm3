"use strict";

(() => {
  const {t, n, distance, message} = Atlas;
  const byId = id => document.getElementById(id);
  function element(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (className) el.className = className;
    return el;
  }
  // A later selection owns the display, even if an earlier request finishes last.
  class RequestSlot {
    cancel() {
      this.controller?.abort();
    }
    async load(url, body) {
      this.cancel();
      const controller = this.controller = new AbortController();
      const timer = setTimeout(() => controller.abort("timeout"), 90000);
      try {
        const options = {signal: controller.signal};
        if (body !== undefined) Object.assign(options, {
          method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
        });
        const response = await fetch(url, options);
        const data = await response.json();
        if (!response.ok) throw Object.assign(new Error("API"), {code: data.code});
        return data;
      } finally {
        clearTimeout(timer);
        if (this.controller === controller) this.controller = null;
      }
    }
  }
  const cancelled = error => error?.name === "AbortError";
  function retryButton(action) {
    const button = element("button", t("retry"), "inline-action");
    button.type = "button";
    button.onclick = action;
    return button;
  }
  function addMetric(list, title, value, note) {
    const group = element("div");
    group.append(element("dt", title), element("dd", value));
    if (note) group.append(element("small", note));
    list.append(group);
    return group;
  }
  function metadata(tags, title) {
    const original = element("details", undefined, "raw-tags");
    const fields = element("dl");
    for (const [key, value] of Object.entries(tags).sort(([a],[b]) => a.localeCompare(b))) {
      addMetric(fields, key, typeof value === "object" ? JSON.stringify(value) : String(value));
    }
    original.append(element("summary", title), fields);
    return original;
  }
  function connector(key) {
    const type = {de: "Typ", fr: "Type", it: "Tipo"}[Atlas.lang];
    const cable = {de: "mit Kabel", fr: "avec câble", it: "con cavo"}[Atlas.lang];
    const names = {type2: type + " 2", type2_cable: type + " 2 · " + cable, type2_combo: "CCS2",
      type1: type + " 1", type1_cable: type + " 1 · " + cable, type1_combo: "CCS1",
      chademo: "CHAdeMO", tesla_supercharger: "Tesla Supercharger", tesla_destination: "Tesla Destination",
      schuko: "Schuko", type3c: type + " 3C", type3a: type + " 3A", cee_blue: "CEE 230 V", cee_red_16a: "CEE 16 A"};
    if (names[key]) return names[key];
    const technical = {ccs:"CCS", ropd:"RoPD", typee:type + " E", typej:type + " J",
      bosch_3pin:"Bosch 3-pin", shimano_steps_5pin:"Shimano STEPS 5-pin", tesla_standard:"Tesla",
      tesla_supercharger_ccs:"Tesla Supercharger CCS", cee_red:"CEE 400 V", cee_blue_32a:"CEE 230 V / 32 A",
      cee_red_32a:"CEE 400 V / 32 A", cee_red_63a:"CEE 400 V / 63 A"};
    if (technical[key]) return technical[key];
    if (key.startsWith("sev1011_")) return "SEV 1011 " + key.slice(8).toUpperCase();
    if (["domestic","ebike_proprietary","unknown"].includes(key)) return t(key);
    return key;
  }
  const cantons = {
    AG:["Aargau","Argovie","Argovia"], AI:["Appenzell Innerrhoden","Appenzell Rhodes-Intérieures","Appenzello Interno"],
    AR:["Appenzell Ausserrhoden","Appenzell Rhodes-Extérieures","Appenzello Esterno"], BE:["Bern","Berne","Berna"],
    BL:["Basel-Landschaft","Bâle-Campagne","Basilea Campagna"], BS:["Basel-Stadt","Bâle-Ville","Basilea Città"],
    FR:["Freiburg","Fribourg","Friburgo"], GE:["Genf","Genève","Ginevra"], GL:["Glarus","Glaris","Glarona"],
    GR:["Graubünden","Grisons","Grigioni"], JU:["Jura","Jura","Giura"], LU:["Luzern","Lucerne","Lucerna"],
    NE:["Neuenburg","Neuchâtel","Neuchâtel"], NW:["Nidwalden","Nidwald","Nidvaldo"], OW:["Obwalden","Obwald","Obvaldo"],
    SG:["St. Gallen","Saint-Gall","San Gallo"], SH:["Schaffhausen","Schaffhouse","Sciaffusa"],
    SO:["Solothurn","Soleure","Soletta"], SZ:["Schwyz","Schwytz","Svitto"], TG:["Thurgau","Thurgovie","Turgovia"],
    TI:["Tessin","Tessin","Ticino"], UR:["Uri","Uri","Uri"], VD:["Waadt","Vaud","Vaud"],
    VS:["Wallis","Valais","Vallese"], ZG:["Zug","Zoug","Zugo"], ZH:["Zürich","Zurich","Zurigo"]
  };
  function cantonName(code) {
    return cantons[code]?.[["de","fr","it"].indexOf(Atlas.lang)] || code;
  }
  function stationName(station) {
    return station.tags["name:" + Atlas.lang] || station.tags.name || station.tags.operator || t("station") + " · " + station.id;
  }

  function familyName(key) {
    return key === "chademo" ? "CHAdeMO" : t("family_" + key);
  }
  function chartColors() {
    return document.documentElement.dataset.theme === "dark"
      ? ["#75c7ad", "#efaf87", "#8aaeda", "#d9ca78", "#b79ac7"]
      : ["#28765d", "#b4663f", "#52799e", "#a28a30", "#897192"];
  }
  function chartText() {
    return document.documentElement.dataset.theme === "dark" ? "#ededdf" : "#233b32";
  }
  function pieRows(rows) {
    const nonzero = rows.filter(row => row.value > 0);
    if (nonzero.length <= 5) return nonzero;
    const top = nonzero.slice(0, 4);
    const total = nonzero.reduce((sum, row) => sum + row.value, 0);
    const remaining = nonzero.slice(4).reduce((sum, row) => sum + row.value, 0);
    top.push({
      label: t("chart_remainder"),
      value: remaining,
      text: t("coverage_ratio", {
        with: n(remaining),
        all: n(total),
        pct: n((100 * remaining) / total, 1)
      })
    });
    return top;
  }

  function createComparison(loadCanton, getConnector) {
    const section = byId("canton-comparison");
    const picker = byId("comparison-cantons");
    const metric = byId("comparison-metric");
    const canvas = byId("comparison-chart");
    const status = byId("comparison-status");
    const values = byId("comparison-values");
    let selected = [];
    let results = [];
    let chart;
    let revision = 0;
    let loadedKey = "";
    let loading = false;
    let failed = false;

    function translate() {
      picker.replaceChildren();
      const ordered = Object.keys(cantons).sort((a, b) => cantonName(a).localeCompare(cantonName(b), Atlas.lang));
      for (const code of ordered) {
        const label = element("label");
        const checkbox = element("input");
        checkbox.type = "checkbox";
        checkbox.value = code;
        checkbox.checked = selected.includes(code);
        checkbox.disabled = selected.length === 4 && !checkbox.checked;
        checkbox.onchange = () => {
          selected = [...picker.querySelectorAll("input:checked")].map(input => input.value);
          for (const input of picker.querySelectorAll("input")) {
            input.disabled = selected.length === 4 && !input.checked;
          }
          load();
        };
        label.append(checkbox, element("span", cantonName(code)));
        picker.append(label);
      }
      render();
    }
    function chartRows(data) {
      if (metric.value === "stations") {
        return [{label: t("station_count"), value: data.stations, count: data.stations}];
      }
      let entries;
      let denominator = data.stations;
      if (metric.value === "amenity_access") {
        entries = Object.entries(data.amenity_access.stations_with).map(([key, count]) => [t(key), count]);
      } else if (metric.value === "power_distribution") {
        denominator = data.power_known;
        entries = data.power_distribution.counts.map((count, index) => [
          ["< 22 kW", "22–<50 kW", "50–<150 kW", "≥ 150 kW"][index],
          count
        ]);
      } else {
        entries = Object.entries(data.connector_families).map(([key, count]) => [familyName(key), count]);
      }
      return entries.map(([label, count]) => ({
        label,
        count,
        denominator,
        value: denominator ? (100 * count) / denominator : null
      }));
    }
    function reading(row) {
      if (metric.value === "stations") return n(row.count);
      if (!row.denominator) return "—";
      return t("coverage_ratio", {
        with: n(row.count),
        all: n(row.denominator),
        pct: n(row.value, 1)
      });
    }
    function render() {
      if (!section.open || byId("panel-statistics").hidden) return;
      chart?.destroy();
      chart = null;
      values.replaceChildren();
      canvas.parentElement.hidden = true;
      byId("comparison-method").textContent = "";
      metric.disabled = results.length < 2;
      if (failed) {
        status.textContent = t("stats_error");
        status.append(
          " ",
          retryButton(() => load(true))
        );
        return;
      }
      if (loading || selected.length < 2) {
        status.textContent = t(loading ? "stats_loading" : "compare_choose");
        return;
      }
      status.textContent = "";
      if (results.length < 2) return;
      const methods = {
        stations: "compare_station_method",
        amenity_access: "compare_access_method",
        power_distribution: "compare_power_method",
        connectors: "compare_connector_method"
      };
      byId("comparison-method").textContent = t(methods[metric.value]);
      const groups = results.map(chartRows);
      const details = element("details");
      details.open = !window.Chart;
      details.append(element("summary", t("chart_values")));
      results.forEach((data, index) => {
        details.append(element("h4", cantonName(data.canton)));
        const list = element("dl");
        addMetric(list, t("station_count"), n(data.stations));
        if (metric.value === "power_distribution") {
          addMetric(list, t("reported_at", {n: n(data.power_known)}), n(data.power_known) + " / " + n(data.stations));
        }
        if (metric.value !== "stations") {
          for (const row of groups[index]) addMetric(list, row.label, reading(row));
        }
        details.append(list);
      });
      values.append(details);
      if (!window.Chart) return;
      const colors = chartColors();
      const isPercentage = metric.value !== "stations";
      const vertical = metric.value === "power_distribution";
      canvas.parentElement.hidden = false;
      canvas.parentElement.style.height = vertical ? "280px" : 74 + groups[0].length * (results.length * 12 + 16) + "px";
      chart = new Chart(canvas, {
        type: "bar",
        data: {
          labels: groups[0].map(row => row.label),
          datasets: results.map((data, index) => ({
            label: data.canton,
            data: groups[index].map(row => row.value),
            backgroundColor: colors[index],
            barThickness: 10,
            borderRadius: 2
          }))
        },
        options: {
          indexAxis: vertical ? "x" : "y",
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          color: chartText(),
          plugins: {
            legend: {position: "bottom", labels: {boxWidth: 10}},
            tooltip: {
              callbacks: {
                label: context =>
                  cantonName(results[context.datasetIndex].canton) +
                  " · " +
                  reading(groups[context.datasetIndex][context.dataIndex])
              }
            }
          },
          scales: {
            [vertical ? "y" : "x"]: {
              beginAtZero: true,
              max: isPercentage ? 100 : undefined,
              ticks: {
                precision: 0,
                maxTicksLimit: 5,
                color: chartText(),
                callback: value => n(value) + (isPercentage ? " %" : "")
              },
              grid: {color: getComputedStyle(section).getPropertyValue("--soft-line")}
            },
            [vertical ? "x" : "y"]: {ticks: {autoSkip: false, color: chartText()}, grid: {display: false}}
          }
        }
      });
    }
    async function load(force = false) {
      if (!section.open || byId("panel-statistics").hidden) return;
      const family = getConnector();
      const key = selected.join(",") + "/" + family;
      if (!force && key === loadedKey) {
        render();
        return;
      }
      loadedKey = key;
      const current = ++revision;
      results = [];
      failed = false;
      loading = selected.length >= 2;
      render();
      if (!loading) return;
      try {
        const data = await Promise.all(selected.map(code => loadCanton(code, family)));
        if (current !== revision) return;
        results = data;
      } catch {
        if (current !== revision) return;
        failed = true;
      } finally {
        if (current === revision) {
          loading = false;
          render();
        }
      }
    }
    section.addEventListener("toggle", () => load());
    metric.onchange = render;
    translate();
    return {load, render, translate};
  }

  function createAnalysis({chooseEndpoint, showPanel, planFromStation, showCanton, clearSelected}) {
    const statsRequest = new RequestSlot();
    const detailRequest = new RequestSlot();
    const view = byId("stats-view");
    const canvas = byId("stats-chart");
    const panel = byId("panel-statistics");
    const status = byId("stats-status");
    const countries = new Map();
    const cantonRequests = new Map();
    const area = byId("stats-area");
    let automaticSelection = {};
    function loadCanton(code, family) {
      const key = code + "/" + family;
      if (!cantonRequests.has(key)) {
        const request = new RequestSlot().load("/api/statistics", {canton: code, connector: family}).catch(error => {
          cantonRequests.delete(key);
          throw error;
        });
        cantonRequests.set(key, request);
      }
      return cantonRequests.get(key);
    }
    function renderAreaOptions() {
      const selectedArea = area.value || "auto";
      area.replaceChildren(new Option(t("stats_auto"), "auto"), new Option(t("switzerland"), "CH"));
      const ordered = Object.keys(cantons).sort((a, b) => cantonName(a).localeCompare(cantonName(b), Atlas.lang));
      for (const code of ordered) {
        area.add(new Option(cantonName(code) + " · " + code, code));
      }
      area.value = selectedArea;
    }
    function chosenScope() {
      if (area.value === "auto") return automaticSelection;
      if (area.value === "CH") return {};
      return {canton: area.value};
    }
    function selectCanton(code) {
      area.value = code || "auto";
      applyScope(chosenScope());
    }
    renderAreaOptions();
    area.onchange = () => applyScope(chosenScope());
    let connectorFilter = "all", selection = {}, stats = null, statsError = "", chart, selected, detail, detailError;
    let lastScope = "", scopeRevision = 0, pendingRevision, chartScript, rendered;
    function national(family) {
      if (!countries.has(family)) {
        const body = family === "all" ? {} : {connector:family};
        const record = {};
        record.request = new RequestSlot().load("/api/statistics", body).then(data => {
          record.data = data;
          if (family === connectorFilter && stats && stats.scope !== "switzerland") renderChart();
          return data;
        }).catch(error => { countries.delete(family); throw error; });
        countries.set(family, record);
      }
      return countries.get(family).request;
    }
    function loadCharts() {
      if (window.Chart || chartScript) return;
      chartScript = document.createElement("script");
      chartScript.src = panel.dataset.chartSrc;
      chartScript.onload = () => {
        renderChart();
        comparison.render();
      };
      chartScript.onerror = () => { chartScript.remove(); chartScript = null; };
      document.head.append(chartScript);
    }
    function ensureReference() {
      if (panel.hidden || view.value !== "amenity_access" || !stats || stats.scope === "switzerland" || countries.has(connectorFilter)) return;
      // The local results remain available if the optional national comparison fails.
      national(connectorFilter).catch(() => {});
    }
    function powerText() {
      const distribution = stats.power_distribution;
      const known = stats.power_known;
      const coverage = t("power_method",{known:n(known),n:n(stats.stations),missing:n(stats.stations-known)});
      if (!known) return coverage;
      return t("power_quartiles",{median:n(distribution.median_kw,2),low:n(distribution.q1_kw,2),high:n(distribution.q3_kw,2)}) + " " + coverage;
    }
    function coverage(count, total) {
      return total ? t("coverage_ratio",{with:n(count),all:n(total),pct:n(100 * count / total,1)}) : "—";
    }
    function series(reference) {
      const kind = view.value;
      if (kind === "amenity_access") {
        return Object.entries(stats.amenity_access.stations_with).sort((a,b) => b[1]-a[1]).map(([key,count]) => {
          const other = reference?.amenity_access.stations_with[key];
          return {label:t(key), value:100 * count/stats.stations, text:coverage(count,stats.stations),
            reference:reference ? 100 * other / reference.stations : null,
            referenceText:reference ? coverage(other,reference.stations) : null};
        });
      }
      if (kind === "power_distribution") {
        const {counts, thresholds_kw:cuts} = stats.power_distribution;
        return counts.map((value,i) => ({label:(i === 0 ? "< " + cuts[0] : i === cuts.length ? "≥ " + cuts.at(-1) : cuts[i-1] + "–<" + cuts[i]) + " kW",
          value, text:coverage(value,stats.power_known)}));
      }
      if (kind === "connectors") {
        const total = Object.values(stats.connector_families).reduce((sum, count) => sum + count, 0);
        return Object.entries(stats.connector_families)
          .map(([key, value]) => ({label: familyName(key), value, text: coverage(value, total)}))
          .sort((a, b) => b.value - a.value);
      }
      if (kind === "distance") return stats.distance_bands.map((value,i) =>
        ({label:["< 2 km","2–5 km","5–10 km","10–25 km","≥ 25 km"][i],value,text:n(value)}));
      return Object.entries(stats[kind]).map(([key,value]) => ({label: t(key),value,text:n(value)}))
        .sort((a,b) => b.value-a.value || a.label.localeCompare(b.label,Atlas.lang));
    }
    function chartMethod(kind) {
      if (!stats) return "";
      if (kind === "amenity_access") return stats.stations
        ? t("access_method",{n:n(stats.stations)}) : t("no_stations_scope");
      if (kind === "power_distribution") return powerText();
      if (kind === "amenities") return t("area_method");
      if (kind === "connectors") return t("connector_pie_method");
      if (kind === "distance") return t("distance_bands");
      return "";
    }
    function renderChart() {
      if (panel.hidden) return;
      const distanceOption = view.querySelector('[value="distance"]');
      const hasAddress = stats ? Boolean(stats.distance_bands) : Boolean(selection.location);
      distanceOption.disabled = distanceOption.hidden = !hasAddress;
      if (view.value === "distance" && distanceOption.hidden) view.value = "amenity_access";
      view.disabled = !stats;
      const kind = view.value, percentage = kind === "amenity_access";
      const country = countries.get(connectorFilter)?.data;
      const reference = percentage && stats?.scope !== "switzerland" && country?.stations ? country : null;
      const signature = [stats, reference, kind, Atlas.lang, document.documentElement.dataset.theme, window.Chart];
      if (rendered && signature.every((v,i) => v === rendered[i])) return;
      rendered = signature;
      chart?.destroy();
      chart = null;
      const breakdown = byId("stats-breakdown"), method = byId("chart-method");
      breakdown.replaceChildren();
      const hasSample = stats && (!percentage || stats.stations > 0) && (kind !== "power_distribution" || stats.power_known > 0);
      const rows = hasSample ? series(reference) : [];
      const description = view.selectedOptions[0].textContent;
      method.textContent = chartMethod(kind);
      if (reference && rows.length) method.textContent += " " + t("benchmark_note");
      canvas.parentElement.hidden = !rows.length || !window.Chart;
      if (!rows.length) {
        if (stats && kind === "connectors") breakdown.textContent = t("no_connectors");
        return;
      }
      const shown = kind === "connectors" ? pieRows(rows) : rows;
      const details = element("details");
      details.open = !window.Chart;
      details.append(element("summary", t("chart_values")));
      const list = element("dl");
      for (const row of rows) addMetric(list,row.label,row.text,reference ? t("switzerland") + " · " + row.referenceText : null);
      details.append(list);
      breakdown.append(details);
      if (!window.Chart) return;
      canvas.setAttribute("aria-label",description);
      if (kind === "connectors") {
        canvas.parentElement.hidden = !shown.length;
        if (!shown.length) return;
        canvas.parentElement.style.height = "290px";
        chart = new Chart(canvas, {
          type: "pie",
          data: {
            labels: shown.map(row => row.label),
            datasets: [
              {
                data: shown.map(row => row.value),
                backgroundColor: chartColors(),
                borderWidth: 2,
                borderColor: getComputedStyle(panel).backgroundColor
              }
            ]
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            color: chartText(),
            plugins: {
              legend: {position: "bottom", labels: {boxWidth: 10, padding: 12}},
              tooltip: {
                callbacks: {
                  label: context => shown[context.dataIndex].label + " · " + shown[context.dataIndex].text
                }
              }
            }
          }
        });
        return;
      }
      const dark = document.documentElement.dataset.theme === "dark";
      const vertical = kind === "power_distribution";
      const bars = vertical ? (dark ? "#f5ab84" : "#af5b39") : dark ? "#72cdb3" : "#28765d";
      const datasets = [{label:reference ? t("local_scope") : description, data:shown.map(r => r.value), backgroundColor:bars}];
      if (reference) datasets.push({label:t("switzerland"),data:shown.map(r=>r.reference),backgroundColor:dark ? "#98aab5" : "#8497a4"});
      canvas.parentElement.style.height = vertical ? "250px" : (42 + shown.length * (reference ? 38 : 29) + (reference ? 30 : 0)) + "px";
      chart = new Chart(canvas,{type:"bar",data:{labels:shown.map(r=>r.label),datasets},options:{
        indexAxis:vertical ? "x" : "y",responsive:true,maintainAspectRatio:false,animation:false,locale:Atlas.lang+"-CH",
        color:dark ? "#ededdf" : "#233b32",datasets:{bar:{barThickness:vertical ? 28 : reference ? 9 : 12,borderRadius:2}},
        plugins:{legend:{display:Boolean(reference),labels:{boxWidth:10}},tooltip:{callbacks:{
          label:ctx=>ctx.dataset.label + " · " + (ctx.datasetIndex ? shown[ctx.dataIndex].referenceText : shown[ctx.dataIndex].text)
        }}},
        scales:{[vertical ? "y" : "x"]:{beginAtZero:true,max:percentage ? 100 : undefined,ticks:{precision:0,maxTicksLimit:5,
          callback:value=>n(value) + (percentage ? " %" : ""),color:dark ? "#b9c9c3" : "#52665d"},grid:{color:dark ? "#37443e" : "#dce2da"}},
          [vertical ? "x" : "y"]:{ticks:{color:dark ? "#e0eae4" : "#34483e",autoSkip:false},grid:{display:false}}}
      }});
    }
    function renderStats() {
      let scope = stats?.scope;
      if (!scope) {
        scope = "switzerland";
        if (selection.location || selection.canton) scope = "canton";
        if (selection.geometry || selection.pending) scope = "route";
      }
      const code = stats?.canton || selection.canton;
      showCanton(code || null);
      if (panel.hidden) return;
      const name = cantonName(code);
      let scopeLabel = t(scope === "route" ? "corridor" : "switzerland");
      if (scope === "canton") {
        scopeLabel = name ? name + " · " + code : t("canton_label");
      }
      byId("stats-scope").textContent = scopeLabel;
      const summary = byId("stats-summary");
      summary.replaceChildren();
      const note = statsError || selection.error || (stats ? {route:"scope_route", canton:"scope_canton", switzerland:"scope_ch"}[scope]
        : selection.pending ? "stats_route_pending" : "stats_loading");
      status.textContent = t(note,{radius:stats?.radius_m ? distance(stats.radius_m) : ""});
      if (statsError === "stats_error") status.append(" ",retryButton(() => applyScope(selection,true)));
      if (stats) {
        addMetric(summary,t("station_count"),n(stats.stations));
        addMetric(summary,t("capacity"),stats.capacity == null ? "—" : n(stats.capacity),t("reported_at",{n:n(stats.capacity_known)}));
        addMetric(summary,t("max_power"),stats.max_power_kw == null ? "—" : n(stats.max_power_kw,1) + " kW",t("reported_at",{n:n(stats.power_known)}));
      }
      renderRouteCoverage(stats?.route_access);
      renderChart();
      ensureReference();
    }
    function renderRouteCoverage(access) {
      const section = byId("stats-route-coverage");
      section.hidden = !access?.length_m;
      if (section.hidden) return;
      const percent = 100 * access.covered_m / access.length_m;
      byId("route-coverage-percent").textContent = n(percent,1) + " %";
      byId("route-coverage-bar").value = percent;
      byId("route-coverage-gap").textContent = t("route_gap",{
        radius:distance(access.radius_m),gap:distance(access.longest_uncovered_m)
      });
      byId("route-coverage-note").textContent = t("route_access_method",{
        covered:distance(access.covered_m),total:distance(access.length_m),
        radius:distance(access.radius_m)
      });
    }
    async function loadScope() {
      if (stats || selection.pending || pendingRevision === scopeRevision || (panel.hidden && !selection.location)) return;
      const revision = pendingRevision = scopeRevision;
      const body = {...selection,connector:connectorFilter};
      try {
        let result;
        if (selection.canton) {
          result = await loadCanton(selection.canton, connectorFilter);
        } else if (selection.geometry || selection.location) {
          result = await statsRequest.load("/api/statistics",body);
        } else {
          result = await national(connectorFilter);
        }
        if (revision !== scopeRevision) return;
        stats = result;
      } catch (error) {
        if (cancelled(error) || revision !== scopeRevision) return;
        statsError = error.code === "outside_switzerland" ? error.code : "stats_error";
      } finally {
        if (pendingRevision === revision) pendingRevision = null;
      }
      renderStats();
    }
    function updateScope(next) {
      automaticSelection = next;
      applyScope(chosenScope());
    }
    function applyScope(next,force = false) {
      const key = connectorFilter + JSON.stringify(next);
      if (!force && lastScope === key) return;
      statsRequest.cancel();
      scopeRevision++;
      lastScope = key;
      selection = next;
      statsError = "";
      stats = null;
      renderStats();
      loadScope();
    }
    function show() { loadCharts(); renderStats();
      comparison.load();
      if (!statsError) loadScope(); }
    function setConnector(value) {
      if (connectorFilter === value) return;
      connectorFilter = value;
      detailRequest.cancel();
      selected = detail = null;
      renderDetail();
      clearSelected();
      applyScope(selection,true);
      comparison.load();
    }
    function renderDetail() {
      const container = byId("station-detail");
      container.hidden = !selected;
      if (!selected) return;
      const content = byId("station-content");
      content.replaceChildren();
      byId("station-title").textContent = stationName(selected);
      if (selected.tags.operator && selected.tags.operator !== stationName(selected)) {
        content.append(element("p", t("operator") + " · " + selected.tags.operator));
      }
      const actions = element("div", undefined, "station-actions");
      for (const kind of ["origin", "destination"]) {
        const button = element("button", t("use_" + kind));
        button.type = "button";
        button.onclick = () => { chooseEndpoint(kind, selected, stationName(selected), false); showPanel("route"); };
        actions.append(button);
      }
      const plan = element("button", t("route_from_here"));
      plan.type = "button";
      plan.onclick = () => planFromStation(selected);
      actions.append(plan);
      content.append(actions);
      if (detail) {
        const metrics = element("dl", undefined, "station-metrics");
        addMetric(metrics, t("capacity"), detail.capacity == null ? t("unknown") : n(detail.capacity));
        addMetric(metrics, t("max_power"), detail.max_power_kw == null ? t("unknown") : n(detail.max_power_kw, 1) + " kW");
        const sockets = Object.entries(detail.connectors).map(([key, value]) =>
          connector(key) + (value == null ? "" : " × " + n(value)));
        addMetric(metrics, t("connectors"), sockets.join(", ") || t("unknown"));
        content.append(metrics, element("h4", t("nearby", {radius: distance(detail.radius_m)})));
        const recorded = Object.entries(detail.amenities).filter(([, value]) => value > 0);
        if (recorded.length) {
          const nearby = element("dl", undefined, "amenity-list");
          for (const [key, value] of recorded) {
            const nearest = detail.nearby.find(place => place.tags.amenity === key);
            const note = nearest ? [nearest.tags["name:" + Atlas.lang] || nearest.tags.name, distance(nearest.distance_m)].filter(Boolean).join(" · ") : "";
            const row = addMetric(nearby, t(key), n(value), note);
            if (nearest) row.append(metadata(nearest.tags, t("place_data")));
          }
          content.append(element("p", t("nearest")), nearby);
        } else content.append(element("p", t("no_nearby")));
      } else {
        content.append(element("p", t(detailError ? "station_detail_error" : "station_loading")));
        if (detailError) content.append(retryButton(() => selectStation(selected)));
      }
      content.append(metadata(selected.tags, t("metadata")));
    }
    async function selectStation(station) {
      selected = station;
      detail = null;
      detailError = false;
      renderDetail();
      showPanel("statistics");
      byId("workbench").scrollTop = 0;
      try {
        const result = await detailRequest.load("/api/stations/" + encodeURIComponent(station.id));
        if (selected !== station) return;
        selected = result.station;
        detail = result;
      } catch (error) {
        if (cancelled(error) || selected !== station) return;
        detailError = true;
      }
      renderDetail();
    }
    byId("station-close").onclick = () => {
      detailRequest.cancel();
      selected = detail = null;
      renderDetail();
      clearSelected();
      byId("tab-statistics").focus();
    };
    view.onchange = () => { renderChart(); ensureReference(); };
    const comparison = createComparison(loadCanton, () => connectorFilter);
    window.addEventListener("atlas-language", () => {
      renderAreaOptions();
      renderStats(); renderDetail();
      comparison.translate(); });
    window.addEventListener("atlas-theme", () => {
      renderChart();
      comparison.render();
    });
    return {updateScope, selectStation, selectCanton, show, setConnector};
  }
  Object.assign(Atlas, {RequestSlot, cancelled, stationName, cantonName, createAnalysis, element});
})();

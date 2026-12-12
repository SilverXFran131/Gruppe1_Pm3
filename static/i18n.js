"use strict";

(() => {
  // Interface text is separate from original OSM names, opening hours and tags.
  const copy = {
    stats_area_label: ["Gebiet wählen", "Choisir une zone", "Scegli un’area"],
    stats_auto: ["Automatisch nach Adresse oder Route", "Selon l’adresse ou l’itinéraire", "In base all’indirizzo o al percorso"],
    compare_cantons: ["Kantone vergleichen", "Comparer les cantons", "Confronta i cantoni"],
    compare_choose: ["Zwei bis vier Kantone wählen", "Choisir deux à quatre cantons", "Scegli da due a quattro cantoni"],
    compare_station_method: ["Erfasste Stationen mit der gewählten Steckerauswahl. Grössere Kantone können mehr Stationen haben.", "Bornes recensées correspondant au filtre de prise. Les grands cantons peuvent compter davantage de bornes.", "Stazioni censite che corrispondono al filtro del connettore. I cantoni più grandi possono avere più stazioni."],
    compare_access_method: ["Anteil der ausgewählten Stationen mit einer kartierten Einrichtung in 500 m Luftlinie. Die Anteile ermöglichen den Vergleich unterschiedlich grosser Kantone.", "Part des bornes sélectionnées avec un service recensé à 500 m à vol d’oiseau. Les proportions permettent de comparer des cantons de tailles différentes.", "Quota delle stazioni selezionate con un servizio censito entro 500 m in linea d’aria. Le percentuali consentono di confrontare cantoni di dimensioni diverse."],
    compare_power_method: ["Anteil je Leistungsband unter Stationen mit verwertbarer Leistungsangabe. Höchste dokumentierte Leistung je Station.", "Part de chaque tranche parmi les bornes à puissance connue. Puissance maximale documentée par borne.", "Quota per fascia tra le stazioni con potenza nota. Potenza massima documentata per stazione."],
    compare_connector_method: ["Anteil der ausgewählten Stationen je Steckerfamilie. Eine Station kann mehrere Familien anbieten.", "Part des bornes sélectionnées pour chaque famille de prises. Une borne peut proposer plusieurs familles.", "Quota delle stazioni selezionate per famiglia di connettori. Una stazione può offrire più famiglie."],
    connector_pie_method: ["Anteile an allen Zuordnungen von Stationen zu Steckerfamilien. Typ 2 und Typ 2 mit Kabel zählen gemeinsam. Jede Station zählt einmal je Familie. Stationen ohne Steckerangabe bilden eine eigene Gruppe.", "Parts de toutes les associations entre bornes et familles de prises. Type 2 et Type 2 avec câble sont regroupés. Chaque borne compte une fois par famille. Les bornes sans prise renseignée forment un groupe distinct.", "Quote di tutte le associazioni tra stazioni e famiglie di connettori. Tipo 2 e Tipo 2 con cavo sono raggruppati. Ogni stazione conta una volta per famiglia. Le stazioni senza connettore documentato formano un gruppo separato."],
    chart_remainder: ["Übrige Familien", "Autres familles", "Famiglie rimanenti"],

    origin: ["Start", "Départ", "Partenza"],
    destination: ["Ziel", "Arrivée", "Arrivo"],
    pick_origin: ["Startpunkt auf der Karte wählen.", "Choisissez le départ sur la carte.", "Scegli la partenza sulla mappa."],
    pick_destination: ["Zielpunkt auf der Karte wählen.", "Choisissez l’arrivée sur la carte.", "Scegli la destinazione sulla mappa."],
    short_search: ["Mindestens drei Zeichen eingeben.", "Saisissez au moins trois caractères.", "Inserisci almeno tre caratteri."],
    searching: ["Adressen werden gesucht …", "Recherche d’adresses…", "Ricerca degli indirizzi…"],
    select_address: ["Adresse aus der Liste wählen.", "Choisissez une adresse dans la liste.", "Scegli un indirizzo dall’elenco."],
    no_addresses: ["Keine Adresse gefunden. Suchbegriff ändern oder einen Kartenpunkt wählen.", "Aucune adresse trouvée. Modifiez la recherche ou choisissez un point sur la carte.", "Nessun indirizzo trovato. Modifica la ricerca o scegli un punto sulla mappa."],
    geocoding_unavailable: ["Adresssuche nicht verfügbar. Einen Kartenpunkt wählen oder Koordinaten eingeben.", "Recherche indisponible. Choisissez un point sur la carte ou saisissez des coordonnées.", "Ricerca non disponibile. Scegli un punto sulla mappa o inserisci le coordinate."],
    need_points: ["Start und Ziel wählen.", "Choisissez un départ et une arrivée.", "Scegli la partenza e la destinazione."],
    need_origin: ["Startpunkt ergänzen, um die Route zu berechnen.", "Ajoutez un départ pour calculer l’itinéraire.", "Aggiungi la partenza per calcolare il percorso."],
    need_destination: ["Ziel ergänzen, um die Route zu berechnen.", "Ajoutez une arrivée pour calculer l’itinéraire.", "Aggiungi la destinazione per calcolare il percorso."],
    calculating: ["Route wird berechnet …", "Calcul de l’itinéraire…", "Calcolo del percorso…"],
    route_ready: ["Route berechnet.", "Itinéraire calculé.", "Percorso calcolato."],
    routing_unavailable: ["Routenberechnung nicht verfügbar. Bitte erneut versuchen.", "Calcul de l’itinéraire indisponible. Réessayez.", "Calcolo del percorso non disponibile. Riprova."],
    outside_region: ["Start und Ziel müssen im erfassten Routengebiet liegen.", "Le départ et l’arrivée doivent se trouver dans la zone couverte.", "La partenza e la destinazione devono trovarsi nell’area coperta."],
    no_segment: ["Im Umkreis von 250 m wurde keine befahrbare Strasse gefunden.", "Aucune route carrossable à moins de 250 m.", "Nessuna strada percorribile entro 250 m."],
    no_route: ["Zwischen diesen Punkten wurde keine befahrbare Route gefunden.", "Aucun itinéraire routier entre ces deux points.", "Nessun percorso stradale tra questi punti."],
    bad_coordinates: ["Gültige Koordinaten für Start und Ziel eingeben.", "Saisissez des coordonnées valides pour le départ et l’arrivée.", "Inserisci coordinate valide per la partenza e la destinazione."],
    snap_notice: ["Abstand zur Strasse bei Start und Ziel: {start} / {end}. Gestrichelte Verbindungen sind in der Fahrstrecke nicht enthalten.", "Écart à la route au départ et à l’arrivée : {start} / {end}. Les liaisons en pointillés sont exclues du trajet.", "Distanza dalla strada alla partenza e all’arrivo: {start} / {end}. I tratti tratteggiati sono esclusi dal percorso."],
    loading_stations: ["Ladestationen werden geladen …", "Chargement des bornes…", "Caricamento delle stazioni…"],
    loaded_stations: ["{n} Ladestationen auf der Karte", "{n} bornes sur la carte", "{n} stazioni sulla mappa"],
    empty_stations: ["Keine Ladestationen im Datenbestand.", "Aucune borne dans les données.", "Nessuna stazione nei dati."],
    station_error: ["Ladestationen konnten nicht geladen werden.", "Impossible de charger les bornes.", "Impossibile caricare le stazioni."],
    map_error: ["Kartenbibliothek nicht verfügbar. Seite neu laden.", "Bibliothèque cartographique indisponible. Rechargez la page.", "Libreria cartografica non disponibile. Ricarica la pagina."],
    tile_error: ["Hintergrundkarte konnte nicht vollständig geladen werden.", "Le fond de carte n’a pas pu être chargé entièrement.", "Impossibile caricare completamente la mappa di base."],
    zoom_in_label: ["Vergrössern", "Agrandir", "Ingrandisci"],
    zoom_out_label: ["Verkleinern", "Réduire", "Riduci"],
    coverage: ["Die gestrichelte Grenze zeigt das Routengebiet.", "Le contour en pointillés délimite la zone de calcul.", "Il bordo tratteggiato delimita l’area di calcolo."],
    no_coverage: ["Grenze des Routengebiets nicht verfügbar.", "Limite de la zone de calcul indisponible.", "Confine dell’area di calcolo non disponibile."],
    cluster_select: ["{n} Ladestationen. Station aus der Liste wählen.", "{n} bornes. Choisissez une borne dans la liste.", "{n} stazioni. Scegli una stazione dall’elenco."],
    canton_group: ["{name} ({code}) · {n} Ladestationen. Kanton öffnen.", "{name} ({code}) · {n} bornes. Ouvrir le canton.", "{name} ({code}) · {n} stazioni. Apri il cantone."],
    all_cantons: ["Zur Kantonsübersicht", "Vue des cantons", "Panoramica dei cantoni"],
    clear_canton: ["{code} · Kanton abwählen", "{code} · Désélectionner le canton", "{code} · Deseleziona cantone"],
    leave_canton: ["{code} · Alle Kantone anzeigen", "{code} · Afficher tous les cantons", "{code} · Mostra tutti i cantoni"],
    overview_note: ["Die Zahl je Kanton entspricht seinen erfassten Ladestationen. Einen Kanton wählen, um die Standorte zu sehen.", "Chaque nombre indique les bornes recensées dans le canton. Sélectionnez un canton pour voir les sites.", "Ogni numero indica le stazioni censite nel cantone. Scegli un cantone per vedere i siti."],
    canton_note: ["Erfasste Ladestationen im Kanton {code}.", "Bornes recensées dans le canton {code}.", "Stazioni censite nel cantone {code}."],
    viewport_note: ["Erfasste Ladestationen im Kartenausschnitt.", "Bornes recensées dans la vue actuelle.", "Stazioni censite nella vista corrente."],
    canton_counts_error: ["Kantonssummen derzeit nicht verfügbar.", "Totaux cantonaux indisponibles.", "Totali cantonali non disponibili."],
    station: ["Ladestation", "Borne de recharge", "Stazione di ricarica"],
    use_origin: ["Als Start", "Départ ici", "Parti da qui"],
    route_from_here: ["Von hier Ziel wählen", "Choisir une arrivée depuis ici", "Scegli la meta da qui"],
    use_destination: ["Als Ziel", "Arrivée ici", "Arriva qui"],
    switzerland: ["Schweiz", "Suisse", "Svizzera"],
    canton_label: ["Kanton", "Canton", "Cantone"],
    chart_values: ["Werte anzeigen", "Afficher les valeurs", "Mostra i valori"],
    corridor: ["Entlang der Route", "Le long de l’itinéraire", "Lungo il percorso"],
    stats_loading: ["Statistik wird berechnet …", "Calcul des statistiques…", "Calcolo delle statistiche…"],
    stats_error: ["Die Statistik konnte nicht geladen werden.", "Impossible de charger les statistiques.", "Impossibile caricare le statistiche."],
    stats_route_pending: ["Die Routenstatistik erscheint, sobald die Fahrstrecke vorliegt.", "Les statistiques seront disponibles après le calcul de l’itinéraire.", "Le statistiche saranno disponibili dopo il calcolo del percorso."],
    outside_switzerland: ["Dieser Punkt liegt ausserhalb der Schweiz. Es ist keine Kantonsstatistik verfügbar.", "Ce point est hors de Suisse. Aucune statistique cantonale disponible.", "Questo punto è fuori dalla Svizzera. Le statistiche cantonali non sono disponibili."],
    scope_ch: ["Erfasste Standorte innerhalb der Schweizer Landesgrenze.", "Sites recensés à l’intérieur des frontières suisses.", "Siti censiti entro i confini svizzeri."],
    scope_canton: ["Erfasste Standorte innerhalb der Kantonsgrenze.", "Sites recensés à l’intérieur du canton.", "Siti censiti entro i confini cantonali."],
    scope_route: ["Erfasste Standorte bis {radius} Luftlinie beidseits der Fahrstrecke.", "Sites recensés jusqu’à {radius} à vol d’oiseau de part et d’autre du trajet.", "Siti censiti fino a {radius} in linea d’aria su entrambi i lati del percorso."],
    station_count: ["Ladestationen", "Bornes de recharge", "Stazioni di ricarica"],
    capacity: ["Erfasste Ladeplätze", "Places de recharge recensées", "Posti di ricarica censiti"],
    max_power: ["Höchste erfasste Leistung", "Puissance maximale recensée", "Potenza massima censita"],
    reported_at: ["Angabe bei {n} Stationen", "Valeur connue pour {n} bornes", "Dato disponibile per {n} stazioni"],
    unknown: ["Keine Angabe", "Non renseigné", "Dato assente"],
    amenities: ["Einrichtungen", "Services", "Servizi"],
    connectors: ["Steckertypen", "Types de prises", "Tipi di connettore"],
    distance_bands: ["Ladestationen nach Luftlinie", "Bornes par distance à vol d’oiseau", "Stazioni per distanza in linea d’aria"],

    domestic: ["Haushaltssteckdose", "Prise domestique", "Presa domestica"],
    ebike_proprietary: ["Herstellerspezifisch (E-Bike)", "Spécifique au fabricant (vélo électrique)", "Proprietario (bici elettrica)"],
    no_connectors: ["Keine Steckertypen erfasst.", "Aucun type de prise recensé.", "Nessun tipo di connettore censito."],
    toilets: ["Toiletten", "Toilettes", "Servizi igienici"],
    drinking_water: ["Trinkwasser", "Eau potable", "Acqua potabile"],
    restaurant: ["Restaurants", "Restaurants", "Ristoranti"],
    cafe: ["Cafés", "Cafés", "Caffè"],
    parking: ["Parkplätze", "Parkings", "Parcheggi"],
    pharmacy: ["Apotheken", "Pharmacies", "Farmacie"],
    nearby: ["Einrichtungen im Umkreis von {radius}", "Services dans un rayon de {radius}", "Servizi entro un raggio di {radius}"],
    nearest: ["Jeweils nächster erfasster Standort nach Luftlinie", "Site recensé le plus proche à vol d’oiseau pour chaque catégorie", "Sito censito più vicino in linea d’aria per categoria"],
    no_nearby: ["Keine dieser Einrichtungen im Umkreis erfasst.", "Aucun de ces services recensé dans ce rayon.", "Nessuno di questi servizi censito nel raggio indicato."],
    place_data: ["Angaben zum nächsten Standort", "Fiche du site le plus proche", "Dati del sito più vicino"],
    metadata: ["Originaldaten aus OpenStreetMap", "Données d’origine OpenStreetMap", "Dati originali di OpenStreetMap"],
    operator: ["Betreiber", "Exploitant", "Gestore"],
    station_loading: ["Stationsumfeld wird geladen …", "Chargement des environs…", "Caricamento dei dintorni…"],
    station_detail_error: ["Stationsumfeld derzeit nicht verfügbar.", "Environs de la borne indisponibles.", "Dintorni della stazione non disponibili."],
    retry: ["Erneut versuchen", "Réessayer", "Riprova"],
    origin_required: ["Für die Energieanalyse zuerst einen Startpunkt wählen.", "Choisissez un départ pour estimer l’énergie.", "Scegli una partenza per stimare l’energia."],
    invalid_consumption: ["Einen gültigen Verbrauch in kWh/100 km eingeben.", "Saisissez une consommation valide en kWh/100 km.", "Inserisci un consumo valido in kWh/100 km."],
    heatmap_loading: ["Strassenabschnitte werden berechnet …", "Calcul des tronçons routiers…", "Calcolo dei tratti stradali…"],
    heatmap_unavailable: ["Strassenanalyse derzeit nicht verfügbar.", "Analyse des rues indisponible.", "Analisi stradale non disponibile."],
    empty_streets: ["Keine erfassten Strassen in diesem Ausschnitt.", "Aucune rue recensée dans cette vue.", "Nessuna strada censita in questa vista."],
    unreachable: ["Nicht erreichbar / ohne Daten", "Inaccessible / sans données", "Irraggiungibile / dati assenti"],
    distance_layer: ["Fahrstrecke zur nächsten Ladestation", "Distance routière à la borne la plus proche", "Distanza stradale dalla stazione più vicina"],
    energy_option: ["Energie ab Startpunkt A", "Énergie depuis le départ A", "Energia dalla partenza A"],
    energy_layer: ["Energie ab Startpunkt A", "Énergie depuis le départ A", "Energia dalla partenza A"],
    energy_from: ["Startpunkt A · {place}", "Départ A · {place}", "Partenza A · {place}"],
    energy_formula: ["Kürzeste Fahrstrecke ab A × {consumption} kWh/100 km. Höhenprofil und Verkehr sind unberücksichtigt.", "Trajet routier le plus court depuis A × {consumption} kWh/100 km. Le relief et le trafic sont exclus.", "Percorso stradale più breve da A × {consumption} kWh/100 km. Dislivello e traffico sono esclusi."],
    layers_filters: ["Ebenen und Filter", "Calques et filtres", "Livelli e filtri"],
    connector_label: ["Steckertyp", "Type de prise", "Tipo di connettore"],
    filter_summary: ["Steckertyp · {type}", "Prise · {type}", "Connettore · {type}"],
    family_all: ["Alle Steckertypen", "Tous les types de prises", "Tutti i connettori"],
    family_type2: ["Typ 2 (AC)", "Type 2 (AC)", "Tipo 2 (AC)"],
    family_ccs: ["CCS (Combo)", "CCS (Combo)", "CCS (Combo)"],
    family_type1: ["Typ 1 (AC)", "Type 1 (AC)", "Tipo 1 (AC)"],
    family_tesla: ["Tesla (ältere Angabe) / NACS", "Tesla (ancienne désignation) / NACS", "Tesla (vecchia denominazione) / NACS"],
    family_other: ["Weitere Steckertypen", "Autres types de prises", "Altri connettori"],
    family_unknown: ["Steckertyp unbekannt", "Prise non renseignée", "Connettore non documentato"],
    chart_access: ["Einrichtungen bei Ladestationen", "Services près des bornes", "Servizi vicino alle stazioni"],
    chart_area: ["Einrichtungen im Gebiet", "Services dans la zone", "Servizi nell’area"],
    chart_power: ["Verteilung der Ladeleistung", "Répartition des puissances", "Distribuzione delle potenze"],
    route_coverage: ["Strecke in Stationsnähe", "Trajet à proximité d’une borne", "Percorso vicino a una stazione"],
    coverage_calculation: ["Berechnung", "Méthode de calcul", "Metodo di calcolo"],
    route_gap: ["Der längste Abschnitt ohne passende Station im Umkreis von {radius} misst {gap}.", "Le plus long tronçon sans borne correspondante dans un rayon de {radius} mesure {gap}.", "Il tratto più lungo senza una stazione corrispondente nel raggio di {radius} misura {gap}."],
    route_access_method: ["Auf {covered} von {total} liegt eine kartierte Station der gewählten Steckerauswahl höchstens {radius} Luftlinie entfernt. Gemessen entlang der Route im Schweizer Koordinatensystem LV95. Die Zufahrt kann länger sein.", "Sur {covered} du trajet de {total}, une borne correspondant au filtre se trouve à {radius} ou moins à vol d’oiseau. La mesure suit le trajet dans le système suisse de coordonnées MN95. L’accès routier peut être plus long.", "Per {covered} su {total} del percorso si trova una stazione del tipo selezionato entro {radius} in linea d’aria. La misura segue il percorso nel sistema di coordinate svizzero MN95. L’accesso stradale può essere più lungo."],
    access_method: ["Anteil der {n} ausgewählten Ladestationen mit mindestens einer kartierten Einrichtung im Umkreis von 500 m Luftlinie. Jede Station zählt je Kategorie einmal.", "Part des {n} bornes sélectionnées ayant au moins un service recensé à 500 m à vol d’oiseau. Chaque borne compte une fois par catégorie.", "Quota delle {n} stazioni selezionate con almeno un servizio censito entro 500 m in linea d’aria. Ogni stazione conta una volta per categoria."],
    area_method: ["Alle kartierten Einrichtungen im Auswertungsgebiet, unabhängig von der Nähe zu einer Ladestation oder vom Steckertyp.", "Tous les services recensés dans la zone, indépendamment de leur proximité avec une borne ou du type de prise.", "Tutti i servizi censiti nell’area, indipendentemente dalla vicinanza a una stazione o dal connettore."],
    power_method: ["Höchste dokumentierte Leistung je Station. Leistungsangaben bei {known} von {n} Stationen, bei {missing} fehlt eine verwertbare Angabe.", "Puissance maximale documentée par borne. Puissance connue pour {known} bornes sur {n}, donnée manquante pour {missing}.", "Potenza massima documentata per stazione. Potenza nota per {known} stazioni su {n}, dato mancante per {missing}."],
    power_quartiles: ["Median {median} kW · mittlere 50 % von {low} bis {high} kW.", "Médiane de {median} kW · moitié centrale entre {low} et {high} kW.", "Mediana di {median} kW · il 50% centrale è tra {low} e {high} kW."],
    no_stations_scope: ["Keine passenden Ladestationen für diese Auswertung erfasst.", "Aucune borne correspondante recensée pour cette analyse.", "Nessuna stazione corrispondente censita per questa analisi."],
    benchmark_note: ["Vergleich mit allen Schweizer Stationen derselben Steckerauswahl.", "Comparaison avec les bornes suisses correspondant au même filtre de prise.", "Confronto con le stazioni svizzere che corrispondono allo stesso filtro."],
    coverage_ratio: ["{with} von {all} · {pct} %", "{with} sur {all} · {pct} %", "{with} su {all} · {pct} %"],
    local_scope: ["Auswahl", "Sélection", "Selezione"],
    road_national: ["Autobahnen und Schnellstrassen", "Autoroutes et voies rapides", "Autostrade e superstrade"],
    road_regional: ["Übergeordnetes Strassennetz", "Réseau routier principal", "Rete stradale principale"],
    road_district: ["Haupt- und Verbindungsstrassen", "Routes principales et de liaison", "Strade principali e di collegamento"],
    road_neighbourhood: ["Strassen im Quartier", "Rues de quartier", "Strade di quartiere"],
    road_street: ["Einzelne Strassenabschnitte", "Tronçons de rue individuels", "Singoli tratti stradali"],
    road_mean: ["Mittel je Rasterzelle, gewichtet nach erreichbarer Strassenlänge.", "Moyenne par maille pondérée par la longueur de route accessible.", "Media per cella ponderata per la lunghezza stradale raggiungibile."],
    road_reachable: ["{pct} % der dargestellten Strassenlänge erreichbar", "{pct} % de la longueur représentée accessible", "{pct} % della lunghezza mostrata raggiungibile"],
    scale_local: ["kWh-Farbskala für das geladene Gebiet.", "Échelle en kWh pour la zone chargée.", "Scala in kWh per l’area caricata."],
    street_note: ["Wert an der Mitte jedes Abschnitts im gerichteten Strassennetz.", "Valeur au milieu de chaque tronçon du réseau routier orienté.", "Valore al centro di ogni tratto della rete stradale direzionale."],
    close: ["Schliessen", "Fermer", "Chiudi"]
  };

  const languages = ["de", "fr", "it"];
  function stored(key) {
    try { return localStorage.getItem("ladeatlas." + key); } catch { return null; }
  }
  function save(key, value) {
    try { localStorage.setItem("ladeatlas." + key, value); } catch { /* Private browsing. */ }
  }
  let lang = stored("language");
  if (!languages.includes(lang)) lang = "de";
  function t(key, values = {}) {
    const template = copy[key]?.[languages.indexOf(lang)] ?? window.atlasUiCopy?.[lang]?.[key] ?? key;
    return template.replace(/\{(\w+)\}/g, (whole, name) => values[name] ?? whole);
  }
  const numberFormats = new Map();
  function n(value, digits = 0) {
    const key = lang + digits;
    if (!numberFormats.has(key)) {
      numberFormats.set(key, new Intl.NumberFormat(lang + "-CH", {maximumFractionDigits: digits}));
    }
    return numberFormats.get(key).format(value);
  }
  function distance(meters) {
    return meters >= 1000 ? n(meters / 1000, 1) + " km" : n(meters) + " m";
  }
  // Keep live status messages translatable even after their request has finished.
  const messages = new Map();
  function message(element, key, values) {
    if (!element) return;
    messages.set(element, {key, values});
    element.textContent = key ? t(key, values) : "";
  }
  const root = document.documentElement;
  const language = document.getElementById("language-select");
  const theme = document.getElementById("theme-toggle");
  function translate() {
    root.lang = lang;
    for (const [attribute, target] of Object.entries({
      "data-i18n": null, "data-i18n-label": "aria-label", "data-i18n-title": "title",
      "data-i18n-placeholder": "placeholder", "data-i18n-content": "content"
    })) {
      document.querySelectorAll("[" + attribute + "]").forEach(el => {
        const key = el.getAttribute(attribute);
        if (target) el.setAttribute(target, t(key));
        else el.textContent = t(key);
      });
    }
    messages.forEach(({key, values}, el) => { el.textContent = key ? t(key, values) : ""; });
    language.value = lang;
  }
  language.addEventListener("change", () => {
    if (!languages.includes(language.value)) return;
    lang = language.value;
    save("language", lang);
    translate();
    window.dispatchEvent(new Event("atlas-language"));
  });
  const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
  function setTheme(value) {
    root.dataset.theme = value;
    theme.setAttribute("aria-pressed", String(value === "dark"));
    window.dispatchEvent(new Event("atlas-theme"));
  }
  theme.addEventListener("click", () => {
    const next = root.dataset.theme === "dark" ? "light" : "dark";
    save("theme", next);
    setTheme(next);
  });
  systemTheme.addEventListener("change", event => {
    if (!stored("theme")) setTheme(event.matches ? "dark" : "light");
  });
  window.Atlas = {t, n, distance, message, get lang() { return lang; }};
  translate();
  setTheme(stored("theme") || (systemTheme.matches ? "dark" : "light"));
})();

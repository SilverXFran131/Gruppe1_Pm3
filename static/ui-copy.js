"use strict";

// German is the source language of the server-rendered interface.
window.atlasUiCopy = (() => {
  const entries = [
    ["Ladestationen in der Schweiz finden, Fahrten planen und die Ladeinfrastruktur untersuchen.",
      "Découvrez les bornes de recharge en Suisse, planifiez vos trajets et analysez les infrastructures de recharge.",
      "Trova le stazioni di ricarica in Svizzera, pianifica i viaggi e analizza le infrastrutture di ricarica."],
    ["Ladeatlas · Schweiz", "Ladeatlas · Suisse", "Ladeatlas · Svizzera"],
    ["Schweiz", "Suisse", "Svizzera"],
    ["Zur Adresseingabe", "Aller à la saisie d’adresse", "Vai all’inserimento dell’indirizzo"],
    ["Ansicht", "Vue", "Vista"],
    ["Karte", "Carte", "Mappa"],
    ["Route", "Itinéraire", "Percorso"],
    ["Statistik", "Statistiques", "Statistiche"],
    ["Sprache", "Langue", "Lingua"],
    ["Dunkelmodus", "Mode sombre", "Modalità scura"],
    ["Interaktive Karte der Ladestationen und Routen", "Carte interactive des bornes de recharge et des itinéraires", "Mappa interattiva delle stazioni di ricarica e dei percorsi"],
    ["Kartenwerkzeuge", "Outils cartographiques", "Strumenti della mappa"],
    ["Routenplaner", "Planification d’itinéraire", "Pianificazione del percorso"],
    ["Start und Ziel tauschen", "Inverser le départ et l’arrivée", "Inverti partenza e destinazione"],
    ["Start", "Départ", "Partenza"],
    ["Ziel", "Arrivée", "Destinazione"],
    ["Startadresse oder Ort", "Adresse ou lieu de départ", "Indirizzo o luogo di partenza"],
    ["Zieladresse oder Ort", "Adresse ou lieu d’arrivée", "Indirizzo o luogo di arrivo"],
    ["Start auf der Karte wählen", "Choisir le départ sur la carte", "Scegli la partenza sulla mappa"],
    ["Ziel auf der Karte wählen", "Choisir l’arrivée sur la carte", "Scegli la destinazione sulla mappa"],
    ["Auf Karte wählen", "Sur la carte", "Sulla mappa"],
    ["Adresse suchen", "Rechercher une adresse", "Cerca indirizzo"],
    ["Suchergebnisse für den Start", "Résultats pour le départ", "Risultati per la partenza"],
    ["Suchergebnisse für das Ziel", "Résultats pour l’arrivée", "Risultati per la destinazione"],
    ["Koordinaten eingeben", "Saisir les coordonnées", "Inserisci le coordinate"],
    ["Breitengrad", "Latitude", "Latitudine"],
    ["Längengrad", "Longitude", "Longitudine"],
    ["Route berechnen", "Calculer l’itinéraire", "Calcola il percorso"],
    ["Route zurücksetzen", "Effacer l’itinéraire", "Cancella il percorso"],
    ["Fahrzeit", "Durée", "Tempo di viaggio"],
    ["Strecke", "Distance", "Distanza"],
    ["Energiebedarf", "Énergie estimée", "Energia stimata"],
    ["Schätzung ohne Verkehr und Ladestopps.", "Estimation hors trafic et arrêts de recharge.", "Stima senza traffico e soste di ricarica."],
    ["Routendaten und Abdeckung", "Données routières et couverture", "Dati stradali e copertura"],
    ["Adresssuche", "Recherche d’adresses", "Ricerca indirizzi"],
    ["Gewählte Ladestation", "Borne sélectionnée", "Stazione di ricarica selezionata"],
    ["Station schliessen", "Fermer la fiche de la borne", "Chiudi la scheda della stazione"],
    ["Auswertungsgebiet", "Périmètre d’analyse", "Area di analisi"],
    ["Diagramm", "Graphique", "Grafico"],
    ["Einrichtungen", "Services", "Servizi"],
    ["Steckertypen", "Types de prises", "Tipi di connettore"],
    ["Distanz zur Ladestation", "Distance à la borne", "Distanza dalla stazione"],
    ["Statistisches Diagramm", "Graphique statistique", "Grafico statistico"],
    ["Kartenebenen", "Calques", "Livelli mappa"],
    ["Strassennetz", "Réseau routier", "Rete stradale"],
    ["Keine Einfärbung", "Sans coloration", "Senza colorazione"],
    ["Energiebedarf ab Start", "Énergie depuis le départ", "Energia dalla partenza"],
    ["Fahrzeugverbrauch", "Consommation du véhicule", "Consumo del veicolo"],
    ["Ladestationen", "Bornes", "Stazioni di ricarica"],
    ["Der Import umfasst auch Nachbarländer. Er enthält Stationen ohne ausdrückliches Autoverbot. Verfügbarkeit und Preise werden nicht live erfasst.",
      "Les données incluent les pays voisins et les bornes sans interdiction explicite pour les voitures. La disponibilité et les tarifs ne sont pas actualisés en temps réel.",
      "I dati includono i Paesi vicini e le stazioni senza divieto esplicito per le auto. Disponibilità e tariffe non sono aggiornate in tempo reale."],
    ["Erneut versuchen", "Réessayer", "Riprova"]
  ];
  const catalog = { de: {}, fr: {}, it: {} };
  for (const [de, fr, it] of entries) {
    catalog.de[de] = de;
    catalog.fr[de] = fr;
    catalog.it[de] = it;
  }
  return catalog;
})();

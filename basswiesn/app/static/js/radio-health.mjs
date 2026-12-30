/** Explain only the server's selected, persisted cause, never a guess at live audio. */
const advice = {
  NO_DATA: ["Noch keine Beobachtung gespeichert. Das Radio kann trotzdem erreichbar sein.",
    "No observation saved yet. The radio may still be reachable."],
  STALE: ["Die Daten sind zu alt für eine aktuelle Einschätzung. Prüfe den Zeitpunkt in der Diagnose-Zeitlinie.",
    "The data is too old for a current assessment. Check the timestamp in the diagnostic timeline."],
  NETWORK: ["Prüfe die Verbindung zum Radio: Stromversorgung, WLAN und zuletzt bekannte Adresse.",
    "Check the connection to the radio: power, Wi-Fi and its last known address."],
  PROVIDER: ["Prüfe den Anbieter und das Konto der gewählten Quelle. Andere Quellen können weiterhin funktionieren.",
    "Check the provider and account for the selected source. Other sources may still work."],
  STREAM: ["Prüfe die Senderadresse im Preset-Prüfer. Ein erreichbarer Anbieter garantiert keinen abspielbaren Stream.",
    "Check the station URL in the preset checker. An available provider does not guarantee a playable stream."],
  PLAYBACK: ["Prüfe die Wiedergabedetails und das erste Ereignis vor dem Abbruch in der Diagnose-Zeitlinie.",
    "Check playback details and the first event before the interruption in the diagnostic timeline."],
  METADATA: ["Prüfe die Aktualität der Titelinformationen. Fehlende Titel bedeuten keinen Tonausfall.",
    "Check when track information was updated. Missing titles do not mean the audio stopped."],
  REPORTING: ["Prüfe die Rückmeldungen an den Anbieter. Ein Meldefehler allein bedeutet keinen Tonausfall.",
    "Check reports to the provider. A reporting error alone does not mean the audio stopped."],
  NONE: ["Kein Fehler in den vorliegenden Beobachtungen. Hörbarer Ton wird nicht geprüft.",
    "No fault in the available observations. Audible sound is not checked."],
};

const areas = {
  network: ["Netzwerk", "Network"], provider: ["Anbieter", "Provider"], stream: ["Stream", "Stream"],
  playback: ["Wiedergabe", "Playback"], metadata: ["Titelinformationen", "Metadata"],
  reporting: ["Rückmeldungen", "Reporting"],
};

const statuses = {
  OK: ["OK", "OK"], WARN: ["Hinweis", "Warning"], ERROR: ["Fehler", "Error"], UNKNOWN: ["Unbekannt", "Unknown"],
};

function statusText(status, t) {
  return t(...(Object.hasOwn(statuses, status) ? statuses[status] : statuses.UNKNOWN));
}

export function radioHint(summary, t) {
  if (!summary?.error && Object.hasOwn(advice, summary?.cause)) return t(...advice[summary.cause]);
  return t("Keine eindeutige Übersicht verfügbar. Prüfe die Einzelwerte unten.",
    "No unambiguous overview available. Check the individual readings below.");
}

export function renderRadioSummary(panel, health, t) {
  panel.replaceChildren();
  panel.hidden = !health.deviceId;
  if (panel.hidden) return;
  if (health.loading) {
    panel.textContent = t("Lade gespeicherte Beobachtungen …", "Loading saved observations …");
    return;
  }

  const summary = health.summary?.device_id === health.deviceId ? health.summary : null;
  const heading = document.createElement("h3");
  heading.textContent = t("Gespeicherter Stand", "Saved status") + " · " + statusText(summary?.status, t);
  const observed = Date.parse(summary?.observed_at);
  if (Number.isFinite(observed)) heading.textContent += " · " + new Date(observed).toLocaleString();
  const reason = document.createElement("p");
  reason.textContent = radioHint(summary, t);
  panel.append(heading, reason);
  if (!summary?.checks) return;
  const list = document.createElement("div");
  list.className = "button-row";
  for (const [area, label] of Object.entries(areas)) {
    const badge = document.createElement("small");
    const status = summary.checks[area];
    badge.className = "status-pill";
    if (status === "ERROR") badge.classList.add("status-danger");
    if (status === "WARN") badge.classList.add("status-warning");
    badge.textContent = t(...label) + ": " + statusText(status, t);
    list.append(badge);
  }
  panel.append(list);
  const recent = document.createElement("details");
  const label = document.createElement("summary");
  label.textContent = t("Letzte Beobachtungen · 7 Tage", "Last observations · 7 days");
  recent.append(label);
  for (const [key, names] of Object.entries({
    connection: ["Verbindungsfehler", "Connection failure"],
    playback: ["Wiedergabeproblem", "Playback problem"],
    restart: ["Neustart bestätigt", "Restart confirmed"],
  })) {
    const when = Date.parse(summary.recent?.[key]);
    const line = document.createElement("div");
    line.textContent = t(...names) + ": " + (Number.isFinite(when)
      ? new Date(when).toLocaleString() : t("kein Nachweis", "no evidence"));
    recent.append(line);
  }
  panel.append(recent);
}

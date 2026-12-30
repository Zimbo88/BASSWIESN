import { mountAudioProfiles } from "./provider-audio-profiles.mjs";

/** Narrow, local-only extraction. Never display arbitrary metadata or request a URI. */
const maxXML = 65536;
const maxAudio = 1048576;

function numericField(raw) {
  if (!/^[0-9]{1,10}$/.test(raw) || Number(raw) > 4294967295) throw Error();
  return Number(raw);
}

function child(parent, name) {
  const found = Array.from(parent.children).filter(el => el.localName === name);
  if (found.length !== 1) throw Error();
  return found[0];
}

function localRoot(text) {
  const xml = text.trim().replace(/^<\?xml\s[^?]*\?>/i, "");
  if (/<!DOCTYPE|<!ENTITY|<\?|www\.w3\.org\/(?:1999\/xhtml|2000\/svg)/i.test(xml)) throw Error();
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  if (doc.getElementsByTagNameNS("*", "parsererror").length) throw Error();
  return doc.documentElement;
}

function qualityReport(root, copy) {
  if (root.localName === "DIDL-Lite") {
    const item = child(root, "item");
    const resource = child(item, "res");
    const bitrate = numericField(resource.getAttribute("bitrate"));
    return copy("Angebotener Wert", "Offered value") + " · DIDL-Lite res@bitrate: " + bitrate;
  }
  if (root.localName === "updates") root = child(root, "serviceSettingsUpdated");
  if (root.localName === "serviceSettingsUpdated") root = child(root, "serviceSettings");
  const introspect = root.localName === "spotifyIntrospectResponse";
  if (!introspect && !["ServiceSettings", "serviceSettings", "StreamingQualityResponse"].includes(root.localName)) throw Error();
  const quality = child(root, "streamingQuality");
  if (quality.children.length) throw Error();
  const mode = numericField(quality.textContent.trim());
  const label = introspect ? "Spotify" : root.localName;
  return label + " · " + copy("Gemeldeter Qualitätscode", "Reported quality code") + ": " + mode;
}

export function mountProviderObservation(grid, getJson, copy) {
  function node(parent, tag, content = "", id = "") {
    const el = document.createElement(tag);
    if (id) el.id = id;
    el.textContent = content;
    parent.append(el);
    return el;
  }

  const root = document.createElement("div");
  root.className = "lab-only";
  grid.after(root);
  let snapshot, measuring;

  function panel(title, explanation) {
    const element = node(root, "details");
    node(element, "summary", title);
    node(element, "p", explanation).className = "muted-copy";
    return element;
  }

  function button(parent, title, id) {
    const el = node(parent, "button", title, id);
    el.type = "button";
    el.className = "command";
    return el;
  }

  function file(parent, label, accept, id) {
    const input = node(node(parent, "label", label), "input", "", id);
    input.type = "file";
    input.accept = accept;
    return input;
  }

  function roomSummary(target, room) {
    const box = node(target, "article");
    box.className = "provider-card";
    node(box, "strong", room.name || copy("Ohne Namen", "Unnamed"));
    const signals = [
      [copy("Quelle bereit", "Source ready"), room.source_available],
      [copy("Dienst verfügbar", "Service available"), room.service_available],
      [copy("Spotify ausgewählt", "Spotify selected"), room.spotify_selected],
      [copy("Spotify-Wiedergabe gemeldet", "Spotify playback reported"), room.spotify_playing],
    ];
    for (const [label, signal] of signals) {
      const row = node(box, "div");
      const state = signal?.freshness === "STALE" ? copy("Veraltet", "Stale")
        : signal?.freshness !== "RECENT" || typeof signal.value !== "boolean" ? copy("Unbekannt", "Unknown")
        : signal.value ? copy("Ja", "Yes") : copy("Nein", "No");
      node(row, "span", label + ": " + state);
      if (signal?.observed_at) node(row, "small", new Date(signal.observed_at).toLocaleString());
    }
  }

  function spotifyPanel() {
    const section = panel(copy("Spotify Connect · Gespeicherte Meldungen", "Spotify Connect · Saved reports"),
      copy("Alle Räume, ohne Radiokontakt. Ein verfügbarer Dienst ist noch keine spielbereite Quelle. Sichtbarkeit in Spotify, Anmeldung und Ton bleiben ungeprüft.",
        "All rooms, no radio contact. An available service does not mean the source is ready. Spotify discovery, sign-in and audio are not verified."));
    const load = button(section, copy("Gespeicherte Werte vergleichen", "Compare saved reports"), "provider-snapshot-load");
    const message = node(section, "p");
    message.setAttribute("role", "status");
    const rooms = node(section, "div", "", "provider-snapshot-rooms");
    rooms.className = "provider-status-grid";
    load.addEventListener("click", async () => {
      rooms.replaceChildren();
      load.disabled = true;
      message.textContent = copy("Lade …", "Loading …");
      const controller = new AbortController();
      snapshot = controller;
      try {
        const data = await getJson("/api/lab/provider-observation", { signal: controller.signal });
        if (snapshot !== controller) return;
        if (data?.origin !== "DATABASE_ONLY" || !Array.isArray(data.rooms)) throw Error();
        data.rooms.forEach(room => roomSummary(rooms, room));
        message.textContent = data.rooms.length
          ? copy("Stand: ", "As of: ") + new Date(data.as_of).toLocaleString()
          : copy("Keine Räume gespeichert.", "No rooms saved.");
      } catch {
        if (snapshot === controller) {
          rooms.replaceChildren();
          message.textContent = copy("Gespeicherte Werte nicht lesbar.", "Cannot read saved reports.");
        }
      } finally {
        if (snapshot === controller) {
          snapshot = undefined;
          load.disabled = false;
        }
      }
    });
  }

  function xmlPicker(section, label, fileId, outputId, report) {
    const source = file(section, label + copy(" · nur im Browser, max. 64 KiB", " · browser only, max. 64 KiB"),
      ".xml,text/xml,application/xml", fileId);
    const reported = node(section, "p", "", outputId);
    reported.setAttribute("role", "status");
    source.addEventListener("change", async () => {
      reported.textContent = "";
      const input = source.files[0];
      if (!input) return;
      try {
        if (input.size > maxXML) throw Error();
        const text = await input.text();
        if (input === source.files[0]) reported.textContent = copy("Datei · ", "File · ") + report(localRoot(text), copy);
      } catch {
        if (input === source.files[0]) reported.textContent = copy("Kein eindeutiger Wert. XML und Dateigröße prüfen.",
          "No unambiguous value. Check XML and file size.");
      }
    });
  }

  function qualityPanel() {
    const section = panel(copy("Streamingqualität prüfen", "Inspect streaming quality"),
      copy("Eine XML-Datei zeigt nur Angaben des Anbieters oder Radios. Ein Qualitätscode ist keine gemessene Bitrate und kein Abo-Nachweis.",
        "An XML file only describes provider or radio settings. A quality code is not a measured bitrate or proof of a subscription."));
    xmlPicker(section, copy("Einstellungen oder DIDL-Lite", "Settings or DIDL-Lite"),
      "provider-quality-xml", "provider-quality-reported", qualityReport);
    const sample = file(section, copy("Eigene MP3-Probe · max. 1 MiB", "Your MP3 sample · max. 1 MiB"),
      ".mp3,audio/mpeg", "provider-quality-file");
    node(section, "p", copy("Nur die gewählte Datei wird auf dem lokalen BASSWIESN-Server im Arbeitsspeicher gemessen. Keine Live-Messung am Radio.",
      "Only the selected file is measured in memory on your local BASSWIESN server. This is not a live radio measurement."));
    const send = button(section, copy("Datei an BASSWIESN senden und messen", "Send file to BASSWIESN and measure"),
      "provider-quality-measure");
    const result = node(section, "p", "", "provider-quality-result");
    result.setAttribute("role", "status");
    send.disabled = true;
    sample.addEventListener("change", () => {
      measuring?.abort();
      measuring = undefined;
      const input = sample.files[0];
      send.disabled = !input?.size || input.size > maxAudio;
      result.textContent = input && send.disabled ? copy("Leere oder zu große Datei.", "Empty or oversized file.") : "";
    });
    send.addEventListener("click", async () => {
      const input = sample.files[0];
      if (measuring || !input?.size || input.size > maxAudio) return;
      const controller = new AbortController();
      measuring = controller;
      send.disabled = true;
      result.textContent = copy("Messe …", "Measuring …");
      try {
        const data = await getJson("/api/lab/provider-observation/sample", {
          method: "POST", signal: controller.signal,
          headers: { "Content-Type": "audio/mpeg", "X-BASSWIESN-Sample": "confirm" },
          body: input,
        });
        if (measuring !== controller) return;
        if (data?.origin !== "USER_FILE_ONLY") throw Error();
        result.textContent = copy("In der Datei gemessen: ", "Measured in file: ") + data.mean_kbps + " kbit/s · "
          + data.sample_rate_hz + " Hz · " + data.channels + " " + copy("Kanäle", "channels") + " · "
          + data.duration_ms + " ms · " + data.frames + " Frames";
      } catch (error) {
        if (measuring !== controller) return;
        result.textContent = error?.status === 422
          ? copy("Mindestens 10 vollständige MPEG-1-Layer-III-Frames ohne Tags erforderlich.",
            "Requires at least 10 complete MPEG-1 Layer III frames without tags.")
          : copy("Messung nicht möglich. LAB-Modus und Verbindung prüfen.", "Measurement failed. Check LAB mode and connection.");
      } finally {
        if (measuring === controller) {
          measuring = undefined;
          send.disabled = false;
        }
      }
    });
  }

  function reset() {
    snapshot?.abort();
    measuring?.abort();
    snapshot = measuring = undefined;
    root.replaceChildren();
    spotifyPanel();
    qualityPanel();
    mountAudioProfiles({ node, panel, copy, xmlPicker });
  }

  new MutationObserver(reset).observe(document.documentElement, { attributeFilter: ["lang"] });
  document.getElementById("ui-mode-switch")?.addEventListener("change", reset);
  window.addEventListener("pagehide", reset);
  reset();
}

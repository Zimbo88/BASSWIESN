// Compare only the loaded catalogue. Addresses never leave this projection.
import { audioFormat, directAddress, sensitive, unsupported } from "./station-preview-policy.js";

const LIMIT = 1000;

function describe(row, position) {
  if (!["LOCAL_INTERNET_RADIO", "RADIO_BROWSER"].includes(row?.provider)
      || row.internal || row.lab_only || row.purpose || row.is_direct_audio !== true
      || row.is_hls || row.media?.is_hls || row.media?.status === "blocked") return null;
  const addresses = new Set();
  const codecs = new Set();
  const rates = new Set();
  const addRate = n => { if (Number.isInteger(n) && n >= 24 && n <= 512) rates.add(n); };
  addRate(row.stream_bitrate);
  if (!row.stream_url) return null;
  for (const data of [row, row.media ?? {}]) {
    for (const hint of [data.stream_codec, data.stream_format, data.stream_mime]) {
      if (!hint || hint === "unknown") continue;
      const codec = audioFormat(hint);
      if (!codec) return null;
      codecs.add(codec);
    }
    for (const value of [data.stream_url, data.stream_url_original, data.stream_url_resolved]) {
      if (!value) continue;
      const url = directAddress(value);
      if (!url) return null;
      addresses.add(url.href);
      const ext = /\.(aacp?|mp3)$/i.exec(url.pathname);
      if (ext) codecs.add(audioFormat(ext[1]));
      // media.stream_bitrate may just be a number in the hostname or mount.
      const rate = /(?:^|[./_-])(\d{2,3})k(?:bps|bit)?(?:[./_-]|$)/i.exec(url.pathname);
      if (rate) addRate(Number(rate[1]));
    }
  }
  if (codecs.size !== 1) return null;
  const [format] = codecs;
  if (typeof row.name !== "string" || row.name.length > 100 || sensitive.test(row.name)
      || unsupported.test(row.name) || /\p{C}|\.\p{L}|(?:\d+\.){3}\d+/u.test(row.name)) return null;
  // Strip only explicit trailing codec/rate tags, never bare numbers or regions.
  let name = row.name.normalize("NFC").trim().replace(/\s+/g, " ");
  for (let i = 0; i < 2; i++) {
    const tag = / (?:[-–—] )?[(\[]?(mp3|aac[p+]?|\d{2,3} ?k(?:bit\/s|bps))[)\]]?$/i.exec(name);
    if (!tag) break;
    if (/^\d/.test(tag[1])) addRate(parseInt(tag[1], 10));
    else if (audioFormat(tag[1]) !== format) return null;
    name = name.slice(0, tag.index);
  }
  if (!/\p{L}/u.test(name) || !/^[\p{L}\p{M}\p{N} &.,'’()+_!–—-]+$/u.test(name)) return null;
  const kbps = rates.size === 1 ? [...rates][0] : null;
  return { addresses, item: { position, name, format, kbps } };
}

export function stationAlternatives(catalogue) {
  const seen = new Map();
  const items = [];
  if (!Array.isArray(catalogue)) return { items, truncated: false };
  catalogue.slice(0, LIMIT).forEach((row, index) => {
    const entry = describe(row, index + 1);
    if (!entry) return;
    const { addresses, item } = entry;
    const key = item.name.toLowerCase();
    const group = seen.get(key) ?? new Set();
    const duplicate = [...addresses].some(url => group.has(url));
    for (const url of addresses) group.add(url);
    seen.set(key, group);
    if (!duplicate) items.push(item);
  });
  return { items, truncated: catalogue.length > LIMIT };
}

export function otherStreams(items, position) {
  const selected = items.find(item => item.position === position);
  return selected ? items.filter(item => item !== selected
    && item.name.toLowerCase() === selected.name.toLowerCase()) : [];
}

function bindAlternatives(panel) {
  panel.dataset.authoredCopy = "true";
  const summary = document.createElement("summary");
  const help = document.createElement("p");
  const label = document.createElement("label");
  const select = document.createElement("select");
  select.id = label.htmlFor = "alternative-station";
  select.style.width = "100%";
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  const results = document.createElement("ul");
  results.id = "alternative-results";
  results.style.overflowWrap = "anywhere";
  panel.append(summary, help, label, select, status, results);
  const copy = (de, en) => document.documentElement.lang === "de" ? de : en;
  const active = () => document.body.classList.contains("lab-mode");
  const display = item => item.position + ". " + item.name + " · " + item.format
    + (item.kbps ? " · " + item.kbps + " kbit/s" : "");
  let items = [];
  let catalogue;
  function refresh() {
    items = [];
    catalogue = undefined;
    select.replaceChildren();
    results.replaceChildren();
    status.textContent = "";
    if (!active() || !panel.open) return;
    catalogue = window.filteredStations?.("");
    const view = stationAlternatives(catalogue);
    items = view.items;
    select.add(new Option(copy("Sender wählen …", "Select a station …"), ""));
    for (const item of items) select.add(new Option(display(item), String(item.position)));
    select.disabled = !items.length;
    if (!items.length) status.textContent = copy(
      "Keine geeigneten Einträge. Prüfe direkte MP3- oder AAC-Streams im Katalog.",
      "No eligible entries. Check the catalogue for direct MP3 or AAC streams.");
    label.textContent = copy("Katalogposition · Sender", "Catalogue position · station")
      + (view.truncated ? copy(" (erste 1000)", " (first 1000)") : "");
  }

  select.addEventListener("change", () => {
    if (!active() || !panel.open || window.filteredStations?.("") !== catalogue) return refresh();
    results.replaceChildren();
    status.textContent = "";
    if (!select.value) return;
    const matches = otherStreams(items, Number(select.value));
    status.textContent = matches.length
      ? copy("Mögliche Varianten: ", "Possible variants: ") + matches.length
        + (matches.length > 10 ? copy(" (erste 10)", " (first 10)") : "")
      : copy("Kein weiterer Treffer. Prüfe im Katalog eine andere direkte MP3- oder AAC-Variante.",
        "No other match. Check the catalogue for another direct MP3 or AAC variant.");
    for (const match of matches.slice(0, 10)) {
      const row = document.createElement("li");
      row.textContent = display(match);
      results.append(row);
    }
  });

  function sync() {
    panel.hidden = !active();
    if (panel.hidden) panel.open = false;
    summary.textContent = copy("Gleichnamige Streams vergleichen", "Compare streams by station name");
    help.textContent = copy(
      "Nur Hinweise aus dem geladenen Katalog. Name und Bitrate belegen weder dasselbe Programm noch Erreichbarkeit. Kein Abruf, Speichern oder Umschalten.",
      "Hints from the loaded catalogue only. Names and bitrates do not confirm the same programme or availability. Nothing is fetched, saved or switched.");
    refresh();
  }
  panel.addEventListener("toggle", refresh);
  new MutationObserver(() => {
    if (panel.hidden === active()) sync();
  }).observe(document.body, { attributeFilter: ["class"] });
  new MutationObserver(sync).observe(document.documentElement, { attributeFilter: ["lang"] });
  const table = document.getElementById("stations-table");
  if (table) new MutationObserver(() => {
    if (active() && panel.open && window.filteredStations?.("") !== catalogue) refresh();
  }).observe(table, { childList: true });
  sync();
}

// A one-shot choice in the station form, separate from the read-only comparison.
function bindReserve(primary) {
  const label = document.createElement("label");
  label.dataset.authoredCopy = "true";
  label.className = "lab-only";
  label.hidden = true;
  const title = document.createElement("span");
  const select = document.createElement("select");
  select.id = "station-reserve";
  select.name = "reserve";
  const note = document.createElement("small");
  label.append(title, select, note);
  const consent = document.createElement("label");
  consent.dataset.authoredCopy = "true";
  consent.className = "lab-only";
  const offer = document.createElement("input");
  offer.type = "checkbox";
  offer.id = "station-offer-both";
  const explanation = document.createElement("span");
  consent.append(offer, explanation);
  const tuning = document.createElement("details");
  tuning.className = "lab-only";
  tuning.dataset.authoredCopy = "true";
  const timing = document.createElement("select"), metadata = document.createElement("select");
  timing.id = "station-timing";
  metadata.id = "station-metadata";
  function tuneControls(de, enabled) {
    tuning.hidden = !enabled;
    tuning.open = false;
    const summary = document.createElement("summary");
    summary.textContent = de ? "Stream für diesen Start · LAB" : "Tune this start · LAB";
    function field(select, name, options) {
      const field = document.createElement("label");
      field.textContent = name;
      select.replaceChildren(...options.map(([value, name]) => new Option(name, value)));
      select.disabled = !enabled;
      field.append(select);
      return field;
    }
    const help = document.createElement("small");
    help.textContent = de
      ? "Wartegrenzen, nicht die Startzeit. Nur direkter MP3/AAC-Stream ohne Ersatzstream. Wirkung am Radio noch ungeprüft."
      : "Timeouts, not start times. Direct MP3/AAC only, without a backup stream. Effect on the radio not verified.";
    tuning.replaceChildren(summary,
      field(timing, de ? "Verbindung / Puffer" : "Connection / buffering", [
        ["default", de ? "Standard · 20 / 30 s" : "Default · 20 / 30 s"], ["short", "10 / 15 s"], ["patient", "20 / 35 s"]]),
      field(metadata, de ? "Stream-Metadaten" : "Stream metadata", [
        ["default", de ? "Standard" : "Default"], ["IGNORE", de ? "Ignorieren" : "Ignore"],
        ["REPLACE", de ? "Ersetzen" : "Replace"]]), help);
  }
  primary.parentElement.after(label, consent, tuning);
  function showMode() {
    const de = document.documentElement.lang === "de";
    note.textContent = offer.checked
      ? (de ? "Beide Streams müssen erreichbar sein." : "Both streams must be reachable.")
      : (de ? "Nur für diesen Start bei HTTP 404/410. Keine Presetänderung." : "This start only, on HTTP 404/410. Presets stay unchanged.");
  }
  offer.addEventListener("change", showMode);
  function resetConsent() {
    offer.checked = false;
    timing.value = metadata.value = "default";
    timing.disabled = metadata.disabled = Boolean(select.value) || tuning.hidden;
    showMode();
    consent.hidden = offer.disabled = !select.value || select.disabled;
    const de = document.documentElement.lang === "de";
    explanation.textContent = de
      ? "Gleiches Programm bestätigt: Statt 404/410-Umschaltung beide Streams prüfen und dem Radio einmal anbieten. Auswahl durch das Radio, Wechsel nicht garantiert."
      : "I confirm the same programme: instead of switching on 404/410, check and offer both streams once. The radio chooses; switching is not guaranteed.";
  }
  select.addEventListener("change", resetConsent);
  const room = document.getElementById("station-play-device");
  const labActive = () => document.body.classList.contains("lab-mode");
  let binding;
  let language;
  let catalogue;
  function syncChoice() {
    const lab = labActive();
    const all = lab ? window.filteredStations?.("") : null;
    const position = all ? all.findIndex(row => String(row.id) === primary.value) + 1 : 0;
    const revision = all?.[position - 1]?.catalog_revision;
    const next = JSON.stringify([lab, room?.value, primary.value, revision]);
    // Opening More, displaying a modal or re-rendering the same room list
    // is not a new playback target. Never reset a pending option for these.
    const same = binding === next;
    if (same && language === document.documentElement.lang && catalogue === all) return;
    const previous = {
      id: select.value, revision: select.selectedOptions[0]?.dataset.reserve, consent: offer.checked,
      timing: timing.value, metadata: metadata.value, open: tuning.open,
    };
    binding = next;
    language = document.documentElement.lang;
    catalogue = all;
    const de = document.documentElement.lang === "de";
    select.replaceChildren(new Option(de ? "Aus" : "Off", ""));
    tuneControls(de, lab && !!primary.value);
    label.hidden = select.disabled = !lab;
    resetConsent();
    if (!lab) return;
    const matches = otherStreams(stationAlternatives(all).items, position);
    title.textContent = de ? "Ersatzstream · LAB" : "Backup stream · LAB";
    for (const item of matches) {
      const row = all[item.position - 1];
      if (!row.catalog_revision || !all[position - 1]?.catalog_revision) continue;
      const option = new Option(`#${item.position} · ${item.name} · ${item.format}`, String(row.id));
      option.dataset.primary = all[position - 1].catalog_revision;
      option.dataset.reserve = row.catalog_revision;
      select.add(option);
      if (same && option.value === previous.id && row.catalog_revision === previous.revision) {
        option.selected = true;
      }
    }
    select.disabled = select.length < 2;
    if (same && !tuning.hidden) {
      tuning.open = previous.open;
      if (select.value) {
        resetConsent();
        offer.checked = previous.consent;
        showMode();
      } else if (!previous.id) {
        timing.value = previous.timing;
        metadata.value = previous.metadata;
      }
    }
    if (select.disabled) note.textContent = de
      ? "Zweite direkte Variante mit gleichem Sendernamen speichern."
      : "Save another direct stream with the same station name.";
  }
  const options = new MutationObserver(syncChoice);
  for (const input of [primary, room]) {
    input?.addEventListener("change", syncChoice);
    if (input) options.observe(input, { childList: true });
  }
  new MutationObserver(syncChoice).observe(document.body, { attributeFilter: ["class"] });
  new MutationObserver(syncChoice).observe(document.documentElement, { attributeFilter: ["lang"] });
  syncChoice();
}

if (typeof document !== "undefined") {
  const panel = document.getElementById("station-alternatives");
  if (panel) bindAlternatives(panel);
  const primary = document.getElementById("station-play-select");
  if (primary) bindReserve(primary);
}

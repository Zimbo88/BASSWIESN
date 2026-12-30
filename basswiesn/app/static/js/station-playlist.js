// Deliberately narrow direct-stream subset. The normal station form and
// server still validate the selected URL on a separate, explicit submission.
const MAX_BYTES = 64 * 1024;
const MAX_ENTRIES = 100;
// This submit button is shared with Easy and Standard, outside the LAB preview.
export const saveStation = Object.freeze({
  en: "Save station", de: "Sender speichern", fr: "Enregistrer la station",
  es: "Guardar emisora", it: "Salva stazione", pt: "Guardar estação", nl: "Zender opslaan",
  da: "Gem station", sv: "Spara station", no: "Lagre stasjon", fi: "Tallenna asema",
  pl: "Zapisz stację", cs: "Uložit stanici", sk: "Uložiť stanicu", hu: "Állomás mentése",
  ro: "Salvează postul", bg: "Запази станцията", hr: "Spremi postaju", sl: "Shrani postajo",
  el: "Αποθήκευση σταθμού", tr: "İstasyonu kaydet", ru: "Сохранить станцию",
  uk: "Зберегти станцію", ja: "放送局を保存", zh: "保存电台", "zh-Hant": "儲存電台",
  ko: "방송국 저장", th: "บันทึกสถานี",
});
const secret = /(?:password|passwd|secret|token|bearer|api[-_ ]?key|signature|authorization|[a-z0-9_-]{32,})/i;
const invalid = () => { throw new Error("Unsupported station list"); };

function station(raw, title = "") {
  if (!/^https?:\/\/[a-z0-9.-]+(?::\d{1,5})?(?:\/[a-z0-9_./~-]*)?$/i.test(raw)
      || secret.test(raw) || /\.(?:m3u8?|pls|mpd|m4s|ts|m2ts|cmfa|cmfv|html?|js|xml)(?:\/|$)/i.test(raw)
      || /\/(?:hls|seg(?:ments?)?|chunks?|parts?)(?:[._-]?\d+)?(?:[./]|$)/i.test(raw)) invalid();
  let url;
  try { url = new URL(raw); } catch { invalid(); }
  if (!/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$/.test(url.hostname)
      || /\.(?:internal|localhost|local|lan|home|arpa)$/.test(url.hostname)
      || url.port === "0") invalid();
  if (title.length > 100 || secret.test(title)
      || !/^[\p{L}\p{M}\p{N} &.,'’()+_/!–—-]*$/u.test(title)) invalid();
  return { name: title || url.hostname, host: url.host, stream: raw };
}

function parsePls(lines) {
  if (lines.shift()?.toLowerCase() !== "[playlist]") invalid();
  const records = new Map();
  let count;
  for (const line of lines) {
    if (/^[;#]/.test(line) || /^version=2$/i.test(line)) continue;
    if (/^numberofentries=\d+$/i.test(line) && count === undefined) {
      count = Number(line.split("=")[1]);
      continue;
    }
    const match = /^(file|title|length)([1-9]\d{0,2})\s*=\s*(.+)$/i.exec(line);
    if (!match) invalid();
    const key = match[1].toLowerCase();
    const index = Number(match[2]);
    const record = records.get(index) || {};
    if (index > MAX_ENTRIES || record[key] !== undefined) invalid();
    if (key === "length" && !/^(?:-1|0)$/.test(match[3])) invalid();
    record[key] = match[3];
    records.set(index, record);
  }
  if (count !== undefined && count !== records.size) invalid();
  return [...records.keys()].sort((a, b) => a - b).map(index => {
    const { file, title } = records.get(index);
    return station(file, title);
  });
}

function parseM3u(lines) {
  const entries = [];
  let title;
  for (const line of lines) {
    if (/^#EXTINF:/i.test(line)) {
      // Station lists have indefinite duration. Never turn timed media
      // segments from a partial HLS playlist into individual stations.
      if (title !== undefined || !/^#EXTINF:\s*(?:-1|0)(?:\s+[^,]*)?,/i.test(line)) invalid();
      title = line.slice(line.indexOf(",") + 1).trim();
    } else if (!line.startsWith("#")) {
      if (entries.length >= MAX_ENTRIES) invalid();
      entries.push(station(line, title));
      title = undefined;
    }
  }
  if (title !== undefined) invalid();
  return entries;
}

export async function readStationList(file) {
  if (!file?.size || file.size > MAX_BYTES || !/\.(m3u|pls)$/i.test(file.name)) invalid();
  const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
  if (/#EXT-X-|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]/i.test(text)) invalid();
  const lines = text.split(/\r\n?|\n/);
  if (lines.length > 1000 || lines.some(line => line.length > 2048)) invalid();
  const content = lines.map(line => line.trim()).filter(Boolean);
  const entries = /\.pls$/i.test(file.name) ? parsePls(content) : parseM3u(content);
  if (!entries.length) invalid();
  return entries;
}

// Compare the local catalogue, never the transient redirect destination. Preserve
// scheme, path case, non-default ports and query strings: they can change audio.
export function compareStationList(entries, catalog = []) {
  const key = name => name.trim().replace(/\s+/gu, " ").normalize("NFC").toLowerCase();
  const addresses = new Map(), names = new Set(), first = new Map();
  for (const saved of catalog) {
    if (saved.internal || saved.lab_only || typeof saved.name !== "string") continue;
    const raw = saved.stream_url_original || saved.stream_url;
    if (typeof raw !== "string" || raw.length > 2048) continue;
    let url;
    try { url = new URL(raw); } catch { continue; }
    if (!["https:", "http:"].includes(url.protocol)) continue;
    const name = key(saved.name);
    names.add(name);
    if (!addresses.has(url.href)) addresses.set(url.href, new Set());
    addresses.get(url.href).add(name);
  }
  return entries.map(({name, stream}, index) => {
    const url = new URL(stream);
    const matches = addresses.get(url.href);
    const sameAs = first.get(url.href) || null;
    if (!sameAs) first.set(url.href, index + 1);
    return {
      saved: matches?.has(key(name)) ? "same" : matches ? "address" : names.has(key(name)) ? "name" : null,
      sameAs, format: /\.(mp3|aacp?|ogg|oga|flac|opus|m4a|wma)$/i.exec(url.pathname)?.[1].toUpperCase() || "",
    };
  });
}

function bindStationList(panel) {
  const part = id => document.getElementById("playlist-" + id);
  const input = part("file"), list = part("list");
  const apply = document.getElementById("playlist-apply");
  const form = document.getElementById("station-form");
  const submit = form.querySelector('button[type="submit"]');
  const blocked = (panel.dataset.blocked || "").split(",").filter(Boolean);
  const active = () => document.body.classList.contains("lab-mode");
  const copy = (de, en) => document.documentElement.lang === "de" ? de : en;
  let generation = 0, entries = [];

  function clear() {
    generation++;
    input.value = "";
    entries = [];
    list.replaceChildren();
    list.disabled = apply.disabled = true;
    part("status").textContent = "";
  }

  function showEntries() {
    const selected = list.selectedIndex;
    const comparisons = compareStationList(entries, window.filteredStations?.("") || []);
    const hints = {
      same: copy("bereits gespeichert", "already saved"),
      address: copy("Adresse bereits gespeichert", "address already saved"),
      name: copy("gleicher Name, andere Adresse", "same name, different address"),
    };
    entries.forEach(({ name, host }, index) => {
      const { saved, sameAs, format } = comparisons[index];
      const refused = blocked.some(suffix => entries[index].stream.toLowerCase().endsWith(suffix));
      comparisons[index].blocked = refused;
      const other = sameAs ? copy("Adresse wie Nr. ", "same address as #") + sameAs : "";
      const parts = [(index + 1) + ". " + name, host, format, hints[saved], other,
        refused ? copy("nicht speicherbar", "cannot be saved") : ""];
      const description = parts.filter(Boolean).join(" · ");
      if (!list.options[index]) list.add(new Option(description, String(index)));
      else if (list.options[index].text !== description) list.options[index].text = description;
    });
    list.selectedIndex = selected;
    list.disabled = !entries.length;
    return comparisons;
  }

  function checkSelection() {
    const match = showEntries()[list.selectedIndex];
    apply.disabled = !active() || !match || match.blocked || ["same","address"].includes(match.saved);
    part("status").textContent = match?.blocked
      ? copy("Dieses Format ist für Radiosender gesperrt.", "This format is disabled for radio stations.")
      : match?.saved === "same" ? copy("Name und Adresse sind schon gespeichert.", "Name and address already saved.")
      : match?.saved === "address" ? copy("Diese Adresse ist unter einem anderen Namen gespeichert.", "Address saved under another name.") : "";
  }

  function sync() {
    const lang = document.documentElement.lang;
    submit.textContent = Object.hasOwn(saveStation, lang) ? saveStation[lang] : saveStation.en;
    panel.hidden = !active();
    if (panel.hidden) {
      panel.open = false;
      clear();
      return;
    }
    part("help").textContent = copy(
      "Nur lokal, ohne Upload oder Abruf. UTF-8, max. 64 KiB und 100 Sender. Direkte HTTP(S)-Adressen ohne Zugangsdaten, URL-Parameter oder HLS. Erst das Absenden des Formulars prüft und speichert den Sender.",
      "Local only. No upload or fetch. UTF-8, up to 64 KiB and 100 stations. Direct HTTP(S) addresses without credentials, query strings or HLS. Submit the form separately to check and save the station.");
    part("file-label").textContent = copy("Lokale Senderliste", "Local station list");
    part("list-label").textContent = copy("Vorschau · einen Sender auswählen", "Preview · select one station");
    apply.textContent = copy("Ins leere Formular übernehmen", "Fill empty form");
    if (entries.length) checkSelection();
  }

  input.addEventListener("change", async () => {
    const file = input.files[0];
    clear();
    if (!active() || !file) return;
    const current = generation;
    try {
      const result = await readStationList(file);
      if (current !== generation || !active()) return;
      entries = result;
      showEntries();
    } catch {
      if (current !== generation || !active()) return;
      part("status").textContent = copy("Liste nicht unterstützt oder ungültig.", "Unsupported or invalid list.");
    }
  });

  list.addEventListener("change", checkSelection);
  apply.addEventListener("click", () => {
    const entry = entries[list.selectedIndex];
    if (!active() || apply.disabled || !entry) return;
    checkSelection();
    if (apply.disabled) return;
    if ([...form.querySelectorAll("input")].some(field => field.value || field.disabled || field.readOnly)) {
      part("status").textContent = copy("Bitte zuerst das Formular leeren.", "Clear the form first.");
      return;
    }
    form.elements.namedItem("name").value = entry.name;
    form.elements.namedItem("stream_url").value = entry.stream;
    clear();
    part("status").textContent = copy("Formular ausgefüllt. Noch nicht gespeichert.", "Form filled. Not saved yet.");
  });
  const observer = new MutationObserver(sync);
  observer.observe(document.body, { attributeFilter: ["class"] });
  observer.observe(document.documentElement, { attributeFilter: ["lang"] });
  sync();
}

if (typeof document !== "undefined") {
  const panel = document.getElementById("station-playlist");
  if (panel) bindStationList(panel);
}

import { airplayReadbackCopy, problemCopy } from "./radio-problems-copy.mjs";

const view = document.getElementById("view-radio-problems");
const tab = document.querySelector('.nav-button[data-view="radio-problems"]');
const room = document.getElementById("problem-room");
const refresh = document.getElementById("problem-refresh");
const status = document.getElementById("problem-status");
const feed = document.getElementById("problem-feed");
let copy, request;
let observations = [];

function element(tag, label) {
  const node = document.createElement(tag);
  if (label) node.textContent = label;
  return node;
}

function airplayObservation(item) {
  if (item.issue !== "source" || item.code !== "AIRPLAY_SOURCE_MISMATCH") return null;
  const {phase, source} = item.airplay_readback ?? {};
  if (!["NORMALIZATION", "CORRECTION", "SELECTION_POLL"].includes(phase)
      || !["STANDBY", "INVALID_SOURCE", "OTHER_SOURCE", "INCOMPLETE_ITEM", "ITEM_CONFLICT"].includes(source)) return null;
  return {phase, source};
}

function card(item, formatter, label) {
  const row = element("li");
  const header = element("header");
  const severity = element("span", copy[item.severity]);
  severity.className = item.severity === "error" ? "bad" : "warn";
  const time = element("time", formatter.format(item.when));
  time.dateTime = item.when.toISOString();
  header.append(element("strong", label), severity, time);

  // The server classifies the observation. Never render raw diagnostics or
  // treat an unfamiliar category as a confirmed fault of a particular type.
  const [title, next] = Object.hasOwn(copy.issues, item.issue)
    ? copy.issues[item.issue] : [copy.unknown, copy.issues.generic[1]];
  row.append(header, element("h3", title));
  if (["source", "readback", "generic"].includes(item.issue)) row.append(element("p", copy.unknown));
  const guidance = item.issue === "source" && item.code !== "AIRPLAY_SOURCE_MISMATCH"
    ? copy.issues.playback[1] : next;
  row.append(element("p", guidance));
  if (typeof item.code === "string" && /^[A-Z][A-Z0-9_]{0,79}$/.test(item.code)) {
    const details = element("details");
    details.append(element("summary", copy.details), element("code", item.code));
    if (item.readback) {
      const labels = airplayReadbackCopy(document.documentElement.lang);
      details.append(element("p", labels[item.readback.phase] + " · " + labels[item.readback.source]));
    }
    row.append(details);
  }
  return row;
}

function showSelection() {
  if (!observations || request) return;
  const formatter = new Intl.DateTimeFormat(document.documentElement.lang, {
    dateStyle: "medium", timeStyle: "medium",
  });
  const shown = observations.filter(item => !room.value || item.device_id === room.value);
  const labels = new Map(Array.from(room.options, option => [option.value, option.text]));
  feed.replaceChildren(...shown.map(item => card(item, formatter, labels.get(item.device_id))));
  status.textContent = shown.length ? "" : copy.empty;
}

function render() {
  feed.setAttribute("aria-busy", String(Boolean(request)));
  refresh.disabled = Boolean(request);
  const names = new Map();
  for (const item of observations || []) {
    if (!names.has(item.device_id)) names.set(item.device_id, item.device_name.trim() || item.device_id);
  }
  const previous = room.value;
  // Expired reports or a failed refresh must not silently broaden the
  // filter to every room. Leaving the view still resets the selection.
  if (previous && view.classList.contains("is-active") && !names.has(previous)) {
    names.set(previous, room.selectedOptions[0].dataset.name);
  }
  const key = name => name.normalize().toLowerCase();
  const counts = new Map();
  for (const name of names.values()) counts.set(key(name), (counts.get(key(name)) ?? 0) + 1);
  room.replaceChildren(new Option(copy.all, ""), ...Array.from(names, ([id, name]) => {
    const option = new Option(counts.get(key(name)) > 1 ? `${name} · ${id}` : name, id);
    option.dataset.name = name;
    return option;
  }));
  if (names.has(previous)) room.value = previous;
  room.disabled = !observations || !names.size || Boolean(request);
  if (request || !observations) {
    feed.replaceChildren();
    status.textContent = request ? copy.loading : copy.failed;
  } else showSelection();
}

function localize() {
  copy = problemCopy(document.documentElement.lang);
  tab.textContent = document.getElementById("problem-title").textContent = copy.title;
  document.getElementById("problem-intro").textContent = copy.intro;
  refresh.textContent = copy.refresh;
  room.setAttribute("aria-label", copy.all);
  render();
}

async function load() {
  if (request || !view.classList.contains("is-active")) return;
  const controller = new AbortController();
  request = controller;
  render();
  try {
    const payload = await window.BasswiesnApi.getJson("/api/radio-problems", {
      signal: controller.signal, cache: "no-store",
    });
    if (request !== controller) return;
    if (!Array.isArray(payload?.items)) throw new Error();
    observations = payload.items.map(item => {
      const when = new Date(item.occurred_at);
      if (typeof item.occurred_at !== "string" || !Number.isFinite(when.getTime())
        || typeof item.device_id !== "string" || !item.device_id || typeof item.device_name !== "string"
        || !["error", "warning"].includes(item.severity)) throw new Error();
      return {device_id: item.device_id, device_name: item.device_name, severity: item.severity,
        issue: item.issue, code: item.code, when, readback: airplayObservation(item)};
    }).sort((a, b) => b.when - a.when);
  } catch {
    if (request === controller) observations = null;
  } finally {
    if (request === controller) {
      request = null;
      render();
    }
  }
}

function syncView() {
  if (view.classList.contains("is-active")) return void load();
  request?.abort();
  request = null;
  observations = [];
  render();
}

room.addEventListener("change", showSelection);
refresh.addEventListener("click", load);
new MutationObserver(localize).observe(document.documentElement, {attributeFilter: ["lang"]});
new MutationObserver(syncView).observe(view, {attributeFilter: ["class"]});
localize();
syncView();

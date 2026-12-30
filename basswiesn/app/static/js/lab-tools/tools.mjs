// The LAB landing page and help must stay passive, including on language changes.
import {navigation, sections} from "./navigation.mjs";
import {loadTranslator, translator} from "./dictionary.mjs";
const host = document.querySelector("#lab-tools");
const drawer = document.querySelector("#lab-tools-panel");
const api = window.BasswiesnApi;
let id = "", language = "", tab = "player", rooms = [], owner;
let t = translator(window.BasswiesnI18n, "en");
const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;", "'":"&#39;"}[c]));
const inLab = () => document.body.classList.contains("lab-mode") &&
  document.querySelector("#view-lab")?.classList.contains("is-active");
const visible = () => drawer.open && inLab();
function fresh() {
  owner?.abort();
  owner = new AbortController();
  return owner.signal;
}

async function panel(presetScene) {
  const signal = fresh();
  const root = document.createElement("section");
  root.className = "tools-pane";
  host.querySelector(".tools-body").replaceChildren(root);
  root.textContent = t("Wird geladen …","Loading…");
  try {
    if (!sections.includes(tab)) throw new Error("LAB_SECTION_UNKNOWN");
    const mod = await import(`./${tab}.mjs`);
    if (!signal.aborted && visible()) {
      root.replaceChildren();
      const openScene = selection => {
        if (signal.aborted || !visible()) return;
        tab="scenes";
        host.querySelector("#lab-tools-section").value=tab;
        void panel(selection);
      };
      await mod.render({root, id, rooms, t, esc, signal, api, openScene, presetScene});
    }
  } catch {
    if (!signal.aborted) root.textContent = t("Ansicht nicht verfügbar. Bitte neu laden.","View unavailable. Please reload.");
  }
}

async function start() {
  const signal = fresh();
  const nav = navigation(language);
  host.innerHTML = `<div class="tools-bar tools-row">
    <label>${esc(nav.device)}<select id="lab-tools-room" disabled></select></label>
    <label>${esc(nav.section)}<select id="lab-tools-section">
    ${sections.map(key=>`<option value="${key}">${esc(nav[key])}</option>`).join("")}</select></label>
    <button class="command" type="button" data-refresh>${esc(nav.refresh)}</button></div>
    <div class="tools-body" role="region" aria-label="LAB"></div>`;
  host.querySelector("[data-refresh]").onclick = start;
  const room = host.querySelector("#lab-tools-room");
  const section = host.querySelector("#lab-tools-section");
  section.value = tab;
  section.disabled = true;
  const copy = await loadTranslator(window.BasswiesnI18n, language);
  if (signal.aborted || !visible()) return;
  t = copy;
  try {
    const list = await api.getJson("/api/lab/workbench/devices",{signal});
    if (signal.aborted || !visible()) return;
    rooms = list.devices.filter(d=>d.id).map(d=>({device_id:d.id, name:d.name||d.model||d.id, model:d.model}));
    const ids = new Set(rooms.map(r=>r.device_id));
    if (ids.size !== rooms.length) throw new Error("LAB_ROOM_AMBIGUOUS");
    const missing = id && !ids.has(id);
    if (!id) id = rooms[0]?.device_id ?? "";
    if (missing && rooms.length) {
      const choose = new Option(t("Radio auswählen","Select a radio"),"");
      choose.disabled = true;
      room.add(choose);
    }
    const names = new Map();
    for (const r of rooms) names.set(r.name,(names.get(r.name) ?? 0)+1);
    for (const r of rooms) {
      const label = names.get(r.name) > 1 ? `${r.name} · ${r.device_id}` : r.name;
      room.add(new Option(label, r.device_id));
    }
    if (!rooms.length) room.add(new Option(nav.empty,""));
    room.disabled = !rooms.length;
    room.value = missing ? "" : id;
    room.onchange = () => {
      if (!ids.has(room.value)) return;
      id = room.value;
      section.disabled = false;
      void panel();
    };
    section.onchange = () => {tab = section.value; void panel();};
    if (missing) {
      // An absent target must not fall through to a different radio or to
      // the diary's implicit "all rooms" scope on catalogue refresh.
      const notice = document.createElement("p");
      notice.setAttribute("role","alert");
      notice.textContent = t("Das ausgewählte Radio fehlt. Bitte die Liste prüfen und ein Radio wählen.",
        "The selected radio is no longer listed. Check the list and choose a radio.");
      host.querySelector(".tools-body").replaceChildren(notice);
      return;
    }
    section.disabled = false;
    await panel();
  } catch {
    if (!signal.aborted) host.querySelector(".tools-body").textContent =
      t("Geräteliste nicht verfügbar.","Device list unavailable.");
  }
}
function sync(records = []) {
  const active = inLab();
  drawer.hidden = !active;
  if (!active) drawer.open = false;
  const next = active ? document.documentElement.lang || "en" : "";
  const show = visible();
  // A details toggle can be coalesced. Even a close and reopen in the
  // same task must cancel the previous monitor and discard pending previews.
  const reopened = show && records.some(record =>
    record.target === drawer && record.attributeName === "open" && record.oldValue !== null);
  if (!reopened && next === language && host.hidden === !show) return;
  language = next;
  drawer.querySelector("summary").textContent = navigation(language).title;
  host.hidden = !show;
  if (show) void start();
  else {
    owner?.abort();
    rooms = [];
    // Keep only the selected ID and tab within this page. On return, start()
    // validates the ID against a fresh catalogue before enabling controls.
    host.replaceChildren();
  }
}
if (host && drawer && api) {
  const observer = new MutationObserver(sync);
  observer.observe(drawer, {attributeFilter:["open"], attributeOldValue:true});
  for (const node of [document.body,document.documentElement,document.querySelector("#view-lab")])
    observer.observe(node, {attributeFilter:["class","lang"]});
  sync();
}

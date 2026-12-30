import { mediaShelf } from "./media-shelf.mjs";
import { qplayLab } from "./qplay-lab.mjs";
import { bmxLab } from "./bmx-lab.mjs";

// The search endpoint returns the stored index, not a filesystem scan or a
// playability check. Keep only display text and numeric identity in memory.
const limit = 500;

function catalog(items) {
  if (!Array.isArray(items) || items.length > limit) throw new Error("Invalid media index");
  const entries = new Map();
  for (const item of items) {
    if (![item?.root_id, item?.id].every(id => Number.isSafeInteger(id) && id > 0) ||
        ![item.title, item.artist, item.album].every(value => typeof value === "string")) {
      throw new Error("Invalid media item");
    }
    const key = item.root_id + ":" + item.id;
    if (entries.has(key)) throw new Error("Duplicate media identity");
    const text = [item.title, item.artist, item.album].map(value => value.trim()).filter(Boolean);
    entries.set(key, [...text, "#" + item.id].join(" · "));
  }
  return entries;
}

function bindQueue(panel) {
  const view = panel.closest(".view");
  const lab = () => document.body.classList.contains("lab-mode");
  const active = () => lab() && view.classList.contains("is-active") && panel.open;
  const copy = (de, en) => document.documentElement.lang === "de" ? de : en;
  const node = (parent, tag, props = {}) => {
    const element = Object.assign(document.createElement(tag), props);
    parent.append(element);
    return element;
  };
  const button = (parent, id) => node(parent, "button", {type:"button", className:"command", id});
  const summary = node(panel, "summary");
  const help = node(panel, "p", {className:"muted-copy"});
  const load = button(panel, "media-queue-load");
  const message = node(panel, "p", {role:"status", id:"media-queue-status"});
  const form = node(panel, "div", {className:"settings-form"});
  const filterLabel = node(form, "label", {htmlFor:"media-queue-filter"});
  const filter = node(form, "input", {id:filterLabel.htmlFor, type:"search", autocomplete:"off", maxLength:200});
  const match = node(form, "small", {id:"media-queue-match", role:"status"});
  filter.setAttribute("aria-describedby", match.id);
  const label = node(form, "label", {htmlFor:"media-queue-choices"});
  const choices = node(form, "select", {id:label.htmlFor, size:5});
  const add = button(form, "media-queue-add");
  const heading = node(panel, "h3", {id:"media-queue-title"});
  const status = node(panel, "p", {role:"status", className:"muted-copy"});
  const list = node(panel, "ol", {className:"event-list", id:"media-queue-list"});
  list.setAttribute("aria-labelledby", heading.id);
  const queue = [];
  let entries = null, pending = null, failed = false;
  let selected = "";

  function selection() {
    const queued = queue.some(item => item.key === choices.value);
    add.disabled = !entries?.has(choices.value) || queue.length >= limit || queued;
    add.textContent = queue.length >= limit ? copy("Liste voll", "Queue full") : queued
      ? copy("Schon vorgemerkt", "Already queued")
      : copy("Zur Warteschlange hinzufügen", "Add to queue");
  }

  function showCatalog(filterChanged = false) {
    const term = filter.value.trim().toLowerCase();
    choices.replaceChildren();
    for (const [key, title] of entries || []) {
      if (title.toLowerCase().includes(term)) choices.add(new Option(title, key));
    }
    form.hidden = !entries?.size;
    label.textContent = copy("Gefundene Titel: ", "Matching tracks: ") + choices.length;
    choices.disabled = !choices.length;
    // Loading clears the options. Keep the requested identity separately,
    // so a re-sort or deletion cannot silently select an unrelated track.
    choices.value = selected;
    if (choices.selectedIndex < 0 && choices.length && (!selected || filterChanged)) choices.selectedIndex = 0;
    if (choices.value) selected = choices.value;
    match.textContent = choices.length && selected && !choices.value
      ? copy("Auswahl nicht mehr verfügbar. Bitte einen anderen Titel wählen.",
        "Selection no longer available. Choose another track.")
      : entries?.size && term && !choices.length
      ? copy("Kein Treffer im geladenen Katalog. Ändere oder lösche den Filter.",
        "No matches in the loaded catalog. Change or clear the filter.") : "";
    match.hidden = !match.textContent;
    selection();
  }

  function showQueue() {
    list.replaceChildren();
    heading.textContent = copy("Reihenfolge", "Order") + " (" + queue.length + ")";
    status.textContent = queue.length ? "" : copy("Noch keine Titel vorgemerkt.", "No tracks queued yet.");
    queue.forEach((track, index) => {
      const row = node(list, "li", {className:"event-row"});
      const title = node(row, "strong", {id:"queued-" + index, textContent:(index + 1) + ". " + track.title});
      if (!entries || !entries.has(track.key)) {
        node(row, "small", {textContent:entries
          ? copy("Nicht im geladenen Katalog", "Not in the loaded catalog")
          : copy("Noch nicht abgeglichen", "Not checked")});
      }
      const actions = node(row, "div", {className:"button-row"});
      for (const [action, text, disabled] of [
        ["up", copy("Nach oben", "Move up"), index === 0],
        ["down", copy("Nach unten", "Move down"), index === queue.length - 1],
        ["remove", copy("Entfernen", "Remove"), false],
      ]) {
        const control = button(actions, title.id + "-" + action);
        control.textContent = text;
        control.disabled = disabled;
        control.setAttribute("aria-describedby", title.id);
        control.onclick = () => {
          if (!active() || disabled || !control.isConnected) return;
          const target = action === "up" ? index - 1 : action === "down" ? index + 1 : index;
          queue.splice(index, 1);
          if (action !== "remove") queue.splice(target, 0, track);
          showQueue();
          selection();
          status.textContent = action === "remove"
            ? copy("Titel entfernt.", "Track removed.")
            : copy("Neue Position: ", "New position: ") + (target + 1);
          const next = list.children[Math.min(target, queue.length - 1)];
          const same = next?.querySelector('[id$="-' + action + '"]:enabled');
          (same || next?.querySelector("button:enabled") || (form.hidden ? load : choices.disabled ? filter : choices)).focus();
        };
      }
    });
  }

  function render() {
    panel.lang = copy("de", "en");
    summary.textContent = copy("Lokale Warteschlange", "Local queue");
    help.textContent = copy(
      "Bis zu 500 gespeicherte Titel sortieren, ohne Dateien zu öffnen oder Musik zu starten. Die Liste gilt nur hier. Wenn du die Seite neu lädst oder das LAB verlässt, wird sie geleert.",
      "Arrange up to 500 indexed tracks on this LAB page. No files opened or playback started. Reloading the page or leaving LAB clears the queue.");
    filterLabel.textContent = copy("Titel, Interpret oder Album filtern", "Filter by track, artist or album");
    load.textContent = copy("Katalog laden", "Load catalog");
    load.disabled = Boolean(pending);
    message.textContent = pending ? copy("Lade Katalog …", "Loading catalog…")
      : failed ? copy("Katalog nicht geladen. Bitte erneut versuchen.", "Catalog unavailable. Please try again.")
      : !entries ? ""
      : entries.size === limit ? copy("Nur die ersten 500 Titel geladen.", "Only the first 500 tracks loaded.")
      : entries.size ? copy("Geladene Titel: ", "Tracks loaded: ") + entries.size
      : copy("Keine gespeicherten Titel gefunden.", "No indexed tracks found.");
    showCatalog();
    showQueue();
  }

  load.onclick = async () => {
    if (!active() || pending) return;
    const controller = new AbortController();
    pending = controller;
    entries = null;
    failed = false;
    render();
    try {
      const reply = await window.BasswiesnApi.getJson("/api/media/library/search?limit=" + limit, {
        signal:controller.signal, cache:"no-store", redirect:"error",
      });
      if (pending !== controller || !active()) return;
      entries = catalog(reply?.items);
      for (const track of queue) track.title = entries.get(track.key) ?? track.title;
    } catch {
      if (pending === controller) failed = true;
    } finally {
      if (pending === controller) {
        pending = null;
        render();
        if (active() && document.activeElement === document.body) (form.hidden ? load : filter).focus();
      }
    }
  };
  filter.oninput = () => showCatalog(true);
  choices.onchange = () => { selected = choices.value; selection(); };
  add.onclick = () => {
    if (!active()) return;
    selection();
    if (add.disabled) return;
    queue.push({key:choices.value, title:entries.get(choices.value)});
    showQueue();
    selection();
    status.textContent = copy("Hinzugefügt an Position ", "Added at position ") + queue.length;
    choices.focus();
  };

  function cancel() {
    if (!pending) return;
    pending.abort();
    pending = null;
    render();
  }
  function reset() {
    queue.length = 0;
    entries = null;
    failed = false;
    selected = "";
    filter.value = "";
    panel.open = false;
    cancel();
    render();
  }
  function mode() {
    panel.hidden = !lab();
    if (panel.hidden) reset();
    else render();
  }
  // A close and reopen in the same task may produce only one toggle
  // event for an open panel. The previous request still lost its owner.
  new MutationObserver(records => {
    if (!panel.open || records.slice(1).some(record => record.oldValue === null)) cancel();
  }).observe(panel, {attributeFilter:["open"], attributeOldValue:true});
  window.addEventListener("pagehide", reset);
  new MutationObserver(() => { if (!active()) cancel(); }).observe(view, {attributeFilter:["class"]});
  new MutationObserver(() => { if (panel.hidden === lab()) mode(); }).observe(document.body, {attributeFilter:["class"]});
  new MutationObserver(render).observe(document.documentElement, {attributeFilter:["lang"]});
  mode();
}

const panel = document.getElementById("local-media-queue");
if (panel) {
  bindQueue(panel);
  mediaShelf(panel);
  qplayLab(panel);
  bmxLab(panel);
}

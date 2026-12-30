import { MAX_FEED_BYTES, podcastFeed } from "./podcast-feed.js";

function bindPodcast(panel) {
  const copy = (de, en) => document.documentElement.lang === "de" ? de : en;
  const lab = () => document.body.classList.contains("lab-mode");
  function node(parent, tag, props = {}) {
    const element = Object.assign(document.createElement(tag), props);
    parent.append(element);
    return element;
  }
  const summary = node(panel, "summary");
  const help = node(panel, "p", { id: "podcast-help", className: "muted-copy" });
  const form = node(panel, "div", { className: "settings-form" });
  const label = node(form, "label", { htmlFor: "podcast-input" });
  // Keep one extra character: an oversized paste must not silently become
  // a valid document through truncation at the accepted byte limit.
  const input = node(form, "textarea", {
    id: label.htmlFor, rows: 4, maxLength: MAX_FEED_BYTES + 1,
    spellcheck: false, autocomplete: "off", autocapitalize: "off",
  });
  input.setAttribute("aria-describedby", help.id);
  input.setAttribute("autocorrect", "off");
  const actions = node(form, "div", { className: "button-row" });
  const read = node(actions, "button", { type: "button", className: "command", disabled: true });
  const clear = node(actions, "button", { type: "button", className: "command" });
  const status = node(form, "div", { id: "podcast-status", className: "form-message" });
  status.setAttribute("role", "status");
  const choiceLabel = node(form, "label", { htmlFor: "podcast-episodes" });
  const choices = node(form, "select", { id: choiceLabel.htmlFor, size: 5 });
  const title = node(form, "div");
  const addressLabel = node(form, "label", { htmlFor: "podcast-address" });
  const address = node(form, "input", { id: addressLabel.htmlFor, readOnly: true, dir: "ltr", autocomplete: "off" });
  for (const element of [choices, address, input]) element.style.width = "100%";
  for (const element of [status, title]) element.style.overflowWrap = "anywhere";
  let feed = null, failed = false;

  function select() {
    const episode = lab() && panel.open && feed?.episodes[choices.selectedIndex];
    title.hidden = addressLabel.hidden = address.hidden = !episode;
    title.textContent = episode ? episode.title : "";
    address.value = episode ? episode.address : "";
  }

  function show() {
    const selected = choices.selectedIndex;
    choices.replaceChildren();
    choiceLabel.hidden = choices.hidden = !feed?.episodes.length;
    status.textContent = failed ? copy(
      "Kein gültiger RSS-2.0-Feed. Prüfe XML, Größe und Anzahl der Einträge.",
      "Not a supported RSS 2.0 feed. Check the XML, size and number of items.") : "";
    if (feed) {
      status.textContent = [
        feed.title,
        copy("Folgen: ", "Episodes: ") + feed.episodes.length,
        feed.skipped ? copy("Doppelt oder ungeeignet: ", "Duplicate or unsupported: ") + feed.skipped : "",
      ].filter(Boolean).join(" · ");
      for (const [index, item] of feed.episodes.entries()) {
        const parts = [
          item.season && copy("Staffel ", "Season ") + item.season,
          item.episode && copy("Folge ", "Episode ") + item.episode,
          item.title, item.day, item.duration, item.format, item.host,
        ];
        choices.add(new Option(parts.filter(Boolean).join(" · "), String(index)));
      }
    }
    // A native picker with a single row may not emit a change event on tap.
    choices.selectedIndex = choices.length === 1 ? 0 : selected;
    select();
  }

  function reset() {
    input.value = "";
    feed = null;
    failed = false;
    read.disabled = true;
    show();
  }

  function sync() {
    panel.lang = copy("de", "en");
    panel.hidden = !lab();
    if (panel.hidden) {
      panel.open = false;
      reset();
      return;
    }
    summary.textContent = copy("Podcast-Folgen aus RSS anzeigen", "Preview podcast episodes from RSS");
    help.textContent = copy(
      "Nur im Browser. RSS 2.0 als XML einfügen, keine Feed-Adresse. Max. 256 KiB und 100 Einträge. Nur direkte MP3-/AAC-Adressen ohne Zugangsdaten oder URL-Parameter. Angaben aus dem Feed, keine Prüfung der Wiedergabe. Nichts wird abgerufen oder gespeichert.",
      "In this browser only. Paste RSS 2.0 XML, not a feed URL. Up to 256 KiB and 100 items. Direct MP3/AAC addresses without credentials or query strings only. Feed data, not a playback check. Nothing fetched or saved.");
    label.textContent = copy("RSS-Text", "RSS text");
    read.textContent = copy("Folgen anzeigen", "Show episodes");
    clear.textContent = copy("Leeren", "Clear");
    choiceLabel.textContent = copy("Folge auswählen · Reihenfolge im Feed", "Select an episode · feed order");
    addressLabel.textContent = copy("Adresse zum Kopieren", "Address to copy");
    show();
  }

  input.addEventListener("input", () => {
    if (!lab() || !panel.open) return reset();
    if (feed || failed) {
      feed = null;
      failed = false;
      show();
    }
    read.disabled = !input.value.trim();
  });
  read.addEventListener("click", () => {
    if (!lab() || !panel.open || read.disabled) return;
    const value = input.value;
    reset();
    try { feed = podcastFeed(value); } catch { failed = true; }
    show();
    if (feed?.episodes.length) choices.focus();
    else input.focus();
  });
  clear.addEventListener("click", () => { reset(); input.focus(); });
  address.addEventListener("focus", () => address.select());
  choices.addEventListener("change", select);
  // Coalesced toggle events may hide a brief close. Do not retain a
  // previous feed or copyable address across that boundary.
  new MutationObserver(records => {
    if (!panel.open || records.slice(1).some(record => record.oldValue === null)) reset();
  }).observe(panel, { attributeFilter: ["open"], attributeOldValue: true });
  window.addEventListener("pagehide", reset);
  new MutationObserver(sync).observe(document.documentElement, { attributeFilter: ["lang"] });
  new MutationObserver(() => {
    if (panel.hidden === lab()) sync();
  }).observe(document.body, { attributeFilter: ["class"] });
  sync();
}

const panel = document.getElementById("podcast-preview");
if (panel) bindPodcast(panel);

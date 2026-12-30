import {
  bmxPreview, clock, formats, inspectFile, mergeBookmarks, restoreOrder, savedEntries, serializeBookmarks,
  shelfLimit, storageKey,
} from "./shelf-library.mjs";
import { shelfPlayer } from "./shelf-player.mjs";
import { attachFiles } from "./shelf-collections.mjs";
import { seriesLibrary } from "./shelf-series.mjs";

export function mediaShelf(anchor) {
  const panel = document.createElement("details");
  panel.className = "panel lab-only";
  panel.id = "media-shelf";
  panel.dataset.authoredCopy = "true";
  anchor.before(panel);
  const view = panel.closest(".view");
  const inLab = () => document.body.classList.contains("lab-mode");
  const active = () => inLab() && panel.open && view.classList.contains("is-active") && !document.hidden;
  const copy = (de, en) => document.documentElement.lang === "de" ? de : en;
  const text = [];
  const node = (parent, tag, props = {}) => {
    const element = Object.assign(document.createElement(tag), props);
    parent.append(element);
    return element;
  };
  function label(element, de, en) {
    text.push(() => { element.textContent = copy(de,en); });
    return element;
  }
  function button(parent, id, action) {
    return node(parent, "button", {type:"button", className:"command", id:"shelf-"+id, onclick:action});
  }
  const check = (id, de, en) => {
    const container = node(panel, "label", {className:"toggle-line"});
    const input = node(container, "input", {type:"checkbox", id:"shelf-"+id});
    label(node(container,"span"),de,en);
    return input;
  };
  label(node(panel,"summary"), "Hörbücher, Podcasts und eigene Musik", "Audiobooks, podcasts and your music");
  label(node(panel,"p",{className:"muted-copy"}),
    "Nur hier im Browser. Wähle bis zu 100 eigene Audiodateien. Kein Upload und keine Radiosteuerung. Prüfe vor dem Start die Gerätelautstärke.",
    "Browser playback only. Choose up to 100 audio files. No upload or radio control. Check this device’s volume before starting.");
  const tracks = [];
  let prior = new Map(), pending = null;
  const series = seriesLibrary({
    panel,copy,node,button,label,tracks,active,
    busy:() => !!pending || !!player.current(),
    start:track => { scope.value = "all"; player.start(track); },
    redraw:() => { scope.value = "all"; render(); },
    switchQueue(entries) {
      tracks.splice(0, tracks.length, ...entries);
      album.value = "";
      scope.value = "all";
      continuous.checked = model.open = false;
      message("");
      render();
    },
  });
  const form = node(panel, "div", {className:"settings-form"});
  const albumLabel = label(node(form, "label", {htmlFor:"shelf-album"}), "Album oder Reihe für die nächste Auswahl (optional)",
    "Album or series for the next selection (optional)");
  const album = node(form, "input", {type:"text", id:"shelf-album", maxLength:100, autocomplete:"off"});
  const fileLabel = node(form, "label", {htmlFor:"shelf-files"});
  const files = node(form, "input", {type:"file", multiple:true, accept:formats, id:"shelf-files"});
  const appendLabel = label(node(form,"label",{htmlFor:"shelf-append"}),
    "Neue Dateien an die Sammlung anhängen","Append new files to the collection");
  const append = node(form,"input",{type:"file", multiple:true, accept:formats, id:"shelf-append"});
  label(node(form, "label", {htmlFor:"shelf-scope"}), "Wiedergabeliste", "Play from");
  const scope = node(form, "select", {id:"shelf-scope", onchange:render});
  const remember = check("remember", "Reihenfolge, Positionen, Sterne und Favoriten im Browser merken. Zum Löschen ausschalten.",
    "Remember order, positions, ratings and favorites in this browser. Switch off to delete.");
  const reminder = label(node(panel, "small"), "Nach dem Neuladen dieselben Dateien erneut auswählen.",
    "After reloading, select the same files again.");
  const continuous = check("continuous", "Nach jedem Ende den nächsten Titel starten", "Start the next item when a track ends");
  const privacy = node(panel,"p",{role:"status",id:"shelf-privacy"});
  const notice = node(panel,"p",{role:"status",id:"shelf-message"});
  const message = value => { notice.textContent = value; };
  const host = node(panel,"div");
  const controls = node(panel,"div",{className:"button-row"});
  const previous = label(button(controls,"previous",() => change(-1)), "Vorheriger Titel","Previous track");
  const next = label(button(controls,"next",() => change(1)), "Nächster Titel","Next track");
  const back = label(button(controls,"back",() => player.jump(-15)), "−15 s","−15 s");
  const forward = label(button(controls,"forward",() => player.jump(15)), "+15 s","+15 s");
  const stop = label(button(controls,"stop",() => {
    player.stop();
    message(copy("Angehalten.", "Stopped."));
  }), "Stopp", "Stop");
  const clear = label(button(controls,"clear",() => {
    if (!series.selected()) {
      reset(false);
      message(copy("Dateiliste geleert.", "File list cleared."));
      return;
    }
    pending = null;
    player.stop();
    for (const track of tracks) {
      delete track.file;
      delete track.title;
      delete track.album;
    }
    continuous.checked = model.open = false;
    scope.value = "all";
    message(copy("Dateiauswahl gelöst. Einträge bleiben in der Sammlung.", "Files released. Entries remain in this collection."));
    render();
  }), "Dateiliste leeren", "Clear file list");
  const list = node(panel, "ol", {className:"event-list", id:"shelf-list"});
  const model = node(panel,"details",{id:"shelf-bmx"});
  label(node(model,"summary"), "BMX-Titelliste · Modell", "BMX track list · model");
  label(node(model,"p"), "Auszug der bekannten Felder. Keine Audioadressen, kein Versand, kein Nachweis nativer Wiedergabe.",
    "Known fields only. No audio addresses, no transmission or evidence of native playback.");
  const preview = node(model,"pre");

  const player = shelfPlayer({host, active, save, ended, message, changed:render, copy});

  function failedStorage() {
    remember.checked = false;
    privacy.textContent = copy("Speicher nicht verfügbar oder ungültig. Browserdaten ggf. manuell löschen.",
      "Storage unavailable or invalid. You may need to clear site data manually.");
  }
  function loadBookmarks() {
    try {
      const raw = localStorage.getItem(storageKey);
      prior = raw === null ? new Map() : savedEntries(raw);
      remember.checked = raw !== null;
    } catch { failedStorage(); }
  }
  function save(current) {
    if (series.selected()) series.save(current);
    else if (remember.checked) {
      try {
        prior = mergeBookmarks(tracks, prior);
        localStorage.setItem(storageKey, serializeBookmarks(prior));
      } catch { failedStorage(); }
    }
    tracks.forEach((track,i) => {
      const time = list.children[i]?.querySelector("small");
      if (time) time.textContent = timeLabel(track);
    });
  }
  remember.onchange = () => {
    privacy.textContent = "";
    if (remember.checked) save();
    else {
      prior.clear();
      try {
        localStorage.removeItem(storageKey);
        privacy.textContent = copy("Gespeicherte Lesezeichen gelöscht.", "Saved bookmarks erased.");
      } catch { failedStorage(); }
    }
  };

  function selected() {
    if (scope.value === "all") return tracks;
    if (scope.value === "favorites") return tracks.filter(track => track.favorite);
    return tracks.filter(track => track.album === scope.value.slice(6));
  }
  function timeLabel(track) {
    if (!series.selected()) return clock(track.position);
    if (track.done) return copy("Gehört","Completed");
    return clock(track.position)+(track.duration ? " / "+clock(track.duration) : "");
  }
  function change(delta) {
    const subset = selected(), current = subset.indexOf(player.current());
    if (current >= 0 && subset[current+delta]) player.start(subset[current+delta]);
  }
  function ended(track) {
    const subset = selected(), index = subset.indexOf(track)+1;
    if (continuous.checked && index > 0 && index < subset.length) {
      if (subset[index].file) player.start(subset[index]);
      else message(copy("Nächste Datei fehlt. Bitte erneut auswählen.","Next file missing. Select it again."));
    }
    else message(copy("Titel beendet.", "Track finished."));
  }

  function render() {
    const stored = !!series.selected();
    series.render();
    albumLabel.hidden = album.hidden = reminder.hidden = remember.parentElement.hidden = privacy.hidden = stored;
    appendLabel.hidden = append.hidden = !stored;
    fileLabel.hidden = files.hidden = stored && !tracks.length;
    fileLabel.textContent = stored ? copy("Gespeicherte Dateien erneut zuordnen","Match saved files again")
      : copy("Dateien hinzufügen","Add files");
    const filter = scope.value;
    scope.replaceChildren(new Option(copy("Alle Titel","All tracks"),"all"),
      new Option(copy("Meine Favoriten","My favorites"),"favorites"));
    for (const name of new Set(tracks.map(track => stored ? "" : track.album).filter(Boolean)))
      scope.add(new Option(name,"album:"+name));
    scope.value = filter;
    if (scope.selectedIndex < 0) scope.selectedIndex = 0;
    const subset = selected(), playing = subset.indexOf(player.current());
    previous.disabled = playing < 1 || !subset[playing-1]?.file;
    next.disabled = playing < 0 || !subset[playing+1]?.file;
    back.disabled = forward.disabled = stop.disabled = !player.current();
    append.disabled = files.disabled = album.disabled = scope.disabled = !!pending || !!player.current();
    clear.textContent = stored ? copy("Dateiauswahl lösen","Release files") : copy("Dateiliste leeren","Clear file list");
    clear.disabled = !pending && !tracks.length;
    list.replaceChildren();
    tracks.forEach((track, i) => {
      const row = node(list, "li", {className:"event-row"});
      row.hidden = !subset.includes(track);
      const title = node(row, "strong", {id:"shelf-title-"+i, textContent:stored
        ? series.entryLabel(i)+" · "+(track.title || copy("Datei erneut auswählen","Reselect file"))
        : (i+1)+". "+track.title});
      if (!stored && track.album) node(row, "span", {textContent:track.album});
      node(row, "small", {textContent:timeLabel(track)});
      const actions = node(row, "div", {className:"button-row"});
      const favorite = button(actions,"favorite-"+i,() => {
        if (!active() || !favorite.isConnected) return;
        track.favorite = !track.favorite;
        save();
        render();
        const updated = document.getElementById(favorite.id);
        (updated.closest("li").hidden ? scope : updated).focus();
      });
      favorite.textContent = track.favorite ? copy("★ Favorit","★ Favorite") : copy("☆ Favorit","☆ Favorite");
      favorite.setAttribute("aria-pressed",String(track.favorite));
      favorite.setAttribute("aria-describedby",title.id);
      favorite.disabled = !!pending || (!!player.current() && scope.value === "favorites");
      const rating = node(actions,"select",{id:"shelf-rating-"+i});
      rating.setAttribute("aria-label",copy("Bewertung","Rating")+" · "+title.textContent);
      rating.add(new Option(copy("Ohne Bewertung","Not rated"),"0"));
      for (let stars=1;stars<=5;stars++) rating.add(new Option("★".repeat(stars),String(stars)));
      rating.value = String(track.rating);
      rating.disabled = !!pending;
      rating.onchange = () => {
        if (!active() || !rating.isConnected) return;
        track.rating = Number(rating.value);
        save();
      };
      const busy = !!player.current() || !!pending;
      const add = (kind, caption, disabled, fn) => {
        const action = button(actions,kind+"-"+i,() => {
          if (active() && !action.disabled && action.isConnected) fn();
        });
        action.textContent = caption;
        action.disabled = disabled || busy;
        action.setAttribute("aria-describedby",title.id);
      };
      if (player.current() === track) row.setAttribute("aria-current","true");
      add("play", track.position ? copy("Fortsetzen","Resume") : copy("Hier abspielen","Play here"),
        !track.file, () => player.start(track));
      if (track.position) add("restart",copy("Von vorn","From start"),!track.file,() => player.start(track,true));
      if (stored) add("done", track.done ? copy("Als ungehört markieren","Mark as unplayed")
        : copy("Als gehört markieren","Mark as completed"),false,() => {
        track.done = !track.done;
        track.position = 0;
        save();
        render();
        document.getElementById("shelf-done-"+i).focus();
      });
      const move = offset => {
        if (!offset && stored && !window.confirm(title.textContent+copy(" aus Sammlung entfernen?"," — remove from collection?"))) return;
        tracks.splice(i,1);
        if (offset) tracks.splice(i+offset,0,track);
        save();
        render();
        const target = list.children[Math.min(i+offset,tracks.length-1)];
        (target?.querySelector("button:enabled") ?? files).focus();
      };
      add("up",copy("Nach oben","Move up"),scope.value !== "all" || i === 0,() => move(-1));
      add("down",copy("Nach unten","Move down"),scope.value !== "all" || i === tracks.length-1,() => move(1));
      add("remove",copy("Entfernen","Remove"),false,() => move(0));
    });
    if (!subset.length && tracks.length)
      node(list,"li",{textContent:copy("Keine passenden Titel.","No matching tracks.")});
    model.hidden = !subset.length || subset.some(t => !t.file);
    preview.textContent = !model.hidden && model.open ? JSON.stringify(bmxPreview(subset,player.current()), null, 2) : "";
  }
  model.ontoggle = render;

  files.onchange = () => addFiles(files);
  append.onchange = () => addFiles(append);
  async function addFiles(input) {
    const batch = [...input.files];
    input.value = "";
    const stored = !!series.selected(), matching = stored && input === files;
    if (!active() || pending || player.current() || !batch.length || (!stored && input === append)) return;
    if (batch.length > shelfLimit || (!stored && batch.length + tracks.length > shelfLimit)) {
      message(copy("Maximal 100 Dateien.", "At most 100 files."));
      return;
    }
    const job = {};
    const name = stored ? "" : album.value.trim();
    pending = job;
    render();
    message(copy("Prüfe Auswahl …", "Checking selection…"));
    try {
      const keys = new Set(matching ? [] : tracks.map(track => track.key));
      const additions = [];
      for (const file of batch) {
        const track = await inspectFile(file);
        if (pending !== job || !active()) return;
        if (keys.has(track.key)) continue;
        keys.add(track.key);
        track.album = name;
        additions.push(track);
      }
      if (matching) {
        const n = attachFiles(tracks, additions);
        message(copy("Zugeordnet: ","Matched: ")+n+"/"+batch.length+
          (n === batch.length ? "" : copy(". Neue Dateien bitte separat anhängen.",". Append new files separately.")));
        return;
      }
      if (stored && (additions.length + tracks.length > shelfLimit || !series.capacity(additions.length))) {
        message(copy("Maximal 100 Dateien je Sammlung und 500 insgesamt.","At most 100 files per collection and 500 in total."));
        return;
      }
      if (name || stored) additions.sort((a,b) => a.title.localeCompare(b.title,undefined,{numeric:true}));
      tracks.push(...(stored ? additions : restoreOrder(additions,prior)));
      scope.value = "all";
      save();
      message(copy("Hinzugefügt: ","Added: ")+additions.length);
    } catch {
      if (pending === job) message(copy("Auswahl nicht übernommen. Bitte nur unterstützte Audiodateien auswählen.",
        "Nothing added. Choose supported audio files only."));
    } finally {
      if (pending === job) { pending = null; render(); }
    }
  }

  function reset(leaving = true) {
    pending = null;
    player.stop();
    if (leaving) series.close();
    tracks.length = 0;
    album.value = "";
    scope.value = "all";
    continuous.checked = model.open = false;
    files.value = append.value = "";
    message("");
    render();
  }
  function language() {
    panel.lang = copy("de","en");
    text.forEach(fn => fn());
    render();
  }
  function sync() {
    panel.hidden = !inLab();
    if (!active()) {
      if (panel.hidden) panel.open = false;
      reset();
    } else {
      loadBookmarks();
      series.open();
    }
  }
  panel.addEventListener("toggle",sync);
  window.addEventListener("pagehide",reset);
  document.addEventListener("visibilitychange",() => {
    if (!document.hidden) return;
    pending = null;
    player.stop();
    message("");
    render();
  });
  new MutationObserver(sync).observe(view,{attributeFilter:["class"]});
  new MutationObserver(sync).observe(document.body,{attributeFilter:["class"]});
  new MutationObserver(language).observe(document.documentElement,{attributeFilter:["lang"]});
  language();
  sync();
}

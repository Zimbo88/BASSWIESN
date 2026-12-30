import { clock } from "./shelf-library.mjs";
import { collectionName, collectionsKey, nextEntry, readCollections, serializeCollections } from "./shelf-collections.mjs";

// A named, explicitly stored queue is independent of the temporary shelf
// and its optional anonymous bookmarks. Switching drops all file handles.
export function seriesLibrary({panel, copy, node, button, label, tracks, active, busy, redraw, switchQueue, start}) {
  const box = node(panel,"details",{id:"shelf-series"});
  const heading = node(box,"summary");
  label(node(box,"p",{className:"muted-copy"}),
    "Nur auf diesem Browserprofil. Speichern merkt den gewählten Namen, Reihenfolge, Dateikennungen, Fortschritt, Sterne und Favoriten. Keine Dateinamen oder Audiodateien. Beim Wechsel die Dateien erneut auswählen.",
    "This browser profile only. Saving remembers the chosen name, order, file fingerprints, progress, stars and favorites. No filenames or audio. Select files again when switching.");
  const form = node(box,"div",{className:"settings-form"});
  label(node(form,"label",{htmlFor:"shelf-series-choice"}),"Sammlung öffnen","Open collection");
  const choice = node(form,"select",{id:"shelf-series-choice"});
  label(node(form,"label",{htmlFor:"shelf-series-name"}),"Name der Sammlung","Collection name");
  const name = node(form,"input",{id:"shelf-series-name",maxLength:60,autocomplete:"off"});
  label(node(form,"label",{htmlFor:"shelf-series-kind"}),"Art","Type");
  const kind = node(form,"select",{id:"shelf-series-kind"});
  const actions = node(box,"div",{className:"button-row"});
  const create = label(button(actions,"series-create",() => edit(false)),
    "Neue Sammlung lokal speichern","Save new collection locally");
  const rename = label(button(actions,"series-rename",() => edit(true)),"Änderung speichern","Save changes");
  const remove = label(button(actions,"series-delete",forget),"Sammlung löschen","Delete collection");
  const erase = label(button(actions,"series-erase",forgetAll),"Alle Sammlungen löschen","Delete all collections");
  const info = node(box,"p",{id:"shelf-series-info"});
  const notice = node(box,"p",{id:"shelf-series-status",role:"status"});
  const summary = node(panel,"p",{id:"shelf-series-progress"});
  const resume = button(panel,"series-resume",() => {
    if (!active() || busy() || !selected) return;
    const track = nextEntry(tracks,selected.current);
    if (track?.file) start(track);
  });

  let raw = null, records = [], selected = null, failed = false;

  function progress() {
    summary.hidden = resume.hidden = !selected;
    if (!selected) {
      summary.textContent = resume.textContent = "";
      return;
    }
    const done = tracks.filter(item => item.done).length;
    const attached = tracks.filter(item => item.file).length;
    summary.textContent = selected.name+" · "+done+"/"+tracks.length+copy(" gehört"," completed")+
      " · "+attached+"/"+tracks.length+copy(" Dateien zugeordnet"," files matched");
    summary.style.overflowWrap = "anywhere";
    const track = nextEntry(tracks,selected.current);
    resume.hidden = !track;
    if (!track) return;
    const chapter = entryLabel(tracks.indexOf(track))+" · "+clock(track.position);
    resume.textContent = copy("Weiter: ","Continue: ")+chapter;
    resume.disabled = busy() || !track.file;
    if (!track.file) summary.textContent += copy(" · Datei fehlt: "," · Reselect file: ")+chapter;
  }
  function entryLabel(index) {
    return (selected?.kind === "book" ? copy("Kapitel ","Chapter ") : copy("Folge ","Episode "))+(index+1);
  }
  function render() {
    heading.textContent = copy("Meine Sammlungen","My collections")+" ("+records.length+")";
    const previous = kind.value || "podcast";
    kind.replaceChildren(new Option("Podcast","podcast"), new Option(copy("Hörbuch","Audiobook"),"book"));
    kind.value = previous;
    choice.replaceChildren(new Option(copy("Temporäre Liste","Temporary list"),""));
    records.forEach((item,i) => choice.add(new Option(item.name,String(i))));
    choice.value = selected ? String(records.indexOf(selected)) : "";
    choice.disabled = busy() || failed || !records.length;
    name.disabled = kind.disabled = create.disabled = rename.disabled = remove.disabled = busy() || failed;
    create.hidden = !!selected;
    remove.hidden = rename.hidden = !selected;
    erase.hidden = !failed && !records.length;
    erase.disabled = busy();
    info.textContent = selected ? copy(
      "Dateien erneut zuordnen oder neue Folgen und Kapitel am Ende hinzufügen. Für eine neue Sammlung oben „Temporäre Liste“ wählen.",
      "Match files again or append new episodes or chapters. To create another collection select Temporary list above.")
      : copy("Übernimmt die gesamte aktuelle Liste. Auch eine leere Sammlung ist möglich.",
             "Includes the entire current list. You can also start with an empty collection.");
    progress();
  }

  function storageFailed() {
    failed = true;
    box.open = true;
    notice.textContent = copy(
      "Speicher geändert, ungültig oder voll. Nicht weiter gespeichert. Bitte neu öffnen oder Browserdaten prüfen.",
      "Storage changed, invalid or full. Further progress not saved. Reopen or check browser storage.");
    render();
  }

  function store(updated) {
    if (failed) return false;
    try {
      // A stale tab must not recreate a collection deleted in another tab.
      if (localStorage.getItem(collectionsKey) !== raw) throw Error();
      const encoded = updated.length ? serializeCollections(updated) : null;
      if (encoded === null) localStorage.removeItem(collectionsKey);
      else localStorage.setItem(collectionsKey,encoded);
      raw = encoded;
      records = updated;
      return true;
    } catch { storageFailed(); return false; }
  }

  function capacity(count) {
    return records.reduce((n,item) => n + item.entries.length, 0) + count <= 500;
  }

  function save(current) {
    if (!selected) return;
    if (current) selected.current = current.key;
    if (!tracks.some(item => item.key === selected.current)) selected.current = null;
    store(records);
    progress();
  }

  function edit(update) {
    if (busy() || !active() || failed || update !== !!selected) return;
    let title;
    try { title = collectionName(name.value); }
    catch {
      notice.textContent = copy("Bitte einen Namen eingeben.","Enter a collection name.");
      return;
    }
    if (records.some(item => item !== selected && item.name.toLowerCase() === title.toLowerCase())) {
      notice.textContent = copy("Name bereits vergeben.","Name already used.");
      return;
    }
    if (!update && (records.length >= 25 || !capacity(tracks.length))) {
      notice.textContent = copy("Maximal 25 Sammlungen und 500 Einträge insgesamt.",
        "At most 25 collections and 500 entries in total.");
      return;
    }
    const candidate = {name:title,kind:kind.value,current:selected?.current ?? null,entries:tracks};
    const updated = update ? records.map(item => item === selected ? candidate : item) : [...records,candidate];
    if (!store(updated)) return;
    selected = candidate;
    name.value = title;
    notice.textContent = copy("Lokal gespeichert.","Saved locally.");
    redraw();
  }

  function select(index) {
    // Restore the entry metadata only. Older collections may lack their
    // files until (and unless) the listener selects them explicitly.
    records = readCollections(raw);
    selected = records[index] ?? null;
    name.value = selected?.name ?? "";
    kind.value = selected?.kind ?? "podcast";
    notice.textContent = "";
    switchQueue(selected?.entries || []);
    if (selected) selected.entries = tracks;
  }
  choice.onchange = () => {
    if (!active() || busy() || failed) return render();
    if (tracks.some(item => item.file) && !window.confirm(copy(
      "Dateiauswahl verwerfen und Liste wechseln? Die Dateien selbst bleiben erhalten.",
      "Release selected files and switch lists? Original files are unaffected."))) return render();
    select(choice.value === "" ? -1 : Number(choice.value));
  };
  function forget() {
    if (!active() || busy() || !selected || failed || !window.confirm(selected.name+
        copy(" mit Fortschritt löschen? Dateien bleiben erhalten."," — delete including progress? Files are unaffected."))) return;
    if (store(records.filter(item => item !== selected))) select(-1);
  }
  function forgetAll() {
    if (!active() || busy() || !window.confirm(copy(
      "Alle Sammlungen und ihren Fortschritt in diesem Browser löschen? Dateien bleiben erhalten.",
      "Delete all collections and their progress in this browser? Files are unaffected."))) return;
    try {
      localStorage.removeItem(collectionsKey);
      failed = false;
      raw = null;
      if (selected) select(-1);
      else { records = []; render(); }
      notice.textContent = copy("Alle Sammlungen gelöscht.","All collections deleted.");
    } catch { storageFailed(); }
  }
  function open() {
    if (selected || failed) return;
    try {
      raw = localStorage.getItem(collectionsKey);
      records = readCollections(raw);
      render();
    } catch { storageFailed(); }
  }
  function close() {
    box.open = false;
    selected = raw = null;
    failed = false;
    records = [];
    name.value = notice.textContent = "";
    kind.value = "podcast";
  }
  return {open,close,render,save,entryLabel,capacity,selected:() => selected};
}

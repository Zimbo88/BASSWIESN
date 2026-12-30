import { localDescriptor } from "./local-descriptor.mjs";

// Compare a saved service description, not a device state. Never build a
// request, render imported markup or inspect authentication values.
const namespace = "urn:schemas-tencent-com:service-1-0";
const maxBytes = 32 * 1024;
const invalid = () => { throw Error("QPLAY_DESCRIPTOR"); };

// All six queue actions in the observed profile use string arguments.
// A count or index in the schema is not the value of that count or index.
const profile = [
  ["GetTracksCount", "Titelanzahl", "Track count", [], "NrTracks"],
  ["GetMaxTracks", "Kapazität", "Capacity", [], "MaxTracks"],
  ["GetTracksInfo", "Titeldaten", "Track metadata", ["StartingIndex","NumberOfTracks"], "TracksMetaData"],
  ["InsertTracks", "Titel einfügen", "Insert tracks", ["QueueID","StartingIndex","TracksMetaData"], "NumberOfSuccess"],
  ["RemoveTracks", "Titel entfernen", "Remove tracks", ["QueueID","StartingIndex","NumberOfTracks"], "NumberOfSuccess"],
  ["SetTracksInfo", "Titeldaten setzen", "Set track data", ["QueueID","StartingIndex","NextIndex","TracksMetaData"], "NumberOfSuccess"],
];

function one(parent, name) {
  const found = Array.from(parent.children).filter(el => el.localName === name);
  return found.length === 1 ? found[0] : invalid();
}

function value(parent, name) {
  const element = one(parent, name);
  if (element.children.length || !/^[a-zA-Z0-9_]{1,80}$/.test(element.textContent.trim())) invalid();
  return element.textContent.trim();
}

function named(parent, name) {
  const result = new Map();
  for (const element of parent.children) {
    const key = value(element,"name");
    if (element.localName !== name || result.has(key) || result.size >= 64) invalid();
    result.set(key, element);
  }
  return result;
}

export function inspectQPlay(text) {
  if (typeof text !== "string" || text.length > maxBytes || new TextEncoder().encode(text).length > maxBytes) invalid();
  const xml = text.replace(/^\uFEFF?(?:<\?xml\s+version=(['"])1\.0\1(?:\s+encoding=(['"])utf-8\2)?\s*\?>)?/i, "");
  // Only plain XML identifiers are needed. Reject DTDs, instructions,
  // entities and foreign namespaces before the browser touches the file.
  if (/<!|<\?|&/.test(xml) || xml.includes("://") || xml.split("<").length > 1024) invalid();
  const root = new DOMParser().parseFromString(xml, "application/xml").documentElement;
  if (root.localName !== "scpd" || root.namespaceURI !== namespace || root.children.length !== 3) invalid();
  for (const child of root.getElementsByTagName("*")) {
    if (child.namespaceURI !== namespace || child.localName === "parsererror") invalid();
  }
  const version = one(root,"specVersion");
  if (value(version,"major") !== "1" || value(version,"minor") !== "0") invalid();
  const states = named(one(root,"serviceStateTable"),"stateVariable");
  const actions = named(one(root,"actionList"),"action");
  if (!profile.some(([name]) => actions.has(name))) invalid();
  return profile.map(([name, , , inputs, output]) => {
    const action = actions.get(name);
    if (!action) return "absent";
    const args = named(one(action,"argumentList"),"argument");
    const expected = [...inputs, output];
    const matches = action.children.length === 2 && args.size === expected.length &&
      expected.every((field,index) => {
        const arg = args.get(field);
        if (!arg || arg.children.length !== 3 || [...args.keys()][index] !== field) return false;
        const variable = "A_ARG_TYPE_" + (["NrTracks","MaxTracks","NumberOfSuccess"].includes(field) ? "NumberOfTracks" : field);
        const state = states.get(variable);
        return state && value(state,"dataType") === "string" &&
          value(arg,"direction") === (field === output ? "out" : "in") &&
          value(arg,"relatedStateVariable") === variable;
      });
    return matches ? "match" : "different";
  });
}

export function qplayLab(anchor) {
  localDescriptor(anchor, {
    id:"qplay", accept:".xml,application/xml,text/xml", maxBytes, inspect:inspectQPlay, display,
  });
}

function display({copy, node, summary, help, label, result, notice, failed, rows}) {
  summary.textContent = copy("QPlay · Warteschlangen prüfen","QPlay · Inspect queue features");
  help.textContent = copy(
    "Eine gespeicherte Dienstbeschreibung mit dem bekannten QPlay-Profil vergleichen. Nur lokal, kein Upload, kein Radiozugriff. Kein Nachweis für Anmeldung oder Wiedergabe.",
    "Compare a saved service description with the observed QPlay profile. Local only, no upload or radio access. This cannot confirm sign-in or playback.");
  label.textContent = copy("QPlay-XML auswählen (bis 32 KiB)","Select QPlay XML (up to 32 KiB)");
  notice.textContent = failed ? copy("Keine lesbare QPlay-Dienstbeschreibung. Datei und Größe prüfen.",
    "Cannot read this QPlay description. Check file and size.") : "";
  if (!rows) return;
  notice.textContent = rows.filter(status => status === "match").length +
    copy(" von 6 Beschreibungen stimmen überein."," of 6 signatures match.");
  for (const read of [true,false]) {
    const title = read ? copy("Lesefunktionen","Read operations") : copy("Änderungen · nur Anzeige","Changes · display only");
    node(result,"h3",{textContent:title});
    const list = node(result,"ul");
    rows.forEach((state,i) => {
      const [name,de,en] = profile[i];
      if (name.startsWith("Get") !== read) return;
      const description = state === "match" ? copy("stimmt überein","matches")
        : state === "absent" ? copy("nicht aufgeführt","not listed") : copy("abweichend","differs");
      node(list,"li",{textContent:copy(de,en)+" ("+name+"): "+description});
    });
  }
}

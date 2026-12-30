import { localDescriptor } from "./local-descriptor.mjs";

const maxBytes = 256 * 1024;
const invalid = () => { throw TypeError("BMX_TRACKLIST"); };
const object = value => value && typeof value === "object" && !Array.isArray(value) ? value : invalid();
const optional = value => value === undefined ? {} : object(value);

// Field numbers, types and cardinalities matter: a matching name alone
// cannot establish the chain from tracks to an embedded or linked track.
const profile = [
  ["TrackList", 1, "streamType", "STRING"],
  ["TrackList", 5, "tracks", ".BMX.TrackList.Track", "REPEATED"],
  ["TrackList", 6, "_links", ".BMX.TrackList.TrackListLinks"],
  ["TrackList", 7, "error", ".BMX.Error"],
  ["TrackList", 10, "restrictions", ".BMX.Restrictions"],
  ["Track", 4, "isSelected", "BOOL"],
  ["Track", 5, "_links", ".BMX.TrackList.Track.TrackLinks"],
  ["Track", 6, "_embedded", ".BMX.TrackList.Track.TrackEmbedded"],
  ["TrackLinks", 1, "bmx_track", ".BMX.Link"],
  ["TrackEmbedded", 1, "bmx_track", ".BMX.Track"],
  ["TrackListLinks", 3, "next", ".BMX.Link"],
  ["TrackListLinks", 4, "prev", ".BMX.Link"],
];

function schema(data) {
  if (data.package !== "BMX" || data.name !== "BMXTrackList.proto") invalid();
  const messages = new Map();
  function visit(parent, name) {
    if (!Array.isArray(parent)) invalid();
    const found = parent.filter(item => object(item).name === name);
    if (found.length !== 1 || !Array.isArray(found[0].field)) invalid();
    const {field, nested_type} = found[0];
    const fields = new Map();
    const names = new Set();
    for (const f of field) {
      if (!Number.isSafeInteger(object(f).number) || f.number <= 0 ||
          typeof f.name !== "string" || names.has(f.name) || fields.has(f.number)) invalid();
      fields.set(f.number, f);
      names.add(f.name);
    }
    messages.set(name, fields);
    return nested_type;
  }
  const list = visit(data.message_type, "TrackList");
  const track = visit(list, "Track");
  visit(list, "TrackListLinks");
  visit(track, "TrackLinks");
  visit(track, "TrackEmbedded");
  const differences = [];
  for (const [message, number, name, type, cardinality = "OPTIONAL"] of profile) {
    const field = messages.get(message).get(number);
    const reference = type.startsWith(".");
    if (field?.name !== name || field.label !== "LABEL_"+cardinality ||
        field.type !== "TYPE_"+(reference ? "MESSAGE" : type) ||
        field.type_name !== (reference ? type : undefined))
      differences.push(message+"."+name+" #"+number);
  }
  return {kind:"schema", count:profile.length, differences};
}

function address(value) {
  if (value === undefined) return false;
  if (typeof value !== "string") invalid();
  return !!value.trim();
}

function entry(raw) {
  const item = object(raw);
  if (item.isSelected !== undefined && typeof item.isSelected !== "boolean") invalid();
  const linked = address(optional(optional(item._links).bmx_track).href);
  const embedded = optional(item._embedded).bmx_track;
  const audio = optional(optional(embedded).audio);
  const streams = audio.streams === undefined ? [] : audio.streams;
  if (!Array.isArray(streams) || streams.length > 128) invalid();
  const streamFields = Number(address(audio.streamUrl)) +
    streams.filter(stream => address(object(stream).streamUrl)).length;
  return {embedded:!!embedded, linked, streamFields, selected:item.isSelected === true};
}

export function inspectBmx(text) {
  if (typeof text !== "string" || text.length > maxBytes || new TextEncoder().encode(text).length > maxBytes) invalid();
  const data = object(JSON.parse(text));
  // JSON.parse keeps the last duplicate key. Reject ambiguous samples,
  // including escaped aliases, before counting selected tracks.
  const stack = [];
  for (const [token] of text.matchAll(/"(?:\\.|[^"\\])*"\s*:?|[{}[\]]/g)) {
    if (token === "{" || token === "[") {
      if (stack.length > 16) invalid();
      stack.push(new Set());
    } else if (token === "}" || token === "]") stack.pop();
    else if (token.endsWith(":")) {
      const key = JSON.parse(token.slice(0,-1));
      if (stack.at(-1).has(key)) invalid();
      stack.at(-1).add(key);
    }
  }
  if (data.message_type !== undefined && data.tracks === undefined) return schema(data);
  if (data.message_type !== undefined || !Array.isArray(data.tracks) || data.tracks.length > 500) invalid();
  const tracks = data.tracks.map(entry);
  const links = optional(data._links);
  const pages = ["first","prev","next","last"].filter(key => address(optional(links[key]).href));
  const timeout = optional(data.restrictions).inactivityTimeout;
  if (timeout !== undefined && (!Number.isSafeInteger(timeout) || timeout < 0)) invalid();
  return {
    kind:"fixture", tracks, pages, timeout, error: data.error !== undefined && !!object(data.error),
    selected: tracks.filter(row => row.selected).length,
    missing: tracks.filter(row => !row.embedded && !row.linked).length,
  };
}

export function bmxLab(anchor) {
  localDescriptor(anchor, {
    id:"bmx-tracklist", accept:".json,application/json", maxBytes, inspect:inspectBmx, display,
  });
}

function display({copy, node, summary, help, label, result, notice, failed, rows}) {
  summary.textContent = copy("BMX · Titelliste prüfen","BMX · Inspect a track list");
  help.textContent = copy(
    "Nur lokale Prüfung einer gespeicherten Titelliste oder eines dekodierten TrackList-Deskriptors. Kein Upload. Verweise werden nicht geöffnet, die Wiedergabe bleibt ungeprüft.",
    "Check a saved track list or decoded TrackList descriptor locally. No upload. Links stay unopened and playback is not tested.");
  label.textContent = copy("JSON auswählen (bis 256 KiB)","Select JSON (up to 256 KiB)");
  notice.textContent = failed ? copy("Liste oder Deskriptor nicht lesbar. Format und Größe prüfen.",
    "Cannot read this list or descriptor. Check format and size.") : "";
  if (!rows) return;
  const line = textContent => node(result, "p", {textContent});
  if (rows.kind === "schema") {
    notice.textContent = copy("Deskriptor: ","Descriptor: ")+(rows.count - rows.differences.length)+"/"+rows.count+
      copy(" Schlüsselfelder stimmen überein."," key fields match.");
    if (rows.differences.length) line(copy("Abweichung: ","Mismatch: ")+rows.differences.join(", "));
    return;
  }
  notice.textContent = copy("Titel: ","Tracks: ")+rows.tracks.length+
    copy(" · ausgewählt: "," · selected: ")+rows.selected+
    copy(" · ohne Titeldaten oder Verweis: "," · missing both track and link: ")+rows.missing;
  if (rows.error) line(copy("Die Liste enthält ein Fehlerobjekt.","The list contains an error object."));
  if (rows.selected > 1) line(copy("Auswahl mehrdeutig.","Ambiguous selection."));
  if (rows.timeout !== undefined) line("inactivityTimeout: "+rows.timeout);
  if (rows.pages.length) line(copy("Seitenverweise: ","Page links: ")+rows.pages.join(", "));
  const list = node(result,"ol");
  for (const track of rows.tracks) {
    const facts = [];
    if (track.embedded) facts.push(copy("Eingebettet","Embedded"));
    if (track.linked) facts.push(copy("Titelverweis","Track link"));
    if (!facts.length) facts.push(copy("Titeldaten und Verweis fehlen","Track and link missing"));
    if (track.embedded) facts.push(copy("Audio-Adressfelder: ","Audio address fields: ")+track.streamFields);
    if (track.selected) facts.push(copy("Ausgewählt","Selected"));
    node(list,"li",{textContent:facts.join(" · ")});
  }
}

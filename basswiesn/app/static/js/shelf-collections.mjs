import { seconds, shelfLimit } from "./shelf-library.mjs";

export const collectionsKey = "basswiesn.mediaShelf.collections.v1";
const invalid = () => { throw TypeError("INVALID_COLLECTIONS"); };

export function collectionName(value) {
  if (typeof value !== "string") invalid();
  const name = value.trim().normalize("NFC");
  if (!name || name.length > 60 || /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(name)) invalid();
  return name;
}

// A saved collection can suggest a position, never supply a playable resource.
// No arbitrary object from storage is assigned to the active player or UI.
export function readCollections(raw) {
  if (raw === null) return [];
  if (typeof raw !== "string" || raw.length > 65536) invalid();
  const records = JSON.parse(raw);
  if (!Array.isArray(records) || records.length > 25) invalid();
  const names = new Set();
  let total = 0;
  return records.map(record => {
    if (!Array.isArray(record) || record.length !== 4) invalid();
    const [name, kind, current, files] = record;
    if (collectionName(name) !== name || names.has(name.toLowerCase()) ||
        !["podcast","book"].includes(kind) || !Array.isArray(files)) invalid();
    names.add(name.toLowerCase());
    total += files.length;
    if (files.length > shelfLimit || total > 500) invalid();
    const keys = new Set();
    const entries = files.map(row => {
      if (!Array.isArray(row) || row.length !== 6) invalid();
      const [key,position,duration,done,rating,favorite] = row;
      if (typeof key !== "string" || !/^[0-9a-f]{32}$/.test(key) || keys.has(key) ||
          seconds(position) !== position || seconds(duration) !== duration ||
          (duration && position > duration) || (done && position) || typeof done !== "boolean" ||
          !Number.isInteger(rating) || rating < 0 || rating > 5 || typeof favorite !== "boolean") invalid();
      keys.add(key);
      return {key, position, duration, done, rating, favorite};
    });
    if (current !== null && !keys.has(current)) invalid();
    return {name, kind, current, entries};
  });
}

export function serializeCollections(records) {
  const raw = JSON.stringify(records.map(({name,kind,current,entries}) => [
    name, kind, current, entries.map(item => [
      item.key, seconds(item.position), seconds(item.duration), !!item.done, item.rating, item.favorite,
    ]),
  ]));
  readCollections(raw);
  return raw;
}

// Keep missing files as gaps. In particular, never attach the wrong episode
// because it happened to occupy the same position in the file chooser.
export function attachFiles(entries, incoming) {
  const selected = new Map(incoming.map(track => [track.key,track]));
  let matched = 0;
  for (const entry of entries) {
    const item = selected.get(entry.key);
    if (!item) continue;
    entry.file = item.file;
    entry.title = item.title;
    matched++;
  }
  return matched;
}

export function nextEntry(entries, current) {
  const last = entries.findIndex(item => item.key === current);
  if (last < 0) return entries.find(item => !item.done);
  return entries.slice(last).find(item => !item.done) ?? entries.find(item => !item.done);
}

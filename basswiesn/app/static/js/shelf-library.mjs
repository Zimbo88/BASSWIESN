// Browser-only shelf. An index label is not a file handle or a playback URL.
export const shelfLimit = 100;
export const formats = ".mp3,.m4a,.m4b,.wav,.flac,.ogg,.opus,.aac";
export const storageKey = "basswiesn.mediaShelf.v1";
const historyLimit = 500;

function knownAudio(name, data) {
  const ext = name.split(".").at(-1).toLowerCase();
  const tag = (start, str) => [...str].every((letter, i) => data[start+i] === letter.charCodeAt(0));
  switch (ext) {
    case "m4a":
    case "m4b": return tag(4, "ftyp");
    case "wav": return tag(0, "RIFF") && tag(8, "WAVE");
    case "flac": return tag(0, "fLaC");
    case "opus":
    case "ogg": return tag(0, "OggS");
    case "mp3":
    case "aac": return tag(0, "ID3") || (data[0] === 255 && (data[1] & 224) === 224);
    default: return false;
  }
}

// A resume hint only, never a proof of file identity or ownership. This
// lightweight checksum works on plain LAN HTTP where SubtleCrypto may be
// unavailable. Avoid reading large audiobooks in full or persisting names.
function sampleTag(bytes) {
  let tag = 2166136261;
  for (const byte of bytes) tag = Math.imul(tag ^ byte, 16777619);
  return (tag >>> 0).toString(16).padStart(8, "0");
}

export async function inspectFile(file) {
  if (!file.name || file.name.length > 255 || !Number.isSafeInteger(file.size) || file.size < 12)
    throw new TypeError("INVALID_AUDIO");
  const sample = async start => new Uint8Array(await file.slice(start, start + 4096).arrayBuffer());
  const head = await sample(0);
  if (!knownAudio(file.name, head)) throw new TypeError("INVALID_AUDIO");
  const middle = await sample(Math.floor(file.size / 2));
  const tail = await sample(Math.max(0, file.size - 4096));
  const identity = new TextEncoder().encode(file.name + ":" + file.size);
  const key = [identity, head, middle, tail].map(sampleTag).join("");
  return {file, key, title:file.name, position:0, rating:0, favorite:false};
}

export function seconds(value) {
  return Number.isFinite(value) && value >= 0 && value <= 31*86400 ? Math.floor(value) : 0;
}

export function clock(value) {
  const s = seconds(value);
  return [Math.floor(s/3600), Math.floor(s/60) % 60, s % 60]
    .map(part => String(part).padStart(2, "0")).join(":");
}

export function savedEntries(raw) {
  if (typeof raw !== "string" || raw.length > 32768) throw new TypeError("INVALID_BOOKMARKS");
  const rows = JSON.parse(raw);
  if (!Array.isArray(rows) || rows.length > historyLimit) throw new TypeError("INVALID_BOOKMARKS");
  const result = new Map();
  for (const row of rows) {
    if (!Array.isArray(row) || row.length !== 4 || typeof row[0] !== "string" ||
        !/^[0-9a-f]{32}$/.test(row[0]) || result.has(row[0]) || seconds(row[1]) !== row[1] ||
        !Number.isInteger(row[2]) || row[2]<0 || row[2]>5 || typeof row[3] !== "boolean")
      throw new TypeError("INVALID_BOOKMARKS");
    result.set(row[0],{position:row[1],rating:row[2],favorite:row[3]});
  }
  return result;
}

export function mergeBookmarks(tracks, prior) {
  const current = new Map(tracks.map(track => [track.key, {
    position:seconds(track.position), rating:track.rating, favorite:track.favorite,
  }]));
  for (const [key, position] of prior) {
    if (current.size >= historyLimit) break;
    if (!current.has(key)) current.set(key, position);
  }
  return current;
}

export function serializeBookmarks(bookmarks) {
  return JSON.stringify([...bookmarks].map(([key,{position,rating,favorite}]) => [key,position,rating,favorite]));
}

// A restored record can rank only explicitly reselected files. It can
// never reopen a file or introduce a new track on its own.
export function restoreOrder(tracks, prior) {
  const order = new Map([...prior.keys()].map((key, index) => [key, index]));
  for (const track of tracks) {
    const saved = prior.get(track.key);
    if (saved) {
      track.position = saved.position;
      track.rating = saved.rating;
      track.favorite = saved.favorite;
    }
  }
  return tracks.sort((a,b) => (order.get(a.key) ?? historyLimit) - (order.get(b.key) ?? historyLimit));
}

// Descriptor field projection only. Neither links nor an audio section can
// be derived from browser Files. A radio cannot fetch one of these rows.
export function bmxPreview(tracks, playing) {
  return {
    tracks:tracks.map(track => ({
      name:track.title,
      isSelected:track === playing,
      _embedded:{bmx_track:{name:track.title}},
    })),
  };
}

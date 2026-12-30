// Only lexical hints for local previews. No DNS, probing or playback permission.
export const sensitive = /password|passwd|secret|token|bearer|api[-_ ]?key|signature|auth|session|credential|private|[a-f0-9]{12,}|(?:[a-f0-9]{2}[- ]){5}[a-f0-9]{2}|[a-z0-9_]{28,}/i;
export const unsupported = /(?:^|[^a-z0-9])(?:hls\w*|dash|(?:aac)?e?ld|m3u8?|mpd|pls|m4s|ts|m2ts|mp4|cmfa|cmfv|seg(?:ments?)?|chunks?|parts?|flac|ogg|opus|wma|html?|js|xml)(?:[._-]?\d+)?(?:[^a-z0-9]|$)/i;
const formats = new Map([
  ["mp3", "MP3"], ["audio/mpeg", "MP3"], ["audio/mp3", "MP3"],
  ["aac", "AAC"], ["aac+", "AAC"], ["aacp", "AAC"], ["audio/aac", "AAC"],
  ["audio/x-aac", "AAC"], ["audio/aacp", "AAC"],
]);

export function audioFormat(value) {
  return typeof value === "string" ? formats.get(value.toLowerCase()) : undefined;
}

export function directAddress(value) {
  if (typeof value !== "string" || value.length > 1024 || sensitive.test(value)
      || unsupported.test(value) || /\/\.{1,2}(?:\/|$)/.test(value)
      || !/^https?:\/\/[a-z0-9.-]+(?::\d{1,5})?(?:\/[a-z0-9_./~-]*)?$/i.test(value)) return null;
  let url;
  try { url = new URL(value); } catch { return null; }
  if (!/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$/.test(url.hostname)
      || /(?:^|\.)(?:internal|localhost|local|localdomain|lan|home|arpa|fritz\.box)$/.test(url.hostname)
      || /(?:^|\.)(?:spotify|tunein|deezer|pandora)\.com$/.test(url.hostname)
      || url.port === "0") return null;
  return url;
}

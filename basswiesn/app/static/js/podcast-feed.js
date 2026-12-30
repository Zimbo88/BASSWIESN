// RSS preview, not a feed client. Only plain strings leave the detached XML
// document. An enclosure is a declaration, not evidence that a radio plays it.
import { audioFormat, directAddress, sensitive } from "./station-preview-policy.js";

export const MAX_FEED_BYTES = 256 * 1024;
const ITUNES = /^https?:\/\/www\.itunes\.com\/dtds\/podcast-1\.0\.dtd$/;
const reject = () => { throw new Error("Unsupported podcast feed"); };

// Bound markup *before* handing it to the browser. The browser remains the
// XML parser. No DTD/entity declarations, stylesheet instructions or active
// HTML/SVG namespaces, including names escaped with character references.
export function boundedFeed(value) {
  if (typeof value !== "string" || !value || value.length > MAX_FEED_BYTES
      || new TextEncoder().encode(value).length > MAX_FEED_BYTES) reject();
  const xml = value.replace(/^\uFEFF?(?:<\?xml\s+version=(["'])1\.0\1(?:\s+encoding=(["'])utf-8\2)?(?:\s+standalone=(["'])(?:yes|no)\3)?\s*\?>)?/i, "");
  const tag = /<(?:[^<>"']|"[^"<]*"|'[^'<]*')*>/y;
  let depth = 0, tokens = 0, cursor = 0;
  while ((cursor = xml.indexOf("<", cursor)) >= 0) {
    if (++tokens > 8192) reject();
    const until = xml.startsWith("<!--", cursor) ? "-->" : xml.startsWith("<![CDATA[", cursor) ? "]]>" : "";
    if (until) {
      cursor = xml.indexOf(until, cursor + 4);
      if (cursor < 0) reject();
      cursor += until.length;
      continue;
    }
    if ("!?".includes(xml[cursor + 1])) reject();
    tag.lastIndex = cursor;
    const token = tag.exec(xml)?.[0];
    if (!token || token.length > 4096) reject();
    if (token.includes("xmlns") && /&|www\.w3\.org\/(?:1999\/xhtml|2000\/svg|1998\/math|2001\/xinclude)/i.test(token)) reject();
    if (token.startsWith("</")) depth--;
    else if (!token.endsWith("/>")) depth++;
    if (depth < 0 || depth > 16) reject();
    cursor = tag.lastIndex;
  }
  if (depth || !xml.includes("<rss")) reject();
  return xml;
}

export function episodeAddress(raw, type) {
  const url = directAddress(raw);
  const format = audioFormat(type);
  const suffix = url && /\.(mp3|aacp?)$/i.exec(url.pathname);
  if (!suffix || !format || !/^audio\//i.test(type) || audioFormat(suffix[1]) !== format) return null;
  return { address: url.href, host: url.host, format };
}

export function episodeDuration(value) {
  if (!/^(?:\d{1,6}|\d{1,3}:[0-5]\d(?::[0-5]\d)?)$/.test(value)) return "";
  const seconds = value.split(":").reduce((sum, part) => sum * 60 + Number(part), 0);
  if (!seconds || seconds >= 100 * 3600) return "";
  const two = n => String(n).padStart(2, "0");
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60].map(two).join(":");
}

// Keep the calendar day stated by the publisher. A local timezone conversion
// could move an episode across midnight. Invalid optional metadata stays blank.
export function publicationDay(value) {
  const date = /^(?:(Mon|Tue|Wed|Thu|Fri|Sat|Sun), )?(\d{1,2}) ([A-Z][a-z]{2}) ([1-9]\d{3}) (?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)? (?:GMT|UTC|UT|[+-](?:[01]\d|2[0-3])[0-5]\d)$/.exec(value);
  if (!date) return "";
  const month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ").indexOf(date[3]);
  const day = new Date(Date.UTC(Number(date[4]), month, Number(date[2])));
  if (day.getUTCMonth() !== month || (date[1] && date[1] !== "Sun Mon Tue Wed Thu Fri Sat".split(" ")[day.getUTCDay()])) return "";
  return day.toISOString().slice(0, 10);
}

function children(parent, name, itunes = false) {
  return Array.from(parent.children).filter(el => el.localName === name
    && (itunes ? ITUNES.test(el.namespaceURI) : !el.namespaceURI));
}

function field(parent, name, itunes = false) {
  const matches = children(parent, name, itunes);
  if (matches.length !== 1 || matches[0].childElementCount) return "";
  const value = matches[0].textContent.trim().normalize("NFC");
  if (value.length > 160 || sensitive.test(value)
      || /[<>@]|\p{C}|:\/\/|(?:\d+\.){3}\d+/u.test(value)) return "";
  return value;
}

function numberField(item, name) {
  const value = field(item, name, true);
  return /^[1-9]\d{0,5}$/.test(value) ? value : "";
}

export function podcastFeed(value) {
  const xml = new DOMParser().parseFromString(boundedFeed(value), "application/xml");
  const root = xml.documentElement;
  if (xml.doctype || !root || root.namespaceURI || root.tagName !== "rss"
      || root.getAttribute("version") !== "2.0" || xml.querySelector("parsererror")) reject();
  const channels = children(root, "channel");
  if (channels.length !== 1) reject();
  const [channel] = channels;
  const items = children(channel, "item");
  if (!items.length || items.length > 100) reject();
  const episodes = [], seen = new Set();
  for (const item of items) {
    const title = field(item, "title");
    const attachments = children(item, "enclosure");
    if (!title || attachments.length !== 1) continue;
    const [file] = attachments;
    const source = episodeAddress(file.getAttribute("url"), file.getAttribute("type"));
    if (!source || seen.has(source.address)) continue;
    seen.add(source.address);
    episodes.push({
      ...source, title, day: publicationDay(field(item, "pubDate")),
      season: numberField(item, "season"), episode: numberField(item, "episode"),
      duration: episodeDuration(field(item, "duration", true)),
    });
  }
  return { title: field(channel, "title"), episodes, skipped: items.length - episodes.length };
}

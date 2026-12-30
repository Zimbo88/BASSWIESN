// A snapshot, not another playback monitor. The server decides freshness;
// this view never polls, starts playback or substitutes listening history.
import { roomCopy } from "./room-copy.mjs";

function node(tag, value = "", css = "") {
  const element = document.createElement(tag);
  element.textContent = value;
  if (css) element.className = css;
  return element;
}

function label(value) {
  if (typeof value !== "string" || /:\/\/|\b(?:\d{1,3}\.){3}\d{1,3}\b|::|(?:[\da-f]{1,4}:){7}/i.test(value)) return "";
  if (/\b[\da-f]{12}\b|(?:[\da-f]{2}[:-]){5}[\da-f]{2}/i.test(value)) return "";
  return value.trim().replace(/\s+/gu, " ");
}

const identity = value => typeof value === "string" ? value.trim().toUpperCase() : "";

// Count aliases too: an IPv4-mapped IPv6 address does not make a second radio.
function endpoint(value) {
  if (typeof value !== "string" || !/^[\da-f:.]+$/i.test(value)) return "";
  if (!value.includes(":") && !/^(?:\d{1,3}\.){3}\d{1,3}$/.test(value)) return "";
  try {
    const host = new URL("http://" + (value.includes(":") ? "[" + value + "]" : value)).hostname;
    const mapped = /^\[::ffff:([\da-f]+):([\da-f]+)\]$/i.exec(host);
    if (!mapped) return host;
    return mapped.slice(1).flatMap(word => [parseInt(word, 16) >> 8, parseInt(word, 16) & 255]).join(".");
  } catch {
    return "";
  }
}

function observation(card, snapshot, t, formatter) {
  const stamp = typeof snapshot?.observed_at === "string" ? new Date(snapshot.observed_at) : null;
  const valid = Number.isFinite(stamp?.getTime());
  const status = snapshot?.state === "STALE" ? "STALE"
    : valid && ["PLAYING", "STANDBY", "PAUSED", "STOPPED"].includes(snapshot.state) ? snapshot.state : "UNKNOWN";
  const row = node("div", "", "room-observation");
  card.dataset.playback = status;
  row.append(node("span", t[status]));
  if (valid) {
    const time = node("time", formatter.format(stamp));
    time.dateTime = stamp.toISOString();
    row.append(time);
  }
  card.append(row);
  if (status !== "PLAYING") return;
  const station = label(snapshot.station_name);
  const song = [label(snapshot.artist), label(snapshot.track)].filter(Boolean).join(" · ");
  if (station) card.append(node("strong", station, "room-station"));
  if (song) card.append(node("p", song));
}

export function renderRooms(host, devices, observations, language) {
  const previous = host.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
  const locale = Object.hasOwn(roomCopy, language) ? language : "en";
  const t = roomCopy[locale];
  const formatter = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short", hourCycle: "h23" });
  const rows = Array.isArray(observations) ? observations : [];
  const rooms = (Array.isArray(devices) ? devices : []).filter(Boolean).map(radio => ({
    radio, id: identity(radio.device_id), reported: identity(radio.radio_device_id),
    address: endpoint(radio.ip_address), name: label(radio.name),
  }));
  const grid = node("div", "", "easy-room-grid");
  for (const [index, room] of rooms.entries()) {
    const { radio, id, reported, name, address } = room;
    const matches = rows.filter(row => identity(row?.device_id) === id);
    const protectedRadio = radio.protected === true || radio.access_protected === true;
    const ambiguous = radio.protected !== false || (radio.access_protected ?? false) !== false ||
      !address || !id || !name || identity(name) === id || !/^[A-Za-z0-9_-]{1,128}$/.test(radio.device_id) ||
      (reported && reported !== id) || matches.length > 1 ||
      (matches.length === 1 && matches[0].device_id !== radio.device_id) || rooms.some(other =>
        other !== room && (other.id === id || other.reported === id || other.address === address ||
          identity(other.name) === identity(name)));
    const card = node("article", "", "panel");
    card.append(node("h3", name && identity(name) !== id ? name : "Radio " + (index + 1)));
    if (protectedRadio || ambiguous) {
      card.append(node("p", protectedRadio ? t.protected : t.unclear, "muted-copy"));
    } else if (!matches.length) {
      // Older/missing stats and omitted (e.g. newly protected) rooms do not
      // provide independent confirmation of this inventory entry.
      card.append(node("p", t.UNKNOWN, "muted-copy"));
    } else {
      observation(card, matches[0], t, formatter);
      const action = node("div", "", "room-action");
      const remote = node("a", t.remote, "command primary");
      remote.href = "/remote/" + encodeURIComponent(radio.device_id);
      remote.setAttribute("aria-label", t.remote + ": " + name);
      action.append(remote);
      card.append(action);
    }
    grid.append(card);
  }
  host.lang = locale;
  const heading = node("div", "", "room-hero");
  heading.append(node("span", "SoundTouch", "room-series"), node("h2", t.title),
    node("p", rooms.length ? t.help : t.empty));
  if (!rooms.length) {
    const setup = node("button", window.BasswiesnI18n?.catalogs?.[locale]?.setup || "Setup", "command primary");
    setup.type = "button";
    setup.dataset.viewJump = "setup";
    heading.append(setup);
  }
  host.replaceChildren(heading, grid);
  document.getElementById("service-heading").textContent = t.system;
  if (previous) [...grid.querySelectorAll("a")].find(link => link.getAttribute("href") === previous)?.focus({ preventScroll: true });
}

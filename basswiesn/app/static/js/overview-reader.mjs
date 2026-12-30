// Validate the parts the renderers rely on before assigning any rows. A 200
// with [null] must not interrupt a refresh after old selectors are visible.
const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
const deviceRow = row => typeof row.device_id === "string" && row.device_id.trim() !== "";
const namedRow = row => Number.isSafeInteger(row.id) && row.id > 0 && typeof row.name === "string";
const rowChecks = {
  "/api/keys": row => typeof row.key === "string" && row.key.trim() !== "" && typeof row.label === "string",
  "/api/play-history": row => (row.trigger == null || typeof row.trigger === "string")
    && (row.zone_member_ids == null || Array.isArray(row.zone_member_ids)),
  "/api/devices/status-badges": deviceRow,
  "/api/devices/health": deviceRow,
  "/api/devices/ui-capabilities": row => deviceRow(row) && record(row.features),
  "/api/stations": namedRow,
  "/api/multiroom/recent-stations": namedRow,
  "/api/schedules": row => namedRow(row) && Array.isArray(row.device_ids) && Array.isArray(row.multiroom_member_ids),
  "/api/multiroom/scenarios": row => namedRow(row) && Array.isArray(row.member_device_ids),
  "/api/preset-profiles": row => namedRow(row) && Array.isArray(row.slots),
  "/api/media-playlists": namedRow,
  "/api/reference-setups": namedRow,
};

function validRows(rows, check) {
  return Array.isArray(rows) && rows.every(row => record(row) && (!check || check(row)));
}

// Reserve sections when a refresh *starts*. A slow boot must not request or
// commit an older list after a focused refresh has already taken ownership.
export function createOverviewReader(getJson) {
  const active = new Map();

  function begin(section) {
    active.get(section)?.abort();
    const controller = new AbortController();
    active.set(section, controller);
    const { signal } = controller;
    let failed = false;

    async function read(path, valid, { live = false } = {}) {
      if (signal.aborted) return null;
      try {
        // A live inventory refresh also updates server-side observations.
        // Never cancel/replay it as if it were an ordinary catalogue GET.
        const value = await getJson(path, live ? {} : { signal });
        if (signal.aborted) return null;
        if (!valid(value)) throw new Error("INVALID_CATALOGUE");
        return value;
      } catch {
        if (!signal.aborted) failed = true;
        return null;
      }
    }

    const list = path => read(path, rows => validRows(rows, rowChecks[path]));
    return {
      current: () => !signal.aborted,
      complete: () => !signal.aborted && !failed,
      list,
      object: (path, check) => read(path, value => record(value) && (!check || check(value))),
      stations: () => list("/api/stations"),
      devices: live => read(live ? "/api/devices?live=true" : "/api/devices", rows =>
        validRows(rows, deviceRow), { live }),
    };
  }

  function beginOverview() {
    // Reserve all sections up front. The exact same set must contribute to
    // the final status, including optional panels queued late in the load.
    const names = ["overview", "devices", "stations", "features", "multiroom", "references", "schedules", "telemetry", "listening"];
    const sections = Object.fromEntries(names.map(name => [name, begin(name)]));
    const batch = Object.values(sections);
    function result(partial = false) {
      // Superseded batches own neither success nor failure notifications.
      if (!batch.every(read => read.current())) return null;
      return !partial && batch.every(read => read.complete());
    }
    return { sections, result };
  }

  function cancel() {
    for (const controller of active.values()) controller.abort();
    active.clear();
  }

  return { begin, beginOverview, cancel, readDevices, readTelemetry, readListening };
}

// Partial reports exist on older servers. Missing optional tables are fine;
// malformed tables must not break rendering or imply zero listening time.
function validStats(stats) {
  const rows = (items, check) => items === undefined || validRows(items, check);
  const names = item => (item.known_names == null || Array.isArray(item.known_names))
    && (item.known_ips == null || Array.isArray(item.known_ips));
  const keys = ["active", "by_device", "by_station", "yearly", "top_presets", "top_triggers", "room_observations"];
  if (!keys.every(key => rows(stats[key])) || !rows(stats.device_history?.linked, names)
      || !rows(stats.device_history?.removed, names)) return false;
  if (stats.listening === undefined) return true;
  const periods = stats.listening?.periods;
  const count = value => Number.isSafeInteger(value) && value >= 0;
  const bucket = row => count(row.seconds) && count(row.sessions);
  return record(periods) && Object.values(periods).every(period =>
    record(period) && bucket(period) && rows(period.by_device, bucket) && rows(period.by_station, bucket));
}

// Preset and timer actions refresh this pair independently of the rest of the
// dashboard. No half-old, half-new snapshot may win a race against startup.
export async function readListening(read) {
  const [playHistory, playStats] = await Promise.all([
    read.list("/api/play-history"), read.object("/api/stats/playback", validStats),
  ]);
  return read.current() ? { playHistory, playStats } : null;
}

// Commit a new inventory before optional diagnostic responses, especially
// if a familiar room is now protected. Never retain controls on a missing
// inventory, and never attach stale status badges to a newer device list.
export async function readDevices(read, live, inventory, diagnostics) {
  const devices = await read.devices(live);
  if (!read.current()) return;
  inventory(devices);
  const [statuses, capabilities, health, comparison] = devices ? await Promise.all([
    read.list("/api/devices/status-badges"),
    read.list("/api/devices/ui-capabilities"),
    read.list("/api/devices/health"),
    read.object("/api/devices/live-comparison", value => validRows(value.devices,
      row => deviceRow(row) && record(row.endpoint_counts) && record(row.captures))),
  ]) : [];
  if (!read.current()) return;
  diagnostics({
    deviceStatuses: statuses ?? [],
    deviceCapabilities: capabilities ?? [],
    deviceHealth: health ?? [],
    liveComparison: comparison ?? null,
  });
}

export async function readTelemetry(read, range) {
  const [telemetry, telemetrySummary, telemetryAnalysis, emulationGaps] = await Promise.all([
    read.list("/api/telemetry"),
    read.object("/api/telemetry/summary"),
    read.object(`/api/diagnostics/telemetry/summary?range=${encodeURIComponent(range)}`),
    read.object("/api/diagnostics/emulation-gaps"),
  ]);
  return { telemetry: telemetry ?? [], telemetrySummary, telemetryAnalysis, emulationGaps };
}

/** Cached health projections, bound to one target and one request generation.
 * No discovery, probes or writes. Aborting a stale GET is only an optimization:
 * the generation/identity check also rejects transports that ignore abort.
 */
export { renderRadioSummary } from "./radio-health.mjs";

const endpoints = [
  ["summary", "/api/health/center/latest", {}],
  ["playback", "playback-health", {}],
  ["provider", "provider-health", { providers: [] }],
  ["metadata", "metadata", { stale: true }],
  ["artwork", "artwork", { public_url: "/static/bmx-icons/orion/monochrome.svg" }],
  ["restrictions", "restrictions", { restrictions: [] }],
  ["reporting", "reporting", { providers: [] }],
  ["airplay", "airplay-readiness", { label: "UNKNOWN" }],
  ["timeline", "diagnostics/timeline?limit=100", { items: [] }],
  ["clock", "metadata/clock", { enabled: false, mode: "MISSING_TITLE", interval_seconds: 60 }],
];

const listFields = {
  provider: "providers", reporting: "providers", restrictions: "restrictions", timeline: "items",
};
const isRecord = value => Boolean(value && typeof value === "object" && !Array.isArray(value));

function validHealth(key, value, deviceId) {
  if (!isRecord(value) || ("device_id" in value && value.device_id !== deviceId)) return false;
  const field = listFields[key];
  // Only an explicit empty list confirms that no entries were returned.
  return !field || (Array.isArray(value[field]) && value[field].every(row =>
    isRecord(row) && (!("device_id" in row) || row.device_id === deviceId)));
}

export function emptyHealth(deviceId) {
  return { deviceId, loading: Boolean(deviceId),
    ...Object.fromEntries(endpoints.map(([key]) => [key, null])) };
}

export function createHealthReader({ getJson, selectedDeviceId, commit }) {
  let generation = 0;
  let controller;
  function cancel() {
    generation += 1;
    controller?.abort();
  }
  async function load(deviceId) {
    cancel();
    const epoch = generation;
    controller = new AbortController();
    const { signal } = controller;
    const current = () => !signal.aborted && epoch === generation && selectedDeviceId() === deviceId;
    if (!current()) return;
    commit(emptyHealth(deviceId));
    if (!deviceId) return;
    const base = `/api/devices/${encodeURIComponent(deviceId)}/`;
    const values = await Promise.all(endpoints.map(async ([key, suffix, fallback]) => {
      try {
        let value = await getJson(suffix.startsWith("/") ? suffix : base + suffix, { signal });
        if (key === "summary") {
          // This projection lists all radios; retain only the selected radio.
          const matches = Array.isArray(value?.radios)
            ? value.radios.filter(row => row?.device_id === deviceId) : [];
          value = matches.length === 1 ? matches[0] : null;
        }
        if (!validHealth(key, value, deviceId)) throw new Error("HEALTH_RESPONSE_INVALID");
        return [key, value];
      } catch {
        return [key, { ...fallback, state: "ERROR", error: "HEALTH_READ_UNAVAILABLE" }];
      }
    }));
    if (current()) commit({ deviceId, loading: false, ...Object.fromEntries(values) });
  }
  return { load, cancel };
}

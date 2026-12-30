// Listener health, optional browser previews and the (potentially expensive)
// local system check are different observations. No radio probe belongs here.
const confirmed = value => typeof value === "boolean" ? value : null;
const severity = value => ["green", "yellow", "red"].includes(value);

function systemReport(value) {
  if (!severity(value?.status) || !Array.isArray(value.checks) || !value.checks.length) return null;
  if (!value.checks.every(check => typeof check?.name === "string" && severity(check.status)
    && typeof check.message === "string")) return null;
  // The endpoint reports the worst individual status. An inconsistent
  // response must not put a green badge above a failed check.
  const worst = value.checks.some(check => check.status === "red") ? "red"
    : value.checks.some(check => check.status === "yellow") ? "yellow" : "green";
  return value.status === worst ? value : null;
}

function requestHistory(value) {
  return Array.isArray(value) && value.every(row => typeof row?.method === "string"
    && typeof row.path === "string") ? value : null;
}

function registry(value) {
  return Array.isArray(value?.bmx_services) ? value : null;
}

// Lifecycle cancellation releases the slot immediately, even for transports
// that ignore AbortSignal. Their eventual settlement cannot unlock a later read.
function observation(read, busy) {
  let active;
  function run({ passive = false } = {}) {
    // A user refresh supersedes a timer, but never the other way round.
    if (active?.passive && !passive) cancel();
    if (active) return active.promise;
    const flight = { controller: new AbortController(), passive };
    active = flight;
    busy(true);
    flight.promise = read(flight.controller, passive).finally(() => {
      if (active === flight) {
        active = undefined;
        busy(false);
      }
    });
    return flight.promise;
  }
  function cancel() {
    if (!active) return;
    active.controller.abort();
    active = undefined;
    busy(false);
  }
  return { run, cancel, busy: () => Boolean(active) };
}

export function createDashboardHealth({ getJson, postJson, serviceUrls, view }) {
  const system = observation(readSystem, view.systemBusy);
  const services = observation(readServices, view.servicesBusy);

  async function readSystem({ signal }) {
    let report = null;
    try { report = systemReport(await getJson("/api/system/healthcheck", { signal })); }
    catch { /* An unavailable report is not evidence that a component failed. */ }
    if (!signal.aborted) view.system(report);
  }

  async function reportServiceStatus(service, online, reason = "") {
    try {
      await postJson("/api/setup/wizard/service-status", { service, online, reason: String(reason).slice(0, 300) });
    } catch { /* A missing log receipt cannot change health or justify a retry. */ }
  }

  function readServices(controller, passive) {
    const { signal } = controller;
    let result = null;
    // Bound the entire read to less than one polling period. A hung optional
    // preview must not undo the already verified listener status.
    let timer;
    const interrupted = new Promise(resolve => {
      signal.addEventListener("abort", () => resolve(null), { once: true });
      timer = setTimeout(() => {
        if (result === null) view.services(null, null);
        view.preview(null, null, false);
        resolve(result ?? false);
        controller.abort();
      }, 15_000);
    });
    return Promise.race([observe(), interrupted]).finally(() => clearTimeout(timer));

    async function observe() {
      let health;
      try { health = await getJson("/api/system/service-health", { signal }); }
      catch { /* Clear stale badges but allow startup and unrelated panels to finish. */ }
      if (signal.aborted) return null;
      const cloud = confirmed(health?.cloud?.online);
      const debug = confirmed(health?.debug?.online);
      view.services(cloud, debug);
      result = cloud !== null && debug !== null;
      if (!passive) {
        if (cloud !== null) void reportServiceStatus("cloud", cloud, health.cloud.error || "");
        if (debug !== null) void reportServiceStatus("debug", debug, health.debug.error || "");
      }
      await readPreview(signal, health, cloud, debug);
      return signal.aborted ? null : result;
    }
  }

  async function readPreview(signal, health, cloud, debug) {
    // Unknown or authenticated routing must never fall back to another origin.
    const noStore = { cache: "no-store", signal };
    let catalogue = null;
    let requests = null;
    let debugLinkFailed = false;
    if (cloud || debug) {
      if (health.session_preview === true) {
        let preview;
        try { preview = await getJson("/api/system/service-preview", noStore); }
        catch { /* Session previews are optional, not liveness probes. */ }
        if (cloud) catalogue = registry(preview?.registry);
        if (debug) requests = requestHistory(preview?.requests);
      } else if (health.session_preview === false) {
        const urls = serviceUrls();
        if (cloud) {
          try {
            await getJson(`${urls.cloud}/about`, noStore);
            if (signal.aborted) return null;
            catalogue = registry(await getJson(`${urls.cloud}/bmx/registry/v1/services`, noStore));
          } catch { /* The other listener may still have usable observations. */ }
        }
        if (signal.aborted) return null;
        if (debug) {
          try {
            await getJson(`${urls.debug}/`, noStore);
            if (signal.aborted) return null;
            requests = requestHistory(await getJson(`${urls.debug}/requests`, noStore));
          } catch { /* A failed browser link does not imply a failed service. */ }
          debugLinkFailed = requests === null;
        }
      }
    }
    if (signal.aborted) return null;
    view.preview(catalogue, requests, debugLinkFailed);
  }

  return {
    // Duplicate button presses must not make unrelated navigation wait for
    // a slow database count. Global refreshes do share the service result.
    refreshSystemHealth: () => system.busy() ? undefined : system.run(),
    refreshServiceStatus: services.run,
    cancelServiceStatus: services.cancel,
    cancel() {
      if (system.busy()) {
        system.cancel();
        // BFCache restores the old DOM. Replace the pending message without
        // starting another check or discarding an already completed report.
        view.system(null);
      }
      services.cancel();
    },
  };
}

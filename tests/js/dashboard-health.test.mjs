import test from "node:test";
import assert from "node:assert/strict";
import { createDashboardHealth } from "../../basswiesn/app/static/js/dashboard-health.mjs";

const service = "/api/system/service-health";
const preview = "/api/system/service-preview";
const system = "/api/system/healthcheck";
const log = "/api/setup/wizard/service-status";
const live = { cloud: { online: true }, debug: { online: true } };
const catalogue = { bmx_services: [] };
const report = { status: "yellow", checks: [{ name: "test", status: "yellow", message: "Notice" }] };

function harness(respond) {
  const reads = [], writes = [], output = [];
  const callbacks = ["systemBusy", "system", "servicesBusy", "services", "preview"];
  const view = Object.fromEntries(callbacks.map(name => [name, (...args) => output.push([name, ...args])]));
  const monitor = createDashboardHealth({
    getJson: (path, options) => {
      reads.push({ path, ...options });
      return respond(path);
    },
    postJson: async (path, body) => {
      writes.push({ path, ...body });
      throw new Error("recording unavailable");
    },
    serviceUrls: () => ({ cloud: "cloud", debug: "debug" }),
    view,
  });
  return { monitor, reads, writes, output };
}

test("a service failure does not preserve old badges or fabricate offline reports", async () => {
  const { monitor, output, writes } = harness(() => { throw new Error("offline"); });
  assert.equal(await monitor.refreshServiceStatus(), false);
  assert.deepEqual(output, [
    ["servicesBusy", true], ["services", null, null], ["preview", null, null, false], ["servicesBusy", false],
  ]);
  assert.deepEqual(writes, []);
});

test("an invalid observation cannot truthify a string or generate a log retry", async () => {
  const { monitor, output, writes, reads } = harness(() => ({
    cloud: { online: "false" }, debug: { online: false, error: "n".repeat(780) },
  }));
  assert.equal(await monitor.refreshServiceStatus(), false);
  assert.deepEqual(output[1], ["services", null, false]);
  assert.deepEqual(writes, [{ path: log, service: "debug", online: false, reason: "n".repeat(300) }]);
  assert.deepEqual(reads.map(item => item.path), [service]);
});

test("admin preview failure or unconfirmed routing never contacts the other listeners", async () => {
  for (const flag of [true, "false", null, undefined]) {
    const { monitor, output, reads } = harness(path => {
      if (path === service) return { ...live, session_preview: flag };
      throw new Error("unavailable");
    });
    await monitor.refreshServiceStatus();
    assert.deepEqual(reads.map(item => item.path), flag === true ? [service, preview] : [service]);
    assert.deepEqual(output[1], ["services", true, true]);
    assert.deepEqual(output[2], ["preview", null, null, false]);
  }
});

test("direct listener checks distinguish empty history from failure and retain independent data", async () => {
  for (const failed of ["cloud", "debug", null]) {
    const { monitor, output, writes, reads } = harness(path => {
      if (path === service) return { ...live, session_preview: false };
      if (failed && path.startsWith(failed)) throw new Error("failed link");
      if (path.endsWith("/requests")) return [];
      if (path.endsWith("/services")) return catalogue;
      return {};
    });
    assert.equal(await monitor.refreshServiceStatus(), true);
    assert.deepEqual(reads.map(item => item.path), [
      service, "cloud/about", ...failed === "cloud" ? [] : ["cloud/bmx/registry/v1/services"],
      "debug/", ...failed === "debug" ? [] : ["debug/requests"],
    ]);
    assert.ok(reads.slice(1).every(item => item.cache === "no-store" && item.signal === reads[0].signal));
    assert.deepEqual(output[2], ["preview", failed === "cloud" ? null : catalogue,
      failed === "debug" ? null : [], failed === "debug"]);
    assert.equal(writes.length, 2);
  }
});

test("a delayed non-cancellable preview cannot publish or unlock the next observation", async () => {
  const pending = [];
  const { monitor, reads, output, writes } = harness(path => {
    if (path === service) return { ...live, session_preview: false };
    if (path === "cloud/about") return new Promise(resolve => pending.push(resolve));
    return path === "debug/requests" ? [] : catalogue;
  });
  const first = monitor.refreshServiceStatus();
  assert.equal(monitor.refreshServiceStatus(), first);
  await Promise.resolve();
  assert.equal(pending.length, 1);
  monitor.cancel();
  assert.ok(reads[1].signal.aborted);
  const latest = monitor.refreshServiceStatus();
  await Promise.resolve();
  const count = output.length;
  pending[0]();
  assert.equal(await first, null);
  assert.equal(monitor.refreshServiceStatus(), latest);
  assert.equal(output.length, count);
  assert.deepEqual(reads.map(item => item.path), [service, "cloud/about", service, "cloud/about"]);
  pending[1]();
  assert.equal(await latest, true);
  assert.equal(writes.length, 4);
  assert.deepEqual(output.slice(-2), [["preview", catalogue, [], false], ["servicesBusy", false]]);
});

test("pagehide leaves a cancelled check ready for a manual retry, not a permanent spinner", async () => {
  let release;
  const { monitor, output, reads, writes } = harness(() => new Promise(resolve => { release = resolve; }));
  const pending = monitor.refreshSystemHealth();
  monitor.cancel();
  monitor.cancel(); // beforeunload and pagehide can both fire.
  assert.ok(reads[0].signal.aborted);
  release(report);
  await pending;
  assert.deepEqual(output, [["systemBusy", true], ["systemBusy", false], ["system", null]]);
  assert.deepEqual(reads.map(item => item.path), [system]);
  assert.deepEqual(writes, []);
});

test("a pending historical count neither blocks the listeners nor replaces a newer report", async () => {
  let release;
  const { monitor, output, reads } = harness(path => {
    if (path === service) return { cloud: { online: false }, debug: { online: false } };
    return release ? report : new Promise(resolve => { release = resolve; });
  });
  const first = monitor.refreshSystemHealth();
  assert.equal(monitor.refreshSystemHealth(), undefined);
  assert.equal(await monitor.refreshServiceStatus(), true);
  monitor.cancel();
  assert.ok(reads[0].signal.aborted);
  await monitor.refreshSystemHealth();
  const count = output.length;
  release({ ...report, status: "green" });
  await first;
  monitor.cancel(); // A completed check remains visible after back navigation.
  assert.equal(output.length, count);
  assert.deepEqual(reads.map(item => item.path), [system, service, system]);
  assert.deepEqual(output.slice(-2), [["system", report], ["systemBusy", false]]);
});

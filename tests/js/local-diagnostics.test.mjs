import test from "node:test";
import assert from "node:assert/strict";
import { createLocalDiagnostics, labStatusCards } from "../../basswiesn/app/static/js/local-diagnostics.mjs";

test("the LAB view is independent of the optional diagnostics switch", () => {
  const en = (_de, text) => text;
  assert.deepEqual(labStatusCards({enabled:false, ui_lab_active:true}, en),
    [["LAB view", "Active"], ["Optional diagnostics", "Disabled"]]);
  assert.deepEqual(labStatusCards({enabled:true, ui_lab_active:false}, en),
    [["LAB view", "Disabled"], ["Optional diagnostics", "Active"]]);
  assert.deepEqual(labStatusCards({enabled:true}, en)[0], ["LAB view", "Unknown"]);
  assert.deepEqual(labStatusCards(null, en).map(([,value]) => value), ["Unknown", "Unknown"]);
});

function harness(read, post = async () => ({devices: []})) {
  const calls = [], writes = [], overviews = [], media = [];
  const diagnostics = createLocalDiagnostics({
    getJson: async url => { calls.push(url); return read(url); },
    postJson: async (url, body) => { writes.push([url, body]); return post(url); },
    renderOverview: value => overviews.push(value),
    renderMedia: value => media.push(value),
    renderEvents: () => assert.fail("events require a user action"),
    showToast: () => {},
  });
  return {diagnostics, calls, writes, overviews, media};
}

test("initial LAB status is read-only and shares a single media snapshot across both views", async () => {
  const {diagnostics, calls, writes, overviews, media} = harness(url => {
    if (url === "/api/webhooks") throw Error("offline");
    return {url};
  });
  assert.equal(calls.length, 0);
  await diagnostics.loadInitial();
  assert.deepEqual(writes, []);
  assert.equal(calls.some(url => url.includes("discovery")), false);
  assert.equal(calls.filter(url => url === "/api/media/library/status").length, 1);
  assert.equal(media.length, 1);
  assert.equal(overviews[0].media, media[0]);
  assert.match(overviews[0].webhooks.error, /offline/);
  assert.equal(overviews[0].health.url, "/api/health/center/latest");
});

test("a late startup read cannot replace explicit discovery results or a newer media refresh", async () => {
  let finish;
  const slow = new Promise(resolve => { finish = resolve; });
  let first = true;
  const {diagnostics, writes, overviews, media} = harness(url => {
    if (first && url === "/api/media/library/status") {
      first = false;
      return slow;
    }
    return {current: true};
  });
  const initial = diagnostics.loadInitial();
  await diagnostics.refreshMedia();
  await diagnostics.runSsdpTest();
  finish({current: false});
  await initial;
  assert.deepEqual(writes, [["/api/discovery/ssdp", {}]]);
  assert.deepEqual(media, [{current: true}]);
  assert.equal(overviews.length, 1);
  assert.deepEqual(overviews[0].ssdp, {devices: []});
});

test("the order of clicks, not POST response order, determines the current diagnostic", async () => {
  let finish;
  const slow = new Promise(resolve => { finish = resolve; });
  const {diagnostics, writes, overviews, media} = harness(
    () => ({available: true}),
    url => url.endsWith("/ssdp") ? slow : {status: "complete"},
  );
  const discovery = diagnostics.runSsdpTest();
  await diagnostics.runHealthcheck();
  await diagnostics.loadInitial();
  finish({devices: []});
  await discovery;
  assert.deepEqual(writes, [["/api/discovery/ssdp", {}], ["/api/health/center", {}]]);
  assert.equal(overviews.length, 1);
  assert.equal(overviews[0].healthRun.status, "complete");
  assert.equal(media.length, 1);
});

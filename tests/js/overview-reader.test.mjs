import test from "node:test";
import assert from "node:assert/strict";
import { createOverviewReader, readDevices, readTelemetry } from "../../basswiesn/app/static/js/overview-reader.mjs";

test("the full overview reserves and counts each section, including optional ones", async () => {
  const { begin, beginOverview } = createOverviewReader(async () => null);
  for (const section of ["overview", "devices", "stations", "features", "multiroom", "references", "schedules", "telemetry", "listening"]) {
    const first = begin(section);
    const batch = beginOverview();
    assert.equal(first.current(), false, section);
    assert.equal(batch.result(), true);
    assert.equal(batch.result(true), false, "local rendering failure");
    await batch.sections[section].list("/api/test");
    assert.equal(batch.result(), false, section);
    begin(section);
    assert.equal(batch.result(), null, "superseded batches must not publish messages");
  }
});

test("action statistics supersede slow startup without losing an unrelated section", async () => {
  let release;
  const { begin, beginOverview, readListening } = createOverviewReader(path => {
    if (path === "/api/play-history") return [{station_name: release ? "new" : "old"}];
    return release ? {active: []} : new Promise(resolve => { release = resolve; });
  });
  const batch = beginOverview();
  const old = readListening(batch.sections.listening);
  const latest = await readListening(begin("listening"));
  release({active: [{device_id: "old"}]});
  assert.equal(await old, null);
  assert.deepEqual(latest, {playHistory: [{station_name: "new"}], playStats: {active: []}});
  assert.ok(batch.sections.devices.current());
  assert.equal(batch.result(), null);
});

test("missing and malformed listening reports stay distinct from successful empty observations", async () => {
  for (const [history, stats, expected] of [
    [[], {active: []}, {playHistory: [], playStats: {active: []}}],
    [[{zone_member_ids:"A,B"}], {}, {playHistory: null, playStats: {}}],
    [[{trigger: 3}], {yearly: [null]}, {playHistory: null, playStats: null}],
    [[], {device_history: {linked: [{known_names: "Room"}]}}, {playHistory: [], playStats: null}],
    [[], {listening: {periods: {today: {sessions: 2, seconds: 4, by_station: [{}]}}}}, {playHistory: [], playStats: null}],
  ]) {
    const { begin, readListening } = createOverviewReader(path => path === "/api/play-history" ? history : stats);
    const read = begin("listening");
    assert.deepEqual(await readListening(read), expected);
    assert.equal(read.complete(), expected.playHistory !== null && expected.playStats !== null);
  }
});

test("a replacement batch or page exit invalidates every pending section without initiating reads", () => {
  let calls = 0;
  const { beginOverview, cancel } = createOverviewReader(() => { calls++; });
  const first = beginOverview();
  const latest = beginOverview();
  assert.ok(Object.values(first.sections).every(read => !read.current()));
  assert.equal(first.result(), null);
  assert.equal(latest.result(), true);
  cancel();
  assert.ok(Object.values(latest.sections).every(read => !read.current()));
  assert.equal(latest.result(), null);
  assert.equal(calls, 0);
});

test("a focused read supersedes only its section, including sections queued by startup", async () => {
  const calls = [];
  const { begin } = createOverviewReader(async path => { calls.push(path); return []; });
  const queued = begin("stations");
  const schedule = begin("schedules");
  const stations = begin("stations");
  assert.equal(await queued.stations(), null);
  assert.equal(queued.current(), false);
  assert.deepEqual(await schedule.list("/api/schedules"), []);
  assert.deepEqual(await stations.stations(), []);
  assert.deepEqual(calls, ["/api/schedules", "/api/stations"]);
  assert.equal(stations.complete(), true);
});

test("HTTP failure and invalid values are not an empty catalogue", async () => {
  for (const result of [null, {}, false, [null], [{id:"1",name:"Room"}], [{id:12}], Error("obsolete")]) {
    const read = createOverviewReader(async () => {
      if (result instanceof Error) throw result;
      return result;
    }).begin("stations");
    assert.equal(await read.stations(), null);
    assert.equal(read.complete(), false);
    assert.equal(read.current(), true);
  }
});

test("late replies cannot commit even when the network transport ignores cancellation", async () => {
  let release, sent;
  const { begin } = createOverviewReader((_url, {signal}) => {
    sent = signal;
    return new Promise(resolve => { release = resolve; });
  });
  const first = begin("stations");
  const request = first.stations();
  begin("stations");
  assert.equal(sent.aborted, true);
  release([{id: 14, name: "Old"}]);
  assert.equal(await request, null);
  assert.equal(first.complete(), false);
});

test("bad list rows are not committed as usable data, even on a 200 response", async () => {
  for (const [path, row] of [
    ["/api/keys", null], ["/api/media-types", 42], ["/api/settings/catalog", []],
    ["/api/keys", {key: 1, label: "Play"}], ["/api/keys", {key: " ", label: "Empty key"}],
    ["/api/schedules", {id: 1, name: "Alarm", device_ids: "not-an-array"}],
    ["/api/devices/status-badges", {device_id: ""}], ["/api/devices/health", {device_id: 1}],
    ["/api/devices/ui-capabilities", {device_id: "A", features: []}],
  ]) {
    const read = createOverviewReader(async () => [row]).begin("test");
    assert.equal(await read.list(path), null, path);
    assert.equal(read.complete(), false);
  }
});

test("malformed nested comparison data stays separate from valid device health", async () => {
  const { begin } = createOverviewReader(async path => {
    if (path === "/api/devices/live-comparison") return {devices: [{device_id: "A"}]};
    if (path === "/api/devices/ui-capabilities") return [];
    return [{device_id: "A"}];
  });
  const read = begin("devices");
  let facts;
  await readDevices(read, false, () => {}, data => { facts = data; });
  assert.equal(read.complete(), false);
  assert.equal(facts.liveComparison, null);
  assert.deepEqual(facts.deviceHealth, [{device_id: "A"}]);
});

test("a live inventory request is not cancelled or replayed; a late answer cannot restore links", async () => {
  let release;
  const calls = [];
  const {begin} = createOverviewReader(async (path, {signal}) => {
    calls.push([path, signal]);
    return new Promise(resolve => { release = resolve; });
  });
  const committed = [];
  const request = readDevices(begin("devices"), true, v => committed.push(v), v => committed.push(v));
  begin("devices");
  release([{device_id:"A", protected:false}]);
  await request;
  assert.deepEqual(calls, [["/api/devices?live=true", undefined]]);
  assert.deepEqual(committed, []);
});

test("inventory protection is applied immediately; interrupted diagnostics cannot overwrite a later refresh", async () => {
  let release;
  const {begin} = createOverviewReader(async path => {
    if (path === "/api/devices") return [{device_id:"A", protected:true}];
    if (path.endsWith("status-badges")) return new Promise(resolve => {release = resolve;});
    return [];
  });
  const saved = [];
  let arrived;
  const committed = new Promise(resolve => { arrived = resolve; });
  const request = readDevices(begin("devices"), false, v => {saved.push(v); arrived();}, v => saved.push(v));
  await committed;
  begin("devices");
  release([]);
  await request;
  assert.deepEqual(saved, [[{device_id:"A", protected:true}]]);
});

test("unknown inventory clears actionable data without probing; optional failures stay local", async () => {
  const calls = [];
  const {begin} = createOverviewReader(async path => {
    calls.push(path);
    if (path.startsWith("/api/diagnostics/telemetry/summary?range=")) return {count:3};
    throw new Error("offline");
  });
  const devices = begin("devices");
  const facts = [];
  await readDevices(devices, false, v => facts.push(v), v => facts.push(v));
  assert.deepEqual(calls, ["/api/devices"]);
  assert.equal(devices.complete(), false);
  assert.deepEqual(facts, [null, {deviceHealth:[],deviceStatuses:[],deviceCapabilities:[],liveComparison:null}]);
  const diagnostics = begin("telemetry");
  const snapshot = await readTelemetry(diagnostics, "1h&x");
  assert.equal(diagnostics.complete(), false);
  assert.deepEqual(snapshot.telemetryAnalysis, {count:3});
  assert.ok(calls.includes("/api/diagnostics/telemetry/summary?range=1h%26x"));
});

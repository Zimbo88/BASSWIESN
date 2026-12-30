import assert from "node:assert/strict";
import test from "node:test";
import { createControlState, checkedCommand, watchRemoteChanges, matchesZonePreview, verifiedZone } from "../../basswiesn/app/static/js/control-state.mjs";

test("the preview requires the selected radios, including volume observations, not the previous group", () => {
  const plan = { master_device_id: "A", member_device_ids: ["B"], read_volumes: true,
    set_start_volumes: false, start_volumes: {}, preserve_volumes: true, latency_mode: "SYNC_TO_ZONE" };
  const response = { ...plan, dry_run: true, blocked: false, protected_devices: [], master: "A", members: ["B"],
    current_volumes: [{ device_id: "B", volume: null }, { device_id: "A", volume: 0 }] };
  assert.equal(matchesZonePreview(plan, response), true);
  for (const change of [{ current_volumes: [{device_id: "A"}, {device_id: "A"}] }, { master: "B" },
    { members: ["B", "A"] }, { latency_mode: "SYNC_TO_ROOM" }, { protected_devices: ["B"] }]) {
    assert.equal(matchesZonePreview(plan, { ...response, ...change }), false);
  }
});

test("a normalized volume after grouping only satisfies the individual pre-join contract", () => {
  const plan = { master_device_id: "A", member_device_ids: ["B"], volume: 2, preserve_volumes: false,
    set_start_volumes: true, start_volumes: { A: 0, B: 2 }, latency_mode: "SYNC_TO_ZONE" };
  const response = { ...plan, dry_run: false, automatic_volume_action: "SET_INDIVIDUAL_START_VOLUMES_BEFORE_ZONE",
    verification: ["A", "B"].map(id => ({ device_id: id, ok: true, zone_ok: true, volume: 3,
      zone: { master_device_id: "A" }, start_volume_verified_before_zone: true })) };
  assert.equal(verifiedZone(plan, response), true);
  response.verification[1].start_volume_verified_before_zone = false;
  assert.equal(verifiedZone(plan, response), false);
  const common = { set_start_volumes: false, start_volumes: {}, automatic_volume_action: "SET_REQUESTED_VOLUME" };
  assert.equal(verifiedZone({ ...plan, ...common }, { ...response, ...common }), false);
  response.verification.forEach(row => { row.volume = 2; });
  assert.equal(verifiedZone({ ...plan, ...common }, { ...response, ...common }), true);
});

const snapshot = (id = "A", volume = 23) => ({ device_id: id, volume, verified: true });
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
function fixture(read = async id => snapshot(id)) {
  const state = { target: "A", protected: false, events: [], reads: [] };
  const controller = createControlState({
    selectedDeviceId: () => state.target,
    allowed: () => !state.protected,
    readState: (id, options) => { state.reads.push({ id, ...options }); return read(id, options); },
    commit: event => state.events.push(event),
  });
  return { state, controller };
}

test("constructing and invalidating the UI never discovers or contacts a radio", () => {
  const { controller, state } = fixture();
  controller.invalidate();
  assert.deepEqual(state.reads, []);
  assert.deepEqual(state.events, []);
});

test("explicit read is identity-bound and does not manufacture a sent command", async () => {
  const { controller, state } = fixture();
  assert.equal((await controller.run("A")).kind, "read");
  assert.equal(state.reads.length, 1);
  assert.equal(state.events[0].readback.volume, 23);
});

test("preserving the level also detects changes between receipt and independent readback", async () => {
  const { controller } = fixture();
  const result = await controller.run("A", async () => ({
    device_id:"A", ok:true, verified:true, dry_run:false, smart_volume:{final:1},
  }));
  assert.equal(result.kind, "diverged");
  assert.equal(result.readback.volume, 23);
});

test("safe playback needs the actual start level, not just an accepted key", async () => {
  const command = {key: "PRESET_1", exact: 0};
  const receipt = {key: command.key, device_id:"A", status:"VERIFIED", ok:true, dry_run:false,
    verified:true, confirmed_volume:0, readback:{volume:0}};
  for (const change of [{confirmed_volume:null}, {confirmed_volume:false}, {readback:{}}, {readback:{volume:42}}]) {
    assert.throws(() => checkedCommand("A", {...receipt, ...change}, command));
  }
  const {controller} = fixture(async () => snapshot("A", 42));
  const outcome = await controller.run("A", async id => checkedCommand(id, receipt, command));
  assert.equal(outcome.kind, "diverged");
  assert.equal(controller.blocked("A"), true);
  // Switching to standby isn't an audio start: no exact volume is expected.
  const off = {...receipt, key:"POWER", readback_active:false, confirmed_volume:null, readback:{}};
  assert.equal(checkedCommand("A", off, {key:"POWER", exact:0}).verified, true);
});

test("an explicit audio lock differs from a lost reply and allows stopping the radio", async () => {
  const {controller} = fixture();
  const locked = {device_id:"A", code:"audio_safety_locked", status:"BLOCKED", reconciliation_required:false};
  const outcome = await controller.run("A", async () => { throw {status:409, payload:{detail:locked}}; });
  assert.equal(outcome.kind, "audio_locked");
  assert.equal(controller.blocked("A"), false);
  const wrong = await controller.run("A", async () => {
    throw {status:409, detail:{detail:{...locked, device_id:"B"}}};
  });
  assert.equal(wrong.kind, "uncertain");
  assert.equal(controller.blocked("A"), true);
});

test("remote: no radio read for an exact DLNA preflight refusal, no bypass on mismatch", async () => {
  const reason = {device_id:"A", station_id:7, status:"BLOCKED", code:"DLNA_DISABLED",
    radio_contacted:false, reconciliation_required:false};
  for (const code of ["DLNA_DISABLED", "DLNA_LAB_REQUIRED", "DLNA_REIMPORT_REQUIRED", "DLNA_AUDIO_PROFILE_UNAVAILABLE", "DLNA_MODE_REQUIRED"]) {
    const {controller, state} = fixture();
    const action = async () => { throw {status:409, detail:{detail:{...reason, code}}}; };
    const outcome = await controller.run("A", action, {station:"7"});
    assert.deepEqual(outcome, {kind:"dlna_blocked", deviceId:"A", code});
    assert.deepEqual(state.events, [outcome]);
    assert.equal(state.reads.length, 0);
    assert.equal(controller.blocked("A"), false);
  }
  for (const [change, status = 409, expected = {station:"7"}] of [
    [{device_id:"B"}], [{station_id:9}], [{status:"DIVERGED"}], [{radio_contacted:true}],
    [{radio_contacted:undefined}], [{reconciliation_required:true}], [{code:"UNRELATED"}],
    [{}, 502], [{}, 409, {key:"PLAY"}],
  ]) {
    const {controller, state} = fixture();
    const action = async () => { throw {status, detail:{detail:{...reason, ...change}}}; };
    assert.equal((await controller.run("A", action, expected)).kind, "uncertain");
    assert.equal(state.reads.length, 1);
    assert.equal(controller.blocked("A"), true);
  }
});

test("only a matching preflight rejection releases the evening limit barrier", async () => {
  for (const prefix of ["KEY", "STATION"]) {
    const wake = {device_id:"A", status:"BLOCKED", code:prefix+"_CEILING_WAKE_UNSAFE", reconciliation_required:false};
    const excursion = {device_id:"A", status:"DIVERGED", code:prefix+"_CEILING_EXCEEDED", reconciliation_required:true};
    for (const [status, detail, kind] of [
      [409, wake, "ceiling_wake"],
      [502, excursion, "ceiling_exceeded"],
      [409, {...wake, device_id:"B"}, "uncertain"],
      [409, {...wake, reconciliation_required:true}, "uncertain"],
      [502, {...excursion, device_id:"B"}, "uncertain"],
      [409, excursion, "uncertain"],
    ]) {
      const {controller} = fixture();
      const outcome = await controller.run("A", async () => { throw {status, payload:{detail}}; });
      assert.equal(outcome.kind, kind);
      assert.equal(controller.blocked("A"), kind !== "ceiling_wake");
    }
  }
});

test("command is attempted once, then an actual observation is shown", async () => {
  let writes = 0;
  const { controller, state } = fixture();
  const outcome = await controller.run("A", async id => { writes++; return { device_id: id }; });
  assert.equal(outcome.kind, "observed");
  assert.equal(writes, 1);
  assert.equal(state.reads.length, 1);
  assert.equal(controller.blocked("A"), false);
});

test("lost POST reply triggers GET only and requires an explicit reload before more writes", async () => {
  let writes = 0;
  const { controller, state } = fixture();
  const write = async () => { writes++; throw new Error("reply lost"); };
  assert.equal((await controller.run("A", write)).kind, "uncertain");
  assert.equal(state.events[0].readback.volume, 23);
  assert.equal(controller.blocked("A"), true);
  assert.equal((await controller.run("A", write)).kind, "blocked");
  assert.equal(writes, 1);
  assert.equal(state.reads.length, 1);
  assert.equal((await controller.run("A")).kind, "read");
  assert.equal(controller.blocked("A"), false);
  assert.equal(writes, 1);
});

test("undefined rejection is still an uncertain write", async () => {
  const { controller } = fixture();
  const outcome = await controller.run("A", async () => Promise.reject(undefined));
  assert.equal(outcome.kind, "uncertain");
  assert.equal(controller.blocked("A"), true);
});

for (const receipt of [null, undefined, [], "OK", { device_id: "B" }, { verified: false },
  { verified: "true" }, { verified: null }, { dry_run: true }, { dry_run: "false" }, { ok: false }]) {
  test(`unsafe command receipt ${JSON.stringify(receipt)} cannot become success`, async () => {
    const { controller, state } = fixture();
    assert.equal((await controller.run("A", async () => receipt)).kind, "uncertain");
    assert.equal(state.reads.length, 1);
    assert.equal(controller.blocked("A"), true);
  });
}

for (const response of [null, {}, snapshot("B"), { ...snapshot(), verified: false }, { ...snapshot(), muted: "false" },
  snapshot("A", -1), snapshot("A", 101), snapshot("A", "23"), snapshot("A", 2.5)]) {
  test(`invalid readback ${JSON.stringify(response)} leaves the write barrier in place`, async () => {
    const { controller } = fixture(async () => response);
    assert.equal((await controller.run("A", async () => ({}))).kind, "readback_failed");
    assert.equal(controller.blocked("A"), true);
    assert.equal((await controller.run("A")).kind, "read_failed");
    assert.equal(controller.blocked("A"), true);
  });
}

test("readback timeout does not replay the write or release uncertainty", async () => {
  let writes = 0;
  const { controller, state } = fixture(async () => { throw new Error("timeout"); });
  assert.equal((await controller.run("A", async () => { writes++; })).kind, "readback_failed");
  assert.equal((await controller.run("A")).kind, "read_failed");
  assert.equal((await controller.run("A", async () => { writes++; })).kind, "blocked");
  assert.equal(writes, 1);
  assert.equal(state.reads.length, 2);
});

test("in-flight command serializes subsequent clicks and is never cancelled", async () => {
  const pending = deferred();
  const { controller, state } = fixture();
  let writes = 0;
  const first = controller.run("A", id => { assert.equal(id, "A"); writes++; return pending.promise; });
  assert.equal((await controller.run("A", async () => { writes++; })).kind, "skipped");
  controller.invalidate();
  pending.resolve({});
  assert.equal((await first).kind, "stale");
  assert.equal(writes, 1);
  assert.equal(state.reads.length, 0);
  assert.equal(controller.blocked("A"), true);
  await controller.run("A");
  assert.equal(controller.blocked("A"), false);
});

test("A to B to A cannot resurrect a stale response even if GET ignores abort", async () => {
  const pending = deferred();
  const { controller, state } = fixture(() => pending.promise);
  const first = controller.run("A");
  state.target = "B";
  controller.invalidate();
  state.target = "A";
  controller.invalidate();
  pending.resolve(snapshot());
  assert.equal((await first).kind, "stale");
  assert.equal(state.reads[0].signal.aborted, true);
  assert.equal(state.events.length, 0);
});

test("changed selection without an event cannot receive another device's result", async () => {
  const pending = deferred();
  const { controller, state } = fixture(() => pending.promise);
  const first = controller.run("A");
  state.target = "B";
  pending.resolve(snapshot());
  assert.equal((await first).kind, "stale");
  assert.equal(state.events.length, 0);
});

test("protected or absent targets never invoke the write or read port", async () => {
  const { controller, state } = fixture();
  let writes = 0;
  const write = async () => { writes++; };
  assert.equal((await controller.run("", write)).kind, "skipped");
  assert.equal((await controller.run("B", write)).kind, "skipped");
  state.protected = true;
  assert.equal((await controller.run("A", write)).kind, "skipped");
  assert.equal(writes, 0);
  assert.equal(state.reads.length, 0);
});

test("protection changes while a command is pending prevent a new read", async () => {
  const pending = deferred();
  const { controller, state } = fixture();
  const first = controller.run("A", () => pending.promise);
  state.protected = true;
  pending.resolve({});
  assert.equal((await first).kind, "stale");
  assert.equal(state.reads.length, 0);
  assert.equal(controller.blocked("A"), true);
});

test("uncertainty is per device; reading another radio cannot clear it", async () => {
  const { controller, state } = fixture();
  await controller.run("A", async () => { throw new Error("lost reply"); });
  state.target = "B";
  controller.invalidate();
  assert.equal((await controller.run("B")).kind, "read");
  assert.equal(controller.blocked("B"), false);
  assert.equal(controller.blocked("A"), true);
});

test("page departure handles GET rejection without an unhandled error or stale commit", async () => {
  const pending = deferred();
  const { controller, state } = fixture(() => pending.promise);
  const first = controller.run("A");
  controller.invalidate();
  pending.reject(new Error("page departed"));
  assert.equal((await first).kind, "stale");
  assert.equal(state.events.length, 0);
});

const receipt = { device_id: "A", dry_run: false, ok: true, status: "VERIFIED", verified: true };
test("the two remotes accept the same strict command contracts, including zero", () => {
  const key = { ...receipt, key: "POWER" };
  assert.equal(checkedCommand("A", key, { key: "POWER" }).verified, true);
  const station = { ...receipt, station_id: 2 };
  assert.equal(checkedCommand("A", station, { station: "2" }).verified, true);
  const zero = checkedCommand("A", { ...receipt, verified: 0 }, { volume: 0 });
  assert.equal(zero.verified, true);
  assert.equal(zero.verified_value, 0);
  for (const invalid of [null, {}, receipt, { ...key, dry_run: true }, { ...key, ok: false },
    { ...key, verified: false }, { ...key, device_id: "B" }, { ...key, status: "PENDING_READBACK" },
    { ...key, reconciliation_required: true }]) {
    assert.throws(() => checkedCommand("A", invalid, { key: "POWER" }));
  }
  assert.throws(() => checkedCommand("A", key, { key: "PLAY_PAUSE" }));
  assert.throws(() => checkedCommand("A", station, { station: "1" }));
  assert.throws(() => checkedCommand("A", { ...receipt, verified: 10 }, { volume: 11 }));
  assert.throws(() => checkedCommand("A", { ...receipt, verified: 101 }, { volume: 101 }));
});

test("an accepted volume receipt cannot override a different fresh observation", async () => {
  const { controller, state } = fixture();
  const send = async () => checkedCommand("A", { ...receipt, verified: 24 }, { volume: 24 });
  const result = await controller.run("A", send);
  assert.equal(result.kind, "diverged");
  assert.equal(result.readback.volume, 23);
  assert.equal(controller.blocked("A"), true);
  assert.equal((await controller.run("A", send)).kind, "blocked");
  assert.equal(state.reads.length, 1);
});

test("a conflicting mute readback at the same level blocks further writes without replay", async () => {
  for (const key of ["MUTE", "PRESET_1"]) {
    for (const muted of [false, true]) {
      const { controller, state } = fixture(async () => ({ ...snapshot(), muted }));
      let writes = 0;
      const send = async id => {
        writes++;
        return checkedCommand(id, { ...receipt, key, smart_volume: { final: 23, final_muted: !muted } }, { key });
      };
      const result = await controller.run("A", send);
      assert.equal(result.kind, "diverged");
      assert.equal(result.readback.muted, muted);
      assert.equal((await controller.run("A", send)).kind, "blocked");
      assert.equal((await controller.run("A")).kind, "read");
      assert.equal(controller.blocked("A"), false);
      assert.equal(writes, 1);
      assert.equal(state.reads.length, 2);
    }
  }
});

test("unknown mute cannot confirm a toggle, but a legacy volume reading remains usable", async () => {
  for (const muted of [null, undefined, true, false]) {
    const { controller } = fixture(async () => ({ ...snapshot(), muted }));
    const send = key => async id => checkedCommand(id, {
      ...receipt, key, smart_volume: { final: 23, final_muted: muted ?? false },
    }, { key });
    assert.equal((await controller.run("A", send("MUTE"))).kind, muted == null ? "uncertain" : "observed");
    assert.equal(controller.blocked("A"), muted == null);
    assert.equal((await controller.run("A")).kind, "read");
    assert.equal((await controller.run("A", send("PRESET_1"))).kind, "observed");
    assert.equal(controller.blocked("A"), false);
  }
});

test("a fresh mute reading alone cannot confirm a toggle without a matching receipt", async () => {
  const { controller } = fixture(async () => ({ ...snapshot(), muted: false }));
  const toggle = { ...receipt, key: "MUTE" };
  assert.equal((await controller.run("A", async () => toggle)).kind, "uncertain");
  assert.equal((await controller.run("A")).kind, "read");
  const station = { ...receipt, station_id: 1, readback: { volume: 23, muted: true } };
  assert.equal((await controller.run("A", async () => station)).kind, "diverged");
});

test("a peer can only invalidate a local observation, not inject one or start a read", async () => {
  const events = [], peers = [], reads = [];
  let selected = "A";
  const controller = createControlState({
    selectedDeviceId: () => selected, allowed: () => true,
    readState: async id => { reads.push(id); return snapshot(id); },
    commit: outcome => events.push(outcome),
    watch: (id, changed) => {
      const peer = { id, changed, notices: 0, closed: false,
        announce() { this.notices++; }, close() { this.closed = true; } };
      peers.push(peer);
      return peer;
    },
  });
  await controller.run("A");
  peers[0].changed(snapshot("A", 99));
  assert.deepEqual(events.at(-1), { kind: "external", deviceId: "A" });
  assert.equal(controller.blocked("A"), true);
  assert.equal(peers[0].notices, 0);
  let posts = 0;
  const write = async () => { posts++; return receipt; };
  await controller.run("A", write);
  assert.deepEqual(reads, ["A"]);
  assert.equal(posts, 0);
  await controller.run("A");
  await controller.run("A", write);
  assert.equal(posts, 1);
  assert.equal(peers[0].notices, 2);
  controller.invalidate();
  assert.equal(peers[0].closed, true);
  selected = "B";
  await controller.run("B");
  peers[0].changed();
  assert.equal(events.at(-1).kind, "read");
  assert.equal(controller.blocked("B"), false);
  assert.deepEqual(reads, ["A", "A", "A", "B"]);
});

test("a concurrent peer change cannot be cleared by a late read, even during a local write", async () => {
  for (const writing of [false, true]) {
    let invalidate, reads = 0, writes = 0;
    const pending = deferred(), outcomes = [];
    const controller = createControlState({
      selectedDeviceId: () => "A", allowed: () => true,
      readState: () => { reads++; return pending.promise; },
      commit: event => outcomes.push(event),
      watch: (_, changed) => {
        invalidate = changed;
        return { announce() {}, close() {} };
      },
    });
    const result = controller.run("A", writing ? async () => { writes++; return receipt; } : undefined);
    invalidate();
    pending.resolve(snapshot());
    assert.equal((await result).kind, "external");
    assert.deepEqual(outcomes, [{kind: "external", deviceId: "A"}]);
    assert.equal(controller.blocked("A"), true);
    assert.equal(reads, 1);
    assert.equal(writes, Number(writing));
  }
});

test("peer transport sends a fixed invalidation only and is optional", () => {
  const messages = [];
  let changed = 0;
  class Channel {
    constructor(name) { this.name = name; Channel.latest = this; }
    postMessage(data) { messages.push(data); }
    close() { this.closed = true; }
  }
  const listener = watchRemoteChanges("A", () => changed++, Channel);
  listener.announce();
  assert.deepEqual(messages, ["invalidate"]);
  Channel.latest.onmessage({ data: snapshot("A", 100) });
  assert.equal(changed, 0);
  Channel.latest.onmessage({ data: "invalidate" });
  assert.equal(changed, 1);
  listener.close();
  assert.equal(Channel.latest.closed, true);
  assert.equal(watchRemoteChanges("A", () => {}, null), undefined);
});

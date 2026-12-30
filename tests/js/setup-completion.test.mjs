import assert from "node:assert/strict";
import test from "node:test";
import {setupChecks, setupStage} from "../../basswiesn/app/static/js/setup-completion.mjs";

const en = (_de, english) => english;
test("a verified reboot is not the final checkpoint", () => {
  assert.equal(setupStage("PRESENTATION_PREFLIGHT"), "backup");
  assert.equal(setupStage("PRESENTATION_CONFIGURED"), "route");
  assert.equal(setupStage("PRESENTATION_RUNTIME_VERIFIED"), "verify");
  assert.equal(setupStage("ORIGINAL_VERIFIED"), "verify");
  assert.equal(setupStage("VERIFIED", false), "verify");
  assert.equal(setupStage("VERIFIED", true), "done");
  assert.equal(setupStage("UNKNOWN_FUTURE_STATE", true), undefined);
  assert.equal(setupStage("FAILED", true), null);
});

const de = german => german;
const target = {host:"192.0.2.10", ports:{web:8080, cloud:1516, debug:1517}};
const job = {
  status:"completed", target_server:target,
  plan:{dry_run:false, options:{presentation_mode:"normal", pair_account:true, playback_test:false},
    radio_defaults:{language:"de", clockDisplay:true}},
};
const radio = {
  device_id:"ROOM-A", state:"VERIFIED", routing_status:"active",
  evidence:{
    device_id:"ROOM-A", model:"SoundTouch 30", verified:true, reachable:true, route_verified:true,
    target, account_paired:true, routing_restored_after_pairing:true, radio_defaults_verified:true, routing_write_started:true,
    presets_readable:true, presets_validated:true, count:0, presets_sha256:"a".repeat(64), playback_test:"not_requested",
  },
};

test("applied defaults come from the job, not the current browser language", () => {
  const result = setupChecks(job, radio, en);
  assert.equal(result.verified, true);
  assert.deepEqual(result.open, []);
  assert.ok(result.confirmed.includes("Language (DE)"));
  assert.ok(result.confirmed.includes("Standby clock on"));
  assert.match(result.confirmed.join(), /192\.0\.2\.10:1516/);
  assert.deepEqual(result.notes, ["No patch requested"]);
  const ten = {...radio, evidence:{...radio.evidence, model:"SoundTouch 10"}};
  const withoutClock = setupChecks(job, ten, de);
  assert.doesNotMatch(withoutClock.confirmed.join(), /Uhr/);
  assert.deepEqual(withoutClock.notes, ["Keine Uhr · kein Display"]);
});

test("unpaired radios still need fresh routing evidence after reboot", () => {
  const withoutPairing = structuredClone(job);
  withoutPairing.plan.options.pair_account = false;
  const row = {...radio, evidence:{...radio.evidence, account_paired:false, routing_restored_after_pairing:false}};
  assert.equal(setupChecks(withoutPairing, row, en).verified, false);
  row.evidence.routing_verified_after_reboot = true;
  assert.equal(setupChecks(withoutPairing, row, en).verified, true);
  assert.equal(setupChecks(job, row, en).verified, false);
});

test("completion uses each radio's recorded selection, not the group mode", () => {
  const mixed = structuredClone(job);
  const plan = {"ROOM-A":[], "ROOM-B":["bootlogo"]};
  Object.assign(mixed.plan.options, {presentation_by_device:plan, presentation_mode:"patched"});
  const unchanged = structuredClone(radio);
  Object.assign(unchanged.evidence, {presentation_required:[], presentation_mode:"normal"});
  assert.equal(setupChecks(mixed, unchanged, en).verified, true);
  const logo = structuredClone(radio);
  logo.device_id = "ROOM-B";
  Object.assign(logo.evidence, {device_id:"ROOM-B", presentation_required:["bootlogo"],
    presentation_mode:"patched", presentation_verified:true, presentation_preferences_verified:true});
  const result = setupChecks(mixed, logo, en);
  assert.equal(result.verified, true);
  assert.ok(result.confirmed.includes("Boot logo"));
  for (const field of ["presentation_mode", "presentation_required"]) {
    const incomplete = structuredClone(logo);
    delete incomplete.evidence[field];
    assert.equal(setupChecks(mixed, incomplete, en).verified, false);
  }
  logo.evidence.presentation_required = ["display"];
  const mismatch = setupChecks(mixed, logo, en);
  assert.equal(mismatch.verified, false);
  assert.ok(!mismatch.confirmed.includes("Boot logo"));
  delete mixed.plan.options.presentation_by_device["ROOM-A"];
  assert.equal(setupChecks(mixed, unchanged, en).verified, false);
});

test("legacy patch jobs mean both files, never a partial install or a radio without a display", () => {
  const legacy = structuredClone(job);
  legacy.plan.options.presentation_mode = "patched";
  const check = changes => setupChecks(legacy, {...radio, evidence:{...radio.evidence,
    presentation_preferences_verified:true, presentation_verified:true, ...changes}}, en);
  assert.equal(check({}).verified, true);
  const pair = {presentation_mode:"patched", presentation_required:["display", "bootlogo"]};
  assert.equal(check(pair).verified, true);
  for (const change of [{presentation_required:["display"]}, {presentation_required:["bootlogo"]},
    {presentation_required:null}, {presentation_mode:"normal"}, {model:"SoundTouch 10"},
    {model:"SoundTouch 10", presentation_verified:false}]) {
    const result = check(change);
    assert.equal(result.verified, false);
    assert.ok(result.open.includes("Patch selection not confirmed"));
    assert.ok(!result.confirmed.includes("Display and boot logo files"));
    assert.ok(!result.notes.includes("Check the display on the radio"));
  }
});

test("legacy normal jobs accept missing patch fields but not conflicting evidence", () => {
  const check = changes => setupChecks(job, {...radio, evidence:{...radio.evidence,...changes}}, en);
  assert.equal(check({presentation_mode:"normal", presentation_required:[]}).verified, true);
  for (const change of [{presentation_mode:"patched"}, {presentation_required:["display"]}]) {
    const result = check(change);
    assert.equal(result.verified, false);
    assert.ok(result.open.includes("Patch selection not confirmed"));
    assert.ok(!result.notes.includes("No patch requested"));
  }
});

test("only structurally validated preset readback counts, including an empty list", () => {
  for (const change of [{presets_validated:undefined}, {presets_readable:false},
    {presets_validated:"true"}, {count:"0"}, {count:-1}, {count:7}, {presets_sha256:"invalid"}]) {
    const result = setupChecks(job, {...radio, evidence:{...radio.evidence,...change}}, en);
    assert.ok(result.open.includes("Presets readable"));
    assert.equal(result.verified, false);
  }
});

test("pre-reboot routing, another target or an accepted command are not final proof", () => {
  for (const change of [
    {target:{...target, host:"192.0.2.123"}},
    {target:{...target, ports:{...target.ports, debug:9999}}},
    {route_verified:"true"}, {routing_restored_after_pairing:undefined}, {account_paired:false},
  ]) {
    const result = setupChecks(job, {...radio, evidence:{...radio.evidence,...change}}, en);
    assert.ok(result.open.includes("Server settings after reboot"));
    assert.doesNotMatch(result.confirmed.join(), /Server settings/);
  }
});

test("a partial failure keeps individual checks separate from the display and sound", () => {
  const patched = structuredClone(job);
  patched.status = "partial_failure";
  patched.plan.options = {...job.plan.options, presentation_mode:"patched", playback_test:true};
  const failed = {...radio, state:"FAILED", evidence:{...radio.evidence,
    verified:false, presentation_verified:true, presentation_preferences_verified:false,
    playback_ready:true, volume_verified:1, audible_at_volume_one:true}};
  const result = setupChecks(patched, failed, en);
  assert.ok(result.open.includes("Language") && result.open.includes("Standby clock on"));
  assert.ok(result.confirmed.includes("Display and boot logo files"));
  assert.ok(result.open.includes("Playback state"));
  assert.equal(result.verified, false);
  assert.doesNotMatch(result.confirmed.join(), /audible/i);
  assert.deepEqual(result.notes, ["Check the display on the radio"]);
});

test("technical playback, an initially muted radio and actual hearing are distinct", () => {
  const playbackJob = structuredClone(job);
  playbackJob.plan.options.playback_test = true;
  const playback = {...radio.evidence, playback_test:"passed", playback_ready:true,
    station:"Example Station", source_volume_changed_while_muted:false, volume_verified:1, muted_during_select:true,
    muted_before:false, unmuted_at_volume_one:true, audible_at_volume_one:null, stopped:true, standby:true};
  const check = changes => setupChecks(playbackJob, {...radio, evidence:{...playback, ...changes}}, en);
  const playing = check({});
  assert.equal(playing.verified, true);
  assert.ok(playing.confirmed.includes("Playback state"));
  assert.match(playing.notes.join(), /check the sound/i);
  const muted = check({muted_before:true, unmuted_at_volume_one:false});
  assert.equal(muted.verified, true);
  assert.match(muted.notes.join(), /stayed muted/i);
  for (const change of [{muted_before:true}, {unmuted_at_volume_one:false}, {muted_during_select:0},
    {station:" "}, {source_volume_changed_while_muted:true},
    {volume_verified:"1"}, {stopped:null}, {standby:"true"}, {audible_at_volume_one:true}, {playback_ready:1}]) {
    assert.equal(check(change).verified, false);
    assert.ok(check(change).open.includes("Playback state"));
  }
});

test("dry runs, missing evidence and a different identity never confirm any device state", () => {
  for (const change of [{dry_run:true}, {dry_run:undefined}, {options:{...job.plan.options, simulation:true}}]) {
    assert.deepEqual(setupChecks({...job, plan:{...job.plan, ...change}}, radio, en).confirmed, []);
  }
  for (const evidence of [undefined, {...radio.evidence, device_id:"ROOM-B"},
    {...radio.evidence, presentation_evidence:"SIMULATED_NOT_HARDWARE"}]) {
    assert.deepEqual(setupChecks(job, {...radio, evidence}, en).confirmed, []);
  }
});

test("display restoration and limited routing rollback do not inherit setup success", () => {
  const restore = structuredClone(job);
  restore.plan.options.presentation_mode = "original";
  const result = setupChecks(restore, {...radio, evidence:{...radio.evidence, original_verified:true}}, en);
  assert.deepEqual(result.confirmed, ["Original display and boot logo"]);
  assert.deepEqual(result.open, ["Storage cleanup"]);
  const partial = {...job, status:"rollback_limited"};
  const recovered = {...radio, state:"ROLLED_BACK", recovery_status:"ROUTING_ROLLBACK_VERIFIED_PERSISTENCE_OPEN",
    evidence:{...radio.evidence, rollback:{preflight_verified:true, rolled_back:true,
      routing_readback:true, fully_restored:false}}};
  const limited = setupChecks(partial, recovered, en);
  assert.deepEqual(limited.confirmed, ["Saved server settings at restore"]);
  assert.equal(limited.verified, false);
  assert.match(limited.notes.join(), /Persistence is unverified/);
  assert.deepEqual(setupChecks(partial, radio, en).confirmed, []);
});

test("a legacy 'no write' without a verified preflight never clears a missing backup", () => {
  const restore = {...job, status:"rollback_limited"};
  const row = {...radio, state:"ROLLBACK_NOT_REQUIRED", recovery_status:"NO_ROUTING_WRITE"};
  const undo = {rollback_scope:"NO_ROUTING_WRITE", preflight_verified:true, rolled_back:false,
    route_changed:false, routing_readback:false, fully_restored:false};
  const check = (change, state = row.state, started = false) => setupChecks(restore, {...row, state,
    evidence:{device_id:row.device_id, routing_write_started:started, rollback:{...undo, ...change}}}, en);
  const skipped = check({});
  assert.match(skipped.notes.join(), /No routing change/);
  assert.equal(skipped.verified, false);
  for (const result of [check({preflight_verified:undefined}), check({route_changed:true}), check({}, row.state, true),
    check({routing_readback:true}), check({rolled_back:true}, "ROLLED_BACK")]) {
    assert.doesNotMatch(result.notes.join(), /No routing change/);
    assert.ok(result.open.length);
    assert.equal(result.verified, false);
  }
});

test("a successful restore needs a verified backup and matching readback, not just status flags", () => {
  const restore = {...job, status:"rolled_back"};
  const undo = {rolled_back:true, routing_readback:true, preflight_verified:true, fully_restored:true};
  const check = change => setupChecks(restore, {...radio, state:"ROLLED_BACK", recovery_status:"ROLLED_BACK",
    evidence:{device_id:radio.device_id, routing_write_started:true, rollback:{...undo, ...change}}}, en);
  assert.equal(check({}).verified, true);
  for (const change of [{preflight_verified:false}, {fully_restored:false}, {routing_readback:"true"},
    {rollback_scope:"NO_ROUTING_WRITE"}, {rolled_back:false}, {persistence_validation:"OPEN_AFTER_LATER_REBOOT"}]) {
    assert.equal(check(change).verified, false);
  }
});

test("manual review names the conflict instead of blaming a verified backup", () => {
  for (const [last_error, message] of [
    ["ROLLBACK_DEVICE_MISMATCH", "Radio identity not confirmed"],
    ["ROLLBACK_ROUTING_DIVERGED", "Server settings changed"],
    ["ROLLBACK_CHECKSUM_MISMATCH", "Backup not verified"],
  ]) {
    const result = setupChecks({...job, status:"rollback_failed"},
      {...radio, state:"FAILED", recovery_status:"ROLLBACK_REVIEW_REQUIRED", last_error}, en);
    assert.equal(result.verified, false);
    assert.deepEqual(result.confirmed, []);
    assert.ok(result.open[0].startsWith(message));
  }
});

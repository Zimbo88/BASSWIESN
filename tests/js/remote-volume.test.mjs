import test from "node:test";
import assert from "node:assert/strict";
import { decodeStart, volumeRequest, startsPlayback, smartVolumeNote } from "../../basswiesn/app/static/js/remote-volume.mjs";

test("a muted wake excursion is a hint, not a claim about audible volume", () => {
  const observation = {before:43, before_muted:false, requested:0, activation:10, activation_muted:true,
    final:0, final_muted:false, woke:true, matches_wake_threshold:true};
  const result = {device_id:"A", status:"VERIFIED", ok:true, dry_run:false, verified:true, smart_volume:observation};
  const outcome = {deviceId:"A", result, readback:{device_id:"A", verified:true, volume:0, muted:false}};
  const note = smartVolumeNote(outcome, false);
  assert.match(note, /Before 43 % · Requested 0 % · On start 10 % \(muted\) · Confirmed 0 %/);
  assert.match(note, /consistent with/);
  for (const change of [{deviceId:"B"}, {readback:{device_id:"B", verified:true}},
    {result:{...result, dry_run:true}}, {result:{...result, verified:false}},
    {result:{...result, smart_volume:{...observation, activation:"unsafe"}}}]) {
    assert.equal(smartVolumeNote({...outcome, ...change}, true), "");
  }
  const detail = {...result, status:"DIVERGED", ok:false, verified:false,
    smart_volume:{...observation, final:null, final_muted:null}};
  for (const field of ["payload", "detail"]) {
    const failure = smartVolumeNote({deviceId:"A", actionError:{[field]:{detail}}}, true);
    assert.match(failure, /Endpegel nicht bestätigt/);
    assert.doesNotMatch(failure, /Bestätigt 0 %/);
  }
});

test("a stale or missing mute observation never repeats a confirmed mute", () => {
  const smart_volume = {before:10, before_muted:false, requested:null, activation:null, final:10, final_muted:true};
  const result = {key:"MUTE", device_id:"A", status:"VERIFIED", ok:true, dry_run:false, verified:true, smart_volume};
  const readback = {device_id:"A", verified:true, volume:10, muted:true};
  const outcome = {deviceId:"A", kind:"observed", result, readback};
  assert.match(smartVolumeNote(outcome, true), /Bestätigt 10 % \(stumm\)/);
  for (const muted of [null, undefined, false]) {
    const note = smartVolumeNote({...outcome, kind:muted == null ? "uncertain" : "diverged",
      readback:{...readback, muted}}, true);
    assert.match(note, /Stummschaltung nicht bestätigt/);
    assert.doesNotMatch(note, /Bestätigt|\(stumm\)/);
  }
  const legacy = smartVolumeNote({...outcome, result:{...result, key:"PRESET_1"},
    readback:{...readback, muted:null}}, false);
  assert.match(legacy, /Confirmed 10 % · Mute state not confirmed/);
  assert.doesNotMatch(legacy, /\(muted\)/);
  for (const change of [{kind:"diverged", readback:{...readback, volume:11}},
    {kind:"readback_failed", readback:undefined}]) {
    const note = smartVolumeNote({...outcome, ...change}, true);
    assert.match(note, /Endpegel nicht bestätigt/);
    assert.doesNotMatch(note, /Bestätigt|\(stumm\)/);
  }
});

test("the old checkbox has no remembered level; damaged records cannot turn protection off", () => {
  for (const raw of ["true", "{", "null", "0", "{}", '{"enabled":false}', '{"enabled":true,"value":1}',
    '{"mode":"exact","enabled":true,"value":false}', '{"mode":"exact","enabled":true,"value":101}']) {
    assert.deepEqual(decodeStart(raw, 5), {enabled:true, value:null});
  }
  for (const raw of [null, "false"]) {
    assert.deepEqual(decodeStart(raw, 1), {enabled:false, value:1});
    assert.deepEqual(decodeStart(raw, 30), {enabled:false, value:null});
  }
  for (const enabled of [true, false]) {
    for (const value of [0, 1, 5, 23, 100, null]) {
      assert.deepEqual(decodeStart(JSON.stringify({enabled, mode:"exact", value}), 5), {enabled, value});
    }
  }
});

test("absolute volume always includes a valid independent last reading, including zero", () => {
  assert.deepEqual(volumeRequest(10, 0), {value:10, expected_previous:{volume:0}, dry_run:false});
  assert.deepEqual(volumeRequest(0, 30), {value:0, expected_previous:{volume:30}, dry_run:false});
  for (const invalid of [true, false, undefined, null, NaN, 1.5, -1, 101, "1"]) {
    assert.throws(() => volumeRequest(10, invalid));
    assert.throws(() => volumeRequest(invalid, 10));
  }
});

test("incomplete start settings must not prevent a volume reduction or stop", () => {
  for (const key of ["PLAY", "PLAY_PAUSE", "POWER", "PRESET_1", "PRESET_6"]) assert.ok(startsPlayback(key));
  for (const key of ["STOP", "PAUSE", "VOLUME_DOWN", "VOLUME_UP", "MUTE"]) assert.equal(startsPlayback(key), false);
});

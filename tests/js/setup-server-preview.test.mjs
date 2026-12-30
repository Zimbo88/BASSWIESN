import assert from "node:assert/strict";
import test from "node:test";
import {confirmationText, matchesPlan, previewSelection, serverSummary} from "../../basswiesn/app/static/js/setup-server-preview.js";

const request = {
  device_ids:["first", "second"], server_host:"192.0.2.12", playback_test:false, presentation_mode:"normal",
};
const plan = {
  target_server:{host:request.server_host, ports:{cloud:1516}},
  devices:[
    {device_id:"second", name:"Room B", saved_marge_target:"SAME"},
    {device_id:"first", name:"Room A\n", saved_marge_target:"DIFFERENT"},
  ],
  options:{playback_test:false, presentation_mode:"normal"},
};
const en = (_de, english) => english;

test("the restore dialog never promises playback or another installation", () => {
  const labels = {modeOriginal:"Original", confirmRestore:"Archive inactive package", confirmContinue:"Proceed?",
    confirmSetup:"Set server", confirmPatch:"Install", confirmAudio:"Play"};
  const rooms = [{name:"Room\nExtra line", device_id:"ROOM-A"}];
  const restore = {presentation_mode:"original", playback_test:true};
  assert.equal(confirmationText(restore, rooms, [], labels),
    "Original\nRoom Extra line (ROOM-A)\nArchive inactive package\nProceed?");
  assert.throws(() => confirmationText(restore, rooms, [], {...labels, confirmRestore:undefined}), /INCOMPLETE/);
});

test("per-room selection is bound to the preview, start and progress, even in a mixed group", async () => {
  const choices = {first:["display"], second:[]};
  const start = {...request, presentation_mode:"patched", presentation_by_device:choices};
  const preview = {...plan, options:{...start, simulation:false}, device_ids:start.device_ids,
    target_server:{host:request.server_host, ports:{web:1328, cloud:1516, debug:1860}},
    devices:plan.devices.map(row => ({...row, presentation_required:choices[row.device_id],
      presentation_supported:row.device_id === "first"}))};
  const job = {plan:{...preview, dry_run:false}, target_server:preview.target_server,
    selected_device_ids:start.device_ids};
  assert.ok(matchesPlan(preview, job));
  const legacy = structuredClone(job);
  delete legacy.plan.options.presentation_by_device;
  assert.ok(matchesPlan(legacy.plan, legacy));
  assert.equal(matchesPlan(preview, legacy), false);
  assert.equal(matchesPlan(legacy.plan, job), false);
  assert.match(serverSummary(preview, start, en).join(" "), /first: display.*second: No firmware changes/);
  for (const device_ids of [null, [], ["second", "first"], ["first", "first"], ["first", "third"]]) {
    assert.throws(() => serverSummary({...preview, device_ids}, start, en), /does not match/);
  }
  for (const selection of [{second:["display"], first:[]}, {first:["display"]},
    {...choices, third:[]}, {...choices, first:["display","bootlogo"]}, undefined]) {
    const changed = {...start, presentation_by_device:selection};
    assert.throws(() => serverSummary(preview, changed, en));
    await assert.rejects(previewSelection(async () => preview, start, () => changed, en), /changed/);
    assert.equal(matchesPlan(preview, {...job, plan:{...job.plan, options:{...changed, simulation:false}}}), false);
  }
  assert.equal(matchesPlan(preview, {...job, target_server:{...job.target_server, host:"192.0.2.31"}}), false);
  assert.equal(matchesPlan(preview, {...job, plan: {...job.plan, dry_run:true}}), false);
  assert.throws(() => serverSummary({...preview, devices:plan.devices}, start, en));
});

test("saved route codes bind to the right device, not response order", () => {
  const lines = serverSummary(plan, request, en);
  assert.match(lines[0], /192\.0\.2\.12:1516/);
  assert.match(lines[1], /^Room A *: Different address/);
  assert.match(lines[2], /^Room B: Address matches/);
  const older = structuredClone(plan);
  older.devices[0].saved_marge_target = "do-not-echo";
  assert.equal(serverSummary(older, request, en)[2], "Room B: No reliable comparison available");
});

test("an invalid target, device pair or mode never supplies a confirmation", () => {
  for (const change of [
    {target_server:{host:"192.0.2.15", ports:{cloud:1516}}},
    {target_server:{host:request.server_host, ports:{cloud:0}}},
    {target_server:{host:request.server_host, ports:{cloud:65536}}},
    {devices:[null,plan.devices[1]]},
    {devices:"incomplete"},
    {devices:[plan.devices[0],plan.devices[0]]},
    {devices:plan.devices.slice(1)},
    {options:{...plan.options,presentation_mode:"patched"}},
    {options:{...plan.options,playback_test:true}},
  ]) assert.throws(() => serverSummary({...plan,...change},request,en), /does not match/);
});

test("a ready label does not override loss of eligibility or a missing display", () => {
  const restore = {...request, presentation_mode:"original"};
  const rows = plan.devices.map(row => ({...row, eligible:true, presentation_supported:true}));
  const response = {...plan, devices:rows, options:restore, ready_for_start:true};
  assert.deepEqual(serverSummary(response, restore, en), []);
  for (const change of [{eligible:false}, {presentation_supported:false}, {model:"SoundTouch 10"},
      {identity_verified:false}, {presentation_unavailable_reason:"NO_DISPLAY"}]) {
    assert.throws(() => serverSummary({...response, devices:[{...rows[0], ...change}, rows[1]]}, restore, en));
  }
  assert.throws(() => serverSummary({...response, presentation_blocked:true}, restore, en));
});

test("edits while preview is in flight invalidate confirmation", async () => {
  for (const change of [
    {device_ids:["second"]}, {server_host:"192.0.2.56"}, {presentation_mode:"patched"}, {playback_test:true},
  ]) {
    let active = request;
    await assert.rejects(previewSelection(async (url, body) => {
      assert.equal(url, "/api/setup/rebuild/preview");
      assert.deepEqual(body,request);
      active = {...request,...change};
      return plan;
    },request,() => active,en), /Selection changed/);
  }
});

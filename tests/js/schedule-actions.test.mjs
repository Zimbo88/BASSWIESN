import test from "node:test";
import assert from "node:assert/strict";
import { createScheduleActions, schedulePlan } from "../../basswiesn/app/static/js/schedule-actions.mjs";
import { scheduleVolume } from "../../basswiesn/app/static/js/schedule-panel.mjs";

const english = (_, en) => en;
const live = { id: 2, enabled: true, device_ids: ["A"], dry_run: false, volume: 0 };
const preview = { ...live, id: 1, dry_run: true };

test("schedule display and playback confirmation agree on zero and group defaults", () => {
  const group = {multiroom_master_id: "A", multiroom_member_ids: ["B"]};
  assert.equal(scheduleVolume(live), 0);
  assert.equal(scheduleVolume({...live, ...group}), 0);
  assert.equal(scheduleVolume({...live, volume: null}), 25);
  assert.equal(scheduleVolume(group), null);
  assert.equal(scheduleVolume({...group, volume: 8}), 8);
  const form = new URLSearchParams("multiroom_master_id=A&days=daily&station_id=3&start_time=07:00&volume=");
  const devices = [{device_id: "A"}, {device_id: "B"}];
  assert.equal(schedulePlan(form, ["B"], devices, english).plan.volume, null);
  form.set("end_time", "07:00");
  assert.match(schedulePlan(form, ["B"], devices, english).error, /different/);
});

test("live group end cannot be created, activated or manually dispatched", async () => {
  const form = new URLSearchParams("multiroom_master_id=A&days=daily&station_id=3&end_time=08:00");
  const devices = [{device_id: "A"}, {device_id: "B"}];
  assert.match(schedulePlan(form, ["B"], devices, english).error, /group stop/);
  form.set("dry_run", "on");
  assert.equal(schedulePlan(form, ["B"], devices, english).plan.dry_run, true);
  const blocked = {...live, enabled: false, multiroom_master_id: "A", multiroom_member_ids: ["B"], end_time: "08:00"};
  const actions = createScheduleActions({
    getJson: () => [blocked],
    postJson: () => assert.fail("unsupported combination reached dispatch"),
  });
  for (const action of [actions.save, actions.toggle, actions.trigger]) {
    await assert.rejects(action(blocked), /MULTIROOM_END_UNSUPPORTED/);
  }
});

test("form plans preserve zero volume, explicit preview, selected days and protected rooms", () => {
  const devices = [{ device_id: "A" }, { device_id: "B" }, { device_id: "C", protected: true }];
  const form = new URLSearchParams("device_id=A&station_id=3&days=custom&weekday=fri&weekday=sun&volume=0&dry_run=on");
  const plan = members => schedulePlan(form, members, devices, english);
  assert.deepEqual(plan([]).plan, {
    name: null, start_time: null, end_time: null, stop_action: null, days: "fri,sun", device_ids: ["A"],
    station_id: 3, preset_button: null, volume: 0, multiroom_master_id: "", multiroom_member_ids: [], dry_run: true,
  });
  form.set("multiroom_master_id", "B");
  assert.ok(plan([]).error);
  assert.ok(plan(["C"]).error);
  assert.ok(plan(["missing"]).error);
  assert.deepEqual(plan(["A"]).plan.device_ids, ["B"]);
  form.set("preset_button", "2");
  assert.ok(plan(["A"]).error);
  form.delete("station_id");
  assert.equal(plan(["A"]).plan.preset_button, 2);
  form.delete("weekday");
  assert.ok(plan(["A"]).error);
});

test("stale targets or an active plan in a preview cleanup never dispatch a mutation", async () => {
  const writes = [];
  const actions = createScheduleActions({
    getJson: () => [{ ...preview, device_ids: ["B"] }, live],
    postJson: path => writes.push(path), deleteJson: path => writes.push(path),
  });
  for (const action of [actions.trigger, actions.toggle, actions.remove]) {
    await assert.rejects(action(preview), /SCHEDULE_CHANGED/);
  }
  await assert.rejects(actions.clearPreviews([preview]), /SCHEDULE_CHANGED/);
  await assert.rejects(actions.clearPreviews([live]), /SCHEDULE_CHANGED/);
  assert.deepEqual(writes, []);
});

test("trigger accepts playback only for an explicitly live plan with matching, verified receipt", async () => {
  for (const dry_run of [undefined, true, false]) {
    const row = { ...live, dry_run };
    const calls = [];
    const receipt = { schedule: row, dry_run: dry_run !== false, status: "VERIFIED", ok: true, verified: true };
    const actions = createScheduleActions({
      getJson: () => [row],
      postJson(path, payload) { calls.push([path, payload]); return receipt; },
    });
    assert.equal(await actions.trigger(row), dry_run === false ? "verified" : "preview");
    assert.deepEqual(calls, [["/api/schedules/2/trigger", { dry_run: dry_run !== false }]]);
    receipt.ok = false;
    assert.equal(await actions.trigger(row), "unconfirmed");
    receipt.dry_run = !receipt.dry_run;
    await assert.rejects(actions.trigger(row), /SCHEDULE_RESPONSE_MISMATCH/);
  }
});

test("a successful write response alone cannot confirm saved, toggled or removed alarms", async () => {
  const actions = createScheduleActions({
    getJson: () => [live], readSchedules: () => [live],
    postJson: () => ({ id: live.id, enabled: false }),
    deleteJson: () => ({ id: live.id, deleted: true }),
  });
  await assert.rejects(actions.save({ volume: 5 }), /SCHEDULE_READBACK_MISMATCH/);
  await assert.rejects(actions.toggle(live), /SCHEDULE_UPDATE_UNCONFIRMED/);
  await assert.rejects(actions.remove(live), /SCHEDULE_DELETE_UNCONFIRMED/);
});

test("interrupted cleanup only deletes checked preview IDs and still refreshes the list", async () => {
  const next = { ...preview, id: 3 };
  const calls = [];
  const actions = createScheduleActions({
    getJson: () => [preview, live, next],
    deleteJson(path) {
      calls.push(path);
      if (path.endsWith("/3")) throw new Error("timeout");
      return { id: 1, deleted: true };
    },
    readSchedules() { calls.push("refresh"); return [live, next]; },
  });
  await assert.rejects(actions.clearPreviews([preview, next]), /timeout/);
  assert.deepEqual(calls, ["/api/schedules/1", "/api/schedules/3", "refresh"]);
});

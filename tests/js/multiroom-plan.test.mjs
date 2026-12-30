import test from "node:test";
import assert from "node:assert/strict";
import { confirmedZoneChange, createMultiroomPlan } from "../../basswiesn/app/static/js/multiroom-plan.mjs";

function fixture() {
  const devices = ["A", "B", "C"].map((device_id, index) => ({ device_id, ip_address: "192.0.2." + (index + 1) }));
  const form = {
    master_device_id: "A", member_device_ids: ["B"], station_id: null,
    preserve_volumes: true, set_start_volumes: false, start_volumes: {},
    latency_mode: "SYNC_TO_ZONE", dry_run: true, read_volumes: true, memory_checked: true,
  };
  const page = { valid: true, leaving: false };
  const plans = createMultiroomPlan({ devices: () => devices, readForm: () => structuredClone(form),
    valid: () => page.valid, isLeaving: () => page.leaving });
  const result = {
    ...structuredClone(form), master: "A", members: ["B"], blocked: false, protected_devices: [],
    current_volumes: [{device_id: "B", volume: 0}, {device_id: "A", volume: 16}],
  };
  return { devices, form, plans, page, result };
}

test("edit followed by undo cannot authorize a preview from the previous revision", () => {
  const { plans, result } = fixture();
  const old = plans.snapshot();
  plans.reset(true);
  assert.equal(plans.approve(old, result), false);
  assert.equal(plans.pending(), null);
  const fresh = plans.snapshot();
  assert.equal(plans.approve(fresh, result), true);
  assert.equal(plans.approve(old, result), false);
  assert.equal(plans.pending(), fresh);
  plans.reset(true);
  assert.equal(plans.approve(fresh, result), false);
});

test("target or volume changes invalidate an in-flight preview before confirmation", () => {
  for (const change of [
    ({ devices }) => { devices[0].ip_address = "192.0.2.77"; },
    ({ devices }) => { devices[1].protected = true; },
    ({ devices }) => { devices.push({ ...devices[1] }); },
    ({ form }) => { form.preserve_volumes = false; },
    ({ form }) => { form.member_device_ids[0] = "C"; },
    ({ form }) => { form.station_id = "12"; },
    ({ page }) => { page.leaving = true; },
    ({ page }) => { page.valid = false; },
    ({ result }) => { result.current_volumes[1].device_id = "B"; },
  ]) {
    const data = fixture();
    const plan = data.plans.snapshot();
    change(data);
    assert.equal(data.plans.approve(plan, data.result), false);
    assert.equal(data.plans.pending(), null);
  }
});

test("a saved observation is bound to the exact rooms, not their order or count", () => {
  const { form, plans } = fixture();
  const group = { id: 8, revision: "a".repeat(64), observed_revision: "b".repeat(64),
    master_device_id: "A", member_device_ids: ["C"] };
  assert.equal(plans.adopt(group), false);
  assert.equal(plans.fromSavedGroup(), false);
  form.member_device_ids.push("C");
  group.member_device_ids.push("B");
  assert.equal(plans.adopt(group), true);
  plans.reset();
  assert.deepEqual(plans.snapshot().payload.room_group, {
    id: group.id, revision: group.revision, observed_revision: group.observed_revision,
  });
  plans.reset(true);
  assert.equal(Object.hasOwn(plans.snapshot().payload, "room_group"), false);
  assert.equal(plans.adopt({ ...group, observed_revision: "" }), false);
  assert.equal(plans.adopt({ ...group, member_device_ids: ["B", "B"] }), false);
});

test("clear/remove needs the selected radio and every reported peer to agree", () => {
  const result = { verified: true, verification: { A: {ok: true}, B: {ok: true} } };
  assert.equal(confirmedZoneChange(result, "A"), true);
  assert.equal(confirmedZoneChange(result, "C"), false);
  assert.equal(confirmedZoneChange({ ...result, reconciliation_required: true }, "A"), false);
  result.verification.B.ok = false;
  assert.equal(confirmedZoneChange(result, "A"), false);
});

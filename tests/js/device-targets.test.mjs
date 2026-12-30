import { test } from "node:test";
import assert from "node:assert/strict";
import { resolveTarget } from "../../basswiesn/app/static/js/device-targets.mjs";
import { acceptsResetResponse, resetBinding } from "../../basswiesn/app/static/js/factory-reset.mjs";

test("sensitive selections survive reorder, but a lost target requires explicit reselection", () => {
  for (const id of ["settings-device-select", "preset-device-select", "factory-reset-device-select",
    "clone-source-device", "clone-target-device", "profile-apply-device", "scenario-master"]) {
    assert.equal(resolveTarget(id, "A", new Set(["B", "A"])).value, "A");
    const empty = resolveTarget(id, "A", new Set());
    assert.deepEqual(empty, { value: "", disarmed: true });
    for (const restored of [["B"], ["A", "B"]]) {
      assert.deepEqual(resolveTarget(id, empty.value, new Set(restored), empty.disarmed), empty);
    }
    assert.deepEqual(resolveTarget(id, "A", new Set(["B"])), empty);
  }
});

test("optional multiroom master is not implicitly enabled on first load or replacement", () => {
  const rooms = new Set(["A", "B"]);
  const master = "schedule-master-select";
  assert.equal(resolveTarget(master, "", rooms).value, "");
  assert.equal(resolveTarget(master, "B", rooms).value, "B");
  assert.equal(resolveTarget(master, "C", rooms).value, "");
  assert.equal(resolveTarget("key-device-select", "", rooms).value, "A");
});

const radio = { device_id: "A", ip_address: "192.0.2.1", model: "test", firmware: "1.0" };
const preview = { device: radio, eligible: true, dry_run: true };
const receipt = {
  ...preview, dry_run: false, job_id: "job-01", status: "FACTORY RESET SENT",
  verified: false, reconciliation_required: true, automatic_retry: false,
  automatic_follow_up_probe: false, automatic_rollback: false,
  reachability: "NOT OBSERVED", next_status: "WAITING FOR MANUAL READBACK",
};

test("a reset approval belongs to one identity, profile and network binding", () => {
  const binding = resetBinding(radio);
  assert.ok(binding);
  assert.equal(resetBinding({ ...radio, name: "Kitchen" }), binding);
  assert.equal(resetBinding({ ...radio, protected: true }), "");
  for (const field of ["device_id", "radio_device_id", "ip_address", "model", "firmware", "variant", "product_id", "platform"]) {
    assert.notEqual(resetBinding({ ...radio, [field]: "changed" }), binding);
  }
});

test("a preview, wrong target or contradictory 200 is not a valid command receipt", () => {
  assert.ok(acceptsResetResponse(preview, radio, false));
  assert.ok(acceptsResetResponse(receipt, radio, true));
  assert.equal(acceptsResetResponse(receipt, radio, false), false);
  assert.equal(acceptsResetResponse(preview, { ...radio, firmware: "2.0" }, false), false);
  for (const malformed of [null, {}, preview, { ...receipt, job_id: "" }, { ...receipt, verified: true },
    { ...receipt, status: "OK" }, { ...receipt, dry_run: "false" }, { ...receipt, eligible: false },
    { ...receipt, device: { ...radio, device_id: "B" } }, { ...receipt, device: { ...radio, ip_address: "192.0.2.2" } },
    { ...receipt, device: { ...radio, model: "different" } },
    { ...receipt, automatic_rollback: true }, { ...receipt, automatic_follow_up_probe: true },
    { ...receipt, automatic_retry: true }, { ...receipt, reconciliation_required: false }]) {
    assert.equal(acceptsResetResponse(malformed, radio, true), false);
  }
});

test("the inventory displays X.Y.Z while the reset contract carries a full build", () => {
  const summary = { ...radio, firmware: "27.0.6" };
  const device = { ...radio, firmware: "27.0.6.46330.5043500 epdbuild.release" };
  assert.ok(acceptsResetResponse({ ...preview, device }, summary, false));
  assert.ok(acceptsResetResponse({ ...receipt, device }, summary, true));
  assert.equal(acceptsResetResponse({ ...receipt, device }, { ...summary, firmware: "27.0.60" }, true), false);
  assert.equal(acceptsResetResponse({ ...receipt, device }, { ...device, firmware: "27.0.6.46330.5043501" }, true), false);
});

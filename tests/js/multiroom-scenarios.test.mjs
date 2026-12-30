import test from "node:test";
import assert from "node:assert/strict";
import { createScenarioActions, matchesScenarioPreview } from "../../basswiesn/app/static/js/multiroom-scenarios.mjs";

const row = { id: 8, name: "Kitchen", master_device_id: "A", member_device_ids: ["B", "C"],
  station_id: 3, preserve_volumes: false, volume: 0 };
const preview = { ...row, scenario: row.name, station: "Local", revision: "a".repeat(64),
  dry_run: true, blocked: false, protected_devices: [], current_volumes: [] };

test("a scene preview must refer to the exact saved rooms, source, volume and revision", () => {
  assert.equal(matchesScenarioPreview(row, preview), true);
  assert.equal(matchesScenarioPreview({ ...row, volume: null }, { ...preview, volume: 5 }), true);
  for (const change of [
    { id: 1 }, { scenario: "Other" }, { master_device_id: "B" }, { member_device_ids: ["C", "B"] },
    { station_id: 7 }, { station: "" }, { volume: 5 }, { preserve_volumes: true },
    { revision: "x".repeat(64) }, { dry_run: false }, { blocked: true }, { protected_devices: ["A"] },
  ]) assert.equal(matchesScenarioPreview(row, { ...preview, ...change }), false);

  const keep = { ...row, preserve_volumes: true };
  for (const ids of [["A", "B"], ["B", "A", "C"], ["A", "B", "B"], ["A", "B", "C"]]) {
    const current_volumes = ids.map(device_id => ({ device_id }));
    assert.equal(matchesScenarioPreview(keep, { ...preview, preserve_volumes: true, current_volumes }),
      ids.join("") === "ABC");
  }
});

function rig(postJson, confirm = () => true) {
  const state = {
    devices: ["A", "B", "C"].map(device_id => ({ device_id })),
    multiroomScenarios: [row], multiroomPendingScenario: null,
  };
  const sceneOutput = {};
  const actions = createScenarioActions({
    state, postJson, confirm, sceneOutput, uiCopy: (_, en) => en, deviceName: String, escapeHtml: String,
    isLeaving: () => false, render() {},
    runZoneChange(ids, output, start) {
      assert.deepEqual(ids, ["A", "B", "C"]);
      assert.equal(output, sceneOutput);
      assert.equal(state.multiroomPendingScenario, null);
      return start();
    },
  });
  return { actions, state, sceneOutput };
}

test("a late preview cannot replace a newer approval or survive leaving the view", async () => {
  const waiting = [];
  const { actions, state } = rig(() => new Promise(resolve => waiting.push(resolve)));
  const old = actions.preview(8);
  const recent = actions.preview(8);
  const revision = "b".repeat(64);
  waiting[1]({ ...preview, revision });
  await recent;
  waiting[0](preview);
  await old;
  assert.equal(state.multiroomPendingScenario.revision, revision);
  const next = actions.preview(8);
  actions.discard();
  waiting[2](preview);
  await next;
  assert.equal(state.multiroomPendingScenario, null);
});

test("rebinding a radio before or during confirmation consumes the approval without starting", async () => {
  for (const timing of ["refresh", "before", "during"]) {
    const calls = [];
    const { actions, state } = rig(path => { calls.push(path); return preview; }, () => {
      if (timing === "during") state.devices[1].protected = true;
      return true;
    });
    await actions.preview(8);
    assert.ok(state.multiroomPendingScenario);
    if (timing !== "during") state.devices[1].ip_address = "192.0.2.2";
    if (timing === "refresh") actions.validateSelection();
    else await actions.activate(8);
    assert.equal(state.multiroomPendingScenario, null);
    assert.deepEqual(calls, ["/api/multiroom/scenarios/8/preview"]);
  }
});

test("timeout or a mismatched activation receipt never replays a start", async () => {
  for (const timeout of [true, false]) {
    const writes = [];
    const { actions } = rig((path, body) => {
      if (path.endsWith("/preview")) return preview;
      writes.push([path, body]);
      if (timeout) throw new Error("timeout");
      return { id: 8, activated: true, revision: "c".repeat(64) };
    });
    await actions.preview(8);
    await assert.rejects(actions.activate(8), timeout ? /timeout/ : /ZONE_READBACK_MISMATCH/);
    await actions.activate(8);
    assert.deepEqual(writes, [["/api/multiroom/scenarios/8/activate", { confirm: true, revision: preview.revision }]]);
  }
});

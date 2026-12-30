import assert from "node:assert/strict";
import test from "node:test";
import { ceilingRejection } from "../../basswiesn/app/static/js/ceiling-rejection.mjs";
import { createPresetActions } from "../../basswiesn/app/static/js/preset-actions.mjs";
import { createStationStart } from "../../basswiesn/app/static/js/station-start.mjs";

function failure(command, exceeded) {
  return {
    status: exceeded ? 502 : 409,
    payload: {detail: {
      code: command + (exceeded ? "_CEILING_EXCEEDED" : "_CEILING_WAKE_UNSAFE"),
      device_id: "A", status: exceeded ? "DIVERGED" : "BLOCKED", reconciliation_required: exceeded,
    }},
  };
}

function fixture(error) {
  const nodes = new Map();
  const get = id => {
    if (!nodes.has(id)) nodes.set(id, Object.assign(new EventTarget(), {value: "A", textContent: ""}));
    return nodes.get(id);
  };
  const alerts = [];
  return {
    get, alerts, document: {getElementById: get}, stationPreview: get("preview"),
    state: {devices: [{device_id: "A", name: "Kitchen"}], stations: [{id: 7, name: "Music"}], presetOwner: "A"},
    uiCopy: (_de, en) => en, text: String, confirm: () => true, selectedDeviceId: () => "A",
    stationStartVolume: () => ({ceiling: 1}), postJson: async () => { throw error; },
    pendingPresetActions: new Set(), pendingStationActions: new Set(),
    showToast: (...args) => alerts.push(args), showApiError: assert.fail,
  };
}

for (const exceeded of [false, true]) {
  const expected = exceeded ? /Volume limit exceeded/ : /No start attempted/;
  test("station form shows the specific limit rejection: exceeded=" + exceeded, async () => {
    const ui = fixture(failure("STATION", exceeded));
    await createStationStart(ui).playStation(7, false);
    const output = ui.get("station-play-output").textContent;
    assert.match(output, expected);
    assert.deepEqual(ui.alerts, [[output, "error"]]);
  });

  test("preset reports the limit, never a generic timeout: exceeded=" + exceeded, async () => {
    const ui = fixture(failure("KEY", exceeded));
    const button = {dataset: {playPresetSlot: "1"}, isConnected: true};
    await createPresetActions(ui).slotClick({target: {closest: () => button}});
    const output = ui.get("preset-result").textContent;
    assert.match(output, expected);
    assert.deepEqual(ui.alerts, [[output, "error"]]);
    assert.equal(button.disabled, false);
  });
}

test("never derive a safe refusal from an inconsistent or foreign error", () => {
  const error = failure("KEY", false);
  assert.equal(ceilingRejection(error, "B"), null);
  assert.equal(ceilingRejection(error, "A", "STATION"), null);
  assert.equal(ceilingRejection({...error, status: 502}, "A"), null);
  error.payload.detail.reconciliation_required = true;
  assert.equal(ceilingRejection(error, "A"), null);
});

import test from "node:test";
import assert from "node:assert/strict";
import { checkedCommand, startVolume } from "../../basswiesn/app/static/js/control-state.mjs";

test("LAB ceiling never increases a quieter choice, leaks to another room or replaces the everyday mode", () => {
  const values = new Map([["basswiesn:evening-limit:A", "4"]]);
  const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true, value: { getItem: key => values.get(key) ?? null },
  });
  try {
    assert.equal(startVolume("B", null, true), null);
    assert.equal(startVolume("A", 9, false), 9);
    assert.deepEqual(startVolume("A", 9, true), { ceiling: 4 });
    assert.deepEqual(startVolume("A", 0, true), { ceiling: 0 });
    assert.deepEqual(startVolume("A", null, true), { ceiling: 4 });
    values.set("basswiesn:evening-limit:A", "0");
    assert.deepEqual(startVolume("A", null, true), { ceiling: 0 });
    for (const invalid of ["05", "6", "false", " ", "2.0", "NaN", "-1"]) {
      values.set("basswiesn:evening-limit:A", invalid);
      assert.throws(() => startVolume("A", 4, true), /invalid_evening_limit/);
    }
    values.set("basswiesn:evening-limit:A", "1");
    assert.deepEqual(startVolume("A", 4, true), { ceiling: 1 });
    globalThis.localStorage.getItem = () => { throw new Error("blocked"); };
    assert.throws(() => startVolume("A", 4, true), /invalid_evening_limit/);
    assert.equal(startVolume("A", 4, false), 4);
  } finally {
    if (original) Object.defineProperty(globalThis, "localStorage", original);
    else delete globalThis.localStorage;
  }
});

test("zero must come from the right radio with the requested limit and a matching observation", () => {
  const request = { key: "PRESET_1", ceiling: 3 };
  const receipt = {
    device_id: "A", key: request.key, dry_run: false, ok: true, verified: true,
    status: "VERIFIED", confirmed_volume: 0, volume_ceiling: 3, readback: {volume: 0}
  };
  assert.equal(checkedCommand("A", receipt, request).verified_value, 0);
  for (const change of [
    {device_id: "B"}, {volume_ceiling: 4}, {confirmed_volume: false},
    {readback: {}}, {readback: {volume: 1}}, {readback: null},
    {confirmed_volume: 4, readback: {volume: 4}}, {reconciliation_required: true}
  ]) {
    assert.throws(() => checkedCommand("A", {...receipt, ...change}, request));
  }
});

import test from "node:test";
import assert from "node:assert/strict";
import {comparisonNoise} from "../basswiesn/app/static/js/lab-tools/eq-preview.mjs";

const flat = {bass:0, mid:0, treble:0};
const power = x => x.reduce((sum, n) => sum + n*n, 0);

test("A/B comparison: identical noise, finite faded ends, bounded level", () => {
  const reference = comparisonNoise(flat);
  assert.deepEqual(comparisonNoise(flat), reference);
  assert.equal(reference.length, 1.5 * 24000);
  for (const bass of [-9, 9]) for (const mid of [-9, 9]) for (const treble of [-9, 9]) {
    const data = comparisonNoise({bass, mid, treble});
    assert.ok(data[0] === 0 && data.at(-1) === 0);
    assert.ok(data.every(value => Math.abs(value) < 0.036));
    assert.ok(power(data) > 0);
  }
});

test("each band changes the signal; invalid values are not accepted", () => {
  const baseline = power(comparisonNoise(flat));
  for (const name of Object.keys(flat)) {
    assert.ok(power(comparisonNoise({...flat, [name]:9})) > baseline);
    assert.ok(power(comparisonNoise({...flat, [name]:-9})) < baseline);
    for (const n of [10, -10, 0.5, null, NaN, "1"]) {
      assert.throws(() => comparisonNoise({...flat, [name]:n}), /INVALID_EQ/);
    }
  }
});

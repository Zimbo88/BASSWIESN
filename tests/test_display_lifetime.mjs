import test from 'node:test';
import assert from 'node:assert/strict';
import {timeline} from '../tools/display_emulator_assets/lifetime.mjs';

const frame = time => ({time, kind: 'frame'});

test('the native seconds guard precedes uint32 wrap and the wide page clock crosses both', () => {
  const limit = 4_294_967_000;
  const rows = timeline([
    {time: limit - 7000, kind: 'title', pages: 3},
    frame(limit - 1), frame(limit), frame(2 ** 32), frame(limit + 7000), frame(limit + 14000),
  ]);
  assert.deepEqual(rows.map(r => r.original), [true, true, false, false, false, false]);
  assert.ok(rows.every(r => r.wide && !r.clockFresh && !r.dim));
  assert.deepEqual(rows.map(r => r.page), [1, 1, 2, 2, 3, 1]);
  assert.equal(rows[2].reason, 'ORIGINAL_LIMIT');
});

test('clock refresh does not restart standby; stale clock leaves standby to stock', () => {
  const rows = timeline([
    {time: 0, kind: 'clock'}, {time: 0, kind: 'standby'},
    {time: 29999, kind: 'standby'}, frame(30000), frame(90000), frame(90001),
    {time: 90100, kind: 'clock'}, {time: 90101, kind: 'title'}, frame(200000),
  ]);
  assert.deepEqual(rows.map(r => r.reason), [
    'NO_CONTENT', 'STANDBY', 'STANDBY', 'STANDBY_DIM', 'STANDBY_DIM', 'CLOCK_STALE',
    'STANDBY_DIM', 'PLAYBACK', 'PLAYBACK',
  ]);
  assert.ok(rows[4].dim && rows[4].clockFresh);
  assert.deepEqual(rows[5], {time: 90001, original: false, wide: false, page: null,
    clockFresh: false, dim: false, reason: 'CLOCK_STALE'});
  assert.equal(rows[8].page, 1);
  assert.equal(rows[8].clockFresh, false);
});

test('clock, title and dim state never survive a backwards jump', () => {
  const rows = timeline([
    {time: 0, kind: 'clock'}, {time: 1, kind: 'title', pages: 64}, frame(7001),
    frame(0), frame(100), {time: 100, kind: 'standby'}, {time: 100, kind: 'clock'}, frame(30100),
    frame(200), {time: 200, kind: 'clock'}, {time: 201, kind: 'title'}, frame(7201),
  ]);
  for (const i of [3, 8]) {
    assert.deepEqual(rows[i], {time: rows[i].time, original: false, wide: false, page: null,
      clockFresh: false, dim: false, reason: 'TIME_RESET'});
  }
  assert.equal(rows[2].page, 2);
  assert.equal(rows[4].reason, 'NO_CONTENT');
  assert.equal(rows[5].reason, 'CLOCK_STALE');
  assert.ok(rows[7].dim);
  assert.equal(rows[9].reason, 'NO_CONTENT');
  assert.equal(rows[11].page, 1);
});

test('new titles restart paging; clear keeps only an independent fresh clock', () => {
  const rows = timeline([
    {time: 10, kind: 'title', pages: 3}, {time: 6000, kind: 'clock'}, frame(7010),
    {time: 8000, kind: 'title', pages: 2}, frame(14999), frame(15000), {time: 15001, kind: 'clear'},
  ]);
  assert.deepEqual(rows.map(r => r.page), [1, 1, 2, 1, 1, 2, null]);
  assert.ok(rows.at(-1).clockFresh && !rows.at(-1).wide);
  assert.equal(timeline([frame(15002)])[0].clockFresh, false);
});

test('large absolute times agree with integer arithmetic even for the last safe millisecond', () => {
  const max = Number.MAX_SAFE_INTEGER;
  for (const pages of [1, 3, 64]) {
    const rows = timeline([{time: 7, kind: 'title', pages}, frame(max - 1), frame(max)]);
    for (const row of rows) {
      assert.equal(row.page, Number((BigInt(row.time) - 7n) / 7000n % BigInt(pages)) + 1);
    }
  }
});

test('reject invalid time, kind and unbounded page counts rather than coerce them', () => {
  assert.deepEqual(timeline([]), []);
  for (const value of [-1, 0.5, '0', NaN, Infinity, Number.MAX_SAFE_INTEGER + 1]) {
    assert.throws(() => timeline([frame(value)]), RangeError);
  }
  for (const pages of [0, -1, 65, 1.5, null, '2']) {
    assert.throws(() => timeline([{time: 0, kind: 'title', pages}]), RangeError);
  }
  assert.throws(() => timeline([{time: 0, kind: 'unknown'}]), TypeError);
});

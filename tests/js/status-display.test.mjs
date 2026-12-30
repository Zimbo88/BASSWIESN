import test from 'node:test';
import assert from 'node:assert/strict';
import {planStatus} from '../../tools/display_emulator_assets/status-model.mjs';

const approved = {
  managed: true, exactProfile: true, phase: 'normal', overlay: false,
  display: '128x100', revision: 14, currentRevision: 14, language: 'de',
};

test('only the three independent, matching display tuples admit an alternative', () => {
  const expected = new Map([
    ['[19,19,"download"]', 'Einrichtung'], ['[20,20,30]', 'Setup öffnen'], ['[27,21,110]', 'Preset wählen'],
  ]);
  for (let state = 0; state <= 40; state++) {
    for (let screen = 0; screen <= 31; screen++) {
      for (const field of ['download', 30, 110, '30', 21, 42, 54, 57, null]) {
        const result = planStatus({...approved, state, screen, field});
        assert.equal(result?.title, expected.get(JSON.stringify([state, screen, field])));
      }
    }
  }
});

test('a stale event or missing precondition cannot resurrect the last display', () => {
  const idle = {...approved, state: 27, screen: 21, field: 110};
  for (const key of Object.keys(idle)) assert.equal(planStatus({...idle, [key]: undefined}), null);
  for (const change of [{currentRevision: 15}, {phase: 'update'}, {phase: 'recovery'}, {overlay: true},
    {managed: 'true'}, {exactProfile: false}, {display: 'none'}, {language: 'constructor'}]) {
    assert.ok(planStatus(idle));
    assert.equal(planStatus({...idle, ...change}), null);
  }
});

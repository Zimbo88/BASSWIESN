import test from "node:test";
import assert from "node:assert/strict";
import {createSetupMonitor, matchesJob} from "../../basswiesn/app/static/js/setup-job-monitor.mjs";
import {setupRollbackTargets} from "../../basswiesn/app/static/js/setup-job-view.mjs";
import {completeSelection} from "../../basswiesn/app/static/js/setup-selection.mjs";

const job = {job_id: "one", status: "running", selected_device_ids: ["a", "b"]};
const done = {...job, status: "completed"};

function harness() {
  let index = 0;
  const timers = new Map(), pending = [], errors = [], accepted = [];
  const state = {job};
  const monitor = createSetupMonitor({
    clock: {
      setInterval(tick) { timers.set(++index, tick); return index; },
      clearInterval(key) { timers.delete(key); },
    },
    current: () => state.job,
    read: id => new Promise((resolve, reject) => pending.push({id, resolve, reject})),
    accept(receipt) { state.job = receipt; accepted.push(receipt); },
    unconfirmed: error => errors.push(error.message),
  });
  monitor.watch(job.job_id);
  return {timers, tick: () => timers.get(index)(), pending, accepted, errors, state, monitor};
}

test("duplicate inventory rows cannot account for another selected identity", () => {
  const a = {device_id: "a", eligible: true};
  const b = {device_id: "b", eligible: true};
  assert.equal(completeSelection(["a", "b"], [b, a]), true);
  assert.equal(completeSelection(["a", "b"], [a, a]), false);
  assert.equal(completeSelection(["a", "a"], [a, a]), false);
  assert.equal(completeSelection(["a", "b"], [a, {...b, eligible: 1}]), false);
});

test("an unrecognized job phase cannot unlock another setup", async () => {
  const h = harness();
  const pending = h.tick();
  h.pending[0].resolve({...job, status: "new_server_phase"});
  await pending;
  assert.deepEqual(h.errors, ["SETUP_JOB_MISMATCH"]);
  assert.deepEqual(h.accepted, []);
  assert.equal(h.timers.size, 0);
});

test("single flight: a late answer does not undo a cancellation receipt", async () => {
  const h = harness();
  const first = h.tick();
  await h.tick();
  assert.equal(h.pending.length, 1);
  h.state.job = {...job, cancel_requested: true};
  h.pending[0].resolve(done);
  await first;
  assert.equal(h.state.job.cancel_requested, true);
  assert.deepEqual(h.accepted, []);
  const next = h.tick();
  h.pending[1].resolve({...done, status:"cancelled"});
  await next;
  assert.equal(h.accepted[0].status, "cancelled");
  assert.equal(h.timers.size, 0);
});

test("replaced job ignores a delayed failure; wrong target stops the new poll", async () => {
  const h = harness();
  const first = h.tick();
  h.state.job = {...job, job_id:"two"};
  h.monitor.watch("two");
  const second = h.tick();
  assert.equal(h.pending[1].id, "two");
  h.pending[0].reject(new Error("delayed"));
  await first;
  assert.equal(h.timers.size, 1);
  h.pending[1].resolve({...done, job_id:"two", selected_device_ids:["a","c"]});
  await second;
  assert.deepEqual(h.errors, ["SETUP_JOB_MISMATCH"]);
  assert.deepEqual(h.accepted, []);
  assert.equal(h.timers.size, 0);
});

test("receipt needs an unambiguous target and the same approved plan", () => {
  for (const ids of [[], [""], ["a","a"], ["b"," "], [null]]) {
    const bad = {...job, selected_device_ids:ids};
    assert.equal(matchesJob(bad, bad), false);
  }
  assert.equal(matchesJob(job, {...done, selected_device_ids:["b","a"]}), true);
  const planned = {...job, plan:{options:{}}};
  assert.equal(matchesJob(planned, done, () => false), false);
  assert.equal(matchesJob(planned, done, (plan, reply) => plan === planned.plan && reply === done), true);
});

test("a rollback never takes targets from a running job or from an original restore", () => {
  const devices = [{device_id:"a", state:"VERIFIED"}, {device_id:"b", state:"FAILED"}];
  assert.deepEqual(setupRollbackTargets({...job, devices}), []);
  assert.deepEqual(setupRollbackTargets({...done, devices, plan:{options:{presentation_mode:"original"}}}), []);
  assert.deepEqual(setupRollbackTargets({...done, devices}), devices);
});

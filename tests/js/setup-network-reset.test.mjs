import assert from "node:assert/strict";
import test from "node:test";
import {resetPlan, applyReset} from "../../basswiesn/app/static/js/setup-network-reset.mjs";
import {resetLabels} from "../../basswiesn/app/static/js/setup-network-reset-labels.mjs";

const ids = ["one", "two", "three", "four"];
const devices = ids.map((device_id, index) => ({
  device_id, source:"backup", source_job_id:"backup", revision:String(index).repeat(64), status:"READY",
}));
const plan = resetPlan(ids, {source:"backup", ready:true, devices:[...devices].reverse()});
const scope = {scope:"ROUTING_ONLY", automatic_retry:false, source:"backup"};

test("the reset impact and confirmation are available in every UI language", () => {
  const locales = "de en fr es it pt nl da sv no fi pl cs sk hu ro bg hr sl el tr ru uk ja zh ko th zh-Hant".split(" ");
  const labels = locales.map(resetLabels);
  for (const field of Object.keys(labels[0])) {
    assert.ok(labels.every(row => row[field].trim().length > 0));
    assert.ok(labels.every((row, i) => locales[i] === "en" || row[field] !== resetLabels("en")[field]));
  }
  assert.ok(labels.every(row => row.help.includes("Bose")));
  assert.deepEqual(resetLabels("unknown"), resetLabels("en"));
});

test("one preview must account for every selected radio and its original backup", () => {
  assert.deepEqual(plan, {ready:true, devices, source:"backup"});
  for (const rows of [[...devices, devices[0]], devices.slice(1), [devices[1], ...devices.slice(1)]]) {
    assert.equal(resetPlan(ids, {source:"backup", ready:true, devices:rows}), null);
  }
  assert.equal(resetPlan(ids, {source:"backup", ready:false, devices}).ready, false);
  for (const change of [{revision:"invalid"}, {source_job_id:""}, {status:"BLOCKED"}]) {
    const rows = [{...devices[0], ...change}, ...devices.slice(1)];
    assert.equal(resetPlan(ids, {source:"backup", ready:true, devices:rows}).ready, false);
  }
});

test("firmware and archive require explicit selection and a matching source per radio", () => {
  for (const source of ["firmware","reference"]) {
    const other = source === "firmware" ? "reference" : "firmware";
    const rows = devices.map(row => ({...row, source, source_job_id:""}));
    const response = {source, ready:true, devices:rows};
    assert.equal(resetPlan(ids, response), null);
    assert.equal(resetPlan(ids, response, other), null);
    assert.equal(resetPlan(ids, response, source).ready, true);
    rows[2].source = other;
    assert.equal(resetPlan(ids, response, source), null);
    rows[2].source = "backup";
    assert.equal(resetPlan(ids, response, source), null);
  }
});

test("only explicit confirmation and a current approved selection can start a reset", async () => {
  const handlers = {current:() => true, postJson:assert.fail, report:assert.fail};
  await applyReset(plan, "RESET", handlers);
  await applyReset({...plan, ready:false}, "RESET SETUP", handlers);
  await applyReset(plan, "RESET SETUP", {...handlers, current:() => false});
});

test("uncertain, mismatched and partial responses stop without retry", async () => {
  for (const outcome of [null, new Error("offline"), {device_id:"one", status:"VERIFIED"},
    {device_id:"one", status:"VERIFIED", verified:true},
    {...scope, source:"firmware", device_id:"one", status:"VERIFIED", verified:true},
    {...scope, device_id:"other", status:"VERIFIED", verified:true},
    {...scope, device_id:"one", status:"DIVERGED", verified:false}]) {
    const writes = [];
    const reports = [];
    await applyReset(plan, "RESET SETUP", {
      current:() => true,
      report:(id, phase) => reports.push([id, phase]),
      postJson:async (url, body) => {
        writes.push([url,body]);
        if (outcome instanceof Error) throw outcome;
        return outcome;
      },
    });
    assert.deepEqual(writes, [["/api/setup/rebuild/network-reset/apply", {
      confirmation:"RESET SETUP", device_id:"one", revision:devices[0].revision, source:"backup",
    }]]);
    assert.deepEqual(reports, [["one","WORKING"], ["one",outcome?.status === "DIVERGED" ? "DIVERGED" : "UNKNOWN"]]);
  }
});

test("changing the selection during a restart prevents the next request", async () => {
  let current = true;
  const writes = [];
  await applyReset(plan, "RESET SETUP", {
    current:() => current, report:() => {},
    postJson:async (_, {device_id}) => {
      writes.push(device_id);
      current = false;
      return {...scope, device_id, status:"VERIFIED", verified:true};
    },
  });
  assert.deepEqual(writes, ["one"]);
});

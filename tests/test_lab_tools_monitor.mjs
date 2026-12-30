import test from "node:test";
import assert from "node:assert/strict";
import {connect} from "../basswiesn/app/static/js/lab-tools/observe.mjs";

const outage = {status:504,code:"TIMEOUT"};
const ok = {observed_at:20,device_id:"A",radio_write:false};
function panel(t, answers, network=true) {
  const timers = new Map(), frames=[], requests=[];
  const doc = new EventTarget();
  doc.hidden=false;
  globalThis.document=doc;
  t.after(()=>delete globalThis.document);
  t.mock.method(globalThis,"setTimeout",(cb,ms)=>{timers.set(cb,ms); return cb;});
  t.mock.method(globalThis,"clearTimeout",id=>{timers.delete(id);});
  const watch={setAttribute(){}}, sample={}, status={};
  const save={checked:false};
  const signal=new AbortController();
  const api = {async postJson(url,body,{signal}){
    requests.push({url,body,signal});
    const result = answers.shift();
    if (result?.code) throw result;
    return result;
  }};
  const root = {isConnected:true,querySelector:key=>({
    "[data-watch]":watch,"[data-sample]":sample,"[data-read-status]":status,
    "[data-save-reading]":save,
  })[key]};
  const pause = connect({root,id:"A",signal:signal.signal,t:(_,en)=>en,api},r=>frames.push(r),network);
  const tick=async delay=>{
    assert.equal(timers.size,1);
    const [cb,ms]=timers.entries().next().value;
    assert.equal(ms,delay);
    timers.delete(cb);
    await cb();
  };
  return {watch,sample,status,timers,frames,requests,tick,doc,signal,pause,save,root};
}

const saved = {...ok,reading_saved:true,trace_revision:"a".repeat(64)};
test("sleep without a visibility event cannot resume sampling or a pending retry",async t=>{
  let wall=1700000000000;
  t.mock.method(Date,"now",()=>wall);
  for (const response of [ok,outage]) {
    const view=panel(t,[response,ok]);
    view.watch.onclick();
    await Promise.resolve();
    wall+=300000;
    await view.tick(15000);
    assert.equal(view.requests.length,1);
    assert.equal(view.timers.size,0);
    assert.match(view.status.textContent,/stopped/i);
    view.signal.abort();
  }
});

test("a reply received after the five-minute window cannot refresh the display",async t=>{
  let wall=1700000000000, finish;
  t.mock.method(Date,"now",()=>wall);
  const view=panel(t,[new Promise(resolve=>{finish=resolve;})]);
  view.watch.onclick();
  wall+=3600000;
  finish(ok);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(view.timers.size,0);
  assert.equal(view.frames.length,0);
  assert.match(view.status.textContent,/stopped/i);
  assert.equal(view.sample.disabled,false);
});

test("saved watch is conditional on the previous trace, not silently restarted after clear",async t=>{
  const view=panel(t,[saved,{code:"TRACE_CHANGED",status:409}]);
  view.save.checked=true;
  view.watch.onclick();
  await Promise.resolve();
  await view.tick(15000);
  assert.equal(view.requests[1].body.trace_revision,saved.trace_revision);
  assert.equal(view.save.checked,false);
  assert.equal(view.timers.size,0);
  assert.match(view.status.textContent,/not saved/i);
});

test("server refusing a save stops the watch; live state does not become saved evidence",async t=>{
  const view=panel(t,[{...ok,reading_saved:false}]);
  view.save.checked=true;
  view.watch.onclick();
  await Promise.resolve();
  assert.equal(view.save.checked,false);
  assert.equal(view.timers.size,0);
  assert.equal(view.frames[0].reading_saved,false);
  assert.match(view.status.textContent,/not saved/i);
});

test("a save claim without a valid revision never appears as saved",async t=>{
  const view=panel(t,[{...saved,trace_revision:"invalid"}]);
  view.save.checked=true;
  view.watch.onclick();
  await Promise.resolve();
  assert.equal(view.frames[0].reading_saved,false);
  assert.equal(view.timers.size,0);
  assert.match(view.status.textContent,/not saved.*Read at/i);
});

test("clearing during a read revokes saving and drops even an uncancellable late response",async t=>{
  let done;
  const view=panel(t,[new Promise(resolve=>{done=resolve;}),ok]);
  view.save.checked=true;
  view.watch.onclick();
  const resume=view.pause();
  assert.equal(view.save.checked,false);
  assert.ok(view.requests[0].signal.aborted);
  view.doc.hidden=true;
  view.doc.dispatchEvent(new Event("visibilitychange"));
  view.doc.hidden=false;
  assert.ok(view.watch.disabled && view.sample.disabled && view.save.disabled);
  done(saved);
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(view.frames,[null]);
  assert.equal(view.timers.size,0);
  resume();
  view.sample.onclick();
  await Promise.resolve();
  assert.equal(view.requests[1].body.save_reading,undefined);
  assert.equal(view.requests[1].body.trace_revision,undefined);
});

test("revoking storage during a watch cancels pending samples with no automatic follow-up",async t=>{
  let done;
  const view=panel(t,[new Promise(resolve=>{done=resolve;})]);
  view.save.checked=true;
  view.watch.onclick();
  view.save.checked=false;
  view.save.onchange();
  assert.ok(view.requests[0].signal.aborted);
  done(saved);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(view.frames.length,0);
  assert.equal(view.timers.size,0);
  assert.match(view.status.textContent,/Saving off/);
});

test("detached views cannot start checks or continue queued polls",async t=>{
  const view=panel(t,[ok,ok]);
  view.watch.onclick();
  await Promise.resolve();
  view.root.isConnected=false;
  await view.tick(15000);
  view.sample.onclick();
  assert.equal(view.requests.length,1);
});

test("a link failure backs off twice; never reboots",async t=>{
  const view=panel(t,[outage,{status:502,code:"RADIO_CONNECTION_LOST"},outage]);
  view.watch.onclick();
  await Promise.resolve();
  await view.tick(15000);
  await view.tick(30000);
  assert.equal(view.timers.size,0);
  assert.ok(view.requests.every(r=>r.url==="/api/lab/tools/A/observe" && r.body.confirm && r.body.diagnostics));
  assert.deepEqual(view.frames,[null,null,null]);
  assert.match(view.status.textContent,/No reboot/);
});

test("recovery resets backoff, visibility change cancels all remaining reads",async t=>{
  const view=panel(t,[outage,ok,outage]);
  view.watch.onclick();
  await Promise.resolve();
  await view.tick(15000);
  assert.match(view.status.textContent,/Reachable again/);
  await view.tick(15000);
  assert.deepEqual([...view.timers.values()],[15000]);
  view.doc.hidden=true;
  view.doc.dispatchEvent(new Event("visibilitychange"));
  assert.equal(view.timers.size,0);
});

test("identity mismatch never authorizes a follow-up check",async t=>{
  const view=panel(t,[{status:409,code:"ROOM_CHANGED"}]);
  view.watch.onclick();
  await Promise.resolve();
  assert.equal(view.timers.size,0);
  assert.match(view.status.textContent,/identity/);
});

test("a stopped watch keeps the time of its remaining snapshot visible",async t=>{
  const view=panel(t,[ok]);
  view.watch.onclick();
  await Promise.resolve();
  const stamp=view.status.textContent;
  assert.match(stamp,/Read at/);
  view.watch.onclick();
  assert.match(view.status.textContent,/stopped/i);
  assert.ok(view.status.textContent.includes(stamp));
  assert.equal(view.timers.size,0);
});

test("a reply without a valid device, time or read-only flag clears the old sample",async t=>{
  const bad=[{device_id:"B"},{radio_write:true},{radio_write:undefined},{observed_at:null},{observed_at:-1}];
  const view=panel(t,[ok,...bad.map(overrides=>({...ok,...overrides}))],false);
  view.sample.onclick();
  await Promise.resolve();
  for (const _ of bad) {
    view.watch.onclick();
    await Promise.resolve();
    assert.equal(view.frames.at(-1),null);
    assert.equal(view.timers.size,0);
    assert.match(view.status.textContent,/No verified response/);
  }
});

test("switching rooms discards late results, including if transport ignores abort",async t=>{
  let done;
  const view=panel(t,[new Promise(resolve=>{done=resolve;})]);
  view.watch.onclick();
  view.signal.abort();
  done(ok);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(view.frames.length,0);
  assert.equal(view.timers.size,0);
  assert.ok(view.requests[0].signal.aborted);
});

test("one-shot and player checks do not retry failed reads",async t=>{
  const view=panel(t,[outage,outage],false);
  view.sample.onclick();
  await Promise.resolve();
  view.watch.onclick();
  await Promise.resolve();
  assert.equal(view.timers.size,0);
  assert.equal(view.requests.length,2);
});

test("backgrounding an in-flight sample stops visibly and never restarts in the foreground",async t=>{
  let release;
  const view=panel(t,[new Promise(resolve=>{release=resolve;}),ok]);
  view.watch.onclick();
  view.doc.hidden=true;
  view.doc.dispatchEvent(new Event("visibilitychange"));
  view.doc.hidden=false;
  view.doc.dispatchEvent(new Event("visibilitychange"));
  release(ok);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(view.frames.length,0);
  assert.equal(view.requests.length,1);
  assert.equal(view.timers.size,0);
  assert.match(view.status.textContent,/stopped/i);
  assert.equal(view.sample.disabled,false);
  view.sample.onclick();
  await Promise.resolve();
  assert.match(view.status.textContent,/Read at/);
});

test("a busy device is not reported as a network outage and gets no retries",async t=>{
  const view=panel(t,[{status:409,code:"RADIO_BUSY"}]);
  view.watch.onclick();
  await Promise.resolve();
  assert.match(view.status.textContent,/busy/i);
  assert.equal(view.timers.size,0);
});

test("continuous monitoring remains bounded even with instant replies",async t=>{
  const view=panel(t,Array(21).fill(ok));
  view.watch.onclick();
  await Promise.resolve();
  for(let i=1;i<20;i++) await view.tick(15000);
  assert.equal(view.requests.length,20);
  assert.equal(view.frames.length,20);
  assert.equal(view.timers.size,0);
  assert.equal(view.sample.disabled,false);
});

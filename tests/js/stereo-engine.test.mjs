import test from "node:test";
import assert from "node:assert/strict";
import {decodeStereo, encodeSide, marker, measureMarker, preview, split} from "../../basswiesn/app/static/js/stereo-engine.mjs";

const data = {rate:44100, left:Int16Array.of(1000,-100,0), right:Int16Array.of(-2000,400,-32768)};

test("dual mono export, independent attenuation, swap and signed trim preserve both tails", () => {
  const pair = split(data,{swap:true, delay:10, gainL:50, gainR:25});
  assert.equal(pair.left.length,444);
  assert.deepEqual(pair.left.slice(0,3),Int16Array.of(-1000,200,-16384));
  assert.deepEqual(pair.right.slice(-3),Int16Array.of(250,-25,0));
  assert(!pair.left.slice(3).some(Boolean));
  assert(!pair.right.slice(0,441).some(Boolean));
  const other = split(data,{delay:-10});
  assert.deepEqual(other.left.slice(-3),data.left);
  assert.deepEqual(other.right.slice(0,3),data.right);
  for (const samples of [pair.left,pair.right]) {
    const saved = decodeStereo(encodeSide(samples,pair.rate));
    assert.deepEqual(saved.left,samples);
    assert.deepEqual(saved.right,samples);
  }
  const wav = encodeSide(data.left,data.rate);
  new DataView(wav).setInt16(46,234,true);
  assert.equal(decodeStereo(wav).right[0],234);
  assert.equal(decodeStereo(wav).left[0],1000);
  const pulses = marker();
  assert.equal(pulses.left.findIndex(Boolean)+48000, pulses.right.findIndex(Boolean));
});

test("incompatible PCM, truncated input, invalid gain, asymmetric and late data fail closed", () => {
  const wav = encodeSide(data.left,44100);
  for (const length of [0,20,45,51]) assert.throws(() => decodeStereo(wav.slice(0,length)));
  for (const offset of [0,4,8,12,16,20,22,24,28,32,34,36,40]) {
    const changed = wav.slice(0);
    new DataView(changed).setUint32(offset,0xffffffff,true);
    assert.throws(() => decodeStereo(changed));
  }
  for (const invalid of [{gainL:101},{gainR:-1},{delay:101},{delay:NaN},{swap:"no"}])
    assert.throws(() => split(data,invalid));
  assert.throws(() => split({...data,left:Int16Array.of(0)}));
});

test("marker timing is relative, not wall-clock latency; reject leakage, missing or repeated pulses", () => {
  for (const delay of [-100,-17,0,9,55,100]) {
    const result = measureMarker(split(marker(),{delay, gainR:50}));
    assert.equal(result.offset,delay);
    assert.equal(result.swapped,false);
    assert(Math.abs(result.relativeDb+6.02) < 0.02);
  }
  assert(measureMarker(split(marker(),{swap:true})).swapped);
  assert.throws(() => measureMarker(split(marker(),{gainL:0})));
  const second = marker();
  second.left.set(second.left.slice(0,12000),24000);
  assert.throws(() => measureMarker(second));
  const mono = marker();
  assert.throws(() => measureMarker({...mono,left:mono.right}));
  const noise = marker();
  noise.right.fill(400);
  assert.throws(() => measureMarker(noise));
});

function fakeContext(crash = false) {
  const nodes = [];
  return {
    nodes, destination:{channelCount:2}, currentTime:42, state:"running",
    createBuffer(_n,count) { return {getChannelData:() => new Float32Array(count)}; },
    createChannelMerger() { return {connect(){}}; },
    createGain() { return {gain:{}, connect(){}}; },
    createBufferSource() {
      const node = {
        connect(_to,_from,ch) { this.channel = ch; },
        start(at) {
          if (crash && this.channel === 1) throw Error("FAULT");
          this.at = at;
        },
        stop() { this.stopped = true; }, disconnect() { this.disconnected = true; },
      };
      nodes.push(node);
      return node;
    },
    async close(){ this.closed = true; }, async resume(){},
  };
}

test("preview checks the configured output, never probes physical channel capacity", () => {
  for (const channels of [1, 0, undefined]) {
    const ctx = fakeContext();
    ctx.destination = {channelCount:channels, maxChannelCount:8};
    assert.throws(() => preview(ctx,marker(),()=>{}),/TWO_OUTPUTS_REQUIRED/);
    assert(ctx.closed && ctx.nodes.length === 0);
  }
  const ctx = fakeContext();
  Object.defineProperty(ctx.destination, "maxChannelCount", {get() { throw Error("unsafe capacity query"); }});
  const stop = preview(ctx,marker(),()=>{});
  assert.equal(ctx.nodes.length,2);
  stop();
});

test("single clock; one side lost stops both without replay", () => {
  const ctx = fakeContext(), reasons = [];
  const stop = preview(ctx,marker(), reason => reasons.push(reason));
  assert.deepEqual(ctx.nodes.map(n => [n.at,n.channel]),[[42.1,0],[42.1,1]]);
  ctx.nodes[0].onended();
  stop();
  assert.deepEqual(reasons, ["lost"]);
  assert(ctx.closed && ctx.nodes.every(n => n.stopped && n.disconnected));
  const broken = fakeContext(true);
  assert.throws(() => preview(broken,marker(),()=>{}),/FAULT/);
  assert(broken.closed && broken.nodes.every(n => n.stopped && n.disconnected));
});

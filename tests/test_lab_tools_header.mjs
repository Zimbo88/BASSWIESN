import test from "node:test";
import assert from "node:assert/strict";
import {audioFileHeader, audioHeader} from "../basswiesn/app/static/js/lab-tools/stream-header.mjs";

test("MP3 bitrate is per frame and incomplete header is not a measurement", () => {
  const raw = new Uint8Array(417);
  raw.set([0xff,0xfb,0x90,0]);
  assert.deepEqual(audioHeader(raw), {codec:"MP3", bitrate_kbps:128, sample_rate_hz:44100});
  assert.equal(audioHeader(raw.slice(0,40)), null);
  raw[2] = 0xff;
  assert.equal(audioHeader(raw), null);
});
test("ADTS core and FLAC streaminfo do not supply a constant bitrate", () => {
  const aac = new Uint8Array([0xff,0xf1,0x4c,0x80,1,0,0,0]);
  assert.deepEqual(audioHeader(aac), {codec:"AAC (ADTS)", bitrate_kbps:null, sample_rate_hz:48000});
  const flac = new Uint8Array(42);
  flac.set([102,76,97,67,0x80,0,0,34]);
  flac.set([10,196,64],18);
  assert.deepEqual(audioHeader(flac), {codec:"FLAC", bitrate_kbps:null, sample_rate_hz:44100});
  assert.equal(audioHeader(flac.slice(0,41)),null);
  assert.equal(audioHeader(new Uint8Array([0,1,2,3,4])),null);
});

function tagged(frame, {version=4, flags=0, size=98305} = {}) {
  const footer = version === 4 && (flags & 16) ? 10 : 0;
  const raw = new Uint8Array(10 + size + footer + frame.length);
  raw.set([73,68,51,version,0,flags, ...[21,14,7,0].map(n => (size >> n) & 127)]);
  if (footer) raw.set([51,68,73,...raw.subarray(3,10)], 10 + size);
  raw.set(frame,10 + size + footer);
  return raw;
}

function mp3() {
  const frame = new Uint8Array(417);
  frame.set([0xff,0xfb,0x90,0]);
  return frame;
}

test("large ID3 tags are skipped rather than loaded, including a verified v2.4 footer", async () => {
  const expected = {codec:"MP3", bitrate_kbps:128, sample_rate_hz:44100};
  for (const options of [{version:2}, {version:3}, {version:4, flags:0x10}]) {
    const raw = tagged(mp3(),options);
    const file = new Blob([raw]);
    const reads = [];
    // The local reader may touch the ID3 header, footer and frame header only.
    const result = await audioFileHeader({size:file.size, slice(start,end) {
      reads.push([start,end]);
      return file.slice(start,end);
    }});
    assert.deepEqual(result, expected);
    assert.deepEqual(audioHeader(raw), expected);
    assert.equal(reads.length, 2);
    assert.deepEqual(reads[0], [0,10]);
    assert.equal(reads[1][0], 10 + 98305);
    assert.ok(reads[1][1] <= file.size - 417 + 42);
  }
});

test("malformed tags cannot lead to a guessed frame or a missing footer", async () => {
  for (const [at,value] of [[3,5], [4,255], [5,1], [6,128], [7,127], [9,255],
    [10+98305,73], [15+98305,0], [19+98305,0]]) {
    const raw = tagged(mp3(),{flags:0x10});
    raw[at] = value;
    assert.equal(audioHeader(raw),null);
    assert.equal(await audioFileHeader(new Blob([raw])),null);
  }
  const clipped = tagged(mp3(), {flags:16});
  for (const raw of [clipped.slice(0,9), clipped.slice(0,98321), clipped.slice(0,-1),
                     tagged(mp3(),{version:3,flags:16}), tagged(mp3(),{size:0})]) {
    assert.equal(audioHeader(raw),null);
    assert.equal(await audioFileHeader(new Blob([raw])),null);
  }
});

test("never report a convincing MP3 sync word inside artwork or seek past EOF", async () => {
  const raw = tagged(new Uint8Array(512));
  raw.set(mp3(), 256);
  assert.equal(await audioFileHeader(new Blob([raw])),null);
  raw.fill(127,6,10); // largest synchsafe tag size, far beyond the file
  const file = new Blob([raw]);
  assert.equal(await audioFileHeader({size:file.size, slice(start,end) {
    assert.deepEqual([start,end],[0,10]);
    return file.slice(start,end);
  }}),null);
});

test("a short slice reports complete frame lengths only; metadata bytes are not payload", async () => {
  const aac = new Uint8Array(512);
  aac.set([0xff,0xf1,0x4c,0x80,64,0,0]);
  const flac = new Uint8Array(42);
  flac.set([102,76,97,67,0x80,0,0,34]);
  flac.set([10,196,64],18);
  for (const frame of [mp3(),aac,flac]) {
    const expected = audioHeader(frame);
    assert.ok(expected);
    for (const sample of [frame, tagged(frame)]) {
      assert.deepEqual(await audioFileHeader(new Blob([sample])),expected);
      assert.equal(await audioFileHeader(new Blob([sample.slice(0,-1)])),null);
    }
  }
});

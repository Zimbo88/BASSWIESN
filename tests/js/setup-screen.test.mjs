import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {fileURLToPath} from 'node:url';
import {crc32, inflateSync} from 'node:zlib';
import {wordmarkPixels} from '../../tools/display_emulator_assets/boot-layout.mjs';
import {setupPixels, setupPng} from '../../tools/display_emulator_assets/setup-screen.mjs';

const renderer = new URL('../../tools/display_emulator_assets/setup-screen.mjs', import.meta.url);

test('setup retains the original BASSWIESN mark, separated from the phone, arrow and speaker', () => {
  const mask = wordmarkPixels(JSON.parse(readFileSync(new URL('./boot-mark.json', renderer))));
  const pixels = setupPixels();
  assert.equal(pixels.length, 12800);
  const lit = [...pixels.keys()].filter(i => pixels[i] !== 0);
  assert.deepEqual(lit.filter(i => i < 38 * 128), mask);
  const icons = lit.filter(i => i >= 38 * 128);
  const parts = [[16, 41, 38, 85], [50, 67, 53, 70], [76, 111, 41, 82]];
  let count = 0;
  for (const [left, right, top, bottom] of parts) {
    const region = icons.filter(i => i % 128 >= left && i % 128 <= right);
    const x = region.map(i => i % 128);
    const y = region.map(i => Math.floor(i / 128));
    assert.deepEqual([Math.min(...x), Math.max(...x), Math.min(...y), Math.max(...y)],
      [left, right, top, bottom]);
    count += region.length;
  }
  assert.equal(icons.length, count, 'no stray pixels in the margins or gaps');
  assert.ok(pixels.every(value => value === 0 || value === 1));
});

test('PNG chunks, palette, checksums and every decoded scanline match the OLED', () => {
  const png = setupPng();
  assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
  let offset = 8;
  const chunks = {};
  for (const name of ['IHDR', 'PLTE', 'IDAT', 'IEND']) {
    const size = png.readUInt32BE(offset);
    const end = offset + 8 + size;
    assert.equal(png.toString('ascii', offset + 4, offset + 8), name);
    assert.equal(png.readUInt32BE(end), crc32(png.subarray(offset + 4, end)));
    chunks[name] = png.subarray(offset + 8, end);
    offset = end + 4;
  }
  assert.equal(offset, png.length);
  assert.equal(chunks.IEND.length, 0);
  assert.deepEqual([...chunks.IHDR], [0, 0, 0, 128, 0, 0, 0, 100, 8, 3, 0, 0, 0]);
  assert.deepEqual([...chunks.PLTE], [0, 0, 0, 255, 255, 255]);
  const rows = inflateSync(chunks.IDAT);
  const pixels = setupPixels();
  assert.equal(rows.length, 12900);
  for (let y = 0; y < 100; y++) {
    assert.equal(rows[y * 129], 0);
    assert.deepEqual(rows.subarray(y * 129 + 1, (y + 1) * 129), pixels.subarray(y * 128, (y + 1) * 128));
  }
});

test('CLI emits only the deterministic PNG and importing is silent', () => {
  const invoke = args => execFileSync(process.execPath, args, {cwd: fileURLToPath(new URL('.', renderer))});
  assert.equal(invoke(['--input-type=module', '-e', 'import "./setup-screen.mjs"']).length, 0);
  const png = invoke([fileURLToPath(renderer)]);
  assert.deepEqual(png, setupPng());
  assert.deepEqual(invoke(['setup-screen.mjs']), png);
});

/** Offline, language-independent setup screen. Never opens a device or firmware file. */
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {crc32, deflateSync} from 'node:zlib';
import {BOOT, wordmarkPixels} from './boot-layout.mjs';

const {width, height} = BOOT;

export function setupPixels() {
  const mark = JSON.parse(readFileSync(new URL('./boot-mark.json', import.meta.url), 'utf8'));
  const pixels = Buffer.alloc(width * height);
  for (const index of wordmarkPixels(mark)) pixels[index] = 1;

  function box(x, y, w, h, radius = 0, ink = 1) {
    if (x < 0 || y < 0 || x + w > width || y + h > height) throw new RangeError('Outside OLED');
    for (let row = 0; row < h; row++) {
      for (let col = 0; col < w; col++) {
        const dx = Math.max(0, radius - Math.min(col, w - 1 - col) - 0.5);
        const dy = Math.max(0, radius - Math.min(row, h - 1 - row) - 0.5);
        if (dx * dx + dy * dy <= radius * radius) pixels[(y + row) * width + x + col] = ink;
      }
    }
  }

  // Phone. Deliberately no checkmark: setup is an invitation, not a result.
  box(16, 38, 26, 48, 5);
  box(18, 40, 22, 44, 3, 0);
  box(25, 42, 8, 2);
  box(24, 80, 10, 2);
  for (let dy = 1; dy <= 11; dy++) {
    for (let dx = 0; dx < dy; dx++) {
      const distance = Math.hypot(dx + 0.5, dy);
      if ((distance >= 9 && distance < 11.5) || (distance >= 4.5 && distance < 7)) {
        box(28 - dx, 67 - dy, 1, 1);
        box(29 + dx, 67 - dy, 1, 1);
      }
    }
  }
  box(27, 65, 4, 4, 2);

  // Arrow to the selected radio, with clear space on both sides.
  box(50, 61, 18, 2);
  for (let step = 0; step < 8; step++) {
    box(65 - step, 60 - step, 3, 2);
    box(65 - step, 62 + step, 3, 2);
  }
  box(76, 41, 36, 42, 5);
  box(78, 43, 32, 38, 3, 0);
  for (const x of [85, 92, 99]) box(x, 47, 4, 2);
  box(82, 54, 24, 24, 12);
  box(84, 56, 20, 20, 10, 0);
  box(90, 62, 8, 8, 4);
  return pixels;
}

function chunk(type, data) {
  const bytes = Buffer.alloc(12 + data.length);
  bytes.writeUInt32BE(data.length);
  bytes.write(type, 4, 'ascii');
  data.copy(bytes, 8);
  bytes.writeUInt32BE(crc32(bytes.subarray(4, -4)), bytes.length - 4);
  return bytes;
}

export function setupPng() {
  // The target expects 8-bit palette indices, even for this two-colour screen.
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width);
  header.writeUInt32BE(height, 4);
  header[8] = 8;
  header[9] = 3;
  const pixels = setupPixels();
  const rows = Buffer.alloc((width + 1) * height); // filter byte 0 precedes each row
  for (let y = 0; y < height; y++) {
    pixels.copy(rows, y * (width + 1) + 1, y * width, (y + 1) * width);
  }
  return Buffer.concat([
    Buffer.from('89504e470d0a1a0a', 'hex'),
    chunk('IHDR', header),
    chunk('PLTE', Buffer.from([0, 0, 0, 255, 255, 255])),
    chunk('IDAT', deflateSync(rows, {level: 9})),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  process.stdout.write(setupPng());
}

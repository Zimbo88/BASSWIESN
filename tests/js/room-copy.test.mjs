import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { roomCopy } from "../../basswiesn/app/static/js/room-copy.mjs";

test("room labels cover the active languages and distinguish all six states", () => {
  const window = {};
  for (const name of ["translations", "language-extension"]) {
    const url = new URL("../../basswiesn/app/static/js/" + name + ".js", import.meta.url);
    runInNewContext(readFileSync(url, "utf8"), { window });
  }
  const expected = Object.keys(window.BasswiesnI18n.catalogs).sort();
  assert.equal(expected.length, 28);
  assert.deepEqual(Object.keys(roomCopy).sort(), expected);
  for (const [locale, words] of Object.entries(roomCopy)) {
    assert.deepEqual(Object.keys(words).sort(), Object.keys(roomCopy.en).sort(), locale);
    assert.ok(Object.values(words).every(v => v?.trim() && !/[<>]/.test(v)), locale);
    const states = ["PLAYING", "PAUSED", "STANDBY", "STOPPED", "STALE", "UNKNOWN"];
    assert.equal(new Set(states.map(k => words[k])).size, states.length, locale);
    if (locale !== "en") assert.notEqual(words.help, roomCopy.en.help, locale);
  }
});

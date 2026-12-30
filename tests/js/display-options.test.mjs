import assert from "node:assert/strict";
import test from "node:test";
import {displayCopy} from "../../basswiesn/app/static/js/display-options-copy.mjs";

test("native display choices and the distinction between cached and live checks are localized", () => {
  const languages = "de en fr es it pt nl da sv no fi pl cs sk hu ro bg hr sl el tr ru uk ja zh ko th zh-Hant";
  const english = displayCopy("en");
  for (const language of languages.split(" ")) {
    const text = displayCopy(language);
    assert.deepEqual(Object.keys(text).sort(), Object.keys(english).sort());
    assert.ok(Object.values(text).every(item => typeof item === "string" && item.trim()));
    assert.notEqual(text.receipt, text.live);
    assert.match(text.zone, /\[M\].+\[G\]/);
    assert.equal(new Set([text.song, text.title, text.artist, text.station]).size, 4);
    if (language !== "en") assert.notEqual(text.check, english.check);
  }
  assert.equal(displayCopy("unknown"), english);
  assert.equal(displayCopy("constructor"), english);
});

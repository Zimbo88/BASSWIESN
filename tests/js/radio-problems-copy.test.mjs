import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";
import { airplayReadbackCopy, problemCopy } from "../../basswiesn/app/static/js/radio-problems-copy.mjs";

const fields = "title intro all refresh loading empty failed warning error details unknown".split(" ");
const issues = "source provider stream unreachable readback group metadata playback reporting generic".split(" ");

test("every active UI language has plain, distinct observations and next steps", () => {
  const window = {};
  for (const name of ["translations", "language-extension"]) {
    const url = new URL("../../basswiesn/app/static/js/" + name + ".js", import.meta.url);
    runInNewContext(readFileSync(url, "utf8"), { window });
  }
  const languages = Object.keys(window.BasswiesnI18n.catalogs);
  assert.equal(languages.length, 28);
  const english = problemCopy("en");
  for (const language of languages) {
    const copy = problemCopy(language);
    const observations = airplayReadbackCopy(language);
    if (language !== "en") assert.notEqual(observations, airplayReadbackCopy("en"), language);
    assert.deepEqual(Object.keys(observations).sort(), [
      "NORMALIZATION", "CORRECTION", "SELECTION_POLL", "STANDBY", "INVALID_SOURCE",
      "OTHER_SOURCE", "INCOMPLETE_ITEM", "ITEM_CONFLICT",
    ].sort(), language);
    for (const text of Object.values(observations)) {
      assert.ok(text.trim().length && !/[<>]/.test(text), language);
    }
    assert.deepEqual(Object.keys(copy).sort(), [...fields, "issues"].sort(), language);
    assert.deepEqual(Object.keys(copy.issues).sort(), [...issues].sort(), language);
    const text = fields.map(key => copy[key]);
    assert.match(copy.intro, /7.*100/u, language);
    assert.equal(new Set(text).size, fields.length, language);
    assert.equal(new Set(issues.map(key => copy.issues[key][0])).size, issues.length, language);
    if (language !== "en") assert.notEqual(copy.empty, english.empty, language);
    for (const key of issues) {
      const pair = copy.issues[key];
      assert.ok(Array.isArray(pair) && pair.length === 2, language + ":" + key);
      assert.notEqual(pair[0], pair[1], language + ":" + key);
      if (language !== "en") {
        assert.notEqual(pair[0], english.issues[key][0], language + ":" + key);
        assert.notEqual(pair[1], english.issues[key][1], language + ":" + key);
      }
      text.push(...pair);
    }
    assert.ok(text.every(value => typeof value === "string" && value.trim() && !/[<>{}]/u.test(value)), language);
    assert.match(copy.issues.source[1], /AirPlay/u, language);
    assert.match(copy.issues.source[1], /Apple/u, language);
  }
});

test("language variants and English fallback match the web UI", () => {
  for (const [variant, canonical] of [
    ["de-DE", "de"], [" de_AT.UTF-8 ", "de"], ["nb-NO", "no"], ["pt_BR", "pt"],
    ["ZH-Hant", "zh-Hant"], ["zh-Hant-TW", "zh-Hant"], ["zh_TW", "zh-Hant"],
    ["zh-HK", "zh-Hant"], ["zh-MO", "zh-Hant"], ["zh-Hans-HK", "zh"], ["zh-CN", "zh"],
  ]) assert.equal(problemCopy(variant), problemCopy(canonical), variant);
  assert.notEqual(problemCopy("zh").empty, problemCopy("zh-Hant").empty);
  for (const language of [null, undefined, "", 42, "xx", "constructor", "__proto__", "toString"]) {
    assert.equal(problemCopy(language), problemCopy("en"));
    assert.equal(airplayReadbackCopy(language), airplayReadbackCopy("en"));
  }
});

test("a report is not a live check, and missing confirmation is not proof of failure", () => {
  const copy = problemCopy("de");
  assert.match(copy.intro, /kein Live-Test/iu);
  assert.match(copy.empty, /kein Nachweis/iu);
  assert.match(copy.issues.source[0], /Quelle nicht bestätigt/u);
  assert.match(copy.issues.source[1], /Preset/u);
  assert.match(copy.issues.readback[1], /vor.*erneut/iu);
  assert.match(copy.issues.playback[0], /fehlgeschlagen oder abgebrochen/iu);
  assert.match(copy.issues.playback[1], /anderen Sender/iu);
  assert.match(copy.issues.reporting[0], /Statusbericht.*unvollständig/iu);
  assert.match(copy.issues.reporting[1], /Wiedergabe kann trotzdem funktionieren.*Anzeige.*Radio/iu);
});

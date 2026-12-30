import test from "node:test";
import assert from "node:assert/strict";
import {languages, navigation, sections} from "../basswiesn/app/static/js/lab-tools/navigation.mjs";

test("the radio hub offers the same eight sections in every BASSWIESN language",async () => {
  globalThis.window = {};
  await import("../basswiesn/app/static/js/translations.js");
  await import("../basswiesn/app/static/js/language-extension.js");
  assert.deepEqual(new Set(languages),new Set(window.BasswiesnI18n.languages));
  assert.equal(languages.length,28);
  assert.equal(sections.length,8);
  for (const language of languages) {
    const labels = navigation(language);
    assert.deepEqual(Object.keys(labels),["title","device","section","refresh","empty",...sections]);
    assert.equal(new Set(sections.map(key => labels[key])).size,sections.length);
    for (const [k,v] of Object.entries(labels)) {
      assert.ok(v?.trim() && v === v.trim() && !/[<>]/.test(v),language + ":" + k);
    }
    if (language !== "en") assert.notEqual(labels.title,navigation("en").title);
  }
  assert.equal(navigation("unavailable"),navigation("en"));
  assert.equal(navigation("de").title,"Radiozentrale");
});

import test from "node:test";
import assert from "node:assert/strict";
import {loadTranslator, translator} from "../basswiesn/app/static/js/lab-tools/dictionary.mjs";
import {languages, navigation} from "../basswiesn/app/static/js/lab-tools/navigation.mjs";

test("Parallel language changes keep room controls and protocol values independent", async () => {
  const lookups = await Promise.all(languages.map(lang => loadTranslator(null, lang)));
  for (const [index, t] of lookups.entries()) {
    const lang = languages[index];
    assert.equal(t("de", "en"), lang === "de" ? "de" : "en");
    assert.equal(t("Gerät", "Device"), navigation(lang).device);
    assert.equal(t("1,5 s", "1.5 s"), new Intl.NumberFormat(lang).format(1.5) + " s");
    const translated = t("Radio jetzt lesen", "Read radio now");
    assert.equal(typeof translated, "string");
    if (lang !== "en") assert.notEqual(translated, "Read radio now", lang);
  }
  assert.equal(lookups[languages.indexOf("fr")]("Zweite Taste", "Second key"), "Deuxième touche");
  assert.equal(lookups[languages.indexOf("ja")]("Zweite Taste", "Second key"), "2番目のキー");
});

test("An unavailable catalogue still provides common labels and an English fallback", async () => {
  const t = translator({vocabulary: {fr: {save: "Enregistrer"}}}, "fr");
  assert.equal(t("Speichern", "Save"), "Enregistrer");
  assert.equal(t("Fehlt", "Missing"), "Missing");
  const unknown = await loadTranslator({}, "../absent");
  assert.equal(unknown("Gerät", "Device"), "Device");
});

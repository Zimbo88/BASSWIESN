#!/usr/bin/env node
/* Offline catalog audit; English-equivalent is not proof of missing translation. */
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm");
const root = path.resolve(__dirname, "..");
const sandbox = {window: {}, console: {warn() {}}};
vm.createContext(sandbox);
const read = file => fs.readFileSync(path.join(root, file), "utf8");
for (const file of ["translations", "language-extension", "locale-301", "locale-302", "locale-radio", "help-content"]) {
  vm.runInContext(read(`basswiesn/app/static/js/${file}.js`), sandbox, {timeout:1000});
}
const i = sandbox.window.BasswiesnI18n;
const scopes = {};
for (const [name, file, variable, indent] of [
  ["remote", "remote.js", "messages", ""], ["restarts", "reboots.js", "messages", "  "],
  ["workbench", "js/lab-workbench.js", "words", "  "], ["dlna", "js/dlna-library.js", "copy", "  "]
]) {
  const source = read("basswiesn/app/static/" + file);
  const marker = `const ${variable} = {`;
  const start = source.indexOf(marker) + marker.length - 1;
  const end = source.indexOf(`\n${indent}};`, start) + 1 + indent.length;
  if (start < marker.length - 1 || end < start) throw Error("Catalog declaration not found: " + name);
  scopes[name] = vm.runInContext("(" + source.slice(start, end + 1) + ")", sandbox, {timeout:1000});
}
const report = {scope:"Common catalog, setup choices, remote, restarts, LAB workbench, LAB radio tools, DLNA, help vocabulary and tutorials. Not a whole-application native-language certification.",
  english_equivalent:"Includes correct shared technical terms as well as fallback. Counts are not quality percentages.", languages:{}, errors:[]};
if (i.languages.length !== 28 || new Set(i.languages).size !== i.languages.length) report.errors.push("Expected 28 distinct locales");
if (new Set(i.keys).size !== i.keys.length) report.errors.push("Duplicate common keys");
// A dangling alias otherwise renders an internal key instead of English.
const aliases = read("basswiesn/app/static/js/translations.js").match(/const sourceAliases = (\{[\s\S]*?\n  \});/);
if (!aliases) throw Error("Source alias declaration not found");
for (const [source, key] of Object.entries(vm.runInContext("(" + aliases[1] + ")", sandbox, {timeout:1000}))) {
  if (!i.catalogs.en[key]) report.errors.push("Unresolved UI alias: " + source + " → " + key);
}
const placeholders = value => (String(value).match(/\{[a-zA-Z0-9_]+\}|%[sd]/g) || []).sort().join(",");
// The radio tools and LAB hub use the same literal t(de, en) contract.
// Fail if a new non-literal call would escape this audit. Translation applies
// to UI literals only, never device names or user-supplied log text.
const radioPairs = [], hubPairs = [];
const scripts = "basswiesn/app/static/js/";
function collectPairs(file, target) {
  const source = read(scripts + file);
  const pairs = [...source.matchAll(/\bt\(\s*("(?:[^"\\]|\\.)*")\s*,\s*("(?:[^"\\]|\\.)*")\s*\)/g)];
  if ((!pairs.length && target === radioPairs) || pairs.length !== [...source.matchAll(/\bt\s*\(/g)].length) {
    report.errors.push(file + ": not every t(de,en) call is auditable");
  }
  for (const match of pairs) {
    const [de, en] = match.slice(1).map(text => JSON.parse(text));
    if (!de.trim() || !en.trim() || placeholders(de) !== placeholders(en)) report.errors.push(file + ": incomplete pair: " + en);
    target.push({file, de, en});
  }
}
for (const file of fs.readdirSync(path.join(root, scripts)).filter(name => /^smart-.*\.js$/.test(name))) {
  collectPairs(file, radioPairs);
}
for (const file of fs.readdirSync(path.join(root, scripts, "lab-tools")).filter(name => name.endsWith(".mjs"))) {
  collectPairs("lab-tools/" + file, hubPairs);
}
if (!hubPairs.length) report.errors.push("Missing radio hub labels");
for (const [index, phrase] of i.radioLabels.en.entries()) {
  if (!radioPairs.some(({de, en}) => phrase === en && de === i.radioLabels.de[index])) {
    report.errors.push("Radio label no longer matches the UI: " + phrase);
  }
}
if (i.radioCopy("unsupported", "Deutsch", "English") !== "English") report.errors.push("Radio fallback must be English");
function checkRadioLabels(lang, row) {
  const safety = i.stationSafety(lang), replay = scopes.workbench[lang];
  for (const [section, values, fields] of [
    ["stationSafety", safety, ["standby","alternative","blocked","exceeded"]],
    ["workbench", replay, ["replay","replayAsk","replayMax","replayHint","replayLimit","replayUnconfirmed"]]
  ]) {
    const english = section === "stationSafety" ? i.stationSafety("en") : scopes.workbench.en;
    for (const field of fields) {
      const value = values?.[field];
      if (!value?.trim() || (lang !== "en" && value === english[field]) || /[<>{}\r\n]/.test(value)
          || placeholders(value) !== placeholders(english[field])) {
        report.errors.push(lang + ":" + section + ":missing or unsafe warning:" + field);
      }
    }
  }
  if (replay?.replay?.match(/\d+/g)?.join(",") !== "1") report.errors.push(lang + ":incorrect replay limit");
  if (!i.volumeHint[lang]?.trim()) report.errors.push(lang + ": missing volume hint");
  const labels = i.radioLabels[lang];
  if (!labels || labels.length !== i.radioLabels.en.length || labels.some(text => !text.trim())
      || new Set(labels).size !== labels.length) {
    report.errors.push(lang + ": incomplete or duplicate radio labels");
    return;
  }
  row.radio_tools = {native_labels:labels.length, checked_calls:radioPairs.length, english_fallback:[]};
  row.radio_hub = {checked_calls:hubPairs.length, english_fallback:[]};
  const shared = {Yes:i.vocabulary[lang].yes, No:i.vocabulary[lang].no, Stop:i.extraTerms[lang][1],
    "Select a radio":i.vocabulary[lang].select};
  for (const {file, de, en} of [...radioPairs, ...hubPairs]) {
    const translated = i.radioCopy(lang, de, en);
    const native = labels[i.radioLabels.en.indexOf(en)] ?? shared[en];
    const expected = lang === "de" ? de : lang === "en" ? en : native ?? en;
    if (translated !== expected || !translated.trim() || placeholders(translated) !== placeholders(en)) {
      report.errors.push(lang + ":" + file + ": wrong radio label or fallback: " + en);
    }
    if (!native && lang !== "de" && lang !== "en" && en !== "en") {
      if (file === "smart-lab.js") report.errors.push(lang + ":missing radio status label: " + en);
      const section = file.startsWith("lab-tools/") ? row.radio_hub : row.radio_tools;
      section.english_fallback.push(file + ": " + en);
    }
  }
}
const sameKeys = (a,b) => JSON.stringify(Object.keys(a || {}).sort()) === JSON.stringify(Object.keys(b).sort());
const samples = [...new Set(Object.values(i.catalogs).flatMap(Object.values)
  .concat(Object.values(i.vocabulary).flatMap(Object.values),Object.values(i.extraTerms).flat(),
    Object.values(sandbox.window.Basswiesn302Catalogs).flatMap(Object.values)))];
for (const lang of i.languages) {
  i.setLanguage(lang);
  const nav = i.navigation(lang);
  const outcomes = i.playbackOutcomes();
  const metrics = ["today", "starts", "stops", "failures", "timer", "rate", "pending", "success"];
  const metricLabels = metrics.map(key => outcomes[key]);
  if (new Set(metricLabels).size !== metrics.length ||
      metricLabels.some(label => !label?.trim() || placeholders(label)) ||
      JSON.stringify(outcomes) !== JSON.stringify(i.playbackOutcomes(lang)) ||
      (lang !== "en" && outcomes.today === i.playbackOutcomes("en").today))
    report.errors.push(lang + ":playbackOutcomes:missing or ambiguous statistics labels");
  const setup = i.setupPresentation(lang);
  if (!sameKeys(setup, i.setupPresentation("en")) || !setup.restoreBlocked || !setup.details)
    report.errors.push(lang + ":setup:incomplete mode guidance");
  // The confirmation builds device names, selections and addresses separately.
  // These labels must not inject placeholders or imply an unknown address matches.
  const confirmation = ["target", "same", "different", "unknown", "cached",
    "confirmSetup", "confirmPatch", "confirmRestore", "confirmAudio", "confirmContinue"];
  const lines = confirmation.map(key => setup[key]);
  if (new Set(lines).size !== lines.length || lines.some(line => !line?.trim() || /[{}<>\r\n]|%[sd]/.test(line)))
    report.errors.push(lang + ":setup:missing, duplicate or unsafe confirmation text");
  if (!setup.confirmPatch?.includes("SSH") || setup.confirmAudio?.match(/\d+/g)?.join(",") !== "1")
    report.errors.push(lang + ":setup:missing SSH requirement or incorrect test volume");
  const help = [setup.normalHelp, setup.patchHelp, setup.availabilityHelp, setup.restoreHelp];
  if (help.some(text => !text?.trim()) || new Set(help).size !== help.length ||
      !setup.patchHelp?.includes("SSH") || !setup.availabilityHelp?.includes("SoundTouch 10") ||
      !setup.guidance?.includes("LAB")) report.errors.push(lang + ":setup:incomplete patch help");
  const modes = [setup.modeNormal, setup.modePatched, setup.modeOriginal];
  if (modes.some(label => !label?.trim()) || new Set(modes).size !== 3 || !setup.empty?.includes(setup.modeNormal))
    report.errors.push(lang + ":setup:missing or ambiguous short labels");
  if (new Set([setup.normal, setup.patched, setup.original]).size !== 3 ||
      !setup.patched?.includes("BASSWIESN")) report.errors.push(lang + ":ambiguous setup choices");
  for (const [field, value] of Object.entries(setup)) {
    if (!value?.trim() || (lang !== "en" && value === i.setupPresentation("en")[field]))
      report.errors.push(lang + ":setup:missing native label:" + field);
  }
  const hints = i.formHints();
  for (const name of ["scheduleName", "lanAddress"]) {
    if (!hints[name]?.trim() || (lang !== "en" && hints[name] === i.formHints("en")[name])) {
      report.errors.push(`${lang}:formHints:${name}:missing native hint`);
    }
  }
  const views = ["start", "setup", "radios", "status", "remote_control", "stations", "presets",
    "multiroom", "alarms", "device_settings", "about_basswiesn", "settings", "backup_title",
    "logs", "diagnostics", "lab"].map(key => i.catalogs[lang]?.[key]);
  views.push(nav.features, nav.media, nav.display, nav.config, "Telnet");
  if (new Set(views).size !== views.length || views.some(label => !label?.trim())) {
    report.errors.push(`${lang}:navigation:empty or ambiguous page name`);
  }
  for (const name of ["menu", "choose", "features", "media", "display", "config", "mode"]) {
    if (!nav[name]?.trim()) report.errors.push(`${lang}:navigation:${name}:empty`);
  }
  const row = {common_entries:0, common_different_from_english:0, scoped_entries:0,
    scoped_different_from_english:0, help_vocabulary:0, tutorials:0, tutorial_steps:0,
    english_equivalent:[]};
  row.setup_labels = Object.keys(setup).length;
  checkRadioLabels(lang, row);
  if (!sameKeys(i.catalogs[lang], i.catalogs.en)) report.errors.push(lang + ":common:key mismatch");
  for (const key of i.keys) {
    row.common_entries++;
    const value = i.catalogs[lang]?.[key];
    if (!value?.trim()) report.errors.push(`${lang}:common:${key}:empty`);
    if (placeholders(value) !== placeholders(i.catalogs.en[key])) report.errors.push(lang + ":placeholder mismatch:" + key);
    if (value !== i.catalogs.en[key]) row.common_different_from_english++;
    else if (lang !== "en") row.english_equivalent.push(`common:${key}`);
  }
  for (const [name, catalog] of Object.entries(scopes)) {
    const translated = i.scoped(catalog);
    for (const [key, value] of Object.entries(translated)) {
      row.scoped_entries++;
      if (value == null || value === "") report.errors.push(`${lang}:${name}:${key}:empty`);
      if (JSON.stringify(value) !== JSON.stringify(catalog.en[key])) row.scoped_different_from_english++;
      else if (lang !== "en") row.english_equivalent.push(`${name}:${key}`);
    }
  }
  const vocab=i.vocabulary[lang], terms=i.extraTerms[lang], tutorials=sandbox.window.BasswiesnHelpContent[lang];
  if (!sameKeys(vocab, i.vocabulary.en) || Object.keys(vocab || {}).length !== 52 ||
      terms?.length !== 35 || [...Object.values(vocab || {}), ...(terms || [])].some(v => !v?.trim()) ||
      !sameKeys(tutorials, sandbox.window.BasswiesnHelpContent.en) || Object.keys(tutorials || {}).length !== 10) {
    report.errors.push(lang+":missing help catalog");
  }
  row.help_vocabulary=Object.keys(vocab || {}).length+(terms?.length || 0);
  row.tutorials=Object.keys(tutorials || {}).length;
  row.tutorial_steps=Object.values(tutorials || {}).flat().length;
  const notes=sandbox.window.BasswiesnPageNotes;
  if (!sameKeys(notes[lang], notes.en) || Object.keys(notes.en).length !== 15 ||
      Object.entries(notes[lang]).some(([key,text]) => !text?.trim() || (lang !== "en" && text === notes.en[key]))) {
    report.errors.push(lang + ":missing native page hint");
  }
  row.page_notes=Object.keys(notes[lang] || {}).length;
  // The product name can be inflected, e.g. Polish "iPhonie".
  if (!["BASSWIESN", "AP2", "iPhon"].every(term => tutorials?.airplay?.join(" ").includes(term))) {
    report.errors.push(lang + ":AirPlay help must distinguish the temporary receiver");
  }
  const learning=sandbox.window.Basswiesn302Catalogs;
  row.offline_tools_native_entries=Object.keys(learning[lang] || {}).length;
  row.offline_tools_english_fallback=[];
  for(const key of Object.keys(learning.en)) {
    const expected = learning[lang]?.[key] || learning.en[key];
    if(!expected?.trim() || i.word302(key) !== expected || placeholders(expected) !== placeholders(learning.en[key]))
      report.errors.push(lang+":offline-tools:invalid:"+key);
    if(!learning[lang]?.[key]) row.offline_tools_english_fallback.push(key);
  }
  // Japanese also specifies how many profiles to remove ("1 件").
  if (learning[lang]?.PROFILE_LIMIT?.match(/\d+/)?.[0] !== "30")
    report.errors.push(lang+":incorrect profile limit");
  for (const steps of Object.values(tutorials || {})) {
    if (steps.length !== 3 || steps.some(value => !value.trim())) report.errors.push(lang+":empty tutorial");
  }
  // Translation observers must reach a fixed point, never oscillate.
  for (const source of samples) {
    let value=source; const seen=new Set();
    for(let attempt=0; attempt<10; attempt++) {
      const next=i.dynamic(value);
      if(next===value) break;
      if(seen.has(next) || attempt===9) {report.errors.push(lang+":unstable phrase:"+source); break;}
      seen.add(value); value=next;
    }
  }
  report.languages[lang]=row;
}
async function checkHub() {
  const {translator, loadTranslator} = await import("../basswiesn/app/static/js/lab-tools/dictionary.mjs");
  const keys = new Set(hubPairs.map(pair=>pair.en));
  let reference;
  for (const lang of i.languages) {
    if (lang === "de" || lang === "en") continue;
    const raw = read(scripts + "lab-tools/locales/" + lang + ".mjs");
    const dictionary = JSON.parse(raw.trim().replace(/^export default /, "").replace(/;$/, ""));
    if (reference && !sameKeys(reference, dictionary)) report.errors.push(lang+":hub catalogue mismatch");
    reference = dictionary;
    if (Object.keys(dictionary).length !== raw.split("\n").filter(line=>line.startsWith('  "')).length)
      report.errors.push(lang+":duplicate or malformed hub entry");
    for (const [en,value] of Object.entries(dictionary)) {
      if (!keys.has(en) || typeof value !== "string" || !value.trim() || /[<>&\r\n]/.test(value)
          || placeholders(en) !== placeholders(value)) report.errors.push(lang+":invalid hub label: "+en);
    }
    const lookup = await loadTranslator(i,lang);
    const missing = Symbol("fallback");
    const diagnostic = translator({...i,radioCopy:()=>missing},lang,dictionary);
    const section = report.languages[lang].radio_hub;
    section.english_fallback = [];
    for (const {file,de,en} of hubPairs) {
      const actual = lookup(de,en);
      const expected = diagnostic(de,en);
      if (expected === missing) {
        if (en !== "en" && i.radioCopy(lang,de,en) === en) section.english_fallback.push(file+": "+en);
      } else if (actual !== expected) report.errors.push(lang+":hub load mismatch: "+en);
    }
    if (section.english_fallback.length) {
      report.errors.push(lang+":missing radio hub translations: "+section.english_fallback.join("; "));
    }
  }
}
checkHub().then(() => {
  if (process.argv.includes("--check")) {
    if(report.errors.length) {console.error(JSON.stringify(report.errors)); process.exitCode=1;}
    else console.log(`PASS: ${Object.keys(report.languages).length} locales; ${hubPairs.length} radio hub labels, help, tutorial parity, fallback and fixed-point checks.`);
  } else console.log(JSON.stringify(report, null, 2));
}).catch(error=>{console.error(error);process.exitCode=1;});

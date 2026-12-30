import assert from "node:assert/strict";
import test from "node:test";

import { createPresetActions } from "../../basswiesn/app/static/js/preset-actions.mjs";
import { createPresetPanel } from "../../basswiesn/app/static/js/preset-panel.mjs";
import { createStationCatalogue, filterStations } from "../../basswiesn/app/static/js/station-catalogue.mjs";
import { createStationStart } from "../../basswiesn/app/static/js/station-start.mjs";
import { dlnaStartMessage } from "../../basswiesn/app/static/js/dlna-start.mjs";
import { languages } from "../../basswiesn/app/static/js/lab-tools/navigation.mjs";

function deferred() {
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  return { wait, release };
}

function fixture() {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) elements.set(id, Object.assign(new EventTarget(), {
      value: "", textContent: "", querySelectorAll: () => [], isConnected: true, dataset: {},
    }));
    return elements.get(id);
  }
  element("preset-device-select").value = "A";
  element("station-play-device").value = "A";
  element("station-play-select").value = "7";
  const state = {
    devices: [{ device_id: "A", name: "Kitchen" }],
    stations: [{ id: 7, name: "Music", stream_url: "http://audio.invalid/radio", catalog_revision: "v1" }],
    presetOwner: "A",
  };
  return {
    element, state, document: { getElementById: element, body: { classList: { contains: () => false } } },
    uiCopy: (_de, en) => en, text: String, escapeHtml: String, confirm: () => true,
    selectedDeviceId: () => element("preset-device-select").value,
    pendingStationActions: new Set(), pendingPresetActions: new Set(),
    stationStartVolume: () => null, stationPreview: element("station-preview"),
    showToast: () => {}, showApiError: assert.fail,
    commit: (presets, status) => { state.presets = presets; state.presetStatus = status; },
  };
}

function switchTo(element, id) {
  element.value = id;
  element.dispatchEvent(new Event("change"));
}

test("online search: a stale response cannot replace the newer query, even if abort was ignored", async () => {
  const ui = fixture();
  const old = deferred();
  let signal;
  const catalogue = createStationCatalogue({ ...ui, getJson: (url, options) => {
    if (url.endsWith("old")) {
      signal = options.signal;
      return old.wait;
    }
    return ui.state.stations;
  } });
  assert.deepEqual(filterStations(ui.state.stations, " MUsIc "), ui.state.stations);
  assert.deepEqual(filterStations(ui.state.stations, "AUDIO.invalid"), ui.state.stations);
  // The reserve / playlist panels use reference equality to detect catalogue changes.
  assert.equal(catalogue.filteredStations(""), ui.state.stations);
  const first = catalogue.searchOnline("old");
  await catalogue.searchOnline("new");
  old.release([{ name: "Old" }]);
  await first;
  assert.ok(signal.aborted);
  assert.deepEqual(ui.state.onlineStations, ui.state.stations);
  assert.match(ui.element("online-station-results").innerHTML, /Music/);
  assert.equal(ui.element("online-station-message").textContent, "1 station found.");
});

test("cancelled live check cannot label a different device or replace a new passive read", async () => {
  const ui = fixture();
  const probe = deferred();
  const calls = [];
  const panel = createPresetPanel({ ...ui, getJson: url => {
    calls.push(url);
    if (url.endsWith("?probe=true")) return probe.wait;
    return url.endsWith("/status") ? { device_id: "B" } : [];
  } });
  const first = panel.load("A", true);
  await Promise.resolve();
  const label = ui.element("preset-checker-message");
  assert.match(label.textContent, /Checking/);
  switchTo(ui.element("preset-device-select"), "B");
  await panel.load("B", new Event("change"));
  probe.release({ device_id: "A", probe_performed: true });
  await first;
  assert.deepEqual(calls, ["/api/presets/A", "/api/presets/A/status?probe=true", "/api/presets/B", "/api/presets/B/status"]);
  assert.equal(ui.state.presetStatus.device_id, "B");
  assert.equal(label.textContent, "");
});

test("probe label requires matching identity and actual probe; failures clear progress", async () => {
  const ui = fixture();
  let report = { device_id: "A", probe_performed: false };
  const panel = createPresetPanel({ ...ui, getJson: url => url.includes("/status") ? report : [] });
  const label = ui.element("preset-checker-message");
  await panel.load("A", true);
  assert.match(label.textContent, /not confirmed/);
  report = { device_id: "A", probe_performed: true };
  await panel.load("A", true);
  assert.match(label.textContent, /Check finished/);
  report = { device_id: "B", probe_performed: true };
  await assert.rejects(panel.load("A", true), /identity mismatch/);
  assert.equal(label.textContent, "");
});

test("saved DLNA stations explain the exact preflight stop for previews and starts", async () => {
  for (const [code, de, en] of [
    ["DLNA_LAB_REQUIRED", /ältere Server.*LAB-Modus/, /older server.*LAB mode/],
    ["DLNA_MODE_REQUIRED", /Easy, Standard oder LAB/, /Easy, Standard or LAB/],
    ["DLNA_DISABLED", /Aktiviere die DLNA-Bibliothek/, /Enable the DLNA library/],
    ["DLNA_REIMPORT_REQUIRED", /Importiere diesen Titel erneut/, /Import this track again/],
    ["DLNA_AUDIO_PROFILE_UNAVAILABLE", /DLNA-Test.*16-Bit-Version/, /DLNA tests.*16-bit version/],
  ]) {
    for (const language of languages) {
      const notice = dlnaStartMessage(code, language);
      assert.match(notice, /DLNA/);
      if (code === "DLNA_AUDIO_PROFILE_UNAVAILABLE") {
        assert.match(notice, /16/);
        assert.doesNotMatch(notice, /FLAC|WAV|ALAC/i);
      }
      assert.doesNotMatch(notice, /\{library\}|undefined/);
      if (language !== "en") assert.notEqual(notice, dlnaStartMessage(code, "en"));
    }
    assert.equal(dlnaStartMessage(code, "unknown"), dlnaStartMessage(code, "en"));
    for (const [web_language, expected] of [["de", de], ["en", en]]) {
      for (const preview of [true, false]) {
        const ui = fixture();
        ui.state.systemSettings = { web_language };
        const detail = { device_id: "A", station_id: 7, code, status: "BLOCKED",
          radio_contacted: false, reconciliation_required: false };
        const alerts = [];
        let posts = 0;
        const start = createStationStart({ ...ui, showToast: (...args) => alerts.push(args),
          refreshReachability: assert.fail,
          postJson: async () => { posts++; throw { status: 409, payload: { detail } }; } });
        await start.playStation("7", preview);
        const message = ui.element("station-play-output").textContent;
        assert.match(message, expected);
        if (code === "DLNA_DISABLED") assert.match(message, web_language === "de" ? /Musikbibliothek/ : /Music library/);
        assert.match(message, web_language === "de" ? /Kein Radio wurde kontaktiert/ : /No radio was contacted/);
        assert.deepEqual(alerts, [[message, "warning"]]);
        assert.equal(posts, 1);
        assert.equal(ui.pendingStationActions.size, 0);
      }
    }
  }
});

test("station start: changing volume policy during confirmation blocks dispatch", async () => {
  const ui = fixture();
  let level = 1;
  let calls = 0;
  const start = createStationStart({ ...ui, postJson: () => { calls++; },
    stationStartVolume: () => level, confirm: () => { level = 3; return true; } });
  await start.playStation(7, false);
  assert.equal(calls, 0);
  assert.equal(ui.pendingStationActions.size, 0);
});

test("station start: navigation away and back cannot reuse an old completion or send twice", async () => {
  const ui = fixture();
  const pending = deferred();
  const calls = [];
  const start = createStationStart({ ...ui, postJson: (url, body) => { calls.push([url, body]); return pending.wait; } });
  const first = start.playStation(7, false);
  await start.playStation(7, false);
  assert.deepEqual(calls, [["/api/devices/A/stations/7/play", { dry_run: false, trigger: "webui", trigger_type: "station" }]]);
  switchTo(ui.element("station-play-device"), "B");
  switchTo(ui.element("station-play-device"), "A");
  pending.release({ device_id: "A", station_id: 7, verified: false });
  await first;
  assert.equal(ui.element("station-play-output").textContent, "");
  assert.equal(ui.pendingStationActions.size, 0);
});

function slotEvent(type, dataset) {
  const button = { dataset, isConnected: true, disabled: false };
  return { target: { closest: selector => selector === type ? button : null } };
}

const blockedMove = {
  error: "preset_selection_conflict", button: 6, conflicting_button: 3,
  radio_write_count: 0, local_saved: false, conflict_scope: "radio",
  reconciliation_required: false, verified: false, automatic_retry: false,
};

test("preset editor distinguishes a blocked move from an uncertain write", async () => {
  for (const change of [null, { radio_write_count: 1 }, { button: 2 }, { conflicting_button: 6 },
    { automatic_retry: true }, { verified: true }, { conflict_scope: "batch" }]) {
    const ui = fixture();
    const form = { querySelector: () => null, elements: { button: { value: "6" }, station_id: { value: "7" } } };
    const detail = { ...blockedMove, ...change };
    let attempts = 0;
    let uncertain = 0;
    let reads = 0;
    const actions = createPresetActions({ ...ui,
      loadPresetsForSelectedDevice: async () => { reads++; },
      FormData: class { entries() { return Object.entries({ device_id: "A", button: "6", station_id: "7" }); } },
      setFormBusy() {}, showApiError() { uncertain++; },
      postJson: async () => { attempts++; throw { status: 409, payload: { detail } }; },
    });
    await actions.saveSlot({ preventDefault() {}, currentTarget: form });
    const text = ui.element("preset-form-status").textContent;
    assert.match(text, change ? /Save not confirmed/ : /preset 3.*move.*preset 6.*Nothing changed/);
    assert.equal(uncertain, change ? 1 : 0);
    assert.equal(reads, change ? 0 : 1);
    assert.equal(attempts, 1);
    assert.equal(ui.pendingPresetActions.size, 0);
  }
});

test("profile and clone identify conflicting slots without claiming a partial copy", async () => {
  for (const method of ["applyProfile", "clone"]) {
    const ui = fixture();
    const data = method === "clone" ? { source_device_id: "B", target_device_id: "A" }
      : { profile_id: "4", device_id: "A" };
    const form = { querySelector: () => null, elements: { namedItem: k => ({ value: data[k] }) } };
    const detail = { ...blockedMove, conflict_scope: "batch" };
    let attempts = 0;
    const actions = createPresetActions({ ...ui,
      FormData: class { entries() { return Object.entries(data); } get(k) { return data[k]; } },
      loadPresetsForSelectedDevice: async () => {},
      setFormBusy() {},
      postJson: async () => { attempts++; throw { status: 409, payload: { detail } }; },
    });
    await actions[method]({ preventDefault() {}, currentTarget: form });
    const output = ui.element(method === "clone" ? "preset-clone-output" : "preset-result");
    assert.match(output.textContent, /Presets 3 and 6.*same station.*Nothing changed/);
    assert.equal(attempts, 1);
    assert.equal(ui.pendingPresetActions.size, 0);
  }
});

test("delete confirmation pins the slot and selection including navigation away and back", async () => {
  const ui = fixture();
  const event = slotEvent("[data-delete-preset]", { deletePreset: "1", presetRevision: "4" });
  let calls = 0;
  const actions = createPresetActions({ ...ui, deleteJson: () => { calls++; }, confirm: () => {
    switchTo(ui.element("preset-device-select"), "B");
    switchTo(ui.element("preset-device-select"), "A");
    return true;
  } });
  await actions.slotClick(event);
  assert.equal(calls, 0);
  assert.equal(ui.pendingPresetActions.size, 0);
});

test("a verified deletion from another radio is not success", async () => {
  const ui = fixture();
  const alerts = [];
  const actions = createPresetActions({ ...ui, showToast: (...args) => alerts.push(args),
    loadPresetsForSelectedDevice: async () => {},
    deleteJson: async () => ({ device_id: "B", button: 1, verified: true, deleted: true }),
  });
  await actions.slotClick(slotEvent("[data-delete-preset]", { deletePreset: "1", presetRevision: "4" }));
  assert.match(ui.element("preset-result").textContent, /nicht bestätigt/);
  assert.equal(alerts[0][1], "error");
});

test("delete acknowledgement waits for re-read, keeps revision zero and releases the target", async () => {
  const ui = fixture();
  const pending = deferred();
  const calls = [];
  const actions = createPresetActions({ ...ui,
    loadPresetsForSelectedDevice: () => pending.wait,
    deleteJson: async url => {
      calls.push(url);
      return { device_id: "A", button: 1, verified: true, deleted: true };
    },
  });
  const first = actions.slotClick(slotEvent("[data-delete-preset]", { deletePreset: "1", presetRevision: "0" }));
  await Promise.resolve();
  assert.deepEqual(calls, ["/api/presets/A/1?expected_revision=0"]);
  assert.equal(ui.pendingPresetActions.has("A"), true);
  assert.equal(ui.element("preset-result").textContent, "");
  pending.release();
  await first;
  assert.match(ui.element("preset-result").textContent, /Readback bestätigt/);
  assert.equal(ui.pendingPresetActions.size, 0);
});

test("slot re-render while a key is in flight cannot replay it or delete the same radio's slot", async () => {
  const ui = fixture();
  const pending = deferred();
  const calls = [];
  const actions = createPresetActions({ ...ui,
    postJson: (url, body) => { calls.push([url, body]); return pending.wait; },
    deleteJson: () => { calls.push("delete"); },
  });
  const play = () => actions.slotClick(slotEvent("[data-play-preset-slot]", { playPresetSlot: "2" }));
  const first = play();
  await play();
  await actions.slotClick(slotEvent("[data-delete-preset]", { deletePreset: "2", presetRevision: "2" }));
  switchTo(ui.element("preset-device-select"), "B");
  switchTo(ui.element("preset-device-select"), "A");
  pending.release({ device_id: "A", verified: false });
  await first;
  assert.equal(ui.pendingPresetActions.size, 0);
  assert.deepEqual(calls, [["/api/devices/A/key", { key: "PRESET_2" }]]);
  assert.equal(ui.element("preset-result").textContent, "");
});

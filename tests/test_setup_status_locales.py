"""Verify exact setup copy, live switches and the boundary around user content."""

import json
import subprocess

import pytest
from playwright.sync_api import sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer


COPY = (
    "Geräteschutz aktiv",
    "Jetzt verbundene Radios suchen",
    "Die Suche wurde noch nicht gestartet.",
    "Verbinde jedes Radio zuerst selbst mit dem Heimnetz und klicke anschließend oben auf „Jetzt verbundene Radios suchen“.",
    "Verbinde das Radio zuerst mit demselben Heimnetz wie BASSWIESN. Die WLAN-Einstellungen bleiben unverändert.",
    "Hier siehst du den zuletzt gespeicherten Stand. Beim Öffnen dieser Seite wird das Radio nicht abgefragt.",
    "Radios im Heimnetz finden",
    "Vor dem Start",
    "Vor dem Start stellt BASSWIESN diesen Wert ein und prüft die Lautstärke am Radio.",
    "Die Suche zeigt dir die verfügbaren Radios. Erst danach wählst du aus, welche du einrichten möchtest.",
    "Vollständig geschützte Radios erscheinen nicht in der Auswahl. BASSWIESN prüft den Schutz vor jeder Verbindung erneut.",
    "Ein erreichbarer Sender oder aktuelle Titelinfos allein bedeuten noch nicht, dass Musik zu hören ist.",
    "Den Wiedergabestatus meldet das Radio",
    "Radio und Dienste",
    "Noch kein geeignetes Radio vorhanden.",
)


@pytest.mark.unit
def test_setup_status_copy_round_trips_in_all_supported_languages():
    script = """
      global.window = {};
      for (const file of ["translations", "language-extension", "locale-301", "locale-302", "locale-radio"]) {
        require("./basswiesn/app/static/js/" + file + ".js");
      }
      const i = window.BasswiesnI18n, assert = require("node:assert/strict");
      const keys = JSON.parse(process.argv[1]).map(source => {
        const key = i.keys.find(k => i.catalogs.de[k] === source);
        assert.ok(key, source);
        return key;
      });
      assert.equal(i.languages.length, 28);
      for (const lang of i.languages) {
        i.setLanguage(lang);
        const catalog = i.catalogs[lang];
        for (const key of keys) {
          const value = catalog[key], label = lang + ":" + key;
          assert.ok(value.trim(), label);
          if (lang !== "en") assert.notEqual(value, i.catalogs.en[key], label);
          if (lang !== "de") assert.notEqual(value, i.catalogs.de[key], label);
          assert.equal(i.copy(i.catalogs.de[key], i.catalogs.en[key]), value, label);
          for (const old of i.languages) {
            const previous = i.catalogs[old][key];
            assert.equal(i.phrase(previous), value, label + " from " + old);
            assert.equal(i.dynamic(previous), value, label + " from " + old);
          }
        }
        assert.ok(catalog[keys[3]].includes(catalog[keys[1]]), lang + ": wrong search button in hint");
      }
    """
    subprocess.run(["node", "-e", script, json.dumps(COPY)], check=True)


@pytest.mark.browser
@pytest.mark.integration
@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_setup_and_status_follow_live_language_changes_without_discovery(engine):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(server.url + "/") else route.abort())
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function("() => typeof state !== 'undefined' && Boolean(state.systemSettings) && Boolean(discoveryPanel) && Boolean(setupController)")
        page.on("request", lambda req: requests.append(req.url))
        failures = page.evaluate("""sentences => {
          const i = BasswiesnI18n, mismatches = [];
          const keys = sentences.map(text => i.keys.find(key => i.catalogs.de[key] === text));
          const selectors = [
            ".setup-rebuild-safety strong", "#setup-rebuild-discover",
            "#setup-rebuild-discovery-status .empty", "#setup-rebuild-devices .empty",
            "#setup-rebuild-assistant .panel-title-row .muted-copy", "#view-health .page-head .muted-copy",
            ".setup-rebuild-discovery strong", "#setup-rebuild-assistant .panel-title-row h3",
            "#key-safe-volume + small", ".setup-rebuild-discovery span", ".setup-rebuild-safety span",
            ".health-readback-note span", ".health-readback-note strong", "#view-health .section-kicker",
            "#setup-rebuild-devices .empty strong"
          ];
          const name = document.createElement("span");
          name.dataset.authoredCopy = "";
          name.textContent = sentences[0];
          document.body.append(name);
          for (const lang of [...i.languages, "de", "en"]) {
            state.systemSettings.web_language = lang;
            i.setLanguage(lang);
            translateExactUiPhrases();
            // The setup view owns the discovery panel, including its empty state.
            setupController.refreshLocale();
            selectors.forEach((selector, index) => {
              const actual = document.querySelector(selector)?.textContent;
              if (!actual?.includes(i.catalogs[lang][keys[index]])) {
                mismatches.push([lang, selector, actual]);
              }
            });
            if (name.textContent !== sentences[0]) mismatches.push([lang, "name was translated"]);
          }
          return mismatches;
        }""", COPY)
        assert not failures, failures[:4]
        assert not errors
        assert not [url for url in requests if "discover" in url or "scan" in url]
        browser.close()

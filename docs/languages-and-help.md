# Languages and contextual help

BASSWIESN offers 28 interface locales: German, English, French, Spanish,
Italian, Portuguese, Dutch, Danish, Swedish, Norwegian Bokmål, Finnish, Polish,
Czech, Slovak, Hungarian, Romanian, Bulgarian, Croatian, Slovenian, Greek,
Turkish, Russian, Ukrainian, Japanese, Simplified Chinese, Korean, Thai and
Traditional Chinese. Switching the web locale alone does **not** write the
radio language. An explicitly started standard setup applies the system
language through the firmware language mapping, then checks readback; see
[presentation defaults](RADIO_PATCHES.md).

The page picker and page headings use the same names. Changing the web
language also refreshes the Easy, Standard and LAB labels and the setup
choices for standard operation, display changes and restoration. These
labels describe the existing device checks: translating an unavailable
option does not enable it. Longer specialist explanations may use English.

On a fresh installation the interface starts in Easy. If an older installation
has only the legacy diagnostics switch, select LAB once in the mode picker
to enable the workbench. Until then the picker shows Standard. Reading your
settings does not activate tools or rewrite preferences. An explicit selection
survives restarts, even if the browser reports a different language.

## Where to find explanations

The room list, saved-status labels and volume-slider prompt are available
in all 28 locales. **About** separates current version and feature information
from the author's original statement. Changing the statement language only
changes the essay. It does not change the interface or any radio.

Use **?** in a page heading for its workflow and important boundaries. Open
**Tutorial** to step through an illustrated explanation. Dedicated links are
available at the workbench, DLNA library, update installer, AirPlay readiness,
presets, multiroom, display and compact remote. Additional question marks
explain factory reset, battery experiments, SSH and restarts.

The ten tutorials have three translated steps in every locale. The illustrations
are responsive, translated flow diagrams, not screenshots of somebody's radios.
They work with touch, keyboard, Escape and screen readers. Opening or advancing
a tutorial does not discover, read, reconfigure, restart or play a radio. Close
the guide to return to the original control; it never presses that control.

AirPlay readiness is not the BASSWIESN bridge. A visible receiver is not proof
of audio. The bridge remains LAB, with explicitly started bounded sessions for
separately prepared receivers, not automatic permanent receivers. Importing a
[DLNA track](dlna-library.md) in Standard or LAB does not start playback or
write presets. Easy can play imported tracks while the library is enabled. Update
checks do not install. LAB installation needs the enrolled host service, HTTPS
and an administrator code and may interrupt active streams. Guides do not
override any of these requirements.

## Translation boundary

All 28 locales include the LAB radio status panel, warnings about the unsafe
wake volume and the confirmation for a separate replay on a radio that is
already on. The LAB guide explains why return from standby is disabled.

The 26 locales besides German and English cover 85 of 112 offline entries,
including simulator phases, profile operations and shared display-editor
labels. The other 27 specialist explanations fall back to English. The radio
hub has its own catalog. In the separate Radio tools, the audit still finds
English fallback at 235 of 284 calls per additional locale, including detailed
log analysis and announcements. These are counts of calls, not distinct
phrases. The audit lists the remaining entries by file or key.
About preserves the German original and provides the full story in all 28 languages.
English is the fallback if a translation cannot be loaded.

**This is not a claim that every older diagnostic sentence is natively
translated, or that every language has received a native-speaker review.**
Protocol tokens, URLs, station names, track titles, device names and raw XML
are data, not translation targets. New widget values are not fed through the
legacy DOM translator. Error codes can remain technical identifiers.

## Offline maintenance checks

```sh
node tools/audit_languages.js --check
node tools/audit_languages.js > language-coverage.json
python -m pytest tests/test_help_languages_301.py -q
python -m pytest tests/test_locale_navigation_browser.py tests/test_mobile_pages_browser.py -q -m browser
```

The audit checks the actual catalog keys before fallback, non-empty values,
matching placeholders, distinct setup choices, non-empty help, tutorial parity,
scoped fallback and stable repeated translation. The browser checks cycle
through saved locales without reloading and exercise mobile keyboard navigation
and enlarged text. The audit reports English-equivalent entries
separately; shared words such as `Album` or protocol terms are not necessarily
missing translations. Counts do not measure linguistic accuracy. The tool does
not call an online translation service or contact hardware.

Catalogs live under `basswiesn/app/static/js/`: `translations.js`,
`language-extension.js`, `locale-301.js`, `locale-302.js`, `locale-radio.js`,
`room-copy.mjs`, `about.js` and `help-content.js`. Keep the ordered
vocabulary rows aligned, preserve confirmation semantics and run the audit
after edits. Never translate a protocol token, confirmation value or payload.
Human corrections to terminology and naturalness are welcome.

## Deutsch

Auf der Startseite siehst du den zuletzt gespeicherten Stand deiner Räume.
Ein Strich bei der Lautstärke bedeutet „noch nicht bestätigt“, nicht null.
Wähle in der Fernbedienung **Aktualisieren**, um den Wert am Radio zu prüfen.

Die Fragezeichen erklären den jeweiligen Ablauf; **Anleitung** zeigt ihn in
drei illustrierten Schritten. Die neuen Anleitungen sind in allen 28 Sprachen
vorhanden. Technische Spezialtexte sind teilweise weiterhin Englisch. Keine
Hilfe führt Aktionen aus. AirPlay und die Updateinstallation bleiben im LAB.
DLNA-Titel kannst du in Standard oder LAB importieren und bei eingeschalteter
Bibliothek auch in Easy abspielen.

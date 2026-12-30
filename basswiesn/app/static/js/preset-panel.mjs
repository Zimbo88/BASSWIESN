import { createPresetReader } from "./preset-reader.mjs";

// A refresh is the only gesture that may request a live comparison. Keep
// its progress co-owned by the read so an old probe cannot label a new radio.
export function createPresetPanel({
  document, state, uiCopy, text, escapeHtml, getJson, selectedDeviceId,
  stationName, renderStations, commit,
}) {
  const reader = createPresetReader({ getJson, selectedDeviceId, commit });
  let generation = 0;

  function setMessage(message) {
    const output = document.getElementById("preset-checker-message");
    if (output) output.textContent = message;
  }

  function cancel() {
    generation += 1;
    reader.cancel();
    setMessage("");
  }

  async function load(deviceId, probe = false) {
    if (selectedDeviceId() !== deviceId) return;
    const request = ++generation;
    const current = () => generation === request && selectedDeviceId() === deviceId;
    const check = probe === true;
    setMessage(check && deviceId
      ? uiCopy("Konfiguration und Erreichbarkeit werden geprüft …", "Checking configuration and reachability …")
      : "");
    try {
      await reader.load(deviceId, check);
    } catch (error) {
      if (!current()) return;
      setMessage("");
      throw error;
    }
    if (!current() || !check) return;
    if (!deviceId) throw new Error(uiCopy("Bitte zuerst ein Radio auswählen.", "Select a radio first."));
    const status = state.presetStatus;
    setMessage(status?.device_id === deviceId && status.probe_performed === true
      ? uiCopy("Prüfung beendet. Konfiguration und Erreichbarkeit stehen unten; Ton und physische Presettasten wurden nicht getestet.", "Check finished. Configuration and reachability results are below; audio and physical preset buttons were not tested.")
      : uiCopy("Live-Prüfung nicht bestätigt.", "Live check not confirmed."));
  }

  function presetCheckLabel(id) {
    const labels = {
      radio_readback: ["Radio-Rücklesen", "Radio readback"], slot_content: ["Speicherplatz", "Slot content"],
      local_mapping: ["Lokale Zuordnung", "Local mapping"], radio_slot: ["Radio-Speicherplatz", "Radio slot"],
      location: ["Senderadresse", "Station address"], source: ["Quelle", "Source"],
      source_account: ["Quellenkonto", "Source account"], local_source_account_storage: ["Alte Kontozuordnung", "Legacy account mapping"],
      station_mapping: ["Senderzuordnung", "Station mapping"], codec: ["Format-Einschätzung", "Format assessment"],
      stream_reachability: ["Stream-Erreichbarkeit", "Stream reachability"], provider_availability: ["Provider-Bereitschaft", "Provider readiness"],
      hardware_button_playability: ["Physische Presettaste", "Physical preset button"], mutation: ["Letzte Änderung", "Last change"],
    };
    return labels[id] ? uiCopy(...labels[id]) : uiCopy("Weitere Prüfung", "Additional check");
  }

  function presetCheckStatus(value) {
    const labels = { VALID: ["Bestätigt", "Confirmed"], WARNING: ["Hinweis", "Attention"],
      BROKEN: ["Problem erkannt", "Issue detected"], UNKNOWN: ["Nicht geprüft / unklar", "Unverified / unclear"] };
    return uiCopy(...(labels[String(value).toUpperCase()] || labels.UNKNOWN));
  }

  function presetCheckExplanation(check) {
    const status = String(check.status || "UNKNOWN").toUpperCase();
    const valid = status === "VALID";
    if (check.id === "hardware_button_playability") return uiCopy("Nur durch Drücken am Radio und Hörprobe prüfbar.", "Requires a physical button press and listening test.");
    if (check.id === "provider_availability") return valid
      ? uiCopy("Das Radio meldet den Provider als verfügbar. Das beweist noch keine Audiowiedergabe.", "The radio reports the provider as available. This does not prove audio playback.")
      : status === "BROKEN" ? uiCopy("Das Radio meldet den Provider als nicht verfügbar.", "The radio reports the provider as unavailable.")
        : uiCopy("Es liegt keine belastbare Provider-Beobachtung vor. Das ist noch kein Fehlernachweis.", "No reliable provider observation is available. This is not proof of a fault.");
    if (check.id === "stream_reachability") return valid
      ? uiCopy("Die Stream-Adresse antwortet per HTTP. Dekodierung und Ton wurden nicht getestet.", "The stream address responds over HTTP. Decoding and audio were not tested.")
      : status === "BROKEN" ? uiCopy("Die Stream-Anfrage ist fehlgeschlagen. Die Adresse oder Erreichbarkeit prüfen.", "The stream request failed. Check the address and connectivity.")
        : uiCopy("Mit Aktualisieren eine neue Erreichbarkeitsprüfung starten.", "Use Refresh to run a new reachability check.");
    if (check.id === "radio_readback") return valid
      ? uiCopy("Die Presets wurden für diese Prüfung vom Radio zurückgelesen.", "Presets were read back from the radio for this check.")
      : status === "BROKEN" ? uiCopy("Das aktuelle Rücklesen ist fehlgeschlagen; keine bestätigte Zustandsaussage.", "The current readback failed; the radio state is not confirmed.")
        : uiCopy("Nur gespeicherte Daten vorhanden; mit Aktualisieren live prüfen.", "Only stored information is available; use Refresh for a live check.");
    if (check.id === "codec") return valid
      ? uiCopy("Die URL-/Formatmerkmale passen zum bekannten Vertrag. Kein Dekodier- oder Hörtest.", "URL/format hints match the known contract. No decoding or listening test was performed.")
      : uiCopy("Das Format ist für diesen Preset-Vertrag nicht bestätigt oder ungeeignet.", "The format is unconfirmed or unsuitable for this preset contract.");
    const messages = {
      slot_content: ["Dieser Speicherplatz ist auf beiden Seiten leer.", "This slot is empty on both sides."],
      local_mapping: ["Am Radio gespeichert, aber ohne lokale Zuordnung.", "Stored on the radio, but not mapped locally."],
      radio_slot: ["Lokal zugeordnet, aber am Radio nicht gespeichert.", "Mapped locally, but not stored on the radio."],
      location: valid ? ["Beide Senderadressen stimmen überein.", "The station addresses match."]
        : ["Die gespeicherten Adressen unterscheiden sich; vor einem Überschreiben vergleichen.", "Stored addresses differ; compare them before overwriting."],
      source: valid ? ["Die Quelle verwendet einen bestätigten BASSWIESN-Vertrag.", "The source uses a confirmed BASSWIESN contract."]
        : ["Der Quellenvertrag ist nicht bestätigt, veraltet oder fehlt.", "The source contract is unconfirmed, obsolete or missing."],
      source_account: valid ? ["Die wirksame Kontozuordnung stimmt überein.", "The effective account mapping matches."]
        : ["Die Kontozuordnungen unterscheiden sich.", "The account mappings differ."],
      local_source_account_storage: ["Ein alter lokaler Kontowert wird ignoriert. LOCAL_INTERNET_RADIO verwendet einen leeren Wert.", "A legacy local account value is ignored. LOCAL_INTERNET_RADIO uses an empty value."],
      station_mapping: valid ? ["Die lokale Senderzuordnung ist vorhanden.", "The local station mapping exists."]
        : ["Der lokale Sender oder seine Zuordnung fehlt.", "The local station or its mapping is missing."],
      mutation: ["Die letzte Änderung wurde als abweichend gespeichert. Vor weiteren Änderungen vergleichen.", "The last change was recorded as divergent. Compare state before further changes."],
    };
    return messages[check.id] ? uiCopy(...messages[check.id]) : presetCheckStatus(status);
  }

  function renderPresetChecker() {
    const grid = document.getElementById("preset-checker-grid");
    if (!grid) return;
    const scope = document.getElementById("preset-checker-scope");
    if (scope) scope.textContent = uiCopy("Prüft gespeicherte Presets, Provider und Stream-Erreichbarkeit. Verändert nichts und startet keine Wiedergabe.", "Checks stored presets, providers and stream reachability. Changes nothing and does not start playback.");
    const slots = state.presetStatus?.slots || [];
    grid.setAttribute("aria-label", uiCopy("Preset-Konfiguration und Prüfnachweise", "Preset configuration and evidence"));
    grid.innerHTML = slots.length ? slots.map((slot) => {
      const sync = state.presetStatus?.sync_state || {};
      const source = slot.basswiesn?.source || "–";
      const allChecks = slot.checks || [];
      const checks = allChecks.map((check) => `<li class="preset-check preset-${escapeHtml(String(check.status || "unknown").toLowerCase())}"><strong>${escapeHtml(presetCheckLabel(check.id))}: ${escapeHtml(presetCheckStatus(check.status))}</strong><span>${escapeHtml(presetCheckExplanation(check))}</span></li>`).join("");
      const summaries = ["radio_readback", "provider_availability", "stream_reachability"].map(id => {
        const check = allChecks.find(item => item.id === id);
        return check ? `<div><dt>${escapeHtml(presetCheckLabel(id))}</dt><dd>${escapeHtml(presetCheckStatus(check.status))}</dd></div>` : "";
      }).join("");
      const verdict = ["valid", "warning", "broken", "unknown"].includes(slot.state) ? slot.state : "unknown";
      return `<article class="preset-compare-card preset-${verdict}">
        <header><strong>Preset ${escapeHtml(slot.button)}</strong><span class="status-pill">${escapeHtml(presetCheckStatus(verdict))}</span></header>
        <div class="preset-compare-columns" data-authored-copy><section><b>Radio</b><span>${escapeHtml(slot.radio?.title || "–")}</span><small>${escapeHtml(slot.radio?.source || "–")}</small></section><section><b>BASSWIESN</b><span>${escapeHtml(slot.basswiesn?.title || "–")}</span><small>${escapeHtml(source)}</small></section></div>
        <dl class="preset-evidence-summary">${summaries}</dl>
        <small>${escapeHtml(uiCopy("Ton und physische Presettaste: nicht getestet.", "Audio and physical preset button: not tested."))}</small>
        <details><summary>${escapeHtml(uiCopy("Prüfdetails", "Check details"))}</summary><ul class="preset-check-list">${checks}</ul>
        <p class="preset-dependency-line"><strong>Stream:</strong> ${escapeHtml(slot.basswiesn?.stream_url || "–")}</p>
        <p>${escapeHtml(uiCopy("Letzter gespeicherter Abgleich", "Last recorded synchronization"))}: ${escapeHtml(text(sync.updated_at || sync.last_success_at, uiCopy("nicht protokolliert", "not recorded")))}</p>
        <details><summary>${escapeHtml(uiCopy("Technische Adressen", "Technical addresses"))}</summary><div class="preset-raw-grid"><section><b>Radio</b><pre>${escapeHtml(slot.radio?.location || "–")}</pre></section><section><b>BASSWIESN</b><pre>${escapeHtml(slot.basswiesn?.location || "–")}</pre></section></div></details></details></article>`;
    }).join("") : `<div class="empty">${escapeHtml(state.presetStatus?.radio_error ? uiCopy("Radio konnte nicht zurückgelesen werden. Bitte Verbindung prüfen und erneut aktualisieren.", "Could not read back the radio. Check connectivity and refresh again.") : uiCopy("Radio auswählen und mit Aktualisieren prüfen.", "Select a radio and use Refresh to check it."))}</div>`;
  }

  function renderPresetSlots() {
    const grid = document.getElementById("preset-slot-grid");
    if (!grid) return;
    const byButton = new Map(state.presets.map((preset) => [Number(preset.button), preset]));
    const statusByButton = new Map((state.presetStatus?.slots || []).map((slot) => [Number(slot.button), slot]));
    const selectedSlot = Number(document.querySelector('input[name="button"]:checked')?.value || 1);
    grid.innerHTML = [1, 2, 3, 4, 5, 6].map((slot) => {
      const preset = byButton.get(slot);
      const slotStatus = statusByButton.get(slot);
      const label = !selectedDeviceId() ? uiCopy("Kein Radio ausgewählt", "No radio selected")
        : preset ? stationName(preset.station_id) : uiCopy("Keine lokale Zuordnung", "No local assignment");
      const detail = preset?.source || "";
      const probe = state.presetStatus?.probe_performed === true;
      const verdict = ["valid", "warning", "broken"].includes(slotStatus?.state) ? slotStatus.state : "unknown";
      const statusClass = "preset-" + verdict;
      const statusText = probe && state.presetStatus.radio_error
        ? uiCopy("Radio konnte nicht gelesen werden", "Radio read failed")
        : !slotStatus || (!probe && !state.presetStatus?.radio_observed_at)
          ? uiCopy("Kein Vergleich mit dem Radio", "Not yet compared with the radio")
          : (probe ? uiCopy("Live-Prüfung", "Live check") : uiCopy("Gespeicherter Stand", "Saved state")) +
            ": " + presetCheckStatus(verdict);
      const actions = preset ? `<div class="slot-card-actions"><button class="command slot-play" data-play-preset-slot="${slot}" type="button" title="${escapeHtml(uiCopy(`Preset ${slot} starten`, `Play preset ${slot}`))}" aria-label="${escapeHtml(uiCopy(`Preset ${slot} starten`, `Play preset ${slot}`))}">▶</button><button class="preset-delete" data-delete-preset="${slot}" data-preset-revision="${escapeHtml(String(preset.revision ?? 0))}" type="button">Entfernen</button></div>` : "";
      return `<div class="slot-card ${statusClass} ${slot === selectedSlot ? "is-selected" : ""}"><button data-slot="${slot}" type="button" aria-pressed="${slot === selectedSlot}"><span>${slot}</span><strong data-authored-copy>${escapeHtml(label)}</strong>${detail ? `<small>${escapeHtml(detail)}</small>` : ""}<small>${escapeHtml(statusText)}</small></button>${actions}</div>`;
    }).join("");
    grid.querySelectorAll("[data-slot]").forEach((button) => {
      button.addEventListener("click", () => {
        const input = document.querySelector(`input[name="button"][value="${button.dataset.slot}"]`);
        if (input) input.checked = true;
        const preset = byButton.get(Number(button.dataset.slot));
        if (preset?.station_id) {
          state.presetFilter = "";
          renderStations();
          document.getElementById("preset-station-select").value = String(preset.station_id);
        }
        renderPresetSlots();
      });
    });
  }

  function renderPresetProfiles() {
    const select = document.getElementById("preset-profile-select");
    if (select) {
      const previous = select.value;
      select.innerHTML = state.presetProfiles.length
        ? state.presetProfiles.map((profile) => `<option data-user-label value="${profile.id}">${escapeHtml(profile.name)}</option>`).join("")
        : `<option value="">Noch keine Profile</option>`;
      if (previous) select.value = previous;
    }
    const list = document.getElementById("preset-profile-list");
    if (list) {
      list.innerHTML = state.presetProfiles.length
        ? state.presetProfiles.map((profile) => {
            const filled = (profile.slots || []).filter((slot) => slot.station_id).length;
            return `<div class="event-row"><span>${filled}/6 Slots · ${escapeHtml(text(profile.updated_at))}</span><strong>${escapeHtml(profile.name)}</strong><small>${escapeHtml(text(profile.description, "keine Beschreibung"))}</small></div>`;
          }).join("")
        : `<div class="empty">Noch kein 6er Preset-Profil gespeichert.</div>`;
    }
  }

  return { load, cancel, renderPresetChecker, renderPresetSlots, renderPresetProfiles };
}

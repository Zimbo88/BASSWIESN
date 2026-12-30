/** Render every selector from the same authoritative station catalogue.
 * A station result from a superseded request cannot own the UI or confirm a save.
 */
export function filterStations(stations, filter) {
  const needle = filter.trim().toLowerCase();
  if (!needle) return stations;
  return stations.filter((station) => `${station.name} ${station.stream_url}`.toLowerCase().includes(needle));
}

function stationHost(streamUrl) {
  try {
    return new URL(streamUrl).hostname.replace(/^www\./, "");
  } catch {
    return "Internet stream";
  }
}

export function createStationCatalogue({
  document, state, uiCopy, text, escapeHtml, getJson, refreshWarning,
  syncStationActionLabels, invalidateStationResult, renderMultiroomStationChoices, postJson, refreshStations,
}) {
  let searchRequest;
  let pending = false;

  // The preset editor may have changed while the server resolved a playlist.
  // Going A → B → A is a new choice, even though the final values match.
  let choiceRevision = 0;
  const changed = () => { choiceRevision += 1; };
  const builder = document.getElementById("preset-form");
  builder?.addEventListener("change", changed);
  builder?.addEventListener("submit", changed);
  document.getElementById("preset-slot-grid")?.addEventListener("click", event => {
    // The slot card changes the radio input programmatically, without change.
    if (event.target.closest("[data-slot]")) changed();
  });

  function builderSelection() {
    return JSON.stringify([choiceRevision, builder?.elements.button?.value, builder?.elements.device_id?.value,
      builder?.elements.station_id?.value]);
  }

  async function saveStation(data, message, acceptsSelection, active = () => true) {
    if (pending) {
      message.textContent = uiCopy("Bitte warte, bis der Sender gespeichert ist.", "Wait for the current save to finish.");
      return;
    }
    const selection = builderSelection();
    message.textContent = uiCopy("Sender wird gespeichert …", "Saving station…");
    pending = true;
    try {
      const receipt = await postJson("/api/stations", data);
      if (!Number.isSafeInteger(receipt?.id) || receipt.id <= 0 ||
          receipt.station?.id !== receipt.id || typeof receipt.created !== "boolean" ||
          receipt.station.stream_url !== receipt.stream_url ||
          (receipt.created && receipt.station.name !== data.name?.trim())) {
        throw new Error("unconfirmed");
      }
      const beforeRender = await refreshStations();
      const rows = state.stations.filter(row => row.id === receipt.id);
      const row = rows[0];
      if (rows.length !== 1 || row.name !== receipt.station.name || row.stream_url !== receipt.stream_url ||
          row.catalog_revision !== receipt.station.catalog_revision ||
          (row.stream_url !== data.stream_url && row.stream_url_original !== data.stream_url)) {
        throw new Error("unconfirmed");
      }
      if (!active()) return row;
      const selected = acceptsSelection?.() && selection === beforeRender;
      message.textContent = (receipt.created
        ? uiCopy("Sender gespeichert: ", "Station saved: ")
        : uiCopy("Sender bereits vorhanden: ", "Station already in list: ")) + row.name;
      if (selected) {
        state.presetFilter = "";
        renderStations();
        const select = document.getElementById("preset-station-select");
        const previous = select.value;
        select.value = String(row.id);
        if (select.value === String(row.id)) {
          if (previous !== select.value) select.dispatchEvent(new Event("change", { bubbles: true }));
          message.textContent += uiCopy(" · ausgewählt, nicht auf das Radio geschrieben.",
            " · selected, not written to the radio.");
        }
      }
      return row;
    } catch (error) {
      if (!active()) return;
      message.textContent = error?.status === 400
        ? uiCopy("Sender abgelehnt. Bitte URL und Audioformat prüfen.", "Station rejected. Check URL and audio format.")
        : uiCopy("Speichern nicht bestätigt. Bitte zuerst die Senderliste neu laden.",
          "Save not confirmed. Refresh the station list before retrying.");
    } finally {
      pending = false;
    }
  }

  async function updateStations(read, selectedStationId = "") {
    const rows = await read.stations();
    if (!read.current()) return;
    if (!rows) {
      refreshWarning("station", state.stations.length
        ? uiCopy("Senderliste nicht aktuell. Letzter bekannter Stand.", "Station list out of date. Showing the last known list.")
        : uiCopy("Senderliste nicht verfügbar.", "Station list unavailable."));
      return;
    }
    refreshWarning("station");
    // Rebuilding options can select the first row when the current slot is
    // empty. Only a user change during the read should supersede quick-add.
    const previousSelection = builderSelection();
    state.stations = rows;
    renderStations();
    const select = document.getElementById("preset-station-select");
    if (select && selectedStationId) {
      select.value = String(selectedStationId);
      if (select.value !== String(selectedStationId)) {
        state.presetFilter = "";
        renderStations();
        select.value = String(selectedStationId);
      }
    }
    return previousSelection;
  }

  function renderProfileSlotInputs() {
    const box = document.getElementById("preset-profile-slots");
    if (!box) return;
    if (!box.querySelector("[data-profile-slot]")) {
      box.innerHTML = [1, 2, 3, 4, 5, 6].map((slot) => `<label>Slot ${slot}<select id="profile-slot-${slot}" data-profile-slot="${slot}"></select></label>`).join("");
    }
    const options = `<option value="">${uiCopy("Leer", "Empty")}</option>` + state.stations.map((station) => `<option data-user-label value="${station.id}">${escapeHtml(station.name)}</option>`).join("");
    const current = new Set(state.stations.map(s => String(s.id)));
    box.querySelectorAll("[data-profile-slot]").forEach(select => {
      const previous = select.value;
      select.innerHTML = options;
      if (current.has(previous)) select.value = previous;
    });
  }

  function renderStations() {
    const tableStations = filterStations(state.stations, state.stationFilter);
    document.getElementById("stations-table").innerHTML = tableStations.length
      ? tableStations.map((s) => `<tr><td data-authored-copy>${escapeHtml(text(s.name))}</td><td><code>${escapeHtml(text(s.stream_url))}</code></td><td><img class="station-logo-small" src="/api/stations/${encodeURIComponent(s.id)}/artwork/image" alt="Logo für ${escapeHtml(text(s.name))}" loading="lazy"></td><td><button class="command" data-play-station="${s.id}" type="button">Play</button></td></tr>`).join("")
      : `<tr><td colspan="4" class="empty">No matching stations.</td></tr>`;

    syncStationActionLabels();
    const presetStations = filterStations(state.stations, state.presetFilter);
    const select = document.getElementById("preset-station-select");
    const selectedStation = select.value;
    const missingChoice = select.options.length > 0 && select.selectedIndex < 0;
    select.innerHTML = presetStations.length
      ? presetStations.map((s) => `<option data-user-label value="${s.id}">${escapeHtml(s.name)} · ${escapeHtml(s.stream_url)}</option>`).join("")
      : `<option value="">No matching stations</option>`;
    // A late save can populate an empty catalogue. Leave the choice blank
    // until saveStation has checked both the receipt and the current editor.
    if (selectedStation || missingChoice || pending) select.value = selectedStation;
    const scheduleSelect = document.getElementById("schedule-station-select");
    if (scheduleSelect) {
      const previous = scheduleSelect.value;
      scheduleSelect.innerHTML = state.stations.length
        ? `<option value="">${uiCopy("Sender auswählen", "Select station")}</option>` + state.stations.map((s) => `<option data-user-label value="${s.id}">${escapeHtml(s.name)}</option>`).join("")
        : `<option value="">${uiCopy("Keine Sender", "No stations")}</option>`;
      scheduleSelect.value = previous;
    }
    const stationPlaySelect = document.getElementById("station-play-select");
    if (stationPlaySelect) {
      const previous = stationPlaySelect.value;
      stationPlaySelect.innerHTML = state.stations.length
        ? state.stations.map((s) => `<option data-user-label value="${s.id}">${escapeHtml(s.name)} · ${escapeHtml(s.stream_url)}</option>`).join("")
        : `<option value="">No stations</option>`;
      if (previous) stationPlaySelect.value = previous;
      if (stationPlaySelect.value !== previous) invalidateStationResult();
    }
    const displayDirectStation = document.getElementById("display-direct-station");
    if (displayDirectStation) {
      const previous = displayDirectStation.value;
      displayDirectStation.innerHTML = `<option value="">Current/probe only</option>` + state.stations.map((s) => `<option data-user-label value="${s.id}">${escapeHtml(s.name)} · ${escapeHtml(s.stream_url)}</option>`).join("");
      displayDirectStation.value = previous || "";
    }
    const scenarioStation = document.getElementById("scenario-station");
    if (scenarioStation) {
      const previous = scenarioStation.value;
      scenarioStation.innerHTML = `<option value="">No station</option>` + state.stations.map((s) => `<option data-user-label value="${s.id}">${escapeHtml(s.name)}</option>`).join("");
      if (state.stations.some(row => String(row.id) === previous)) scenarioStation.value = previous;
    }
    renderMultiroomStationChoices();
    renderProfileSlotInputs();
  }

  function renderOnlineStations() {
    const box = document.getElementById("online-station-results");
    if (!box) return;
    box.innerHTML = state.onlineStations.length
      ? state.onlineStations.map((station, index) => {
        const tags = String(station.tags || "").split(",").map((tag) => tag.trim()).filter(Boolean).slice(0, 3);
        const highAac = station.stream_format === "aac" && Number(station.stream_bitrate || station.bitrate || 0) >= 256;
        const format = station.is_hls ? "HLS Warnung" : highAac ? "AAC hohe Bitrate / eingeschränkt" : station.stream_format ? `${String(station.stream_format).toUpperCase()} geeignet` : "Unbekannt";
        const badges = [format, station.country, ...tags].filter(Boolean).map((tag) => `<span class="station-badge">${escapeHtml(tag)}</span>`).join("");
        const warning = station.compatibility_warning ? `<small class="form-message">${escapeHtml(station.compatibility_warning)}</small>` : "";
        let logo = "";
        try {
          const parsed = new URL(String(station.image_url || ""));
          if (["http:", "https:"].includes(parsed.protocol)) {
            logo = `/api/stations/online-artwork?url=${encodeURIComponent(parsed.href)}`;
          }
        } catch { logo = ""; }
        const artwork = logo
          ? `<img src="${escapeHtml(logo)}" alt="${escapeHtml(text(station.name))} station logo" loading="lazy" referrerpolicy="no-referrer" data-online-station-logo>`
          : `<div class="station-logo-placeholder" aria-label="No station logo">♪</div>`;
        return `<article class="station-result-card">${artwork}<div class="station-result-copy"><div class="station-badges">${badges}</div><strong>${escapeHtml(text(station.name))}</strong><small title="${escapeHtml(text(station.stream_url))}">${escapeHtml(stationHost(station.stream_url))}</small>${warning}</div><button class="command primary" data-online-station="${index}" type="button">Add &amp; select</button></article>`;
      }).join("")
      : `<div class="empty">No online search results loaded.</div>`;
    box.querySelectorAll("[data-online-station-logo]").forEach((image) => image.addEventListener("error", () => {
      const fallback = document.createElement("div");
      fallback.className = "station-logo-placeholder";
      fallback.setAttribute("aria-label", "No station logo");
      fallback.textContent = "♪";
      image.replaceWith(fallback);
    }, { once: true }));
  }

  function cancelSearch() {
    searchRequest?.abort();
  }

  async function searchOnline(query) {
    cancelSearch();
    searchRequest = new AbortController();
    const { signal } = searchRequest;
    state.onlineStations = [];
    document.getElementById("online-station-results").innerHTML = "";
    const message = document.getElementById("online-station-message");
    message.textContent = uiCopy("Suche läuft…", "Searching…");
    try {
      const rows = await getJson(`/api/stations/search-online?q=${encodeURIComponent(query)}`, { signal });
      if (signal.aborted) return;
      if (!Array.isArray(rows)) throw new Error(uiCopy("Ungültige Senderliste.", "Invalid station list."));
      state.onlineStations = rows;
      renderOnlineStations();
      message.textContent = uiCopy(`${rows.length} Sender gefunden.`,
        `${rows.length} station${rows.length === 1 ? "" : "s"} found.`);
    } catch (error) {
      if (signal.aborted) return;
      state.onlineStations = [];
      document.getElementById("online-station-results").innerHTML =
        `<div class="empty">${escapeHtml(String(error))}</div>`;
      message.textContent = uiCopy("Suche fehlgeschlagen.", "Search failed.");
    }
  }

  return { updateStations, renderStations, saveStation, searchOnline, cancelSearch,
    filteredStations: filter => filterStations(state.stations, filter) };
}

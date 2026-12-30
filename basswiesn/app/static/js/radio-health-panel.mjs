import { controlBinding } from "./control-state.mjs";
import { createHealthReader, emptyHealth } from "./health-reader.mjs";
import { createRadioHealthView } from "./radio-health-view.mjs";

// The inventory and the picker can each change the effective target. A read
// can be cancelled; a submitted command cannot be replayed or reassigned.
export function bindRadioHealth({
  getHealth, setHealth, devices, getJson, putJson, postJson, setFormBusy,
  showApiError, showToast, uiCopy, text, escapeHtml, formatObservedAt, ...presentation
}) {
  const select = document.getElementById("health-device-select");
  const metadataForm = document.getElementById("live-metadata-form");
  const clockForm = document.getElementById("clock-metadata-form");
  const metadataStatus = document.getElementById("live-metadata-status");
  const clockStatus = document.getElementById("clock-metadata-status");
  const probe = document.getElementById("airplay-readonly-probe");
  const pending = new WeakSet();
  const view = createRadioHealthView({
    ...presentation, uiCopy, text, escapeHtml, formatObservedAt, devices, pending,
  });
  const selected = () => select.value;
  const target = () => controlBinding(devices().find(d => d.device_id === selected() && !d.protected));
  let revision = 0;
  let binding = target();

  const reader = createHealthReader({
    getJson, selectedDeviceId: selected,
    commit(health) {
      setHealth(health);
      view.render(health);
    },
  });

  function resetForms() {
    metadataForm.reset();
    clockForm.reset();
    // A previous room's acknowledgement is not evidence for the next one.
    metadataStatus.replaceChildren();
    clockStatus.replaceChildren();
    delete clockStatus.dataset.clockBlocked;
  }

  async function load() {
    const id = selected();
    const epoch = ++revision;
    if (getHealth().deviceId !== id || binding !== target()) resetForms();
    binding = target();
    await reader.load(id);
    return epoch === revision && id === selected() && binding === target();
  }

  function refresh() {
    load().catch(error => showApiError(error, uiCopy("Status nicht verfügbar", "Status unavailable")));
  }

  function invalidateSelection() {
    // A DHCP change while using the remote invalidates the old projection.
    // Don't fan out status requests for a hidden view; opening it calls load.
    if (select.closest(".view.is-active")) return refresh();
    ++revision;
    reader.cancel();
    binding = target();
    resetForms();
    setHealth(emptyHealth(selected()));
    view.render(getHealth());
  }

  function syncSelection() {
    const previous = selected() || getHealth().deviceId;
    const available = devices().filter(d => !d.protected);
    select.innerHTML = available.length
      ? available.map(d => `<option data-user-label value="${escapeHtml(d.device_id)}">${escapeHtml(text(d.name, d.device_id))} · ${escapeHtml(text(d.ip_address))}</option>`).join("")
      : `<option value="">Noch kein Radio vorhanden</option>`;
    if (previous && available.some(d => d.device_id === previous)) {
      select.value = previous;
      delete select.dataset.targetRemoved;
      if (binding !== target()) invalidateSelection();
    } else if (previous || select.dataset.targetRemoved) {
      // Rebuilding a select must not arm the first remaining room.
      select.dataset.targetRemoved = "true";
      if (available.length) select.prepend(new Option(uiCopy("Radio wählen", "Select a radio"), ""));
      select.value = "";
      if (previous) invalidateSelection();
    } else {
      binding = target();
      getHealth().deviceId = selected();
    }
  }

  function begin(node) {
    const id = selected();
    const health = getHealth();
    const epoch = revision;
    const identity = target();
    if (pending.has(node) || health.loading) return null;
    if (!id || id !== health.deviceId || !identity || identity !== binding) {
      showToast(uiCopy("Bitte zuerst ein Radio wählen.", "Select a radio first."), "error");
      return null;
    }
    pending.add(node);
    node.setAttribute("aria-busy", "true");
    view.controls(health);
    return {
      base: `/api/devices/${encodeURIComponent(id)}`,
      current: () => epoch === revision && id === selected() && identity === target(),
    };
  }

  function finish(node) {
    pending.delete(node);
    node.removeAttribute("aria-busy");
    if (node !== probe) setFormBusy(node, false);
    view.controls(getHealth());
  }

  async function checkAirplay() {
    const request = begin(probe);
    if (!request) return;
    try {
      await postJson(request.base + "/airplay-readiness/probe", {});
      if (request.current() && await load()) showToast("Read-only-AirPlay-Prüfung abgeschlossen.");
    } catch (error) {
      if (!request.current()) return;
      showApiError(error, "Read-only-AirPlay-Prüfung fehlgeschlagen");
      await load();
    } finally {
      finish(probe);
    }
  }

  async function submitMetadata(event) {
    event.preventDefault();
    const request = begin(metadataForm);
    if (!request) return;
    const values = new FormData(metadataForm);
    setFormBusy(metadataForm, true, "Metadaten werden zusammengeführt …");
    try {
      const result = await putJson(request.base + "/metadata/live", {
        track: values.get("track") || null,
        artist: values.get("artist") || null,
        album: values.get("album") || null,
        imageUrl: values.get("imageUrl") || null,
      });
      if (!request.current()) return;
      metadataStatus.textContent = "Angenommen · Zusammenführung ca. 2 s · kein Radio-Write und kein Playback-Neustart.";
      await new Promise(resolve => window.setTimeout(resolve, 2300));
      if (!request.current() || !await load()) return;
      const metadata = getHealth().metadata;
      if (!metadata || metadata.state === "ERROR") {
        metadataStatus.textContent = uiCopy("Aktueller Stand nicht bestätigt.", "Current state not confirmed.");
        return;
      }
      metadataStatus.textContent = `Aktualisiert · ${formatObservedAt(metadata.observed_at)} · Playback-Aktion ${result.playback_action}.`;
      showToast("Live-Metadaten ohne Sourcewechsel aktualisiert.");
    } catch (error) {
      if (!request.current()) return;
      metadataStatus.textContent = error?.message || String(error);
      showApiError(error, "Live-Metadaten konnten nicht aktualisiert werden");
    } finally {
      finish(metadataForm);
    }
  }

  async function submitClock(event) {
    event.preventDefault();
    const clock = getHealth().clock;
    if (clock?.managed_by_display_layout || clock?.state === "ERROR") return;
    const request = begin(clockForm);
    if (!request) return;
    setFormBusy(clockForm, true);
    try {
      const observed = await putJson(request.base + "/metadata/clock", {
        enabled: document.getElementById("clock-metadata-enabled").checked,
        mode: document.getElementById("clock-metadata-mode").value || "MISSING_TITLE",
        interval_seconds: Number(document.getElementById("clock-metadata-interval").value || 60),
      });
      if (!request.current()) return;
      if (!observed || typeof observed.enabled !== "boolean" ||
          (observed.device_id !== undefined && observed.device_id !== selected())) {
        throw new Error(uiCopy("Aktueller Stand nicht bestätigt.", "Current state not confirmed."));
      }
      getHealth().clock = observed;
      clockStatus.textContent = `Gespeichert · ${observed.enabled ? "aktiv" : "aus"} · ${observed.interval_seconds}s · Hardwarevalidierung offen.`;
      view.renderClock(getHealth());
    } catch (error) {
      if (request.current()) showApiError(error, "LAB-Uhreinstellung konnte nicht gespeichert werden");
    } finally {
      finish(clockForm);
    }
  }

  document.getElementById("research-health-refresh").addEventListener("click", refresh);
  select.addEventListener("change", refresh);
  probe.addEventListener("click", checkAirplay);
  metadataForm.addEventListener("submit", submitMetadata);
  clockForm.addEventListener("submit", submitClock);
  document.getElementById("metadata-artwork").addEventListener("error", event => {
    const fallback = "/static/bmx-icons/orion/monochrome.svg";
    if (!event.target.src.endsWith(fallback)) event.target.src = fallback;
  });
  syncSelection();
  view.render(getHealth());
  return {
    load, syncSelection, timeline: view.timeline, render: () => view.render(getHealth()),
  };
}

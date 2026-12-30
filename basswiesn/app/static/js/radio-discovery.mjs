// Discovery finds hosts. Only the subsequent inventory can bind them to setup targets.
export function verifiedCount(found, inventory) {
  const ids = new Map(), addresses = new Map();
  for (const {device_id, ip_address} of found) {
    ids.set(device_id, (ids.get(device_id) || 0) + 1);
    addresses.set(ip_address, (addresses.get(ip_address) || 0) + 1);
  }
  return found.filter(item => {
    if (!item.device_id || !item.ip_address || item.identity_verified === false) return false;
    if (ids.get(item.device_id) !== 1 || addresses.get(item.ip_address) !== 1) return false;
    const matches = inventory.filter(row => row.device_id === item.device_id || row.ip_address === item.ip_address);
    if (!matches.length) return item.identity_verified === true;
    return matches.length === 1 && matches[0].identity_verified === true
      && matches[0].device_id === item.device_id && matches[0].ip_address === item.ip_address;
  }).length;
}

function append(parent, tag, text, className = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  parent.append(element);
  return element;
}

function diagnostics(box, result, copy) {
  const errors = Array.isArray(result.failures) ? result.failures : [];
  const counts = result.failure_summary ?? {};
  const labels = {
    timeout: copy("Zeitüberschreitungen", "Timeouts"),
    unreachable: copy("Nicht erreichbar", "Unreachable"),
    invalid_response: copy("Ungültige Antworten", "Invalid responses"),
  };
  if (result.descriptor_failures) {
    append(box, "small", copy("Unbestätigte SSDP-Antworten", "Unverified SSDP responses") + ": " + result.descriptor_failures);
  }
  const lines = Object.entries(counts).filter(([, count]) => Number.isSafeInteger(count) && count > 0);
  if (lines.length) {
    // An unused address timing out is not a failed radio.
    append(box, "small", copy("Geprüfte Adressen", "Addresses checked") + " · " +
      lines.map(([key, count]) => (Object.hasOwn(labels, key) ? labels[key] : key) + ": " + count).join(" · "));
  }
  if (!errors.length) return;
  const details = append(box, "details");
  details.open = true;
  append(details, "summary", copy("Geräte mit Fehlern", "Devices with errors"));
  for (const item of errors) {
    const name = item?.device_id || copy("Nicht auswählbar", "Not selectable");
    const reason = item?.reason || copy("Identitätsprüfung fehlgeschlagen", "Identity verification failed");
    append(details, "div", name + ": " + reason, "setup-rebuild-error");
  }
}

export function bindRadioDiscovery({
  setupButton, radiosButton, setupHost, defaultHost, setupBox, radiosBox,
  scan, refreshDevices, refreshInventory, forgetPreview, copy, toast, report,
}) {
  let setup = null;
  let busy = false;
  const incomplete = () => copy(
    "Geräteliste nicht bestätigt. Bitte die Liste aktualisieren.",
    "Device list not confirmed. Please refresh the list.",
  );
  const foundText = n => copy(`${n} Radio(s) gefunden.`, `${n} radio(s) found.`);
  const failed = () => copy("LAN-Suche fehlgeschlagen", "LAN scan failed");

  function render() {
    if (!setupBox) return;
    if (setup && setup.host !== setupHost()) setup = null;
    setupBox.replaceChildren();
    setupBox.dataset.scanState = setup?.phase || "idle";
    if (!setup) {
      append(setupBox, "div", copy("Die Suche wurde noch nicht gestartet.", "Search has not started yet."), "empty");
      return;
    }
    const row = append(setupBox, "div", "", "setup-rebuild-discovery-result");
    if (setup.phase === "running") {
      append(row, "strong", copy("Verbundene Radios werden gesucht …", "Searching for connected radios…"));
      append(row, "span", copy("Begrenzte LAN-Suche; geschützte Ziele bleiben ausgeschlossen.", "Bounded LAN scan; protected targets remain excluded."));
      return;
    }
    if (setup.phase === "failed") {
      append(row, "strong", failed(), "setup-rebuild-error");
      return;
    }
    const { result, verified } = setup;
    const n = result.found.length;
    if (setup.phase === "partial") {
      append(row, "strong", foundText(n));
      append(row, "span", incomplete(), "setup-rebuild-error");
    } else {
      append(row, "strong", copy(`${verified} von ${n} gefundenen Radios sicher bestätigt`,
        `${verified} of ${n} discovered radios safely verified`));
      if (!n) append(row, "small", copy("Prüfe, ob die Radios eingeschaltet und mit demselben Heimnetz wie BASSWIESN verbunden sind.",
        "Check that the radios are on and connected to the same home network as BASSWIESN."));
    }
    append(row, "span", copy("WLAN-Einstellungen wurden nicht verändert.", "Wi-Fi settings were not changed."));
    diagnostics(setupBox, result, copy);
  }

  function renderRadios(result) {
    if (!radiosBox) return;
    radiosBox.replaceChildren();
    if (!result.found.length) append(radiosBox, "div", copy("Keine SoundTouch-Radios gefunden.", "No SoundTouch radios found."), "empty");
    for (const device of result.found) {
      const row = append(radiosBox, "div", "", "event-row scan-result");
      append(row, "span", device.ip_address);
      append(row, "strong", device.name);
      append(row, "small", [device.model, device.firmware].filter(Boolean).join(" · "));
    }
    diagnostics(radiosBox, result, copy);
  }

  async function run(button) {
    if (busy) return;
    busy = true;
    const inSetup = button === setupButton;
    const request = {host: inSetup ? setupHost() : defaultHost(), phase: "running"};
    const active = () => !inSetup || (setup === request && setupHost() === request.host);
    const buttons = [setupButton, radiosButton].filter(Boolean);
    const restore = buttons.filter(node => !node.disabled);
    for (const node of buttons) node.disabled = true;
    try {
      if (inSetup) {
        forgetPreview();
        setup = request;
        render();
      } else if (radiosBox) {
        radiosBox.textContent = copy("Radios werden gesucht…", "Searching for radios…");
      }
      const result = await scan(request.host);
      if (!active()) return;
      if (!Array.isArray(result?.found) || result.found.some(item => !item || typeof item !== "object")) {
        throw new Error("INVALID_DISCOVERY_RESPONSE");
      }
      request.result = result;
      if (!inSetup) renderRadios(result);
      if (!await refreshDevices()) throw new Error("INCOMPLETE_DEVICE_LIST");
      if (!active()) return;
      const inventory = await refreshInventory(active);
      if (!active()) return;
      if (!Array.isArray(inventory)) throw new Error("INCOMPLETE_SETUP_LIST");
      if (inSetup) {
        request.verified = verifiedCount(result.found, inventory);
        request.phase = "complete";
        render();
        const n = result.found.length;
        toast(copy(`${request.verified} von ${n} Radios bestätigt.`, `${request.verified} of ${n} radios verified.`),
          request.verified === n && n > 0 ? "ok" : "warning");
      } else toast(foundText(result.found.length));
    } catch (error) {
      if (!active()) return;
      request.phase = request.result ? "partial" : "failed";
      const message = request.result ? incomplete() : failed();
      if (inSetup) render();
      else if (radiosBox) {
        if (!request.result) radiosBox.replaceChildren();
        append(radiosBox, "div", message, "setup-rebuild-error");
      }
      report(error, message);
    } finally {
      busy = false;
      for (const node of restore) node.disabled = false;
    }
  }

  for (const node of [setupButton, radiosButton]) {
    node?.addEventListener("click", () => run(node));
  }
  render();
  return {render, reset() { setup = null; render(); }};
}

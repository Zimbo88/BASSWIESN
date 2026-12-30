import { controlBinding } from "./control-state.mjs";

// A memory check belongs to one radio and one submission. Catalog rebuilds
// can change the target without firing the select element's change event.
export function bindBatteryPatch({ form, devices, getJson, postJson, uiCopy, showApiError }) {
  const { device_id: select, memory_checked: memory, confirmation } = form.elements;
  const output = document.getElementById("battery-patch-output");
  const plan = document.getElementById("battery-patch-plan");
  const detail = document.getElementById("lab-detail");
  const target = () => controlBinding(devices().find(d => d.device_id === select.value && !d.protected));
  let binding = target();
  let approval = "";
  let revision = 0;
  let writing = false;
  let lastPlan = null;

  function localize() {
    const label = memory.nextSibling;
    if (label?.nodeType === Node.TEXT_NODE) {
      label.textContent = uiCopy("Backup- und Speicherprüfung für dieses Radio gelesen",
        "I have reviewed the backup and memory check for this radio");
    }
  }

  function disarm() {
    approval = "";
    memory.checked = false;
    confirmation.value = "";
  }

  function reset() {
    revision += 1;
    binding = target();
    disarm();
    if (output.dataset.report) output.replaceChildren();
    if (lastPlan !== null && detail.textContent === lastPlan) detail.replaceChildren();
    lastPlan = null;
  }

  function authorize(action, current) {
    const approved = () => memory.checked && approval && approval === target();
    if (!approved()) {
      output.textContent = uiCopy("Bitte zuerst Backup- und Speicherprüfung für dieses Radio bestätigen.",
        "Please confirm the backup and memory check for this radio first.");
      memory.focus();
      return false;
    }
    const prompt = action === "rollback"
      ? uiCopy("BatteryMonitor aus dem Backup wiederherstellen?", "Restore BatteryMonitor from backup?")
      : uiCopy("BatteryMonitor ändern? Backup, Prüfsumme und Rücklesen sind Pflicht.",
        "Change BatteryMonitor? Backup, checksum and readback are mandatory.");
    return window.confirm(`${select.value}: ${prompt}`) && current() && approved();
  }

  async function run(action) {
    const deviceId = select.value;
    if (writing || !deviceId || !target()) return;
    const requested = ++revision;
    const current = () => requested === revision && deviceId === select.value && binding === target();
    const writes = action === "apply" || action === "rollback";
    output.dataset.report = "true";
    const snapshot = new FormData(form);
    if (writes) {
      if (!authorize(action, current)) return;
      // Consume before sending. Even a failed request could have reached the device.
      disarm();
      writing = true;
    }
    output.textContent = uiCopy("BatteryMonitor LAB-Aktion wird vorbereitet …", "Preparing BatteryMonitor LAB action …");
    const id = encodeURIComponent(deviceId);
    try {
      let result;
      if (action === "plan") {
        result = await getJson(`/api/devices/${id}/battery/patch-plan`);
        if (!current()) return;
        lastPlan = JSON.stringify(result, null, 2);
        detail.textContent = lastPlan;
        result = result.plan || result;
      } else if (action === "status") {
        result = await getJson(`/api/battery/status/${id}`);
        if (!current()) return;
        if (result.device_id === deviceId && result.battery_detected == null) {
          const note = uiCopy("Nur Softwarestand geprüft. Akku und Ladestand wurden nicht gemessen.",
            "Software status only. Battery presence and charge have not been measured.");
          output.textContent = note + "\n\n" + JSON.stringify(result, null, 2);
          return;
        }
      } else if (action === "dry-run") {
        result = await postJson(`/api/battery/patch/${id}/dry-run`, {});
      } else if (writes) {
        result = await postJson(`/api/battery/patch/${id}/${action}`, {
          confirmation: snapshot.get("confirmation") || "",
          memory_checked: snapshot.get("memory_checked") === "on",
        });
      }
      if (current()) output.textContent = JSON.stringify(result, null, 2);
    } catch (error) {
      if (!current()) return;
      output.textContent = `${error.message}\n\nApply: BASSWIESN BATTERY PATCH\nRollback: BASSWIESN BATTERY ROLLBACK`;
      showApiError(error, uiCopy("BatteryMonitor LAB-Aktion fehlgeschlagen", "BatteryMonitor LAB action failed"));
    } finally {
      if (writes) writing = false;
    }
  }

  select.addEventListener("change", reset);
  memory.addEventListener("change", () => {
    approval = memory.checked && binding === target() ? binding : "";
    if (!approval) memory.checked = false;
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    run(event.submitter?.dataset.batteryAction || "status");
  });
  plan.addEventListener("click", () => run("plan"));
  window.addEventListener("pagehide", reset);
  disarm();
  localize();
  return { localize, refreshTarget: () => { if (binding !== target()) reset(); } };
}

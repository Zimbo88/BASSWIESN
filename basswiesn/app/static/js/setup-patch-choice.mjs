import { activeJob } from "./setup-job-monitor.mjs";

// This list is the firmware installer's scope, not the catalogue of LAB experiments.
const parts = ["display", "bootlogo"];
export const supportsPresentation = device => device.presentation_supported === true
  && device.model !== "SoundTouch 10" && !device.presentation_unavailable_reason;
const canPatch = device => device.eligible === true && supportsPresentation(device);

export class PatchChoice {
  constructor(control, list) {
    this.control = control;
    this.list = list;
    this.clear();
    control.addEventListener("change", () => { this.explicit = control.value; });
    list.addEventListener("change", event => {
      const {patch, radio} = event.target.dataset;
      if (!parts.includes(patch)) return;
      const selected = this.drafts.get(radio);
      if (!selected) return;
      if (event.target.checked) selected.add(patch);
      else selected.delete(patch);
    });
  }

  clear() {
    this.explicit = null;
    this.restoreBlocked = false;
    this.drafts = new Map();
    this.lastRender = null;
    this.list.hidden = true;
    this.list.replaceChildren();
  }

  update(selected, labels, job) {
    const active = activeJob(job);
    const options = active ? job.plan?.options : null;
    const eligible = selected.filter(canPatch);
    const patchable = eligible.length > 0;
    const restorable = patchable && selected.length === eligible.length;
    const control = this.control;
    control.querySelector('[value="patched"]').disabled = !patchable;
    control.querySelector('[value="original"]').disabled = !restorable;
    // Keep the requested operation visible. Changing rooms must never turn
    // removal into an ordinary setup (which changes the server destination).
    this.restoreBlocked = !active && this.explicit === "original" && !restorable;
    control.value = active ? options?.presentation_mode || "normal"
      : this.restoreBlocked ? "original" : patchable ? this.explicit || "patched" : "normal";
    control.setAttribute("aria-invalid", String(this.restoreBlocked));
    control.disabled = active;
    this.list.hidden = control.value !== "patched";
    if (this.list.hidden) return;

    // Repeated renders (e.g. on host, locale or job changes) must not reset a
    // choice. In particular do not replace the input that has keyboard focus.
    const signature = JSON.stringify([eligible.map(d => [d.device_id, d.name]), labels, active, options]);
    if (this.lastRender === signature) return;
    this.lastRender = signature;
    const hint = document.createElement("p");
    hint.textContent = labels.guidance;
    this.list.replaceChildren(hint);
    for (const device of eligible) {
      const id = device.device_id;
      if (!active && !this.drafts.has(id)) this.drafts.set(id, new Set(parts));
      const checked = active
        ? new Set(options?.presentation_by_device ? options.presentation_by_device[id] : parts)
        : this.drafts.get(id);
      const group = document.createElement("fieldset");
      const name = document.createElement("legend");
      name.textContent = device.name ? device.name + " · " + id : id;
      group.append(name);
      for (const part of parts) {
        const label = document.createElement("label");
        const box = document.createElement("input");
        box.type = "checkbox";
        box.dataset.radio = id;
        box.dataset.patch = part;
        box.checked = checked.has(part);
        box.disabled = active;
        label.append(box, document.createTextNode(labels[part]));
        group.append(label);
      }
      this.list.append(group);
    }
  }

  summary(labels) {
    // Read the visible set, including a running job on a newly opened page.
    // The request itself always comes from the per-radio draft below.
    const groups = this.list.querySelectorAll("fieldset").length;
    const checked = [...this.list.querySelectorAll("input:checked")];
    if (!checked.length) return labels.empty;
    if (checked.length === groups * parts.length) return labels.patched;
    return parts.flatMap(part => {
      const count = checked.filter(box => box.dataset.patch === part).length;
      if (!count) return [];
      return groups === 1 ? [labels[part]] : [labels[part] + ": " + count + "/" + groups];
    }).join(" · ");
  }

  selection(selected) {
    return Object.fromEntries(selected.map(device => [device.device_id,
      canPatch(device) ? parts.filter(part => this.drafts.get(device.device_id)?.has(part)) : [],
    ]));
  }
}

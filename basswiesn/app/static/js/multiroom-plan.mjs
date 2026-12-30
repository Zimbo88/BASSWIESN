import { controlBinding, matchesZonePreview } from "./control-state.mjs";

// A form is merely an intention. Only a response for this exact revision,
// target inventory and volume policy may enable the separate confirmation.
export function createMultiroomPlan({ readForm, devices, valid, isLeaving }) {
  let revision = 0;
  let pending = null;
  let topology = null;

  function binding(id) {
    const matches = devices().filter(device => device.device_id === id);
    return id && matches.length === 1 && !matches[0].protected ? controlBinding(matches[0]) : "";
  }

  function snapshot() {
    const payload = readForm();
    const ids = [payload.master_device_id, ...payload.member_device_ids];
    if (topology) payload.room_group = { ...topology };
    return { payload, ids, bindings: ids.map(binding), revision };
  }

  function reset(edited = false) {
    revision++;
    pending = null;
    if (edited) topology = null;
  }

  function current(plan) {
    return plan.revision === revision && !isLeaving() && valid()
      && JSON.stringify(plan) === JSON.stringify(snapshot());
  }

  function eligible(plan) {
    return plan.ids.length >= 2 && plan.bindings.every(Boolean)
      && new Set(plan.ids).size === plan.ids.length;
  }

  function approve(plan, result) {
    if (!current(plan) || !eligible(plan) || !matchesZonePreview(plan.payload, result)) return false;
    pending = plan;
    return true;
  }

  // Group members can be listed in a different order in the current inventory.
  // Compare exact sets, not just counts, before carrying a saved revision over.
  function adopt(group) {
    reset(true);
    const plan = snapshot();
    const members = new Set(group.member_device_ids);
    if (!eligible(plan) || !current(plan) || plan.payload.master_device_id !== group.master_device_id
        || members.size !== group.member_device_ids.length
        || !plan.payload.member_device_ids.every(id => members.delete(id)) || members.size
        || !Number.isSafeInteger(group.id) || group.id < 1
        || ![group.revision, group.observed_revision].every(value =>
          typeof value === "string" && /^[a-f0-9]{64}$/.test(value))) return false;
    topology = { id: group.id, revision: group.revision, observed_revision: group.observed_revision };
    return true;
  }

  return {
    snapshot, current, eligible, binding, approve, adopt, reset,
    pending: () => pending, fromSavedGroup: () => Boolean(topology), revision: () => revision,
  };
}

export function confirmedZoneChange(result, id) {
  return result?.verified === true && !result.reconciliation_required && result.verification?.[id]?.ok === true
    && Object.values(result.verification).every(row => row?.ok === true);
}

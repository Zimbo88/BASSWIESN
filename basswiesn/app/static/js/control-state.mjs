import { ceilingRejection } from "./ceiling-rejection.mjs";
import { dlnaStartRejection } from "./dlna-start.mjs";

export { dlnaStartMessage } from "./dlna-start.mjs";
export { installEveningLimit, startVolume } from "./evening-limit.mjs";
export { installStartVolume, smartVolumeNote, startsPlayback, volumeRequest } from "./remote-volume.mjs";
export { presetNames, renderPlayback, sourceAllows } from "./remote-playback.mjs";

// STOP_STATE also accompanies a source failure. Hiding that failure behind
// a normal stop would give the two remotes different recovery instructions.
export function playbackStatusKey(state) {
  if (state?.source === "INVALID_SOURCE") return "invalid";
  if (state?.source === "STANDBY") return "standby";
  switch (state?.play_status) {
    case "PLAY_STATE": return "playing";
    case "PAUSE_STATE": return "paused";
    case "STOP_STATE": return "stopped";
    case "BUFFERING_STATE": return "buffering";
    default: return "unknown";
  }
}

/**
 * One explicit control action, followed by one identity-bound observation.
 * A lost command reply is not proof of failure: never replay the action.
 * This coordinator is a UI barrier, not a replacement for server write guards.
 * Its uncertainty memory lasts for this document; the backend owns durable
 * operation records and must enforce safety across tabs and restarts.
 *
 * @typedef {{device_id: string, verified: boolean, volume: number, muted?: boolean | null,
 *   source?: string, play_status?: string, now_playing?: object}} Readback
 * @typedef {{kind: string, deviceId: string, result?: unknown, code?: string,
 *   readback?: Readback, error?: unknown, actionError?: unknown}} Outcome
 */

/**
 * Only an invalidation can cross documents. A same-origin browser tab is
 * not a trusted radio, and may no longer have the same login. Never send
 * snapshots, credentials or command results, or initiate a request on receipt.
 * @param {string} deviceId
 * @param {() => void} changed
 */
export function watchRemoteChanges(deviceId, changed, Channel = globalThis.BroadcastChannel) {
  try {
    if (!Channel) return;
    const channel = new Channel("basswiesn:remote:" + deviceId);
    channel.onmessage = event => {
      if (event.data === "invalidate") changed();
    };
    return {
      announce() {
        try { channel.postMessage("invalidate"); } catch { /* Optional, never retry a write. */ }
      },
      close() { channel.onmessage = null; channel.close(); },
    };
  } catch { /* Storage restrictions may disable even same-origin channels. */ }
}

/**
 * Both remotes use the same commands. The volume endpoint returns the
 * observed integer (including zero) in verified; the other two use booleans.
 * Preserve that observed value for the independent readback comparison.
 */
export function checkedCommand(id, receipt, { key, station, volume, ceiling, exact }) {
  if (!receipt || receipt.device_id !== id || receipt.dry_run !== false
      || receipt.ok !== true || receipt.status !== "VERIFIED" || receipt.reconciliation_required
      || (volume === undefined ? receipt.verified !== true :
        !Number.isInteger(volume) || volume < 0 || volume > 100 || receipt.verified !== volume)
      || (key !== undefined && receipt.key !== key)
      || (station !== undefined && String(receipt.station_id) !== station)) {
    throw new Error("unconfirmed_command_receipt");
  }
  if (ceiling !== undefined) {
    const confirmed = receipt.confirmed_volume;
    if (!Number.isInteger(ceiling) || ceiling < 0 || ceiling > 5 || receipt.volume_ceiling !== ceiling
        || !Number.isInteger(confirmed) || confirmed < 0 || confirmed > ceiling
        || receipt.readback?.volume !== confirmed) throw new Error("unconfirmed_start_limit");
    return { ...receipt, verified_value: confirmed };
  }
  const silencing = (key === "POWER" || key === "PLAY_PAUSE")
    && receipt.readback_active === false && receipt.confirmed_volume === null;
  if (Number.isInteger(exact) && !silencing) {
    if (exact < 0 || exact > 100 || receipt.confirmed_volume !== exact || receipt.readback?.volume !== exact)
      throw new Error("unconfirmed_start_volume");
    return { ...receipt, verified_value: exact };
  }
  return volume === undefined ? receipt : { ...receipt, verified_value: receipt.verified, verified: true };
}

// Name/last-seen updates alone do not invalidate a read. Moving a device,
// losing reachability or installing firmware can invalidate its old state.
export function controlBinding(device) {
  return device ? JSON.stringify([device.device_id, device.radio_device_id, device.ip_address,
    device.firmware, device.reachable === false, Boolean(device.protected)]) : "";
}

// Only an explicit, target-bound precondition rejection proves that the
// volume command was not dispatched. A generic 409 can also follow a write.
function rejectionKind(error, id) {
  const ceiling = ceilingRejection(error, id);
  if (ceiling) return ceiling;
  const reason = (error?.payload ?? error?.detail)?.detail;
  if (error?.status !== 409 || reason?.device_id !== id || reason.status !== "BLOCKED"
      || reason.reconciliation_required !== false) return "uncertain";
  if (reason.code === "audio_safety_locked") return "audio_locked";
  if (reason.code === "WRITE_PRECONDITION_FAILED" && reason.failed_setting === "volume" && reason.applied === 0)
    return "volume_changed";
  return "uncertain";
}

function observationKind(result, readback) {
  const expected = result.verified_value ?? result.smart_volume?.final;
  if (Number.isInteger(expected) && expected !== readback.volume) return "diverged";
  // Older radios may report the level alone. That still confirms a volume
  // change, but cannot resolve a toggle without risking a second MUTE.
  const muted = result.smart_volume?.final_muted ?? result.readback?.muted;
  if (typeof muted === "boolean" && typeof readback.muted === "boolean") {
    if (muted !== readback.muted) return "diverged";
  } else if (result.key === "MUTE") return "uncertain";
  return "observed";
}

// Checking only every(row.ok) can accept an empty or partial readback and
// even two copies of the master instead of a missing room.
export function completeReceipts(ids, rows, check) {
  const expected = new Set(ids);
  return ids.length > 0 && expected.size === ids.length && Array.isArray(rows)
    && rows.every(row => row?.ok === true && expected.delete(row.device_id) && check(row))
    && expected.size === 0;
}

function sameVolumePlan(plan, response) {
  const requested = Object.entries(plan.start_volumes);
  return response.preserve_volumes === plan.preserve_volumes
    && response.set_start_volumes === plan.set_start_volumes
    && response.latency_mode === plan.latency_mode
    && Object.keys(response.start_volumes ?? {}).length === requested.length
    && requested.every(([id, value]) => response.start_volumes[id] === value);
}

export function matchesZonePreview(plan, result) {
  const members = new Set(plan.member_device_ids);
  const rooms = new Set([plan.master_device_id, ...members]);
  return result?.dry_run === true && result.blocked === false
    && Array.isArray(result.protected_devices) && !result.protected_devices.length
    && result.master === plan.master_device_id && Array.isArray(result.members)
    && result.members.every(id => members.delete(id)) && members.size === 0
    && (!plan.read_volumes || (Array.isArray(result.current_volumes)
      && result.current_volumes.every(row => !row?.protected && rooms.delete(row?.device_id)) && rooms.size === 0))
    && sameVolumePlan(plan, result);
}

export function verifiedZone(plan, result) {
  if (result?.dry_run !== false || result.reconciliation_required || !sameVolumePlan(plan, result)) return false;
  const action = plan.preserve_volumes ? "NONE" :
    plan.set_start_volumes ? "SET_INDIVIDUAL_START_VOLUMES_BEFORE_ZONE" : "SET_REQUESTED_VOLUME";
  if (result.automatic_volume_action !== action) return false;
  return completeReceipts([plan.master_device_id, ...plan.member_device_ids], result.verification, row => {
    if (row.zone_ok !== true || row.zone?.master_device_id !== plan.master_device_id
        || !Number.isInteger(row.volume) || row.volume < 0 || row.volume > 100) return false;
    // Individual volumes are read before joining. Later changes made by
    // the firmware are reported separately, never silently "corrected".
    if (plan.set_start_volumes) return row.start_volume_verified_before_zone === true;
    return plan.preserve_volumes || (row.volume === plan.volume && result.volume === plan.volume);
  });
}

/** @param {{selectedDeviceId: () => string, allowed: (id: string) => boolean,
 * readState: (id: string, options: {signal: AbortSignal}) => Promise<Readback>,
 * watch?: typeof watchRemoteChanges,
 * commit: (outcome: Outcome) => void}} ports */
export function createControlState(ports) {
  let busy = false;
  let generation = 0;
  let peer;
  let peerId;
  let peerChanged = false;
  /** @type {AbortController | undefined} */
  let readController;
  const uncertain = new Set();

  function invalidate(requireReadFor) {
    if (requireReadFor) uncertain.add(requireReadFor);
    generation += 1;
    peer?.close();
    peer = undefined;
    peerId = undefined;
    // Only GET has a cancellation signal. Navigation cannot undo a POST.
    readController?.abort();
  }

  /** @param {string} deviceId */
  function blocked(deviceId) {
    return uncertain.has(deviceId);
  }

  function external(deviceId) {
    uncertain.add(deviceId);
    const outcome = { kind: "external", deviceId };
    ports.commit(outcome);
    return outcome;
  }

  // A group change affects the selected radio and its members. Do not retain
  // subscriptions to other rooms or send the membership list to another tab.
  function announceChanges(identities) {
    for (const id of new Set(identities)) {
      if (id === peerId) peer?.announce();
      else {
        const notice = ports.watch?.(id, () => {});
        notice?.announce();
        notice?.close();
      }
    }
  }

  /** @param {string} deviceId
   * @param {((id: string) => Promise<unknown>) | undefined} action
   * @param {{station?: string}} [expected]
   * @returns {Promise<Outcome>} */
  async function run(deviceId, action, expected) {
    if (!busy && peerId && deviceId !== peerId && ports.selectedDeviceId() === deviceId) invalidate();
    const epoch = generation;
    const current = () => generation === epoch
      && ports.selectedDeviceId() === deviceId && ports.allowed(deviceId);
    if (busy || !deviceId || !current()) return { kind: "skipped", deviceId };
    if (action && blocked(deviceId)) {
      const outcome = { kind: "blocked", deviceId };
      ports.commit(outcome);
      return outcome;
    }
    if (!peer && ports.watch) {
      peerId = deviceId;
      peer = ports.watch(deviceId, () => {
        if (!current()) return;
        // Never interrupt a write or its readback. A simultaneous remote
        // action makes the ordering uncertain, even if both responses arrive.
        if (busy) peerChanged = true;
        else external(deviceId);
      });
    }
    busy = true;
    peerChanged = false;
    let result;
    let actionError;
    let actionFailed = false;
    const attempted = Boolean(action);
    try {
      if (action) {
        // Mark before await: selection changes, aborts and thrown non-Error
        // values must not accidentally clear the need for reconciliation.
        uncertain.add(deviceId);
        announceChanges([deviceId]);
        try {
          result = await action(deviceId);
          if (!result || typeof result !== "object" || Array.isArray(result)
              || ("device_id" in result && result.device_id !== deviceId)
              || ("verified" in result && result.verified !== true)
              || ("dry_run" in result && result.dry_run !== false)
              || ("ok" in result && result.ok === false)) {
            throw new Error("invalid_command_receipt");
          }
        }
        catch (error) { actionFailed = true; actionError = error; }
      }
      if (!current()) return { kind: "stale", deviceId };
      // The server refused this particular station before opening a radio
      // transport. Don't cause the first radio contact with a follow-up GET.
      const refusal = actionFailed && dlnaStartRejection(actionError, deviceId, expected?.station);
      if (refusal) {
        if (peerChanged) return external(deviceId);
        const outcome = { kind: "dlna_blocked", deviceId, code: refusal };
        ports.commit(outcome);
        uncertain.delete(deviceId);
        return outcome;
      }
      readController = new AbortController();
      const readback = await ports.readState(deviceId, { signal: readController.signal });
      if (!current()) return { kind: "stale", deviceId };
      if (peerChanged) return external(deviceId);
      if (!readback || readback.verified !== true || readback.device_id !== deviceId
          || (readback.muted != null && typeof readback.muted !== "boolean")
          || !Number.isInteger(readback.volume) || readback.volume < 0 || readback.volume > 100) {
        throw new Error("invalid_radio_readback");
      }
      // Reading a current state cannot prove which action caused it. The user
      // explicitly reloads after uncertainty before another command is enabled.
      const kind = actionFailed ? rejectionKind(actionError, deviceId) : attempted ? observationKind(result, readback) : "read";
      const outcome = { kind, deviceId, result, readback, actionError };
      ports.commit(outcome);
      // An explicit lock blocks playback server-side. Keep STOP available.
      if (["read", "observed", "audio_locked", "ceiling_wake"].includes(kind)) uncertain.delete(deviceId);
      return outcome;
    } catch (error) {
      if (!current()) return { kind: "stale", deviceId };
      if (peerChanged) return external(deviceId);
      uncertain.add(deviceId);
      const outcome = { kind: attempted ? "readback_failed" : "read_failed",
        deviceId, result, error, actionError };
      ports.commit(outcome);
      return outcome;
    } finally {
      if (attempted) announceChanges([deviceId]);
      busy = false;
      readController = undefined;
    }
  }

  return { run, invalidate, blocked, announceChanges };
}

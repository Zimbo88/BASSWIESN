// The full UI and the standalone remote put the same HTTP response in
// different error properties. Neither an HTTP status nor a code alone is
// enough to tell a listener that no write was attempted.
export function ceilingRejection(error, deviceId, command = null) {
  const reason = (error?.payload ?? error?.detail)?.detail;
  if (!deviceId || reason?.device_id !== deviceId) return null;
  const accepts = suffix => (command === null || command === "KEY") && reason.code === "KEY_" + suffix
    || (command === null || command === "STATION") && reason.code === "STATION_" + suffix;
  if (error.status === 409 && reason.status === "BLOCKED" && reason.reconciliation_required === false
      && accepts("CEILING_WAKE_UNSAFE")) return "ceiling_wake";
  if (error.status === 502 && reason.status === "DIVERGED" && reason.reconciliation_required === true
      && accepts("CEILING_EXCEEDED")) return "ceiling_exceeded";
  return null;
}

export function ceilingNotice(error, deviceId, command, language, uiCopy) {
  const kind = ceilingRejection(error, deviceId, command);
  if (!kind) return "";
  const text = globalThis.BasswiesnI18n?.stationSafety?.(language);
  if (kind === "ceiling_wake") {
    return text ? text.blocked + " " + text.alternative : uiCopy(
      "Kein Start aus Standby: Das Radio kann das Lautstärkelimit beim Aufwachen überschreiten.",
      "No start attempted: waking the radio could exceed the volume limit.");
  }
  return text?.exceeded || uiCopy(
    "Lautstärkelimit überschritten. Lautstärke, Stummschaltung und Quelle am Radio prüfen.",
    "Volume limit exceeded. Check volume, mute and source on the radio.");
}

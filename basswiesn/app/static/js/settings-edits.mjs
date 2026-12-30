// Compare the values the user could edit, not defaults returned by another tab.
export function changedSettings(previous, current) {
  return Object.fromEntries(Object.entries(current).filter(([name, value]) =>
    Object.hasOwn(previous, name) && previous[name] !== value));
}

function comparable(name, value) {
  if (name === "lan_host" && typeof value === "string") return value.trim();
  if (name === "safe_startup_volume" && /^\d{1,3}$/.test(String(value))) return String(Number(value));
  if (["protected_device_ips", "ip_write_allowed_ips", "protected_device_ids", "offline_allowed_stream_hosts"].includes(name)) {
    const parts = String(value).split(/[,;\s]+/).filter(Boolean).map(part => {
      if (name === "protected_device_ids") return part.toUpperCase();
      if (name === "offline_allowed_stream_hosts") return part.toLowerCase();
      if (part.includes(":")) {
        try { return new URL("http://[" + part + "]/").hostname; } catch { return part; }
      }
      return part;
    });
    return name === "ip_write_allowed_ips" ? parts.join(",") : [...new Set(parts)].sort().join(",");
  }
  return value;
}

export function editsConfirmed(sent, received) {
  if (!received || typeof received.web_language !== "string" ||
      !["easy", "standard", "lab"].includes(received.ui_mode)) return false;
  return Object.entries(sent).every(([key, value]) => Object.hasOwn(received, key) &&
    received[key] != null && comparable(key, received[key]) === comparable(key, value));
}

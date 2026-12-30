/** Browser-local choice only. The server samples actual volume under its own
 * device lock, not from a slider, a previous session or another room. */
const choices = new Map();
const keyFor = id => "basswiesn:evening-limit:" + id;

function saved(id) {
  if (!id) return "";
  if (choices.has(id)) return choices.get(id);
  try {
    const value = localStorage.getItem(keyFor(id));
    if (value !== null) return value;
  } catch {
    // Unknown is not "off": losing access must not turn a ceiling into
    // an exact request. An explicit choice can still work on this page.
    return null;
  }
  return "";
}

export function startVolume(id, exact, lab) {
  const limit = lab ? saved(id) : "";
  if (limit === "") return exact;
  if (limit === null || !/^[0-5]$/.test(limit)) throw new Error("invalid_evening_limit");
  // A lower exact setting remains a maximum, never a request to turn up.
  return { ceiling: Math.min(Number(limit), exact ?? 5) };
}

export function installEveningLimit(anchor, current, active, isGerman) {
  const label = document.createElement("label");
  const title = document.createElement("span");
  const select = document.createElement("select");
  const note = document.createElement("small");
  label.dataset.authoredCopy = "true";
  select.id = anchor.id + "-ceiling";
  select.append(new Option("", ""));
  for (let n = 0; n <= 5; n++) select.append(new Option(String(n), String(n)));
  label.append(title, select, note);
  anchor.after(label);

  let bound = "";
  function sync() {
    bound = current();
    label.hidden = !active() || !bound;
    if (label.hidden) return;
    const de = isGerman();
    label.lang = de ? "de" : "en";
    title.textContent = de ? "Abendlimit · LAB" : "Evening limit · LAB";
    select.options[0].text = de ? "Aus" : "Off";
    note.textContent = de
      ? "Für Sender und Presets im LAB. Senkt bei Bedarf ab, erhöht nie. Kein Start aus Standby. Pro Radio in diesem Browser, nicht für Gruppen."
      : "For LAB stations and presets. Reduces volume if needed, never raises it. No start from standby. Per radio in this browser, not for groups.";
    const stored = saved(bound);
    if (stored === null || !/^[0-5]?$/.test(stored)) {
      select.selectedIndex = -1;
      note.textContent = de
        ? "Gespeichertes Limit nicht lesbar. Bitte vor dem Start neu wählen."
        : "Stored limit unavailable. Choose a setting before starting.";
    } else {
      select.value = stored;
    }
  }
  select.addEventListener("change", () => {
    if (!active() || !bound || current() !== bound) return sync();
    const value = select.value;
    try {
      localStorage.setItem(keyFor(bound), value);
      choices.delete(bound);
    } catch {
      choices.set(bound, value);
    }
    sync();
  });
  window.addEventListener("storage", event => {
    if (!event.key) choices.clear();
    else if (event.key.startsWith("basswiesn:evening-limit:")) choices.delete(event.key.slice("basswiesn:evening-limit:".length));
    if (!event.key || event.key === keyFor(bound)) sync();
  });
  sync();
  return sync;
}

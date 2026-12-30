// A gesture only opens a preview. Captures, key repeat and physical preset
// changes are never consumed here. Timing applies solely to this browser pad.
const path = "/api/lab/buttons";
const keys = ["1","2","3","4","5","6"];
function node(tag, label = "", cls = "") {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = label;
  return el;
}
function button(name, run) {
  const el = node("button", name, "command");
  el.type = "button";
  el.onclick = run;
  return el;
}
function picker(label, parent) {
  const field = node("label", label);
  const select = node("select");
  field.append(select);
  parent.append(field);
  return select;
}

function gestures(container, preview, reset, signal, t) {
  const down = new Map();
  const clear = () => {
    for (const {key} of down.values()) key.setAttribute("aria-pressed","false");
    down.clear();
  };
  window.addEventListener("blur",clear,{signal});
  document.addEventListener("visibilitychange",clear,{signal});
  signal.addEventListener("abort",clear,{once:true});
  for (const digit of keys) {
    const key = button(t("Preset","Preset") + " " + digit, null);
    key.setAttribute("aria-pressed","false");
    key.style.touchAction = "none";
    key.style.userSelect = "none";
    key.oncontextmenu = event => event.preventDefault();
    key.onpointerdown = event => {
      if (event.button !== 0 || down.size >= 2 || [...down.values()].some(v => v.digit === digit)) {
        clear();
        return;
      }
      reset();
      key.setPointerCapture(event.pointerId);
      key.setAttribute("aria-pressed","true");
      down.set(event.pointerId, {digit,key,at:event.timeStamp});
    };
    key.onpointercancel = clear;
    key.onlostpointercapture = e => { if (down.has(e.pointerId)) clear(); };
    key.onpointerup = event => {
      const current = down.get(event.pointerId);
      if (!current || current.key !== key) return;
      const pressed = [...down.values()];
      clear();
      const box = key.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right ||
          event.clientY < box.top || event.clientY > box.bottom) return;
      const held = event.timeStamp - pressed.at(-1).at;
      if (held > 10000) return;
      if (pressed.length === 1 && held >= 1500) preview(digit);
      if (pressed.length === 2 && pressed[1].at - pressed[0].at <= 350 && held >= 150)
        preview(pressed.map(v => v.digit).sort().join("+"));
    };
    // Accessible equivalent of a hold. A normal pointer click never fires it.
    key.onclick = e => { if (e.detail === 0 && !e.pointerType) preview(digit); };
    container.append(key);
  }
  return clear;
}

export async function render({root, id, rooms, t, signal, api, openScene}) {
  const selected = rooms.find(room => room.device_id === id);
  if (!selected || !id) {
    root.textContent = t("Bitte ein Radio wählen.","Choose a radio first.");
    return;
  }
  const room = `${selected.name} · ${id}`;
  const title = node("h4", t("Tastenaktionen","Button actions") + " · " + room);
  const help = node("small", t(
    "Nur hier im Browser. Das Radio und seine echten Presettasten bleiben unverändert. 1,5 Sekunden halten oder zwei Tasten fast gleichzeitig drücken und kurz halten. Erst loslassen, dann bestätigen.",
    "Only on this web keypad. Physical radio presets stay unchanged. Hold for 1.5 seconds or briefly hold two keys together. Release, then confirm."));
  const panel = node("fieldset","","tools-card");
  const pad = node("div","","tools-row");
  const preview = node("div","","tools-row");
  const status = node("div");
  status.setAttribute("role","status");
  const assignments = node("section","","tools-pane");
  const fields = node("div","","tools-row");
  const first = picker(t("Taste","Key"),fields);
  const second = picker(t("Zweite Taste","Second key"),fields);
  const actions = picker(t("Aktion","Action"),fields);
  for (const value of keys) first.add(new Option(value,value));
  const keyName = () => [first.value,second.value].filter(Boolean).sort().join("+");
  function choose() {
    second.replaceChildren(new Option(t("Keine · Langdruck","None · long press"),""));
    for (const value of keys) if (value !== first.value) second.add(new Option(value,value));
  }
  first.onchange = choose;
  choose();
  const counts = new Map();
  const nameKey = choice => choice.action + ":" + (choice.label ?? "").normalize().toLowerCase();
  function label(choice) {
    if (choice.action === "night")
      return t("Nachtmodus · einmalig auf höchstens 10 senken","Night mode · lower once to at most 10");
    const type = choice.action === "scene" ? t("Szene","Scene") : t("Sender","Station");
    const suffix = counts.get(nameKey(choice)) > 1 ? " · #" + choice.id : "";
    return type + ": " + choice.label + suffix;
  }
  const note = node("details");
  note.append(node("summary",t("Was erkennt das Radio?","What does the radio recognize?")),
    node("p",t("Die Firmware kennt press (Drücken), repeat (Halten), release (Loslassen), timeout sowie pnh und xpnh. Diese Meldungen belegen weder eine physische Taste noch freie Kombinationen. Gespeicherte Meldungen lassen sich im Zubehörverlauf auswerten. Halte die echten Presettasten nicht zum Test gedrückt: Das kann den Sender überschreiben.",
      "Firmware messages include press, repeat, release, timeout, pnh and xpnh. These do not prove a physical press or free key combinations. Use accessory history to inspect saved messages. Do not test by holding a physical preset: this could overwrite it.")));
  const save = button(t("Belegung speichern","Save shortcut"),() => {
    const key = keyName();
    if (view.assignments[key] && !window.confirm(t("Diese Belegung ersetzen?","Replace this shortcut?"))) return;
    void edit(key,actions.value,true);
  });
  const reload = button(t("Neu laden","Reload"), () => run());
  const hint = node("small");
  fields.append(save);
  panel.append(node("legend",t("Browser-Tasten","Web keypad")),pad,preview,assignments,
    node("h4",t("Neue Belegung","New shortcut")),fields,hint,note);
  root.replaceChildren(title,help,status,panel,reload);
  let view, busy = false;
  const active = () => !signal.aborted && root.isConnected && document.body.classList.contains("lab-mode");
  const resolve = ref => view.choices.find(c => c.ref === ref);
  const clear = gestures(pad,show,() => preview.replaceChildren(),signal,t);
  function show(key) {
    if (!active() || busy || panel.disabled) return;
    preview.replaceChildren();
    const binding = view.assignments[key];
    const choice = binding?.enabled && resolve(binding.choice);
    if (!choice) {
      status.textContent = t("Keine aktive Belegung. Keine Aktion.","No active shortcut. No action.");
      return;
    }
    const message = `${room} · ${key} · ${label(choice)}`;
    const scene = choice.action === "scene";
    const info = choice.action === "station"
      ? t("Start am einzelnen Radio mit seinem aktuellen Pegel. Die Firmware kann ihn beim Aufwecken ändern.",
        "Starts a standalone radio at its current volume. Firmware may change the level on wake.")
      : scene ? t("Raumauswahl öffnen. Bestätigung folgt dort.","Open room selection. Confirm separately there.")
        : t("Nur für ein einzelnes spielendes Radio. Keine automatische Rückstellung.",
          "Only for a single playing radio. No automatic restore.");
    preview.append(node("strong",message),node("small",info),
      button(scene ? t("Szene öffnen","Open scene") : t("Ausführen","Run"), () => {
        if (!active() || busy || panel.disabled) return;
        if (scene) return openScene({id:choice.id,revision:choice.scene_revision});
        if (window.confirm(message + "\n" + info) && active()) void run("/apply",{gesture:key, confirm:true},choice);
      }), button(t("Abbrechen","Cancel"), () => preview.replaceChildren()));
    status.textContent = t("Vorschau · noch keine Änderung.","Preview · nothing changed.");
    preview.scrollIntoView({block:"nearest"});
  }
  function edit(gesture,choice,enabled) { return run("/save",{gesture,choice,enabled}); }
  function draw() {
    // Keep the picker, saved binding and confirmation equally unambiguous.
    counts.clear();
    for (const choice of view.choices) {
      const key = nameKey(choice);
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    actions.replaceChildren();
    for (const choice of view.choices) actions.add(new Option(label(choice),choice.ref));
    assignments.replaceChildren();
    hint.textContent = view.catalogue_limited ? t("Die ersten 500 Sender sind auswählbar.",
      "The first 500 stations are available.") : "";
    for (const [key,item] of Object.entries(view.assignments)) {
      const line = node("div","","tools-row");
      const choice = resolve(item.choice);
      line.append(node("strong", key + " · " + (choice ? label(choice)
        : t("Ziel geändert · neu belegen","Target changed · reassign"))));
      if (choice && item.enabled) line.append(button(t("Vorschau","Preview"), () => show(key)));
      if (choice) line.append(button(item.enabled ? t("Deaktivieren","Disable") : t("Aktivieren","Enable"),
        () => edit(key,item.choice,!item.enabled)));
      line.append(button(t("Entfernen","Remove"), () => edit(key,null,false)));
      assignments.append(line);
    }
    if (!assignments.childElementCount) assignments.append(node("small",
      t("Noch keine Belegung. Es wird keine Taste an das Radio gesendet.","No shortcuts yet. No key is sent to the radio.")));
  }
  async function run(suffix = "", payload = {}, choice = null) {
    if (busy || !active()) return;
    panel.disabled = reload.disabled = busy = true;
    clear();
    preview.replaceChildren();
    status.textContent = t("Bitte warten …","Please wait…");
    let receipt = "";
    try {
      const data = suffix ? {device_id:id,revision:view.revision,...payload} : {device_id:id};
      let next = await api.postJson(path + suffix,data,suffix ? {} : {signal});
      if (!active()) return;
      const message = suffix ? t("Belegung gespeichert. Kein Radio geändert.","Shortcut saved. No radio changed.") : "";
      if (choice) {
        if (next.device_id !== id || next.verified !== true || next.action !== choice.action) throw Error();
        if (choice.action === "station" && next.station_id !== choice.id) throw Error();
        if (choice.action === "night" && (!Number.isInteger(next.volume) || next.volume < 0 || next.volume > 10)) throw Error();
        receipt = choice.action === "station" ? t("Radio meldet Wiedergabe.","Radio reports playback.")
          : t("Lautstärke bestätigt: ","Verified volume: ") + next.volume + "%";
        next = await api.postJson(path,{device_id:id},{signal});
      }
      if (!active()) return;
      if (next.device_id !== id || !/^[a-f0-9]{64}$/.test(next.revision)) throw Error();
      view = next;
      draw();
      panel.disabled = false;
      status.textContent = receipt || message;
    } catch {
      if (!active()) return;
      // The command already consumed its revision. A failed catalogue reload
      // cannot revoke the verified readback or authorize another dispatch.
      if (receipt) status.textContent = receipt + " " + t("Tastenbelegung bitte neu laden.","Reload shortcuts.");
      else status.textContent = choice
        ? t("Nicht bestätigt. Radiozustand prüfen und neu laden. Keine automatische Wiederholung.",
          "Not confirmed. Check the radio and reload. No automatic retry.")
        : t("Belegung nicht bestätigt. Bitte neu laden.","Shortcut not confirmed. Please reload.");
    } finally { reload.disabled = busy = false; }
  }
  await run();
}

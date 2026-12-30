import {mountEqPreview} from "./eq-preview.mjs";

function current({root, signal}) {
  return root.isConnected && !signal.aborted &&
    document.body.classList.contains("lab-mode") && root.closest("#view-lab")?.classList.contains("is-active");
}

const live = ctx => current(ctx) && !document.hidden;

function controls(radio, {t}) {
  return `<section class="tools-card" data-tone></section>
  <section class="tools-card">
    <h4>${t("Bass am Radio", "Bass on the radio")}</h4>
    <p data-target></p>
    <p>${t("Getrennt von der Hörprobe. Lies zuerst den Bassbereich und den Istwert. Nur der Bass ist am Radio einstellbar.",
      "Separate from the preview. Read the range and current value first. Only bass can be adjusted here.")}</p>
    <button class="command" type="button" data-read-bass ${radio ? "" : "disabled"}>${t("Bass am Radio lesen", "Read radio bass")}</button>
    <label hidden data-bass-label>${t("Neuer Basswert", "New bass value")}<select data-bass-select></select></label>
    <button class="command" type="button" data-set-bass disabled>${t("Bass ändern und prüfen", "Change and verify bass")}</button>
    <p role="status" data-bass-result></p>
  </section>`;
}

function connectBass(ctx, radio) {
  const {root, t, id, signal, api} = ctx;
  const target = root.querySelector("[data-target]");
  target.textContent = radio ? radio.name : t("Kein Radio ausgewählt.", "No radio selected.");
  if (!radio) return;
  const base = "/api/devices/" + encodeURIComponent(id);
  const read = root.querySelector("[data-read-bass]"), select = root.querySelector("[data-bass-select]");
  const write = root.querySelector("[data-set-bass]"), result = root.querySelector("[data-bass-result]");
  let observed = null, readRevision = 0;
  function invalidate() {
    readRevision++;
    observed = null;
    select.replaceChildren();
    select.parentElement.hidden = write.disabled = true;
  }
  read.onclick = async event => {
    if (!event.isTrusted || !live(ctx) || read.disabled) return;
    invalidate();
    // A hide/show round trip can finish before the read does. This revision
    // invalidates only the sample, never the receipt for an authorised write.
    const revision = readRevision;
    read.disabled = true;
    result.textContent = t("Bass wird gelesen …", "Reading bass…");
    try {
      const sample = await api.postJson(base + "/bass-capabilities", {dry_run:false, include_actual:true}, {signal});
      if (!live(ctx) || revision !== readRevision) return;
      const caps = sample.capabilities, level = sample.actual;
      if (sample.device_id !== id || sample.dry_run !== false || sample.path !== "/bassCapabilities" ||
          caps.deviceID.toUpperCase() !== id.toUpperCase() || caps.bassAvailable !== true ||
          ![level, caps.bassMin, caps.bassMax].every(Number.isInteger)) throw Error();
      const min = Math.max(-9, caps.bassMin), max = Math.min(0, caps.bassMax);
      if (level < min || level > max) throw Error();
      for (let n = min; n <= max; n++) select.add(new Option(String(n), String(n)));
      select.value = String(level);
      select.parentElement.hidden = false;
      observed = level;
      result.textContent = t("Gelesen: ", "Read: ") + level + " · " + min + " … " + max;
    } catch {
      if (live(ctx) && revision === readRevision) result.textContent = t("Bass oder Bereich nicht bestätigt. Keine Änderung möglich.",
        "Bass or limits unconfirmed. Changes are disabled.");
    } finally { read.disabled = false; }
  };
  select.onchange = () => {
    write.disabled = observed == null || !select.value || Number(select.value) === observed;
  };
  write.onclick = async event => {
    if (!event.isTrusted || !live(ctx) || read.disabled || write.disabled || observed == null) return;
    const level = Number(select.value), previous = observed;
    if (!select.value || !Number.isInteger(level) || level < -9 || level > 0 || level === previous) return;
    const prompt = t("Bass am Radio ändern?", "Change bass on this radio?");
    if (!confirm(prompt + "\n" + radio.name + " · " + id + "\n" + previous + " → " + level) || !live(ctx)) return;
    invalidate();
    read.disabled = true;
    result.textContent = t("Änderung und Rücklesen laufen …", "Updating and verifying…");
    try {
      // Do not cancel or reissue an in-flight write when the user changes rooms.
      // Its existing server-side transaction still needs to record the readback.
      const receipt = await api.postJson(base + "/settings/bass", {
        dry_run:false, value:level, expected_previous:{bass:previous}
      });
      if (!current(ctx)) return;
      const change = receipt?.changed?.[0];
      if (receipt?.device_id !== id || receipt.status !== "VERIFIED" || receipt.ok !== true ||
          receipt.dry_run !== false || receipt.verified !== level || receipt.applied !== 1 ||
          receipt.changed?.length !== 1 || change?.setting !== "bass" || change.path !== "/bass" ||
          change.before !== previous || change.after !== level || change.verified !== true) throw Error();
      result.textContent = t("Bass am Radio bestätigt: ", "Bass verified on the radio: ") + level;
    } catch {
      if (current(ctx)) result.textContent = t("Änderung nicht bestätigt. Bitte Bass erneut lesen. Keine automatische Wiederholung.",
        "Change not confirmed. Read the radio bass again. No automatic retry.");
    } finally { read.disabled = false; }
  };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && (read.disabled || observed != null)) {
      invalidate();
      result.textContent = t("Bitte erneut lesen.", "Please read again.");
    }
  }, {signal});
}

// Keep the one-shot MP3 grant in the established announcement panel. A
// successful text preview is not permission to load a clip or interrupt a room.
function announcementLink(ctx, result, draft, signal) {
  const {t} = ctx;
  const outer = document.getElementById("smart-messages");
  function show() {
    if (!live(ctx) || signal.aborted) return;
    const clip = outer?.querySelector("#smart-announce-actual");
    if (!clip?.reviewEvent?.(draft, signal)) {
      result.textContent = t("MP3-Prüfung nicht verfügbar oder noch beschäftigt.", "MP3 review unavailable or still busy.");
      return;
    }
    clip.open = true;
    clip.querySelector("summary")?.focus();
    clip.scrollIntoView({block:"start"});
  }
  if (!outer || outer.open) show();
  else {
    outer.addEventListener("toggle", show, {once:true, signal});
    outer.open = true;
  }
}

function events(ctx, radio, stopPreview) {
  const {t, api, id, signal} = ctx;
  const card = document.createElement("section");
  card.className = "tools-card";
  card.innerHTML = `<h4>${t("Durchsage vorbereiten", "Prepare an announcement")}</h4>
    <p>${t("Wähle eine Vorlage. Nur die Prüfung sendet den Text an deinen Server, ohne Speicherung, Sprachausgabe oder automatischen Auslöser.",
      "Choose a template. Only checking sends the text to your server, without storage, speech or automatic triggers.")}</p>
    <label>${t("Ereignis", "Event")}<select data-event></select></label>
    <label>${t("Entwurf", "Draft")}<input type="text" data-message maxlength="300" autocomplete="off" spellcheck="false"></label>
    <label>${t("Geplanter Pegel (1–5)", "Planned level (1–5)")}<input type="number" min="1" max="5" value="1" data-level required></label>
    <button class="command" type="button" data-check>${t("Entwurf prüfen", "Check draft")}</button>
    <p role="status" data-result></p>
    <p>${t("Nach der Prüfung kannst du Ereignis, Geräte-ID und Pegel ohne Text zur MP3-Prüfung übernehmen. Wähle dort das Radio erneut und eine eigene MP3. Auch Warnungen starten nie automatisch.",
      "After checking, pass the event, device ID and level to MP3 review without the text. Select the radio again and choose your own MP3. Even warnings never start automatically.")}</p>
    <button type="button" class="command" data-clip disabled>${t("Zur MP3-Prüfung übernehmen", "Review event with MP3")}</button>`;
  const event = card.querySelector("[data-event]"), message = card.querySelector("[data-message]");
  const level = card.querySelector("[data-level]"), check = card.querySelector("[data-check]");
  const result = card.querySelector("[data-result]"), clip = card.querySelector("[data-clip]");
  const templates = [
    [t("Türklingel","Doorbell"), t("Es klingelt an der Tür.", "Someone is at the door.")],
    [t("Timer","Timer"), t("Die Zeit ist abgelaufen.", "Time is up.")],
    [t("Erinnerung","Reminder"), t("Zeit für eine Pause.", "Time for a break.")],
    [t("Systemmeldung","System message"), t("Die Wartung ist abgeschlossen.", "Maintenance is complete.")],
    [t("Wichtige Warnung","Important warning"), t("Bitte prüfe die Warnung in BASSWIESN.", "Please check the warning in BASSWIESN.")],
    [t("Eigener Text","Custom message"), ""],
  ];
  for (const [label, text] of templates) event.add(new Option(label, text));
  let review;
  function reset() {
    review?.controller.abort();
    review = null;
    clip.disabled = true;
    result.textContent = "";
    check.disabled = !radio || !message.value.trim() || !level.validity.valid;
  }
  signal.addEventListener("abort", () => { message.value = ""; reset(); }, {once:true});
  event.onchange = () => { message.value = event.value; reset(); };
  message.oninput = level.oninput = reset;
  event.onchange();
  check.onclick = async e => {
    if (!e.isTrusted || check.disabled || !live(ctx)) return;
    reset();
    const volume = level.valueAsNumber;
    const category = templates[event.selectedIndex][0];
    event.disabled = level.disabled = message.disabled = check.disabled = true;
    try {
      const sample = await api.postJson("/api/announcements/preview", {
        device_id:id, text:message.value.trim(), language:t("de", "en"), volume, max_volume:volume
      }, {signal});
      if (!live(ctx)) return;
      if (sample?.status !== "preview" || sample.planning_only !== true || sample.radio_contacted !== false ||
          sample.text_stored !== false || sample.playback_started !== false || sample.volume !== volume ||
          sample.max_volume !== volume) throw Error();
      review = {draft:{category, id, volume}, controller:new AbortController()};
      clip.disabled = false;
      result.textContent = [category, radio.name, id, t("Entwurf geprüft. Keine Wiedergabe.", "Draft checked. No playback.")].join(" · ");
    } catch {
      if (live(ctx)) result.textContent = t("Entwurf nicht bestätigt. Ziel und Pegel prüfen.",
        "Draft unconfirmed. Check target and level.");
    } finally { event.disabled = level.disabled = message.disabled = check.disabled = false; }
  };
  clip.onclick = click => {
    if (!click.isTrusted || !live(ctx) || !review) return;
    stopPreview();
    announcementLink(ctx, result, review.draft, review.controller.signal);
  };
  return card;
}

export async function render(ctx) {
  const {root, id, rooms, t, signal} = ctx;
  if (signal.aborted) return;
  const radio = id && rooms.find(row => row.device_id === id);
  const grid = document.createElement("div");
  grid.className = "tools-grid";
  grid.innerHTML = controls(radio, ctx);
  root.replaceChildren(grid);
  const stop = mountEqPreview({root:grid.querySelector("[data-tone]"), t, signal, visible:() => live(ctx)});
  connectBass(ctx, radio);
  grid.append(events(ctx, radio, stop));
}

/* Local previews and draft planning are independent from the opt-in radio pilot. */
window.mountSmartAnnouncement = (panel, api, t) => {
  "use strict";
  const el = (tag, text = "") => {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  };
  const label = (title, input) => {
    const node = el("label", title);
    node.append(input);
    return node;
  };
  const button = (id, title) => Object.assign(el("button", title), {
    type: "button", className: "command", id: "smart-announce-" + id,
  });
  const status = () => {
    const result = el("p");
    result.setAttribute("role", "status");
    return result;
  };
  let disposed = false;
  const active = () => !disposed && panel.isConnected && document.body.classList.contains("lab-mode");
  panel.dataset.authoredCopy = "true";
  const ping = button("ping", t("Hinweiston anhören", "Preview notification"));
  const bell = button("bell", t("Türklingel anhören", "Preview doorbell"));
  const sound = status(), row = el("div");
  row.className = "button-row";
  row.append(ping, bell);
  panel.replaceChildren(el("h4", t("Durchsagen und Signaltöne", "Announcements and alerts")),
    el("p", t("Kurzer Testton nur im Browser. Bitte zuerst die Lautstärke dieses Geräts prüfen. Kein Radiozugriff.",
      "Short tone in this browser only. Check this device’s volume first. No radio access.")), row, sound);

  let audio = null, timer;
  function stop() {
    clearTimeout(timer);
    const current = audio;
    audio = null;
    if (current) current.close().catch(() => {});
    ping.disabled = bell.disabled = false;
  }
  const failed = t("Ton nicht verfügbar. Browser-Audio prüfen.", "Sound unavailable. Check browser audio.");
  async function listen(event) {
    if (!active() || document.hidden || !event.isTrusted || audio) return;
    const doorbell = event.currentTarget === bell;
    let ctx;
    try {
      ctx = new AudioContext();
      audio = ctx;
      ping.disabled = bell.disabled = true;
      sound.textContent = t("Lokaler Testton …", "Local preview …");
      timer = setTimeout(() => { stop(); sound.textContent = failed; }, 1800);
      if (ctx.state === "suspended") await ctx.resume();
      if (ctx !== audio) return;
      if (ctx.state !== "running" || !active() || document.hidden) throw new Error();
      // Short, non-overlapping sine pulses. No media source, master-volume or mute changes.
      const start = ctx.currentTime;
      const frequencies = doorbell ? [740, 555] : [660];
      frequencies.forEach((hz, index) => {
        const oscillator = ctx.createOscillator(), envelope = ctx.createGain();
        const at = start + index * 0.26;
        oscillator.frequency.value = hz;
        envelope.gain.setValueAtTime(0, at);
        envelope.gain.linearRampToValueAtTime(0.018, at + 0.012);
        envelope.gain.exponentialRampToValueAtTime(0.00001, at + 0.23);
        oscillator.connect(envelope);
        envelope.connect(ctx.destination);
        if (index === frequencies.length - 1) oscillator.onended = () => {
          if (ctx !== audio) return;
          stop();
          sound.textContent = t("Browser-Vorschau beendet.", "Browser preview finished.");
        };
        oscillator.start(at);
        oscillator.stop(at + 0.24);
      });
    } catch {
      if (ctx && ctx !== audio) return;
      stop();
      sound.textContent = failed;
    }
  }
  ping.addEventListener("click", listen);
  bell.addEventListener("click", listen);
  const hide = () => {
    if (document.hidden && audio) { stop(); sound.textContent = ""; }
  };
  document.addEventListener("visibilitychange", hide);

  const level = (id, value) => Object.assign(el("input"), {
    type: "number", min: 0, max: 30, value, id: "smart-announce-" + id,
  });
  const before = level("before", 12), during = level("during", 3), observed = level("observed", "");
  const outcome = el("select");
  outcome.id = "smart-announce-outcome";
  outcome.add(new Option(t("Rückmeldung fehlt", "No readback"), "missing"));
  outcome.add(new Option(t("Rückmeldung erhalten", "Readback available"), "confirmed"));
  outcome.add(new Option(t("Manueller Eingriff", "User intervention"), "manual"));
  outcome.add(new Option(t("Unterbrechung fehlgeschlagen", "Interruption failed"), "failed"));
  const simulate = button("simulate", t("Unterbrechung simulieren", "Simulate interruption"));
  const restore = button("restore", t("Rückkehr simulieren", "Simulate restore"));
  const result = status();
  panel.append(el("h4", t("Stille Lautstärkesimulation", "Silent volume simulation")),
    el("p", t("Fiktive Werte von 0 bis 30. Sie beeinflussen weder den Testton noch das Radio.",
      "Example levels from 0 to 30. They affect neither the test tone nor the radio.")),
    label(t("Vorher", "Before"), before), label(t("Während der Durchsage", "During announcement"), during),
    label(t("Ablauf", "Scenario"), outcome), label(t("Rückmeldung danach", "Readback afterwards"), observed),
    simulate, result, restore);
  const number = input => input.valueAsNumber;
  const valid = input => Number.isInteger(number(input)) && number(input) >= 0 && number(input) <= 30;
  const bounded = () => valid(before) && valid(during) && number(during) <= number(before);
  const canRestore = () => bounded() && outcome.value === "confirmed" && valid(observed)
    && number(observed) === number(during) && number(before) !== number(during);
  const invalid = t("Ganze Werte 0–30 verwenden. Die Durchsage darf nicht lauter werden.",
    "Use whole numbers from 0 to 30. The announcement must not raise the level.");
  let snapshot;
  function reset() {
    snapshot = null;
    result.textContent = "";
    restore.hidden = true;
    observed.disabled = !["manual", "confirmed"].includes(outcome.value);
  }
  for (const input of [before, during, observed, outcome]) input.addEventListener("input", reset);
  for (const input of [before, during, outcome]) input.addEventListener("input", () => { observed.value = ""; });
  reset();
  simulate.addEventListener("click", () => {
    if (!active()) return;
    reset();
    if (!bounded()) { result.textContent = invalid; return; }
    const readback = !observed.disabled && valid(observed) ? number(observed) : "?";
    const sequence = [number(before), number(during), readback].join(" → ") + " · ";
    if (canRestore()) {
      snapshot = {before: number(before), during: number(during)};
      restore.hidden = false;
      result.textContent = sequence + t("Rückkehr möglich.", "Restore possible.");
    } else {
      result.textContent = sequence + t("Keine Rückkehr. Zustand unverändert lassen.", "No restore. Leave state untouched.");
    }
  });
  restore.addEventListener("click", () => {
    if (!active() || !snapshot || !canRestore() || snapshot.before !== number(before)
        || snapshot.during !== number(during)) { reset(); return; }
    result.textContent += t(" Simulierter Endwert: ", " Simulated final level: ") + snapshot.before;
    snapshot = null;
    restore.hidden = true;
  });

  const draft = el("details"), plan = status(), target = el("select"), message = el("input");
  target.id = "smart-announce-target";
  Object.assign(message, {id: "smart-announce-message", maxLength: 300, autocomplete: "off", spellcheck: false});
  const load = button("load", t("Gespeicherte Ziele laden", "Load saved targets"));
  const check = button("check", t("Entwurf prüfen", "Check draft"));
  draft.append(el("summary", t("Optional: Durchsage für ein gespeichertes Radio prüfen", "Optional: check an announcement for a saved radio")),
    el("p", t("Die Prüfung sendet Text und simulierten Durchsagepegel nur an BASSWIESN. Keine Sprachausgabe, kein Auftrag.",
      "The check sends text and simulated announcement level only to BASSWIESN. No speech output or job.")),
    load, label(t("Zielradio", "Target radio"), target), label(t("Ansagetext (max. 300 Zeichen)", "Message (up to 300 characters)"), message),
    check, plan);
  panel.append(draft);
  let revision = 0;
  function invalidate() {
    revision++;
    plan.textContent = "";
    check.disabled = !target.value || !message.value.trim() || !bounded();
  }
  for (const input of [before, during, target, message]) input.addEventListener("input", invalidate);
  invalidate();
  load.addEventListener("click", async () => {
    if (!active() || load.disabled) return;
    load.disabled = true;
    target.replaceChildren(new Option(t("Bitte auswählen", "Select a radio"), ""));
    invalidate();
    try {
      const {devices, radio_contacted} = await api.getJson("/api/lab/workbench/devices");
      if (!active()) return;
      if (radio_contacted !== false || !Array.isArray(devices)) throw new Error();
      for (const radio of devices) {
        if (typeof radio?.id === "string" && radio.id && typeof radio.name === "string" && radio.name.trim()) {
          target.add(new Option(radio.name, radio.id));
        }
      }
      if (target.length < 2) plan.textContent = t("Kein Ziel verfügbar.", "No target available.");
    } catch {
      if (active()) plan.textContent = t("Ziele nicht verfügbar.", "Targets unavailable.");
    } finally {
      load.disabled = false;
    }
  });
  check.addEventListener("click", async () => {
    if (!active() || check.disabled || !bounded() || !target.value || !message.value.trim()) return;
    const request = ++revision, volume = number(during);
    check.disabled = true;
    plan.textContent = t("Prüfe Entwurf …", "Checking draft …");
    try {
      const reply = await api.postJson("/api/announcements/preview", {
        device_id: target.value, text: message.value, language: t("de", "en"), volume, max_volume: volume,
      });
      if (!active() || revision !== request) return;
      if (reply?.status !== "preview" || reply.planning_only !== true || reply.text_stored !== false
          || reply.radio_contacted !== false || reply.playback_started !== false || reply.volume !== volume
          || reply.max_volume !== volume) throw new Error();
      plan.textContent = t("Entwurf geprüft. Keine Wiedergabe. Pegel: ", "Draft checked. No playback. Level: ") + volume;
    } catch {
      if (active() && revision === request) {
        plan.textContent = t("Entwurf nicht bestätigt. Ziel, Text und Pegel prüfen.", "Draft unconfirmed. Check target, text and level.");
      }
    } finally {
      if (active() && revision === request) check.disabled = false;
    }
  });
  // A separate human action, never an execution mode of a draft or job.
  const clip = el("details"), position = el("select"), upload = el("input"), notice = status();
  position.id = "smart-announce-room";
  clip.id = "smart-announce-actual";
  Object.assign(upload, {type:"file", id:"smart-announce-audio", accept:".mp3,audio/mpeg"});
  upload.style.maxWidth = "100%";
  const rooms = button("rooms", t("Gespeicherte Radios laden","Load saved rooms"));
  const preview = button("preflight", t("MP3 und Radio prüfen","Check MP3 and radio"));
  const send = button("send", t("Einmal abspielen und zurück zum Sender","Play once and return to station"));
  const eventInfo = el("p");
  eventInfo.hidden = true;
  clip.append(el("summary", t("Durchsage am Radio · MP3 · LAB","Play an MP3 announcement on a radio · LAB")),
    el("p", t("Nur für ein einzelnes Radio mit laufendem BASSWIESN-Sender, nicht stumm, Pegel 1–5. Der Sender wird unterbrochen und danach erneut gestartet. Kein Aufwecken, keine Lautstärkeänderung.",
      "Only one unmuted radio playing a BASSWIESN station at level 1–5. The station is interrupted and started again afterwards. No wake or volume command.")),
    el("p", t("Eigene MP3 ohne Tags, Stereo, 48 kHz, konstant 128 kbit/s, höchstens 10 Sekunden. Die Prüfung überträgt den Clip zum lokalen Server (45 s im Arbeitsspeicher) und liest das Radio. Die Wiedergabe beginnt erst nach Bestätigung.",
      "Use your own untagged stereo MP3, 48 kHz, constant 128 kbps, up to 10 seconds. Checking sends the clip to the local server (45 s in memory) and reads the radio. Playback requires a separate confirmation.")),
    eventInfo, rooms, label(t("Radio für die Durchsage","Announcement radio"), position),
    label(t("Eigene MP3","Your MP3"), upload), preview, send, notice);
  panel.append(clip);
  const review = t("Rückkehr nicht bestätigt. Bitte Radio und Sender prüfen. Keine Wiederholung.",
    "Return unconfirmed. Check the radio and station. No retry.");
  let grant = null, expiry, generation = 0, operation = null, eventDraft = null;
  const targetMatches = id => id && (!eventDraft || id === eventDraft.id);
  function refresh() {
    const pending = operation !== null;
    rooms.disabled = position.disabled = upload.disabled = pending;
    const size = upload.files[0]?.size;
    preview.disabled = pending || !targetMatches(position.value) || !size || size > 160000;
    send.disabled = !grant || pending;
  }
  function forget() {
    clearTimeout(expiry);
    grant = null;
    generation++;
    notice.textContent = "";
    refresh();
  }
  // An event can only narrow a new manual check. It never brings a file,
  // selected room, server revision or playback consent from another panel.
  function clearDraft() {
    if (!eventDraft) return;
    eventDraft.signal.removeEventListener("abort", clearDraft);
    // Drop stale checks, but retain the receipt for a play already confirmed.
    if (eventDraft.signal.aborted && operation !== "send") clip.open = false;
    eventDraft = null;
    eventInfo.hidden = true;
    eventInfo.textContent = "";
    position.replaceChildren();
    upload.value = "";
    if (operation !== "send") forget();
  }
  clip.reviewEvent = ({category, id, volume}, signal) => {
    if (operation || !active() || document.hidden || signal.aborted) return false;
    clearDraft();
    eventDraft = {category, id, volume, signal};
    signal.addEventListener("abort", clearDraft, {once:true});
    position.replaceChildren();
    upload.value = "";
    forget();
    eventInfo.textContent = [category, id, t("Geplanter Pegel: ", "Planned level: ") + volume].join(" · ") +
      t(". Lade die Radios und wähle dieses Gerät erneut. Der Pegel muss übereinstimmen.",
        ". Load saved rooms and select this radio again. The level must match.");
    eventInfo.hidden = false;
    return true;
  };
  for (const input of [position, upload]) input.addEventListener("change", forget);
  const hideClip = () => {
    if (!clip.open || document.hidden) {
      if (!clip.open) clearDraft();
      if (!operation) upload.value = "";
      forget();
    }
  };
  document.addEventListener("visibilitychange", hideClip);
  clip.addEventListener("toggle", hideClip);
  const current = run => active() && !document.hidden && clip.open && run === generation;
  async function perform(kind) {
    if (!active() || !clip.open || document.hidden || operation) return;
    const id = position.value, file = upload.files[0], row = grant;
    if (kind === "send") {
      if (!row || !targetMatches(id) || row.id !== id || row.file !== file || performance.now() >= row.until) { forget(); return; }
      const prompt = t("Laufenden Sender kurz unterbrechen? Danach wird der Sender neu gestartet.",
        "Interrupt the current station? The station will be started again afterwards.");
      const event = eventDraft ? eventDraft.category + "\n" : "";
      if (!window.confirm(event + row.name + " · " + row.volume + "\n" + prompt)) return;
    }
    operation = kind;
    forget();
    const run = generation;
    try {
      if (kind === "rooms") {
        position.replaceChildren(new Option(t("Bitte auswählen","Choose a radio"), ""));
        const list = await api.getJson("/api/lab/workbench/devices");
        if (!current(run)) return;
        if (list.radio_contacted !== false || !Array.isArray(list.devices)) throw Error();
        const choices = eventDraft ? list.devices.filter(room => room?.id === eventDraft.id) : list.devices;
        if (eventDraft && choices.length !== 1) {
          notice.textContent = t("Zielradio fehlt oder ist nicht eindeutig.", "Target radio missing or ambiguous.");
          return;
        }
        for (const room of choices) {
          if (typeof room?.id === "string" && room.id && typeof room.name === "string" && room.name.trim())
            position.add(new Option(eventDraft ? room.name + " · " + room.id : room.name, room.id));
        }
        if (position.length === 1) notice.textContent = t("Kein Ziel verfügbar.","No targets available.");
      } else if (kind === "check") {
        if (!file?.size || file.size > 160000 || !targetMatches(id)) throw Error();
        notice.textContent = t("Prüfe Gerät und MP3 …","Checking radio and MP3 …");
        const bytes = new Uint8Array(await file.arrayBuffer());
        if (!current(run)) return;
        let raw = "";
        for (let i = 0; i < bytes.length; i += 8192) raw += String.fromCharCode(...bytes.subarray(i, i + 8192));
        const result = await api.postJson("/api/lab/announcements/check",
          {device_id:id, confirm:true, clip:btoa(raw)});
        if (!current(run) || position.value !== id || upload.files[0] !== file) return;
        if (result?.status !== "CHECKED" || result.playback_started !== false ||
            !/^[a-f0-9]{48}$/.test(result.revision) || result.expires_in !== 45 ||
            !Number.isInteger(result.volume) || result.volume < 1 || result.volume > 5 ||
            !(result.seconds > 0 && result.seconds <= 10)) throw Error();
        if (eventDraft && result.volume !== eventDraft.volume) {
          notice.textContent = t("Pegel weicht vom Entwurf ab. Keine Wiedergabe. Radio: ",
            "Level differs from the draft. No playback. Radio: ") + result.volume;
          return;
        }
        grant = {id, file, name:position.selectedOptions[0].textContent, token:result.revision,
          volume:result.volume, until:performance.now() + 45000};
        notice.textContent = grant.name + " · " + result.seconds + t(" s · Pegel "," s · Level ") + grant.volume +
          t(". Geprüft. Noch keine Wiedergabe.", ". Checked. Not started yet.");
        expiry = setTimeout(() => {
          forget();
          notice.textContent = t("Prüfung abgelaufen. Bitte erneut prüfen.", "Check expired. Please check again.");
        }, 45000);
      } else {
        notice.textContent = t("Durchsage und Rückkehr laufen. Bitte nicht umschalten.",
          "Announcement and return in progress. Do not change the source.");
        const result = await api.postJson("/api/lab/announcements/play",
          {device_id:id, revision:row.token, confirmation:"PLAY_ONCE_AND_RETURN"});
        if (!current(run)) return;
        if (result?.status !== "RETURN_VERIFIED" || result.returned !== true ||
            result.clip_dispatched !== true || result.volume !== row.volume) throw Error();
        notice.textContent = t("Clip übertragen. Sender und Pegel bestätigt. Ton bitte am Radio prüfen.",
          "Clip delivered. Station and level verified. Check audible sound at the radio.");
      }
    } catch (error) {
      if (!current(run)) return;
      if (kind === "send") {
        notice.textContent = error?.payload?.status === "CLIP_UNCONFIRMED" && error.payload.returned === true
          ? t("Sender wieder aktiv. Clipübertragung nicht bestätigt.", "Station resumed. Clip transfer unconfirmed.") : review;
      } else {
        const code = error?.payload?.detail?.code;
        notice.textContent = code === "PILOT_DISABLED"
          ? t("Serverfreigabe fehlt: BASSWIESN_EXPERIMENTAL_ANNOUNCEMENTS=true.",
              "Requires BASSWIESN_EXPERIMENTAL_ANNOUNCEMENTS=true on the server.")
          : code === "INVALID_MP3" ? t("MP3-Format und Länge prüfen.", "Check MP3 format and duration.")
          : t("Prüfung nicht möglich. LAB, Radio, Einzelsender und Pegel prüfen.",
              "Check failed. Verify LAB, radio, standalone station and level.");
      }
    } finally {
      operation = null;
      refresh();
    }
  }
  for (const [control, kind] of [[rooms,"rooms"],[preview,"check"],[send,"send"]])
    control.onclick = event => { if (event.isTrusted && !control.disabled) void perform(kind); };
  refresh();

  return () => {
    disposed = true;
    clearDraft();
    delete clip.reviewEvent;
    document.removeEventListener("visibilitychange", hideClip);
    forget();
    upload.value = "";
    position.replaceChildren();
    stop();
    document.removeEventListener("visibilitychange", hide);
    message.value = "";
    target.replaceChildren();
    invalidate();
    reset();
  };
};

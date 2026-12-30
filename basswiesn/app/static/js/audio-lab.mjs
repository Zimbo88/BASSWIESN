import {decodeStereo, encodeSide, marker, MAX_BYTES, measureMarker, preview, split} from "./stereo-engine.mjs";
import {radioTrial} from "./stereo-trial.mjs";

const panel = document.getElementById("audio-lab");
const view = panel?.closest("#view-lab");
const api = window.BasswiesnApi;
const language = () => /^de\b/i.test(document.documentElement.lang) ? "de" : "en";
const t = (de, en) => language() === "de" ? de : en;
const visible = () => document.body.classList.contains("lab-mode") && !document.hidden &&
  view.classList.contains("is-active") && panel.getClientRects().length > 0;
function el(tag, text = "", cls = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = cls;
  return node;
}
function button(name, text, action) {
  const node = el("button", text, "command");
  node.id = "audio-" + name;
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}
function field(name, label, input) {
  const wrap = el("label", label);
  input.id = "audio-" + name;
  wrap.append(input);
  return wrap;
}
function section(title, text) {
  const details = el("details");
  details.append(el("summary", title), el("p", text, "muted-copy"));
  panel.append(details);
  return details;
}
function status() {
  const output = el("p");
  output.setAttribute("role", "status");
  return output;
}

const player = () => ({
  PLAYING: t("Wiedergabe", "Playing"), STANDBY: "Standby", STOPPED: t("Gestoppt", "Stopped"),
  PAUSED: t("Pausiert", "Paused"), BUFFERING: t("Puffert", "Buffering"), UNKNOWN: "—",
});

function reason(code) {
  return ({
    NATIVE_UNCONFIRMED: t("Kein belegtes natives Paarprofil.", "Native pair profile unconfirmed."),
    NOT_ADVERTISED: t("Mindestens ein Radio meldet keine Stereo-Kopplung.", "At least one radio reports no stereo support."),
    ST10_CANDIDATES: t("Zwei passende SoundTouch 10. Noch keine Paarung bestätigt.", "Two eligible SoundTouch 10s. No confirmed pair yet."),
    ACTIVE_ZONE: t("Aktive Multiroom-Gruppe. Das belegt keine Kanaltrennung.", "Active multiroom group. Separate channels aren't proven."),
    ROLE_CONFLICT: t("Die beiden Rückmeldungen passen nicht zusammen.", "The two reports disagree."),
    ZONE_ROLES: t("Kanalrollen in der Zone, aber kein bestätigtes Stereopaar.", "Zone roles only, not a confirmed stereo pair."),
    GROUP_MATCH: t("Beide Radios melden dasselbe Paar mit der gewählten Zuordnung.", "Both radios report the same pair with the selected roles."),
    GROUP_SWAPPED: t("Beide Radios melden das Paar mit vertauschten Seiten.", "Both radios report the pair with reversed channels."),
    NOTICE_CANDIDATE: t("Profil und Durchsageweg erkannt. Das ist keine Sendefreigabe.", "Profile and notification route found. Sending is not enabled."),
    NOTICE_MUTED: t("Stumm oder Lautstärke null.", "Muted or volume zero."),
    NOTICE_GROUP: t("Gruppenbetrieb – keine Einzelprüfung.", "Grouped – no standalone check."),
    NOTICE_UNCONFIRMED: t("Durchsage oder Ausgangszustand nicht bestätigt.", "Notification or initial state unconfirmed."),
  })[code] || t("Unbestätigt", "Unconfirmed");
}

function compare(a, b) {
  if (!a.standalone || !b.standalone || !a.selection || !b.selection || a.model !== b.model ||
      [a,b].some(r => !Number.isInteger(r.volume) || typeof r.muted !== "boolean" ||
        !["PLAYING","PAUSED","STANDBY","STOPPED"].includes(r.player)))
    return t("Kein stabiler Vergleich möglich.", "No stable comparison available.");
  const changes = [];
  if (a.volume !== b.volume) changes.push(t("Lautstärke", "Volume") + " " + a.volume + " → " + b.volume);
  if (a.muted !== b.muted) changes.push(t("Stummschaltung", "Mute"));
  if (a.player !== b.player) changes.push(player()[a.player] + " → " + player()[b.player]);
  if (a.selection !== b.selection) changes.push(t("Quelle/Auswahl oder Serverneustart", "Source/selection or server restart"));
  return changes.length ? t("Abweichung: ", "Difference: ") + changes.join(", ")
    : t("Pegel, Stummschaltung, Quelle und Wiedergabestatus stimmen überein.",
        "Volume, mute, selection and player status match.");
}

function observations() {
  const box = section(t("Stereopaar oder Durchsage prüfen", "Check stereo pair or announcement"),
    t("Nur lesen. Für Stereo beide Seiten wählen. Für eine Durchsage nur das erste Radio wählen und vor und nach dem Ereignis messen. Keine Kopplung, Durchsage oder Lautstärkeänderung.",
      "Read only. Select both sides for stereo. For an announcement select only the first radio and measure before and after the event. No pairing, announcement or volume changes."));
  const left = el("select"), right = el("select"), msg = status(), output = el("div", "", "event-list");
  const load = button("load", t("Gespeicherte Radios laden", "Load saved radios"), () => request("load"));
  const check = button("check", "", () => request("read"));
  const after = button("compare", t("Danach vergleichen", "Compare afterwards"), () => request("compare"));
  const controls = el("div", "", "button-row");
  controls.append(load, check, after);
  const fields = el("div", "", "settings-form");
  fields.append(field("left", t("Radio / Links", "Radio / Left"), left), field("right", t("Rechts (nur Stereo)", "Right (stereo only)"), right));
  box.append(fields, controls, msg, output);
  let pending = null, baseline = null;
  const ids = () => [left.value, right.value].filter(Boolean);
  function update() {
    check.textContent = right.value ? t("Paar prüfen", "Check pair") : t("Vorher messen", "Measure before");
    check.disabled = !!pending || !left.value || left.value === right.value;
    load.disabled = !!pending;
    after.disabled = check.disabled || !baseline || !!right.value;
    after.hidden = !!right.value;
    for (const select of [left, right]) select.disabled = !select.options.length;
  }
  function clear(empty = true) {
    pending?.abort();
    pending = baseline = null;
    if (empty) {
      left.replaceChildren();
      right.replaceChildren();
    }
    msg.textContent = "";
    output.replaceChildren();
    update();
  }
  for (const select of [left, right]) select.onchange = () => clear(false);
  clear();
  function show(report, chosen, mode) {
    if (report.rooms.length !== chosen.length || report.device_write_available !== false) throw Error("REPORT");
    output.replaceChildren();
    report.rooms.forEach((room,i) => {
      const row = el("p"), label = [left,right][i].selectedOptions[0].textContent;
      row.append(el("strong", label + " · " + room.model));
      const flag = value => value === true ? t("ja", "yes") : value === false ? t("nein", "no") : "—";
      const channel = {LEFT:t("Links","Left"), RIGHT:t("Rechts","Right"), NORMAL:t("Normal","Normal")};
      const items = chosen.length === 2 ? [
        t("Stereo gemeldet: ", "Advertises stereo: ") + flag(room.stereo_capable),
        t("Zonenkanal: ", "Zone channel: ") + (channel[room.channel] || "—"),
        t("Paarkanal: ", "Pair channel: ") + (channel[room.pair_channel] || "—"),
      ] : [
        player()[room.player], t("Pegel ", "Volume ") + (room.volume ?? "—"),
        t("Stumm: ", "Mute: ") + flag(room.muted),
        t("Durchsageweg: ", "Announcement route: ") + flag(room.notification_route),
      ];
      row.append(el("br"), items.join(" · "));
      output.append(row);
    });
    msg.textContent = reason(report.status);
    if (chosen.length === 1) {
      const room = report.rooms[0];
      if (mode === "compare") {
        if (baseline?.id !== chosen[0]) throw Error("TARGET");
        msg.textContent += " " + compare(baseline.room,room);
      } else if (room.selection && room.standalone && room.player !== "BUFFERING") {
        baseline = {id: chosen[0], room};
      }
    }
  }

  async function request(mode) {
    if (!visible() || pending || !box.open) return;
    if (mode === "load") clear();
    const run = new AbortController(), chosen = ids();
    pending = run;
    if (mode !== "compare") baseline = null;
    update();
    msg.textContent = t("Lese …", "Reading …");
    output.replaceChildren();
    const current = () => visible() && pending === run && box.open && JSON.stringify(ids()) === JSON.stringify(chosen);
    try {
      if (mode === "load") {
        const saved = await api.getJson("/api/lab/workbench/devices", {signal: run.signal, cache: "no-store"});
        if (!current()) return;
        const rooms = saved.devices.filter(d => d.id);
        for (const select of [left,right]) {
          select.add(new Option(select === left ? t("Wählen", "Choose") : t("Kein Partner", "No partner"), ""));
          for (const d of rooms) select.add(new Option(d.name || d.model || d.id, d.id));
        }
        msg.textContent = rooms.length ? "" : t("Keine gespeicherten Radios.", "No saved radios.");
      } else {
        const report = await api.postJson("/api/lab/audio/observe", {confirm:true, device_ids:chosen}, {signal:run.signal});
        if (current()) show(report, chosen, mode);
      }
    } catch {
      if (pending === run) msg.textContent = t("Keine eindeutige Rückmeldung. Auswahl und Erreichbarkeit prüfen. Nichts geändert.",
        "No reliable response. Check selection and connectivity. Nothing changed.");
    } finally {
      if (pending === run) pending = null;
      update();
    }
  }
  box.ontoggle = () => { if (!box.open) clear(); };
  return clear;
}

function localChannels() {
  const box = section(t("Virtuelle Kanäle und Funkversuch", "Virtual channels and wireless trial"),
    t("Lokale Vorschau ohne Upload: Testimpuls zuerst links, dann rechts oder eigene Stereo-WAV (PCM 16 Bit, 44,1/48 kHz, max. 30 s). Die Vorschau ist leise, der Export enthält die eingestellten Pegel. Der Funkversuch ist separat.",
      "Local preview without upload: test pulse left then right or your own stereo WAV (16-bit PCM, 44.1/48 kHz, max 30 s). Quiet preview; exports use the selected levels. The wireless trial is separate."));
  let stop = null, pair = null, generation = 0;
  const urls = [], msg = status(), links = el("div", "", "button-row");
  const file = el("input"), swap = el("input");
  file.type = "file";
  file.accept = ".wav,audio/wav";
  swap.type = "checkbox";
  const config = el("div", "", "settings-form");
  config.append(field("file", t("Eigene Datei (optional)", "Your file (optional)"), file));
  function number(name, label, min, initial) {
    const input = el("input");
    Object.assign(input,{type:"number",min,max:100,step:1,value:initial,required:true});
    config.append(field(name,label,input));
    return input;
  }
  const left = number("gain-l", t("Links (%)", "Left (%)"), 0, 100);
  const right = number("gain-r", t("Rechts (%)", "Right (%)"), 0, 100);
  const delay = number("delay", t("Versatz in ms (− links später, + rechts später)", "Delay in ms (− left later, + right later)"), -100, 0);
  config.append(field("swap", t("Seiten tauschen", "Swap sides"), swap));

  const prepare = button("prepare", t("Kanäle erzeugen", "Generate channels"), build);
  const play = button("preview", t("Leise vorhören", "Quiet preview"), listen);
  const halt = button("stop", t("Stopp", "Stop"), () => stop?.());
  const drop = button("drop", t("Ausfall simulieren", "Simulate dropout"), () => stop?.("lost"));
  const actions = el("div", "", "button-row");
  actions.append(prepare, play, halt, drop);
  box.append(config, actions, msg, links);
  const capture = el("input"), result = status();
  capture.type = "file";
  capture.accept = ".wav,audio/wav";
  const measure = button("measure",t("Impuls messen","Measure pulse"), async () => {
    const source = capture.files[0], run = generation;
    if (!source || !visible() || !box.open) return;
    try {
      if (source.size > MAX_BYTES) throw Error("SIZE");
      const data = await source.arrayBuffer();
      if (run !== generation || source !== capture.files[0] || !visible() || !box.open) return;
      const {swapped, offset, relativeDb} = measureMarker(decodeStereo(data));
      result.textContent = swapped ? t("Seiten vertauscht. Erst die Zuordnung prüfen.", "Sides reversed. Check routing first.") :
        t("Rechts relativ zu links: ", "Right relative to left: ") + offset + " ms · " +
        relativeDb.toFixed(1) + " dB. " + t("Korrektur für den unverzögerten Test: ", "Trim for the unadjusted test: ") + (-offset) + " ms.";
    } catch {
      if (run === generation && source === capture.files[0]) result.textContent =
        t("Keine eindeutigen getrennten Testimpulse im Messbereich ±100 ms.", "No clear separate test pulses within ±100 ms.");
    }
  });
  measure.disabled = true;
  capture.onchange = () => { result.textContent = ""; measure.disabled = !capture.files[0]; };
  box.append(el("p",t("Optional: Testimpuls ohne Versatz mit getrennten Kanälen aufzeichnen. Nur diese Stereo-WAV lokal messen, keine Musik.",
    "Optional: record the zero-trim test pulse on separate channels. Measure this local stereo WAV only, not music.")),
    field("capture",t("Messdatei", "Measurement file"),capture), measure, result);
  const trial = radioTrial({api, el, t, button, field, box, visible, audio:()=>pair, busy:()=>!!stop, redraw:update});
  function update() {
    halt.disabled = drop.disabled = !stop;
    play.disabled = !!stop || !pair || trial.active();
    prepare.disabled = !!stop || trial.active();
    for (const input of config.querySelectorAll("input")) input.disabled = trial.active();
    trial.refresh();
  }
  function invalidate(clearFile = true) {
    generation++;
    stop?.();
    stop = pair = null;
    trial.reset(clearFile);
    if (clearFile) {
      file.value = capture.value = "";
      measure.disabled = true;
      result.textContent = "";
    }
    urls.splice(0).forEach(url => URL.revokeObjectURL(url));
    links.replaceChildren();
    msg.textContent = "";
    update();
  }
  function download(name, text, samples) {
    const link = el("a", text, "command");
    link.download = "basswiesn-" + name + ".wav";
    link.href = URL.createObjectURL(new Blob([encodeSide(samples,pair.rate)], {type:"audio/wav"}));
    urls.push(link.href);
    links.append(link);
  }
  async function build() {
    if (!visible() || !box.open || stop || ![left,right,delay].every(i => i.reportValidity())) return;
    invalidate(false);
    const run = generation, source = file.files[0];
    try {
      if (source && source.size > MAX_BYTES) throw Error("SIZE");
      const input = source ? decodeStereo(await source.arrayBuffer()) : marker();
      if (generation !== run || !visible() || !box.open) return;
      pair = split(input, {swap:swap.checked, gainL:left.valueAsNumber, gainR:right.valueAsNumber, delay:delay.valueAsNumber});
      download("L",t("Links speichern","Save left"),pair.left);
      download("R",t("Rechts speichern","Save right"),pair.right);
      msg.textContent = (source ? t("Eigene Datei","Your file") : t("Testimpuls","Test pulse")) +
        " · " + pair.rate + " Hz · " + (pair.left.length / pair.rate).toFixed(3) + " s";
      update();
    } catch {
      if (generation !== run) return;
      invalidate(false);
      msg.textContent = t("Datei nicht lesbar. Bitte Format und Länge prüfen.", "Cannot read file. Check format and length.");
    }
  }
  function listen() {
    if (!visible() || !box.open || !pair || stop) return;
    try {
      stop = preview(new AudioContext(), pair, reason => {
        stop = null;
        msg.textContent = reason === "lost" ? t("Ausfall: Beide Kanäle gestoppt.", "Dropout: both channels stopped.")
          : t("Vorschau beendet.", "Preview ended.");
        update();
      });
      msg.textContent = t("Lokale Vorschau läuft.", "Playing local preview.");
    } catch {
      msg.textContent = t("Stereovorschau nicht verfügbar.", "Stereo preview unavailable.");
    }
    update();
  }
  config.oninput = () => invalidate(false);
  box.ontoggle = () => { if (!box.open) invalidate(); };
  update();
  return invalidate;
}

if (view && api) {
  let clear = () => {};
  function mount() {
    clear();
    panel.lang = language();
    panel.replaceChildren(el("h3", t("Stereo und Durchsagen · LAB", "Stereo and announcements · LAB")));
    const erase = observations(), silence = localChannels();
    clear = () => { erase(); silence(); };
  }
  mount();
  const hide = () => { if (!visible()) clear(); };
  const observer = new MutationObserver(hide);
  for (const node of [document.body, view, panel])
    observer.observe(node, {attributes:true, attributeFilter:["hidden","class"]});
  new MutationObserver(() => { if (panel.lang !== language()) mount(); })
    .observe(document.documentElement, {attributes:true, attributeFilter:["lang"]});
  document.addEventListener("visibilitychange", hide);
  window.addEventListener("pagehide", () => clear());
}

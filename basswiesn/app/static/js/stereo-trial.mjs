// The audio stays local until a separate, named two-room confirmation.
// The trial is a short calibration, not a persistent SoundTouch group.
function payload({left, right}) {
  const block = new Uint8Array(left.length*4);
  const writer = new DataView(block.buffer);
  for (let i=0; i<left.length; i++) {
    writer.setInt16(i*4,left[i],true);
    writer.setInt16(i*4+2,right[i],true);
  }
  const bytes = [];
  for (let n=0; n<block.length; n+=8192) bytes.push(String.fromCharCode(...block.subarray(n,n+8192)));
  return btoa(bytes.join(""));
}

export function radioTrial({api, el, t, button, field, box, visible, audio, busy, redraw}) {
  const options = el("details"), msg = el("p"), label = el("label"), accept = el("input");
  msg.setAttribute("role","status");
  accept.id = "audio-radio-accept";
  accept.type = "checkbox";
  const sides = [el("select"),el("select")], [left,right] = sides;
  const actions = el("div", "", "button-row");
  const load = button("rooms", t("Radios laden","Load radios"), () => run("load"));
  const check = button("plan", t("Beide Radios prüfen","Check both radios"), () => run("check"));
  const play = button("send", t("Einmal senden und zurückkehren","Send once and return"), () => run("play"));
  const stop = button("cancel", t("Versuch abbrechen","Cancel trial"), () => reset(false));
  const fields = el("div", "", "settings-form");
  fields.append(field("trial-left",t("Linker Kanal","Left channel"),left),field("trial-right",t("Rechter Kanal","Right channel"),right));
  actions.append(load,check,play,stop);
  label.append(accept,t(" Ich erlaube die kurze Unterbrechung und die Rückkehr zu beiden Sendern.",
                        " I approve interrupting and returning to both stations."));
  options.append(el("summary",t("Funkversuch mit zwei Radios · LAB","Wireless trial on two radios · LAB")),
    el("p",t("Zuerst oben Kanäle erzeugen. Zwei einzelne Radios müssen je einen gespeicherten BASSWIESN-Sender spielen, Lautstärke 1–5. Erst beim Senden geht der Ton zum eigenen Server. Zwei getrennte Streams, keine feste Kopplung. Synchronität bitte selbst prüfen.",
    "Generate channels above first. Both standalone radios must be playing saved BASSWIESN stations at volume 1–5. Only Send transfers audio to your server. Separate streams, not a persistent pair. Check timing by ear.")), fields,msg,label,actions);
  box.append(options);
  let approval = null, pending = null, deadline = 0;
  const allowed = () => visible() && options.open && box.open && !busy();
  const ids = () => sides.map(n=>n.value);
  const names = () => sides.map(n=>n.selectedOptions[0]?.textContent);
  function refresh() {
    const ready = ids().every(Boolean) && left.value !== right.value && audio();
    load.disabled = !!pending;
    for (const n of sides) n.disabled = !!pending || !n.options.length;
    check.disabled = !!pending || !ready || busy();
    label.hidden = !approval;
    accept.disabled = !!pending || !approval;
    play.disabled = check.disabled || !approval || !accept.checked;
    stop.disabled = !pending;
  }
  function forget() {
    clearTimeout(deadline);
    approval = null;
    accept.checked = false;
  }
  function reset(empty = true) {
    const sending = pending?.kind === "play";
    pending?.control.abort();
    pending = null;
    forget();
    if (empty) for (const n of sides) n.replaceChildren();
    msg.textContent = sending ? t("Abbruch angefordert. Beide Radios neu einlesen, bevor du erneut startest.",
      "Cancellation requested. Read both radios again before restarting.") : "";
    refresh();
    redraw();
  }

  function describeError(code) {
    if (code === "STEREO_ENCODER_REQUIRED") return t("Linux mit FFmpeg und MP3-Encoder erforderlich.",
      "Requires Linux with FFmpeg and MP3 encoder.");
    if (code === "PREVIEW_CHANGED") return t("Zustand geändert oder Vorschau abgelaufen. Neu prüfen.",
      "State changed or preview expired. Check again.");
    return t("Nicht bestätigt. Sender, Einzelbetrieb und Lautstärke beider Radios prüfen.",
      "Unconfirmed. Check both radios, their stations, group status and levels.");
  }
  async function run(kind) {
    const source = audio();
    if (pending || !allowed() || (kind !== "load" && !source)) return;
    if (kind === "play" && (!approval || !accept.checked)) return;
    const run = {kind, control:new AbortController()};
    const {signal} = run.control, revision = approval;
    pending = run;
    forget();
    redraw();
    refresh();
    msg.textContent = kind === "play" ? t("Versuch läuft. Bitte beide Radios beobachten.",
      "Trial running. Monitor both radios.") : t("Lese …","Reading …");
    const current = () => pending === run && allowed() && source === audio();
    try {
      if (kind === "load") {
        const {devices} = await api.getJson("/api/lab/workbench/devices",{signal});
        if (!current()) return;
        for (const n of sides) {
          n.replaceChildren(new Option(t("Wählen","Choose"),""));
          for (const d of devices) n.add(new Option(d.name || d.model || d.id,d.id));
        }
        msg.textContent = "";
        return;
      }

      const body = {confirm:true, device_ids:ids()};
      if (kind === "check") {
        const response = await api.postJson("/api/lab/stereo/check",body,{signal});
        if (!current()) return;
        msg.textContent = names().map((n,i) => (i ? "R: " : "L: ") + n + " · " + response.levels[i]).join(" / ");
        approval = response.revision;
        deadline = setTimeout(() => {
          forget();
          refresh();
          msg.textContent = describeError("PREVIEW_CHANGED");
        }, 90000);
      } else {
        const result = await api.postJson("/api/lab/stereo/run",
          {...body,revision,rate:source.rate,pcm:payload(source)}, {signal});
        if (!current()) return;
        const summary = result.status === "COMPLETED" && result.both_requested && result.programme_sent ?
          t("Beide Streams geliefert. Ton und Gleichlauf nicht gemessen.", "Both streams delivered. Sound and synchrony not measured.") :
          t("Test abgebrochen. Kein erneuter Start.", "Trial interrupted. No retry.");
        msg.textContent = summary + " " + names().map((n,i) => n + ": " +
          (result.returned[i] ? t("Sender bestätigt","Station confirmed") : t("Zustand prüfen","Check state"))).join(" · ");
      }
    } catch (error) {
      if (pending === run) msg.textContent = describeError(error.code);
    } finally {
      if (pending === run) pending = null;
      redraw();
      refresh();
    }
  }
  accept.onchange = refresh;
  for (const n of sides) n.onchange = () => reset(false);
  options.ontoggle = () => { if (!options.open) reset(); };
  refresh();
  return {reset,refresh,active:()=>!!pending};
}

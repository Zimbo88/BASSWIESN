// Deliberately independent of receiver controls, audio streams and microphones.
const rate = 24000;
const frames = rate * 1.5;
const bands = ["bass", "mid", "treble"];
const flat = {bass: 0, mid: 0, treble: 0};

// Use the SAME noise for every comparison. The crossovers and gains illustrate
// browser controls: they are not a model of Bose filters or decibel settings.
export function comparisonNoise(levels) {
  const gains = bands.map(key => {
    const n = levels[key];
    if (!Number.isInteger(n) || Math.abs(n) > 9) throw Error("INVALID_EQ");
    return 2 ** (n / 9);
  });
  const coefficient = hz => 1 - Math.exp(-2 * Math.PI * hz / rate);
  const low = coefficient(230), high = coefficient(2400);
  let seed = 17, bass = 0, lowMid = 0;
  const samples = new Float32Array(frames);
  for (let i = 0; i < frames; i++) {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    const white = seed / 2147483648 - 1;
    bass += low * (white - bass);
    lowMid += high * (white - lowMid);
    const mix = gains[0] * bass * 4 + gains[1] * (lowMid - bass) * 1.5 + gains[2] * (white - lowMid);
    const fade = Math.min(1, i / 600, (frames - 1 - i) / 600);
    samples[i] = Math.max(-0.035, Math.min(0.035, mix * 0.006)) * fade;
  }
  return samples;
}

function node(tag, label = "", cls = "") {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = label;
  return el;
}

// Fixed slots keep names, room IDs and audio out of shared browser storage.
function profiles(box, sliders, t, stop) {
  const slots = node("select");
  for (let i = 1; i <= 6; i++) slots.add(new Option(t("Profil ", "Profile ") + i, String(i)));
  const label = node("label", t("Lokal in diesem Browser", "Local to this browser"));
  const status = node("p"), row = node("div", "", "tools-row");
  status.setAttribute("role", "status");
  slots.onchange = () => { status.textContent = ""; };
  label.append(slots);
  row.append(label);
  const saved = t("Klangprofil gespeichert.", "Tone profile saved.");
  const empty = t("Dieser Platz ist leer.", "This slot is empty.");
  function button(text, fn) {
    const btn = node("button", text, "command");
    btn.type = "button";
    btn.onclick = () => {
      stop();
      try {
        const key = "basswiesn.lab.eq.v1." + slots.value;
        status.textContent = fn(key, localStorage.getItem(key));
      } catch {
        status.textContent = t("Browserspeicher nicht verfügbar.", "Browser storage unavailable.");
      }
    };
    row.append(btn);
  }
  button(t("Speichern", "Save"), (key, value) => {
    if (value !== null && !confirm(t("Klangprofil ersetzen?", "Replace tone profile?"))) return "";
    localStorage.setItem(key, JSON.stringify(sliders.map(input => input.valueAsNumber)));
    return saved;
  });
  button(t("Laden", "Load"), (_, value) => {
    if (value === null) return empty;
    try {
      if (value.length > 32) throw Error();
      const levels = JSON.parse(value);
      if (!Array.isArray(levels) || levels.length !== 3 ||
          !levels.every(n => Number.isInteger(n) && Math.abs(n) <= 9)) throw Error();
      sliders.forEach((input, i) => { input.value = levels[i]; input.oninput(); });
      return t("Regler geladen. Kein Radio geändert.", "Sliders loaded. No radio changed.");
    } catch { return t("Profil ungültig.", "Invalid profile."); }
  });
  button(t("Löschen", "Delete"), (key, value) => {
    if (value === null) return empty;
    if (!confirm(t("Klangprofil löschen?", "Delete tone profile?"))) return "";
    localStorage.removeItem(key);
    return empty;
  });
  box.append(row, status);
}

/** Mount a self-contained comparison. The returned stop function is reusable. */
export function mountEqPreview({root, t, visible = () => true, signal, beforePlay}) {
  const box = node("details");
  box.dataset.eqPreview = "";
  box.append(node("summary", t("Klangvergleich im Browser", "Compare tone in this browser")),
    node("p", t("Vergleiche 1,5 Sekunden leises Rauschen. Die Regler ändern nur diese Hörprobe, kein Radio. Die Skala ist keine Dezibelangabe.",
      "Compare 1.5 seconds of quiet noise. Sliders affect this preview only, not a radio. The scale is not in decibels."), "muted-copy"));
  const controls = node("div", "", "tools-row");
  const labels = [t("Bass", "Bass"), t("Mitten", "Midrange"), t("Höhen", "Treble")];
  const sliders = bands.map((name, i) => {
    const label = node("label", labels[i] + " ");
    const input = node("input"), value = node("span", "0");
    Object.assign(input, {type:"range", min:"-9", max:"9", step:"1", value:"0"});
    input.dataset.eqBand = name;
    input.setAttribute("aria-label", labels[i]);
    input.oninput = () => { stop(); value.textContent = input.value; };
    label.append(value, input);
    controls.append(label);
    return input;
  });
  const actions = node("div", "", "tools-row");
  function button(label, fn) {
    const btn = node("button", label, "command");
    btn.type = "button";
    btn.onclick = e => { if (e.isTrusted) fn(); };
    actions.append(btn);
    return btn;
  }
  const neutral = button(t("Neutral anhören", "Play neutral"), () => play(flat, neutral.textContent));
  const adjusted = button(t("Mit Reglern anhören", "Play adjusted"), () => play(
    Object.fromEntries(sliders.map(input => [input.dataset.eqBand, input.valueAsNumber])), adjusted.textContent));
  const cancel = button(t("Hörprobe stoppen", "Stop preview"), () => stop());
  button(t("Regler zurücksetzen", "Reset sliders"), () => {
    for (const input of sliders) { input.value = 0; input.oninput(); }
  });
  cancel.disabled = true;
  const status = node("p");
  status.setAttribute("role", "status");
  box.append(controls, actions, status);
  profiles(box, sliders, t, stop);
  root.append(box);

  let active;
  function stop(message) {
    const run = active;
    if (!run) return;
    active = null;
    clearTimeout(run.timeout);
    run.listeners.abort();
    if (run.source) {
      run.source.onended = null;
      if (run.started) run.source.stop();
      run.source.disconnect();
    }
    if (run.context) void run.context.close().catch(() => {});
    cancel.disabled = true;
    status.textContent = message ?? t("Hörprobe beendet.", "Preview ended.");
  }

  const ready = () => box.open && box.isConnected && !document.hidden && !signal?.aborted && visible();
  async function play(levels, label) {
    if (!ready()) return;
    stop();
    const run = {listeners: new AbortController()};
    active = run;
    const end = () => { if (active === run) stop(); };
    const error = () => {
      if (active === run) stop(t("Hörprobe im Browser nicht verfügbar.", "Browser preview unavailable."));
    };
    cancel.disabled = false;
    try {
      beforePlay?.();
      const options = {signal: run.listeners.signal};
      document.addEventListener("visibilitychange", end, options);
      window.addEventListener("pagehide", end, options);
      signal?.addEventListener("abort", end, options);
      // Some engines keep resume pending when the output device is unavailable.
      run.timeout = setTimeout(error, 3000);
      const ctx = run.context = new AudioContext();
      await ctx.resume();
      if (active !== run) return;
      if (!ready()) return end();
      if (ctx.state !== "running") return error();
      const buffer = ctx.createBuffer(1, frames, rate);
      buffer.getChannelData(0).set(comparisonNoise(levels));
      const source = run.source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(ctx.destination);
      source.onended = end;
      source.start();
      run.started = true;
      status.textContent = label + " · " + t("1,5 s", "1.5 s");
    } catch { error(); }
  }
  box.ontoggle = () => { if (!box.open) stop(); };
  return () => stop();
}

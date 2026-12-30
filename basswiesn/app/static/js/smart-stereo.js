/* Browser-only channel comparison. No radio, files, media permissions or server requests. */
window.mountSmartStereo = (panel, _api, t) => {
  "use strict";
  const el = (tag, text = "") => {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  };
  const button = (id, label) => Object.assign(el("button", label), {
    id: "smart-stereo-" + id, type: "button", className: "command",
  });
  const play = button("play", t("Stereo und Mono vergleichen", "Compare stereo and mono"));
  const stop = button("stop", t("Stopp", "Stop"));
  stop.disabled = true;
  const mute = Object.assign(el("input"), {type: "checkbox", id: "smart-stereo-mute"});
  const quiet = el("label");
  quiet.className = "toggle-line";
  quiet.append(mute, t("Vorschau stumm", "Mute preview"));
  const actions = el("div");
  actions.className = "button-row";
  actions.append(play, stop);
  const guide = el("ol");
  guide.append(el("li", t("Stereo: tiefer Ton links, höherer Ton rechts.",
    "Stereo: lower tone on the left, higher tone on the right.")),
    el("li", t("Mono: Beide Seiten spielen dieselbe Mischung (L + R) / 2.",
      "Mono: both sides play the same mix (L + R) / 2.")));
  const status = el("p");
  status.setAttribute("role", "status");
  panel.dataset.authoredCopy = "true";
  panel.replaceChildren(el("h4", t("Kanaltest im Browser", "Browser channel test")),
    el("p", t("Nur auf diesem Gerät. Lautstärke zuerst niedrig einstellen. Kein Radio wird umgeschaltet.",
      "Only on this device. Set a low volume first. No radio settings change.")),
    guide, quiet, actions, status);

  let disposed = false, current = null, timer;
  const available = () => !disposed && !mute.checked && !document.hidden &&
    document.body.classList.contains("lab-mode") && play.isConnected && play.getClientRects().length > 0;
  const failed = t("Ton nicht verfügbar. Browser-Audio prüfen.", "Sound unavailable. Check browser audio.");
  const stopped = t("Vorschau gestoppt.", "Preview stopped.");
  function finish(message) {
    clearTimeout(timer);
    observer.disconnect();
    const session = current;
    current = null;
    if (session) {
      session.output?.disconnect();
      session.ctx.close().catch(() => {});
    }
    play.disabled = disposed || mute.checked;
    stop.disabled = true;
    status.textContent = message;
  }
  async function compare(event) {
    if (!event.isTrusted || !available() || current) return;
    let session;
    try {
      const ctx = new AudioContext();
      current = session = {ctx};
      for (let node = play; node; node = node.parentElement) {
        observer.observe(node, {attributes: true, attributeFilter: ["class", "open", "hidden", "style"], childList: true});
      }
      play.disabled = true;
      stop.disabled = false;
      status.textContent = t("Vorschau startet …", "Starting preview …");
      timer = setTimeout(() => { if (current === session) finish(failed); }, 3000);
      if (ctx.state === "suspended") await ctx.resume();
      if (current !== session) return;
      if (!available() || ctx.state !== "running") throw new Error();

      const output = session.output = ctx.createChannelMerger(2);
      const mix = ctx.createGain();
      mix.gain.value = 0.5;
      mix.connect(output, 0, 0);
      mix.connect(output, 0, 1);
      output.connect(ctx.destination);
      const start = ctx.currentTime + 0.04;
      status.textContent = t("1 · Stereo: links, dann rechts", "1 · Stereo: left, then right");
      for (const mono of [false, true]) {
        for (const [channel, hz] of [410, 710].entries()) {
          const tone = ctx.createOscillator(), envelope = ctx.createGain();
          const at = start + (mono ? 1 : 0) + channel * 0.32;
          tone.frequency.value = hz;
          // Two slightly overlapping tones. Even their mono sum peaks at most at 0.016.
          envelope.gain.setValueAtTime(0, at);
          envelope.gain.linearRampToValueAtTime(0.016, at + 0.02);
          envelope.gain.setValueAtTime(0.016, at + 0.4);
          envelope.gain.linearRampToValueAtTime(0, at + 0.42);
          tone.connect(envelope);
          if (mono) envelope.connect(mix);
          else envelope.connect(output, 0, channel);
          if (channel === 1) tone.onended = () => {
            if (current !== session) return;
            if (mono) finish(t("Vergleich beendet.", "Comparison finished."));
            else status.textContent = t("2 · Mono: beide Seiten gleich", "2 · Mono: both sides identical");
          };
          tone.start(at);
          tone.stop(at + 0.42);
        }
      }
    } catch {
      if (!session || current === session) finish(failed);
    }
  }
  const cancel = () => { if (current) finish(stopped); };
  const check = () => { if (current && !available()) cancel(); };
  const toggle = () => finish(mute.checked ? t("Vorschau stumm.", "Preview muted.") : "");
  const observer = new MutationObserver(check);
  document.addEventListener("visibilitychange", check);
  window.addEventListener("pagehide", cancel);
  play.addEventListener("click", compare);
  stop.addEventListener("click", cancel);
  mute.addEventListener("change", toggle);
  return () => {
    disposed = true;
    document.removeEventListener("visibilitychange", check);
    window.removeEventListener("pagehide", cancel);
    play.removeEventListener("click", compare);
    stop.removeEventListener("click", cancel);
    mute.removeEventListener("change", toggle);
    finish("");
  };
};

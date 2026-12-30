import { seconds } from "./shelf-library.mjs";

// A separate element per source keeps late events from assigning a previous
// chapter's position or completion to the next chapter.
export function shelfPlayer({host, active, save, ended, message, changed, copy}) {
  let session = null;
  const current = () => session?.track;
  function checkpoint(state, force = false) {
    if (!state?.ready || state.audio.seeking || state.audio.ended || state.audio.error) return;
    const value = seconds(state.audio.currentTime);
    if (!force && Math.abs(state.track.position - value) < 5) return;
    state.track.position = value;
    save(state.track);
  }
  function stop(completed = false) {
    const state = session;
    if (!state) return;
    session = null;
    if (completed) {
      state.track.position = 0;
      state.track.done = true;
      save(state.track);
    } else checkpoint(state, true);
    state.audio.pause();
    state.audio.removeAttribute("src");
    state.audio.load();
    state.audio.remove();
    URL.revokeObjectURL(state.url);
    changed();
  }
  function start(track, fromStart = false) {
    if (!active() || !track.file) return;
    stop();
    const audio = document.createElement("audio");
    const state = {track, audio, ready:false, url:URL.createObjectURL(track.file)};
    session = state;
    const live = () => state === session && active();
    const failed = () => {
      if (state !== session) return;
      stop();
      message(copy("Datei nicht abspielbar oder Start blockiert. Die Liste wurde angehalten.",
        "Unsupported audio or playback blocked. Queue stopped."));
    };
    audio.controls = true;
    audio.style.maxWidth = "100%";
    audio.setAttribute("aria-label", track.title);
    audio.id = "shelf-audio";
    audio.addEventListener("loadedmetadata", () => {
      if (!live() || state.ready) return;
      const offset = fromStart ? 0 : track.position;
      if (offset > 0) {
        if (!Number.isFinite(audio.duration) || offset >= audio.duration) {
          stop();
          message(copy("Position nicht erreichbar. Bitte von vorn beginnen.",
            "Saved position out of range. Please start from the beginning."));
          return;
        }
        try { audio.currentTime = offset; } catch { failed(); return; }
      }
      track.duration = seconds(audio.duration);
      state.ready = true;
    });
    audio.addEventListener("timeupdate", () => { if (live()) checkpoint(state); });
    for (const event of ["pause", "seeked"]) {
      audio.addEventListener(event, () => { if (live()) checkpoint(state, true); });
    }
    audio.addEventListener("playing", () => {
      if (!live()) return;
      track.done = false;
      checkpoint(state, true);
      message(copy("Wiedergabe im Browser: ", "Playing in browser: ") + track.title);
    });
    audio.addEventListener("ended", () => {
      if (!live() || !state.ready || !audio.ended || audio.error) return;
      stop(true);
      ended(track);
    });
    audio.addEventListener("error", failed);
    host.append(audio);
    changed();
    message(copy("Lade … ", "Loading… ") + track.title);
    audio.src = state.url;
    audio.play().catch(error => {
      if (!live()) return;
      if (error.name === "NotAllowedError")
        message(copy("Zum Start im Audioplayer auf Wiedergabe tippen.", "Tap Play in the audio player to start."));
      else if (error.name !== "AbortError") failed();
    });
  }
  function jump(delta) {
    if (!session?.ready || !active()) return;
    const {audio} = session;
    if (!Number.isFinite(audio.duration)) return;
    audio.currentTime = Math.max(0, Math.min(audio.currentTime + delta, audio.duration - 0.1));
  }
  return {current, start, stop, jump};
}

// Synthetic transfer, opt-in. No file or URL is sent.
(() => {
  "use strict";
  const panel = document.getElementById("media-lab");
  if (!panel) return;
  const active = () => document.body.classList.contains("lab-mode");
  panel.dataset.authoredCopy = "true";
  const windowPanel = document.createElement("details");
  windowPanel.id = "media-window-lab";
  windowPanel.className = "panel lab-only";
  windowPanel.dataset.authoredCopy = "true";
  panel.after(windowPanel);
  const words = {
    de: {
      title: "Eine Quelle, mehrere Empfänger",
      intro: "Offline-Test mit künstlichen Daten. Kein Radio, kein Ton, keine Messung der Synchronität.",
      readers: "Simulierte Empfänger", stall: "Letzten Empfänger absichtlich anhalten",
      late: "Letzten Empfänger später einsteigen lassen (MP3-Struktur ohne Ton)",
      joined: "Von Anfang an vollständig", suffix: "Nach Frame 1 beigetreten, Empfang ab Frame 4",
      skipped: "Abhängige Frames übersprungen", closed: "Quelle einmal geöffnet und geschlossen",
      run: "Verteilung testen", wait: "Daten werden verglichen …", passed: "vollständig und identisch",
      removed: "Getrennt wegen vollem Puffer", input: "Einmal gelesen", output: "Insgesamt zugestellt",
      failed: "Datenvergleich nicht bestätigt. Kein Radio wurde angesteuert.",
      hint: "Lokale Dateien: direkte MP3 ohne FFmpeg, WAV/FLAC/AAC/VOD mit FFmpeg. Hilfe: python -m basswiesn.cli_media --help. Kein Upload.",
      window: {
        title: "HLS-Wiedergabeliste simulieren",
        intro: "Ein HLS-Sender aktualisiert laufend die Liste seiner Audioabschnitte. Dieser Test liest nur künstliche Listen, ohne Senderabruf, Ton oder Radio.",
        label: "Beispiel", run: "Liste prüfen", wait: "Listen werden verglichen …",
        failed: "Listenvergleich nicht bestätigt. Bitte erneut prüfen.",
        labels: {NORMAL: "Normaler Verlauf", STALL: "Stillstand", GAP: "Lücke", CONFLICT: "Widerspruch"},
        messages: {
          NORMAL: "Alle Abschnitte bis zum Ende erfasst.",
          STALL: "Gestoppt: Vier Aktualisierungen in Folge brachten keine neuen Abschnitte.",
          GAP: "Gestoppt: In der Folge fehlt ein Abschnitt.",
          CONFLICT: "Gestoppt: Für dieselbe Nummer liegen unterschiedliche Einträge vor.",
        },
        read: "Listen gelesen", accepted: "Davon unverändert akzeptiert",
        segments: "Neue Abschnitte", repeats: "Wiederholungen übersprungen",
      },
    },
    en: {
      title: "One source, multiple receivers",
      intro: "Offline test with synthetic data. No radio, sound or synchronisation measurement.",
      readers: "Simulated receivers", stall: "Deliberately stop the last receiver",
      late: "Let the last receiver join later (MP3 structure without audio)",
      joined: "Complete from the start", suffix: "Joined after frame 1, starting at frame 4",
      skipped: "Dependent frames skipped", closed: "Source opened once and closed",
      run: "Test distribution", wait: "Comparing data…", passed: "complete and identical",
      removed: "Disconnected due to full buffer", input: "Read once", output: "Total delivered",
      failed: "Transfer not verified. No radio was controlled.",
      hint: "Local files: direct MP3 without FFmpeg, WAV/FLAC/AAC/VOD with FFmpeg. Help: python -m basswiesn.cli_media --help. No uploads.",
      window: {
        title: "Check a live playlist",
        intro: "An HLS station regularly updates its list of audio segments. This test uses synthetic playlists only. No station request, sound or radio.",
        label: "Example", run: "Check playlist", wait: "Comparing playlists…",
        failed: "Playlist comparison not verified. Please try again.",
        labels: {NORMAL: "Normal progress", STALL: "Stalled", GAP: "Gap", CONFLICT: "Conflict"},
        messages: {
          NORMAL: "All segments accounted for through the end.",
          STALL: "Stopped: Four consecutive updates added no new segments.",
          GAP: "Stopped: A segment is missing from the sequence.",
          CONFLICT: "Stopped: Two different entries use the same sequence number.",
        },
        read: "Playlists read", accepted: "Accepted unchanged",
        segments: "New segments", repeats: "Repeated segments skipped",
      },
    },
  };
  function verifiedLateJoin(response, count) {
    // Exactly 12 synthetic frames of 417 bytes. The last reader arrives
    // after frame 1 and skips the next two dependent frames.
    const expected = {
      synthetic: true, radio_contacted: false, readers: count,
      initial_complete: count - 1, late_complete: 1, source_frames: 12, late_frames: 9,
      skipped_dependent_frames: 2, source_bytes: 12 * 417,
      delivered_bytes: ((count - 1) * 12 + 9) * 417, source_opens: 1, source_closed: true,
    };
    return matches(response, expected);
  }
  function matches(response, expected) {
    return response && Object.keys(response).length === Object.keys(expected).length
      && Object.entries(expected).every(([key, value]) => response[key] === value);
  }
  // The final rejected playlist counts as read, but contributes no segments.
  const windows = {
    NORMAL: {status:"COMPLETE", windows:4, segments:5, repeated_segments:7, unchanged_windows:1},
    STALL: {status:"STALLED", windows:5, segments:3, repeated_segments:9, unchanged_windows:3},
    GAP: {status:"GAP", windows:2, segments:3, repeated_segments:0, unchanged_windows:0},
    CONFLICT: {status:"CONFLICT", windows:2, segments:3, repeated_segments:0, unchanged_windows:0},
  };
  function renderWindow(w) {
    windowPanel.lang = panel.lang;
    windowPanel.innerHTML = `<summary>${w.title}</summary><p>${w.intro}</p>
      <label>${w.label} <select id="window-scenario">
        ${Object.keys(windows).map(key => `<option value="${key}">${w.labels[key]}</option>`).join("")}
      </select></label>
      <button id="window-check" class="command" type="button">${w.run}</button>
      <p id="window-result" role="status" aria-live="polite"></p>`;
    const select = windowPanel.querySelector("#window-scenario");
    const run = windowPanel.querySelector("#window-check");
    const result = windowPanel.querySelector("#window-result");
    select.onchange = () => { result.textContent = ""; };
    run.onclick = async () => {
      const scenario = select.value;
      if (!active() || run.disabled || !Object.hasOwn(windows, scenario)) return;
      run.disabled = select.disabled = true;
      result.textContent = w.wait;
      try {
        const r = await window.BasswiesnApi.postJson("/api/lab/learning/window-check", {scenario});
        if (!active() || !result.isConnected || scenario !== select.value) return;
        const expected = {scenario, synthetic:true, radio_contacted:false, ...windows[scenario]};
        result.textContent = matches(r, expected)
          ? `${w.messages[scenario]} ${w.read}: ${r.windows}. ${w.accepted}: ${r.unchanged_windows}. `
            + `${w.segments}: ${r.segments}. ${w.repeats}: ${r.repeated_segments}.`
          : w.failed;
      } catch {
        if (active() && result.isConnected) result.textContent = w.failed;
      } finally {
        run.disabled = select.disabled = false;
      }
    };
  }
  let generation = 0;
  function render() {
    generation++;
    windowPanel.hidden = panel.hidden = !active();
    if (panel.hidden) {
      windowPanel.open = false;
      windowPanel.replaceChildren();
      panel.open = false;
      panel.replaceChildren();
      return;
    }
    const w = document.documentElement.lang === "de" ? words.de : words.en;
    panel.lang = w === words.de ? "de" : "en";
    renderWindow(w.window);
    panel.innerHTML = `<summary>${w.title}</summary><p>${w.intro}</p>
      <label>${w.readers} <select id="media-readers">
        ${[2,3,4,5,6,7,8].map(n=>`<option ${n===3?"selected":""}>${n}</option>`).join("")}
      </select></label>
      <label class="toggle-line"><input id="media-stall" type="checkbox">${w.stall}</label>
      <label class="toggle-line"><input id="media-late-join" type="checkbox">${w.late}</label>
      <button id="media-check" class="command" type="button">${w.run}</button>
      <p id="media-result" role="status" aria-live="polite"></p><small>${w.hint}</small>`;
    const readers = panel.querySelector("#media-readers"), stall = panel.querySelector("#media-stall");
    const late = panel.querySelector("#media-late-join");
    const result = panel.querySelector("#media-result"), run = panel.querySelector("#media-check");
    readers.onchange = stall.onchange = late.onchange = event => {
      if (event.target === stall && stall.checked) late.checked = false;
      if (event.target === late && late.checked) stall.checked = false;
      result.textContent = "";
    };
    run.onclick = async () => {
      if (!active() || run.disabled) return;
      const current = ++generation, count = Number(readers.value), drops = Number(stall.checked);
      const joining = late.checked;
      readers.disabled = stall.disabled = late.disabled = run.disabled = true;
      result.textContent = w.wait;
      try {
        const request = joining ? {readers:count, stall_last:false, late_join:true}
          : {readers:count, stall_last:stall.checked};
        const r = await window.BasswiesnApi.postJson("/api/lab/learning/media-check", request);
        if (current !== generation || !active()) return;
        if (joining) {
          result.textContent = verifiedLateJoin(r, count)
            ? `${w.joined}: ${r.initial_complete}. ${w.suffix}: ${r.late_frames}/${r.source_frames}. `
              + `${w.skipped}: ${r.skipped_dependent_frames}. ${w.closed}. `
              + `${w.input}: ${r.source_bytes} B. ${w.output}: ${r.delivered_bytes} B.`
            : w.failed;
          return;
        }
        const size = 32 * 4096; // Fixed synthetic blocks; a consistent but truncated transfer is not complete.
        if (!matches(r, {
          synthetic:true, radio_contacted:false, readers:count, dropped:drops, complete:count-drops,
          source_bytes:size, delivered_bytes:size*(count-drops),
        })) {
          result.textContent = w.failed;
          return;
        }
        result.textContent = `${r.complete}/${count} ${w.passed}. ${w.removed}: ${r.dropped}. ${w.input}: ${r.source_bytes} B. ${w.output}: ${r.delivered_bytes} B.`;
      } catch {
        if (current === generation) result.textContent = w.failed;
      } finally {
        readers.disabled = stall.disabled = late.disabled = run.disabled = false;
      }
    };
  }
  new MutationObserver(() => {if (active() === panel.hidden) render();})
    .observe(document.body,{attributeFilter:["class"]});
  new MutationObserver(render).observe(document.documentElement,{attributeFilter:["lang"]});
  render();
})();

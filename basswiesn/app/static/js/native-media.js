/* The radio inspector owns the target. An imported file never becomes a radio command. */
(() => {
  "use strict";
  const panel = document.getElementById("native-media-lab");
  const inspector = document.getElementById("firmware-lab"), api = window.BasswiesnApi;
  if (!panel || !inspector || !api) return;
  panel.dataset.authoredCopy = "true";
  const active = () => document.body.classList.contains("lab-mode");
  const language = () => /^de\b/i.test(document.documentElement.lang) ? "de" : "en";
  const target = () => inspector.querySelector("#fw-target")?.value;
  const view = panel.closest(".view");
  const node = (tag, content = "", id = "") => {
    const item = document.createElement(tag);
    if (id) item.id = id;
    if (tag === "button") { item.type = "button"; item.className = "command"; }
    item.textContent = content;
    return item;
  };
  function restriction(t, value) {
    if (value === "USER_RESTRICTION") return t("Kontobeschränkung", "User restriction");
    if (value === "GEO_RESTRICTION") return t("Regionale Beschränkung", "Regional restriction");
    if (value === "LICENSE_RESTRICTION") return t("Lizenzbeschränkung", "License restriction");
    return "";
  }
  // Only user-picked audio files can become a player source. Catalog fields
  // are labels, never URLs, remote commands or permission to play a stream.
  function localAlbum(t, container, page, valid) {
    const plan = page.album, tracks = page.items.filter(item => item.kind === "track");
    container.append(node("p", t("Die Wiedergabe am Radio ist für diese Bibliothek nicht bestätigt.",
      "Playback on the radio is unverified for this library.")));
    if (plan?.local_block !== null || !tracks.length || tracks.length !== plan.track_count) {
      const reason = plan?.local_block;
      container.append(node("p", reason === "incomplete"
        ? t("Nicht alle Titel geladen (max. 5 Seiten).", "Not all tracks loaded (5-page limit).")
        : reason === "restricted"
          ? t("Das Album enthält gesperrte Einträge.", "The album contains restricted entries.")
          : t("Titelliste nicht eindeutig.", "Track list is ambiguous.")));
      return null;
    }
    const files = node("input", "", "nm-album-files"), audio = node("audio", "", "nm-audio");
    const label = node("label", t("Eigene Audiodateien auswählen ", "Choose your audio files "));
    const play = node("button", t("Album hier abspielen", "Play album here"), "nm-album-play");
    const stop = node("button", t("Stopp", "Stop"), "nm-album-stop");
    const status = node("p", "", "nm-album-status");
    status.setAttribute("role", "status");
    const types = ".mp3,.m4a,.aac,.wav,.ogg,.flac,.opus";
    Object.assign(files, {type:"file", multiple:true, accept:types});
    audio.controls = true;
    files.style.maxWidth = audio.style.maxWidth = "100%";
    label.append(files);
    container.append(node("p", t(
      "Nur in diesem Browser, ohne Upload. Für jeden Titel eine eigene Datei wählen, z. B. „01 - Titel.mp3“. Die Reihenfolge kommt vom Radio.",
      "In this browser only, no upload. Pick one file per track, e.g. “01 - Title.mp3”. The radio supplies the order.")),
      label, play, stop, audio, status);
    const normalize = value => value.normalize("NFC").trim().toLowerCase();
    const titles = tracks.map(track => normalize(track.name));
    let queue = [], url = null;
    function release() {
      audio.onended = audio.onerror = null;
      if (url) {
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
        URL.revokeObjectURL(url);
        url = null;
      }
      play.disabled = !queue.length;
      stop.disabled = audio.hidden = true;
    }
    release();
    files.addEventListener("change", () => {
      queue = [];
      release();
      const matched = new Map();
      status.textContent = t("Dateien und Titel stimmen nicht eindeutig überein.", "Files and titles do not match unambiguously.");
      if (!valid() || files.files.length !== titles.length) return;
      for (const file of files.files) {
        const dot = file.name.lastIndexOf(".");
        if (!file.size || dot < 1 || !types.split(",").includes(file.name.slice(dot).toLowerCase())) return;
        const name = normalize(file.name.slice(0, dot));
        const key = titles.includes(name) ? name : name.replace(/^\d{1,3}\s*[-_. ]\s*/, "");
        if (!titles.includes(key) || matched.has(key)) return;
        matched.set(key, file);
      }
      queue = titles.map(title => matched.get(title));
      play.disabled = false;
      status.textContent = t("Bereit zur lokalen Wiedergabe.", "Ready for local playback.");
    });
    function start(index) {
      release();
      if (!valid() || index >= queue.length) {
        status.textContent = t("Album beendet.", "Album finished.");
        return;
      }
      const current = URL.createObjectURL(queue[index]);
      url = current;
      play.disabled = true;
      audio.hidden = stop.disabled = false;
      status.textContent = (index + 1) + "/" + tracks.length + " · " + tracks[index].name;
      audio.onended = () => { if (url === current) start(index + 1); };
      audio.onerror = () => {
        if (url !== current) return;
        release();
        status.textContent = t("Datei nicht abspielbar.", "Cannot play this file.");
      };
      audio.src = current;
      audio.play().catch(() => {
        if (url === current) status.textContent = t("Bitte im Audioplayer auf Play tippen.", "Tap play in the audio player.");
      });
    }
    play.addEventListener("click", () => { if (queue.length && valid()) start(0); });
    stop.addEventListener("click", () => { release(); status.textContent = ""; });
    return release;
  }
  function nativeAlbum(t, container, page, room, path, valid, stopLocal) {
    if (!page.album?.native_playback_available || !/^[a-f0-9]{64}$/.test(page.album_key)) return;
    const field = node("fieldset", "", "nm-native-album");
    const prepare = node("button", t("Radio und Pegel prüfen", "Check radio and volume"), "nm-album-check");
    const execute = node("button", "", "nm-album-apply");
    const cancel = node("button", t("Abbrechen", "Cancel"), "nm-album-cancel");
    const status = node("p", "", "nm-album-readback");
    status.setAttribute("role", "status");
    field.append(node("legend", t("Album direkt am Radio · LAB", "Album on the radio · LAB")),
      node("p", t("Einzelradio eingeschaltet, nicht stumm, Stufe 1–5, höchstens die Startgrenze. Ersetzt die Wiedergabe, ohne die Lautstärke zu ändern.",
        "One awake, unmuted radio at volume 1–5, never above the start limit. Replaces playback without adjusting volume.")),
      prepare, status, execute, cancel);
    container.append(field);
    let approval = null, expiry = null;
    const current = () => valid() && field.isConnected && !document.hidden && inspectTarget() === room;
    const inspectTarget = () => inspector.querySelector("#fw-target")?.value;
    const reset = message => {
      clearTimeout(expiry);
      approval = null;
      execute.hidden = cancel.hidden = true;
      status.textContent = message;
    };
    reset("");
    const messages = {
      ALBUM_AWAKE_REQUIRED:t("Radio einschalten, lokale Quelle wählen und Stumm aufheben. Stufe 1–5 innerhalb der Startgrenze einstellen, dann erneut prüfen.",
        "Wake the radio, select a local source and unmute. Set volume 1–5 within the start limit, then check again."),
      ALBUM_ZONE:t("Bitte ein Radio außerhalb einer Gruppe wählen.", "Choose an ungrouped room."),
      ALBUM_SAFETY_LOCK:t("Start gesperrt. Bitte Audiotest im Setup oder laufende Wiedergabeprüfung kontrollieren.",
        "Start blocked. Check the setup audio test or the current playback check."),
    };
    async function request(plan) {
      if (!current() || field.disabled || (plan && plan !== approval)) return;
      field.disabled = true;
      reset(t("Prüfe …", "Checking …"));
      const body = {confirm:true, operation:plan?.operation ?? "preview", path,
        library_key:page.library_key, album_key:page.album_key};
      if (plan) {
        body.approval = plan.approval;
        stopLocal?.();
      }
      try {
        const result = await api.postJson("/api/lab/native-media/" + encodeURIComponent(room) + "/album",body);
        if (!current()) return;
        if (!plan && result?.status === "PREVIEW" && ["play","stop"].includes(result.operation) &&
            result.approval && Number.isInteger(result.volume)) {
          approval = result;
          status.textContent = inspector.querySelector("#fw-target").selectedOptions[0].textContent +
            t(" · Pegel ", " · Volume ") + result.volume;
          execute.textContent = result.operation === "play" ? t("Album am Radio starten", "Start album on radio")
            : t("Album am Radio stoppen", "Stop album on radio");
          execute.hidden = cancel.hidden = false;
          expiry = setTimeout(() => reset(t("Bitte erneut prüfen.", "Check again.")), 60000);
        } else if (result?.status === "PLAYING" && plan?.operation === "play") {
          reset(t("Radio meldet Wiedergabe · Titel ", "Radio reports playback · Track ") + result.track_number +
            t(". Zum Stoppen erneut prüfen.", ". Check again to stop."));
        } else if (result?.status === "STOPPED" && plan?.operation === "stop") {
          reset(t("Stopp am Radio bestätigt.", "Radio stop confirmed."));
        } else throw Error("unconfirmed");
      } catch (error) {
        if (current()) reset(messages[error.code] || (plan ?
          t("Ergebnis unbestätigt. Radiozustand prüfen. Keine automatische Wiederholung.",
            "Unconfirmed result. Check the radio. No automatic retry.") :
          t("Prüfung nicht möglich. Album neu laden und Gerät prüfen.", "Cannot prepare. Reload the album and check the radio.")));
      } finally {
        field.disabled = false;
      }
    }
    prepare.onclick = () => request(null);
    execute.onclick = () => { if (approval) request(approval); };
    cancel.onclick = () => reset(t("Kein Befehl gesendet.", "No command sent."));
  }
  function radioLibrary(t, messages) {
    const details = node("details", "", "nm-radio");
    const root = node("button", t("Startordner vom Radio lesen", "Read root folder from radio"), "nm-root");
    const watch = node("button", t("6 s beobachten und bei Änderung Startordner laden",
      "Watch for 6 s and reload root on change"), "nm-watch");
    const clear = node("button", t("Ansicht leeren", "Clear view"), "nm-reset");
    const note = node("p", "", "nm-radio-status"), results = node("div", "", "nm-radio-results");
    note.setAttribute("role", "status");
    const errors = new Map(Object.entries({
      ...messages,
      LIBRARY_UNAVAILABLE: t("Keine eindeutig erkennbare, bereite Musikbibliothek gemeldet.",
        "No uniquely identifiable, ready music library reported."),
      LIBRARY_CHANGED: t("Bibliotheken geändert. Bitte den Startordner neu laden.",
        "Libraries changed. Reload the root folder."),
      BROWSE_UNSUPPORTED: t("Das Radio bietet diese Katalogfunktion nicht an.", "The radio does not offer this catalog feature."),
      FOLDER_CHANGED: t("Der Ordner hat sich geändert. Bitte den Startordner neu laden.", "Folder changed. Reload the root folder."),
      INVALID_CATALOG: t("Katalogantwort nicht lesbar.", "Unreadable catalog response."),
      BROWSE_UNAVAILABLE: t("Katalog nicht erreichbar. Radio und Medienserver prüfen.", "Catalog unavailable. Check the radio and media server."),
      DEVICE_ACCESS_DENIED: t("Dieses Radio ist nicht für die Abfrage freigegeben.", "Access to this radio is not allowed."),
      LAB_MODE_REQUIRED: t("Zuerst LAB aktivieren.", "Enable LAB first."),
      INVALID_BROWSE_REQUEST: t("Ordner und Suchbegriff prüfen.", "Check the folder and search term.")
    }));
    let revision = 0, room = null, library = null, releaseAlbum = null;
    let monitoring = null;
    function clearResults() {
      releaseAlbum?.();
      releaseAlbum = null;
      results.replaceChildren();
    }
    function reset() {
      revision++;
      monitoring?.abort();
      monitoring = null;
      results.inert = false;
      library = null;
      room = target();
      watch.disabled = root.disabled = !room;
      note.textContent = room ? "" : t("Oben ein Radio auswählen.", "Select a radio above.");
      clearResults();
    }
    const visible = () => active() && details.open && details.isConnected && view?.classList.contains("is-active");
    async function read({trail = [], start = 1, filter = null, query = "", previous = [], origin = null,
                         selected = library, resolveAlbum = false} = {}) {
      if (!room || room !== target() || !visible() || root.disabled) return;
      const request = ++revision;
      const valid = () => request === revision && room === target() && visible();
      watch.disabled = root.disabled = true;
      clearResults();
      note.textContent = t("Katalog wird gelesen…", "Reading catalog…");
      try {
        // Labels are for display only. Return only keys from this live radio,
        // never item names, URLs, or keys from offline files.
        const path = trail.map(({start, key, albumQuery}) => albumQuery
          ? {start, key, album_query:albumQuery} : {start, key});
        const body = {confirm:true, path, start, filter, query};
        if (resolveAlbum) body.resolve_album = true;
        if (selected) body.library_key = selected;
        const page = await api.postJson("/api/lab/native-media/" + encodeURIComponent(room) + "/browse",
          body);
        if (!valid()) return;
        const choose = page?.kind === "libraries" && !trail.length && !selected;
        const album = resolveAlbum || trail.at(-1)?.kind === "album";
        const keys = page?.library_keys ?? [];
        if ((!choose && page?.kind !== (album ? "album" : filter ? "search" : "navigate")) ||
            !Array.isArray(page.items) || page.items.length > (album ? 100 : 20) ||
            !Number.isSafeInteger(page.total) || page.total < 0 ||
            !Array.isArray(keys) || keys.length > 32 || keys.some(k => !/^[a-f0-9]{64}$/.test(k)) ||
            (choose && keys.length < 2) || (selected && page.library_key !== selected) ||
            (!choose && keys.length && !keys.includes(page.library_key))) throw new Error();
        library = page.library_key || null;
        const action = (label, id, callback) => {
          const button = node("button", label, id);
          button.addEventListener("click", () => { if (valid() && button.isConnected) callback(); });
          return button;
        };
        if (keys.length > 1) {
          const choices = node("div", "", "nm-libraries");
          keys.forEach((key, index) => {
            const button = action(t("Bibliothek ", "Library ") + (index + 1), "",
              () => read({selected:key}));
            if (key === library) button.setAttribute("aria-current", "true");
            choices.append(button);
          });
          results.append(choices);
          if (choose) {
            note.textContent = t("Bereite Bibliothek auswählen. Kontonamen bleiben verborgen.",
              "Choose a ready library. Account names are hidden.");
            return;
          }
        }
        const folder = trail.map(entry => entry.name).join(" › ") || t("Startordner", "Root");
        results.append(node("strong", folder, "nm-folder"));
        if (filter) {
          results.append(node("p", t("Suchergebnisse für: ", "Results for: ") + query),
            action(t("Ordner neu laden", "Reload folder"), "nm-exit-search",
              () => read({trail, ...origin})));
        } else if (trail.length) {
          const parent = trail[trail.length - 1];
          results.append(" ", action(t("Eine Ebene höher", "Parent folder"), "nm-up",
            () => read({trail:trail.slice(0, -1), start:parent.start, previous:parent.previous,
              filter:parent.filter, query:parent.albumQuery, origin:parent.origin})));
        }
        if (trail.length && page.search_supported === true) {
          const term = node("input", "", "nm-term"), field = node("select", "", "nm-filter");
          Object.assign(term, {type:"search", autocomplete:"off", maxLength:80, value:query});
          field.add(new Option(t("Titel", "Track"), "track"));
          field.add(new Option(t("Interpret", "Artist"), "artist"));
          field.add(new Option("Album", "album"));
          field.value = filter || "track";
          const type = node("label", t("Suchen nach ", "Search by "));
          const label = node("label", t("Suchbegriff ", "Search term "));
          label.append(term);
          type.append(field);
          const submit = action(t("Im Ordner suchen", "Search folder"), "nm-submit", () => {
            const value = term.value.trim();
            if (value && value.length <= 80) read({trail, query:value, filter:field.value, origin:origin || {start, previous}});
          });
          const validate = () => { submit.disabled = !term.value.trim() || term.value.length > 80; };
          term.addEventListener("input", validate);
          validate();
          results.append(type, label, submit);
        }
        const list = node("ol");
        list.start = start;
        for (const entry of page.items) {
          if (album && entry.kind === "playall") continue;
          const limit = restriction(t, entry.availability);
          const row = node("li", [entry.name, entry.artist, entry.album, limit].filter(Boolean).join(" · "));
          const openAlbum = entry.kind === "album" && (!filter || filter === "album");
          if (!album && !limit && (openAlbum || (!filter && entry.kind === "dir"))) {
            if (trail.length >= 4) row.append(t(" · Maximale Tiefe erreicht", " · Depth limit reached"));
            else if (typeof entry.folder_key === "string" && /^[a-f0-9]{64}$/.test(entry.folder_key)) {
              const open = action(openAlbum ? t("Album öffnen", "Open album") : t("Öffnen", "Open"), "", () =>
                read({trail:[...trail, {name:entry.name, key:entry.folder_key, kind:entry.kind, start, previous,
                  filter, albumQuery:query, origin}]}));
              open.setAttribute("aria-label", open.textContent + ": " + entry.name);
              row.append(" ", open);
            } else row.append(t(" · Ordner nicht verfügbar", " · Folder unavailable"));
          }
          list.append(row);
        }
        results.append(list);
        if (album) {
          note.textContent = list.childElementCount + t(" Einträge", " entries") +
            (page.album?.play_all_reported ? t(" · „Alle abspielen“ im Katalog", " · Play All listed in catalog") : "");
          releaseAlbum = localAlbum(t, results, page, valid);
          nativeAlbum(t, results, page, room, path, valid, releaseAlbum);
          return;
        }
        if (trail.length && !filter && start === 1 && page.total <= 100 && page.items.length &&
            page.items.every(item => ["track", "playall"].includes(item.kind))) {
          results.append(action(t("Ordner als Album prüfen", "Check folder as an album"), "nm-folder-album",
            () => read({trail, resolveAlbum:true})));
        }
        const pageRequest = {trail, filter, query, origin};
        if (previous.length) {
          results.append(action(t("Vorige Seite", "Previous page"), "nm-prev", () =>
            read({...pageRequest, start:previous[previous.length-1], previous:previous.slice(0, -1)})));
        }
        if (Number.isSafeInteger(page.next_start) && page.next_start > start && page.next_start <= page.total) {
          results.append(action(t("Nächste Seite", "Next page"), "nm-next", () =>
            read({...pageRequest, start:page.next_start, previous:[...previous, start]})));
        }
        note.textContent = page.items.length
          ? start + "–" + (start + page.items.length - 1) + t(" von ", " of ") + page.total
          : t("Keine Einträge zurückgemeldet.", "No entries returned.");
      } catch (e) {
        if (!valid()) return;
        clearResults();
        const fallback = e.status === 409 ? "LIBRARY_UNAVAILABLE" : e.status === 422 ? "INVALID_BROWSE_REQUEST" : "BROWSE_UNAVAILABLE";
        note.textContent = errors.get(e.code) || errors.get(fallback);
      } finally {
        if (request === revision) watch.disabled = root.disabled = !target();
      }
    }
    root.addEventListener("click", () => read({selected:null}));
    watch.addEventListener("click", async () => {
      if (!room || room !== target() || !visible() || watch.disabled || document.hidden) return;
      const owner = room, epoch = revision;
      const poll = monitoring = new AbortController();
      results.inert = true;
      const valid = () => monitoring === poll && epoch === revision && owner === target() && visible() && !document.hidden;
      const publish = (topics, incomplete) => window.dispatchEvent(new CustomEvent("basswiesn:radio-change",
        {detail:{deviceId:owner,topics,incomplete}}));
      watch.disabled = root.disabled = true;
      note.textContent = t("Warte auf Änderung …", "Waiting for a change …");
      try {
        const data = await api.postJson("/api/lab/radio-watch/" + encodeURIComponent(owner) + "/sample",
          {confirm:true,purpose:"library"}, {signal:poll.signal});
        if (!valid()) return;
        const topics = data?.hints;
        if (!Array.isArray(topics) || !topics.every(k => typeof k === "string")) throw new Error();
        // A disconnect or frame limit can hide further changes. Discard
        // cached handles even when the last frame contained no library hint.
        const incomplete = data.reception !== "WINDOW" ||
          topics.some(k => ["connection","radio_error","critical"].includes(k));
        const reload = topics.some(k => k === "catalog" || k === "library") &&
          !topics.some(k => ["accounts","services","sources"].includes(k));
        if (topics.length || incomplete) publish(topics, incomplete);
        if (topics.includes("critical")) {
          note.textContent = t("Systemmeldung. Zuerst Radio prüfen.", "System alert. Check radio first.");
        } else if (!incomplete && reload && owner === target() && visible() && !document.hidden) {
          // The local change consumer invalidates old folder/album handles
          // synchronously. No background subscription or automatic recurrence.
          await read({selected:null});
        } else if (valid()) {
          note.textContent = t("Keine Bibliotheksänderung beobachtet.", "No library change observed.");
        }
      } catch {
        if (valid()) publish([], true);
      } finally {
        if (monitoring === poll) {
          results.inert = false;
          monitoring = null;
          if (epoch === revision) watch.disabled = root.disabled = !target();
        }
      }
    });
    clear.addEventListener("click", reset);
    details.addEventListener("toggle", () => { if (!details.open) reset(); });
    details.append(node("summary", t("Musikbibliothek am Radio durchsuchen", "Browse the radio’s music library")),
      node("p", t("Jeder Abruf liest das gewählte Radio. Nur der bestätigte Albumstart oder Stopp ändert die Wiedergabe.",
        "Each request reads the selected radio. Only a confirmed album start or stop changes playback.")),
      root, watch, clear, note, results);
    function invalidate(topics, incomplete) {
      if (!visible()) return;
      if (incomplete) {
        reset();
        note.textContent = t("Beobachtung unvollständig. Bitte den Startordner neu laden.",
          "Observation incomplete. Reload the root folder.");
      } else if (topics.some(k => ["library","catalog","sources","services","accounts"].includes(k))) {
        reset();
        note.textContent = t("Änderung gemeldet. Bei Bedarf Startordner neu laden.",
          "Change reported. Reload the root folder when needed.");
      } else if (topics.some(k => ["group","zone","critical"].includes(k))) {
        reset();
        note.textContent = t("Radiozustand geändert. Album bitte neu prüfen.", "Radio state changed. Recheck the album.");
      }
    }
    return {details, reset, invalidate};
  }
  function localLibrary(t) {
    const details = node("details", "", "nm-library");
    const query = node("input", "", "nm-query");
    Object.assign(query, {type:"search", maxLength:120, autocomplete:"off"});
    const label = node("label", t("Titel, Interpret, Album ", "Track, artist, album "));
    label.append(query);
    const only = node("input", "", "nm-starred");
    only.type = "checkbox";
    const favorites = node("label", t("Nur lokale Favoriten", "Only local favorites"));
    favorites.prepend(only);
    const search = node("button", t("Index durchsuchen", "Search index"), "nm-lookup");
    const list = node("ul"), note = node("p");
    note.setAttribute("role", "status");
    const next = node("button", t("Nächste Seite", "Next page"));
    next.hidden = true;
    let after = 0, pending = false;
    const base = "/api/lab/native-media/library";
    function clear() {
      list.replaceChildren();
      next.hidden = true;
      note.textContent = "";
      after = 0;
    }
    async function run(task) {
      if (pending || !active() || !details.isConnected || !details.open) return;
      pending = true;
      for (const field of details.querySelectorAll("input,button")) field.disabled = true;
      note.textContent = t("Bitte warten…", "Please wait…");
      try {
        await task();
      } catch (e) {
        clear();
        note.textContent = e.code === "MEDIA_DISABLED"
          ? t("Die lokale Bibliothek ist deaktiviert.", "The local library is disabled.")
          : t("Stand nicht bestätigt. Bitte den Index erneut durchsuchen.", "State unconfirmed. Search the index again.");
      } finally {
        pending = false;
        for (const field of details.querySelectorAll("input,button")) field.disabled = false;
      }
    }
    function row(track) {
      const item = node("li", [track.title, track.artist, track.album, "#" + track.id].filter(Boolean).join(" · "));
      const toggle = node("button");
      function labelToggle() {
        toggle.textContent = track.favorite ? t("Favorit entfernen", "Remove favorite") : t("Als Favorit speichern", "Add favorite");
        toggle.setAttribute("aria-label", toggle.textContent + ": " + track.title + " #" + track.id);
      }
      labelToggle();
      toggle.addEventListener("click", () => run(async () => {
        if (!item.isConnected) return;
        const updated = await api.postJson(base + "/" + track.id + "/favorite", {
          revision:track.revision, favorite:!track.favorite,
        });
        if (updated.id !== track.id || updated.favorite !== !track.favorite) throw new Error();
        track = updated;
        labelToggle();
        if (only.checked && !track.favorite) { item.remove(); search.focus(); }
        note.textContent = track.favorite ? t("Lokal gespeichert.", "Saved locally.") : t("Lokal entfernt.", "Removed locally.");
      }));
      item.append(" ", toggle);
      return item;
    }
    function lookup(cursor) {
      return run(async () => {
        clear();
        const result = await api.postJson(base, {query:query.value, favorites_only:only.checked, after:cursor});
        for (const track of result.items) {
          list.append(row(track));
          after = track.id;
        }
        next.hidden = !result.has_more;
        note.textContent = after ? t("Auf dieser Seite: ", "On this page: ") + list.childElementCount
          : t("Keine Treffer im Index.", "No matching indexed tracks.");
      });
    }
    query.addEventListener("input", clear);
    only.addEventListener("change", clear);
    search.addEventListener("click", () => lookup(0));
    next.addEventListener("click", () => lookup(after));
    details.append(node("summary", t("Eigene Bibliothek und Favoriten", "Local library and favorites")),
      node("p", t("Nur bereits erfasste Titel. Favoriten werden in BASSWIESN gespeichert, nicht am Radio oder beim Musikdienst.",
        "Indexed tracks only. Favorites are saved in BASSWIESN, not on the radio or at the provider.")),
      label, favorites, search, note, list, next);
    return {details, find(title) {
      if (pending) return;
      details.open = true;
      only.checked = false;
      query.value = title;
      lookup(0);
    }};
  }
  let resetTarget, resetLive, invalidate;
  window.addEventListener("basswiesn:radio-change", ({detail}) => {
    if (detail?.deviceId === target() && Array.isArray(detail?.topics)) invalidate?.(detail.topics, detail.incomplete);
  });
  function build() {
    resetLive?.();
    const de = language() === "de";
    const t = (german, english) => de ? german : english;
    panel.lang = t("de", "en");
    const library = localLibrary(t);
    const inspect = node("button", t("Quelle und Favoritenstatus lesen", "Read sources and favorite status"), "nm-inspect");
    const output = node("div", "", "nm-live");
    output.setAttribute("role", "status");
    const messages = {
      favoriteEnabled: t("Favoritenfunktion gemeldet", "Favorite control reported"),
      isFavorite: t("Als Favorit markiert", "Marked as a favorite"),
      rateEnabled: t("Bewertungen möglich", "Rating enabled"),
      library: t("Keine Bibliotheksquelle gemeldet.", "No library source reported."),
      UP: t("Positiv bewertet", "Thumbs up"), DOWN: t("Negativ bewertet", "Thumbs down"),
      NONE: t("Keine Bewertung", "Not rated"),
      IDENTITY_MISMATCH: t("Gerätekennung stimmt nicht.", "Device identity mismatch."),
      RADIO_BUSY: t("Radio wird bereits geprüft.", "Radio check already in progress."),
      TIMEOUT: t("Zeitüberschreitung", "Timed out")
    };
    const live = radioLibrary(t, messages);
    resetLive = live.reset;
    const unavailable = t("Keine verlässliche Antwort.", "No reliable response.");
    let revision = 0, selectedRoom = null;
    invalidate = (topics, incomplete) => {
      const interrupted = incomplete || topics.some(k => ["connection","radio_error","critical"].includes(k));
      live.invalidate(topics, interrupted);
      if (!interrupted && !topics.some(k => ["library","catalog","sources","services","accounts","playback"].includes(k))) return;
      revision++;
      inspect.disabled = !target();
      output.replaceChildren();
    };
    resetTarget = () => {
      const current = target();
      if (current === selectedRoom) return;
      selectedRoom = current;
      revision++;
      resetLive();
      inspect.disabled = !current;
      output.replaceChildren();
    };
    resetTarget();
    inspect.addEventListener("click", async () => {
      const id = target();
      if (!id || !active() || inspect.disabled || !inspect.isConnected) return;
      const request = ++revision;
      const valid = () => request === revision && id === target() && active() && inspect.isConnected;
      inspect.disabled = true;
      output.textContent = t("Lese Radio…", "Reading radio…");
      try {
        const report = await api.postJson("/api/lab/firmware/" + encodeURIComponent(id) + "/media", {confirm:true});
        if (!valid()) return;
        if (report.status !== "OBSERVED") { output.textContent = messages[report.status] || unavailable; return; }
        output.replaceChildren();
        let feedback = false;
        for (const {topic, state, values} of report.readings) {
          if (topic === "selection" && state === "UNAVAILABLE") {
            feedback = true;
            output.append(node("p", t("Wiedergabestatus, Favoriten und Bewertung nicht verfügbar.",
              "Playback status, favorites and rating unavailable.")));
          } else if (topic === "selection") {
            output.append(node("strong", [values.stationName, values.artist, values.track, values.album].filter(Boolean).join(" · ")));
            if (values.track) {
              const find = node("button", t("Titel im lokalen Index suchen", "Find track in local index"), "nm-match");
              find.addEventListener("click", () => { if (valid()) library.find(values.track); });
              output.append(" ", find);
            }
          } else if (Number.isInteger(values.listed)) {
            const unknown = values.unknown ? t(" · Unbekannt: ", " · Unknown: ") + values.unknown : "";
            output.append(node("p", topic + ": " + values.ready + "/" + values.listed + t(" bereit", " ready") + unknown));
          } else if (topic === "routes") {
            const paths = Object.keys(values).map(name => "/" + name);
            output.append(node("p", paths.length
              ? t("Nur angekündigt, nicht ausgeführt: ", "Advertised only, not invoked: ") + paths.join(", ")
              : t("Medienfunktionen nicht bestätigt.", "Media features unconfirmed.")));
          } else {
            if (topic !== "library") feedback = true;
            output.append(node("p", messages[values.rating || topic] || unavailable));
          }
        }
        if (!feedback) output.append(node("p", t("Favoriten und Bewertung nicht gemeldet.", "Favorite and rating information not reported.")));
      } catch (e) {
        if (valid()) output.textContent = messages[e.code] || unavailable;
      } finally {
        if (valid()) inspect.disabled = false;
      }
    });

    const details = node("details", "", "nm-catalog");
    const file = node("input", "", "nm-file");
    file.type = "file";
    file.accept = ".xml";
    const label = node("label", t("Bereinigte XML-Datei ", "Sanitized XML file "));
    label.append(file);
    const load = node("button", t("In BASSWIESN auswerten", "Analyze in BASSWIESN"), "nm-load");
    const clear = node("button", t("Verwerfen", "Clear"), "nm-clear");
    const status = node("p", "", "nm-status"), view = node("div", "", "nm-results");
    status.setAttribute("role", "status");
    function show(page) {
      const query = node("input", "", "nm-search");
      query.type = "search";
      const find = node("label", t("Titel, Interpret, Album ", "Track, artist, album "));
      find.append(query);
      const filter = node("input");
      filter.type = "checkbox";
      const only = node("label", t("Nur gemerkte Einträge ", "Only bookmarks "));
      only.prepend(filter);
      const list = node("ol"), marked = new Set();
      const normalize = s => s.normalize("NFC").toLowerCase();
      function render() {
        const term = normalize(query.value.trim());
        list.replaceChildren();
        for (const row of page.items) {
          const title = [row.name, row.artist, row.album].filter(Boolean).join(" · ");
          if (!normalize(title).includes(term) || (filter.checked && !marked.has(row))) continue;
          const item = node("li", [title, row.kind, restriction(t, row.availability)].filter(Boolean).join(" · "));
          const mark = node("button", t("Merken", "Bookmark"));
          mark.setAttribute("aria-label", mark.textContent + ": " + title);
          mark.setAttribute("aria-pressed", String(marked.has(row)));
          if (marked.has(row)) mark.textContent = t("Gemerkt", "Bookmarked");
          mark.addEventListener("click", () => {
            if (marked.has(row)) marked.delete(row); else marked.add(row);
            if (filter.checked) { render(); filter.focus(); return; }
            mark.textContent = marked.has(row) ? t("Gemerkt", "Bookmarked") : t("Merken", "Bookmark");
            mark.setAttribute("aria-pressed", String(marked.has(row)));
          });
          item.append(" ", mark);
          list.append(item);
        }
        status.textContent = page.kind + " · " + t("Treffer: ", "Matches: ") + list.childElementCount +
          "/" + page.items.length + t(" · Gesamt gemeldet: ", " · Reported total: ") + page.total;
      }
      query.addEventListener("input", render);
      filter.addEventListener("change", render);
      view.replaceChildren(find, only, list);
      render();
    }
    let version = 0;
    function discard() {
      version++;
      load.disabled = !file.files.length;
      view.replaceChildren();
      status.textContent = "";
    }
    discard();
    file.addEventListener("change", discard);
    clear.addEventListener("click", () => { file.value = ""; discard(); });
    load.addEventListener("click", async () => {
      const selected = file.files[0];
      if (!selected || !active() || load.disabled || !load.isConnected) return;
      const request = ++version;
      const valid = () => request === version && active() && load.isConnected;
      load.disabled = true;
      view.replaceChildren();
      status.textContent = t("Datei wird gelesen…", "Reading file…");
      try {
        if (selected.size > 65536) throw new Error();
        const xml = new TextDecoder("utf-8", {fatal:true}).decode(await selected.arrayBuffer());
        if (!valid()) return;
        const page = await api.postJson("/api/lab/native-media/catalog", {xml});
        if (valid()) show(page);
      } catch {
        if (valid()) status.textContent = t("Keine gültige Katalogseite (UTF-8, max. 64 KiB, 250 Einträge).",
          "Invalid catalog page (UTF-8, max 64 KiB, 250 entries).");
      } finally {
        if (valid()) load.disabled = false;
      }
    });
    details.append(node("summary", t("Gespeicherte Katalogseite durchsuchen", "Search a saved catalog page")),
      node("p", t("Entferne private Daten aus dem gespeicherten Katalog oder Suchergebnis, bevor du es an BASSWIESN sendest. Das Radio wird nicht abgefragt. Markierungen gelten nur für diese Ansicht.",
        "Remove private details from the saved catalog or search results before sending them to BASSWIESN. The radio is not contacted. Bookmarks last for this view only.")),
      label, load, clear, status, view);
    panel.replaceChildren(node("h3", t("Radiobibliothek · LAB", "Radio library · LAB")),
      node("p", t("Radio oben im Inspektor auswählen. Die Auswahl allein startet keine Wiedergabe.",
        "Choose a radio in the inspector above. Selecting it does not start playback.")), inspect, output, live.details, library.details, details);
  }
  inspector.addEventListener("change", e => { if (e.target.id === "fw-target") resetTarget(); });
  new MutationObserver(changes => {
    if (changes.some(e => e.target === inspector || e.target.id === "fw-target")) resetTarget();
  }).observe(inspector, {childList:true, subtree:true});
  // Settings refreshes reassign lang and update unrelated body classes. Do
  // not detach active controls or discard loaded results on those no-ops.
  new MutationObserver(() => {
    if (language() !== panel.lang) build();
  }).observe(document.documentElement,{attributeFilter:["lang"]});
  let wasLab = active();
  if (view) new MutationObserver(() => {
    if (!view.classList.contains("is-active")) resetLive();
  }).observe(view, {attributeFilter:["class"]});
  new MutationObserver(() => {
    const isLab = active();
    if (wasLab && !isLab) build();
    wasLab = isLab;
  }).observe(document.body,{attributeFilter:["class"]});
  window.addEventListener("pagehide",build);
  document.addEventListener("visibilitychange", () => { if (document.hidden) resetLive(); });
  build();
})();

// Browser presentation of an explicit player observation, not a radio screenshot.
const dashboards = new WeakMap();
const conditionsFor = t => ({
  clear:t("Klar", "Clear"), cloudy:t("Bewölkt", "Cloudy"), rain:t("Regen", "Rain"),
  snow:t("Schnee", "Snow"), fog:t("Nebel", "Fog"), storm:t("Gewitter", "Thunderstorm"),
  wind:t("Wind", "Wind"), unknown:t("Keine Angabe", "Not specified")
});

function line(parent, tag, text) {
  const el = document.createElement(tag);
  el.textContent = text;
  parent.append(el);
}

export function updateDisplay(element, observation) {
  const dash = dashboards.get(element);
  if (!dash || !dash.display || dash.signal.aborted) return;
  const {id, display, t} = dash;
  display.replaceChildren();
  if (!observation || observation.device_id !== id || observation.radio_write !== false ||
      !Number.isSafeInteger(observation.observed_at) || observation.observed_at <= 0 ||
      observation.observed_at > 9999999999) {
    line(display, "small", t("Für die Ansicht zuerst das Radio lesen.", "Read the radio to populate this view."));
    return;
  }
  const clean = value => typeof value === "string" ? value.trim().slice(0,256) : "";
  const source = clean(observation.source);
  if (source === "STANDBY") {
    line(display, "strong", "Standby");
  } else {
    const station = clean(observation.station) || source;
    const artist = clean(observation.artist), title = clean(observation.title);
    line(display, "strong", station || "—");
    if (observation.playing === true) {
      const track = !artist && title.toLowerCase() === station.toLowerCase() ? "" : title;
      if (artist || track) line(display, "p", [artist, track].filter(Boolean).join(" · "));
    } else {
      line(display, "p", clean(observation.status) || t("Unbekannt", "Unknown"));
    }
  }
  const sampled = new Date(observation.observed_at * 1000);
  line(display, "small", t("Letzte Abfrage (UTC): ", "Last sample (UTC): ") +
    sampled.toISOString().slice(0,19).replace("T", " "));
}

function wallClock(state) {
  const data = state.current;
  if (!data) return;
  const now = state.now(), sample = data.weather;
  state.clock.textContent = state.format.format(now) + " · " + data.timezone;
  if (!sample) return;
  if (now >= sample.expires_at * 1000) {
    state.weather.textContent = state.t("Beobachtung abgelaufen.", "Observation expired.");
    state.clear.hidden = true;
    data.weather = null;
    return;
  }
  const temperature = new Intl.NumberFormat(document.documentElement.lang || "en",
    {maximumFractionDigits:1}).format(sample.temperature_c);
  state.weather.textContent = temperature + " °C · " + state.conditions[sample.condition] +
    state.t(" · Beobachtet: ", " · Observed: ") + state.format.format(sample.observed_at * 1000);
}

function accept(state, data) {
  if (!Number.isSafeInteger(data?.server_ms) || data.server_ms < 1 || typeof data.timezone !== "string" ||
      data.radio_contacted !== false || data.external_request !== false) throw Error();
  const enabled = data.weather_enabled === true && Number.isSafeInteger(data.revision);
  const w = data.weather;
  if (w && (!enabled || w.source !== "LOCAL_OBSERVATION" || !Object.hasOwn(state.conditions, w.condition) ||
      !Number.isFinite(w.temperature_c) || !Number.isSafeInteger(w.observed_at) ||
      w.observed_at * 1000 > data.server_ms || w.expires_at !== w.observed_at + 3600)) throw Error();
  state.format = new Intl.DateTimeFormat(document.documentElement.lang || "en", {
    timeZone:data.timezone, dateStyle:"medium", timeStyle:"medium"
  });
  const start = performance.now();
  state.origin = Date.now() - start;
  state.now = () => data.server_ms + (performance.now() - start);
  state.current = data;
  state.form.hidden = !enabled;
  state.clear.hidden = !enabled || !w;
  state.weather.textContent = enabled ? state.t("Keine aktuelle Beobachtung.", "No current observation.")
    : state.t("Lokales Wetter erfordert eine Admin-Anmeldung.", "Local weather requires administrator sign-in.");
  wallClock(state);
}

export async function renderEnvironment({id, rooms, t, signal, api}, element) {
  if (signal.aborted) return;
  const model = rooms.find(room => room.device_id === id)?.model?.trim();
  const display = Boolean(id && /^SoundTouch\s*(20|30|Portable)(?:\s+Series\s+(?:I{1,3}|[123]))?$/i.test(model));
  element.innerHTML = `<h4>${t("Uhr & Wetter", "Clock & weather")}</h4>
    <strong data-clock></strong>
    <small>${t("Serverzeit · nur im Browser. Keine Änderung am Radio.", "Server time · browser only. No radio changes.")}</small>
    ${display ? `<div data-room-display></div><small>${t("Aus den Playerdaten, kein Abbild des Displays.",
      "From player data, not a screen capture.")}</small>` : ""}
    <p data-weather></p>
    <form hidden>
      <details>
        <summary>${t("Lokale Beobachtung eintragen", "Enter a local observation")}</summary>
        <p>${t("Eine Stunde ab Beobachtung für angemeldete Nutzer sichtbar. Kein Standort, kein Wetterdienst.",
          "Visible to signed-in users for one hour from observation. No location or weather service.")}</p>
        <label>${t("Temperatur (°C)","Temperature (°C)")}<input type="number" min="-90" max="60" step="0.1" name="temperature" required></label>
        <label>${t("Wetterlage","Conditions")}<select name="condition"></select></label>
        <label>${t("Vor wie vielen Minuten?","Minutes ago")}<input type="number" min="0" max="59" name="age" value="0" required></label>
        <button type="submit" class="command">${t("Speichern","Save")}</button>
        <button type="button" class="command" hidden data-discard>${t("Abbrechen","Cancel")}</button>
      </details>
    </form>
    <div class="tools-row"><button type="button" class="command" data-refresh-weather>${t("Uhr & Wetter laden","Reload clock & weather")}</button>
    <button type="button" hidden class="command" data-clear-weather>${t("Wetter löschen","Clear weather")}</button></div>
    <p data-status role="status"></p>`;
  const get = selector => element.querySelector(selector);
  const form = get("form"), clear = get("[data-clear-weather]"), reload = get("[data-refresh-weather]");
  const status = get("[data-status]");
  const discard = get("[data-discard]"), save = form.querySelector("[type=submit]");
  const state = {id, t, signal, conditions:conditionsFor(t), display:get("[data-room-display]"), clock:get("[data-clock]"),
    weather:get("[data-weather]"), clear, form};
  dashboards.set(element, state);
  updateDisplay(element, null);
  for (const [key, name] of Object.entries(state.conditions)) form.elements.condition.add(new Option(name, key));
  form.elements.condition.value = "unknown";
  const active = () => !signal.aborted && element.isConnected && dashboards.get(element) === state;
  const endpoint = "/api/lab/weather";
  let timer, draft, refreshPending = false;
  const changed = t("Wetterdaten haben sich geändert. Bitte neu laden.", "Weather changed. Reload the readings.");
  // A new server clock must never silently rebase a draft onto another user's revision.
  const conflict = () => draft != null && draft !== state.current?.revision;
  form.oninput = () => { draft ??= state.current?.revision; };
  function reset() {
    draft = undefined;
    form.reset();
    form.elements.condition.value = "unknown";
    discard.hidden = true;
  }
  discard.onclick = () => {
    reset();
    save.disabled = clear.disabled = false;
    status.textContent = "";
  };
  const shifted = origin => Math.abs(Date.now() - performance.now() - origin) > 2000;
  function invalidate() {
    clearTimeout(timer);
    state.current = null;
    state.clock.textContent = "—";
    state.weather.textContent = "";
    form.hidden = clear.hidden = true;
  }
  function resync(paused = false) {
    if (!active()) return;
    invalidate();
    // Let an in-flight write finish. Only a GET may follow a wake-up.
    if (reload.disabled) refreshPending = true;
    else if (!paused && !document.hidden) void load();
  }
  function tick() {
    if (!active() || !state.current || document.hidden) return;
    if (shifted(state.origin)) return resync();
    wallClock(state);
    timer = setTimeout(tick, 1010 - (state.now() % 1000));
  }
  async function load(action = "read") {
    if (!active() || reload.disabled || document.hidden) return;
    const read = action === "read", remove = action === "clear";
    if (!read && (!state.current?.weather_enabled || form.hidden || conflict())) return;
    if (remove && !confirm(t("Lokalen Wetterwert löschen?", "Clear the local weather reading?"))) return;
    if (!read && shifted(state.origin)) return resync();
    const origin = Date.now() - performance.now();
    const body = read ? null : {revision:state.current.revision};
    if (!read && !remove) {
      if (!form.reportValidity()) return;
      Object.assign(body, {temperature_c:form.elements.temperature.valueAsNumber,
        condition:form.elements.condition.value,
        observed_at:Math.floor(state.now()/1000) - 60 * form.elements.age.valueAsNumber});
    }
    reload.disabled = clear.disabled = save.disabled = form.inert = true;
    status.textContent = t("Bitte warten …", "Please wait…");
    try {
      const data = read ? await api.getJson(endpoint, {signal})
        : await api.postJson(endpoint + (remove ? "/clear" : ""), body, {signal});
      if (!active()) return;
      if (refreshPending || document.hidden || shifted(origin)) return resync();
      accept(state, data);
      clearTimeout(timer);
      tick();
      if (!read && (data.revision !== body.revision + 1 ||
          (remove ? data.weather != null : data.weather?.observed_at !== body.observed_at ||
          data.weather?.temperature_c !== body.temperature_c || data.weather?.condition !== body.condition))) {
        throw Error();
      }
      if (!read) reset();
      discard.hidden = !conflict();
      status.textContent = conflict() && data.weather_enabled
        ? t("Wetterdaten geändert. Mit „Abbrechen“ den Entwurf verwerfen.",
          "Weather changed. Cancel to discard your draft.")
        : read ? "" : t("Änderung bestätigt.", "Change confirmed.");
    } catch (error) {
      if (!active()) return;
      invalidate();
      status.textContent = error?.status === 409 ? changed
        : t("Uhr und Wetter nicht bestätigt. Bitte neu laden.", "Clock and weather unconfirmed. Please reload.");
    } finally {
      reload.disabled = form.inert = false;
      save.disabled = clear.disabled = conflict();
      if (refreshPending) {
        refreshPending = false;
        if (active() && !document.hidden) void load();
      }
    }
  }
  form.onsubmit = e => { e.preventDefault(); if (e.isTrusted) void load("record"); };
  clear.onclick = e => { if (e.isTrusted) void load("clear"); };
  reload.onclick = () => void load();
  // A page restored from the browser cache can emit both foreground events.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden || !reload.disabled) resync();
  }, {signal});
  window.addEventListener("pagehide", () => resync(true), {signal});
  window.addEventListener("pageshow", e => {
    if (e.persisted && !document.hidden && !reload.disabled) resync();
  }, {signal});
  signal.addEventListener("abort", () => { clearTimeout(timer); dashboards.delete(element); }, {once:true});
  await load();
}

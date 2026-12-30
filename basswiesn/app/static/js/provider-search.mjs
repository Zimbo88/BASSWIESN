// Only catalog order is durable. A previous search cannot consent to a new
// request outside the local index, even if the user reopens the same tab.
const storageKey = "basswiesn.catalog-order.v1";
const sources = ["local_stations", "index", "music_assistant"];
const api = window.BasswiesnApi;
const root = document.querySelector("#provider-search");
const lang = () => /^de\b/i.test(document.documentElement.lang) ? "de" : "en";
const t = (de, en) => lang() === "de" ? de : en;

function orderedSources() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey));
    if (Array.isArray(saved) && saved.length === sources.length && sources.every(id => saved.includes(id))) return saved;
  } catch { /* Storage is optional in private browsing. */ }
  return [...sources];
}

function el(tag, text = "", cls = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = cls;
  return node;
}

function failure(error) {
  if ([401, 403].includes(error.status)) return t("Admin-Anmeldung erforderlich.", "Admin login required.");
  if (error.code === "MEDIA_DISABLED") return t("Lokaler Medienindex deaktiviert.", "Local media index disabled.");
  if (error.status === 429) return t("Bitte später erneut suchen.", "Try searching again later.");
  return t("Keine bestätigte Antwort.", "No confirmed response.");
}

function renderPage(target, id, page) {
  if (!Array.isArray(page?.items)) throw Error();
  const list = el("ul");
  const clean = value => typeof value === "string" ? value.trim().slice(0, 180) : "";
  const types = {
    track:t("Titel", "Track"), album:"Album", artist:t("Interpret", "Artist"),
    playlist:t("Wiedergabeliste", "Playlist"), radio:t("Sender", "Radio"),
  };
  for (const item of page.items.slice(0, 25)) {
    const local = id === "index";
    if (!local && item.provider_id !== id) throw Error();
    const title = clean(local ? item.title : item.name);
    if (!title) throw Error();
    const artists = local ? clean(item.artist) :
      (Array.isArray(item.artists) ? item.artists.slice(0, 4).map(clean).filter(Boolean).join(", ") : "");
    const type = clean(item.media_type).toLowerCase();
    const entry = el("li");
    const detail = [artists, clean(item.album), Object.hasOwn(types, type) ? types[type] : ""].filter(Boolean);
    entry.append(el("strong", title), detail.length ? " · " + detail.join(" · ") : "");
    list.append(entry);
  }
  target.replaceChildren(list.childElementCount ? list : el("p", t("Keine Treffer.", "No matches.")));
  if (page.has_more || page.truncated || page.items.length > 25) {
    target.append(el("small", t("Weitere Treffer möglich. Bitte Suche eingrenzen.", "More matches possible. Narrow the search.")));
  }
}

function mount() {
  root.lang = lang();
  const names = {local_stations:t("Sender", "Stations"), index:t("Eigene Medien", "Local media"), music_assistant:"Music Assistant"};
  const order = orderedSources();
  const box = el("details");
  const form = el("form", "", "settings-form");
  const controls = el("div", "", "event-list");
  const output = el("div", "", "event-list");
  const label = el("label", t("Titel, Interpret oder Sender", "Track, artist or station"));
  const input = el("input");
  input.type = "search";
  input.maxLength = 120;
  input.autocomplete = "off";
  input.id = label.htmlFor = "catalog-query";
  label.append(input);
  const search = el("button", t("Auswahl durchsuchen", "Search selected sources"), "command primary");
  search.type = "submit";
  const info = el("p");
  info.setAttribute("role", "status");
  form.append(label, controls, search, info);
  box.append(el("summary", t("Quellen wählen und sortieren", "Choose and order sources")),
    el("p", t("Nur die Reihenfolge bleibt auf diesem Gerät gespeichert. Music Assistant kann den Suchtext an eingerichtete Dienste weitergeben. Die Suche startet keine Wiedergabe.",
      "Only the order is saved on this device. Music Assistant may share your query with configured services. Search does not start playback.")),
    form, output);
  root.replaceChildren(el("h3", t("Gemeinsame Suche · LAB", "Catalog search · LAB")), box);
  const view = root.closest("#view-lab");
  const visible = () => box.open && !document.hidden && document.body.classList.contains("lab-mode")
    && view?.classList.contains("is-active");
  const selected = new Set();
  let catalog, request;
  const sync = () => {
    search.disabled = !input.value.trim() || !selected.size || Boolean(request);
  };
  const invalidate = () => {
    request?.abort();
    request = null;
    output.replaceChildren();
    sync();
  };
  const clear = () => {
    catalog?.abort();
    catalog = null;
    selected.clear();
    input.value = info.textContent = "";
    controls.replaceChildren();
    invalidate();
  };

  function draw(enabled) {
    controls.replaceChildren();
    order.forEach((id, i) => {
      const row = el("div", "", "source-choice");
      const field = el("label");
      const check = el("input");
      check.type = "checkbox";
      check.value = id;
      check.checked = selected.has(id);
      check.disabled = !enabled.has(id);
      check.onchange = () => {
        if (check.checked) selected.add(id);
        else selected.delete(id);
        invalidate();
      };
      field.append(check, names[id] + (check.disabled ? t(" · nicht verfügbar", " · unavailable") : ""));
      row.append(field);
      for (const step of [-1, 1]) {
        const move = el("button", step < 0 ? "↑" : "↓", "command");
        move.type = "button";
        move.disabled = !order[i + step];
        const direction = step < 0 ? t("nach oben", "move up") : t("nach unten", "move down");
        move.setAttribute("aria-label", names[id] + " · " + direction);
        move.onclick = () => {
          [order[i], order[i + step]] = [order[i + step], id];
          info.textContent = names[id] + " · " + (i + step + 1) + "/" + order.length;
          try { localStorage.setItem(storageKey, JSON.stringify(order)); }
          catch { info.textContent = t("Reihenfolge nur für diese Sitzung geändert.", "Order changed for this session only."); }
          // Move any existing results too, without issuing another search.
          for (const key of order) {
            const result = output.querySelector('[data-source="' + key + '"]');
            if (result) output.append(result);
          }
          draw(enabled);
          const buttons = controls.children[i + step].querySelectorAll("button");
          const next = buttons[step < 0 ? 0 : 1];
          (next.disabled ? buttons[step < 0 ? 1 : 0] : next).focus();
        };
        row.append(move);
      }
      controls.append(row);
    });
    sync();
  }

  async function load() {
    clear();
    if (!visible()) return;
    const active = catalog = new AbortController();
    const enabled = new Set(["index"]);
    info.textContent = t("Quellen werden geladen …", "Loading sources…");
    try {
      const {providers} = await api.getJson("/api/providers", {signal:active.signal});
      if (catalog !== active || !visible()) return;
      if (!Array.isArray(providers)) throw Error();
      for (const item of providers) {
        if (sources.includes(item?.provider_id) && item.enabled === true && item.capabilities?.search === true) {
          enabled.add(item.provider_id);
        }
      }
      info.textContent = "";
    } catch (e) {
      if (catalog !== active || !visible()) return;
      info.textContent = t("Anbieterliste: ", "Provider list: ") + failure(e);
    }
    for (const id of enabled) if (id !== "music_assistant") selected.add(id);
    draw(enabled);
  }

  async function searchOne(id, query, active) {
    const section = el("section");
    section.dataset.source = id;
    const status = el("div", t("Suche läuft …", "Searching…"));
    status.setAttribute("aria-live", "polite");
    section.append(el("h4", names[id]), status);
    output.append(section);
    try {
      const page = id === "index"
        ? await api.postJson("/api/lab/native-media/library", {query}, {signal:active.signal})
        : await api.postJson("/api/providers/" + id + "/search", {query, limit:25, offset:0}, {signal:active.signal});
      if (request === active && visible()) renderPage(status, id, page);
    } catch (e) {
      if (request === active && visible()) status.textContent = failure(e);
    }
  }

  input.oninput = invalidate;
  form.onsubmit = async event => {
    event.preventDefault();
    if (!visible() || search.disabled || request) return;
    const query = input.value.trim();
    if (!query) return;
    invalidate();
    const active = request = new AbortController();
    sync();
    await Promise.all(order.filter(id => selected.has(id)).map(id => searchOne(id, query, active)));
    if (request === active) {
      request = null;
      sync();
    }
  };
  const hide = () => {
    if (!visible() && box.open) { clear(); box.open = false; }
  };
  box.ontoggle = load;
  sync();
  return {clear, hide};
}

if (root && api) {
  let panel = mount();
  const observer = new MutationObserver(() => panel.hide());
  for (const node of [document.body, root.closest("#view-lab")])
    observer.observe(node, {attributes:true, attributeFilter:["class"]});
  new MutationObserver(() => {
    if (root.lang !== lang()) { panel.clear(); panel = mount(); }
  }).observe(document.documentElement, {attributes:true, attributeFilter:["lang"]});
  window.addEventListener("pagehide", () => { panel.clear(); root.querySelector("details").open = false; });
  document.addEventListener("visibilitychange", () => panel.hide());
}

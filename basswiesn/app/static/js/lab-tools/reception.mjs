// Keep whole Hz all the way to the backend; accept German and English keyboards.
export function frequencyHz(value) {
  const parsed = /^(\d{1,4})(?:[,.](\d{1,6}))?$/.exec(value.trim());
  if (!parsed) throw Error("SDR_INVALID_SIGNAL");
  return Number(parsed[1]) * 1000000 + Number((parsed[2] || "").padEnd(6, "0"));
}

export function signalFrom({mode, mhz, block, service, modulation}) {
  if (mode === "dab") {
    if (!/^(?:[5-9]|1[0-2])[A-D]$/.test(block) || !/^[0-9a-f]{4}$/i.test(service) || service === "0000")
      throw Error("SDR_INVALID_SIGNAL");
    return {mode, block, service_id: parseInt(service, 16)};
  }
  const hz = frequencyHz(mhz);
  if (mode === "fm" && hz >= 87500000 && hz <= 108000000 && hz % 100000 === 0) return {mode, hz};
  if (mode === "custom" && hz >= 24000000 && hz <= 1766000000 && ["am", "nfm", "wbfm"].includes(modulation)) {
    return {mode, hz, modulation};
  }
  throw Error("SDR_INVALID_SIGNAL");
}

function element(tag, text = "", cls = "") {
  const result = document.createElement(tag);
  result.className = cls;
  result.textContent = text;
  return result;
}

function button(text, cb) {
  const result = element("button", text, "command");
  result.type = "button";
  result.addEventListener("click", cb);
  return result;
}

function field(name, input) {
  const label = element("label", name);
  input.setAttribute("aria-label", name);
  label.append(input);
  return label;
}

function choice(options, selected) {
  const select = element("select");
  for (const [value, name] of options) {
    const option = element("option", name);
    option.value = value;
    option.selected = String(value) === String(selected);
    select.append(option);
  }
  return select;
}

const reasonsFor = t => ({
  TUNER_EXISTS: t("Platz oder Name bereits vergeben.", "Slot or name already in use."),
  TUNER_ASSIGNED: t("Entferne zuerst die zugehörigen Programme.", "Remove the associated programmes first."),
  PLAN_CHANGED: t("Empfangsplan geändert. Bitte neu laden.", "Plan changed. Please reload."),
  PLAN_UNREADABLE: t("Empfangsplan beschädigt. Keine Änderung möglich.", "Damaged reception plan. Changes blocked."),
  NAME_EXISTS: t("Sendername bereits vergeben.", "Station name already in use."),
  PROGRAMME_EXISTS: t("Programm bereits auf diesem Tuner gespeichert.", "Programme already saved on this tuner."),
  PROGRAMME_LIMIT: t("Alle 24 Plätze sind belegt.", "All 24 slots are occupied."),
  STATION_ASSIGNED: t("Der Audiostream ist bereits zugeordnet.", "This audio stream is already assigned."),
  STATION_CHANGED: t("Audioquelle geändert. Bitte neu laden.", "Audio source changed. Please reload."),
  DECODER_MISMATCH: t("Empfangsart und Decoder passen nicht zusammen.", "Mode and decoder do not match."),
});
const endpoint = "/api/lab/reception";
const stationLabel = (name, id) => name + " · #" + id;

function inventory(plan, t, save) {
  const list = element("section", "", "tools-card");
  list.append(element("h4", t("Gespeicherte Zuordnungen", "Saved assignments")));
  function remove(kind, id, label) {
    return button(t("Entfernen","Remove"), () => {
      if (confirm(t("Nur aus dem Empfangsplan entfernen?","Remove from the reception plan only?")+"\n"+label))
        save("remove",{kind,id});
    });
  }
  for (const tuner of plan.tuners) {
    const header = element("div","","tools-row");
    const entries = plan.programmes.filter(row => row.tuner === tuner.slot);
    header.append(element("strong", tuner.slot + " · " + tuner.name + " · " + tuner.decoder));
    if (!entries.length) header.append(remove("tuner",tuner.slot,tuner.name));
    list.append(header);
    for (const item of entries) {
      const {signal} = item;
      const carrier = signal.mode === "dab" ? "DAB+ " + signal.block + " / " +
        signal.service_id.toString(16).padStart(4,"0").toUpperCase() : item.mode.toUpperCase();
      const row = element("div","","tools-row");
      row.append(element("strong",item.name),element("span",carrier+" · "+item.hz/1e6+" MHz"));
      const link = item.mapping === "LINKED"
        ? t("Senderliste: ","Stations: ") + stationLabel(item.station_name,item.station_id)
        : item.mapping === "CHANGED" ? t("Zuordnung veraltet.", "Stale assignment.") + " #" + item.station_id : "";
      if (link) row.append(element("small",link));
      row.append(remove("programme",item.id,link ? item.name+"\n"+link : item.name));
      list.append(row);
    }
  }
  return list;
}

function tunerForm(plan, t, save) {
  const form = element("form", "", "tools-card");
  form.append(element("h4", t("Tuner eintragen", "Register tuner")));
  const free = [1,2,3,4].filter(slot => !plan.tuners.some(item => item.slot === slot));
  if (!free.length) {
    form.append(element("small", t("Alle vier Tunerplätze belegt.", "All four tuner slots assigned.")));
    return form;
  }
  const slot = choice(free.map(i => [i,String(i)]), free[0]);
  const decoder = choice([["rtl_fm","rtl_fm · FM / AM"],["welle_cli","welle-cli · DAB+"],
    ["external", t("Externer Decoder","External decoder")]], "rtl_fm");
  const name = element("input");
  name.required = true;
  name.maxLength = 60;
  form.append(field(t("Tunerplatz","Tuner slot"),slot), field(t("Tunername","Tuner name"),name),
    field(t("Vorgesehener Decoder","Planned decoder"),decoder),
    element("button",t("Tuner speichern","Save tuner"),"command"));
  form.onsubmit = e => {
    e.preventDefault();
    save("tuner", {slot:Number(slot.value),name:name.value,decoder:decoder.value});
  };
  return form;
}

function programmeForm(plan, t, save) {
  const form = element("form", "", "tools-card");
  form.append(element("h4", t("Sender zuordnen", "Assign programme")));
  if (!plan.tuners.length) {
    form.append(element("small",t("Trage zuerst einen Tuner ein.", "Register a tuner first.")));
    return form;
  }
  const name = element("input");
  name.required = true;
  name.maxLength = 60;
  const tuner = choice(plan.tuners.map(item => [item.slot, item.slot + " · " + item.name]), plan.tuners[0].slot);
  const mode = choice([["fm",t("UKW","FM")], ["dab","DAB+"], ["custom",t("Eigene Frequenz","Custom frequency")]],"fm");
  const mhz = element("input"), service = element("input");
  mhz.inputMode = "decimal";
  mhz.maxLength = 11;
  service.maxLength = 4;
  service.placeholder = "A001";
  const block = choice(Array.from({length:32}, (_, i) => {
    const key = String(5+Math.floor(i/4)) + "ABCD"[i%4];
    return [key,key];
  }),"5C");
  const modulation = choice([["wbfm","WBFM"],["nfm","NFM"],["am","AM"]],"wbfm");
  const station = choice([["",t("Ohne Stream","No stream")],
    ...plan.stations.map(s => [s.id,stationLabel(s.name,s.id)])],"");
  const help = element("small"), error = element("small","","tools-error");
  error.setAttribute("role","alert");
  form.append(field(t("Sendername","Station name"),name),field("Tuner",tuner),
    field(t("Empfangsart","Mode"),mode),help,
    field(t("Frequenz (MHz)","Frequency (MHz)"),mhz),field("Modulation",modulation),
    field(t("DAB+-Block","DAB+ block"),block),field(t("Programm-ID (Hex)","Service ID (hex)"),service),
    field(t("Lokaler Sender (optional)","Local station (optional)"),station),
    element("small",t("Nur direkte MP3/AAC-Einträge aus der Senderliste mit lokaler IP. Keine Prüfung des laufenden Empfangs.",
      "Only direct MP3/AAC entries in Stations with a local IP. Live reception is not checked.")),
    element("button",t("Sender speichern","Save programme"),"command"),error);
  mode.onchange = () => {
    const dab = mode.value === "dab";
    service.parentElement.hidden = block.parentElement.hidden = !dab;
    mhz.parentElement.hidden = dab;
    modulation.parentElement.hidden = mode.value !== "custom";
    help.textContent = dab ? t("Block und vierstellige Programm-ID.", "Block and four-digit service ID.")
      : mode.value === "fm" ? t("87,5–108 MHz in 0,1-MHz-Schritten.", "87.5–108 MHz in 0.1 MHz steps.")
      : t("24–1766 MHz, bis zu sechs Nachkommastellen.", "24–1766 MHz, up to six decimal places.");
    error.textContent = "";
  };
  tuner.onchange = () => {
    const decoder = plan.tuners.find(item => item.slot === Number(tuner.value)).decoder;
    for (const option of mode.options) option.disabled = decoder === "rtl_fm" ? option.value === "dab"
      : decoder === "welle_cli" && option.value !== "dab";
    if (mode.selectedOptions[0]?.disabled) mode.value = decoder === "welle_cli" ? "dab" : "fm";
    mode.onchange();
  };
  tuner.onchange();
  form.onsubmit = e => {
    e.preventDefault();
    const link = plan.stations.find(item => String(item.id) === station.value);
    try {
      const signal = signalFrom({mode:mode.value, mhz:mhz.value, block:block.value,
        service:service.value.trim(), modulation:modulation.value});
      save("programme", {name:name.value,tuner:Number(tuner.value),signal,
        station_id:link?.id ?? null, fingerprint:link?.fingerprint ?? null});
    } catch { error.textContent = t("Frequenz oder Programm-ID prüfen.", "Check frequency or service ID."); }
  };
  return form;
}

export async function render({root, api, signal, t}) {
  const reasons = reasonsFor(t);
  const notice = element("p"), body = element("div", "", "tools-grid");
  notice.setAttribute("role", "status");
  const reload = button(t("Empfangsplan laden", "Reload reception plan"), () => void change());
  root.replaceChildren(element("h4", t("Lokaler Radioempfang · Empfangsplan", "Local radio · reception plan")),
    element("p", t("Für alle Räume. Speichert nur Tuner und Sender. Kein USB-Zugriff, Decoderstart oder Radioempfang. Zugeordnete Streams separat über „Sender“ prüfen.",
      "Shared across rooms. Saves tuners and programmes only. No USB access, decoder start or reception. Check linked streams separately in Stations.")),
    element("small", t("Ein Tuner kann nur eine Frequenz gleichzeitig empfangen. Mehrere DAB+-Programme auf demselben Block benötigen einen passenden Decoder.",
      "One tuner can receive one carrier at a time. Sharing a DAB+ block across programmes requires a suitable decoder.")),
    reload, notice, body);
  let busy = false;
  const active = () => !signal.aborted && root.contains(body) && root.isConnected;
  async function change(kind, payload, revision) {
    if (!active() || busy) return;
    busy = reload.disabled = body.inert = true;
    notice.textContent = t("Bitte warten …","Please wait…");
    try {
      const plan = kind ? await api.postJson(endpoint+"/"+kind, {...payload,revision}, {signal})
        : await api.getJson(endpoint, {signal});
      if (!active()) return;
      if (plan.hardware_access !== false || plan.radio_contacted !== false || plan.receiver_active !== false ||
          !Number.isSafeInteger(plan.revision) || plan.revision < 0 || (kind && plan.revision !== revision+1)) throw Error();
      if (kind === "tuner" && !plan.tuners.some(r => r.slot === payload.slot &&
          r.name === payload.name.trim() && r.decoder === payload.decoder)) throw Error();
      if (kind === "programme" && !plan.programmes.some(r => r.id === plan.revision &&
          r.name === payload.name.trim() && r.tuner === payload.tuner && r.station_id === payload.station_id &&
          Object.entries(payload.signal).every(([k,v]) => r.signal[k] === v))) throw Error();
      if (kind === "remove" && (payload.kind === "tuner" ? plan.tuners.some(r => r.slot === payload.id)
        : plan.programmes.some(r => r.id === payload.id))) throw Error();
      const assigned = kind === "programme" && payload.station_id != null;
      const link = assigned && plan.stations.find(s => s.id === payload.station_id && s.fingerprint === payload.fingerprint);
      const stale = assigned && (!link || !plan.programmes.some(r => r.id === plan.revision && r.mapping === "LINKED"));
      // Never let an old form borrow the revision of a newer catalogue.
      const save = (action, data) => {
        if (body.contains(tuners)) void change(action, data, plan.revision);
      };
      const tuners = tunerForm(plan,t,save);
      const cards = [tuners, programmeForm(plan,t,save)];
      if (plan.tuners.length) cards.push(inventory(plan,t,save));
      body.replaceChildren(...cards);
      notice.textContent = stale ? reasons.STATION_CHANGED
        : kind ? t("Empfangsplan aktualisiert.", "Reception plan updated.") : "";
      if (link && !stale) notice.textContent += " " + stationLabel(link.name,link.id);
    } catch (e) {
      if (!active()) return;
      const reason = Object.hasOwn(reasons, e.code) ? reasons[e.code] : null;
      notice.textContent = reason ?? t("Nicht bestätigt. Eingaben prüfen und Plan neu laden.",
        "Not confirmed. Check the settings and reload the plan.");
    } finally { busy = reload.disabled = body.inert = false; }
  }
  await change();
}

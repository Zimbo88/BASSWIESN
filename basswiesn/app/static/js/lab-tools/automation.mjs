// No polling and no timer logic in the browser. The service owns approved rules.
export async function render({root, api, id, rooms, esc, signal, t}) {
  if (!id) {
    root.textContent = t("Bitte zuerst ein Radio einrichten.", "Set up a radio first.");
    return;
  }
  const url = "/api/lab/routines/" + encodeURIComponent(id);
  const name = rooms.find(r=>r.device_id === id)?.name || id;
  const target = name===id ? id : `${name} (${id})`;
  const kinds = {alarm:t("Wecker","Alarm"),sleep:t("Sleep-Timer","Sleep timer"),
    fallback:t("Ersatzsender","Station fallback")};
  const phases = {WAIT:t("Eingeschaltet","Enabled"),CLAIMED:t("Aktion begonnen – Ergebnis noch offen","Pending verification"),
    FADING:t("Lautstärke wird angepasst","Fading"), WATCH:t("Überwachung aktiv","Monitoring"),
    DONE:t("Beendet","Stopped"),REVIEW:t("Angehalten – Radio prüfen","Suspended – check the radio")};
  const days = t("Mo Di Mi Do Fr Sa So","Mon Tue Wed Thu Fri Sat Sun").split(" ");
  let state = await api.getJson(url,{signal});
  if (signal.aborted) return;
  let busy = false;
  const stationLabels = new Map();
  const streamGroups = new Map();
  const streamsRequired = t("Für Ersatzsender sind zwei direkte Streams erforderlich.",
    "Station fallback requires two direct streams.");
  const station = sid => stationLabels.get(sid) || "#" + sid;
  const controls = (action, label, disabled=false) =>
    `<button type="button" class="command" data-act="${action}" ${disabled?"disabled":""}>${esc(label)}</button>`;
  const number = (label,key,low,high,value,optional=false) => `<label>${label}
    <input type="number" step="1" name="${key}" min="${low}" max="${high}" value="${value ?? ""}" ${optional?"":"required"}></label>`;
  function select(key,label,selected,direct=false,optional=false) {
    return `<label>${label}<select name="${key}" ${optional?"":"required"}>
      <option value="">—</option>${state.stations.filter(s=>!direct||s.direct).map(s=>
      `<option value="${Number(s.id)}" ${selected===s.id?"selected":""}>${esc(station(s.id))}</option>`).join("")}</select></label>`;
  }
  function summary(plan) {
    if (plan.kind==="alarm") {
      const volume = plan.start === plan.target ? `${plan.start} %` :
        `${plan.start} → ${plan.target} % / ${plan.minutes} min`;
      return `${plan.days.map(d=>days[d]).join(" ")} · ${plan.at} · ${station(plan.station)} · ${volume}`;
    }
    if (plan.kind==="sleep") return `${plan.minutes} min · ${plan.start ?? t("aktueller Pegel","current level")} → ${plan.standby?"Standby":"Stop"}`;
    return `${[plan.station,...plan.reserves].map(station).join(" → ")} · ${plan.wait} s`;
  }
  function reason(code) {
    if (code.startsWith("SWITCH:")) return code.split(":").slice(1).map(i=>station(Number(i))).join(" → ");
    return ({
      USER_OVERRIDE:t("Lautstärke oder Quelle geändert","Volume or source changed"),
      TARGET_CHANGED:t("Radiozuordnung geändert. Ziel vor dem Einschalten prüfen.",
        "Radio assignment changed. Check the target before enabling."),
      GROUP_ACTIVE:t("Radio ist gruppiert","Radio is grouped"), MUTED:t("Radio ist stumm","Radio is muted"),
      OTHER_TIMER:t("Anderer Zeitplan hat Vorrang","Another schedule takes priority"),
      AUDIO_LOCKED:t("Audio gesperrt – Sicherheitseinstellungen prüfen","Audio locked – check safety settings"),
      APPROVAL_CHANGED:t("Radio, Sender, Zeitzone oder Freigabe geändert. Einstellungen vor dem Einschalten prüfen.",
        "Device, station, time zone or approval changed. Review settings before enabling."),
      WRONG_STATION:t("Der Hauptsender muss bereits laufen.","Play the primary station first."),
      NOT_PLAYING:t("Keine laufende Wiedergabe","Not playing"),
      NOT_STANDBY:t("Radio nicht in Standby","Radio not in standby"),
      NO_VOLUME_INCREASE:t("Startpegel höher als der aktuelle Pegel","Start level above current volume"),
      OFFLINE_MODE:t("Streamprüfung nicht freigegeben","Stream check not permitted"),
      EXPIRED:t("Zeitfenster abgelaufen","Time window expired"),
      STATION_DOWN:t("Sender nicht erreichbar","Station unreachable"),
      VERIFY_BEFORE_RETRY:t("Zustand nicht bestätigt. Bitte prüfen, bevor du erneut startest.","Unverified. Check the radio before starting again."),
      CHANGED:t("Wiedergabe geändert","Playback changed"),
      SLEEP_FINISHED:t("Wiedergabe beendet","Playback stopped"),
      ALARM_STARTED:t("Wecker gestartet","Alarm started"),
      SLEEP_STARTED:t("Timer gestartet","Timer started"),
      WATCH_STARTED:t("Überwachung gestartet","Monitoring started"),
      RAMP_FINISHED:t("Zielpegel erreicht","Target volume reached"),
    })[code] || code;
  }

  function conflict(error) {
    const key = error?.code === "ROUTINE_CONFLICT" && error.payload?.detail?.reason;
    switch (key) {
      case "STALE": return t("Daten oder Zeitzone geändert. Aktualisieren und Einstellungen erneut prüfen.",
        "Data or time zone changed. Refresh and check your settings again.");
      case "OVERLAP": return t("Zeitkonflikt. Andere Wecker, Lautstärkeanstiege und Ausschaltzeiten berücksichtigen.",
        "Time conflict. Check other alarms, fade times and stop times.");
      case "PENDING_VERIFICATION":
      case "EDIT_BLOCKED":
      case "BUSY": return t("Eine Aktion ist noch offen. Aktualisieren und den Zustand am Radio prüfen.",
        "An action is pending. Refresh and check the radio.");
      case "STATION": return t("Dieser Sender ist nicht verfügbar. Senderliste aktualisieren.",
        "Station unavailable. Refresh the station list.");
      case "DUPLICATE_STREAM": return streamsRequired;
      case "ACTIVE": return t("Eine andere Automatik läuft. Aktualisieren und zuerst die aktive Regel ausschalten.",
        "Another rule is running. Refresh and disable the active rule first.");
      case "LIMIT": return t("Regellimit erreicht. Nicht mehr benötigte Regeln löschen.",
        "Rule limit reached. Delete rules you no longer need.");
      default: return t("Nicht bestätigt. Vor einem neuen Versuch aktualisieren und das Radio prüfen.",
        "Not confirmed. Refresh and check the radio before trying again.");
    }
  }
  function clock(agenda=false) {
    // A travelling user's browser may be hours away from the radio.
    try {
      const style = agenda ?
        {weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit",timeZoneName:"short"} :
        {dateStyle:"short",timeStyle:"medium"};
      const format = new Intl.DateTimeFormat(document.documentElement.lang || "en",
        {timeZone:state.timezone, ...style, hourCycle:"h23"});
      return ts=>format.format(ts * 1000);
    } catch {
      return ts=>new Date(ts * 1000).toISOString();
    }
  }
  function agenda() {
    if (!Array.isArray(state.agenda)) return "";
    const plans = new Map(state.rules.filter(r=>Number.isSafeInteger(r.next_alarm)).map(r=>[r.uid,r.plan]));
    if (!plans.size) return "";
    const time = clock(true);
    const title = t("Wecker: heute und die nächsten 6 Tage","Alarms: today and the next 6 days");
    const conflict = t("Möglicher Konflikt mit einem anderen Zeitplan","Possible conflict with another schedule");
    const sleep = t("Sleep-Timer könnte noch laufen","Sleep timer may still be active");
    const rows = state.agenda.filter(row=>plans.has(row.uid));
    const warnings = [rows.some(r=>r.conflict_at!=null) && conflict,rows.some(r=>r.sleep_until!=null) && sleep]
      .filter(Boolean).join(" · ");
    return `<details data-alarm-agenda><summary>${title} (${rows.length})
      ${warnings?`<span class="tools-error">${warnings}</span>`:""}</summary>
      ${rows.length?`<ol>${rows.map(row=>{
        const plan = plans.get(row.uid);
        const fade = plan.start === plan.target ? "" :
          ` · ${t("Anstieg bis: ","Fade in until: ")}${esc(time(row.at+60*plan.minutes))}`;
        return `<li><strong>${esc(time(row.at))}</strong> · ${esc(station(plan.station))}${fade}
          ${row.conflict_at!=null?`<div class="tools-error">${conflict} · ${esc(time(row.conflict_at))}</div>`:""}
          ${row.sleep_until!=null?`<div class="tools-error">${sleep} · ${t("Geplantes Ende: ","Scheduled end: ")}${esc(time(row.sleep_until))}</div>`:""}
        </li>`;
      }).join("")}</ol>`:t("Keine Weckzeiten in diesem Zeitraum.","No alarms in this period.")}</details>`;
  }
  const find = css=>root.querySelector(css);
  function card(rule,blocked,time) {
    const {plan,phase,journal,uid,enabled} = rule;
    const canEdit = plan.kind==="alarm" && !["CLAIMED","FADING"].includes(phase);
    const zoneChanged = canEdit && rule.approved_timezone && rule.approved_timezone!==state.timezone;
    const missing = canEdit && !state.stations.some(row=>row.id===plan.station);
    const stale = enabled && rule.approval_current===false;
    const status = (missing||zoneChanged||stale) && phase==="WAIT" ? t("Freigabe erforderlich","Approval required") : phases[phase];
    const scheduled = enabled && !stale && !blocked && !missing && !zoneChanged;
    const end = phase==="FADING" && rule.began>0 ? rule.began+60*plan.minutes : null;
    return `<article class="tools-card" data-rule="${esc(uid)}"><h4>${kinds[plan.kind]} · ${status}</h4>
      <div>${esc(summary(plan))}</div>
      ${scheduled && Number.isSafeInteger(rule.next_alarm)?`<div data-next-alarm>
        ${t("Nächste Weckzeit laut Plan: ","Next scheduled alarm: ")}${esc(time(rule.next_alarm))}</div>`:""}
      ${scheduled && Number.isSafeInteger(end)?`<div data-planned-end>
        ${plan.kind==="alarm"?t("Anstieg bis: ","Fade in until: "):t("Geplantes Ende: ","Scheduled end: ")}${esc(time(end))}</div>`:""}
      ${stale && !zoneChanged && !missing ? `<div class="tools-error">${esc(reason("APPROVAL_CHANGED"))}</div>`:""}
      ${missing?`<div class="tools-error">${t("Sender fehlt in der Liste. Zum Einschalten einen verfügbaren Sender wählen.",
        "Station missing from the list. Choose an available station before enabling.")}</div>`:""}
      ${zoneChanged?`<div class="tools-error">${t("Zeitzone geändert","Time zone changed")}:
        ${esc(rule.approved_timezone)} → ${esc(state.timezone)}.
        ${t("Für die neue Zeitzone den Wecker prüfen und erneut speichern.",
          "Review and save the alarm again for the new time zone.")}</div>`:""}
      ${phase==="CLAIMED"?`<div class="tools-error">${t(
        "Automatik für dieses Radio pausiert. Zuerst „Aktualisieren“ wählen. Bleibt die Aktion offen, Radio prüfen und diese Regel ausschalten oder löschen.",
        "Automation paused for this radio. Select Refresh first. If still pending, check the radio and disable or delete this rule.")}</div>`:""}
      ${phase==="WATCH"?esc(station(rule.current)):""}
      ${phase==="FADING"?esc(rule.level)+" %":""}
      ${journal.length?`<details ${phase==="REVIEW"?"open":""}><summary>${t("Verlauf","History")}</summary>
        <ol>${journal.map(([ts,code])=>`<li>${esc(time(ts))} · ${esc(reason(code))}</li>`).join("")}</ol>
      </details>`:""}
      <div class="tools-row">
      ${enabled?controls("disable",t("Ausschalten","Disable")):canEdit?controls("enable",t("Einschalten","Enable"),blocked||missing):""}
      ${canEdit?controls("edit",t("Bearbeiten","Edit"),blocked):""}
      ${controls("delete",t("Löschen","Delete"))}</div></article>`;
  }
  function show() {
    // Use the full current catalogue, even for direct-only fallback menus.
    stationLabels.clear();
    streamGroups.clear();
    const names = new Map();
    const key = row => row.name.trim().normalize().toLowerCase();
    for (const row of state.stations) names.set(key(row), (names.get(key(row)) ?? 0) + 1);
    for (const row of state.stations) {
      stationLabels.set(row.id, names.get(key(row)) > 1 ? row.name + " · #" + row.id : row.name);
      if (row.direct) streamGroups.set(row.id,row.direct_group ?? row.id);
    }
    const time = clock();
    const blocked = state.rules.some(r=>r.phase==="CLAIMED" && r.enabled);
    const active = state.rules.some(r=>["WATCH","FADING"].includes(r.phase) && r.enabled);
    const noDirectPair = new Set(streamGroups.values()).size<2;
    const disabled = {alarm:blocked||!state.stations.length, sleep:blocked||active, fallback:blocked||active||noDirectPair};
    root.innerHTML = `<div class="tools-row"><h4>${esc(name)} · ${esc(state.timezone)}</h4>
      ${controls("reload",t("Aktualisieren","Refresh"))}</div>
      <small>${t("Läuft auf dem Server, auch bei geschlossenem Browser. Nur im LAB und ohne Multiroom. Zum Beenden hier ausschalten. Das stoppt die Automatik, nicht die Musik.",
        "Runs on the server even with the browser closed. LAB only, ungrouped radios only. Disabling a rule stops automation, not the music.")}</small>
      <div role="status" tabindex="-1" data-feedback></div>
      ${blocked?"":agenda()}
      <div class="tools-grid">${state.rules.map(r=>card(r,blocked,time)).join("")}</div>
      <div class="tools-row">${Object.entries(kinds).map(([k,label])=>controls(k,"+ "+label,disabled[k])).join("")}</div>
      ${active?`<small>${t("Solange eine Lautstärkeanpassung oder Senderüberwachung läuft, kann keine zweite gestartet werden.",
        "Only one fade or station monitor can run at a time.")}</small>`:""}
      ${noDirectPair?`<small>${!state.stations.length?t("Der Wecker benötigt einen gespeicherten Sender. ",
        "Save a station to use the alarm. "):""}${streamsRequired}</small>`:""}
      <div data-editor></div>`;
  }
  function edit(kind,rule) {
    const p = rule?.plan || {};
    const fields = kind==="alarm" ? `
      <div class="tools-row"><label>${t("Uhrzeit","Time")} · ${esc(state.timezone)}
        <input type="time" required name="at" value="${esc(p.at||"07:00")}"></label>
        ${select("station",t("Sender","Station"),p.station)}</div>
      <fieldset><legend>${t("Wiederholen","Repeat")}</legend>
        <div class="tools-row">${days.map((day,d)=>`<label>
          <input type="checkbox" name="days" value="${d}" ${(p.days||[0,1,2,3,4]).includes(d)?"checked":""}>${day}</label>`).join("")}</div>
        <div class="tools-row">${controls("week",t("Mo–Fr","Mon–Fri"))}${controls("weekend",t("Wochenende","Weekend"))}</div>
      </fieldset>
      <div class="tools-row">${number(t("Start (%)","Start (%)"),"start",1,100,p.start??1)}
        ${number(t("Ziel (%)","Target (%)"),"target",1,100,p.target??1)}
        ${number(t("Anstieg (Min.)","Fade in (min)"),"minutes",0,120,p.minutes??0)}</div>
      <small>${t("Startet nur aus Standby. Für einen Anstieg mindestens eine Minute wählen.","Starts from standby only. Choose at least one minute to fade in.")}</small>
      <small>${t("Ein niedrigerer Startpegel wird vor dem Einschalten geprüft. Manche Radios ändern den Pegel beim Aufwachen. Bitte zuerst tagsüber testen.",
        "A lower start volume is checked before power-on. Some radios change volume on wake. Test during the day first.")}</small>` :
      kind==="sleep" ? `<div class="tools-row">${number(t("Laufzeit (Min.)","Duration (min)"),"minutes",1,720,30)}
        ${number(t("Start (%) · leer = aktueller Pegel","Start (%) · blank = current volume"),"start",1,100,null,true)}</div>
        <label><input type="checkbox" name="standby">${t("Am Ende Standby statt Stopp","Standby instead of stop at the end")}</label>
        <small>${t("Wird ab sofort schrittweise leiser. Manuelles Regeln beendet den Timer.","Fades from now on. Manual volume changes cancel the timer.")}</small>` : `
        ${select("station",t("Laufender Hauptsender","Current primary station"),null,true)}
        ${[1,2,3,4].map(i=>select("r"+i,kinds.fallback+" "+i,null,true,i>1)).join("")}
        ${number(t("Mindestwartezeit (Sek.)","Minimum wait (sec)"),"wait",30,3600,120)}
        <small>${t("Prüft direkte Streams einmal pro Minute. Bei bestätigtem Ausfall wechselt das Radio zum ersten verfügbaren Ersatzsender und später zurück. Ein Timeout allein genügt nicht. Manuelle Senderwahl beendet die Überwachung.",
          "Checks direct streams once a minute. A confirmed outage switches to the first available alternative, then back after recovery. A timeout alone is not enough. Changing stations manually ends monitoring.")}</small>`;
    find("[data-editor]").innerHTML = `<form class="tools-card" data-plan="${kind}"><h4>${kinds[kind]}</h4>${fields}
      <div role="alert" tabindex="-1"></div><div class="tools-row"><button type="submit" class="command primary">
      ${kind==="alarm"?t("Speichern und einschalten","Save and enable"):t("Jetzt starten","Start now")}</button>
      ${controls("cancel",t("Abbrechen","Cancel"))}</div></form>`;
    const form=find("[data-plan]");
    form.querySelector("input,select").focus();
    form.onsubmit = event=>{
      event.preventDefault();
      const f = new FormData(form);
      const n = key=>Number(f.get(key));
      const plan = kind==="sleep"?{kind,minutes:n("minutes"),start:n("start")||null,standby:f.has("standby")}:
        kind==="alarm"?{kind,minutes:n("minutes"),start:n("start"),target:n("target"),days:f.getAll("days").map(Number),
          at:f.get("at"),station:n("station")}:
        {kind,station:n("station"),reserves:[1,2,3,4].map(i=>n("r"+i)).filter(Boolean),wait:n("wait")};
      const targets = [plan.station,...(plan.reserves||[])];
      if ((kind==="alarm" && (!plan.days.length || plan.target<plan.start || (plan.target>plan.start&&!plan.minutes))) ||
          new Set(targets).size!==targets.length) {
        form.querySelector("[role=alert]").textContent=kind==="alarm"?
          t("Wochentage, Zielpegel und Anstieg prüfen.","Check days, target and fade time."):
          t("Jeden Sender nur einmal wählen.","Choose each station only once.");
        return;
      }
      if (kind==="fallback") {
        const seen = new Map();
        for (const id of targets) {
          const group = streamGroups.get(id);
          if (seen.has(group)) {
            form.querySelector("[role=alert]").textContent =
              station(seen.get(group))+" = "+station(id)+" · "+t("Jeden Sender nur einmal wählen.","Choose each station only once.");
            return;
          }
          seen.set(group,id);
        }
      }
      void send("save",rule,plan);
    };
  }
  async function send(action,rule,plan) {
    if (busy || signal.aborted) return;
    if (action!=="reload") {
      const prompt = action==="delete"?t("Regel löschen?","Delete rule?"):
        action==="disable"?t("Automatik ausschalten?","Disable automation?"):
          t("Diese Automatik darf das Radio im LAB selbstständig steuern. Aktivieren?",
            "This rule may control the radio automatically in LAB. Enable?");
      const selected = plan||rule.plan;
      const zone = selected.kind==="alarm" ? " · "+state.timezone : "";
      if (!window.confirm([target+" · "+kinds[selected.kind]+zone,prompt,summary(selected)].join("\n"))) return;
    }
    busy=true;
    root.setAttribute("aria-busy","true");
    root.inert=true;
    let feedback;
    try {
      const previous = state.rules;
      state = action==="reload"?await api.getJson(url,{signal}):await api.postJson(url,
        {action,revision:state.revision,uid:rule?.uid,plan,confirm:true});
      if (signal.aborted) return;
      show();
      feedback = find("[data-feedback]");
      const current = rule ? state.rules.find(r=>r.uid===rule.uid) :
        state.rules.find(r=>!previous.some(old=>old.uid===r.uid));
      // Saving an immediate rule also checks the radio. An HTTP 200 can
      // therefore mean the rule was saved but the action was suspended.
      if (action!=="reload" && current?.phase==="REVIEW") {
        feedback.classList.add("tools-error");
        const code = current.journal[0]?.[1] || "VERIFY_BEFORE_RETRY";
        feedback.textContent = phases.REVIEW+" · "+reason(code);
      } else {
        feedback.textContent = ({
          save: current && phases[current.phase], delete:t("Regel gelöscht.","Rule deleted."),
          disable:t("Automatik ausgeschaltet.","Automation disabled."),
          enable:t("Wecker eingeschaltet.","Alarm enabled."),
        })[action] || t("Stand neu eingelesen.","State refreshed.");
      }
    } catch (error) {
      if (!signal.aborted) {
        feedback = find("form [role=alert]") || find("[data-feedback]");
        feedback.classList.add("tools-error");
        feedback.textContent = conflict(error);
      }
    } finally {
      root.inert=false;
      root.removeAttribute("aria-busy");
      busy=false;
      if (!signal.aborted) feedback?.focus();
    }
  }
  root.onclick = event=>{
    const button = event.target.closest("[data-act]");
    if (!button || busy || signal.aborted) return;
    const action = button.dataset.act;
    if (Object.hasOwn(kinds, action)) return edit(action);
    if (action==="cancel") return find("[data-editor]").replaceChildren();
    if (action==="week" || action==="weekend") {
      for (const box of root.querySelectorAll("input[name=days]"))
        box.checked = (Number(box.value)<5)===(action==="week");
      return;
    }
    const uid = button.closest("[data-rule]")?.dataset.rule;
    const rule = state.rules.find(r=>r.uid===uid);
    if (action==="edit") return edit("alarm",rule);
    void send(action,rule);
  };
  show();
}

// Only explicit requests; no watch survives switching room, LAB section, or browser tab.
export function connect(ctx, renderResult, diagnostics=false) {
  const {root, api, id, t, signal} = ctx;
  const start = root.querySelector("[data-sample]");
  const watch = root.querySelector("[data-watch]");
  const status = root.querySelector("[data-read-status]");
  const save = diagnostics && root.querySelector("[data-save-reading]");
  let timer, pending, remaining=0, deadline=0, wallStart=0, failures=0, revision;
  let clearing=false;
  // Stopping a watch leaves its last reading on screen. Keep the date and
  // time visible even while the next request is pending or the tab is hidden.
  let timestamp="";
  const notice = text => { status.textContent = timestamp ? text+" · "+timestamp : text; };
  const active = () => !signal.aborted && root.isConnected && !document.hidden && id;
  // Some devices pause the monotonic timer during sleep without hiding a tab.
  // A backwards wall-clock jump must not extend consent either.
  function withinWindow(delay=0) {
    const elapsed=Date.now()-wallStart;
    return elapsed>=0 && elapsed+delay<300000 && performance.now()+delay<deadline;
  }
  function expired() {
    if (!remaining || withinWindow()) return false;
    stop();
    notice(t("Beobachtung beendet.","Monitoring stopped."));
    return true;
  }
  function stop() {
    pending?.abort();
    pending=null;
    start.disabled=clearing;
    remaining=0;
    failures=0;
    revision=undefined;
    clearTimeout(timer);
    watch.textContent=t("5 Minuten beobachten","Observe for 5 minutes");
    watch.setAttribute("aria-pressed","false");
  }
  function saveConflict() {
    stop();
    if (save) save.checked=false;
    notice(t("Messung nicht gespeichert. Beobachtung beendet. Bitte Verlauf neu laden.",
      "Reading not saved. Monitoring stopped. Refresh history."));
  }
  async function sample() {
    if (pending || !active()) return;
    if (expired()) return;
    const request = pending = new AbortController();
    const saving = save?.checked;
    start.disabled=true;
    notice(t("Radio wird gelesen …","Reading radio…"));
    try {
      const result = await api.postJson("/api/lab/tools/"+encodeURIComponent(id)+"/observe",
        {confirm:true, diagnostics,
          ...(diagnostics && root.querySelector("[data-echo]")?.checked ? {echo:true} : {}),
          ...(saving ? {save_reading:true} : {}),
          ...(saving && revision ? {trace_revision:revision} : {}),
          ...(diagnostics && root.querySelector("[data-address]")?.checked ? {display_address:true} : {})},
        {signal:request.signal});
      if (signal.aborted || request.signal.aborted || !root.isConnected || expired()) return;
      if (result.device_id !== id || result.radio_write !== false || !Number.isSafeInteger(result.observed_at)
          || result.observed_at < 1 || result.observed_at > 9999999999) throw new Error();
      timestamp = (failures ? t("Wieder erreichbar um ","Reachable again at ") : t("Gelesen um ","Read at "))
        + new Date(result.observed_at*1000).toLocaleString();
      if (saving && (result.reading_saved !== true || !/^[a-f0-9]{64}$/.test(result.trace_revision))) {
        renderResult({...result,reading_saved:false});
        return saveConflict();
      }
      renderResult(result);
      revision=saving ? result.trace_revision : undefined;
      status.textContent=timestamp;
      failures=0;
      if (remaining > 0 && --remaining > 0 && withinWindow(15000)) timer=setTimeout(sample,15000);
      else stop();
    } catch (error) {
      if (signal.aborted || request.signal.aborted || expired()) return;
      timestamp="";
      renderResult(null);
      if (error.code === "TRACE_CHANGED") return saveConflict();
      const linkError = (error.status===504 && error.code==="TIMEOUT") ||
        (error.status===502 && error.code==="RADIO_CONNECTION_LOST");
      if (remaining && diagnostics && linkError) {
        const delay = ++failures * 15;
        if (--remaining>0 && failures<=2 && withinWindow(delay*1000)) {
          status.textContent=t("Keine Antwort. Erneute Leseprüfung in ","No reply. Read-only recheck in ") + delay + " s.";
          timer=setTimeout(sample,delay*1000);
          return;
        }
        status.textContent=t("Beobachtung beendet. Strom, WLAN und Geräteadresse prüfen. Kein Neustart ausgelöst.",
          "Monitoring stopped. Check power, Wi-Fi and the saved address. No reboot requested.");
        stop();
        return;
      }
      stop();
      status.textContent = error.code === "RADIO_BUSY"
        ? t("Radio ist beschäftigt. Bitte nach dem laufenden Vorgang erneut lesen.",
          "Radio is busy. Read again after the current operation finishes.")
        : error.code === "ROOM_CHANGED"
        ? t("Geräteidentität hat sich geändert. Liste neu laden.","Device identity changed. Reload the list.")
        : t("Keine bestätigte Antwort. Gerät und Verbindung prüfen.","No verified response. Check device and link.");
    } finally {
      if (pending === request) {
        pending=null;
        start.disabled=false;
      }
    }
  }
  start.onclick=()=>{if (!start.disabled && active()) {stop();void sample();}};
  if (save) save.onchange=()=>{
    if (save.checked || !(pending || remaining)) return;
    stop();
    notice(t("Speichern aus. Beobachtung beendet. Letzten Stand im Verlauf prüfen.",
      "Saving off. Monitoring stopped. Check history for any pending reading."));
  };
  watch.onclick=()=>{
    if (watch.disabled || !active()) return;
    if (remaining) {
      stop();
      notice(t("Beobachtung beendet.","Monitoring stopped."));
      return;
    }
    if (pending) return;
    remaining=20;
    wallStart=Date.now();
    deadline=performance.now()+300000;
    watch.textContent=t("Beobachtung stoppen","Stop monitoring");
    watch.setAttribute("aria-pressed","true");
    void sample();
  };
  document.addEventListener("visibilitychange",()=>{
    if (!document.hidden || !(pending || remaining)) return;
    stop();
    notice(t("Messung beim Verlassen des Tabs beendet. Bei Bedarf neu starten.",
      "Reading stopped when the tab was hidden. Restart if needed."));
  },{signal});
  signal.addEventListener("abort",stop,{once:true});
  stop();
  // Disable new requests while the clear is in flight. A late response cannot
  // repopulate the current view or grant consent for another saved sample.
  return function pauseForClear() {
    clearing=true;
    stop();
    if (save) {
      save.checked=false;
      save.disabled=true;
    }
    watch.disabled=start.disabled=true;
    timestamp="";
    renderResult(null);
    status.textContent=t("Beobachtung beendet. Speichern aus.","Monitoring stopped. Saving off.");
    return () => {
      if (signal.aborted || !root.isConnected) return;
      clearing=false;
      watch.disabled=start.disabled=false;
      if (save) save.disabled=false;
    };
  };
}
export function controls(t) {
  return `<div class="tools-row"><button type="button" class="command primary" data-sample>${t("Radio jetzt lesen","Read radio now")}</button>
    <button type="button" class="command" data-watch></button>
    <span role="status" data-read-status></span></div>
    <small>${t("Nur lesen. Beobachtung: bis zu 20 Abfragen, mindestens 15 Sekunden Abstand.",
      "Read only. Monitoring: up to 20 samples at least 15 seconds apart.")}</small>`;
}
export function facts(items, esc) {
  return `<dl>${items.map(([name,value])=>`<dt>${esc(name)}</dt><dd>${esc(value??"—")}</dd>`).join("")}</dl>`;
}
export const unit = (value,suffix)=>value==null?null:value+" "+suffix;

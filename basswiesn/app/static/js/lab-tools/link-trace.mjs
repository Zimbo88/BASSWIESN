// Measurements are independent of the HTTP ledger. ICMP-disabled samples never
// count as packet loss. Keep the list keyboard-accessible and bounded.
export function renderTrace(ctx, trace, reload, {stamp, ms, chart, signals, pauseForClear, target}) {
  const {root, t, esc, signal, id, api} = ctx;
  const panel = root.querySelector("[data-link-trace]");
  panel.replaceChildren();
  if (!trace?.revision) return;
  const rows = trace.points;
  const pings = rows.filter(r=>Number.isInteger(r.replies));
  const lost = pings.reduce((n,r)=>n+3-r.replies,0);
  const title = t("Gespeicherte Messreihe","Saved readings");
  const count = t("Messungen","Samples");
  const wifi = t("Schwaches Signal","Weak signal");
  const ping = t("Ohne Ping-Antwort","Missing echo replies");
  const buffering = t("Puffert","Buffering");
  const weak = row => ["Poor","Marginal"].includes(row.signal);
  const known = rows.filter(row=>row.signal);
  const summary = trace.unreadable ? t("Nicht lesbar.","Unreadable.") : [
    count + ": " + rows.length,
    wifi + ": " + (known.length ? known.filter(weak).length+"/"+known.length : "—"),
    ping + ": " + (pings.length ? lost+"/"+(3*pings.length) : "—"),
    buffering + ": " + (rows.length ? rows.filter(row=>row.buffering).length : "—")
  ].join(" · ");
  panel.innerHTML = `<h4>${title}</h4><p>${esc(summary)}</p>
    ${rows.length ? chart(rows.map(row=>({...row,ok:true})), false, ctx) : ""}
    <ol></ol>
    <div class="tools-row"><button type="button" class="command" data-show-more>${t("Weitere Messungen","More readings")}</button>
    <button class="command" type="button" data-clear-trace>${t("Gesamte Messreihe löschen","Clear all readings")}</button></div>
    <span role="status"></span>`;
  const list = panel.querySelector("ol");
  const more = panel.querySelector("[data-show-more]");
  const clear = panel.querySelector("[data-clear-trace]");
  let offset = rows.length;
  function show() {
    const start = Math.max(0,offset-25);
    for (const point of rows.slice(start,offset).reverse()) {
      const row = document.createElement("li");
      const signalName = Object.hasOwn(signals,point.signal) ? signals[point.signal] : "—";
      const channel = point.channel == null ? "" : " · "+t("Kanalhinweis ","Channel hint ")+point.channel;
      row.textContent = [stamp(point.at),"HTTP: "+ms(point.ms),t("WLAN: ","Wi-Fi: ")+signalName+channel,
        point.replies==null ? "" : `ICMP: ${point.replies}/3 · ${ms(point.ping_ms)}`,
        point.buffering ? buffering : ""].filter(Boolean).join(" · ");
      list.append(row);
    }
    offset = start;
    more.hidden = !offset;
  }
  show();
  more.onclick = show;
  clear.onclick = async () => {
    const name = target || id;
    if (signal.aborted || !clear.isConnected || clear.disabled || !window.confirm(name+": "+t(
      "Beobachtung stoppen und alle gespeicherten Messungen dieses Radios löschen? Das HTTP-Protokoll bleibt erhalten.",
      "Stop monitoring and clear all saved readings for this radio? The HTTP log is kept."))) return;
    clear.disabled = true;
    const resumeControls = pauseForClear();
    try {
      const result = await api.postJson("/api/lab/tools/"+encodeURIComponent(id)+"/network/clear",
        {revision:trace.revision,confirm:true});
      if (result?.cleared!==true) throw Error();
      if (!signal.aborted) await reload();
    } catch {
      if (clear.isConnected && !signal.aborted) panel.querySelector("[role=status]").textContent =
        t("Löschen nicht bestätigt. Bitte Verlauf neu laden.","Clear not confirmed. Refresh history.");
    } finally {
      resumeControls();
    }
  };
}

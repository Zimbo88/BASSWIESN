/* Explicit media-server browser. Loading this widget never contacts a NAS/radio. */
(() => {
  "use strict";
  const panel = document.getElementById("dlna-library-panel");
  if (!panel) return;
  panel.dataset.authoredCopy = "true";
  const api = window.BasswiesnApi;
  const copy = {
    en: {title:"DLNA media library", enable:"Enable media library", address:"Server description URL",
      connect:"Connect this server", setup:"Add a media server", browse:"Open library", server:"Media server", root:"Root", back:"Back",
      next:"Next page", open:"Open folder", add:"Add to stations", remove:"Forget server",
      note:"Enter the HTTP device-description URL, or explicitly search for media servers. Search only lists candidates; connecting remains a separate action.",
      search:"Search for media servers", candidate:"Unverified discovery candidate", choose:"Use this address",
      discovered:"Search finished. Select an address and connect it separately; discovery does not verify identity.",
      noResults:"No media server found. Check that UPnP is enabled or enter the description URL manually.",
      changed:"The server list changed. Check the selection and open the library again.",
      stale:"The library changed. Reopen it before selecting a track.",
      reload:"Track saved. Refresh Stations to see it. No radio was started.",
      hostMissing:"Set the BASSWIESN server LAN IP before importing. No station was saved.",
      unconfirmed:"Import not confirmed. Check Stations before importing again.",
      cooldown:"Please wait 30 seconds before another search.", artwork:"Cover metadata available",
      help:"Choose a track to add to Stations. This does not start playback or change the radio’s preset buttons. The server’s format information is not a listening test.",
      format:"Audio format", auto:"Automatic", reported:"Server reports", channels:"channels", bit:"bit",
      CHANNELS:"Use mono or stereo. FLAC requires stereo.",
      SAMPLE_RATE:"Unsupported sample rate. Try 44.1 or 48 kHz.",
      BIT_DEPTH:"Use a 16- or 24-bit file.",
      CODEC:"The reported codec is not supported in this container.",
      PROTECTED:"This file is marked as protected. Use an unprotected file.",
      rejected:"This file does not match a supported audio profile. Check the original file or select a different format.",
      empty:"No media servers connected.", emptyFolder:"This folder is empty.", busy:"Working…",
      noMore:"No more entries.", unknownTotal:"The server has not reported a total. Use Next page to check for more entries.",
      pageLimit:"The browsing limit has been reached. Open a more specific folder.",
      ready:"Ready.", added:"Track saved in Stations. No radio was started.", unsupported:"Format not supported",
      confirm:"Forget this server? Imported stations remain saved but stop working. Remove them or import the tracks again after reconnecting.",
      error:"The operation could not be completed.", identity:"Server identity changed. Check the address before reconnecting.",
      disabled:"Enable the library first.", blocked:"This address is blocked. Use an approved media server, not a radio.",
      modeRequired:"Switch to Standard or LAB to manage media servers.",
      legacyMode:"This older server requires LAB mode for DLNA. Switch to LAB or update BASSWIESN.",
      transport:"The server did not return a valid response. Check its address and UPnP settings."},
    de: {title:"DLNA-Musikbibliothek", enable:"Musikbibliothek aktivieren", address:"Beschreibungs-URL des Servers",
      connect:"Diesen Server verbinden", setup:"Medienserver hinzufügen", browse:"Bibliothek öffnen", server:"Medienserver", root:"Startordner", back:"Zurück",
      next:"Nächste Seite", open:"Ordner öffnen", add:"Zur Senderliste hinzufügen", remove:"Server vergessen",
      note:"Trage die HTTP-Gerätebeschreibungs-URL ein oder suche ausdrücklich nach Medienservern. Die Suche zeigt nur Kandidaten; Verbinden bleibt ein eigener Schritt.",
      search:"Nach Medienservern suchen", candidate:"Ungeprüfter Suchtreffer", choose:"Diese Adresse verwenden",
      discovered:"Suche beendet. Adresse auswählen und separat verbinden; die Suche bestätigt noch keine Identität.",
      noResults:"Kein Medienserver gefunden. Prüfe, ob UPnP aktiv ist, oder gib die Beschreibungs-URL ein.",
      changed:"Die Serverliste hat sich geändert. Auswahl prüfen und Bibliothek erneut öffnen.",
      stale:"Die Bibliothek hat sich geändert. Bitte vor der Titelwahl erneut öffnen.",
      reload:"Titel gespeichert. Bitte die Senderliste aktualisieren. Kein Radio wurde gestartet.",
      hostMissing:"Lege vor dem Import die LAN-IP des BASSWIESN-Servers fest. Es wurde kein Sender gespeichert.",
      cooldown:"Bitte vor einer weiteren Suche 30 Sekunden warten.", artwork:"Cover-Metadaten vorhanden",
      help:"Wähle einen Titel für die Senderliste. Der Import startet keine Wiedergabe und ändert keine Presettaste. Die Formatangaben des Servers ersetzen keinen Hörtest.",
      format:"Audioformat", auto:"Automatisch", reported:"Serverangabe", channels:"Kanäle", bit:"Bit",
      CHANNELS:"Nutze Mono oder Stereo. FLAC erfordert Stereo.",
      SAMPLE_RATE:"Abtastrate nicht unterstützt. Versuche 44,1 oder 48 kHz.",
      BIT_DEPTH:"Verwende eine Datei mit 16 oder 24 Bit.",
      CODEC:"Der gemeldete Codec wird in diesem Dateiformat nicht unterstützt.",
      PROTECTED:"Die Datei ist als geschützt markiert. Wähle eine ungeschützte Datei.",
      rejected:"Die Datei entspricht keinem unterstützten Audioprofil. Prüfe die Originaldatei oder wähle ein anderes Format.",
      empty:"Noch kein Medienserver verbunden.", emptyFolder:"Dieser Ordner ist leer.", busy:"Wird bearbeitet …",
      noMore:"Keine weiteren Einträge.", unknownTotal:"Der Server meldet keine Gesamtzahl. Mit „Nächste Seite“ nach weiteren Einträgen suchen.",
      pageLimit:"Die Grenze für das Blättern ist erreicht. Bitte einen gezielteren Ordner öffnen.",
      ready:"Bereit.", added:"Titel in der Senderliste gespeichert. Kein Radio wurde gestartet.", unsupported:"Format nicht unterstützt",
      confirm:"Server vergessen? Importierte Sender bleiben gespeichert, sind aber nicht mehr abspielbar. Entferne sie oder importiere die Titel nach dem erneuten Verbinden noch einmal.",
      unconfirmed:"Import nicht bestätigt. Bitte erst die Senderliste prüfen, bevor du erneut importierst.",
      error:"Der Vorgang konnte nicht abgeschlossen werden.", identity:"Serveridentität hat sich geändert. Adresse vor dem erneuten Verbinden prüfen.",
      disabled:"Bitte zuerst die Bibliothek aktivieren.", blocked:"Diese Adresse ist gesperrt. Einen freigegebenen Medienserver verwenden, kein Radio.",
      modeRequired:"Wechsle zu Standard oder LAB, um Medienserver zu verwalten.",
      legacyMode:"Dieser ältere Server erfordert für DLNA den LAB-Modus. Wechsle zu LAB oder aktualisiere BASSWIESN.",
      transport:"Keine gültige Serverantwort. Adresse und UPnP-Einstellungen prüfen."}
  };
  const state = {enabled:false, servers:[], server:"", history:[], page:null, busy:false, message:"", url:"", candidates:[], setup:false};
  const labels = () => window.BasswiesnI18n.scoped(copy);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const route = () => "/api/dlna/servers/" + encodeURIComponent(state.server);
  function clearPage() {
    state.history=[]; state.page=null;
  }
  function pageLabel(page,root) {
    const title=page.title || root;
    if(!page.items.length) return title;
    const range=page.items.length>1 ? "–"+(page.start+page.items.length) : "";
    return title+" · "+(page.start+1)+range+(page.total!=null ? " / "+page.total : "");
  }
  function serverLabel(server) {
    return state.servers.some(s=>s.id!==server.id && s.name===server.name)
      ? server.name+" · "+server.description_url : server.name;
  }
  // An ID can be reused after a rescan. Tie the choice to this one
  // catalogue observation, not to an ID, row number or server name.
  const choices = new WeakMap();
  const formats = new Set(["mp3", "aac", "flac", "wav", "m4a", "ogg", "wma"]);
  const reasons = new Set(["CHANNELS", "SAMPLE_RATE", "BIT_DEPTH", "CODEC", "PROTECTED"]);
  function properties(item, t) {
    const selected = choices.get(item);
    const meta = selected ? item.audio_by_format?.[selected] : item.audio;
    if (!meta) return "";
    const number = new Intl.NumberFormat(document.documentElement.lang || "en", {maximumFractionDigits: 3});
    const positive = n => Number.isSafeInteger(n) && n > 0;
    const values = [];
    if (formats.has(meta.format)) values.push(meta.format.toUpperCase());
    if (meta.codec && meta.codec !== meta.format) values.push(String(meta.codec).toUpperCase());
    if (positive(meta.bitrate_bps)) values.push(number.format(meta.bitrate_bps / 1000) + " kbit/s");
    if (positive(meta.sample_rate_hz)) values.push(number.format(meta.sample_rate_hz / 1000) + " kHz");
    if (positive(meta.bits_per_sample)) values.push(meta.bits_per_sample + " " + t.bit);
    if (positive(meta.channels)) values.push(meta.channels===1 ? "Mono" : meta.channels===2 ? "Stereo" : meta.channels+" "+t.channels);
    return values.length ? t.reported + ": " + values.join(" · ") : "";
  }
  function formatDetails(item, index, t, disabled) {
    if (item.kind !== "item") return "";
    const options = Array.isArray(item.available_formats) ? item.available_formats.filter(fmt=>formats.has(fmt)) : [];
    const select = item.importable && options.length>1
      ? '<label>'+esc(t.format)+'<select data-dlna-format="'+index+'" '+(disabled?"disabled":"")+'>'
        +'<option value="">'+esc(t.auto)+'</option>'
        +options.map(fmt=>'<option value="'+fmt+'" '+(fmt===choices.get(item)?"selected":"")+'>'+fmt.toUpperCase()+'</option>').join("")
        +'</select></label>' : "";
    const reason = !item.importable && reasons.has(item.reason)
      ? '<small class="dlna-reason">'+esc(t[item.reason])+'</small>' : "";
    return select+'<small data-dlna-audio>'+esc(properties(item,t))+'</small>'+reason;
  }
  function render() {
    const t=labels(), disabled=state.busy || !state.enabled;
    panel.innerHTML = '<h3>'+t.title+'</h3><p class="muted-copy">'+t.help+'</p>'
      +'<label class="toggle-line"><input id="dlna-enabled" type="checkbox" '+(state.enabled?"checked ":"")+(state.busy?"disabled":"")+">"+t.enable+"</label>"
      +'<details id="dlna-server-setup" '+(!state.servers.length||state.setup?"open":"")+'><summary>'+t.setup+'</summary><form id="dlna-connect-form" class="settings-form"><label>'+t.address
      +'<input id="dlna-description-url" type="url" maxlength="2048" placeholder="http://192.0.2.42:8200/rootDesc.xml" value="'+esc(state.url)+'" required '+(disabled?"disabled":"")+"></label>"
      +'<p class="muted-copy">'+t.note+'</p><button class="command primary" type="submit" '+(disabled?"disabled":"")+">"+t.connect+"</button></form>"
      +'<button class="command" data-dlna="search" '+(disabled?"disabled":"")+'>'+t.search+'</button>'
      +state.candidates.map((item,index)=>'<p>'+t.candidate+': <code>'+esc(item.description_url)+'</code> '
        +'<button class="command" data-dlna="choose" data-candidate="'+index+'" '+(disabled?"disabled":"")+'>'+t.choose+'</button></p>').join("")+'</details>'
      +'<div class="inline-actions"><label>'+t.server+'<select id="dlna-server-select" '+(disabled?"disabled":"")+'>'
      +state.servers.map(s=>'<option value="'+esc(s.id)+'" '+(s.id===state.server?"selected":"")+">"+esc(serverLabel(s))+"</option>").join("")
      +'</select></label><button class="command" data-dlna="browse" '+(disabled||!state.server?"disabled":"")+">"+t.browse+"</button>"
      +'<button class="command" data-dlna="forget" '+(state.busy||!state.server?"disabled":"")+">"+t.remove+"</button></div>"
      +'<p id="dlna-status" role="status" tabindex="-1" aria-live="polite">'+esc(state.busy?t.busy:t[state.message]||(!state.servers.length?t.empty:t.ready))+"</p>"
      +'<div class="inline-actions"><button class="command" data-dlna="back" '+(disabled||!state.history.length?"disabled":"")+">"+t.back+"</button>"
      +'<button class="command" data-dlna="root" '+(disabled||!state.server?"disabled":"")+">"+t.root+"</button></div>"
      +(state.page?'<p id="dlna-page" class="muted-copy" tabindex="-1"><strong>'+esc(pageLabel(state.page,t.root))+'</strong></p>':"")
      +'<div class="event-list" id="dlna-items">'+(state.page?.items || []).map((item,index)=>'<div class="event-row dlna-item"><div><strong>'+esc(item.title)
        +'</strong><small>'+esc([item.artist,item.album,...(item.audio?.format && item.importable?[]:item.formats),item.artwork_available?t.artwork:""].filter(Boolean).join(" · "))+'</small>'
        +formatDetails(item,index,t)+'</div><button class="command" data-dlna="'
        +(item.kind==="container"?"open":"import")+'" data-item="'+index+'" '+(disabled || item.kind!=="container"&&!item.importable?"disabled":"")+">"
        +(item.kind==="container"?t.open:item.importable?t.add:t.unsupported)+"</button></div>").join("")
      +(state.page && !state.page.items.length?'<p class="empty">'+(state.page.start?t.noMore:t.emptyFolder)+"</p>":"")+"</div>"
      +(state.page?.pagination_limited?'<p class="muted-copy">'+t.pageLimit+'</p>':
        state.page?.total===null && state.page.next_start!=null?'<p class="muted-copy">'+t.unknownTotal+'</p>':"")
      +'<button class="command" data-dlna="next" '+(disabled||state.page?.next_start==null?"disabled":"")+">"+t.next+"</button>";
  }
  function rememberSetup() {
    state.url=panel.querySelector("#dlna-description-url")?.value ?? state.url;
    state.setup=Boolean(state.servers.length && panel.querySelector("#dlna-server-setup")?.open);
  }
  let refreshPending=false;
  async function run(action, focus="") {
    if(state.busy) {
      // The global refresh stays usable during a folder read. Reconcile
      // servers before exposing any buttons; never queue a user write.
      if(action===load) refreshPending=true;
      return;
    }
    rememberSetup();
    state.busy=true; state.message=""; render();
    try {
      await perform(action);
      while(refreshPending) {
        refreshPending=false;
        await perform(load);
      }
    } finally {
      state.busy=false;
      render();
      // Re-rendering replaces the pressed button. Keep navigation near the
      // new page, but don't steal focus after the user has left the panel.
      if(focus && document.activeElement===document.body) {
        panel.querySelector(state.message?"#dlna-status":focus)?.focus();
      }
    }
  }
  async function perform(action) {
    try { await action(); }
    catch(error) {
      const code=error?.payload?.detail?.code || error?.payload?.error?.code;
      if(["DLNA_LIBRARY_MODE_REQUIRED","DLNA_MODE_REQUIRED","LAB_MODE_REQUIRED","DLNA_LAB_REQUIRED"].includes(code)) {
        clearPage();
        state.candidates=[];
        state.message=["LAB_MODE_REQUIRED","DLNA_LAB_REQUIRED"].includes(code)?"legacyMode":"modeRequired";
        return;
      }
      if(["ITEM_CHANGED","SERVER_IDENTITY_CHANGED","SERVER_NOT_FOUND","FEATURE_DISABLED","TRANSPORT_ERROR"].includes(code)) clearPage();
      if(code==="FEATURE_DISABLED") {state.enabled=false;state.candidates=[];}
      if(code==="SERVER_NOT_FOUND") {
        state.servers=state.servers.filter(server=>server.id!==state.server);
        state.server=state.servers[0]?.id || "";
      }
      state.message=code==="SERVER_NOT_FOUND"?"changed":code==="DISCOVERY_BUSY"?"cooldown":code==="SERVER_IDENTITY_CHANGED"?"identity":code==="FEATURE_DISABLED"?"disabled":
        code==="ITEM_CHANGED"?"stale":code==="HOST_NOT_CONFIGURED"?"hostMissing":code==="UNSUPPORTED_FORMAT"?"rejected":
        ["PROTECTED_TARGET","RADIO_TARGET","INVALID_ENDPOINT","CROSS_ORIGIN","CONNECTED_PEER_REJECTED"].includes(code)?"blocked":
        ["TRANSPORT_ERROR","HTTP_ERROR","SOAP_FAULT","INVALID_RESPONSE","CONTENT_DIRECTORY_NOT_UNIQUE",
          "MALFORMED_XML","INVALID_DESCRIPTION","INVALID_PAGINATION","RESPONSE_TOO_LARGE","ENCODING_REJECTED"].includes(code)?"transport":"error";
    }
  }
  async function load(connected=null) {
    const prior=connected || state.servers.find(s=>s.id===state.server);
    let data;
    try {
      data=await api.getJson("/api/dlna/servers");
      if(typeof data?.enabled!=="boolean" || !Array.isArray(data.servers)
          || data.servers.some(s=>!s?.id || !s.udn || !s.description_url)) throw new Error("invalid server list");
    } catch(error) {
      state.server=""; state.servers=[]; state.candidates=[]; state.enabled=false; clearPage();
      throw error;
    }
    state.enabled=data.enabled; state.servers=data.servers;
    if(!state.enabled) state.candidates=[];
    // Object IDs are only meaningful inside one particular ContentDirectory.
    // A concurrent forget or reconnect must never retarget an import/browse.
    const retained=prior && state.servers.some(s=>s.id===prior.id && s.udn===prior.udn
      && s.description_url===prior.description_url);
    state.server=retained ? prior.id : state.servers[0]?.id || "";
    if(!retained || !state.enabled || connected) clearPage();
    if(prior && !retained) state.message="changed";
    return retained && state.enabled;
  }
  // Servers may return fewer than 50 items, even with no total. Keep only the
  // location and directory revision, never an old list of importable tracks.
  function locationOf({object_id, start, update_id, title}) {
    return {object_id,start,update_id,title};
  }
  async function browse({object_id="0",start=0,update_id=null,title=""}={}, movement="root") {
    let page;
    try {
      page=await api.postJson(route()+"/browse",{object_id,start,count:50,expected_update_id:update_id});
      if(!Array.isArray(page?.items) || page.items.some(item=>!item?.id || !Array.isArray(item.formats)
         || !["item","container"].includes(item.kind)) || (page.start??0)!==start
         || (page.next_start!=null && (!page.items.length || page.next_start!==start+page.items.length))) {
        clearPage(); state.message="transport"; return;
      }
      if(update_id!=null && page.update_id!==update_id) {
        clearPage(); state.message="stale"; return;
      }
    } catch(error) {
      clearPage();
      throw error;
    }
    if(movement==="forward") state.history.push(locationOf(state.page));
    else if(movement==="back") state.history.pop();
    else state.history=[];
    state.page={...page,object_id,start,title};
  }
  async function setEnabled(value) {
    let result;
    try { result=await api.postJson("/api/dlna/settings",{enabled:value}); }
    catch(error) {
      if(error?.payload?.detail?.code) throw error;
    }
    if(result?.enabled!==value) {
      // The response can be lost after commit. Never repeat the write.
      await load();
      if(state.enabled!==value) state.message="error";
      return;
    }
    state.enabled=value;
    if(!value) {clearPage();state.candidates=[];}
  }
  async function forget() {
    const id=state.server;
    clearPage();
    let failure;
    try { await api.deleteJson(route()); }
    catch(error) { failure=error; }
    await load();
    if(state.servers.some(server=>server.id===id)) {
      throw failure || new Error("server still present");
    }
    state.message="";
  }
  panel.addEventListener("change", event=>{
    if(event.target.matches("[data-dlna-format]")) {
      const item=state.page?.items[Number(event.target.dataset.dlnaFormat)];
      const choice=event.target.value;
      if(state.busy || !item?.importable) return;
      if(choice && formats.has(choice) && item.available_formats.includes(choice)) choices.set(item,choice);
      else choices.delete(item);
      event.target.closest(".dlna-item").querySelector("[data-dlna-audio]").textContent=properties(item,labels());
      return;
    }
    if(event.target.id==="dlna-enabled") {
      const value=event.target.checked;
      run(()=>setEnabled(value),"#dlna-enabled");
    }
    if(event.target.id==="dlna-server-select") {
      state.server=event.target.value; clearPage(); state.message=""; render();
    }
  });
  panel.addEventListener("submit", event=>{
    if(event.target.id!=="dlna-connect-form") return;
    event.preventDefault();
    const description_url=panel.querySelector("#dlna-description-url").value;
    run(async()=>{
      const server=await api.postJson("/api/dlna/servers",{description_url,approve:true});
      clearPage();
      if(!server?.id || !server.udn || !server.description_url || !await load(server)) {
        state.message="changed";
        return;
      }
      state.setup=false; state.candidates=[]; await browse();
    },"#dlna-page");
  });
  panel.addEventListener("click", event=>{
    const button=event.target.closest("[data-dlna]");
    if(!button || button.disabled) return;
    const action=button.dataset.dlna, item=state.page?.items[Number(button.dataset.item)];
    if(action==="forget") {
      const target=state.servers.find(s=>s.id===state.server);
      if(!target || !window.confirm(target.name+"\n"+target.description_url+"\n\n"+labels().confirm)) return;
    }
    const focus=action==="choose"?"#dlna-connect-form button":
      ["browse","root","open","back","next"].includes(action)?"#dlna-page":"#dlna-status";
    run(async()=>{
      if(action==="search") {
        state.candidates=[];
        const result=await api.postJson("/api/dlna/library/discover",{approve:true});
        if(!Array.isArray(result?.candidates) || result.candidates.some(item=>!item?.description_url)) {
          throw new Error("invalid discovery");
        }
        state.candidates=result.candidates;
        state.message=state.candidates.length?"discovered":"noResults";
      }
      if(action==="choose") state.url=state.candidates[Number(button.dataset.candidate)]?.description_url || state.url;
      if(action==="forget") await forget();
      if(action==="browse" || action==="root") await browse();
      if(action==="open") await browse({object_id:item.id,title:item.title},"forward");
      if(action==="back") await browse(state.history.at(-1),"back");
      if(action==="next") await browse({...locationOf(state.page),start:state.page.next_start},"forward");
      if(action==="import") {
        if(!item?.importable || !/^[a-f0-9]{64}$/.test(item.revision)) {clearPage();state.message="stale";return;}
        const request={object_id:item.id,approve:true,expected_revision:item.revision};
        if (choices.has(item)) request.format=choices.get(item);
        let receipt;
        try {receipt=await api.postJson(route()+"/items",request);}
        catch(error) {
          if(error?.payload?.detail?.code || error?.payload?.error?.code) throw error;
          state.message="unconfirmed";
          return;
        }
        if(!Number.isSafeInteger(receipt?.station_id) || receipt.station_id<=0 || (request.format && request.format!==receipt.format)
          || receipt.radio_contacted!==false
          || receipt.presets_changed!==false || receipt.playback_verified!==false) {
          state.message="unconfirmed";
          return;
        }
        try { if(typeof window.refreshStations==="function") await window.refreshStations(); }
        catch {state.message="reload";return;}
        state.message="added";
      }
    },focus);
  });
  new MutationObserver(()=>{
    rememberSetup();
    render();
  }).observe(document.documentElement,{attributes:true,attributeFilter:["lang"]});
  document.getElementById("reload-media")?.addEventListener("click",()=>run(load));
  render(); run(load);
})();

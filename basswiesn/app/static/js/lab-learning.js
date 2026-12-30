/* Synthetic LAB practice and app-only profiles. No radio IDs or radio APIs. */
(() => {
  "use strict";
  const panel=document.querySelector("#lab-learning");
  if(!panel) return;
  panel.dataset.authoredCopy="true";
  const base="/api/lab/learning", keys=["station","artist","title","clock","other"];
  const w=key=>window.BasswiesnI18n.word302(key);
  const esc=value=>String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const active=()=>document.body.classList.contains("lab-mode");
  // A local observation aid, independent of the simulator's API and saved profiles.
  const led = {group:"", pattern:"", context:""};
  const ledGroups = {
    wifi: ["whiteFlash", "white", "amberFlash", "amber"],
    bluetooth: ["bluePulse", "whiteFlash", "white"],
    aux: ["white"],
    source: ["white", "whiteFlash", "amber", "amberFlash"],
  };
  const ledWords = {
    de: {
      title:"LED-Hilfe", note:"Nur deine Beobachtung zählt. Keine Live-Abfrage, keine Speicherung. Eine Farbe allein reicht nicht für eine Diagnose.",
      group:"Anzeigegruppe", pattern:"Farbe und Muster", context:"Was war direkt davor?",
      choose:"Bitte wählen", unknown:"Unklar oder anders", none:"Nicht bekannt",
      wifi:"WLAN", bluetooth:"Bluetooth", aux:"AUX", source:"SoundTouch (Quelle)",
      whiteFlash:"Weiß blinkend", white:"Weiß durchgehend", amberFlash:"Gelborange blinkend",
      amber:"Gelborange durchgehend", bluePulse:"Blau pulsierend",
      start:"Einschalten", preset:"Preset-Taste", zone:"Gruppenwechsel", volume:"Lautstärke geändert", system:"Systemupdate",
      check:"Was prüfen?", unclear:"Beobachte, welche Anzeige nach dem Bedienhinweis weiter leuchtet oder blinkt. Aus einer dunklen LED allein lässt sich kein Fehler ableiten.",
      wifi_whiteFlash:"Weißes Blinken kann einen Verbindungsversuch oder ein Update begleiten. Prüfe den zeitlichen Zusammenhang, nicht nur den Blinkrhythmus.",
      wifi_white:"Das passt zu einer WLAN-Verbindung. Ob das Internet erreichbar ist, bleibt offen.",
      wifi_amberFlash:"Das kann auf eine getrennte WLAN-Verbindung hinweisen. Prüfe, ob das bekannte Netz verfügbar ist.",
      wifi_amber:"Das passt zur WLAN-Einrichtung oder einer fehlenden Konfiguration. Wurde die Einrichtung bereits abgeschlossen?",
      bluetooth_bluePulse:"Das passt zur Kopplung. Ist das Radio in der Bluetooth-Liste des Zuspielers sichtbar?",
      bluetooth_whiteFlash:"Das kann ein Verbindungsversuch sein. Prüfe die Geräteauswahl am Zuspieler.",
      bluetooth_white:"Das passt zu einer Bluetooth-Verbindung. Prüfe am Zuspieler, wohin er den Ton sendet.",
      aux_white:"Das passt zur Auswahl von AUX. Prüfe Kabel und Wiedergabe am Zuspieler.",
      source_white:"Die Quelle könnte ausgewählt sein. Ein Licht belegt keinen hörbaren Ton.",
      source_whiteFlash:"Das kann beim Laden oder als Tastenrückmeldung auftreten. Hält das Blinken nach der Bedienung an?",
      source_amber:"Das passt zu einer Quelle ohne laufende Wiedergabe. War Musik zu erwarten?",
      source_amberFlash:"Ein leerer Presetplatz, eine Quellen- oder Gruppenstörung und ein kritischer Fehler können ähnlich aussehen. Beachte den Auslöser und weitere Hinweise.",
      after_start:"Ein weißes Lauflicht über alle vier Anzeigen gehört zum Start. Beobachte das Muster danach.",
      after_preset:"Prüfe, welcher Sender für die gedrückte Taste hinterlegt ist.",
      after_zone:"Vergleiche die vorgesehenen Gruppenmitglieder. Eine einzelne LED bestätigt die Gruppe nicht.",
      after_volume:"Die Lautstärkerückmeldung kann die Quellenanzeige kurz überlagern. Sie zeigt keinen Zahlenwert.",
      after_system:"Ein Update kann die WLAN-Anzeige übernehmen. Den Vorgang nicht unterbrechen und das Muster erst danach beurteilen.",
    },
    en: {
      title:"LED guide", note:"Based on your observations only. No live checks or saved selections. Colour alone cannot identify a fault.",
      group:"Indicator", pattern:"Colour and pattern", context:"What happened just before?",
      choose:"Select one", unknown:"Unclear or different", none:"Not sure",
      wifi:"Wi-Fi", bluetooth:"Bluetooth", aux:"AUX", source:"SoundTouch (source)",
      whiteFlash:"Flashing white", white:"Steady white", amberFlash:"Flashing amber",
      amber:"Steady amber", bluePulse:"Pulsing blue",
      start:"Power on", preset:"Preset button", zone:"Group change", volume:"Volume change", system:"System update",
      check:"What to check", unclear:"Watch which light stays on or keeps flashing after the brief feedback ends. An unlit indicator alone does not establish a fault.",
      wifi_whiteFlash:"Flashing white can accompany a connection attempt or an update. Check when it started, not just how quickly it flashes.",
      wifi_white:"This is consistent with a Wi-Fi connection. It does not confirm internet access.",
      wifi_amberFlash:"Wi-Fi may have disconnected. Check whether the usual network is available.",
      wifi_amber:"This can occur during Wi-Fi setup or before configuration. Was setup completed?",
      bluetooth_bluePulse:"This can occur during pairing. Is the radio visible in the Bluetooth list on your player?",
      bluetooth_whiteFlash:"The radio may be connecting. Check the selected device on your player.",
      bluetooth_white:"This fits a Bluetooth connection. Check where your player is sending audio.",
      aux_white:"This fits AUX selection. Check the cable and playback on your player.",
      source_white:"The source may be selected. A light does not confirm audible sound.",
      source_whiteFlash:"Loading or button feedback can look like this. Does the flashing continue after the button press?",
      source_amber:"This can occur when the source is not playing. Were you expecting music?",
      source_amberFlash:"An empty preset, a source or group problem and a critical error can look similar. Note what happened first and any other warnings.",
      after_start:"A white light moving across all four indicators is a startup pattern. Watch what follows.",
      after_preset:"Check which station is assigned to the button you pressed.",
      after_zone:"Compare the intended group members. One light cannot confirm the group.",
      after_volume:"Volume feedback can briefly override a source indicator. It does not show a numeric level.",
      after_system:"An update may take over the Wi-Fi indicator. Do not interrupt it. Reassess the pattern afterwards.",
    },
  };
  const ledLang=()=>document.documentElement.lang==="de"?"de":"en";
  function ledOptions(values,selected,placeholder="choose") {
    const words=ledWords[ledLang()];
    return ["",...values].map(k=>`<option value="${k}" ${k===selected?"selected":""}>${esc(words[k||placeholder])}</option>`).join("");
  }
  function ledPatterns() {
    return ledOptions([...(ledGroups[led.group]||[]),"unknown"],led.pattern);
  }
  function ledAdvice() {
    const words=ledWords[ledLang()];
    const context=words["after_"+led.context];
    // System activity can own the indicator; don't infer a source or Wi-Fi fault.
    const tip=["system","start"].includes(led.context) || !led.pattern ? "" : words[led.group+"_"+led.pattern]||words.unclear;
    return tip||context ? `<strong>${esc(words.check)}</strong><p>${[tip,context].filter(Boolean).map(esc).join(" ")}</p>` : "";
  }
  function ledGuide() {
    const lang=ledLang(), words=ledWords[lang];
    const open=active() && panel.querySelector("#learning-led")?.open;
    return `<details id="learning-led" lang="${lang}" class="advanced-section" ${open?"open":""}>
      <summary id="learning-led-toggle">SoundTouch 10 · ${words.title} (27.0.6)</summary>
      <p>${esc(words.note)}</p>
      <div class="learning-grid">
        <label>${words.group}<select id="learning-led-group">${ledOptions(Object.keys(ledGroups),led.group)}</select></label>
        <label>${words.pattern}<select id="learning-led-pattern" ${led.group?"":"disabled"}>${ledPatterns()}</select></label>
        <label>${words.context}<select id="learning-led-context">${ledOptions(["start","preset","zone","volume","system"],led.context,"none")}</select></label>
      </div>
      <div id="learning-led-result" role="status" aria-atomic="true">${ledAdvice()}</div>
    </details>`;
  }
  panel.addEventListener("change",e=>{
    if(!active() || !e.target.closest("#learning-led")) return;
    if(e.target.id==="learning-led-group") {
      led.group=e.target.value;
      led.pattern="";
      const pattern=panel.querySelector("#learning-led-pattern");
      pattern.innerHTML=ledPatterns();
      pattern.disabled=!led.group;
    } else if(e.target.id==="learning-led-pattern") led.pattern=e.target.value;
    else if(e.target.id==="learning-led-context") led.context=e.target.value;
    panel.querySelector("#learning-led-result").innerHTML=ledAdvice();
  });
  const s={open:false,busy:false,scenarios:[],scenario:"network_loss",result:null,profiles:[],
    fields:["station","artist","title","clock"],order:[...keys],name:"",preview:null,sample:"normal",message:""};
  const button=(id,key,disabled=false,extra="")=>`<button id="${id}" type="button" class="command" ${disabled||s.busy?"disabled":""} ${extra}>${esc(w(key))}</button>`;
  const layout=()=>({fields:s.order.filter(k=>s.fields.includes(k)),field_order:[...s.order]});
  async function request(path,body,method="POST") {
    const response=await (window.BasswiesnAuth?.fetch || window.fetch)(base+path,body===undefined?{cache:"no-store"}:{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    const data=await response.json();
    if(!response.ok) throw Object.assign(new Error("request failed"),{code:data?.detail?.code});
    return data;
  }
  function render() {
    const focus=panel.contains(document.activeElement)?document.activeElement.id:null;
    panel.setAttribute("aria-busy",String(s.busy));
    panel.innerHTML=`<h3>${esc(w("learning"))}</h3><p>${esc(w("inert"))}</p>${button("learning-open","open")}
      <p id="learning-status" role="status" aria-live="polite">${esc(w(s.busy?"busy":s.message))}</p>
      <details><summary>${esc(w("meaning"))}</summary><p>${esc(w("help_learning"))}</p></details>
      ${ledGuide()}`;
    if(!s.open) {
      if(focus) document.getElementById(focus)?.focus();
      return;
    }
    const result=s.result;
    panel.innerHTML+=`<div class="learning-grid"><section><h4>${esc(w("simulator"))}</h4>
      <strong class="simulation-badge">${esc(w("simulated"))}</strong>
      <label>${esc(w("scenario"))}<select id="learning-scenario" ${s.busy?"disabled":""}>${s.scenarios.map(row=>`<option value="${esc(row.id)}" ${row.id===s.scenario?"selected":""}>${esc(w(row.id))}</option>`).join("")}</select></label>
      <div class="button-row">${button("learning-reset","reset")}${button("learning-next","next",!result||result.step+1>=result.steps)}</div>
      <div id="learning-result" role="status" aria-live="polite">${result?`<h5>${esc(w("observed"))} ${result.step+1} / ${result.steps}</h5><p>${esc(w(result.phase))}</p>
      ${result.diagnosis.observations.map(o=>`<details><summary>${esc(w("meaning"))} · ${esc(o.layer)}</summary><p>${esc(w(o.meaning==="stopped"?"stopped_meaning":o.meaning))}</p><h5>${esc(w("next_step"))}</h5><p>${esc(w(o.next_step))}</p><p>${esc(w(o.not_proven))}</p></details>`).join("")}
      ${result.zone?`<p>${esc(w("join_unknown"))}</p>`:""}<p>${esc(w("first_event"))}</p>`:""}</div>
      </section><section><h4>${esc(w("profiles"))}</h4><p>${esc(w("profile_note"))}</p>
      <label>${esc(w("profile_name"))}<input id="learning-name" maxlength="40" value="${esc(s.name)}" ${s.busy?"disabled":""}></label>
      <fieldset ${s.busy?"disabled":""}><legend>${esc(w("fields"))}</legend>${s.order.map((key,index)=>`<div class="profile-field"><label><input id="learning-field-${key}" type="checkbox" data-field="${key}" ${s.fields.includes(key)?"checked":""}>${esc(w(key))}</label><div>${button("learning-up-"+key,"up",index===0,`data-move="-1" data-field="${key}" aria-label="${esc(w(key)+": "+w("up"))}"`)}${button("learning-down-"+key,"down",index===4,`data-move="1" data-field="${key}" aria-label="${esc(w(key)+": "+w("down"))}"`)}</div></div>`).join("")}</fieldset>
      <label>${esc(w("preview"))}<select id="learning-sample" ${s.busy?"disabled":""}>${["normal","missing","long"].map(k=>`<option value="${k}" ${k===s.sample?"selected":""}>${esc(w(k))}</option>`).join("")}</select></label>
      <div class="button-row">${button("learning-preview","preview")}${button("learning-save","save")}</div>
      <p>${esc(w("preview_note"))}</p><output id="learning-preview-output" aria-live="polite">${esc(s.preview?.title??"")}</output>
      <h5>${esc(w("saved"))}</h5>${s.profiles.length?s.profiles.map((p,index)=>`<div class="event-row"><strong>${esc(p.name)}</strong><div class="button-row">${button("learning-load-"+index,"load",false,`data-profile="${index}" data-action="load"`)}${button("learning-remove-"+index,"remove",false,`data-profile="${index}" data-action="remove"`)}</div></div>`).join(""):`<p>${esc(w("no_profiles"))}</p>`}
      </section></div>`;
    if(focus) document.getElementById(focus)?.focus();
  }
  async function run(action) {
    if(s.busy||!active()) return;
    s.busy=true; s.message=""; render();
    try {await action();}
    catch(error) {s.message=window.Basswiesn302Catalogs.en[error.code]?error.code:"failed";}
    finally {s.busy=false; if(!active()) {s.open=false;s.result=null;} render();}
  }
  async function simulation(step=0) {
    // The displayed, verified result is the cursor. A failed request must not consume a step.
    const r=await request("/simulator",{scenario:s.scenario,step});
    if(r?.scenario!==s.scenario || r.step!==step || !Number.isSafeInteger(r.steps) || r.steps<=step ||
       r.synthetic!==true || r.radio_contacted!==false || r.state_saved!==false ||
       r.recovery_executed!==false || r.audible_output_verified!==false || typeof r.phase!=="string" ||
       !Array.isArray(r.diagnosis?.observations) || r.diagnosis.observations.some(o=>!o || typeof o!=="object")) {
      throw new Error("invalid simulation response");
    }
    s.result=r;
  }
  async function profiles() {s.profiles=(await request("/display-profiles")).items;}
  panel.addEventListener("input",e=>{if(e.target.id==="learning-name")s.name=e.target.value;});
  panel.addEventListener("change",e=>{
    if(e.target.id==="learning-scenario") {s.scenario=e.target.value;s.result=null;run(simulation);}
    if(e.target.id==="learning-sample") {s.sample=e.target.value;s.preview=null;render();}
    if(e.target.matches('input[data-field]')) {const key=e.target.dataset.field;s.fields=s.order.filter(k=>k===key?e.target.checked:s.fields.includes(k));s.preview=null;render();}
  });
  panel.addEventListener("click",e=>{
    const b=e.target.closest("button");
    if(!b||b.disabled||s.busy||!active()) return;
    if(b.dataset.move) {
      const index=s.order.indexOf(b.dataset.field),next=index+Number(b.dataset.move);
      if(index<0||next<0||next>=s.order.length) return;
      [s.order[index],s.order[next]]=[s.order[next],s.order[index]];s.preview=null;render();
      const moved=document.getElementById(b.id);(moved?.disabled?document.getElementById("learning-field-"+b.dataset.field):moved)?.focus();return;
    }
    if(b.dataset.action==="load") {
      const p=s.profiles[Number(b.dataset.profile)];if(!p)return;
      s.name=p.name;s.fields=[...p.fields];s.order=[...p.field_order];s.preview=null;render();return;
    }
    if(b.dataset.action==="remove"&&!window.confirm(w("delete_question"))) return;
    run(async()=>{
      if(b.id==="learning-open") {s.scenarios=(await request("/simulator")).scenarios;await profiles();s.open=true;await simulation();}
      if(b.id==="learning-reset") await simulation();
      if(b.id==="learning-next" && s.result) await simulation(s.result.step+1);
      if(b.id==="learning-preview") {
        s.preview=null;
        const r=await request("/display-preview",{...layout(),scenario:s.sample});
        if(r?.synthetic!==true || r.radio_contacted!==false || r.native_layout_verified!==false ||
           typeof r.title!=="string" || r.limit!==256 || [...r.title].length>r.limit) throw new Error("invalid preview");
        s.preview=r;
      }
      if(b.id==="learning-save") {
        if(!s.name.trim()) {s.message="profile_name";return;}
        await request("/display-profiles",{name:s.name.trim(),...layout()});await profiles();s.message="saved_ok";
      }
      if(b.dataset.action==="remove") {const p=s.profiles[Number(b.dataset.profile)];await request("/display-profiles/"+p.id,{revision:p.revision},"DELETE");await profiles();s.message="deleted";}
    });
  });
  new MutationObserver(render).observe(document.documentElement,{attributes:true,attributeFilter:["lang"]});
  new MutationObserver(()=>{
    if(!active()){
      led.group=led.pattern=led.context="";
      s.open=false;s.result=null;render();
    }
  }).observe(document.body,{attributes:true,attributeFilter:["class"]});
  render();
})();

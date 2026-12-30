import {connect,controls,facts,unit} from "./observe.mjs";
import {audioFileHeader} from "./stream-header.mjs";
import {renderEnvironment,updateDisplay} from "./environment.mjs";

function duration(s) {
  if (!Number.isSafeInteger(s)||s<0) return "—";
  return [Math.floor(s/3600), Math.floor(s/60)%60,s%60].map(v=>String(v).padStart(2,"0")).join(":");
}
export function render(ctx) {
  const {root, esc, t, id, signal} = ctx;
  root.innerHTML=`<div class="tools-grid">
    <article class="tools-card"><h4>${t("Jetzt läuft","Now playing")}</h4>
    ${id?controls(t):t("Zuerst ein Radio einrichten.","Set up a radio first.")}
    <div data-track></div></article>
    <article class="tools-card"><h4>${t("Stream & Qualität","Stream & quality")}</h4>
    <div data-format>${t("Nach dem Auslesen werden nur gemeldete Werte angezeigt.","Only reported values appear after a read.")}</div>
    <details><summary>${t("Lokale Audiodatei prüfen","Inspect local audio file")}</summary>
      <label>MP3 / AAC / FLAC<input type="file" accept=".mp3,.aac,.flac"></label>
      <small>${t("Nur Dateikopf im Browser, kein Upload. MP3-Bitrate des ersten Frames.",
        "Header only in this browser, no upload. MP3 bitrate of the first frame.")}</small>
      <div role="status" data-file></div></details></article>
    <article class="tools-card" data-environment></article></div>`;
  const format = (r) => facts([[t("Codec","Codec"),r.codec],[t("Bitrate","Bitrate"),unit(r.bitrate_kbps,"kbit/s")],
    [t("Abtastrate","Sample rate"),unit(r.sample_rate_hz,"Hz")]],esc);
  const environment=root.querySelector("[data-environment]");
  void renderEnvironment(ctx,environment);
  if(id) connect(ctx,r=>{
    updateDisplay(environment,r);
    const track = root.querySelector("[data-track]");
    const stream = root.querySelector("[data-format]");
    track.replaceChildren();stream.replaceChildren();
    if (!r) return;
    if(/^\/api\/artwork-cache\/[a-f0-9]{64}$/.test(r.art||"")) {
      const img = new Image(120,120);
      img.alt=t("Albumcover","Album art");
      img.onerror=()=>img.remove();
      img.src=r.art;
      track.append(img);
    }
    const metadata = r.is_advertisement===true
      ? [[t("Inhalt","Content"),t("Werbung · vom Anbieter gekennzeichnet","Advertisement · marked by the provider")]]
      : [
      [t("Titel","Track"),r.title],[t("Interpret","Artist"),r.artist],[t("Album","Album"),r.album],
      [t("Position / Dauer","Position / length"),duration(r.elapsed_seconds)+" / "+duration(r.total_seconds)],
    ];
    track.insertAdjacentHTML("beforeend", `<h4>${esc(r.station||r.source)}</h4>${facts([...metadata,
      [t("Quelle","Source"),r.source],[t("Status","Status"),r.status]],esc)}`);
    stream.innerHTML=format(r)+facts([[t("Katalog-Codec","Catalogue codec"),r.catalog_codec],
      [t("Gespeicherter Stream-Host","Saved stream host"),r.origin],[t("Antwortzeit","Response time"),unit(r.observed_ms,"ms")]],esc);
  });
  const input=root.querySelector("input[type=file]");
  input.onchange=async()=>{
    const file=input.files[0], output=root.querySelector("[data-file]");
    output.replaceChildren();
    if(!file) return;
    let data;
    try { data=await audioFileHeader(file); }
    catch { data=null; }
    if(!signal.aborted && file===input.files[0]) output.innerHTML=data?format(data):t("Format nicht erkannt.","Unknown format.");
  };
}

/** Static comparison only. Model names are not evidence of an installed variant. */
const profiles = [
  { model: "20", variant: "spotty", platforms: "SCM / SM2", compensation: 0, initial: 30, timer: null },
  { model: "30", variant: "mojo", platforms: "SCM / SM2", compensation: 5500, initial: 30, timer: null },
  { model: "Portable", variant: "taigan", platforms: "SCM", compensation: 0, initial: 50, timer: 1080 },
];

function readSetting(root, copy) {
  function one(name) {
    const rows = Array.from(root.children).filter(el => el.tagName === name);
    if (rows.length !== 1 || rows[0].children.length) throw Error();
    return rows[0].textContent;
  }
  if (root.tagName === "volume") {
    const raw = one("actualvolume");
    if (!/^[0-9]{1,3}$/.test(raw) || Number(raw) > 100) throw Error();
    return copy("Lautstärke am Radio: ", "Radio volume: ") + Number(raw) + " / 100";
  }
  if (root.tagName === "systemtimeout") {
    const value = root.textContent.trim();
    if (root.children.length === 0 && /^[0-9]{1,4}$/.test(value) && Number(value) <= 1440)
      return copy("Standby-Timer: ", "Standby timer: ") + Number(value) + " min";
    if (root.children.length !== 1 || Array.from(root.childNodes).some(n => n.nodeType === 3 && n.textContent.trim())) throw Error();
    const enabled = one("powersaving_enabled").trim();
    if (!["true", "false", "0", "1"].includes(enabled)) throw Error();
    return ["true", "1"].includes(enabled)
      ? copy("Energiesparen: Ein", "Power saving: On")
      : copy("Energiesparen: Aus", "Power saving: Off");
  }
  if (root.tagName === "rebroadcastlatencymode" && !root.children.length && !root.textContent.trim()) {
    const mode = root.getAttribute("mode");
    if (["SYNC_TO_ZONE", "SYNC_TO_ROOM"].includes(mode))
      return copy("Synchronisationsmodus: ", "Sync mode: ") + mode;
  }
  throw Error();
}

export function mountAudioProfiles({ node, panel, copy, xmlPicker }) {
  const section = panel(copy("Modelle vergleichen · Energie, Latenz und Pegel", "Compare models · power, latency and level"),
    copy("Firmware 27.0.6 · Statische Referenzwerte, keine Messung deiner Radios. Fehlende Angaben bedeuten nicht null.",
      "Firmware 27.0.6 · Static reference values, not measurements of your radios. Missing values do not mean zero."));
  const cards = node(section, "div", "", "provider-audio-profiles");
  cards.className = "provider-status-grid";
  for (const profile of profiles) {
    const box = node(cards, "article");
    box.className = "provider-card";
    node(box, "strong", "SoundTouch " + profile.model);
    node(box, "small", profile.variant + " · " + profile.platforms);
    node(box, "div", copy("Lautstärkevorgabe: ", "Volume default: ") + profile.initial);
    node(box, "div", copy("Verzögerungskorrektur: ", "Delay compensation: ") + profile.compensation);
    node(box, "div", copy("Tiefschlaf-Timer: ", "Low-power timer: ") + (profile.timer ?? copy("keine Angabe", "not specified")));
  }
  node(section, "p", copy(
    "Die Korrektur und der Tiefschlaf-Timer sind Rohwerte ohne gesicherte Zeiteinheit. Der Timer ist nicht der Standby-Wert aus /systemtimeout. Ob Energiesparen aktiv ist, muss das Radio melden.",
    "Compensation and low-power timer are raw values without verified time units. The timer is not the standby value from /systemtimeout. Check the radio's own power-saving report."));
  node(section, "p", copy(
    "Alle drei Profile: Pegelfaktor WLAN 0,398 / AUX 1, Pufferziel 1802 / 901. Das sind keine Lautstärkeprozente oder Millisekunden. Vergleiche bei Pegelunterschieden dieselbe Aufnahme bei gleicher Radiolautstärke. Keine automatische Anhebung.",
    "All three profiles: Wi-Fi level factor 0.398 / AUX 1, buffer targets 1802 / 901. These are not volume percentages or milliseconds. Compare the same recording at the same radio volume. No automatic gain adjustment."));
  xmlPicker(section, copy("Gespeicherte Meldung · /systemtimeout, /rebroadcastlatencymode oder /volume",
    "Saved report · /systemtimeout, /rebroadcastlatencymode or /volume"),
    "provider-audio-xml", "provider-audio-reported", readSetting);
}

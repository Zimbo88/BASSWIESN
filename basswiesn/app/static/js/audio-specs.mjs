// The format sheet describes the firmware examined, not the current user's
// hardware. It must not depend on device discovery, the LAB flag or a NAS.
const titles = {
  de: "Technische Daten · Audioformate", en: "Technical specifications · Audio formats",
  fr: "Caractéristiques techniques · Formats audio", es: "Datos técnicos · Formatos de audio",
  it: "Dati tecnici · Formati audio", pt: "Dados técnicos · Formatos de áudio",
  nl: "Technische gegevens · Audioformaten", da: "Tekniske data · Lydformater",
  sv: "Tekniska data · Ljudformat", no: "Tekniske data · Lydformater",
  fi: "Tekniset tiedot · Äänimuodot", pl: "Dane techniczne · Formaty audio",
  cs: "Technické údaje · Zvukové formáty", sk: "Technické údaje · Zvukové formáty",
  hu: "Műszaki adatok · Hangformátumok", ro: "Date tehnice · Formate audio",
  bg: "Технически данни · Аудиоформати", hr: "Tehnički podaci · Audioformati",
  sl: "Tehnični podatki · Zvočni formati", el: "Τεχνικά στοιχεία · Μορφές ήχου",
  tr: "Teknik özellikler · Ses biçimleri", ru: "Технические данные · Аудиоформаты",
  uk: "Технічні дані · Аудіоформати", ja: "技術仕様 · 音声形式", zh: "技术规格 · 音频格式",
  ko: "기술 사양 · 오디오 형식", th: "ข้อมูลทางเทคนิค · รูปแบบเสียง", "zh-Hant": "技術規格 · 音訊格式"
};

const rates = {
  mpeg1: "32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320 kbit/s",
  mpeg2: "8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160 kbit/s"
};
const copy = {
  de: {
    firmware: "Die untersuchte Firmware 27.0.6 für SoundTouch 20, 30 und Portable enthält Decoder für diese Formate. Die MP3-Werte stammen aus ihren Bitratentabellen.",
    library: "Die DLNA-Musikbibliothek in Standard und LAB leitet geeignete, ungeschützte Dateien ohne Umwandlung weiter. Für den ersten Test empfehlen wir Stereo mit 44,1 oder 48 kHz.",
    formats: [
      ["MP3 · MPEG-1", rates.mpeg1],
      ["MP3 · MPEG-2 / 2.5", rates.mpeg2],
      ["AAC / HE-AAC", "AAC im ADTS-Stream. M4A-Dateien werden separat geprüft."],
      ["M4A", "AAC, HE-AAC oder Apple Lossless (ALAC). Die Dateiendung allein reicht nicht."],
      ["FLAC", "Stereo, kein Mono. Für den getesteten SoundTouch 30 empfehlen wir 16 Bit. 24 Bit sind importierbar, aber nicht zuverlässig abspielbar."],
      ["WAV", "PCM, empfohlen: 16 Bit (Stereo, 48 kHz: 1.536 kbit/s). 24 Bit sind importierbar, scheiterten aber am getesteten SoundTouch 30."],
      ["Ogg", "Vorbis, kein Opus."],
      ["WMA", "Standardprofil, kein WMA Lossless."]
    ],
    limits: "Die Bibliothek akzeptiert höchstens zwei Kanäle und schließt gemeldete Abtastraten ab 96 kHz vorsorglich aus. Bei mehreren Angeboten kannst du das Format wählen. Beim Import prüft BASSWIESN für FLAC, WAV, M4A, Ogg und WMA zusätzlich den Dateikopf.",
    evidence: "DLNA-Hörtests am SoundTouch 30 (27.0.6.46330.5043500): 79 Dateien mit Ton und Titelanzeige. Für FLAC und WAV 16 Bit wählen. Das Radio brach bei 24 Bit ab (44,1 und 48 kHz, bei FLAC auch 88,2 kHz). ALAC spielte auch mit 24 Bit. Andere Modelle sind damit nicht geprüft."
  },
  en: {
    firmware: "The examined firmware 27.0.6 for SoundTouch 20, 30 and Portable contains decoders for these formats. MP3 values come from the firmware’s bitrate tables.",
    library: "The DLNA library in Standard and LAB relays eligible, unprotected files without conversion. For a first test, use stereo at 44.1 or 48 kHz.",
    formats: [
      ["MP3 · MPEG-1", rates.mpeg1],
      ["MP3 · MPEG-2 / 2.5", rates.mpeg2],
      ["AAC / HE-AAC", "AAC in an ADTS stream. M4A files are checked separately."],
      ["M4A", "AAC, HE-AAC or Apple Lossless (ALAC). The file extension alone is not enough."],
      ["FLAC", "Stereo only. We recommend 16 bits for the tested SoundTouch 30. Importing 24-bit files is possible, but playback is unreliable."],
      ["WAV", "PCM, preferably 16-bit (stereo, 48 kHz: 1,536 kbit/s). 24-bit files could be imported but failed on the tested SoundTouch 30."],
      ["Ogg", "Vorbis, not Opus."],
      ["WMA", "Standard profile, not WMA Lossless."]
    ],
    limits: "The library allows up to two channels and excludes reported sample rates of 96 kHz or higher as a precaution. If the server offers several formats, you can choose one. When importing FLAC, WAV, M4A, Ogg or WMA, BASSWIESN also checks the file header.",
    evidence: "Listening tests on SoundTouch 30 (27.0.6.46330.5043500): 79 DLNA files played with audible sound and track information. Choose 16-bit FLAC and WAV. The radio stopped on 24-bit files at 44.1 and 48 kHz, and on FLAC at 88.2 kHz. ALAC also played at 24 bits. Other models were not tested here."
  }
};

function renderSpecs() {
  const language = document.documentElement.lang;
  const titleLanguage = Object.hasOwn(titles, language) ? language : "en";
  const bodyLanguage = language === "de" ? "de" : "en";
  const text = copy[bodyLanguage];
  for (const panel of document.querySelectorAll("details.audio-specs")) {
    if (panel.lang === titleLanguage) continue;
    panel.lang = titleLanguage;
    // Keep the summary (and keyboard focus) when changing languages.
    const summary = panel.querySelector("summary") ?? document.createElement("summary");
    if (!summary.parentNode) panel.append(summary);
    summary.textContent = titles[titleLanguage];
    const formats = document.createElement("span");
    formats.className = "audio-specs-formats";
    formats.textContent = "DLNA: MP3 · AAC / HE-AAC · M4A (AAC / ALAC) · FLAC · WAV (PCM) · Ogg Vorbis · WMA";
    summary.append(formats);
    const body = panel.querySelector("section") ?? document.createElement("section");
    if (!body.parentNode) panel.append(body);
    body.lang = bodyLanguage;
    body.innerHTML = `<p>${text.library}</p><p><strong>${text.evidence}</strong></p><p>${text.firmware}</p>
      <dl>${text.formats.map(([title, detail]) =>
        `<div><dt>${title}</dt><dd>${detail}</dd></div>`).join("")}</dl>
      <p>${text.limits}</p>`;
    panel.hidden = false;
  }
}
renderSpecs();
new MutationObserver(renderSpecs).observe(document.documentElement, {attributeFilter: ["lang"]});

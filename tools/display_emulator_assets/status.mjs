import {planStatus, statusCases} from './status-model.mjs';

// Editorial proposals, not a radio lookup table. A string id does not
// identify the active firmware screen, the locale or the hardware profile.
const designs = [
  ['Einrichtung statt Download', 'Grafik · Anzeige 19', 'Einrichtung', 'BASSWIESN öffnen', 'Auf dem Telefon oder PC die lokale Oberfläche öffnen. Kein App-Store und keine erfundene Adresse.'],
  ['Einrichtung fortsetzen', 'Text 30 · Anzeige 20', 'Setup öffnen', 'Radio auswählen', 'Nur für ein bekanntes System. Kein Erfolg, solange die Einrichtung nicht bestätigt ist.'],
  ['Eingeschaltet, noch ohne Quelle', 'Text 110 · Zustand 27 → Bildschirm 21', 'Preset wählen', 'Taste 1 bis 6', 'Die Bedientasten stehen im Vordergrund. Weder automatisch abspielen noch eine Taste simulieren.'],
  ['Musikauswahl', 'Text 1', 'Musik wählen', 'Sender öffnen', 'Den veralteten Verweis auf eine App durch den nächsten sinnvollen Schritt ersetzen.'],
  ['Einrichtung unvollständig', 'Text 129', 'Setup offen', 'Setup fortsetzen', 'Die Anzeige allein kann eine fehlende Registrierung nicht beheben.'],
  ['Noch keine Favoriten', 'Text 131', 'Keine Presets', 'Preset anlegen', 'Nur für eine nachweislich leere Liste, nicht bei einem Lesefehler.'],
  ['Leerer Verlauf', 'Text 132', 'Verlauf leer', 'Sender wählen', 'Ein leerer Verlauf ist kein Netzwerkfehler.'],
  ['Dienst nicht erreichbar', 'Text 42', 'Kein Dienst', 'Status prüfen', 'Nicht pauschal das WLAN verantwortlich machen. Die Ursache bleibt offen.'],
  ['Wiedergabe noch nicht bereit', 'Text 29 · Controller', 'Nicht bereit', 'Status prüfen', 'Der Bezug zum Controller ist bekannt, eine Anzeige am Radio nicht belegt. Keine automatische Aktion.'],
  ['Ein einzelner Platz ist leer', 'Text 71', 'Preset frei', 'Platz belegen', 'Nicht mit einer komplett leeren Presetliste verwechseln.'],
  ['Sender kann nicht starten', 'Text 130', 'Startfehler', 'Preset prüfen', 'Nur bei gemeldetem Fehlstart. Stummschaltung oder fehlende Titel sind kein Beleg dafür.'],
  ['WLAN getrennt', 'Text 112', 'Kein WLAN', 'Router prüfen', 'Nur bei bestätigtem Verbindungsverlust. Kein Wechsel in den Einrichtungsmodus.'],
];

const original = new Map([
  ['original', 'Originalanzeige. Ohne bestätigte Zuordnung zu BASSWIESN wird kein alternativer Text eingeblendet.'],
  ['headless', 'Kein OLED vorhanden. Keine Display- oder Bootgrafik einsetzen und keine LED-Signale umdeuten.'],
  ['update', 'Originalanzeige. Fortschritt, Fehler und Hinweise zur Wiederherstellung haben immer Vorrang.'],
]);

function paint(canvas, title, action) {
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  function line(text, size, weight, y, color) {
    ctx.fillStyle = color;
    do {
      ctx.font = weight + ' ' + size + 'px sans-serif';
      size -= 1;
    } while (size >= 10 && ctx.measureText(text).width > 120);
    if (ctx.measureText(text).width > 120) throw Error('Zeile zu breit');
    ctx.fillText(text, 64, y);
  }
  line('BASSWIESN', 12, 'italic 900', 14, '#ddd');
  ctx.fillStyle = '#777';
  ctx.fillRect(12, 27, 104, 1);
  line(title, 17, '700', 51, '#fff');
  line(action, 12, '500', 81, '#ddd');
}

function card([name, evidence, title, action, reason]) {
  const article = document.createElement('article');
  article.className = 'panel';
  const frame = document.createElement('div');
  frame.className = 'screen';
  const canvas = document.createElement('canvas');
  canvas.width = 128;
  canvas.height = 100;
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', ['BASSWIESN', title, action].join(' · '));
  paint(canvas, title, action);
  frame.append(canvas);
  article.append(frame);
  for (const [tag, text] of [['h3', name], ['p', reason], ['small', evidence]]) {
    const node = document.createElement(tag);
    node.textContent = text;
    article.append(node);
  }
  return article;
}

const byId = id => document.getElementById(id);
function refresh() {
  const profile = byId('profile').value;
  const scenario = byId('scenario').value;
  const gallery = byId('gallery');
  const notice = byId('original');
  const single = scenario !== 'gallery';
  byId('conditions').hidden = !single;
  gallery.classList.toggle('single', single);
  gallery.replaceChildren();
  if (single) {
    const condition = byId('condition').value;
    const candidate = statusCases[scenario];
    const plan = planStatus({
      ...candidate, managed: profile === 'managed', exactProfile: profile === 'managed',
      display: profile === 'headless' ? 'none' : '128x100',
      screen: condition === 'mismatch' ? 17 : candidate?.screen,
      phase: ['stale', 'mismatch', 'overlay'].includes(condition) ? 'normal' : condition,
      overlay: condition === 'overlay', revision: 1, currentRevision: condition === 'stale' ? 2 : 1,
      language: byId('language').value,
    });
    if (plan) {
      const [name, evidence, , , reason] = designs[Object.keys(statusCases).indexOf(scenario)];
      gallery.append(card([name, evidence, plan.title, plan.action, reason]));
    }
  } else if (profile === 'managed') {
    gallery.replaceChildren(...designs.map(card));
  }
  notice.hidden = Boolean(gallery.childElementCount);
  notice.textContent = notice.hidden ? '' : original.get(profile) ??
    'Originalanzeige hat Vorrang. Kein BASSWIESN-Bild über eine Warnung oder einen ungeprüften Zustand legen.';
  byId('decision').textContent = !notice.hidden ? 'Keine alternative Anzeige'
    : single ? 'Modell · Anzeigebedingungen erfüllt' : designs.length + ' Entwürfe · Deutsch · nur Simulation';
}
for (const select of document.querySelectorAll('select')) select.addEventListener('change', refresh);
refresh();

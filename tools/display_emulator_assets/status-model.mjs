// Static display observations for one 27.0.6 image, not installation credentials.
// State, registered screen and localized field are different namespaces.
export const statusCases = Object.freeze({
  download: Object.freeze({state: 19, screen: 19, field: 'download'}),
  setup: Object.freeze({state: 20, screen: 20, field: 30}),
  idle: Object.freeze({state: 27, screen: 21, field: 110}),
});
const labels = new Map([
  ['de', [['Einrichtung', 'BASSWIESN öffnen'], ['Setup öffnen', 'Radio auswählen'], ['Preset wählen', 'Taste 1 bis 6']]],
  ['en', [['Setup', 'Open BASSWIESN'], ['Open setup', 'Choose radio'], ['Pick a preset', 'Press 1 to 6']]],
  ['fr', [['Installation', 'Ouvrir BASSWIESN'], ['Réglages', 'Choisir la radio'], ['Présélection', 'Touche 1 à 6']]],
  ['it', [['Configura', 'Apri BASSWIESN'], ['Impostazioni', 'Scegli la radio'], ['Scegli preset', 'Tasto da 1 a 6']]],
  ['es', [['Configurar', 'Abrir BASSWIESN'], ['Ajustes', 'Elegir radio'], ['Preselección', 'Pulsa del 1 al 6']]],
  ['nl', [['Instellen', 'Open BASSWIESN'], ['Instellingen', 'Kies de radio'], ['Kies preset', 'Toets 1 t/m 6']]],
]);

// Return no replacement unless the *current* draw still belongs to the
// approved screen. There is deliberately no "last successful" frame cache.
export function planStatus(frame) {
  if (frame?.managed !== true || frame.exactProfile !== true ||
      frame.display !== '128x100' || frame.phase !== 'normal' ||
      frame.overlay !== false || !Number.isSafeInteger(frame.revision) ||
      frame.revision < 1 || frame.revision !== frame.currentRevision) return null;
  const lines = labels.get(frame.language);
  if (!lines) return null;
  const match = Object.values(statusCases).findIndex(({state, screen, field}) =>
    frame.state === state && frame.screen === screen && frame.field === field);
  if (match < 0) return null;
  const [title, action] = lines[match];
  return {title, action};
}

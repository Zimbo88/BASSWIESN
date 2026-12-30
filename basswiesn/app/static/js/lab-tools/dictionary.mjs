import {languages, navigation} from "./navigation.mjs";

// These short labels already have an authoritative translation. Keep LAB-only
// phrases out of the landing page and load one locale only when the drawer opens.
const common = new Map([
  ["Next", "next"], ["Save", "save"], ["Name", "name"], ["Error", "error"],
  ["Delete", "delete"], ["Cancel", "cancel"], ["Reload", "reload"],
  ["Radios", "radios"], ["Failed", "failed"],
]);

export function translator(i18n, language, labels = {}) {
  const lang = languages.includes(language) ? language : "en";
  const nav = navigation(lang);
  return (de, en) => {
    if (lang === "de") return de;
    if (lang === "en") return en;
    // Voice language codes are part of the API, not translatable UI copy.
    if (en === "en" || en === "FM") return en;
    if (en === "1.5 s") return new Intl.NumberFormat(lang).format(1.5) + " s";
    if (en === "Device") return nav.device;
    if (en === "Music diary") return nav.diary;
    if (en === "Button actions") return nav.buttons;
    if (Object.hasOwn(labels, en)) return labels[en];
    const key = common.get(en);
    const shared = key && (i18n?.vocabulary?.[lang]?.[key] || i18n?.catalogs?.[lang]?.[key]);
    return shared || i18n?.radioCopy?.(lang, de, en) || en;
  };
}

export async function loadTranslator(i18n, language) {
  const lang = languages.includes(language) ? language : "en";
  if (lang === "de" || lang === "en") return translator(i18n, lang);
  try {
    const labels = await import(`./locales/${lang}.mjs`);
    return translator(i18n, lang, labels.default);
  } catch {
    // A cached web client can outlive its language bundle during an upgrade.
    return translator(i18n, lang);
  }
}

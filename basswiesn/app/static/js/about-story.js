/* Only request the selected translation from this installation. The German
 * original defines the paragraph structure; translations are plain text. */
(() => {
  const {stories, labels, fallbackNotices} = window.BasswiesnAbout;
  const translations = new Map();

  function load(language) {
    if (!translations.has(language)) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 8000);
      const request = window.BasswiesnApi.getJson(`/static/js/about-stories/${language}.json`, {signal: controller.signal})
        .then(lines => {
          if (!Array.isArray(lines) || lines.length !== stories.de.length ||
              !lines.every(line => typeof line === "string" && line.trim()) ||
              lines[16] !== "AirPlay 2" || lines.at(-1) !== stories.de.at(-1).text) {
            throw new Error("Incomplete story");
          }
          return stories.de.map(({kind}, i) => ({kind, text: lines[i]}));
        })
        .catch(() => {
          translations.delete(language); // Retry a failed load on the next selection.
          return null;
        })
        .finally(() => clearTimeout(timeout));
      translations.set(language, request);
    }
    return translations.get(language);
  }

  window.BasswiesnAboutStory = function mount(box, languages, selected) {
    const picker = box.querySelector("#about-story-language");
    const article = box.querySelector(".about-story");
    const names = new Map((languages || []).map(({code, label}) => [code, label]));
    for (const code of Object.keys(labels)) {
      const option = new Option(names.get(code) || code, code);
      option.lang = code;
      picker.add(option);
    }
    picker.value = selected;

    let revision = 0;
    async function render() {
      const language = picker.value;
      if (!Object.hasOwn(labels, language)) return;
      const current = ++revision;
      box.querySelector(".about-language-note")?.remove();
      article.setAttribute("aria-busy", "true");
      const story = stories[language] || await load(language);
      if (!article.isConnected || current !== revision) return;
      if (!story) {
        const note = document.createElement("p");
        note.className = "about-language-note";
        note.setAttribute("role", "status");
        note.textContent = fallbackNotices[box.lang];
        article.before(note);
        picker.value = "en";
      }
      article.lang = picker.value;
      article.replaceChildren(...(story || stories.en).map((block, index, blocks) => {
        const element = document.createElement(block.kind === "heading" ? "h3" : "p");
        element.textContent = block.text;
        if (index >= blocks.length - 2) element.className = "about-signature";
        return element;
      }));
      article.removeAttribute("aria-busy");
    }
    picker.addEventListener("change", render);
    render();
  };
})();

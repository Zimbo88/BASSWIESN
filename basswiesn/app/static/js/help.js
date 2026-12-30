/* Context help and illustrated tutorials. Intentionally no transport/API access. */
(() => {
  "use strict";
  const i = window.BasswiesnI18n;
  const content = window.BasswiesnHelpContent;
  const topics = {
    setup: ["setup", "writes"], remote: ["remote_control", "writes"],
    presets: ["presets", "writes"], multiroom: ["multiroom", "writes"],
    display: ["help:display", "writes"], workbench: ["word:workbench", "preview"],
    airplay: ["word:airplay", "preview"], dlna: ["word:dlna", null],
    updater: ["word:updater", "preview"], recovery: ["diagnostics", "readOnly"]
  };
  // Only link a tutorial when it describes the task on this page. In
  // particular "About" is not a diagnosis and reset is not a read-only task.
  const context = {
    setup: "setup", health: "recovery", controls: "remote", presets: "presets",
    multiroom: "multiroom", display: "display", media: "dlna", lab: "workbench"
  };
  const pageTitles = {
    dashboard:"start", devices:"radios", health:"status", controls:"remote_control",
    stations:"stations", schedules:"alarms", "device-settings":"device_settings",
    "system-settings":"settings", backup:"backup_title", debug:"logs", telemetry:"diagnostics",
    lab:"lab", about:"about_basswiesn", battery:"battery_patch_title", ssh:"ssh"
  };
  const notes = window.BasswiesnPageNotes;
  const noteKeys = { lab:"help_lab", backup:"help_backup", restart:"help_restart", debug:"help_privacy" };
  function pageTitle(view) {
    if (view === "telnet") return "Telnet";
    if (view === "factory") return notes[i.language()].factoryHeading;
    if (view === "restart") return document.querySelector("[data-text=heading]")?.textContent || i.t("telnet_reboot");
    if (view === "features" || view === "config") return i.navigation(i.language())[view];
    return pageTitles[view] ? i.t(pageTitles[view]) : context[view] ? title(context[view]) : word("help");
  }
  function pageNote(view) {
    const lang = i.language();
    if (view === "about" && window.BasswiesnAbout?.labels?.[lang]?.help) {
      return {text: window.BasswiesnAbout.labels[lang].help, lang};
    }
    const key = noteKeys[view];
    if (key) {
      const catalogs = window.Basswiesn302Catalogs;
      return {text: i.word302(key), lang: catalogs[lang]?.[key] ? lang : "en"};
    }
    const text = notes[lang]?.[view];
    return text ? {text, lang} : null;
  }
  let dialog, topic = "setup", pageContext = "", position = null, opener;
  const word = key => i.word(key);
  const node = (tag, text, className) => {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  function title(key) {
    const value = topics[key][0];
    if (value.startsWith("word:")) return word(value.slice(5));
    if (value === "help:display") return i.navigation(i.language()).display;
    return i.t(value);
  }
  function button(text, action, className = "command") {
    const result = node("button", text, className);
    result.type = "button";
    result.addEventListener("click", action);
    return result;
  }
  function ensureDialog() {
    if (dialog) return;
    dialog = node("dialog", undefined, "guide-dialog");
    dialog.id = "page-help";
    dialog.dataset.authoredCopy = "true";
    dialog.setAttribute("translate", "no");
    dialog.setAttribute("aria-labelledby", "guide-title");
    dialog.setAttribute("aria-hidden", "true");
    document.body.append(dialog);
    dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
    dialog.addEventListener("close", () => {
      dialog.setAttribute("aria-hidden", "true");
      if (opener?.isConnected) opener.focus();
    });
  }
  function diagram(steps) {
    const figure = node("figure", undefined, "guide-illustration");
    const flow = node("ol", undefined, "guide-flow");
    // HTML diagram: translated labels wrap naturally at mobile widths and high
    // zoom. It is an illustration, never a fabricated hardware screenshot.
    for (const [index, text] of steps.entries()) {
      const item = node("li", undefined, position === index ? "current" : "");
      const number = node("span", String(index + 1), "guide-number");
      number.setAttribute("aria-hidden", "true");
      item.append(number, node("span", position === null ? text : `${word("step")} ${index + 1}`));
      if (position === index) item.setAttribute("aria-current", "step");
      flow.append(item);
    }
    figure.append(flow, node("figcaption", word("illustration")));
    return figure;
  }
  function render() {
    if (!dialog) return;
    const steps = (content[i.language()] || content.en)[topic];
    const overview = position === null && pageContext;
    const head = node("header"), heading = node("h2", overview ? pageTitle(pageContext) : title(topic));
    heading.id = "guide-title";
    const close = button(word("close"), () => dialog.close());
    close.id = "page-help-close";
    head.append(heading, close);
    const body = node("div", undefined, "guide-body");
    if (topic && topics[topic][1]) body.append(node("p", word(topics[topic][1]), "guide-badge"));
    body.append(node("p", word("passive")));
    const note = overview && pageNote(pageContext);
    if (note) {
      const text = node("p", note.text);
      text.lang = note.lang;
      if (note.lang !== i.language()) body.append(node("small", word("fallback")));
      body.append(text);
    }
    if (steps) body.append(diagram(steps));
    if (position === null) {
      if (steps) body.append(button(word("tutorial"), () => { position = 0; render(); }));
      // LAB help exposes the separate contracts, not a wall of terminology.
      if (pageContext === "lab") {
        const choices = node("div", undefined, "guide-choices");
        for (const key of ["airplay", "dlna", "updater", "recovery"]) {
          choices.append(button(title(key), () => { topic = key; position = 0; render(); }));
        }
        body.append(choices);
      }
    } else {
      const step = node("section", undefined, "guide-step");
      step.tabIndex = -1;
      const label = node("h3", `${word("step")} ${position + 1} / ${steps.length}`);
      label.id = "guide-step-title";
      step.setAttribute("aria-labelledby", label.id);
      step.append(label, node("p", steps[position]));
      body.append(step);
      const controls = node("div", undefined, "guide-controls");
      const back = button(word("back"), () => {
        position = position > 0 ? position - 1 : null;
        if (position === null && pageContext) topic = context[pageContext];
        render();
      });
      const next = button(position === steps.length - 1 ? word("done") : word("next"), () => {
        if (position === steps.length - 1) dialog.close();
        else { position += 1; render(); }
      });
      controls.append(back, next); body.append(controls);
    }
    if (topic === "workbench" && (position === null || position === steps.length - 1)) {
      // The shared help script also runs on standalone pages without Radio tools.
      const safety = i.stationSafety?.(i.language());
      if (safety) body.append(node("p", safety.standby + " " + safety.alternative, "guide-standby"));
    }
    if (topic) body.append(node("p", topic === "workbench" ? word("cached") : word("caution"), "guide-tip"));
    dialog.replaceChildren(head, body);
    if (dialog.open) (dialog.querySelector(".guide-step") || close).focus();
  }
  function open(key, trigger, tutorial = false, view = "") {
    if (!topics[key] && !pageNote(view)) return;
    ensureDialog();
    topic = key; position = tutorial ? 0 : null; pageContext = view; opener = trigger;
    render();
    dialog.setAttribute("aria-hidden", "false");
    if (!dialog.open) dialog.showModal();
    if (tutorial) dialog.querySelector(".guide-step")?.focus();
  }
  function labels() {
    document.querySelectorAll("[data-guide-page],[data-guide-note]").forEach(element => {
      element.setAttribute("aria-label", word("help"));
      element.setAttribute("aria-haspopup", "dialog");
      element.title = word("help");
    });
    document.querySelectorAll("[data-guide-topic]").forEach(element => {
      element.textContent = `${word("tutorial")} · ${title(element.dataset.guideTopic)}`;
    });
    if (dialog?.open) render();
  }
  function install() {
    document.querySelectorAll(".view").forEach(view => {
      const head = view.querySelector(":scope > .page-head");
      const key = view.id.replace("view-", "");
      if (!head || head.querySelector("[data-guide-page]")) return;
      if (!context[key] && !pageNote(key)) return;
      const help = button("?", () => open(context[key], help, false, key), "page-help-button");
      help.dataset.guidePage = key;
      head.append(help);
    });
    for (const [selector, key] of [
      ["#lab-workbench", "workbench"], ["#dlna-library-panel", "dlna"],
      ["#update-admin", "updater"], ["#airplay-readonly-probe", "airplay"],
      ["#view-presets .page-head", "presets"], ["#view-multiroom .page-head", "multiroom"],
      ["#view-display .page-head", "display"], [".remote-shell header", "remote"]
    ]) {
      const target = document.querySelector(selector);
      if (!target || document.querySelector(`[data-guide-topic="${key}"]`)) continue;
      const help = button("", () => open(key, help, true), "command guide-launch");
      help.dataset.guideTopic = key;
      // Keep tutorial links inside the owning view / LAB-only container.
      if (target.classList.contains("lab-only") || target.id === "update-admin" || target.id === "airplay-readonly-probe") help.classList.add("lab-only");
      target.after(help);
    }
    for (const [selector, note] of [["#lab-factory-reset-card", "factory"], ["#battery-patch-form", "battery"],
      ["#reboot-preview", "restart"], ["#telnet-reboot-form", "restart"], ["#ssh-log-capture-form", "ssh"]]) {
      const target = document.querySelector(selector);
      if (!target || document.querySelector(`[data-guide-note="${note}"]`)) continue;
      const help = button("?", () => open(null, help, false, note), "page-help-button");
      help.dataset.guideNote = note;
      help.setAttribute("aria-label", word("help"));
      target.after(help);
    }
    labels();
  }
  window.BasswiesnHelp = { install, open, topics: Object.keys(topics) };
  // Widget scripts run in document order; one deferred installation includes
  // their created panels without a perpetual subtree observer.
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", install, {once:true});
  else install();
  new MutationObserver(labels).observe(document.documentElement, {attributes:true, attributeFilter:["lang"]});
})();

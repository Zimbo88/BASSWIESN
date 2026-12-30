import {displayCopy} from "./display-options-copy.mjs";

const profiles = ["song", "title", "artist", "station"];

function element(tag, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function button(id, text, click) {
  const node = element("button", text);
  node.type = "button";
  node.id = id;
  node.addEventListener("click", click);
  return node;
}

// An example of the native hierarchy, not a framebuffer or a live clock.
// Only the song details are user-selectable in the installed renderer.
function example(t, copy) {
  const panel = element("output");
  panel.className = "display-example";
  panel.setAttribute("aria-label", copy.example);
  const title = element("strong"), artist = element("span");
  panel.append(element("div", t("exampleStation")), title, artist, element("b", "20:15"));
  const label = element("label", copy.gap);
  const gap = element("input");
  gap.type = "checkbox";
  gap.id = "remote-patch-gap";
  label.append(gap);
  function paint(value) {
    const large = gap.checked || value === "station";
    label.hidden = value === "station";
    panel.toggleAttribute("data-large", large);
    title.textContent = large || value === "artist" ? "" : t("exampleTitle");
    artist.textContent = large || value === "title" ? "" : t("exampleArtist");
  }
  return {panel, label, gap, paint};
}

export function nativeDisplay(root, {deviceId, language, t, request, run, allowed, show, inspectable}) {
  const copy = displayCopy(language);
  const status = element("div");
  status.setAttribute("role", "status");
  const heading = element("strong");
  const editor = element("div");
  editor.className = "display-profile-options";
  const label = element("label", copy.choices);
  const choice = element("select");
  label.htmlFor = choice.id = "remote-patch-profile";
  for (const profile of profiles) {
    const name = profile === "song" ? copy.standard + " · " + copy.song : copy[profile];
    choice.add(new Option(name, profile));
  }
  const preview = example(t, copy);
  const hint = element("small");
  const zone = element("small", copy.zone);
  const legacy = element("small", copy.legacy);
  const reset = button("remote-patch-reset", copy.reset, () => {
    choice.value = "song";
    preview.gap.checked = false;
    changed();
    save.focus();
  });
  const save = button("remote-patch-save", t("displaySave"), () => run(saveProfile));
  save.className = "display-profile-save";
  const check = button("remote-patch-check", copy.check, () => run(inspect));
  const settings = element("a", copy.settings);
  settings.href = "/#device-settings=" + encodeURIComponent(deviceId);
  editor.append(legacy, label, choice, hint, element("small", copy.example), preview.panel,
                preview.label, zone, reset, save);
  root.append(heading, editor, status, check, settings);

  let revision;
  let previous;
  let locked = true;
  let busy = false;
  function sync(pending) {
    busy = pending;
    const blocked = pending || !allowed();
    choice.disabled = preview.gap.disabled = blocked || locked;
    reset.disabled = blocked || locked || (choice.value === "song" && !preview.gap.checked);
    save.disabled = blocked || locked || choice.value === previous;
    check.disabled = blocked;
  }
  function changed() {
    hint.textContent = choice.value === "song" ? copy.standardHint : copy.fixed;
    preview.paint(choice.value);
    status.textContent = "";
    sync(busy);
  }
  choice.addEventListener("change", changed);
  preview.gap.addEventListener("change", changed);

  function stop(reason) {
    locked = true;
    status.textContent = reason;
    sync(busy);
  }
  function display(value) {
    const evidence = value.display_evidence;
    const valid = value.device_id === deviceId && /^[a-f0-9]{64}$/.test(evidence?.revision);
    const current = value.inspection?.live_verified === true;
    const patched = valid && evidence.state === "patched";
    const classic = valid && (["bootlogo", "stock"].includes(evidence.state)
      || (evidence.source === "none" && evidence.state === "unknown"));
    const noPanel = evidence?.state === "unavailable";
    revision = evidence?.revision;
    previous = evidence?.profile ?? (value.standard_text === true ? "song" : null);
    locked = !patched || (previous !== null && !profiles.includes(previous));
    check.hidden = !inspectable || noPanel;
    settings.hidden = !patched;
    root.hidden = noPanel || (classic && check.hidden);
    editor.hidden = !patched;
    status.textContent = "";
    heading.hidden = classic && !current;
    heading.textContent = classic ? copy.checkedStock : !patched ? copy.uncertain
      : current ? copy.live : evidence.previous_inspection ? copy.patch : copy.receipt;
    if (patched) {
      choice.value = previous || "song";
      legacy.hidden = previous !== null;
      preview.gap.checked = false;
      zone.hidden = evidence.zone_labels !== true;
      changed();
    }
    sync(busy);
    return classic;
  }

  async function inspect() {
    if (!allowed() || !inspectable) return;
    try {
      const result = await request("metadata/display/inspect", {});
      if (!allowed() || result.device_id !== deviceId || result.inspection?.live_verified !== true)
        throw new Error("display_check_unconfirmed");
      await show(result);
    } catch {
      stop(copy.uncertain);
      // A failed check is not evidence that the radio is unmodified.
      await show({device_id:deviceId, display_evidence:{state:"unknown",source:"invalid"}});
      check.focus();
    }
  }

  async function saveProfile() {
    if (locked || !allowed() || choice.value === previous || !profiles.includes(choice.value)) return;
    const profile = choice.value;
    status.textContent = "";
    try {
      const response = await request("metadata/display/profile", {profile, expected_revision:revision}, "PUT");
      const readback = await request("metadata/display");
      if (!allowed() || response.device_id !== deviceId || readback.device_id !== deviceId
          || readback.mode !== "PATCH" || readback.display_evidence?.state !== "patched"
          || readback.display_evidence.profile !== profile
          || readback.display_evidence.revision !== response.display_evidence?.revision)
        throw new Error("profile_readback_mismatch");
      await show(readback);
      status.textContent = copy.saved;
    } catch (error) {
      stop(error.status === 409 ? copy.changed : copy.failed);
    }
  }
  return {display, sync};
}

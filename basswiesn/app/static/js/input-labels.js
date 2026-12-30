/* Browser preferences only; never change a source key, account or radio. */
(() => {
  "use strict";
  const inputs = ["AUX","BLUETOOTH","TV","LOCAL_INTERNET_RADIO"];
  const key = (device, source) => "bw.input."+encodeURIComponent(device)+"."+source;
  const clean = s => String(s || "").replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g,"").trim().slice(0,40);
  function read(device, source) {
    if (!device || !inputs.includes(source)) return "";
    try { return clean(localStorage.getItem(key(device,source))); }
    catch { return ""; }
  }
  function save(device, source, value) {
    if (!device || !inputs.includes(source)) return false;
    const label = clean(value);
    try {
      if (label) localStorage.setItem(key(device,source),label);
      else localStorage.removeItem(key(device,source));
      return read(device,source) === label;
    } catch { return false; }
  }
  function display(device, source) {
    if (!document.body.classList.contains("lab-mode")) return "";
    return read(device,source === "AUX_INPUT" ? "AUX" : source);
  }
  function refresh() {
    const device = document.getElementById("key-device-select")?.value;
    const button = document.querySelector('#key-extra-grid [data-key-command="AUX_INPUT"]');
    const caption = button?.querySelector("small");
    if (!caption) return;
    caption.textContent = display(device,"AUX") || "AUX";
    button.title = "AUX · " + caption.textContent;
  }
  window.BasswiesnLabels = Object.freeze({inputs:Object.freeze(inputs),read,save,display,refresh});
  window.addEventListener("storage",refresh);
})();

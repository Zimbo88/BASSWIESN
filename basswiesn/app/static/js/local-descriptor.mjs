// The file is never transferred. Retain the derived summary only and
// discard late reads when the current panel or view changes.
export function localDescriptor(anchor, { id, accept, maxBytes, inspect, display }) {
  const panel = document.createElement("details");
  panel.className = "panel lab-only";
  panel.id = id+"-lab";
  panel.dataset.authoredCopy = "true";
  anchor.after(panel);
  const view = panel.closest(".view");
  const lab = () => document.body.classList.contains("lab-mode");
  const active = () => lab() && view.classList.contains("is-active") && panel.open;
  const copy = (de,en) => document.documentElement.lang === "de" ? de : en;
  function node(parent, tag, props = {}) {
    const el = Object.assign(document.createElement(tag), props);
    parent.append(el);
    return el;
  }
  const summary = node(panel,"summary");
  const help = node(panel,"p",{className:"muted-copy"});
  const label = node(panel,"label",{htmlFor:id+"-file"});
  const input = node(panel,"input",{id:label.htmlFor, type:"file", accept});
  const notice = node(panel,"p",{role:"status"});
  const result = node(panel,"div");
  let generation = 0, rows = null, failed = false;

  function render() {
    result.replaceChildren();
    display({copy, node, summary, help, label, result, notice, failed, rows});
  }

  function clear() {
    generation++;
    input.value = "";
    rows = null;
    failed = false;
    render();
  }

  input.addEventListener("change", async () => {
    const file = input.files[0];
    clear();
    if (!active() || !file) return;
    const token = generation;
    try {
      if (!file.size || file.size > maxBytes) throw Error();
      const bytes = await file.arrayBuffer();
      if (token !== generation || !active()) return;
      rows = inspect(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
    } catch {
      if (token !== generation || !active()) return;
      failed = true;
    }
    render();
  });
  function visibility() {
    panel.hidden = !lab();
    if (panel.hidden || !view.classList.contains("is-active")) panel.open = false;
    if (!panel.open) clear();
  }
  panel.addEventListener("toggle",visibility);
  window.addEventListener("pagehide",clear);
  new MutationObserver(visibility).observe(document.body,{attributeFilter:["class"]});
  new MutationObserver(visibility).observe(view,{attributeFilter:["class"]});
  new MutationObserver(render).observe(document.documentElement,{attributeFilter:["lang"]});
  visibility();
}

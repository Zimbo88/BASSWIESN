// The native picker is an alternative to horizontal swiping, not a second
// navigation policy. Always activate the original, currently enabled button.
const nav = document.querySelector(".topnav");
const picker = document.getElementById("mobile-pages");
let scheduled = false;
function scheduleFit() {
  if (scheduled) return;
  scheduled = true;
  requestAnimationFrame(() => { scheduled = false; fit(); });
}

// Fit whole tabs around the selected page, including after a language or
// text-size change. Avoid clipping the next label beside the native picker.
function fit() {
  const bar = nav.parentElement;
  if (!picker.getClientRects().length) return;
  const gap = parseFloat(getComputedStyle(bar).columnGap) || 0;
  const space = bar.clientWidth - gap;
  const minimum = parseFloat(getComputedStyle(picker).minWidth);
  const between = parseFloat(getComputedStyle(nav).columnGap) || 0;
  const tabs = [...nav.children].filter(child => child.getClientRects().length);
  const index = tabs.findIndex(tab => tab.matches(".is-active") || tab.querySelector(".is-active"));
  if (index < 0) return;
  // Even a single translation can be wider than the space beside the picker
  // at large text sizes. Wrap only at that limit, not the previous strip width.
  const limit = Math.max(1, Math.floor(space - minimum));
  nav.style.setProperty("--mobile-tab-limit", limit + "px");
  const widths = tabs.map(tab => tab.getBoundingClientRect().width);
  let first = index, last = index, used = widths[index];
  while (last + 1 < tabs.length && used + between + widths[last + 1] <= limit) {
    used += between + widths[++last];
  }
  while (first && used + between + widths[first - 1] <= limit) {
    used += between + widths[--first];
  }
  const overflow = first > 0 || last < tabs.length - 1;
  picker.style.flexBasis = overflow && used < limit ? (space - Math.ceil(used)) + "px" : "";
  const offset = tabs[first].getBoundingClientRect().left - nav.getBoundingClientRect().left;
  nav.scrollTo({ left: nav.scrollLeft + offset, behavior: "instant" });
}

const available = window.navigationTargetAvailable;

function options() {
  const {menu: label, choose} = window.BasswiesnI18n.navigation(document.documentElement.lang);
  const candidates = [...nav.querySelectorAll("button[data-view]")].filter(available);
  const current = candidates.find(button => button.classList.contains("is-active"));
  const previous = nav.querySelector('[aria-current="page"]');
  if (previous !== current) {
    previous?.removeAttribute("aria-current");
    current?.setAttribute("aria-current", "page");
    scheduleFit();
  }
  const items = [[label, ""], ...candidates.map(button => [button.textContent.trim(), button.dataset.view])];
  picker.setAttribute("aria-label", label + ": " + choose);
  // Do not close an open system picker during an unrelated refresh.
  if (picker.length === items.length &&
      items.every(([name, value], i) => picker[i].text === name && picker[i].value === value)) return;
  picker.replaceChildren(...items.map(([name, value]) => new Option(name, value)));
  scheduleFit();
}

if (nav && picker) {
  picker.addEventListener("change", event => {
    const target = [...nav.querySelectorAll("button[data-view]")].find(b => b.dataset.view === picker.value);
    // Closed native selects can fire change on every arrow key. Resetting
    // immediately traps keyboard users on the first option.
    if (!event.isTrusted || !picker.matches(":focus-visible")) picker.selectedIndex = 0;
    if (available(target)) target.click();
  });
  picker.addEventListener("blur", () => { picker.selectedIndex = 0; });
  nav.addEventListener("click", event => {
    // The activated More button is hidden as soon as its page opens. Hand
    // keyboard focus to the destination instead of dropping it on the body.
    if (!event.isTrusted || event.detail !== 0) return;
    const source = event.target.closest(".advanced-nav button[data-view].is-active");
    if (!source) return;
    const heading = document.getElementById("view-" + source.dataset.view)?.querySelector(".page-head h2");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({preventScroll: true});
    }
  });
  const observer = new MutationObserver(options);
  observer.observe(nav, { subtree: true, childList: true, characterData: true,
    attributes: true, attributeFilter: ["hidden", "class", "disabled", "inert"] });
  observer.observe(document.body, { attributes: true, attributeFilter: ["class"] });
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });
  options();
  picker.hidden = false;
  // The sticky bar follows the viewport. Observing the bar itself while
  // changing a child's basis can cause a resize loop on narrow WebKit.
  window.addEventListener("resize", scheduleFit);
  new MutationObserver(scheduleFit).observe(document.documentElement,
    {attributes: true, attributeFilter: ["data-text-size"]});
  document.fonts.ready.then(scheduleFit);
}

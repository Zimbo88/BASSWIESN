/* Explicit transport helper: no global fetch monkeypatch, no credential storage. */
(function () {
  let sessionRead = null;
  let leaving = false;
  let expired = false;
  let pageReads = new AbortController();
  const copy = (de, en) => (document.documentElement.lang || navigator.language).startsWith("de") ? de : en;
  function renderAdminLabels() {
    const tokens = document.getElementById("admin-tokens-link");
    const logout = document.getElementById("admin-logout");
    if (tokens) tokens.textContent = copy("Automatisierungszugriff", "Automation access");
    if (logout) logout.textContent = logout.dataset.failed
      ? copy("Abmeldung nicht bestätigt – erneut versuchen", "Sign-out not confirmed – try again")
      : copy("Abmelden", "Sign out");
    if (!expired || !document.body || leaving) return;
    let notice = document.getElementById("admin-session-expired");
    if (!notice) {
      notice = document.createElement("p");
      notice.id = "admin-session-expired";
      notice.setAttribute("role", "alert");
      notice.dataset.authoredCopy = "";
      (document.querySelector("main") || document.body).prepend(notice);
    }
    const link = document.createElement("a");
    link.href = "/auth/login";
    link.textContent = copy("Erneut anmelden", "Sign in again");
    notice.replaceChildren(copy(
      "Sitzung beendet. Kein Befehl wird automatisch wiederholt. Prüfe danach den Gerätezustand. ",
      "Session ended. No command will be retried automatically. Check the device state after signing in. "
    ), link);
  }
  function sessionEnded() {
    if (!expired && !leaving) {
      expired = true;
      renderAdminLabels();
    }
  }
  function stopReads() {
    leaving = true;
    pageReads.abort();
  }
  window.addEventListener("beforeunload", stopReads);
  window.addEventListener("pagehide", stopReads);
  window.addEventListener("pageshow", () => {
    if (pageReads.signal.aborted) pageReads = new AbortController();
    leaving = false;
  });
  function readSignal(caller) {
    // fetch() resolves at the headers. The caller's deadline must still
    // cancel a pending body without buffering a download or retaining JS
    // listeners after completion. Older engines keep the caller's signal.
    if (!caller) return pageReads.signal;
    return typeof AbortSignal.any === "function" ? AbortSignal.any([caller, pageReads.signal]) : caller;
  }
  async function currentSession() {
    if (!sessionRead) {
      sessionRead = fetch("/auth/session", {cache: "no-store", credentials: "same-origin"})
        .then(async response => {
          if (response.status === 401) sessionEnded();
          if (!response.ok) throw new Error("Administrator session unavailable; sign in again.");
          return response.json();
        }).catch(error => { sessionRead = null; throw error; });
    }
    return sessionRead;
  }

  async function adminFetch(input, options = {}) {
    if (leaving) throw new DOMException("Page is leaving", "AbortError");
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    const method = String(options.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
    let requestOptions = options;
    // Never leak the synchronizer token to a provider or another listener.
    if (url.origin === location.origin && !["GET", "HEAD", "OPTIONS"].includes(method)) {
      const session = await currentSession();
      if (session.enabled) {
        const headers = new Headers(options.headers || (input instanceof Request ? input.headers : undefined));
        headers.set("X-BASSWIESN-CSRF", session.csrf_token);
        requestOptions = {...options, headers, credentials: "same-origin"};
      }
    }
    // Login/session lookup may have completed after navigation began. A write
    // not yet sent must not start now; an already-sent write is never aborted.
    if (leaving) throw new DOMException("Page is leaving", "AbortError");
    if (["GET", "HEAD"].includes(method)) {
      const caller = options.signal || (input instanceof Request ? input.signal : null);
      requestOptions = {...requestOptions, signal: readSignal(caller)};
    }
    const response = await fetch(input, requestOptions);
    if (url.origin === location.origin && [401, 403].includes(response.status)) {
      sessionRead = null;
      // A provider or protected-device denial is not an expired admin session.
      // Preserve the original HTTP body for the caller's own error handling.
      if (response.status === 401 && response.headers.get("content-type")?.includes("application/json")) {
        const error = await response.clone().json().catch(() => null);
        if (error?.error?.code === "AUTH_REQUIRED") sessionEnded();
      }
    }
    // In particular, never replay a failed or uncertain mutation after login.
    return response;
  }

  window.BasswiesnAuth = {fetch: adminFetch, currentSession};
  document.addEventListener("DOMContentLoaded", async () => {
    new MutationObserver(renderAdminLabels).observe(document.documentElement, {attributes:true, attributeFilter:["lang"]});
    if (expired) renderAdminLabels();
    try {
      const session = await currentSession();
      if (!session.enabled) return;
      const tokens = document.createElement("a");
      tokens.href = "/auth/automation";
      tokens.id = "admin-tokens-link";
      tokens.dataset.authoredCopy = "";
      if (location.pathname !== "/auth/automation") {
        (document.querySelector("#view-system-settings") || document.querySelector("main") || document.body).append(tokens);
      }
      const logout = document.createElement("button");
      logout.type = "button";
      logout.id = "admin-logout";
      logout.dataset.authoredCopy = "";
      logout.addEventListener("click", async () => {
        logout.disabled = true;
        try {
          const response = await adminFetch("/auth/logout", {method: "POST"});
          if (!response.ok || response.redirected || (await response.json())?.authenticated !== false) {
            throw new Error("Logout could not be confirmed");
          }
          sessionRead = null;
          stopReads();
          location.replace("/auth/login");
        } catch {
          logout.disabled = false;
          logout.dataset.failed = "true";
          renderAdminLabels();
        }
      });
      (document.querySelector(".topbar") || document.querySelector("main") || document.body).append(logout);
      renderAdminLabels();
    } catch {
      // No automatic redirect while a write may still be in flight. A normal
      // navigation goes to login; API clients receive the original auth error.
    }
  });
}());

(function () {
  const de = navigator.language.startsWith("de");
  const text = de ? {
    title: "Administrator-Anmeldung", account: "Konto", password: "Passwort", submit: "Anmelden",
    help: "Konto lokal mit python -m basswiesn.admin einrichten oder wiederherstellen. Es gibt kein Standardpasswort.",
    failed: "Anmeldung nicht möglich. Konto, Passwort und lokale Einrichtung prüfen.",
    limited: "Zu viele Anmeldeversuche. Bitte mindestens eine Minute warten.",
    pending: "Anmeldung wird geprüft …",
    unavailable: "Anmeldung nicht bestätigt. Prüfe, ob BASSWIESN erreichbar und der lokale Anmeldedienst verfügbar ist.",
    origin: "Zugriff nicht erlaubt. Verwende die für die Administration eingerichtete BASSWIESN-Adresse.",
  } : {
    title: "Administrator sign in", account: "Account", password: "Password", submit: "Sign in",
    help: "Create or recover the account locally with python -m basswiesn.admin. No default password exists.",
    failed: "Sign-in failed. Check the account, password and local configuration.",
    limited: "Too many login attempts. Wait at least one minute.",
    pending: "Checking sign-in…",
    unavailable: "Sign-in not confirmed. Check that BASSWIESN and its local sign-in service are available.",
    origin: "Access denied. Use the BASSWIESN address configured for administration.",
  };
  document.documentElement.lang = de ? "de" : "en";
  document.title = "BASSWIESN · " + text.submit;
  for (const [id, key] of Object.entries({"login-title": "title", "username-label": "account", "password-label": "password", "login-submit": "submit", "bootstrap-help": "help"})) {
    document.getElementById(id).textContent = text[key];
  }
  document.getElementById("admin-login").addEventListener("submit", async event => {
    event.preventDefault();
    const button = document.getElementById("login-submit");
    if (button.disabled) return;
    const status = document.getElementById("login-status");
    const password = document.getElementById("password");
    button.disabled = true;
    status.textContent = text.pending;
    let signedIn = false;
    try {
      const response = await fetch("/auth/login", {method: "POST", credentials: "same-origin", cache: "no-store",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify({
          username: document.getElementById("username").value, password: password.value,
        })});
      if (response.ok && !response.redirected && (await response.json())?.authenticated === true) {
        location.replace("/");
        signedIn = true;
        return;
      }
      status.textContent = response.status === 429 ? text.limited : response.status === 403 ? text.origin
        : [400, 401].includes(response.status) ? text.failed : text.unavailable;
    } catch {
      status.textContent = text.unavailable;
    } finally {
      password.value = "";
      if (!signedIn) {
        button.disabled = false;
        password.focus();
      }
    }
  });
}());

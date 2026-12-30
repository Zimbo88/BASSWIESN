"""Synchronize browser tests with the application's first completed view."""

from playwright.sync_api import Page, expect


def wait_for_dashboard(page: Page, *, mode: str | None = None) -> None:
    # Give the first render its own budget. Background diagnostics can still
    # be active; network silence is not a readiness signal.
    body = page.locator("body")
    expect(body).to_have_attribute("data-initial-view-ready", "true", timeout=15_000)
    # The shell starts fetching before the later navigation modules execute.
    page.wait_for_load_state("domcontentloaded")
    if mode is not None:
        expect(body).to_contain_class(f"{mode}-mode")


def open_dashboard(page: Page, url: str, *, mode: str) -> None:
    # Keep the test's normal action deadline for the server's first response.
    page.goto(url, wait_until="commit")
    wait_for_dashboard(page, mode=mode)

"""Contracts for the browser shells, independent of ASGI, disk state and radios."""
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from basswiesn.app.config import Settings
from basswiesn.app.core.frontend_assets import static_revision
from basswiesn.app.core.web_views import render_index, render_remote


class Shell(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.elements: list[dict[str, str | None]] = []
        self.assets: list[str] = []
        self.scripts: list[str] = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = dict(attrs)
        self.elements.append(element)
        url = element.get("href" if tag == "link" else "src")
        if tag == "script":
            assert url, "the browser shell must not require inline scripts"
            self.scripts.append(urlsplit(url).path)
        if tag in {"script", "link", "img"} and url:
            self.assets.append(url)


def test_shell_attributes_round_trip_without_inserting_elements() -> None:
    value = 'A & B " data-extra="bad"><span data-added>\'é'
    index = Shell(render_index(Settings(lan_host=value, local_base_url=value)))
    remote = Shell(render_remote(Settings(), value))
    for element in index.elements + remote.elements:
        assert "data-extra" not in element and "data-added" not in element
    assert any(e.get("data-server-url") == value for e in index.elements)
    assert any(e.get("data-service-link") == "cloud" and e.get("href") == value + "/about" for e in index.elements)
    assert [e["data-device-id"] for e in remote.elements if "data-device-id" in e] == [value]


def test_asset_query_does_not_rewrite_device_id_or_configured_url() -> None:
    device_id = "room?v=8.7.6"
    url = "https://local.invalid/demo?v=8.7.6&channel=1"
    settings = Settings(version="8.7.6", local_base_url=url)
    remote = Shell(render_remote(settings, device_id))
    index = Shell(render_index(settings))
    assert [e["data-device-id"] for e in remote.elements if "data-device-id" in e] == [device_id]
    assert any(e.get("data-server-url") == url for e in index.elements)


@pytest.mark.parametrize("entry", ["app", "remote"])
def test_assets_are_versioned_and_clients_load_before_entry_point(entry: str) -> None:
    settings = Settings(version="8.7.6")
    html = render_index(settings) if entry == "app" else render_remote(settings, "fixture")
    shell = Shell(html)
    assert shell.scripts[0] == "/static/js/admin-client.js"
    bootstrap = f"/static/{entry}.js"
    assert shell.scripts.count(bootstrap) == 1
    before = shell.scripts[: shell.scripts.index(bootstrap)]
    assert before.index("/static/js/translations.js") < before.index("/static/js/help.js")
    if entry == "app":
        assert "/static/js/api.js" in before
    root = Path(__file__).resolve().parents[1] / "basswiesn" / "app" / "static"
    for asset in shell.assets:
        assert asset.startswith("/static/")
        file = root / urlsplit(asset).path.removeprefix("/static/")
        assert file.resolve().is_relative_to(root) and file.is_file() and file.stat().st_size, asset
        query = parse_qs(urlsplit(asset).query)
        assert query == {"v": [settings.version], "asset": [static_revision()]}, asset


def test_templates_keep_configuration_private_and_do_not_reuse_previous_context() -> None:
    settings = Settings(
        lan_host="private-lan.invalid", cloud_port=4141, local_base_url="http://host-one.invalid:4141",
        database_url="sqlite:///private-db-marker", marge_auth_token_file="/private-token-marker",
    )
    index = render_index(settings)
    remote = render_remote(settings, "room-one")
    assert "http://host-one.invalid:4141" in index
    assert "private-lan.invalid" not in index
    assert "host-one.invalid" not in remote
    for html in (index, remote):
        assert "private-db-marker" not in html and "private-token-marker" not in html
    assert "host-one.invalid" not in render_index(Settings())
    assert "room-one" not in render_remote(settings, "room-two")

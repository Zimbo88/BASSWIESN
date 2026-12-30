"""Render local HTML shells without exposing the configuration to templates."""
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from basswiesn.app.config import Settings
from basswiesn.app.core.frontend_assets import asset_query
from basswiesn.app.services.stream_compat import BLOCKED_STATION_SUFFIXES

_VIEWS = Environment(
    loader=FileSystemLoader(Path(__file__).resolve().parents[1] / "views"),
    autoescape=True, undefined=StrictUndefined, auto_reload=False,
)


def render_index(settings: Settings) -> str:
    return _VIEWS.get_template("index.html").render(
        version=settings.version,
        assets=asset_query(settings.version),
        web_port=settings.web_port,
        cloud_port=settings.cloud_port,
        debug_port=settings.debug_port,
        local_base_url=settings.local_base_url,
        debug_base_url=settings.debug_base_url,
        blocked_suffixes=",".join(BLOCKED_STATION_SUFFIXES),
    )


def render_remote(settings: Settings, device_id: str) -> str:
    return _VIEWS.get_template("remote.html").render(
        version=settings.version, assets=asset_query(settings.version), device_id=device_id,
    )
